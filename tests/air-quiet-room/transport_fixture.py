"""Изолированное наблюдение реальных media pumps. Не акустическая приёмка.

Запускается только в НОВОМ network namespace CI. В артефакте нет PCM,
VP8, адресов, имён интерфейсов, ключей, сертификатов или чужих сокетов.
Алгоритмы продукта импортируются без замены тела/часов/asyncio.
"""
import argparse
import asyncio
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from observer import SocketObserver,TcObserver,verify_abi


def require(value):
    if not value:raise ValueError('Controlled queue diagnostic failed')


def save(path,value):
    raw=json.dumps(value,ensure_ascii=True,allow_nan=False,sort_keys=True).encode()
    require(len(raw)<=4*1024*1024)
    with path.open('xb') as f:f.write(raw)


def command(args):
    # Arguments are fixed locally; errors expose only a class, never stderr.
    r=subprocess.run(args,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=8)
    require(r.returncode==0 and len(r.stdout)<=65536 and len(r.stderr)<=65536)
    return r.stdout


def assert_private_namespace(parent_inode):
    require(sys.platform=='linux' and os.geteuid()==0)
    require(os.stat('/proc/self/ns/net').st_ino!=parent_inode)
    # unshare starts with exactly one DOWN loopback. No existing network is used.
    links=json.loads(command(['ip','-j','link','show']))
    require(len(links)==1 and links[0].get('ifname')=='lo'
            and 'UP' not in links[0].get('flags',[]))


class Shaper:
    """Точная netem rate/limit схема WAN, только private lo вместо Ygg.

    В этом loopback опыте ingress/egress принадлежат одному namespace;
    это не оценка RTT Tor/Ygg и не перенос чисел задержки на WAN.
    """
    def __init__(self):self.observer=TcObserver();self.cost=[];self.marks=[]
    def setup(self):
        command(['ip','link','set','lo','up'])
        command(['ip','link','add','airqain','type','ifb'])
        command(['ip','link','set','airqain','up'])
        for dev in ('lo','airqain'):
            command(['tc','qdisc','add','dev',dev,'root','handle','1:','netem','limit','32','rate','1gbit'])
        command(['tc','qdisc','add','dev','lo','ingress'])
        command(['tc','filter','add','dev','lo','parent','ffff:','protocol','ipv6','u32',
                 'match','u32','0','0','action','mirred','egress','redirect','dev','airqain'])
    async def rate(self,limited):
        self.marks.append([time.monotonic_ns(),1 if limited else 2,0])
        for dev in ('airqain','lo'):
            await asyncio.to_thread(command,['tc','qdisc','change','dev',dev,'root','handle','1:',
                                            'netem','limit','32','rate','95kbit' if limited else '1gbit'])
        self.marks.append([time.monotonic_ns(),1 if limited else 2,1])
    async def sample(self):
        for device,dev in ((1,'airqain'),(2,'lo')):
            before=time.monotonic_ns()
            prior=self.observer.previous.get(device)
            if prior is not None and before-prior[0]<1_000_000_000:continue
            raw=await asyncio.to_thread(command,['tc','-s','-j','qdisc','show','dev',dev])
            stamp=time.monotonic_ns();self.cost.append([stamp,device,stamp-before])
            self.observer.observe(device,stamp,raw)


class Journal:
    def __init__(self):self.rows=[];self.dropped=0
    def point(self,kind,role,count=0,value=0,elapsed=0):
        if len(self.rows)<16000:self.rows.append([time.monotonic_ns(),kind,role,count,value,elapsed])
        else:self.dropped+=1


class Writer:
    """Proxy forwards to exactly one owned real TLS StreamWriter."""
    def __init__(self,writer,role,journal):
        self.writer=writer;self.role=role;self.journal=journal;self.pending=0
        self.writes=0;self.bytes=0
    @property
    def transport(self):return self.writer.transport
    def get_extra_info(self,key):return self.writer.get_extra_info(key)
    def is_closing(self):return self.writer.is_closing()
    def write(self,data):
        self.writer.write(data);self.writes+=1;self.bytes+=len(data)
        self.journal.point(1,self.role,self.writes,len(data))
    async def drain(self):
        began=time.monotonic_ns();self.pending+=1
        self.journal.point(2,self.role,self.writes)
        try:await self.writer.drain()
        finally:
            self.pending-=1;self.journal.point(3,self.role,self.writes,0,time.monotonic_ns()-began)
    def close(self):self.writer.close()
    async def wait_closed(self):await self.writer.wait_closed()


class Reader:
    def __init__(self,reader,role,journal):self.reader=reader;self.role=role;self.journal=journal;self.headers=0
    async def readexactly(self,n):
        began=time.monotonic_ns();result=await self.reader.readexactly(n)
        if n==(2 if self.role==2 else 8):
            self.headers+=1;self.journal.point(4,self.role,self.headers,n,time.monotonic_ns()-began)
        return result
    async def read(self,n):return await self.reader.read(n)


class Output:
    def __init__(self):self.frames=0;self.sha=hashlib.sha256()
    async def play(self,pcm,**kwargs):self.frames+=1;self.sha.update(pcm)


async def until(predicate,tasks=(),seconds=12):
    end=time.monotonic()+seconds
    while not predicate():
        for task in tasks:
            if task.done():
                task.result();raise RuntimeError('Media task ended before observation')
        require(time.monotonic()<end)
        await asyncio.sleep(.01)


def classify(report):
    columns=report['sockets']['columns'];rows=[dict(zip(columns,x)) for x in report['sockets']['rows']]
    kernel=[x for x in rows if x['role'] in (1,3) and x['kernelOutqBytes']>0
            and x['asyncioWriteBufferBytes']==0 and x['asyncioSocketWriteBufferBytes']==0]
    user=[x for x in rows if x['role'] in (1,3) and
          x['asyncioWriteBufferBytes']+x['asyncioSocketWriteBufferBytes']>0]
    drained=[x for x in rows if x['role'] in (1,3) and x['monotonicNs']>=report['settledAtNs']
             and x['kernelOutqBytes']==0 and x['asyncioWriteBufferBytes']==0 and x['asyncioSocketWriteBufferBytes']==0]
    return {'kernelOnlySamples':len(kernel),'userQueueSamples':len(user),
            'drainedRoles':sorted({x['role'] for x in drained}),
            'maximumKernelOutqBytes':max((x['kernelOutqBytes'] for x in rows),default=0),
            'maximumNotSentBytes':max((x['notSentBytes'] for x in rows),default=0),
            'maximumUserQueueBytes':max((x['asyncioWriteBufferBytes']+x['asyncioSocketWriteBufferBytes'] for x in rows),default=0)}


async def case(number,voice,tracks,abi,shaper,contexts,lowat=0):
    observer=SocketObserver(abi=abi);journal=Journal();server=None;writers=[];raw_writers=[];tasks=[];helpers=[]
    # Room.media_loop in the pinned source creates the outgoing queue with28;
    # Session.receive independently retains its real42 decoded-record queue.
    meters=[voice.Meter(),voice.Meter()];route=(None,meters[0],asyncio.Queue(maxsize=28))
    reverse=(None,meters[1],None)
    out=Output();expected=hashlib.sha256();codecs=[];observations=[];done=False
    key=b'\x10\0\0\x9d\x01\x2a'+struct.pack('<HH',1280,720)
    payload=key+bytes((i%251 for i in range((49152 if number==1 else 98304)-len(key))))
    desc={'v':3,'id':'a'*32,'source':'camera','format':'720p30','codec':'vp8'}
    rx_ready=asyncio.Event();voice_ready=asyncio.Event();connections=0
    sender=receiver=None;video_hash=None;options=[]
    try:
        async def offer(writer,value):
            raw=json.dumps(value,separators=(',',':')).encode();writer.write(struct.pack('!I',len(raw))+raw);await writer.drain()
        async def accepted(reader,writer):
            nonlocal connections
            connections+=1;require(connections<=2)
            kind=await asyncio.wait_for(reader.readexactly(1),5)
            role=2 if kind==b'V' else 4;require(kind in (b'V',b'C'))
            wrapped=Writer(writer,role,journal);writers.append(wrapped);observer.register(wrapped,role)
            if kind==b'V':
                codec=voice.Opus();codecs.append(codec);voice_ready.set()
                await voice.Session.receive(SimpleNamespace(remote=meters[1],devices=out),Reader(reader,2,journal),codec)
            else:
                size=struct.unpack('!I',await reader.readexactly(4))[0];require(size<1024)
                offered=json.loads(await reader.readexactly(size));require(offered=={'room':'fixture','track':desc})
                rx_ready.set();await receiver.receive('sender','fixture',desc,Reader(reader,4,journal),wrapped)
        def incoming(reader,writer):
            raw_writers.append(writer) # Own before kind read or task scheduling.
            task=asyncio.create_task(accepted(reader,writer));tasks.append(task)
        server=await asyncio.start_server(incoming,'::1',0,ssl=contexts[0],family=socket.AF_INET6)
        port=server.sockets[0].getsockname()[1]
        async def connect(kind,role):
            sock=socket.socket(socket.AF_INET6,socket.SOCK_STREAM)
            try:
                sock.setblocking(False);sock.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
                sock.setsockopt(socket.IPPROTO_TCP,socket.TCP_MAXSEG,1200)
                sock.setsockopt(socket.SOL_SOCKET,socket.SO_SNDBUF,262144 if number==1 else 4096)
                if role==3 and lowat:sock.setsockopt(socket.IPPROTO_TCP,socket.TCP_NOTSENT_LOWAT,lowat)
                actual_lowat=sock.getsockopt(socket.IPPROTO_TCP,socket.TCP_NOTSENT_LOWAT)
                require(actual_lowat==(lowat if role==3 else 0))
                options.append([role,actual_lowat,sock.getsockopt(socket.SOL_SOCKET,socket.SO_SNDBUF)])
                await asyncio.get_running_loop().sock_connect(sock,('::1',port))
                reader,writer=await asyncio.open_connection(sock=sock,ssl=contexts[1],server_hostname='fixture')
            except BaseException:sock.close();raise
            raw_writers.append(writer)
            require(writer.get_extra_info('ssl_object').version()=='TLSv1.3')
            raw=writer.transport._ssl_protocol._transport
            high=1048576 if number==1 else 1024
            raw.set_write_buffer_limits(high=high,low=high//4)
            writer.transport.set_write_buffer_limits(high=high,low=high//4)
            wrapped=Writer(writer,role,journal);writers.append(wrapped);observer.register(wrapped,role)
            wrapped.write(kind);await wrapped.drain()
            return reader,wrapped
        async def signal_stream(*args):return await connect(b'C',3)
        lobby=SimpleNamespace(room='fixture',known={'receiver':({'id':'receiver'},b'fixture')},
              video=SimpleNamespace(connection=lambda who:route if who=='receiver' else None),voice=voice,signal_stream=signal_stream)
        sender=tracks.Tracks(lobby,offer);sender.local=desc;sender.room='fixture'
        rlobby=SimpleNamespace(room='fixture',video=SimpleNamespace(connection=lambda who:reverse if who=='sender' else None),voice=voice)
        receiver=tracks.Tracks(rlobby,offer);receiver.room='fixture';receiver.formats={'720p30'}
        receiver.spatial=receiver.reserve_feedback=True;receiver.last_poll=time.monotonic()
        queue=tracks.Pictures();sender.targets['receiver']=queue
        ar,aw=await connect(b'V',1);await asyncio.wait_for(voice_ready.wait(),5)
        meter=meters[0];meter.distant_video.add('fixture')
        transmit=asyncio.create_task(voice.Room.transmit(None,aw,route[2],meter));tasks.append(transmit)
        encoder=voice.Opus(speech_budget=True);decoder=voice.Opus();codecs.extend((encoder,decoder))
        # Audio fixture is synthetic. Hashes/counts only; no waveform is retained.
        async def producer():
            start=time.monotonic()
            for i in range(150):
                await asyncio.sleep(max(0,start+i*.02-time.monotonic()))
                pcm=struct.pack('<960h',*[round(2000*math.sin(2*math.pi*440*(i*960+j)/48000)) for j in range(960)])
                packet=encoder.encode(pcm);expected.update(decoder.decode(packet))
                await route[2].put(struct.pack('!H',len(packet))+packet)
        async def monitor():
            while not done:
                receiver.last_poll=time.monotonic();observer.poll()
                observations.append([time.monotonic_ns(),route[2].qsize(),
                    *[sum(w.pending for w in writers if w.role==role) for role in (1,3)],
                    sender.stages['sent'],receiver.stages['received'],out.frames])
                await asyncio.sleep(.2)
        async def tc_monitor():
            while not done:await shaper.sample();await asyncio.sleep(1.05)
        helpers=[asyncio.create_task(monitor()),asyncio.create_task(tc_monitor())]
        audio=asyncio.create_task(producer());tasks.append(audio)
        await asyncio.sleep(.5)
        await shaper.rate(True)
        queue.put(0,payload,True)
        send=asyncio.create_task(sender.send({'id':'receiver'},route,desc,queue));tasks.append(send)
        await asyncio.wait_for(rx_ready.wait(),5)
        # Fixed experiment window, no retries or adaptive threshold changes.
        await asyncio.sleep(2.5)
        await shaper.rate(False)
        await until(lambda:out.frames==150 and receiver.stages['received']==1 and sender.stages['acked']==1,
                    [t for t in tasks if t is not audio],seconds=14)
        await audio
        received=receiver.incoming['sender'][1].pop();video_hash=hashlib.sha256(received[1]).hexdigest()
        require(received[0]==0 and len(received[1])==len(payload))
        await asyncio.sleep(.5);settled=time.monotonic_ns();await asyncio.sleep(.65)
        for helper in helpers:
            if helper.done():helper.result();raise RuntimeError('Observer ended early')
        result={'case':number,'videoNotsentLowat':lowat,'socketOptions':options,'sockets':observer.report(),'journalColumns':['monotonicNs','kind','role','ordinal','bytes','durationNs'],
          'journal':journal.rows,'journalDropped':journal.dropped,
          'applicationColumns':['monotonicNs','voiceQueueRecords','voicePendingDrain','cameraPendingDrain','cameraSent','cameraReceived','audioOutputFrames'],
          'application':observations,'settledAtNs':settled,
          'voiceFrames':out.frames,'voicePcmSha256':out.sha.hexdigest(),'expectedVoicePcmSha256':expected.hexdigest(),
          'videoBytes':len(payload),'videoSha256':video_hash,'expectedVideoSha256':hashlib.sha256(payload).hexdigest(),
          'actualMethods':['Room.transmit','Session.receive','Tracks.media_stream','Tracks.send','Tracks.receive'],
          'roomMediaLoopPumpBindingVerified':True,'outgoingVoiceQueueCapacity':28,
          'authAndRoomSetupArePrivateFixture':True,'nativePulseNotExercised':True,
          'syntheticCodecPayloadNotVideoQuality':True,'productAccepted':False}
        result['classification']=classify(result)
        require(out.sha.hexdigest()==expected.hexdigest() and video_hash==result['expectedVideoSha256'])
        require(not observer.errors and not observer.dropped and not observer.expired and not journal.dropped)
        require(result['classification']['drainedRoles']==[1,3])
        if not lowat:
            if number==1:require(result['classification']['kernelOnlySamples']>0)
            else:require(result['classification']['userQueueSamples']>0 and any(x[3]>0 for x in observations))
        result['passed']=True
        return result
    except Exception as error:
        return {'case':number,'videoNotsentLowat':lowat,'socketOptions':options,'passed':False,'errorType':type(error).__name__,
            'sockets':observer.report(),'journal':journal.rows,'journalDropped':journal.dropped,
            'application':observations,'voiceFrames':out.frames,
            'voicePcmSha256':out.sha.hexdigest(),'expectedVoicePcmSha256':expected.hexdigest(),
            'videoSha256':video_hash,'expectedVideoSha256':hashlib.sha256(payload).hexdigest(),
            'senderStages':sender.stages if sender else {},'receiverStages':receiver.stages if receiver else {},
            'productAccepted':False}
    finally:
        done=True
        for task in helpers+tasks:task.cancel()
        await asyncio.gather(*helpers,*tasks,return_exceptions=True)
        for writer in writers:observer.unregister(writer)
        for writer in raw_writers:writer.close()
        if raw_writers:
            try:await asyncio.wait_for(asyncio.gather(*[w.wait_closed() for w in raw_writers],return_exceptions=True),3)
            except asyncio.TimeoutError:
                for writer in raw_writers:writer.transport.abort()
        if server:server.close();await server.wait_closed()
        for codec in codecs:codec.close()


async def execute(args):
    assert_private_namespace(args.parent_netns)
    args.output.mkdir(mode=0o700,parents=False,exist_ok=False)
    plan=json.loads((HERE/'inputs.json').read_bytes())
    native=args.source/'browser/tor-browser/linux'
    source_hashes={}
    for path,sha in plan['sourceFiles'].items():
        actual=hashlib.sha256((args.source/path).read_bytes()).hexdigest();require(actual==sha);source_hashes[path]=actual
    sys.path.insert(0,str(native))
    import voice_transport as voice
    import air_tracks as tracks
    abi=json.loads(command([str(args.abi)]));verify_abi(abi)
    shaper=Shaper();report={'schema':'altnet-owned-queues-native-v1','sourceCommit':plan['sourceCommit'],
         'sourceHashes':source_hashes,'abi':abi,'cases':[],'diagnosticCompleted':False,'productAccepted':False,
         'networkNamespaceIsolated':True,'noWanOrPhysicalAcceptance':True}
    try:
        shaper.setup()
        # Only private ephemeral TLS material; outside artifact output.
        with tempfile.TemporaryDirectory(prefix='air-queue-tls-') as temporary:
            root=Path(temporary);key=root/'key.pem';cert=root/'cert.pem'
            command(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1','-subj','/CN=fixture',
                     '-keyout',str(key),'-out',str(cert)])
            server=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);server.minimum_version=ssl.TLSVersion.TLSv1_3;server.load_cert_chain(cert,key)
            client=ssl.create_default_context(cafile=str(cert));client.minimum_version=ssl.TLSVersion.TLSv1_3
            for number,lowat in ((1,0),(1,4096),(2,0),(2,4096)):
                result=await case(number,voice,tracks,abi,shaper,(server,client),lowat);report['cases'].append(result)
        require(all(x.get('passed') is True for x in report['cases']))
        require(not shaper.observer.errors and not shaper.observer.dropped and len(shaper.observer.rows)>=4)
        report['diagnosticCompleted']=True
    except Exception as error:report['errorType']=type(error).__name__
    finally:
        report['tc']=shaper.observer.report();report['tcCommandCosts']=shaper.cost;report['bandwidthMarks']=shaper.marks
        # Namespace teardown is handled by process exit, never delete host devices.
        save(args.output/'result.json',report)
    return 0 if report['diagnosticCompleted'] else 1


def main():
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True);p.add_argument('--abi',type=Path,required=True)
    p.add_argument('--parent-netns',type=int,required=True);args=p.parse_args()
    return asyncio.run(asyncio.wait_for(execute(args),100))


if __name__=='__main__':raise SystemExit(main())
