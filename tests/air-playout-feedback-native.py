"""Реальный Pulse/IPC: заполненный вывод, уменьшение резерва и настоящий underrun.

Запускать только на Linux под private dbus-run-session. Аппаратные устройства,
сеть и установленная копия продукта не используются. Это отдельная проверка
feedback; прежние native PCM/latency/recovery критерии выполняются независимо.
"""
import argparse
import asyncio
from contextlib import ExitStack
import ctypes as C
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import runpy
import signal
import struct
import subprocess
import sys
import time
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
NATIVE=ROOT/'browser/tor-browser/linux'
RATE, FRAME, SECONDS = 48000, 1920, 32
WIRE=struct.Struct('!4sIQQQQQQ')
GAP_AT, GAP_SECONDS=24.,2.5


def require(value, code):
    if not value:raise ValueError(code)


def save(path, value):
    with path.open('x',encoding='utf-8',newline='\n') as f:
        json.dump(value,f,indent=2,allow_nan=False);f.write('\n')


def module(name, path):
    spec=importlib.util.spec_from_file_location(name,path)
    value=importlib.util.module_from_spec(spec);spec.loader.exec_module(value)
    return value


def private(path):
    path.mkdir(mode=0o700)
    require(not path.is_symlink() and path.stat().st_uid==os.geteuid()
        and path.stat().st_mode&0o077==0,'owned-private-directory')


def observed_player(root, sink, enabled):
    """Только исходный LONG seed и наблюдение, как existing air-native-recovery."""
    import resource
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    ap=module('feedback_native_subject',NATIVE/'air_playout.py')
    original_reserve,original_library,original_report=ap.Reserve,ap.library,ap.report
    events=[];written=bytearray();refs=[];ready=False
    def event(kind,**values):
        require(len(events)<256,'native-event-quota')
        events.append({'kind':kind,'ns':time.monotonic_ns(),**values})
    class InitiallyLong(original_reserve):
        def __init__(self):
            super().__init__();self.target=ap.LONG;self.stable_since=time.monotonic()
    class Library:
        def __init__(self):self.real=original_library()
        def __getattr__(self,name):return getattr(self.real,name)
        def pa_stream_connect_playback(self,stream,sink,attr,flags,volume,sync):
            initial=ap.attributes(ap.LONG)
            return self.real.pa_stream_connect_playback(stream,sink,C.byref(initial),flags,volume,sync)
        def pa_stream_set_underflow_callback(self,stream,callback,user):
            @ap.Notify
            def notice(s,u):
                event('underflow');callback(s,u)
            refs.append(notice)
            return self.real.pa_stream_set_underflow_callback(stream,notice,user)
        def pa_stream_write(self,stream,data,count,*args):
            code=self.real.pa_stream_write(stream,data,count,*args)
            if code==0:
                require(len(written)+count<=8<<20,'written-pcm-quota')
                written.extend(C.string_at(data,count))
            return code
    def reported(index,target,actual):
        nonlocal ready
        event('buffer',stream=index,targetMs=ap.LONG if not ready else target,
              actualMs=actual,initialSeed=not ready)
        original_report(index,target,actual)
        if not ready:
            ready=True;save(root/'ready.json',{'ready':True,'ns':time.monotonic_ns()})
    try:
        with patch.object(ap,'Reserve',InitiallyLong),patch.object(ap,'library',Library),patch.object(ap,'report',reported):
            ap.play(sink,feedback=enabled)
    finally:
        with(root/'written.pcm').open('xb')as f:f.write(written)
        save(root/'player.json',{'events':events,'writtenBytes':len(written),
             'writtenSha256':hashlib.sha256(written).hexdigest(),'feedbackEnabled':enabled})


async def wait_ready(path, child):
    deadline=time.monotonic()+6
    while not path.exists():
        require(child.poll() is None,'player-exited-before-ready')
        require(time.monotonic()<deadline,'player-ready-timeout')
        await asyncio.sleep(.02)
    require(json.loads(path.read_bytes()).get('ready')is True,'player-ready-shape')


async def exercise(voice, root, pcm, monitor):
    packets=[];samples=[];wire=bytearray();arrivals=[];ticks=[];source_marks={}
    output=None;heartbeat=None;sampling=None;consumer=None;stopped=False
    old_start=voice.start_audio;old_feed=voice.PlayerFeedback.feed
    def observed_start(options,recording):
        if not recording:
            require('--feedback'in options and options[-1]=='speakers','actual-feedback-child-argv')
            options=[sys.executable,'-IB',__file__,'--_player',str(root),'--feedback','speakers']
        return old_start(options,recording)
    def observed_feed(self,data,now_ns):
        require(len(wire)+len(data)<=1<<20,'feedback-wire-quota')
        require(len(arrivals)<4000,'feedback-arrival-quota')
        arrivals.append([now_ns,len(data)])
        wire.extend(data);return old_feed(self,data,now_ns)
    async def clock():
        while True:
            require(len(ticks)<4000,'timer-quota')
            ticks.append(time.monotonic_ns());await asyncio.sleep(.02)
    async def sample():
        while True:
            require(len(samples)<4000,'sample-quota')
            now=time.monotonic()
            samples.append([round(now*1e9),output.reserve_feedback(started_at,0,now),
                            output.reserve_feedback(started_at,400,now),
                            reserve.feedback_ms(now),reserve.runs[0],
                            round(reserve.started_at*1e9),int(reserve.started)])
            await asyncio.sleep(.02)
    with patch.object(voice,'start_audio',observed_start),patch.object(voice.PlayerFeedback,'feed',observed_feed):
        try:
            output=voice.Pulse()
            await wait_ready(root/'ready.json',output.playback)
            deadline=time.monotonic()+6
            while monitor.tell()<RATE//2:
                require(time.monotonic()<deadline,'monitor-not-clocked');await asyncio.sleep(.02)
            first_sample=monitor.tell()//2
            start_ns=time.monotonic_ns();started_at=start_ns/1e9
            ready_pcm=asyncio.Queue(maxsize=42)
            reserve=voice.PlayoutReserve(output.reserve_feedback)
            async def consume():
                for index in range(len(pcm)//FRAME):
                    frame=await ready_pcm.get()
                    reserve.taking(frame)
                    before=time.monotonic_ns()
                    if index%50==0:source_marks[index//50]=(before-start_ns)/1e9
                    await output.play(frame,video=True,start=False)
                    reserve.submitted(time.monotonic(),voice.VIDEO_PLAYOUT_RESERVE)
                    packets.append([index,before,time.monotonic_ns()])
            consumer=asyncio.create_task(consume())
            heartbeat=asyncio.create_task(clock());sampling=asyncio.create_task(sample())
            for index in range(len(pcm)//FRAME):
                due=start_ns+index*20_000_000
                if index==round(GAP_AT*50):
                    await asyncio.sleep(max(0,(due-time.monotonic_ns())/1e9)+GAP_SECONDS)
                else:await asyncio.sleep(max(0,(due-time.monotonic_ns())/1e9))
                frame=pcm[index*FRAME:(index+1)*FRAME]
                await ready_pcm.put(frame)
                reserve.arriving(time.monotonic());reserve.queued(frame)
            await consumer
            feed_end=time.monotonic_ns()
            # Проверка свежести на собственном child после измерения речи.
            # Никакие данные не отправляются, пока child остановлен.
            before_stop=output.reserve_feedback(started_at,400,time.monotonic())
            os.kill(output.playback.pid,signal.SIGSTOP);stopped=True
            await asyncio.sleep(.26)
            stale=output.reserve_feedback(started_at,400,time.monotonic())
            os.kill(output.playback.pid,signal.SIGCONT);stopped=False
            await asyncio.sleep(1.0)
            output.playback.stdin.close()
            await asyncio.wait_for(asyncio.to_thread(output.playback.wait),4)
            eof=output.reserve_feedback(started_at,400,time.monotonic())
            child_exit=output.playback.returncode
            await asyncio.sleep(.25)
            output.close()
            closed=output.reserve_feedback(started_at,400,time.monotonic())
        finally:
            if output is not None:
                if stopped and output.playback is not None and output.playback.poll()is None:
                    os.kill(output.playback.pid,signal.SIGCONT)
                output.close()
            for task in (sampling,heartbeat,consumer):
                if task is not None:task.cancel()
            await asyncio.gather(*(t for t in (sampling,heartbeat,consumer)if t is not None),return_exceptions=True)
            with(root/'feedback.bin').open('xb')as f:f.write(wire)
            save(root/'feedback-arrivals.json',arrivals)
            save(root/'feedback-samples.json',samples);save(root/'input.json',packets);save(root/'timer.json',ticks)
    return {'startNs':start_ns,'feedEndNs':feed_end,'firstMonitorSample':first_sample,
        'sourceDeliverySeconds':source_marks,'beforeStopReserveWith400MsQueue':before_stop,
        'staleReserveWith400MsQueue':stale,'eofReserveWith400MsQueue':eof,
        'closedReserveWith400MsQueue':closed,'childExit':child_exit}


def analyse(root, meta, pcm, word, positions, recovery):
    import numpy as np
    player=json.loads((root/'player.json').read_bytes())
    samples=json.loads((root/'feedback-samples.json').read_bytes())
    ticks=json.loads((root/'timer.json').read_bytes())
    data=(root/'feedback.bin').read_bytes()
    require(len(data)%WIRE.size==0,'partial-wire-tail')
    frames=[WIRE.unpack_from(data,n)for n in range(0,len(data),WIRE.size)]
    require(frames and len(frames)<=2000,'feedback-record-bound')
    parser=module('feedback_verify_voice',NATIVE/'voice_transport.py').PlayerFeedback()
    # Реальный parser повторно проверяет сохранённые bytes с соответствующим clock.
    for row in frames:parser.feed(WIRE.pack(*row),row[3])
    require(not parser.failed,'saved-wire-parser-rejected')
    buffers=[e for e in player['events']if e['kind']=='buffer']
    levels=[]
    for e in buffers:
        if not levels or levels[-1]!=e['targetMs']:levels.append(e['targetMs'])
    underflows=[e['ns']for e in player['events']if e['kind']=='underflow']
    origin=meta['startNs'];gap=origin+int(GAP_AT*1e9)
    steady_underflows=[t for t in underflows if origin+1e9<=t<gap]
    starved=[t for t in underflows if gap<=t<=gap+int((GAP_SECONDS+1)*1e9)]
    protected=[]
    for u in starved:
        observed=[s for s in samples if u+200_000_000<=s[0]<u+2_000_000_000]
        protected.append({'underflowNs':u,'samples':len(observed),'allZeroDespite400MsQueue':bool(observed)and all(s[2]==0 for s in observed)})
    native_counter_verified=(max(x[6]for x in frames)<=len(underflows)
        and all(any(x[6]>0 and 0<=x[5]-u<=200_000_000 for x in frames)for u in starved))
    downsteps=[e for e in buffers if not e['initialSeed'] and e['targetMs']in(420,220)and e['ns']<gap]
    reductions=[]
    for e in downsteps:
        # После native callback есть не больше200ms на первую подтверждённую запись.
        ss=[s for s in samples if e['ns']+200_000_000<=s[0]<e['ns']+1_500_000_000]
        reductions.append({'targetMs':e['targetMs'],'samples':len(ss),
          'actualFeedbackNeverZero':bool(ss)and all(s[3] is not None and s[3]>0 for s in ss),
          'minimumActualQueuedFrames':min((s[4]for s in ss),default=None),
          'minNativeOnlyMs':min((s[1]for s in ss),default=None)})
    written=(root/'written.pcm').read_bytes();full_word=word.astype('<i2').tobytes();at=0;exact=0
    for _ in positions:
        found=written.find(full_word,at)
        if found<0:break
        exact+=1;at=found+len(full_word)
    # Известные времена доставки целых фраз, не поиск отдельного лага для частей.
    delivered=[meta['sourceDeliverySeconds'][p]for p in positions]
    raw=np.fromfile(root/'monitor.pcm','<i2').astype(float)
    speech=recovery['speech_checks'](raw,word,delivered,meta['firstMonitorSample'])
    timer_gaps=[(b-a)/1e6 for a,b in zip(ticks,ticks[1:]) if b<=meta['feedEndNs']]
    intervals=[(b[3]-a[3])/1e6 for a,b in zip(frames,frames[1:])]
    reasons=[]
    checks={'levels700420220':levels[:3]==[700,420,220],'nativeTwoDownsteps':len(reductions)>=2,
      'steadyNoUnderflows':not steady_underflows,'noFalseStarvationDuringDownsteps':bool(reductions)and all(x['actualFeedbackNeverZero']for x in reductions),
      'actualStarvationObserved':bool(starved),'actualUnderflowGuard':bool(protected)and all(x['allZeroDespite400MsQueue']for x in protected),
      'actualUnderflowTelemetry':native_counter_verified,
      'allExactSpokenBytes':exact==len(positions),'allThreeParts':len(speech)==len(positions)and all(x['whole']for x in speech),
      'timerValid':max(timer_gaps,default=1e9)<=180,'staleFailsClosed':meta['beforeStopReserveWith400MsQueue']>=400 and meta['staleReserveWith400MsQueue']==0,
      'eofAndCloseFailClosed':meta['eofReserveWith400MsQueue']==meta['closedReserveWith400MsQueue']==0,
      'childExitClean':meta['childExit']==0,'boundedFeedbackRate':min(intervals,default=0)>=39.}
    return {'schema':'altnet-playout-feedback-native-v1','passed':all(checks.values()),'checks':checks,'fixtureSeedOnly':True,
      'sourceSha256':hashlib.sha256(pcm).hexdigest(),'writtenSha256':player['writtenSha256'],
      'sourceBytes':len(pcm),'writtenBytes':len(written),'exactSpoken':exact,'expectedSpoken':len(positions),
      'speech':speech,'underflowsNs':underflows,'steadyUnderflowsNs':steady_underflows,'protectedIntervals':protected,
      'reductions':reductions,'requestedLevelsMs':levels,'bufferEvents':buffers,'feedbackRecords':len(frames),
      'minimumFeedbackIntervalMs':min(intervals,default=None),'timerMaxGapMs':max(timer_gaps,default=None),**meta,
      'scope':'Private null sink; new feedback only. Existing native PCM/latency gates remain separate. No WAN/physical acceptance.'}


def legacy_smoke(root, room):
    private(root)
    pcm=bytes((index*73+index//13)%256 for index in range(100*FRAME))
    with ExitStack()as stack:
        log=stack.enter_context((root/'player.log').open('xb'))
        proc=room['child'](stack,[sys.executable,'-IB',__file__,'--_player',str(root),'speakers'],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=log)
        output,_=proc.communicate(b''.join(b'\x01'+pcm[i:i+FRAME]for i in range(0,len(pcm),FRAME)),timeout=8)
        written=(root/'written.pcm').read_bytes()
        value={'passed':proc.returncode==0 and output==b'' and written==pcm,'exitCode':proc.returncode,
               'stdoutBytes':len(output),'allPcmWrittenExactly':written==pcm}
    save(root/'result.json',value);return value


def execute(root):
    sys.path.insert(0,str(NATIVE))
    import voice_transport as voice
    recovery=runpy.run_path(str(Path(__file__).with_name('air-native-recovery.py')))
    room=runpy.run_path(str(Path(__file__).with_name('ubuntu-voice-room.py')))
    pcm,word,positions=recovery['speech_source'](Path('/usr/share/sounds/alsa/Rear_Right.wav'),SECONDS)
    with(root/'source.pcm').open('xb')as f:f.write(pcm)
    word_bytes=word.astype('<i2').tobytes()
    with(root/'word.pcm').open('xb')as f:f.write(word_bytes)
    save(root/'source-index.json',{'rate':RATE,'seconds':SECONDS,'frameBytes':FRAME,
        'positionsSeconds':positions,'wordBytes':len(word_bytes),
        'wordSha256':hashlib.sha256(word_bytes).hexdigest()})
    source_hashes={name:hashlib.sha256((NATIVE/name).read_bytes()).hexdigest()
        for name in ('air_playout.py','voice_transport.py')}
    result={'passed':False,'schema':'altnet-playout-feedback-native-v1'}
    try:
        with ExitStack()as stack:
            stack.enter_context(room['sound'](root))
            log=stack.enter_context((root/'monitor.log').open('xb'))
            stream=stack.enter_context((root/'monitor.pcm').open('xb'))
            monitor=room['child'](stack,['parec','--device=speakers.monitor','--raw','--rate=48000',
                '--channels=1','--format=s16le','--latency-msec=20'],stdout=stream,stderr=log)
            meta=asyncio.run(asyncio.wait_for(exercise(voice,root,pcm,stream),55))
            save(root/'session.json',meta)
            monitor.terminate();monitor.wait(3)
            result=analyse(root,meta,pcm,word,positions,recovery)
            legacy=legacy_smoke(root/'legacy',room);result['legacyNoFlag']=legacy
            result['passed']=result['passed']and legacy['passed']
    except Exception as error:
        result.update(passed=False,errorType=type(error).__name__)
    finally:
        result['moduleSha256']=source_hashes
        save(root/'result.json',result)
    print(json.dumps({'passed':result['passed'],'checks':result.get('checks'),'errorType':result.get('errorType')}))
    return 0 if result['passed']else 1


def main():
    if sys.argv[1:]==['--self-test']:
        return self_test()
    if '--_player'in sys.argv:
        index=sys.argv.index('--_player');root=Path(sys.argv[index+1])
        try:
            observed_player(root,sys.argv[-1],'--feedback'in sys.argv)
            return 0
        except Exception:
            import traceback
            with(root/'child.stderr.log').open('x',encoding='utf-8')as log:traceback.print_exc(file=log)
            return 1
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--artifacts',type=Path,required=True)
    args=p.parse_args()
    require(sys.platform=='linux','Linux-required')
    require(bool(os.environ.get('DBUS_SESSION_BUS_ADDRESS')),'private-dbus-run-session-required')
    root=args.artifacts.absolute();require(not root.exists(),'refuse-existing-artifacts');private(root)
    for name in ('ALTNET_AIR_TRACE','ALTNET_AIR_CAMERA_TRACE','ALTNET_AIR_DIAGNOSTICS'):os.environ.pop(name,None)
    return execute(root)


def self_test():
    """Только отрицательные контроли анализатора; не native/Pulse доказательство."""
    import ast
    import math
    import tempfile
    import unittest
    from types import SimpleNamespace
    import numpy as np
    source=ast.parse((NATIVE/'voice_transport.py').read_text(encoding='utf-8'))
    cls=next(n for n in source.body if isinstance(n,ast.ClassDef)and n.name=='PlayerFeedback')
    ns={'math':math,'PLAYOUT_FEEDBACK':WIRE,'PLAYOUT_FEEDBACK_MAX_AGE_NS':200_000_000}
    exec(compile(ast.Module(body=[cls],type_ignores=[]),'<actual-player-feedback>','exec'),ns)
    class Checks(unittest.TestCase):
        def case(self,change=None):
            with tempfile.TemporaryDirectory(prefix='air-feedback-accept-')as directory:
                root=Path(directory);origin=1_000_000_000;u=origin+25_000_000_000
                word=np.array([100,300,-200,75],dtype='<i2');positions=[1,5]
                written=word.tobytes()*2
                events=[{'kind':'buffer','ns':origin+sec*1_000_000_000,'targetMs':level,'actualMs':level-50,'initialSeed':sec==0}
                    for sec,level in ((0,700),(8,420),(16,220))]+[{'kind':'underflow','ns':u}]
                samples=[[origin+i*20_000_000,200,0 if 1250<=i<1350 else 600,400,10]for i in range(1601)]
                meta={'startNs':origin,'feedEndNs':origin+32_000_000_000,'firstMonitorSample':0,
                    'sourceDeliverySeconds':{1:1,5:5},'beforeStopReserveWith400MsQueue':600,
                    'staleReserveWith400MsQueue':0,'eofReserveWith400MsQueue':0,'closedReserveWith400MsQueue':0,'childExit':0}
                context={'events':events,'samples':samples,'written':written,'meta':meta}
                if change:change(context)
                written=context['written'];save(root/'player.json',{'events':events,'writtenBytes':len(written),'writtenSha256':hashlib.sha256(written).hexdigest()})
                save(root/'feedback-samples.json',samples);save(root/'timer.json',[origin+i*20_000_000 for i in range(1601)])
                (root/'feedback.bin').write_bytes(b''.join(WIRE.pack(b'APF1',1,i,t,200000,at,count,0)
                    for i,t,at,count in ((1,origin+2_000_000_000,0,0),(2,origin+2_040_000_000,0,0),(3,u+40_000_000,u,1))))
                (root/'written.pcm').write_bytes(written);(root/'monitor.pcm').write_bytes(written)
                recovery={'speech_checks':lambda *args:[{'whole':True},{'whole':True}]}
                with patch.dict(analyse.__globals__,module=lambda *args:SimpleNamespace(PlayerFeedback=ns['PlayerFeedback'])):
                    return analyse(root,meta,word.tobytes()*2,word,positions,recovery)
        def test_valid_synthetic_analysis(self):self.assertTrue(self.case()['passed'])
        def test_false_starvation_after_resize_rejected(self):
            def change(c):c['samples'][420][3]=0
            self.assertFalse(self.case(change)['checks']['noFalseStarvationDuringDownsteps'])
        def test_missing_actual_underrun_rejected(self):
            def change(c):c['events'].pop()
            self.assertFalse(self.case(change)['checks']['actualStarvationObserved'])
        def test_missed_two_second_guard_rejected(self):
            def change(c):c['samples'][1270][2]=400
            self.assertFalse(self.case(change)['checks']['actualUnderflowGuard'])
        def test_missing_spoken_bytes_rejected(self):
            def change(c):c['written']=c['written'][:8]
            self.assertFalse(self.case(change)['checks']['allExactSpokenBytes'])
        def test_stale_nonzero_rejected(self):
            def change(c):c['meta']['staleReserveWith400MsQueue']=400
            self.assertFalse(self.case(change)['checks']['staleFailsClosed'])
    outcome=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Checks))
    return 0 if outcome.wasSuccessful()else 1


if __name__=='__main__':raise SystemExit(main())
