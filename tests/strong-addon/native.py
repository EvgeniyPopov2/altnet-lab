"""Normal Session() integration in a root-owned offline test app, no factory injection."""
import asyncio
import hashlib
import json
import os
import platform
from pathlib import Path
import runpy
import signal
import struct
import sys
import time
from types import SimpleNamespace

import numpy as np

TESTS = Path(__file__).absolute().parents[1]
SHA = lambda b: hashlib.sha256(b).hexdigest()


def load_api(app):
    # App code and its optional loader are root-owned; the addon never discovers
    # packages in this test-driver directory or in a user profile.
    sys.path.insert(0, str(app))
    return runpy.run_path(str(app / 'voice_transport.py'))


def loader_probe(app, expected_sha):
    """Finite QA readback, not a bypass of the normal app's trust checks."""
    path=app/'air_strong_loader.py'
    raw=path.read_bytes()
    assert SHA(raw)==expected_sha
    ns={'__file__':str(path),'__name__':'_addon_guard_probe'}
    exec(compile(raw,str(path),'exec'),ns)
    result=dict(python=list(sys.version_info[:2]),architecture=platform.machine(),steps=[])
    known={'root':Path('/'),'opt':Path('/opt'),'usr':Path('/usr'),'usrLib':Path('/usr/lib'),
           'osRelease':Path('/usr/lib/os-release'),'python':Path('/usr/bin/python3.10'),'app':app}
    result['metadata']={label:dict(uid=p.lstat().st_uid,mode=p.lstat().st_mode,size=p.lstat().st_size)
                        for label,p in known.items()}
    stage='supported'
    try:
        assert ns['supported']()
        result['steps'].append(stage)
        stage='parentPayload';small=ns['verify_payload'](parent_only=True);result['steps'].append(stage)
        stage='pythonMetadata';ns['trusted_read'](ns['PYTHON'],32<<20,metadata_only=True);result['steps'].append(stage)
        stage='pureNamespaces'
        for name in ('air_strong.py','air_noise_worker.py'):ns['namespace'](name,small[name])
        result['steps'].append(stage)
        stage='loaderRead';ns['trusted_read'](path,65536);result['steps'].append(stage)
        stage='factory';result['factoryAvailable']=ns['factory']() is not None
        assert result['factoryAvailable'];result['steps'].append(stage)
    except Exception as error:
        result['failedStage']=stage
        result['errorType']=type(error).__name__
        code=str(error)
        result['guardCode']=code if code in ('parent','file','size','changed','manifest','native-proof-pending','quota','member','inventory','digest') else 'other'
        result['factoryAvailable']=False
    return result


async def ordinary_and_fallback(api, baseline, pcm, label, expect_addon, fail_child=False):
    checks = []
    for mode in ('off', 'music', 'balanced', 'strong'):
        session = api['Session']()
        assert bool(session.strong_factory) is expect_addon
        session.phase = 'connected'
        device = SimpleNamespace(mute=lambda: None)
        session.devices = device
        old = baseline['MicrophoneFilter'](); old.configure(mode)
        try:
            if expect_addon and mode == 'strong' and not fail_child:
                # This control covers ordinary modes before first activation.
                continue
            session.noise.configure(mode)
            if fail_child and mode == 'strong':
                assert session.strong_loading is not None
                assert not await asyncio.wait_for(asyncio.shield(session.strong_loading), 6)
                assert session.noise.worker.failed
            output = []
            for i in range(100):
                block = pcm[i*1920:(i+1)*1920]
                got = await session.filter_microphone(block, device, None, session.noise_scope(device))
                assert got == (old.process(block), False)
                output.append(got[0])
            if expect_addon and not fail_child:
                assert session.noise.worker.process_handle is None and session.strong_loading is None
            checks.append(dict(label=label, mode=mode, records=100,
                               processedSha256=SHA(b''.join(output)), exactStockRN=True,
                               childStartupRejected=fail_child and mode=='strong'))
        finally:
            old.reset()
            await session.leave()
        if expect_addon:
            assert not session.noise.worker.status()['ownedProcessPending']
    return checks


async def lifecycle(api):
    rows = []
    previous_worker = None
    for first in ('off', 'balanced', 'music'):
        session = api['Session']()
        assert session.strong_factory is not None
        worker = session.noise.worker
        assert worker is not previous_worker
        previous_worker = worker
        spawned = []
        original_spawn = worker.spawn
        async def observed(*args, **kwargs):
            process = await original_spawn(*args, **kwargs)
            spawned.append(process)
            return process
        worker.spawn = observed
        session.phase = 'connected'
        session.devices = SimpleNamespace(mute=lambda: None)
        try:
            session.noise.configure(first)
            for _ in range(8):
                assert await session.filter_microphone(bytes(1920), session.devices, None, session.noise_scope(session.devices)) is not None
            assert not spawned and session.strong_loading is None
            session.noise.configure('strong')
            task = session.strong_loading
            assert task is not None and await asyncio.wait_for(asyncio.shield(task), 6)
            session.noise.configure('strong'); session.ensure_strong_preload()
            assert session.strong_loading is task and len(spawned)==1 and worker.ready
        finally:
            await session.leave()
        assert spawned[0].returncode is not None and not worker.status()['ownedProcessPending']
        rows.append(dict(initialMode=first, defaultSession=True, zeroOrdinarySpawn=True,
                         strongSpawnCount=len(spawned), ownedChildReaped=True, freshWorker=True))
    return rows


async def send_case(api, pcm, speech_budget, out, *, fail_at=None):
    session = api['Session']()  # The behavior under test: no manually supplied factory.
    assert session.strong_factory is not None
    worker = session.noise.worker
    session.phase = 'connected'
    session.noise.configure('strong')
    assert session.strong_loading is not None
    assert await asyncio.wait_for(asyncio.shield(session.strong_loading), 6)
    count = len(pcm)//1920
    encoded=[]; decoded=[]; processed=[]; hints=[]; timings=[]; costs=[]
    complete=asyncio.Event(); pending_read=asyncio.Event(); never=asyncio.Event()
    index=0; begin=time.monotonic()
    class Capture:
        async def read(self):
            nonlocal index
            if index == count:
                pending_read.set(); await never.wait()
                raise AssertionError('unexpected fixture resume')
            await asyncio.sleep(max(0, begin+index*.020-time.monotonic()))
            if index == fail_at:
                os.kill(worker.process_handle.pid, signal.SIGSTOP)
            block=pcm[index*1920:(index+1)*1920]; index+=1
            return block
        def mute(self): pass
    session.devices=Capture()
    original_process=session.noise.process
    async def observe(block, active):
        start=time.monotonic(); result=await original_process(block, active)
        costs.append((time.monotonic()-start)*1000)
        if result is not None:
            processed.append(result[0]); hints.append(result[1])
        return result
    session.noise.process=observe
    codec=api['Opus'](speech_budget=speech_budget)
    decoder=api['Opus'](speech_budget=speech_budget)
    class Writer:
        def write(self, data):
            offset=0
            while offset<len(data):
                size=struct.unpack_from('!H',data,offset)[0]; offset+=2
                packet=data[offset:offset+size];offset+=size
                assert len(packet)==size and 0<size<=(64 if speech_budget else api['MAX_PACKET'])
                encoded.append(packet); decoded.append(decoder.decode(packet)); timings.append(time.monotonic()-begin)
            assert offset==len(data)
            if len(encoded)==count:complete.set()
        async def drain(self):await asyncio.sleep(0)
    if speech_budget:
        room=api['Room'](session,([({'selfName':'synthetic'},)],b''));session.room=room
        queue=asyncio.Queue(maxsize=28);meter=api['Meter']();meter.distant_video=True
        room.members['synthetic']=('synthetic',meter,queue);room.ready.set()
        tasks=[asyncio.create_task(room.broadcast()),asyncio.create_task(room.transmit(Writer(),queue,meter))]
    else:
        tasks=[asyncio.create_task(session.send(Writer(),codec))]
    waiter=asyncio.create_task(complete.wait())
    try:
        done,_=await asyncio.wait([*tasks,waiter],timeout=count*.020+10,return_when=asyncio.FIRST_COMPLETED)
        for task in tasks:
            if task in done:
                task.result(); raise AssertionError('sender ended early')
        assert waiter in done and waiter.result()
        await asyncio.wait_for(pending_read.wait(),1)
        assert len(processed)==len(decoded)==len(hints)==count
        assert all(len(x)==1920 for x in processed+decoded)
        if fail_at is None:
            assert worker.ready and not worker.failed and any(hints)
            assert session.state()['noiseProcessing']['backend']=='dpdf-ceiling'
        else:
            assert worker.failed and not any(hints[fail_at:])
            old=api['MicrophoneFilter']();old.configure('strong')
            try:reference=[old.process(pcm[i*1920:(i+1)*1920]) for i in range(count)]
            finally:old.reset()
            aligned=[bytes(1920)]*2+reference[:-2]
            assert processed[fail_at:]==aligned[fail_at:]
        result=dict(defaultSession=True, records=count, speechBudget=speech_budget,
                    path='Room.broadcast/transmit' if speech_budget else 'Session.send',
                    noiseProcessing=session.state()['noiseProcessing'],
                    sourceSha256=SHA(pcm), processedSha256=SHA(b''.join(processed)),
                    decodedSha256=SHA(b''.join(decoded)), hints=hints,
                    maxProcessMs=max(costs), p95ProcessMs=float(np.percentile(costs,95)),
                    maxEmitGapMs=float(max(np.diff(timings))*1000),
                    fallbackExactAlignedRN=fail_at is not None,
                    maxPacketBytes=max(map(len,encoded)))
        for suffix,frames in (('processed',processed),('decoded',decoded)):
            (out/(suffix+'.pcm')).write_bytes(b''.join(frames))
    finally:
        for task in tasks:task.cancel()
        waiter.cancel()
        await asyncio.gather(*tasks,waiter,return_exceptions=True)
        await session.leave();codec.close();decoder.close()
    assert not worker.status()['ownedProcessPending']
    result['ownedChildReaped']=True
    return result


def controls(api, pcm, budget):
    codec=api['Opus'](speech_budget=budget)
    try:return np.frombuffer(b''.join(codec.decode(codec.encode(pcm[i:i+1920])) for i in range(0,len(pcm),1920)),'<i2')
    finally:codec.close()


async def main(app, work, output):
    output.mkdir(mode=0o700)
    assert os.geteuid()!=0 and sys.version_info[:2]==(3,10)
    assert os.readlink('/proc/self/ns/net')!=(work/'original-namespace').read_text()
    assert np.__version__=='1.26.4'
    receipt=json.loads((work.parent/'strong-addon-package/enabled/build-receipt.json').read_bytes())
    diagnostics={'originalOpt':loader_probe(Path('/opt/altnet-strong-addon-test'),receipt['loaderSha256']),
                 'protectedStage':loader_probe(app,receipt['loaderSha256'])}
    (output/'loader-diagnostic.json').write_text(json.dumps(diagnostics,indent=2)+'\n',encoding='utf-8')
    assert diagnostics['protectedStage']['factoryAvailable'] is True
    api=load_api(app)
    baseline=runpy.run_path(str(app/'voice_transport.baseline.py'))
    source=runpy.run_path(str(TESTS/'air-strong-native.py'))
    core,probe,words,clean,noisy,noise,ref=source['inputs'](work)
    padded_clean=np.r_[clean,np.zeros(7680,dtype='<i2')].astype('<i2')
    padded_noisy=np.r_[noisy,np.zeros(7680,dtype='<i2')].astype('<i2')
    (output/'source-clean.pcm').write_bytes(padded_clean.tobytes())
    (output/'source-noisy.pcm').write_bytes(padded_noisy.tobytes())
    checks=await ordinary_and_fallback(api,baseline,padded_clean.tobytes(),'present',True)
    checks+=await ordinary_and_fallback(load_api(app.with_name(app.name+'-stock')),baseline,padded_clean.tobytes(),'stock-stage',False)
    checks+=await ordinary_and_fallback(load_api(app.with_name(app.name+'-missing')),baseline,padded_clean.tobytes(),'missing',False)
    checks+=await ordinary_and_fallback(load_api(app.with_name(app.name+'-corrupt')),baseline,padded_clean.tobytes(),'corrupt-model',True,True)
    lifecycle_rows=await lifecycle(api)
    cases=[]
    for budget in (False,True):
        name='ordinary' if not budget else 'distant'
        case_dir=output/name;case_dir.mkdir()
        row=await send_case(api,padded_noisy.tobytes(),budget,case_dir)
        clean_control=controls(api,padded_clean.tobytes(),budget)
        dry=controls(api,padded_noisy.tobytes(),budget)
        observed=np.frombuffer((case_dir/'decoded.pcm').read_bytes(),'<i2')
        lag=core['calibrate_delay'](padded_clean[::3],clean_control[::3])['samples']
        wet_lag=lag+960
        starts=[1.5+ref['offsetSamples']/48000+i*4 for i in range(9)]
        measure=lambda x,delay,reference,ref_delay:core['measure'](x[::3].astype(float),words,starts,probe,delay,reference=reference[::3].astype(float),reference_delay=ref_delay)
        control_metrics=measure(clean_control,lag,padded_clean,0)
        metrics=measure(observed,wet_lag,clean_control,lag)
        for m,x in ((control_metrics,clean_control),(metrics,observed)):
            m['clippedSamples']=int(np.sum((x==-32768)|(x==32767)))
        windows=core['noise_windows'](noise[::3],clean[::3],starts)
        keyboard=core['noise_reduction'](dry[::3],observed[::3],windows,lag,wet_lag,min(x['gainDb'] for x in metrics['fixedGains']))
        row.update(cleanControl=control_metrics,speech=metrics,keyboard=keyboard,
                   calibration=dict(cleanOnlyLagSamples16k=lag,wetLagSamples16k=wet_lag,extraStrongSamples16k=960),
                   cleanControlFailures=core['speech_failures'](control_metrics,require_gains=True),
                   speechFailures=core['speech_failures'](metrics,require_gains=True))
        row['speechPassed']=not row['cleanControlFailures'] and not row['speechFailures']
        row['keyboardPassed']=all(x['rawReductionDb']>=6 and x['gainCompensatedReductionDb']>=6 for x in keyboard)
        (case_dir/'clean-off-auto-decoded.pcm').write_bytes(clean_control.tobytes())
        (case_dir/'noisy-off-auto-decoded.pcm').write_bytes(dry.tobytes())
        cases.append(row)
        (case_dir/'result.json').write_text(json.dumps(row,allow_nan=False),encoding='utf-8')
    timeout_dir=output/'forced-timeout';timeout_dir.mkdir()
    timeout=await send_case(api,padded_clean[:6*48000].tobytes(),False,timeout_dir,fail_at=100)
    report=dict(schema='altnet-strong-addon-native-v1',diagnosticComplete=True,productAccepted=False,
                actualDefaultSession=True,factoryInjected=False,rootOwnedIsolatedCopy=True,
                nonrootApplication=True,networkNamespaceIsolated=True,physicalDevices=False,
                sourceReference=ref,ordinaryAndFallback=checks,activationLifecycle=lifecycle_rows,
                cases=cases,forcedTimeout=timeout,
                allSelectedSpeechPassed=all(r['speechPassed'] for r in cases),
                selectedNoisePassed=all(r['keyboardPassed'] for r in cases),
                files={p.relative_to(output).as_posix():dict(bytes=p.stat().st_size,sha256=SHA(p.read_bytes())) for p in output.rglob('*') if p.is_file()})
    assert len(report['files'])<64 and sum(x['bytes'] for x in report['files'].values())<80<<20
    (output/'summary.json').write_text(json.dumps(report,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    return report['allSelectedSpeechPassed'] and report['selectedNoisePassed']


if __name__=='__main__':
    try:passed=asyncio.run(main(*(Path(x).absolute() for x in sys.argv[1:4])))
    except Exception as error:
        out=Path(sys.argv[3]);out.mkdir(mode=0o700,parents=True,exist_ok=True)
        (out/'failure.json').write_text(json.dumps(dict(errorType=type(error).__name__,diagnosticComplete=False,productAccepted=False)),encoding='utf-8')
        raise
    raise SystemExit(0 if passed else 1)
