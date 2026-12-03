"""Compare the shipped strong filter and the proposed one against the same shipped off mode."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace

import numpy as np


def encode(source, native, distant, enhanced):
    opus = native["Opus"](speech_budget=distant)
    ctl = opus.lib.opus_encoder_ctl
    ctl.argtypes, ctl.restype = [ctypes.c_void_p,ctypes.c_int], ctypes.c_int
    decoded = bytearray()
    sizes = []
    try:
        if enhanced:
            assert ctl(opus.encoder,4024,ctypes.c_int(3002)) == 0
        readback = {}
        for key, code in (("signal",4025),("bitrate",4003)):
            field = ctypes.c_int()
            assert ctl(opus.encoder,code,ctypes.byref(field)) == 0
            readback[key] = field.value
        assert readback["signal"] == (3002 if enhanced else -1000)
        assert not distant or (readback["bitrate"] == 20000 and opus.packet_limit == 64)
        for i in range(0,len(source),1920):
            packet = opus.encode(source[i:i+1920])
            assert 0 < len(packet) <= opus.packet_limit
            sizes.append(len(packet))
            decoded.extend(opus.decode(packet))
        assert len(decoded) == len(source)
        return (np.frombuffer(decoded,"<i2"), dict(**readback,packetLimit=opus.packet_limit,
                maximumPacketBytes=max(sizes),durationSeconds=len(sizes)*.02,
                meanKbit=8*sum(sizes)/(.02*len(sizes)*1000)))
    finally:
        opus.close()


def stock_filter(source,native):
    mic = native["MicrophoneFilter"]()
    mic.configure("strong")
    try:
        return b"".join(mic.process(source[i:i+1920]) for i in range(0,len(source),1920))
    finally:
        mic.reset()


def main(work, native_path, shard, dest):
    tests = Path(__file__).resolve().parent
    qa = runpy.run_path(str(tests/"air-codec-native.py"))
    assert os.readlink("/proc/self/ns/net") != (work/"original-namespace").read_text(encoding="ascii")
    assert hashlib.sha256(native_path.read_bytes()).hexdigest()=="190ecad2237d4cedbc4d3949c3aa62042b72393c73a5eac8b55b44963a4a3dec"
    native = runpy.run_path(str(native_path))
    load = qa["load"]
    gate,harness,head,core,probe = [load(n) for n in ("air-noise-gate.py","air-noise-offline.py",
        "air-noise-headroom.py","air-noise-reference.py","external-air-av-probe.py")]
    refs = json.loads((tests/"fixtures/air-noise-dpdfnet-full56-reference.json").read_bytes())
    manifest = json.loads((tests/"fixtures/air-noise-manifest.json").read_bytes())
    paths = SimpleNamespace(speech_dir=Path("/usr/share/sounds/alsa"),keyboards_dir=work/"keyboards")
    speakers,noises,plan = gate["corpus"](paths,harness,manifest,probe,head)
    assert plan["commonScale"] == refs["commonScale"] and shard in range(4)
    qa["air_dpdf"].MODEL = work/"dpdfnet2_48khz_hr.onnx"
    backend = qa["air_dpdf"].Backend()
    ceiling = load("air-noise-wet-ceiling-core.py")["WetGainCeiling"]
    dest.mkdir(mode=0o700)
    try:
        for ref in refs["cases"][::2]:
            case = ref["case"]
            if case//2%4 != shard:
                continue
            offset = ref["offsetSamples"]
            samples = speakers[ref["speaker"]]
            words = [w[::3].astype(float) for w in samples]
            starts = [1.5+offset/48000+j*4 for j in range(9)]
            signal = head["clean_source"](samples,ref["voiceScale"],offset)*plan["commonScale"]
            noise = head["repeated_noise"](noises[ref["keyboard"]],offset)*plan["commonScale"]
            clean,noisy = [x.astype("<i2") for x in (signal,signal+noise)]
            gate["verify_inputs"](clean,noisy,ref)
            source = [np.pad(x,(0,7680)).astype("<i2").tobytes() for x in (clean,noisy)]
            windows = core["noise_windows"](noise[::3],clean[::3],starts)
            control_signal = np.frombuffer(source[0],"<i2")
            def measure(y,lag,reference=None,ref_lag=0):
                result=core["measure"](y[::3].astype(float),words,starts,probe,lag,
                    reference=reference[::3].astype(float) if reference is not None else None,reference_delay=ref_lag)
                result["clippedSamples"]=harness["full_rate_clipped"](y)
                return result
            def delay(y):
                try:
                    return core["calibrate_delay"](control_signal[::3].astype(float),y[::3].astype(float))["samples"]
                except ValueError:
                    return None
            original = measure(clean,0)
            versions = dict(stock=[stock_filter(x,native) for x in source],
                            enhanced=[qa["wet_samples"](backend,ceiling,x)[1] for x in source])
            results = []
            for distant in (False,True):
                dry = [encode(s,native,distant,False) for s in source]
                offlag = delay(dry[0][0])
                ctrl = measure(dry[0][0],offlag,clean) if offlag is not None else None
                for version, audio in versions.items():
                    wet = [encode(s,native,distant,version=="enhanced") for s in audio]
                    wetlag=delay(wet[0][0])
                    if offlag is None or wetlag is None:
                        results.append(dict(version=version, distant=distant, cleanOffDelay=offlag, cleanWetDelay=wetlag,
                            verdict=dict(passed=False,classification="source-control-invalid" if offlag is None else "filter-failed",
                                reason="clean correlation failed predeclared calibration"),
                            dryCleanSha=hashlib.sha256(dry[0][0].tobytes()).hexdigest(),
                            dryRules=dry[0][1], wetRules=wet[1][1]))
                        continue
                    pristine,filtered = [measure(x[0],wetlag,dry[0][0],offlag) for x in wet]
                    gains = [r["gainDb"] for r in filtered["fixedGains"]]
                    benefit = core["noise_reduction"](dry[1][0][::3],wet[1][0][::3],windows,offlag,wetlag,
                        min(gains) if all(core["finite"](v) for v in gains) else None)
                    verdict = core["accept"](original,ctrl,pristine,filtered,benefit)
                    results.append(dict(version=version, distant=distant, verdict=verdict,
                        cleanOff=ctrl, cleanWet=pristine, noisyWet=filtered, keyboard=benefit,
                        dryCleanSha=hashlib.sha256(dry[0][0].tobytes()).hexdigest(),
                        dryRules=dry[0][1], wetRules=wet[1][1], delayMs=wetlag/16))
            (dest/f"case-{case:02}.json").write_text(json.dumps(dict(case=case,source=original,
                sourceHashes=[ref[k] for k in ("cleanInputSha256","noisyInputSha256")],results=results),
                allow_nan=False),encoding="utf-8")
            print(case,[r["verdict"]["classification"] for r in results],flush=True)
    finally:
        backend.close()
    assert len(list(dest.glob("case-*.json"))) == 7


if __name__ == "__main__":
    main(Path(sys.argv[1]),Path(sys.argv[2]),int(sys.argv[3]),Path(sys.argv[4]))
