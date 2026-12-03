"""Bounded real child + installed send/broadcast/Opus path, no device capture."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import signal
import struct
import sys
import time
from types import SimpleNamespace

import numpy as np

TESTS=Path(__file__).resolve().parent
FIXTURE=TESTS/'fixtures/strong-pilot'
INPUTS=TESTS/'qa-strong-inputs'
SHA=lambda data:hashlib.sha256(data).hexdigest()


def load(name):return runpy.run_path(str(INPUTS/name))


def inputs(work):
    gate=load('air-noise-gate.py');harness=load('air-noise-offline.py');head=load('air-noise-headroom.py')
    core=load('air-noise-reference.py');probe=load('external-air-av-probe.py')
    manifest=json.loads((INPUTS/'fixtures/air-noise-manifest.json').read_bytes())
    refs=json.loads((INPUTS/'fixtures/air-noise-dpdfnet-full56-reference.json').read_bytes())
    speakers,noises,plan=gate['corpus'](SimpleNamespace(speech_dir=Path('/usr/share/sounds/alsa'),keyboards_dir=work/'keyboards'),harness,manifest,probe,head)
    assert plan['commonScale']==refs['commonScale']
    ref=refs['cases'][22]
    raw_words=speakers[ref['speaker']]
    clean=(head['clean_source'](raw_words,ref['voiceScale'],ref['offsetSamples'])*plan['commonScale']).astype('<i2')
    noise=head['repeated_noise'](noises[ref['keyboard']],ref['offsetSamples'])*plan['commonScale']
    noisy=(head['clean_source'](raw_words,ref['voiceScale'],ref['offsetSamples'])*plan['commonScale']+noise).astype('<i2')
    gate['verify_inputs'](clean,noisy,ref)
    return core,probe,[w[::3] for w in raw_words],clean,noisy,noise,ref


def prepare_native(work):
    native=work/'native';native.mkdir(mode=0o700)
    for path in FIXTURE.glob('*.py'):shutil.copyfile(path,native/path.name)
    lib=TESTS.parent/'browser/tor-browser/linux/rnnoise/librnnoise.so'
    assert SHA(lib.read_bytes())=='1456306983a5d9ea2846e9d817738420db7e20340216547375ffdd4f773966b5'
    (native/'rnnoise').mkdir();shutil.copyfile(lib,native/'rnnoise/librnnoise.so')
    os.link(work/'dpdfnet2_48khz_hr.onnx',native/'dpdfnet2_48khz_hr.onnx')
    sys.path.insert(0,str(native))
    return native,runpy.run_path(str(native/'voice_transport.py')),runpy.run_path(str(native/'voice_transport.baseline.py'))


async def exercise(name, api, native, pcm, output, *, room_path, speech_budget, fail_at=None, late=False, modes=None):
    from air_noise_worker import NoiseWorker
    from air_strong import StrongPipeline
    class DelayedStart(NoiseWorker):
        async def preload(self):
            # Controlled setup delay, not model CPU performance evidence.
            await asyncio.sleep(2.)
            return await super().preload()
    factory=DelayedStart if late else NoiseWorker
    worker=factory([sys.executable,'-IB',str(native/'air_dpdf_ceiling.py')],delay_samples=2880)
    session=api['Session'](strong_factory=lambda factory:StrongPipeline(factory,worker))
    session.noise.configure('strong');session.phase='connected'
    if not late:assert await session.noise.preload()
    count=len(pcm)//1920
    encoded=[];decoded=[];processed=[];hints=[];status=[];durations=[];timings=[]
    ready=asyncio.Event();finished=asyncio.Event();pending=asyncio.Event()
    index=0;begin=time.monotonic();loading=None
    class Capture:
        async def read(self):
            nonlocal index,loading
            if index==count:
                finished.set();await pending.wait();raise AssertionError('Fixture unblocked after end')
            await asyncio.sleep(max(0.,begin+index*.020-time.monotonic()))
            if modes and index in modes:session.noise.configure(modes[index])
            if fail_at is not None and index==fail_at:
                assert worker.ready and worker.process_handle is not None
                os.kill(worker.process_handle.pid,signal.SIGSTOP)
            result=pcm[index*1920:(index+1)*1920];index+=1
            return result
        def mute(self):pass
    session.devices=Capture()
    original_process=session.noise.process
    async def observed_process(record,active):
        started=time.monotonic();result=await original_process(record,active)
        durations.append(1000*(time.monotonic()-started))
        if result is not None:
            processed.append(result[0]);hints.append(result[1]);status.append(session.noise.status())
        return result
    session.noise.process=observed_process
    decoder=api['Opus'](speech_budget=speech_budget)
    class Writer:
        def write(self,data):
            offset=0
            while offset<len(data):
                size=struct.unpack_from('!H',data,offset)[0];offset+=2
                packet=data[offset:offset+size];offset+=size
                assert len(packet)==size and 0<size<=(64 if speech_budget else api['MAX_PACKET'])
                encoded.append(packet);decoded.append(decoder.decode(packet));timings.append(time.monotonic()-begin)
            assert offset==len(data)
            if len(encoded)==count:ready.set()
        async def drain(self):await asyncio.sleep(0)
    codec=None;tasks=[]
    try:
        if room_path:
            room=api['Room'](session,([({'selfName':'synthetic'},)],b''));session.room=room
            queue=asyncio.Queue(maxsize=28);meter=api['Meter']();meter.distant_video=speech_budget
            room.members['synthetic']=('synthetic',meter,queue);room.ready.set()
            tasks=[asyncio.create_task(room.broadcast()),asyncio.create_task(room.transmit(Writer(),queue,meter))]
        else:
            codec=api['Opus'](speech_budget=speech_budget)
            tasks=[asyncio.create_task(session.send(Writer(),codec))]
        gate=asyncio.create_task(ready.wait())
        done,_=await asyncio.wait([gate,*tasks],timeout=count*.020+15,return_when=asyncio.FIRST_COMPLETED)
        for task in tasks:
            if task in done:task.result();raise AssertionError('Audio task ended before all records')
        assert gate in done and gate.result()
        gate.cancel();await asyncio.gather(gate,return_exceptions=True)
        await asyncio.wait_for(finished.wait(),1)
        rss=None
        if worker.process_handle is not None:
            try:
                for line in Path(f'/proc/{worker.process_handle.pid}/status').read_text().splitlines():
                    if line.startswith('VmHWM:'):rss=int(line.split()[1])
            except FileNotFoundError:pass
        assert len(processed)==len(decoded)==len(hints)==count
        assert all(len(x)==1920 for x in processed+decoded)
        if fail_at is not None:
            assert worker.failed and all(not x for x in hints[fail_at:])
            assert all(x['backend']=='rnnoise-fallback' for x in status[fail_at:])
            old=api['MicrophoneFilter']();old.configure('strong')
            try:rn=[old.process(pcm[i*1920:(i+1)*1920]) for i in range(count)]
            finally:old.reset()
            aligned=[bytes(1920)]*2+rn[:-2]
            assert processed[fail_at:]==aligned[fail_at:]
        if late:
            assert worker.ready and not worker.failed
            assert not any(hints[:100])
            assert status[-1]['safePauseStarts']==1 and any(hints)
        elif fail_at is None:
            assert worker.ready and not worker.failed and any(hints)
        for suffix,frames in (('processed',processed),('decoded',decoded)):
            (output/(name+'-'+suffix+'.pcm')).write_bytes(b''.join(frames))
        result=dict(name=name,path='Room.broadcast/transmit' if room_path else 'Session.send',frames=count,
            codecBudget='distant-video-20000/64' if speech_budget else 'ordinary-Opus-default/1275',
            sourceSha256=SHA(pcm),processedSha256=SHA(b''.join(processed)),decodedSha256=SHA(b''.join(decoded)),
            packetSha256=SHA(b''.join(struct.pack('!H',len(x))+x for x in encoded)),
            maxPacketBytes=max(map(len,encoded)),processMaxMs=max(durations),processP95Ms=float(np.percentile(durations,95)),
            ownedWorkerMaxRssKiB=rss,forcedTimeout=fail_at is not None,latePreload=late,
            fallbackExactAlignedStockRNRecords=count-fail_at if fail_at is not None else None,
            controlledPreloadDelaySeconds=2. if late else 0.,
            opusMusicRecords=sum(hints),framesWithFallback=sum(x['backend']=='rnnoise-fallback' for x in status),
            hints=hints,modeTransitions=modes or {},statusTransitions=[dict(frame=i,**x) for i,x in enumerate(status) if i==0 or x!=status[i-1]],
            elapsedSeconds=time.monotonic()-begin,emitMaxGapMs=max(np.diff(timings))*1000)
    finally:
        for task in tasks:task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        if loading is not None:
            loading.cancel();await asyncio.gather(loading,return_exceptions=True)
        await session.leave()
        decoder.close()
        if codec:codec.close()
    assert not worker.status()['ownedProcessPending']
    result['ownedWorkerReleased']=True
    return result


def controls(api, pcm, hints, speech_budget):
    codec=api['Opus'](speech_budget=speech_budget);result=[]
    try:
        for i,hint in enumerate(hints):
            codec.strong_hint(hint);result.append(codec.decode(codec.encode(pcm[i*1920:(i+1)*1920])))
    finally:codec.close()
    return np.frombuffer(b''.join(result),'<i2')


async def activation_lifecycle(api,native):
    """Use the real child spawn/reap path; no model during ordinary modes."""
    from air_noise_worker import NoiseWorker
    from air_strong import StrongPipeline
    checks=[]
    for mode in ('off','balanced','music'):
        children=[]
        async def spawn(*args,**kwargs):
            child=await asyncio.create_subprocess_exec(*args,**kwargs)
            children.append(child)
            return child
        worker=NoiseWorker([sys.executable,'-IB',str(native/'air_dpdf_ceiling.py')],delay_samples=2880,spawn=spawn)
        session=api['Session'](strong_factory=lambda factory:StrongPipeline(factory,worker))
        session.phase='connected';session.devices=SimpleNamespace(mute=lambda:None)
        session.noise.configure(mode)
        try:
            for _ in range(8):
                result=await session.filter_microphone(bytes(1920),session.devices,None,session.noise_scope(session.devices))
                assert result is not None
                await asyncio.sleep(.020)
            assert len(children)==0 and session.strong_loading is None
            session.noise.configure('strong')
            loading=session.strong_loading
            assert loading is not None and await asyncio.wait_for(asyncio.shield(loading),6)
            session.noise.configure('strong');session.ensure_strong_preload()
            assert session.strong_loading is loading and len(children)==1 and worker.ready
        finally:
            await session.leave()
        assert len(children)==1 and children[0].returncode is not None
        assert worker.process_handle is None and not worker.status()['ownedProcessPending']
        checks.append(dict(initialMode=mode,ordinarySpawnCount=0,firstStrongSpawnCount=len(children),
                           repeatedSelectionSameTask=True,ownedChildReaped=True))
    return checks


async def revoke_pending(api,native,pcm):
    from air_noise_worker import NoiseWorker
    from air_strong import StrongPipeline
    worker=NoiseWorker([sys.executable,'-IB',str(native/'air_dpdf_ceiling.py')],delay_samples=2880)
    session=api['Session'](strong_factory=lambda factory:StrongPipeline(factory,worker))
    session.noise.configure('strong');session.phase='connected'
    assert await session.noise.preload()
    device=SimpleNamespace(mute=lambda:None)
    session.devices=device
    for i in range(8):
        assert await session.filter_microphone(pcm[i*1920:(i+1)*1920],device,None,session.noise_scope(device)) is not None
    child=worker.process_handle
    assert child is not None and worker.ready
    os.kill(child.pid,signal.SIGSTOP)
    async def read():return pcm[8*1920:9*1920]
    device.read=read
    written=[];draining=asyncio.Event();encodes=[]
    actual=api['Opus'](speech_budget=True)
    class Codec:
        def strong_hint(self,value):actual.strong_hint(value)
        def encode(self,frame):encodes.append(frame);return actual.encode(frame)
    async def drain():draining.set();await asyncio.Event().wait()
    sender=asyncio.create_task(session.send(SimpleNamespace(write=written.append,drain=drain),Codec()))
    try:
        deadline=time.monotonic()+.2
        while not worker.busy:
            assert not sender.done() and time.monotonic()<deadline
            await asyncio.sleep(0)
        session.mute(True)
        await asyncio.wait_for(draining.wait(),.3)
        assert not encodes and written==[b'\0\0']
    finally:
        sender.cancel();await asyncio.gather(sender,return_exceptions=True)
        await session.leave();actual.close()
    assert child.returncode is not None and not worker.status()['ownedProcessPending']
    return dict(actualPendingChild=True,muteRevokedOldRecord=True,encodedOldRecords=len(encodes),
                onlyMutedHeader=True,ownedChildReaped=True)


async def main(work,out):
    assert sys.version_info[:2]==(3,10) and sys.flags.isolated
    assert os.readlink('/proc/self/ns/net')!=(work/'original-namespace').read_text()
    assert not os.environ.get('ALTNET_AIR_TRACE')=='1'
    out.mkdir(mode=0o700)
    core,probe,words,clean,noisy,noise,ref=inputs(work)
    native,api,baseline=prepare_native(work)
    lifecycle=await activation_lifecycle(api,native)
    starts=[1.5+ref['offsetSamples']/48000+j*4 for j in range(9)]
    padded_clean=np.pad(clean,(0,7680)).astype('<i2').tobytes()
    padded_noisy=np.pad(noisy,(0,7680)).astype('<i2').tobytes()
    (out/'clean-source.pcm').write_bytes(padded_clean);(out/'noisy-source.pcm').write_bytes(padded_noisy)
    revoke=await revoke_pending(api,native,padded_clean[72000*2:])
    results=[]
    scenarios=[
        ('ready-noisy',padded_noisy,dict(room_path=True)),
        ('late-clean',padded_clean,dict(room_path=False,late=True)),
        ('timeout-clean',padded_clean,dict(room_path=True,fail_at=878)),
        ('modes-clean',padded_clean,dict(room_path=False,modes={83:'off',283:'balanced',483:'music',683:'strong'}))]
    for label,data,options in scenarios*2:
        speech_budget=len(results)<len(scenarios)
        name=('budget-' if speech_budget else 'ordinary-')+label
        result=await exercise(name,api,native,data,out,speech_budget=speech_budget,**options)
        output=np.frombuffer((out/(name+'-decoded.pcm')).read_bytes(),'<i2')
        # A late activation may add40ms only inside proved digital silence.
        # Construct the expected source clock from the recorded control event,
        # never from acoustic matching or a per-word best-lag search.
        expected_source=np.frombuffer(padded_clean,'<i2').copy()
        expected_starts=list(starts)
        if label=='late-clean':
            transition=next(r for r in result['statusTransitions'] if r['safePauseStarts']==1)
            at=transition['lastSafePauseRecord']*960
            assert transition['frame']==transition['lastSafePauseRecord']
            assert at>=4*960 and not np.any(expected_source[at-4*960:at])
            expected_source=np.r_[expected_source[:at],np.zeros(1920,dtype='<i2'),expected_source[at:-1920]]
            expected_starts=[t+.040 if t>=at/48000 else t for t in starts]
            result['declaredClockTransition']=dict(sourceFrame=at//960,insertedExactSilenceSamples=1920,
                inputPauseChecked=True,alignmentFittedFromOutput=False)
        # OFF/AUTO is the unchanged clean control in both codec budgets.
        # MUSIC is only applied to actually processed strong records.
        clean_control=controls(api,expected_source.astype('<i2').tobytes(),[False]*len(result['hints']),speech_budget)
        # This is a fixed source clock, not a best noisy/per-word alignment.
        lag=core['calibrate_delay'](expected_source[::3],clean_control[::3])['samples']
        wet_lag=lag+(320 if label=='late-clean' else 960)
        measure=lambda x,delay,reference=None,ref_delay=0:core['measure'](x[::3].astype(float),words,expected_starts,probe,delay,reference=reference[::3].astype(float) if reference is not None else None,reference_delay=ref_delay)
        clean_metrics=measure(clean_control,lag,expected_source)
        observed=measure(output,wet_lag,clean_control,lag)
        for metrics,x in ((clean_metrics,clean_control),(observed,output)):
            metrics['clippedSamples']=int(np.sum((x==-32768)|(x==32767)))
        result['cleanControl']=clean_metrics;result['speech']=observed
        result['cleanControlFailures']=core['speech_failures'](clean_metrics,require_gains=True)
        result['speechFailures']=core['speech_failures'](observed,require_gains=True)
        result['speechPassed']=not result['cleanControlFailures'] and not result['speechFailures']
        if label=='ready-noisy':
            windows=core['noise_windows'](noise[::3],clean[::3],starts)
            dry=controls(api,padded_noisy,[False]*len(result['hints']),speech_budget)
            result['keyboard']=core['noise_reduction'](dry[::3],output[::3],windows,lag,wet_lag,min(x['gainDb'] for x in observed['fixedGains']))
            result['keyboardPassed']=all(x['rawReductionDb']>=6 and x['gainCompensatedReductionDb']>=6 for x in result['keyboard'])
        else:result['keyboardPassed']=None
        results.append(result)
        (out/(name+'.json')).write_text(json.dumps(result,allow_nan=False),encoding='utf-8')
        print(name,result['speechPassed'],result['frames'],round(result['processMaxMs'],3),flush=True)
    # Off/balanced/music begin their own epochs with exact baseline latency,
    # and failed/unsupported model startup never replaces RNNoise with dry PCM.
    from air_strong import StrongPipeline
    from air_noise_worker import NoiseWorker
    baseline_checks=[]
    for mode in ('off','balanced','music','strong'):
        worker=NoiseWorker([sys.executable,'-IB',str(native/'air_dpdf_ceiling.py')],delay_samples=2880)
        p=StrongPipeline(api['MicrophoneFilter'],worker);p.configure(mode)
        old=baseline['MicrophoneFilter']();old.configure(mode)
        try:
            for i in range(100):
                frame=padded_clean[i*1920:(i+1)*1920]
                got=await p.process(frame);assert got==(old.process(frame),False)
            assert worker.process_handle is None
            baseline_checks.append(mode)
        finally:old.reset();await p.close()
    report=dict(schema='altnet-strong-native-pilot-v1',diagnosticComplete=True,productAccepted=False,
        sourceCommit='903776cb3dfab6de6d8e8a8f4966f0e79a0f6313',nativeModelUsed=True,
        networkNamespaceIsolated=True,physicalDevices=False,criteriaChanged=False,
        sourceReference=ref,baselineEpochParityModes=baseline_checks,
        actualSpawnLifecycle=lifecycle,
        actualPendingMute=revoke,
        inputHelperSha256={p.relative_to(INPUTS).as_posix():SHA(p.read_bytes()) for p in INPUTS.rglob('*') if p.is_file()},
        runtimeSha256={p.name:SHA(p.read_bytes()) for p in FIXTURE.glob('*.py')},
        cases=results,allSelectedSpeechPassed=all(x['speechPassed'] for x in results),
        selectedNoisePassed=all(x['keyboardPassed'] for x in results if x['keyboardPassed'] is not None),
        modelKnownHard26Unresolved=True,cleanAndNoisyOffControl='stock-AUTO-unchanged',
        files={p.name:dict(bytes=p.stat().st_size,sha256=SHA(p.read_bytes())) for p in out.iterdir()},
        limitations=['One public quiet source family and forced timeout; not full56 revalidation or physical acceptance.',
                     'Fixed60ms timeline lasts until revocation; no blind readiness handoff during a word.',
                     'Model inference in owned child; real transport encode/decode on synthetic capture, no live microphone.'])
    raw=(json.dumps(report,indent=2,allow_nan=False)+'\n').encode()
    assert len(list(out.iterdir()))+1<=64 and sum(p.stat().st_size for p in out.iterdir())+len(raw)<=80<<20
    (out/'summary.json').write_bytes(raw)
    return report['allSelectedSpeechPassed'] and report['selectedNoisePassed']


if __name__=='__main__':
    raise SystemExit(0 if asyncio.run(main(Path(sys.argv[1]),Path(sys.argv[2]))) else 1)
