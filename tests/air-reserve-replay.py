"""Native regression: retain earned audio reserve after a recent failed decrease.

Private DBus/Pulse only, two unmodified source copies in separate processes.
50 seconds each: earn LONG, reproduce338ms failed decay, then253ms repeated
shortage, and retain an explicitly unpreventable750ms comparison. No codec,
queue, PCM scheduling or policy overrides. Source changes are explicitly limited
to Reserve, PauseRecovery, the verified long refill policy and optional feedback plumbing
(disabled in this legacy replay); this is a combined regression, not attribution of
the entire difference to one of these changes. Observer wrappers call originals.
All real attributes, input deadlines, underflow/started events and synthetic
PCM are retained. The test does not claim internet or hardware acceptance.
"""
import argparse
import ast
from contextlib import ExitStack
import ctypes as C
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import runpy
import select
import signal
import stat
import subprocess
import sys
import time

RATE=48000
FRAME=960
SECONDS=50
# The previous completed record is 20 ms before holdAt. All held records are
# delivered in order at release; no network, codec or frame data is simulated.
INTERVENTIONS=((1.6,.320,"seed"),(19.4,.338,"failed-decay"),
               (37.4,.253,"protected-repeat"),(44.4,.750,"beyond-capacity"))
BASELINE_SHA="c98a9d4f2d9343ab81b8e6547ddd3f2b7f1a514382f0d06c7e6066f957771ba8"
CANDIDATE_SHA="f8962ab40500a4e47a16fc0ddcd8fc85e3556e04237034834a8a3a691f61025f"
ROOT=Path(__file__).resolve().parents[1]

def due_seconds(index):
    nominal=index*.02
    for at,gap,_ in INTERVENTIONS:
        release=at+gap-.02
        if at-1e-8<=nominal<release-1e-8:
            return release
    return nominal

def write_json(path,value):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,"w",encoding="utf-8") as out:
        json.dump(value,out,indent=2,allow_nan=False)
        out.write("\n")

def verify_sources(baseline,candidate):
    result={}
    for key,path,expected in (("baseline",baseline,BASELINE_SHA),("candidate",candidate,CANDIDATE_SHA)):
        if path.is_symlink() or not path.is_file():raise ValueError("Expected a regular source copy")
        blob=path.read_bytes()
        if hashlib.sha256(blob).hexdigest()!=expected:raise ValueError("Native source hash mismatch: "+key)
        result[key]=expected
    trees=[]
    for path in (baseline,candidate):
        text=path.read_text("utf-8")
        if path == baseline:
            # Keep the actual negative control byte-for-byte historical. Align
            # only the reviewed refill policy in this *static* scope comparison.
            changes=(('def attributes(ms):','def attributes(ms, *, refill=False):'),
                     ('    return BufferAttr(DEFAULT, 96 * ms, DEFAULT, FRAME_BYTES, DEFAULT)',
                      '    prebuffer = 96 * MEDIUM if refill and ms == LONG else DEFAULT\n'
                      '    return BufferAttr(DEFAULT, 96 * ms, prebuffer, FRAME_BYTES, DEFAULT)'),
                     ('C.byref(attributes(target))','C.byref(attributes(target, refill=True))'))
            for previous, approved in changes:
                if text.count(previous)!=1: raise ValueError("Historical refill scope changed")
                text=text.replace(previous,approved)
        tree=ast.parse(text)
        strip_feedback=runpy.run_path(str(Path(__file__).with_name('air-playout-feedback-scope.py')))['strip_feedback']
        tree=strip_feedback(tree, 'air_playout.py')
        tree.body=[node for node in tree.body if not isinstance(node,ast.ClassDef) or node.name not in ("Reserve","PauseRecovery")]
        trees.append(ast.dump(tree,include_attributes=False))
    if trees[0]!=trees[1]:raise ValueError("Unexpected native comparison scope beyond reserve, recovery and reviewed refill")
    return result


def load(path):
    spec=importlib.util.spec_from_file_location('qa_subject_playout',path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def private(path):
    st=path.lstat()
    if not path.is_absolute() or path.is_symlink() or not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.geteuid() or st.st_mode&0o077:
        raise RuntimeError('Expected an owned private directory')


def stop(proc):
    if proc.poll() is None:
        proc.terminate()
        try:proc.wait(3)
        except subprocess.TimeoutExpired:proc.kill();proc.wait(3)


def child(stack,args,**kw):
    proc=subprocess.Popen(args,**kw);stack.callback(stop,proc);return proc


def player(args):
    import resource
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    private(args.report.parent)
    ap=load(args.source)
    report={'sourceSha256':hashlib.sha256(args.source.read_bytes()).hexdigest(),
            'originNs':time.monotonic_ns(),'originUtc':time.time(),'initialTargetMs':ap.SHORT,'events':[],
            'dropped':0,'pcmBytes':0,'error':None}
    events=report['events'];written=hashlib.sha256();refs=[];written_pcm=bytearray()
    state={'stream':None,'blocked':None,'firstWrite':None}

    def queued():
        from array import array
        import fcntl,termios
        value=array('i',[0]);fcntl.ioctl(0,termios.FIONREAD,value,True)
        return value[0]

    def event(kind,**values):
        if len(events)<1000:events.append({'kind':kind,'ns':time.monotonic_ns(),**values})
        else:report['dropped']+=1

    original_reserve=ap.Reserve
    class ObservedReserve(original_reserve):
        def observe(self,now,**flags):
            previous,last=self.target,self.last
            value=super().observe(now,**flags)
            rawgap=None if last is None else now-last
            if value!=previous or flags.get('start') or flags.get('underrun') or (rawgap is not None and rawgap>=.05):
                event('observe',previous=previous,target=value,rawGapMs=None if rawgap is None else rawgap*1000,
                      inputWaitMs=flags.get('input_wait',0)*1000 if 'input_wait' in flags else None,
                      underrun=flags['underrun'],queuedBytes=queued(),
                      holdSeconds=getattr(self,'decay_wait',8),lastDecay=getattr(self,'last_decay',None))
            return value

    original_library=ap.library
    class ObservedLibrary:
        def __init__(self):
            self.real=original_library()
            self.real.pa_stream_set_started_callback.restype=None
            self.real.pa_stream_set_started_callback.argtypes=[ap.P,ap.Notify,ap.P]
            self.real.pa_stream_get_underflow_index.restype=C.c_int64
            self.real.pa_stream_get_underflow_index.argtypes=[ap.P]
        def __getattr__(self,name):return getattr(self.real,name)
        def snapshot(self,stream):
            data={}
            latency,negative=C.c_uint64(),C.c_int()
            code=self.real.pa_stream_get_latency(stream,C.byref(latency),C.byref(negative))
            data.update(latencyCode=int(code),latencyNegative=int(negative.value),
                        latencyUs=int(latency.value) if code==0 else None)
            attr=self.real.pa_stream_get_buffer_attr(stream)
            if attr:
                for name in ('tlength','prebuf','minreq'):
                    data[name+'Bytes']=int(getattr(attr.contents,name))
            timing=self.real.pa_stream_get_timing_info(stream)
            if timing:
                for name in ('playing','write_index','read_index','write_index_corrupt','read_index_corrupt','configured_sink_usec'):
                    data[name]=int(getattr(timing.contents,name))
            data['latestUnderflowIndex']=int(self.real.pa_stream_get_underflow_index(stream))
            return data
        def pa_stream_connect_playback(self,stream,*args):
            state['stream']=stream
            @ap.Notify
            def started(s,_user):
                try:event('started',queuedBytes=queued(),**self.snapshot(s))
                except BaseException as exc:event('callback-error',callback='started',errorType=type(exc).__name__)
            refs.append(started)
            self.real.pa_stream_set_started_callback(stream,started,None)
            return self.real.pa_stream_connect_playback(stream,*args)
        def pa_stream_set_underflow_callback(self,stream,callback,user):
            state['stream']=stream
            @ap.Notify
            def observed(s,u):
                try:event('underflow',queuedBytes=queued(),**self.snapshot(s))
                except BaseException as exc:event('callback-error',callback='underflow',errorType=type(exc).__name__)
                finally:callback(s,u)
            refs.append(observed)
            return self.real.pa_stream_set_underflow_callback(stream,observed,user)
        def pa_stream_writable_size(self,stream):
            size=self.real.pa_stream_writable_size(stream);now=time.monotonic_ns()
            if size<2 and state['blocked'] is None:state['blocked']=now
            elif size>=2 and state['blocked'] is not None:
                elapsed=(now-state['blocked'])/1e6;state['blocked']=None
                if elapsed>=80:event('output-unblocked',blockedMs=elapsed,capacity=size,queuedBytes=queued())
            return size
        def pa_stream_write(self,stream,data,count,free,offset,seek):
            result=self.real.pa_stream_write(stream,data,count,free,offset,seek)
            if result==0:
                written.update(memoryview(data)[:count]);report['pcmBytes']+=count
                if len(written_pcm)+count>RATE*2*(SECONDS+2):raise RuntimeError('PCM observation bound exceeded')
                written_pcm.extend(memoryview(data)[:count])
                if state['firstWrite'] is None:
                    state['firstWrite']=time.monotonic_ns();event('first-write')
            return result

    def buffer(index,target,actual):
        try:event('buffer',target=target,actual=actual,**observed_lib[0].snapshot(state['stream']))
        except BaseException as exc:event('callback-error',callback='buffer',errorType=type(exc).__name__)
    observed_lib=[]
    def library():
        lib=ObservedLibrary();observed_lib.append(lib);return lib
    original_recover=ap.PauseRecovery.recover
    report['shortenedFrames']=0;report['shortenedBytes']=0
    def recover(self,frame,fd,**kw):
        answer=original_recover(self,frame,fd,**kw)
        if len(answer)!=len(frame):
            report['shortenedFrames']+=1;report['shortenedBytes']+=len(frame)-len(answer)
        return answer
    ap.Reserve=ObservedReserve;ap.library=library;ap.report=buffer
    ap.PauseRecovery.recover=recover
    try:ap.play('speakers')
    except BaseException as exc:
        report['error']=type(exc).__name__;raise
    finally:
        report['pcmSha256']=written.hexdigest();report['finishedNs']=time.monotonic_ns()
        (args.report.parent/'pulse-written.pcm').write_bytes(written_pcm)
        write_json(args.report,report)


def speech_source():
    import numpy as np
    words=[]
    for name in ('Front_Left','Rear_Right','Front_Center'):
        data=subprocess.check_output(['ffmpeg','-nostdin','-v','error','-i',f'/usr/share/sounds/alsa/{name}.wav','-ar',str(RATE),'-ac','1','-f','s16le','-'],timeout=10)
        words.append(np.frombuffer(data,'<i2').astype(float)*.6)
    samples=SECONDS*RATE;t=np.arange(samples)/RATE
    result=1200*np.sin(2*np.pi*640*t)
    starts=(.2,3.8,11.,19.2,26.,32.,37.2,41.,44.2,48.2)
    words=(words*4)[:len(starts)]
    for start,word in zip(starts,words):
        begin=round(start*RATE);assert begin+len(word)<=samples
        result[begin:begin+len(word)]+=word
    return result.astype('<i2').tobytes(),words,starts


def words_in_monitor(path,words,starts,origin_samples):
    import numpy as np
    raw=np.fromfile(path,'<i2').astype(float)
    # 75 отсчётов — период маркера640Гц; разность удаляет его из сравнения речи.
    filtered=(raw[75:]-raw[:-75])[::6];rate=RATE//6
    reports=[]
    for source_start,word in zip(starts,words):
        reference=(word[75:]-word[:-75])[::6]
        power=np.r_[0.,np.cumsum(reference**2)]
        span=rate//8;parts=[]
        for fraction in (.15,.5,.85):
            center=int(np.searchsorted(power,power[-1]*fraction))
            offset=max(0,min(center-span//2,len(reference)-span))
            piece=reference[offset:offset+span]
            first=max(0,int(origin_samples/6+(source_start-.2)*rate)+offset)
            last=min(len(filtered),int(origin_samples/6+(source_start+4)*rate)+offset+span)
            region=filtered[first:last]
            norm=np.r_[0.,np.cumsum(region**2)]
            score=np.abs(np.correlate(region,piece,'valid'))/np.sqrt(np.maximum(1.,norm[span:]-norm[:-span])*np.dot(piece,piece))
            best=int(np.argmax(score));stamp=(first+best-offset)/rate-origin_samples/RATE
            parts.append({'correlation':float(score[best]),'phraseStartSeconds':stamp,'latencyMs':(stamp-source_start)*1000})
        reports.append({'sourceStartSeconds':source_start,'parts':parts,'minimumCorrelation':min(p['correlation'] for p in parts),
                        'partStartSpreadMs':(max(p['phraseStartSeconds'] for p in parts)-min(p['phraseStartSeconds'] for p in parts))*1000})
    blocks=raw[:len(raw)//480*480].reshape(-1,480)
    audible=np.sqrt(np.mean(blocks**2,axis=1))>250
    active=np.flatnonzero(audible);gaps=[]
    if len(active):
        silent=np.r_[False,~audible[active[0]:active[-1]+1],False]
        edges=np.flatnonzero(np.diff(silent))
        gaps=[{'atSeconds':float((active[0]+a)/100-origin_samples/RATE),'durationMs':int((b-a)*10)} for a,b in zip(edges[::2],edges[1::2])]
    return {'words':reports,'allThreePartsFound':all(w['minimumCorrelation']>=.8 for w in reports),
            'markerGaps':gaps,'note':'Every synthetic phrase is checked in three parts; exact entire speech bytes are also checked separately. Deliberate input jitter may split a phrase; actual spread and latency are retained.'}


def run_one(source,case,root,pcm,words,starts):
    root.mkdir(mode=0o700);private(root)
    copied=root/'air_playout.py';copied.write_bytes(source.read_bytes());source=copied
    env=os.environ.copy();env.pop('ALTNET_AIR_TRACE',None);env.pop('ALTNET_AIR_DIAGNOSTICS',None)
    pa=root/'pa';pa.mkdir(mode=0o700)
    sock=pa/'socket';conf=pa/'server.pa'
    conf.write_text(f'load-module module-native-protocol-unix socket={sock} auth-anonymous=1\nload-module module-null-sink sink_name=speakers rate=48000 channels=1 norewinds=1\nset-default-sink speakers\n','utf-8')
    env.update(PULSE_RUNTIME_PATH=str(pa),PULSE_SERVER='unix:'+str(sock),PULSE_SINK='speakers',OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1')
    writes=[]
    with ExitStack() as stack:
        log=stack.enter_context((root/'pulse.log').open('wb'))
        pulse=child(stack,['pulseaudio','-n','-F',str(conf),'--daemonize=no','--use-pid-file=no','--exit-idle-time=-1','--log-target=stderr'],stdout=log,stderr=log,env=env)
        deadline=time.monotonic()+6
        while not sock.exists() or subprocess.run(['pactl','info'],env=env,capture_output=True,timeout=2).returncode:
            if pulse.poll() is not None or time.monotonic()>deadline:raise RuntimeError('Private Pulse not ready')
            time.sleep(.04)
        recording=stack.enter_context((root/'monitor.pcm').open('wb'))
        monitor=child(stack,['parec','--device=speakers.monitor','--raw','--rate=48000','--channels=1','--format=s16le','--latency-msec=20'],stdout=recording,stderr=log,env=env)
        deadline=time.monotonic()+6
        while recording.tell()<RATE//2:
            if monitor.poll() is not None or time.monotonic()>deadline:raise RuntimeError('Monitor not clocked')
            time.sleep(.02)
        plog=stack.enter_context((root/'player.log').open('wb'))
        proc=child(stack,[sys.executable,'-IB',str(Path(__file__).resolve()),'--player','--source',str(source),'--report',str(root/'player.json')],stdin=subprocess.PIPE,stdout=plog,stderr=plog,env=env,bufsize=0)
        fd=proc.stdin.fileno();os.set_blocking(fd,False)
        import fcntl
        pipe_before=fcntl.fcntl(fd,fcntl.F_GETPIPE_SZ)
        pipe_error=None
        try:fcntl.fcntl(fd,fcntl.F_SETPIPE_SZ,65536)
        except OSError as exc:pipe_error=exc.errno
        pipe_after=fcntl.fcntl(fd,fcntl.F_GETPIPE_SZ)
        start=time.monotonic();utc=time.time();origin_samples=recording.tell()//2
        for index in range(SECONDS*50):
            nominal=index*.02
            due=due_seconds(index)
            time.sleep(max(0,start+due-time.monotonic()))
            packet=bytes([2 if index==0 else 0])+pcm[index*1920:(index+1)*1920]
            offset=0;began=time.monotonic()
            while offset<len(packet):
                if proc.poll() is not None or time.monotonic()>start+SECONDS+6:raise RuntimeError('Bounded player feed failed')
                try:offset+=os.write(fd,packet[offset:])
                except BlockingIOError:select.select([],[fd],[],.05)
            writes.append({'frame':index,'nominalMs':nominal*1000,'dueMs':due*1000,'plannedDelayMs':(due-nominal)*1000,'startedMs':(began-start)*1000,'finishedMs':(time.monotonic()-start)*1000})
        # Не закрываем pipe, пока последний PCM ещё воспроизводится.
        time.sleep(1.2);proc.stdin.close();proc.wait(timeout=4)
        if proc.returncode:raise RuntimeError('Native player failed')
        monitor.terminate();monitor.wait(timeout=3)
    observed=json.loads((root/'player.json').read_text('utf-8'))
    first=next(e['ns'] for e in observed['events'] if e['kind']=='first-write')
    for event in observed['events']:event['secondsAfterFirstWrite']=(event['ns']-first)/1e9
    underflows=[e for e in observed['events'] if e['kind']=='underflow' and e['secondsAfterFirstWrite']<SECONDS-.1]
    growth=[e for e in observed['events'] if e['kind']=='observe' and e['target']>e['previous']]
    blocked=[e for e in observed['events'] if e['kind']=='output-unblocked' and e['blockedMs']>=180]
    callbacks=[e for e in observed['events'] if e['kind']=='callback-error']
    max_write_ms=max(w['finishedMs']-w['startedMs'] for w in writes)
    max_late_ms=max(w['startedMs']-w['dueMs'] for w in writes)
    max_nominal_late_ms=max(w['startedMs']-w['nominalMs'] for w in writes)
    max_gap_ms=max(b['finishedMs']-a['finishedMs'] for a,b in zip(writes,writes[1:]))
    planned=[]
    for at,gap,label in INTERVENTIONS:
        release=at+gap-.02
        first=round(at/.02)
        delayed=[w for w in writes if at*1000-1e-5<=w['nominalMs']<release*1000-1e-5]
        window=[w for w in writes if (at-.3)*1000<=w['nominalMs']<=(release+.3)*1000]
        actual_gap=delayed[0]['finishedMs']-writes[first-1]['finishedMs']
        before_ns=round((start+at)*1e9)
        preceding=[e for e in observed['events'] if e['kind']=='buffer' and e['ns']<before_ns]
        callback_window=[e for e in observed['events'] if e['kind']=='underflow' and before_ns<=e['ns']<=round((start+release+1.5)*1e9)]
        late=max(w['startedMs']-w['dueMs'] for w in window)
        blocked_write=max(w['finishedMs']-w['startedMs'] for w in window)
        planned.append({'label':label,'holdAtSeconds':at,'releaseSeconds':release,'expectedGapMs':gap*1000,
                        'actualGapMs':actual_gap,'catchupWriteSpanMs':delayed[-1]['finishedMs']-delayed[0]['finishedMs'],
                        'windowMaxLatenessMs':late,'windowMaxWriteMs':blocked_write,
                        'scheduleValid':abs(actual_gap-gap*1000)<20 and late<20 and blocked_write<20,
                        'actualBufferBefore':preceding[-1] if preceding else None,
                        'underflows':callback_window,'delayedFrameCount':len(delayed)})
    actual_pcm=(root/'pulse-written.pcm').read_bytes()
    exact_words=exact_speech(pcm,actual_pcm,words,starts)
    import numpy as np
    marker=(1200*np.sin(2*np.pi*640*(np.arange(len(pcm)//2)/RATE))).astype('<i2').tobytes()
    subject=load(source)
    def shorten_frame(frame):
        model=subject.PauseRecovery();model.background_frames=5
        return model.shorten(frame)
    content=preserved_content(pcm,actual_pcm,marker,shorten_frame,words,starts)
    native_pauses=[]
    for event in underflows:
        resumed=next((x for x in observed['events'] if x['kind']=='started' and x['ns']>event['ns']),None)
        native_pauses.append({'underflowNs':event['ns'],'startedNs':resumed['ns'] if resumed else None,
                              'pauseMs':(resumed['ns']-event['ns'])/1e6 if resumed else None})
    result={'case':case,'sourceSha256':observed['sourceSha256'],'startMonotonic':start,'startUtc':utc,
            'sourcePcmSha256':hashlib.sha256(pcm).hexdigest(),'writtenPcmSha256':observed['pcmSha256'],
            'pcmByteIdenticalAtPulseWrite':observed['pcmSha256']==hashlib.sha256(pcm).hexdigest() and observed['pcmBytes']==len(pcm),
            'initialTargetMs':220,'underflowsDuringInput':underflows,'reserveGrowth':growth,'longOutputBlocks':blocked,
            'allFramesSupplied':len(writes)==SECONDS*50,'producerFrames':writes,'observer':observed,
            'pipe':{'beforeBytes':pipe_before,'actualBytes':pipe_after,'resizeErrno':pipe_error},
            'producerMaximumWriteMs':max_write_ms,'producerMaximumLatenessMs':max_late_ms,
            'producerMaximumNominalLatenessMs':max_nominal_late_ms,'producerMaximumCompletedWriteGapMs':max_gap_ms,
            'plannedJitter':planned,'callbackErrors':callbacks,'recordingOriginSamples':origin_samples,
            'speech':words_in_monitor(root/'monitor.pcm',words,starts,origin_samples),
            'exactSpokenPcm':exact_words,'spokenContent':content,'nativePauses':native_pauses,
            'nativePauseTotalMs':sum(x['pauseMs'] or 0 for x in native_pauses),
            'nativePauseMaxMs':max((x['pauseMs'] or 0 for x in native_pauses),default=0),
            'scope':'Private null sink, synthetic speech, no network/device. Controlled arrival gaps are not a WAN acceptance claim.'}
    # Global lateness is retained separately from each injection's strict validity.
    result['controlledInputScheduleValid']=(pipe_after>=65536 and max_write_ms<20
        and max_late_ms<20 and observed['dropped']==0 and not callbacks
        and all(x['scheduleValid'] for x in planned))
    result['inputScheduleNote']='Completed writes, both nominal and deliberate deadlines, are recorded. Invalid scheduling never becomes a passing application result.'
    result['latencyNote']='Phrase delay is relative to the monitor offset, not physical speaker latency. Capacity is not assumed to be actual buffered lead.'
    result['underflowsBeforeSeed']=[e for e in underflows if e['ns']/1e9-start<INTERVENTIONS[0][0]]
    result['pcmConservation']=len(pcm)-len(actual_pcm)==observed['shortenedBytes']
    result['nativePerformanceAccepted']=False
    result['applicationAcceptance']='not_declared'
    write_json(root/'result.json',result)
    return {k:v for k,v in result.items() if k not in ('producerFrames','observer')}


def exact_speech(source,written,words,starts):
    # Quiet recovery may shorten known silence, but every entire speech segment
    # must occur byte-for-byte, in order, in real pa_stream_write output.
    cursor=0;found=[]
    for at,word in zip(starts,words):
        begin=round(at*RATE)*2;piece=source[begin:begin+len(word)*2]
        offset=written.find(piece,cursor)
        found.append({'sourceStartSeconds':at,'byteIdentical':offset>=0,
                      'writtenSampleIndex':offset//2 if offset>=0 else None})
        if offset>=0:cursor=offset+len(piece)
    return {'allWhole':all(v['byteIdentical'] for v in found),'phrases':found,
            'note':'Full speech plus marker bytes checked, not only three correlation peaks.'}


def preserved_content(source,written,marker,shorten_frame,words,starts):
    """Prove every output byte, permitting cuts only in exact marker-only frames.

    This is stricter for spoken samples than correlation peaks. A word's file
    span can include digital-zero inter-word pauses; those remain disclosed by
    the separate raw whole-span substring metric. No numeric residual tolerance
    is used here. Every non-marker frame must be unchanged and remain in order.
    """
    report={'allNonMarkerFramesUnchanged':False,'wholeSpokenPhrases':0,'expectedPhrases':len(starts),
            'maxAlignmentStates':1,'failedFrame':None,'reason':None,
            'changedFrameRule':'Source frame must byte-equal the exact known pure marker; residual tolerance is zero.'}
    if len(source)!=len(marker) or len(source)%1920 or len(written)>len(source) or len(written)%2:
        report['reason']='invalid_pcm_lengths';return report
    states={0}
    for index in range(len(source)//1920):
        frame=source[index*1920:(index+1)*1920]
        variants=[frame]
        if frame==marker[index*1920:(index+1)*1920]:
            shortened=shorten_frame(frame)
            if 0<len(shortened)<len(frame):variants.append(shortened)
        following=set()
        for offset in states:
            for fragment in variants:
                end=offset+len(fragment)
                if written[offset:end]==fragment:following.add(end)
        report['maxAlignmentStates']=max(report['maxAlignmentStates'],len(following))
        if not following or len(following)>8192:
            report['failedFrame']=index
            report['reason']='no_safe_byte_alignment' if not following else 'alignment_state_bound'
            return report
        states=following
    if len(written) not in states:
        report['reason']='unaccounted_output_bytes';return report
    report['allNonMarkerFramesUnchanged']=True
    report['wholeSpokenPhrases']=len(starts)
    report['reason']='every_output_byte_accounted_for'
    return report


def compare(results):
    baseline,candidate=results['baseline'],results['candidate']
    b=next(x for x in baseline['plannedJitter'] if x['label']=='protected-repeat')
    c=next(x for x in candidate['plannedJitter'] if x['label']=='protected-repeat')
    known_negative=any(x['sourceStartSeconds']==11 and not x['byteIdentical']
                       for x in baseline['exactSpokenPcm']['phrases'])
    negative_control=known_negative and not baseline['spokenContent']['allNonMarkerFramesUnchanged']
    quality=(candidate['spokenContent']['allNonMarkerFramesUnchanged']
             and candidate['spokenContent']['wholeSpokenPhrases']==candidate['spokenContent']['expectedPhrases']==10
             and all(r['pcmConservation'] and r['speech']['allThreePartsFound']
                     and not r['callbackErrors'] for r in results.values()))
    measurement=all(r['controlledInputScheduleValid'] and not r['underflowsBeforeSeed'] for r in results.values())
    actual_levels=b['actualBufferBefore'] is not None and c['actualBufferBefore'] is not None
    if actual_levels:
        actual_levels=b['actualBufferBefore']['target']==220 and c['actualBufferBefore']['target']>=420
    improvement=bool(b['underflows']) and not c['underflows']
    # Acceptance requires absolute protection, not an incidental baseline failure.
    # The known baseline speech mutation remains a separate mandatory control.
    protected_without_underflow=not c['underflows']
    counts={k:len(v['underflowsDuringInput']) for k,v in results.items()}
    no_count_regression=counts['candidate']<=counts['baseline']
    protected_word=next((x for x in candidate['speech'].get('words',[]) if x['sourceStartSeconds']==37.2),None)
    protected_intact=bool(protected_word and protected_word['minimumCorrelation']>=.8
                         and protected_word['partStartSpreadMs']<=120)
    return {'measurementValid':measurement,'baselineKnownSpeechMutationReproduced':negative_control,
            'allCandidateSpokenContentPreserved':quality,'actualDifferentReserveBeforeRepeat':actual_levels,
            'baselineProtectedRepeatUnderruns':len(b['underflows']),'candidateProtectedRepeatUnderruns':len(c['underflows']),
            'fewerPreventableUnderruns':improvement,'strictImprovementObserved':improvement,
            'protectedRepeatWithoutUnderflow':protected_without_underflow,'totalUnderflowsDuringInput':counts,
            'noTotalUnderflowCountRegression':no_count_regression,'protectedWordIntact':protected_intact,
            'pauseTotalsMs':{k:v['nativePauseTotalMs'] for k,v in results.items()},
            'pauseMaximaMs':{k:v['nativePauseMaxMs'] for k,v in results.items()},
            'passed':bool(measurement and negative_control and quality and actual_levels and protected_without_underflow
                          and no_count_regression and protected_intact),
            'scope':'Combined conservative speech-preservation and failed-decay-history regression. Candidate protected-repeat requires zero underflows; a strict reduction is reported separately. Raw whole-span identity remains separate. Seed/first-failed-decay/750ms holes remain reported, not required to disappear.'}


def main(args):
    if sys.platform!='linux':raise RuntimeError('Native experiment requires Linux')
    if not os.environ.get('DBUS_SESSION_BUS_ADDRESS'):raise RuntimeError('Run under dbus-run-session for a private audio session')
    if not args.artifacts.is_absolute():raise ValueError('Artifacts must be an absolute new path')
    parent=args.artifacts.parent
    st=parent.lstat()
    if parent.is_symlink() or not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.geteuid() or st.st_mode&0o022:
        raise ValueError('Artifacts parent must be owned and not group/world writable')
    if args.artifacts.exists() or args.artifacts.is_symlink():raise RuntimeError('Artifacts directory already exists')
    hashes=verify_sources(args.baseline,args.candidate)
    args.artifacts.mkdir(mode=0o700);private(args.artifacts)
    pcm,words,starts=speech_source();(args.artifacts/'source.pcm').write_bytes(pcm)
    report={'schema':'altnet-native-reserve-replay-v1','baselineCommit':'845091b625a6d7dec01e199ef91ae81b5573b063',
            'inputs':hashes,'cases':{},'completed':False,'accepted':False,'errorType':None,
            'plan':[{'holdAtSeconds':a,'gapMs':g*1000,'label':label} for a,g,label in INTERVENTIONS]}
    try:
        for case,source in (('baseline',args.baseline),('candidate',args.candidate)):
            report['cases'][case]=run_one(source,case,args.artifacts/case,pcm,words,starts)
            print(json.dumps({'complete':case,'rawWholeSpanByteIdentical':report['cases'][case]['exactSpokenPcm']['allWhole'],
                              'nonMarkerSpeechBytesPreserved':report['cases'][case]['spokenContent']['allNonMarkerFramesUnchanged']}),flush=True)
        report['comparison']=compare(report['cases']);report['completed']=True
        report['accepted']=report['comparison']['passed']
    except BaseException as error:
        report['errorType']=type(error).__name__
        raise
    finally:
        write_json(args.artifacts/'summary.json',report)
    return 0 if report['accepted'] else 1


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--player',action='store_true')
    parser.add_argument('--source',type=Path);parser.add_argument('--report',type=Path)
    parser.add_argument('--baseline',type=Path,default=Path(__file__).with_name('fixtures')/'reserve-replay-baseline/air_playout.py')
    parser.add_argument('--candidate',type=Path,default=ROOT/'browser/tor-browser/linux/air_playout.py')
    parser.add_argument('--artifacts',type=Path)
    opts=parser.parse_args()
    if opts.player:player(opts)
    else:
        if opts.artifacts is None:parser.error('--artifacts is required')
        sys.exit(main(opts))
