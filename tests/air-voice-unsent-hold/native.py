"""Two independent native VP8 streams plus bidirectional actual Opus/TLS pumps.

Fixed pre-encoded source isolates transport: it does not exercise live capture
or encoder adaptation. The shared private loopback qdisc is an aggregate lower
link experiment, not a reconstruction of WAN bandwidth or propagation delay.
"""
import argparse
import asyncio
import hashlib
import gc
import importlib.util
import json
import math
import os
from pathlib import Path
import shutil
import socket
import ssl
import struct
import sys
import tempfile
import time
import subprocess
from types import SimpleNamespace

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import transport_fixture as F
from camera_fixture import frames,DecodedVerifier
from observer import verify_abi
from network_trace import NetworkTrace,validate

SECONDS=22


class Reader:
    def __init__(self,reader,endpoint,header,journal):
        self.reader=reader;self.endpoint=endpoint;self.header=header;self.journal=journal;self.count=0;self.audio_header=True
    async def readexactly(self,n):
        began=time.monotonic_ns();value=await self.reader.readexactly(n)
        is_header=n==self.header and (self.header!=2 or self.audio_header)
        if self.header==2:
            self.audio_header=(not self.audio_header) or (is_header and value==b'\0\0')
        if is_header:
            self.count+=1;self.journal.append([time.monotonic_ns(),self.endpoint,self.header,self.count,time.monotonic_ns()-began])
        return value
    async def read(self,n):return await self.reader.read(n)


def gaps(times):
    return max((b-a for a,b in zip(times,times[1:])),default=0)/1e6


def owned_sockets_closed(writers,sockets):
    # SSL get_extra_info() may return None after its protocol loses the
    # underlying transport. Recheck the exact socket captured while owned.
    try:
        return len(writers)==len(sockets) and all(sock is not None and sock.fileno()<0 for sock in sockets)
    except (OSError,ValueError,AttributeError):
        return False



class MediaJournal:
    # All counters cover all events. All possible voice events and first512 camera events/role retain
    # complete initial frame writes/drains; later events are summarized.
    # Loss/order proof comes from full received PCM/pixel hashes, not this log.
    def __init__(self):self.rows=[];self.dropped=0;self.summary={};self.retained={}
    def point(self,kind,role,count=0,value=0,elapsed=0):
        if kind not in (1,2,3) or role not in (1,3,4,11,13,14):
            self.dropped+=1;return
        row=self.summary.setdefault((kind,role),[kind,role,0,0,0,0])
        row[2]+=1;row[3]+=value;row[4]=max(row[4],elapsed);row[5]+=elapsed
        n=self.retained.get(role,0)
        limit=4096 if role in (1,11) else 512
        if n<limit:
            self.rows.append([time.monotonic_ns(),kind,role,count,value,elapsed]);self.retained[role]=n+1
    def report(self):
        total=sum(r[2] for r in self.summary.values())
        return {'columns':['kind','role','events','sumValue','maxElapsedNs','sumElapsedNs'],
            'rows':list(self.summary.values()),'totalEvents':total,'retainedEvents':len(self.rows),
            'summarizedEvents':total-len(self.rows),'dropped':self.dropped,'voiceRolePrefixLimit':4096,'cameraRolePrefixLimit':512}


def check_media_tasks(named):
    for role,task in named:
        if task.done():
            task.result()
            raise RuntimeError('Media task ended before observation')


def media_task_failures(named):
    rows=[]
    for role,task in named:
        if task.done() and not task.cancelled():
            error=task.exception()
            if error is not None:
                tail=error.__traceback__
                while tail is not None and tail.tb_next is not None:tail=tail.tb_next
                rows.append({'role':role,'errorType':type(error).__name__,
                    'sourceLine':tail.tb_lineno if tail else 0})
    return rows


async def case(mode,label,voice,tracks,abi,shaper,contexts,fixtures):
    raw_writers=[];raw_sockets=[];tasks=[];named=[];helpers=[];codecs=[];servers=[];done=False
    observers=[NetworkTrace(time.monotonic_ns()),NetworkTrace(time.monotonic_ns())]
    journal=MediaJournal();headers=[];shown=[[],[]];producer_late=[];markers=[]
    meters=[voice.Meter(),voice.Meter()];queues=[asyncio.Queue(maxsize=28),asyncio.Queue(maxsize=28)]
    routes=[(None,meters[i],queues[i]) for i in range(2)]
    outputs=[F.Output(),F.Output()];expected=[hashlib.sha256(),hashlib.sha256()]
    decoder=[DecodedVerifier(f) for f in fixtures]
    sender=[];receiver=[];pictures=[];incoming=asyncio.Future();peers=[]
    desc=[{'v':3,'id':str(i+1)*32,'source':'camera','format':'720p30','codec':'vp8'} for i in range(2)]
    started=0;phase='setup';server=None;cleanup={};old_trace=voice._AUDIO_TRACE
    source_frames=[0,0];sent_frames=[0,0];dropped=[0,0]
    def spawn(coroutine,role):
        task=asyncio.create_task(coroutine);tasks.append(task);named.append((role,task));return task
    def wrap(writer,endpoint,role):
        value=F.Writer(writer,endpoint*10+role,journal);observers[endpoint].register(value,role);peers.append((endpoint,value));return value
    async def offer(writer,value):
        raw=json.dumps(value,separators=(',',':')).encode();writer.write(struct.pack('!I',len(raw))+raw);await writer.drain()
    class Trace:
        def flow(self,value):return next((i+1 for i,q in enumerate(queues) if value is q),0)
        def point(self,name,flow,*args,**kwargs):
            if name=='drop' and flow in (1,2):dropped[flow-1]+=1
    try:
        voice._AUDIO_TRACE=Trace() # Stable for the entire owned media task lifetime.
        async def accepted(reader,writer):
            kind=await asyncio.wait_for(reader.readexactly(1),5)
            F.require(kind in (b'V',b'0',b'1'))
            if kind==b'V':
                incoming.set_result((reader,wrap(writer,1,1)))
                return
            which=int(kind);endpoint=1-which
            wrapped=wrap(writer,endpoint,4)
            size=struct.unpack('!I',await reader.readexactly(4))[0];F.require(size<1024)
            value=json.loads(await reader.readexactly(size));F.require(value=={'room':'fixture','trackPlayout':desc[which]})
            await receiver[which].receive('sender','fixture',desc[which],Reader(reader,which,8,headers),wrapped,playout_events=True)
        def accept(reader,writer):
            raw_writers.append(writer)
            raw_sockets.append(writer.get_extra_info('socket'))
            tasks.append(asyncio.create_task(accepted(reader,writer)))
        server=await asyncio.start_server(accept,'::1',0,ssl=contexts[0],family=socket.AF_INET6)
        port=server.sockets[0].getsockname()[1]
        async def connect(kind,endpoint,role):
            sock=socket.socket(socket.AF_INET6,socket.SOCK_STREAM)
            try:
                sock.setblocking(False);sock.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
                # Keep the proved queue experiment's MSS and ordinary large buffers.
                sock.setsockopt(socket.IPPROTO_TCP,socket.TCP_MAXSEG,1200)
                await asyncio.get_running_loop().sock_connect(sock,('::1',port))
                reader,writer=await asyncio.open_connection(sock=sock,ssl=contexts[1],server_hostname='fixture')
            except BaseException:sock.close();raise
            raw_writers.append(writer);raw_sockets.append(writer.get_extra_info('socket'))
            F.require(writer.get_extra_info('ssl_object').version()=='TLSv1.3')
            wrapped=wrap(writer,endpoint,role);wrapped.write(kind);await wrapped.drain();return reader,wrapped
        for i in range(2):
            async def stream(*args,index=i):return await connect(str(index).encode(),index,3)
            lobby=SimpleNamespace(room='fixture',known={'receiver':({'id':'receiver'},b'fixture')},
                video=SimpleNamespace(connection=lambda who,index=i:routes[index] if who=='receiver' else None),voice=voice,signal_stream=stream)
            tx=tracks.Tracks(lobby,offer);tx.local=desc[i];tx.room='fixture';sender.append(tx)
            rlobby=SimpleNamespace(room='fixture',video=SimpleNamespace(connection=lambda who,index=i:routes[1-index] if who=='sender' else None),voice=voice)
            rx=tracks.Tracks(rlobby,offer);rx.room='fixture';rx.formats={'720p30'}
            rx.spatial=rx.reserve_feedback=True;rx.last_poll=time.monotonic();receiver.append(rx)
            q=tracks.Pictures(live_camera=True);tx.targets['receiver']=q;pictures.append(q)
        ar,aw=await connect(b'V',0,1);br,bw=await asyncio.wait_for(incoming,5)
        for i,(reader,writer) in enumerate(((ar,aw),(br,bw))):
            codec=voice.Opus();codecs.append(codec)
            spawn(voice.Room.transmit(None,writer,queues[i],meters[i]),10+i)
            spawn(voice.Session.receive(SimpleNamespace(remote=meters[i],devices=outputs[i]),Reader(reader,i,2,headers),codec),20+i)
        reference=[]
        for i in range(2):
            reference.append(voice.Opus());codecs.append(reference[-1])
        for i,writer in enumerate((aw,bw)):
            original_write=writer.write
            def observed_write(data,index=i,write=original_write):
                at=0
                while at<len(data):
                    F.require(at+2<=len(data));size=struct.unpack_from('!H',data,at)[0];at+=2
                    F.require(0<size<=voice.MAX_PACKET and at+size<=len(data))
                    expected[1-index].update(reference[index].decode(data[at:at+size]));at+=size;sent_frames[index]+=1
                write(data)
            writer.write=observed_write
        # Public ALSA spoken samples, never a microphone or user recording.
        # Conversion/manufacture completes outside measured scheduling.
        pcm=[];speech_source=[]
        for name in ('Front_Center.wav','Rear_Center.wav'):
            path=Path('/usr/share/sounds/alsa')/name
            converted=subprocess.run(['ffmpeg','-v','error','-i',str(path),'-f','s16le','-ac','1','-ar','48000','-t','1.5','pipe:1'],
                stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=8)
            F.require(converted.returncode==0)
            data=converted.stdout
            F.require(0<len(data)<=144000 and len(data)%2==0)
            stream=bytearray(SECONDS*96000)
            for offset in range(0,len(stream),4*96000):stream[offset:offset+len(data)]=data[:len(stream)-offset]
            pcm.append(bytes(stream));speech_source.append(hashlib.sha256(path.read_bytes()).hexdigest())
        for i in range(2):
            tasks.append(asyncio.create_task(sender[i].send({'id':'receiver'},routes[i],desc[i],pictures[i],playout_events=True)))
        async def consume():
            while not done:
                for i,rx in enumerate(receiver):
                    rx.last_poll=time.monotonic()
                    record=rx.incoming.get('sender')
                    if record and record[1].frames:
                        stamp,data=record[1].pop();decoder[i].accept(stamp,data)
                        shown[i].append([time.monotonic_ns(),stamp,len(data)])
                await asyncio.sleep(.001)
        helpers=[asyncio.create_task(consume())]
        class Capture:
            def __init__(self,index):self.index=index;self.ended=asyncio.Event()
            async def read(self):
                i=self.index;index=source_frames[i]
                if index==SECONDS*50:await self.ended.wait();return None
                due=started+index*.02;await asyncio.sleep(max(0,due-time.monotonic()))
                producer_late.append([i,index,max(0,round((time.monotonic()-due)*1e6))]);source_frames[i]+=1
                return pcm[i][index*1920:(index+1)*1920]
        rooms=[]
        for i in range(2):
            room=voice.Room.__new__(voice.Room);room.ready=asyncio.Event();room.ready.set()
            room.members={'fixture':routes[i]}
            room.session=SimpleNamespace(muted=False,devices=Capture(i),noise=SimpleNamespace(process=lambda data:data),local=voice.Meter())
            rooms.append(room)
        async def produce_camera(i):
            origin=fixtures[i].records[0][0]
            for stamp,payload,key in fixtures[i]:
                await asyncio.sleep(max(0,started+(stamp-origin)/1000-time.monotonic()))
                sender[i].put(stamp,payload)
        await shaper.rate(mode=='cold')
        started=time.monotonic()+.1
        audio=[spawn(room.broadcast(),30+i) for i,room in enumerate(rooms)]
        camera=[asyncio.create_task(produce_camera(i)) for i in range(2)]
        tasks+=camera
        phases=(('free',6,mode=='cold'),('limited',8,mode=='sweep'),('restored',8,False)) if SECONDS==22 else (('free',3,False),)
        for phase,duration,limited in phases:
            await shaper.rate(limited);markers.append([time.monotonic_ns(),('free','limited','restored').index(phase)])
            until=time.monotonic()+duration
            while time.monotonic()<until:
                check_media_tasks(named)
                for task in helpers:
                    if task.done():task.result();raise RuntimeError('Consumer/observer ended')
                await shaper.sample();await asyncio.sleep(1.05)
        await asyncio.gather(*camera)
        await F.until(lambda:all(source_frames[i]==SECONDS*50 and outputs[1-i].frames==sent_frames[i] and sent_frames[i]+dropped[i]==SECONDS*50 for i in range(2)) and all(not q.frames for q in pictures)
            and all(s.stages['sent']==s.stages['acked'] for s in sender),helpers+[t for _,t in named],seconds=15)
        await asyncio.sleep(.3)
        F.require(all(out.sha.hexdigest()==expected[i].hexdigest() for i,out in enumerate(outputs)))
        F.require(all(not o.errors and not o.dropped and not o.expired for o in observers) and not journal.dropped)
        for obs in observers:
            value=validate(obs.report(),obs.origin,time.monotonic_ns());F.require(value['complete'])
        return {'mode':mode,'subject':label,'diagnosticCompleted':True,'productAccepted':False,
            'cleanup':cleanup,
            'voice':[{'records':o.frames,'sourceRecords':source_frames[1-i],'sentRecords':sent_frames[1-i],'droppedBeforeSend':dropped[1-i],
                      'pcmSha256':o.sha.hexdigest(),'expectedSentPcmSha256':expected[i].hexdigest(),
                      'maxHeaderGapMs':gaps([r[0] for r in headers if r[1]==i and r[2]==2])} for i,o in enumerate(outputs)],
            'cameras':[{'decode':decoder[i].result(),'shown':shown[i],'maxShownGapMs':gaps([r[0] for r in shown[i]]),
                'source':fixtures[i].proof,'senderStages':sender[i].stages,'receiverStages':receiver[i].stages} for i in range(2)],
            'voicePending':[getattr(m, 'voice_pending', None).report() if getattr(m, 'voice_pending', None) else None for m in meters],
            'mediaTaskFailures':media_task_failures(named),'writeJournalSummary':journal.report(),
            'headers':headers,'headerColumns':['monotonicNs','sourceDirection','headerBytes','ordinal','waitNs'],
            'sockets':[o.report() for o in observers],'writeJournal':journal.rows,'producerLatenessUs':producer_late,
            'phaseMarks':markers,'captureIsPreencoded':True,'encoderAdaptationExercised':False,'nativePulseExercised':False,
            'cameraFrameLossIsReportedNotAccepted':True,'aggregateSharedLowerLink':True,'publicSpeechSourceSha256':speech_source}
    except Exception as error:
        return {'mode':mode,'subject':label,'stage':phase,'diagnosticCompleted':False,'productAccepted':False,'errorType':type(error).__name__,
            'cleanup':cleanup,
            'voicePending':[getattr(m, 'voice_pending', None).report() if getattr(m, 'voice_pending', None) else None for m in meters],
            'mediaTaskFailures':media_task_failures(named),'writeJournalSummary':journal.report(),
            'voiceRecords':[o.frames for o in outputs],'cameraShown':[len(x) for x in shown],
            'senderStages':[s.stages for s in sender],'sockets':[o.report() for o in observers],
            'headers':headers,'writeJournal':journal.rows,'phaseMarks':markers}
    finally:
        done=True
        for task in tasks+helpers:task.cancel()
        await asyncio.gather(*tasks,*helpers,return_exceptions=True)
        for endpoint,writer in peers:observers[endpoint].unregister(writer)
        for writer in raw_writers:writer.close()
        try:await asyncio.wait_for(asyncio.gather(*[w.wait_closed() for w in raw_writers],return_exceptions=True),3)
        except asyncio.TimeoutError:
            for writer in raw_writers:writer.transport.abort()
        if server:server.close();await server.wait_closed()
        for codec in codecs:codec.close()
        await asyncio.sleep(0)
        cleanup.update(tasksDone=all(t.done() for t in tasks+helpers),writersClosed=all(w.is_closing() for w in raw_writers),
            socketsClosed=owned_sockets_closed(raw_writers,raw_sockets),
            serverClosed=server is None or not server.is_serving(),codecsClosed=True)
        cleanup['passed']=all(cleanup.values())
        voice._AUDIO_TRACE=old_trace


async def execute(args):
    F.assert_private_namespace(args.parent_netns)
    args.output.mkdir(mode=0o700,parents=False,exist_ok=False)
    native=args.source/'browser/tor-browser/linux'
    plan=json.loads((HERE/'inputs.json').read_bytes())
    for path,digest in plan['sourceFiles'].items():F.require(hashlib.sha256((args.source/path).read_bytes()).hexdigest()==digest)
    sys.path.insert(0,str(native))
    import voice_transport as voice
    import air_tracks as baseline
    abi=json.loads(F.command([str(args.abi)]));verify_abi(abi);F.require(abi['siocoutqnsd']==0x894B)
    shaper=F.Shaper();report={'schema':'altnet-owned-voice-unsent-native-v1','sourceCommit':plan['sourceCommit'],
        'sanityOnly':args.sanity_only,'abi':abi,'cases':[],'diagnosticCompleted':False,'productAccepted':False}
    try:
        fixtures=[frames(i,SECONDS,source_dir=native,texture='structured') for i in range(2)]
        F.require(all(f.proof['sourceUsable'] for f in fixtures))
        shaper.setup()
        with tempfile.TemporaryDirectory(prefix='air-unsent-private-') as temporary:
            root=Path(temporary);shutil.copyfile(native/'air_prism.py',root/'air_prism.py')
            shutil.copyfile(HERE/'air_tracks_candidate.py',root/'air_tracks.py')
            spec=importlib.util.spec_from_file_location('tracks_unsent_subject',root/'air_tracks.py')
            candidate=importlib.util.module_from_spec(spec);spec.loader.exec_module(candidate)
            spec_voice=importlib.util.spec_from_file_location('voice_unsent_subject',HERE/'voice_transport_candidate.py')
            candidate_voice=importlib.util.module_from_spec(spec_voice);spec_voice.loader.exec_module(candidate_voice)
            key=root/'key.pem';cert=root/'cert.pem'
            F.command(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1','-subj','/CN=fixture','-keyout',str(key),'-out',str(cert)])
            server=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);server.minimum_version=ssl.TLSVersion.TLSv1_3;server.load_cert_chain(cert,key)
            client=ssl.create_default_context(cafile=str(cert));client.minimum_version=ssl.TLSVersion.TLSv1_3
            for mode in (('free',) if args.sanity_only else ('free','cold','sweep')):
                for label,subject in ((('baseline',baseline),) if args.sanity_only else (('baseline',baseline),('candidate',candidate))):
                    result=await case(mode,label,candidate_voice if label=='candidate' else voice,subject,abi,shaper,(server,client),fixtures)
                    report['cases'].append(result)
                    gc.collect() # outside measured case, after owned task/socket cleanup
            F.require(all(r['diagnosticCompleted'] and r['cleanup']['passed'] for r in report['cases']))
            F.require(not shaper.observer.errors and not shaper.observer.dropped)
            report['diagnosticCompleted']=True
    except Exception as error:
        report['errorType']=type(error).__name__
        tail=error.__traceback__
        while tail.tb_next is not None:tail=tail.tb_next
        report['errorLine']=tail.tb_lineno
        report['errorFunctionCode']={'execute':1,'case':2,'owned_sockets_closed':3}.get(tail.tb_frame.f_code.co_name,0)
    finally:
        report['tc']=shaper.observer.report();report['bandwidthMarks']=shaper.marks
        raw=json.dumps(report,sort_keys=True,allow_nan=False).encode();F.require(len(raw)<12*1024*1024)
        with (args.output/'result.json').open('xb') as f:f.write(raw)
    return 0 if report['diagnosticCompleted'] else 1


def main():
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--sanity-only',action='store_true')
    p.add_argument('--abi',type=Path,required=True);p.add_argument('--parent-netns',type=int,required=True);args=p.parse_args()
    global SECONDS
    if args.sanity_only:SECONDS=2
    return asyncio.run(asyncio.wait_for(execute(args),330))


if __name__=='__main__':raise SystemExit(main())
