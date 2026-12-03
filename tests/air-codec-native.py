"""Paired native comparison on every distinct public speech/keyboard mixture."""
import ctypes
import asyncio
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import sys
import time
from types import SimpleNamespace

import numpy as np

TESTS=Path(__file__).resolve().parent
sys.path.insert(0,str(TESTS/"fixtures/air-native-speech"))
import air_dpdf
from air_noise_worker import NoiseWorker


def load(name):
    return runpy.run_path(str(TESTS/name))


def encode(pcm, codec_type, signal):
    codec=codec_type(speech_budget=True)
    modes={"silk":0,"hybrid":0,"celt":0}
    encoded_bytes=largest=0
    decoded=bytearray()
    try:
        if signal is not None:
            if codec.lib.opus_encoder_ctl(codec.encoder,4024,ctypes.c_int(signal)):
                raise ValueError("Opus rejected the signal hint")
        for i in range(0,len(pcm),1920):
            packet=codec.encode(pcm[i:i+1920])
            configuration=packet[0] >> 3
            mode="silk" if configuration < 12 else ("hybrid" if configuration < 16 else "celt")
            modes[mode]+=1
            largest=max(largest,len(packet))
            encoded_bytes+=len(packet)
            decoded.extend(codec.decode(packet))
    finally:
        codec.close()
    assert 0<largest<=64 and len(decoded)==len(pcm)
    return np.frombuffer(decoded,"<i2"),dict(packetModes=modes,maximumPacketBytes=largest,
        meanKbps=round(8*encoded_bytes/(len(decoded)/96000)/1000,3))


def wet_samples(backend, controller_type, padded):
    backend.reset()
    controller=controller_type()
    outputs=(bytearray(),bytearray())
    for i in range(0,len(padded),1920):
        pcm=padded[i:i+1920]
        source=np.frombuffer(pcm,"<i2").astype(np.float32)/np.float32(32768.)
        wet=backend.process(pcm)
        limited=np.concatenate([controller.process(source[j:j+480],wet[j:j+480]) for j in (0,480)])
        for dest,frame in zip(outputs,(wet,limited)):
            integer=np.rint(frame*np.float32(32768.))
            assert np.isfinite(integer).all() and integer.min()>=-32768 and integer.max()<=32767
            dest.extend(integer.astype("<i2").tobytes())
    return [bytes(v) for v in outputs]


async def microphone_worker(work, clean, expected):
    child=work/"owned-model-worker"
    child.mkdir()
    fixtures=TESTS/"fixtures/air-native-speech"
    for name in ("air_dpdf.py","air_noise_worker.py"):
        shutil.copyfile(fixtures/name,child/name)
    os.link(work/"dpdfnet2_48khz_hr.onnx",child/"dpdfnet2_48khz_hr.onnx")
    worker=NoiseWorker([sys.executable,"-IB",str(child/"air_dpdf.py")],delay_samples=2400)
    exact=True
    timings=[]
    try:
        ready=await worker.preload()
        if ready:
            for i in range(0,len(clean),1920):
                begin=time.monotonic()
                pcm=await worker.process(clean[i:i+1920])
                timings.append(1000*(time.monotonic()-begin))
                exact=exact and pcm==expected[i:i+1920]
                if worker.failed:
                    break
        reason=worker.reason
        ok=ready and not worker.failed and exact and len(timings)*1920==len(clean)
    finally:
        await worker.close()
    return dict(passed=bool(ok and not worker.status()["ownedProcessPending"]),reason=reason,
                frames=len(timings),maxMs=max(timings,default=None),workerReleased=not worker.status()["ownedProcessPending"])


def main(work,shard,out):
    assert shard in range(4) and sys.version_info[:2]==(3,10)
    assert os.readlink("/proc/self/ns/net")!=(work/"original-namespace").read_text(encoding="ascii")
    out.mkdir(mode=0o700)
    ref_file=TESTS/"fixtures/air-noise-dpdfnet-full56-reference.json"
    assert hashlib.sha256(ref_file.read_bytes()).hexdigest()=="3ec6532be9dbd16ab285967705538903686caf1b6d7cdfa85814f994158056f0"
    refs=json.loads(ref_file.read_bytes())
    gate=load("air-noise-gate.py")
    harness=load("air-noise-offline.py")
    head=load("air-noise-headroom.py")
    core=load("air-noise-reference.py")
    probe=load("external-air-av-probe.py")
    original=load("air-noise-dpdfnet.py")["original_interleaved"]
    native=runpy.run_path(str(TESTS.parent/"browser/tor-browser/linux/voice_transport.py"))
    ceiling=load("air-noise-wet-ceiling-core.py")["WetGainCeiling"]
    args=SimpleNamespace(speech_dir=Path("/usr/share/sounds/alsa"),keyboards_dir=work/"keyboards")
    manifest=json.loads((TESTS/"fixtures/air-noise-manifest.json").read_bytes())
    speakers,noises,plan=gate["corpus"](args,harness,manifest,probe,head)
    assert plan["commonScale"]==refs["commonScale"]
    air_dpdf.MODEL=work/"dpdfnet2_48khz_hr.onnx"
    backend=air_dpdf.Backend()
    for ref,paired in zip(refs["cases"][::2],refs["cases"][1::2]):
        case=ref["case"]
        if (case//2)%4!=shard:
            continue
        assert paired["case"]==case+1 and all(ref[k]==paired[k] for k in ("cleanInputSha256","noisyInputSha256","voiceScale","offsetSamples","speaker","keyboard"))
        raw_words=speakers[ref["speaker"]]
        words=[w[::3] for w in raw_words]
        offset=ref["offsetSamples"]
        starts=[1.5+offset/48000+j*4 for j in range(9)]
        raw_clean=head["clean_source"](raw_words,ref["voiceScale"],offset)*plan["commonScale"]
        noise=head["repeated_noise"](noises[ref["keyboard"]],offset)*plan["commonScale"]
        clean=raw_clean.astype("<i2")
        noisy=(raw_clean+noise).astype("<i2")
        gate["verify_inputs"](clean,noisy,ref)
        windows=core["noise_windows"](noise[::3],clean[::3],starts)
        padded=[np.pad(x,(0,7680)).astype("<i2").tobytes() for x in (clean,noisy)]
        wet=[wet_samples(backend,ceiling,p) for p in padded]
        if case==0:
            observed=asyncio.run(microphone_worker(work,padded[0],wet[0][0]))
            (out/"worker.json").write_text(json.dumps(observed),encoding="utf-8")
        full_clean=np.frombuffer(padded[0],"<i2")
        def measure(y,lag,reference=None,ref_lag=0):
            m=core["measure"](y[::3].astype(float),words,starts,probe,lag,
                reference=reference[::3].astype(float) if reference is not None else None,reference_delay=ref_lag)
            m["clippedSamples"]=harness["full_rate_clipped"](y)
            return m
        def delay(y):
            return core["calibrate_delay"](full_clean[::3].astype(float),y[::3].astype(float))["samples"]
        source=measure(clean,0)
        results=[]
        for hint,signal in (("current-auto",None),("music-hint",3002)):
            dry=[encode(p,native["Opus"],signal) for p in padded]
            offlag=delay(dry[0][0])
            control=measure(dry[0][0],offlag,clean)
            if signal is None:
                for actual,samples in zip(dry,(clean,noisy)):
                    _,trusted=original(samples,native,"off")
                    assert actual[0].tobytes()==trusted
            for idx,name in enumerate(("makeup2","ceiling")):
                rendered=[encode(branch[idx],native["Opus"],signal) for branch in wet]
                lag=delay(rendered[0][0])
                pristine=measure(rendered[0][0],lag,dry[0][0],offlag)
                filtered=measure(rendered[1][0],lag,dry[0][0],offlag)
                gains=[v["gainDb"] for v in filtered["fixedGains"]]
                benefit=core["noise_reduction"](dry[1][0][::3],rendered[1][0][::3],windows,offlag,lag,
                    min(gains) if all(core["finite"](v) for v in gains) else None)
                verdict=core["accept"](source,control,pristine,filtered,benefit)
                results.append(dict(hint=hint,filter=name,**verdict,cleanReference=control,
                    cleanFiltered=pristine,noisyFiltered=filtered,keyboard=benefit,source=source,
                    offDelaySamples16k=offlag,wetDelaySamples16k=lag,
                    transport=dict(clean=dry[0][1],noisy=dry[1][1],cleanFiltered=rendered[0][1],noisyFiltered=rendered[1][1])))
        value=dict(case=case,identicalInputPair=paired["case"],cleanInputSha256=ref["cleanInputSha256"],
                   noisyInputSha256=ref["noisyInputSha256"],runs=results,offline=True)
        path=out/f"case-{case:02}.json"
        path.write_text(json.dumps(value,allow_nan=False),encoding="utf-8")
        print(case,[x["classification"] for x in results],flush=True)
    backend.close()
    assert len(list(out.glob("case-*.json")))==7


if __name__=="__main__":
    main(Path(sys.argv[1]),int(sys.argv[2]),Path(sys.argv[3]))
