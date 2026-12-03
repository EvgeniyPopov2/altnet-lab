"""Causal transient attenuation before fullband enhancement, on public speech."""
import json
import os
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace

import numpy as np


HOP=480
WINDOW=np.sin(np.pi*(np.arange(2*HOP)+.5)/(2*HOP))


def soften_transients(raw):
    previous=overlap=np.zeros(HOP)
    history=[]
    result=np.empty(len(raw),dtype=float)
    for pos in range(0,len(raw),HOP):
        x=raw[pos:pos+HOP].astype(float)
        spectrum=np.fft.rfft(np.r_[previous,x]*WINDOW)
        magnitude=np.abs(spectrum)
        if len(history)>=5:
            floor=np.median(history,axis=0)
            # A keyboard attack typically rises across many neighbouring bins.
            # Limit only the excess of broad, suddenly rising energy. Keep a
            # dry floor so a plosive sharing the attack is still transmitted.
            neighbourhood=np.lib.stride_tricks.sliding_window_view(np.pad(magnitude,(5,5),mode="edge"),11)
            spread=np.median(neighbourhood,axis=1)
            ratio=np.maximum(spread-floor,0)/(magnitude+64.)
            if np.mean(spread[4:161]>2*floor[4:161]+64.)>.25:
                spectrum*=1.-.6*np.clip(ratio,0.,1.)
        block=np.fft.irfft(spectrum)*WINDOW
        result[pos:pos+HOP]=overlap+block[:HOP]
        previous,overlap=x,block[HOP:]
        history.append(magnitude)
        if len(history)>9:
            history.pop(0)
    integer=np.rint(result)
    if not np.all(np.isfinite(integer)) or integer.min() < -32768 or integer.max() > 32767:
        raise ValueError("Transient filter exceeded PCM range")
    return integer.astype("<i2")


def main(work,destination):
    tests=Path(__file__).resolve().parent
    qa=runpy.run_path(str(tests/"air-codec-native.py"))
    load=qa["load"]
    gate,harness,head,core,probe=[load(n) for n in ("air-noise-gate.py","air-noise-offline.py",
        "air-noise-headroom.py","air-noise-reference.py","external-air-av-probe.py")]
    assert os.readlink("/proc/self/ns/net")!=(work/"original-namespace").read_text(encoding="ascii")
    refs=json.loads((tests/"fixtures/air-noise-dpdfnet-full56-reference.json").read_bytes())
    manifest=json.loads((tests/"fixtures/air-noise-manifest.json").read_bytes())
    args=SimpleNamespace(speech_dir=Path("/usr/share/sounds/alsa"),keyboards_dir=work/"keyboards")
    speakers,noises,plan=gate["corpus"](args,harness,manifest,probe,head)
    assert plan["commonScale"]==refs["commonScale"]
    qa["air_dpdf"].MODEL=work/"dpdfnet2_48khz_hr.onnx"
    backend=qa["air_dpdf"].Backend()
    ceiling=load("air-noise-wet-ceiling-core.py")["WetGainCeiling"]
    voice=runpy.run_path(str(tests.parent/"browser/tor-browser/linux/voice_transport.py"))
    rows=[]
    try:
        for case in (26,24,0):
            ref=refs["cases"][case]
            offset=ref["offsetSamples"]
            original=speakers[ref["speaker"]]
            words=[word[::3] for word in original]
            starts=[1.5+offset/48000+j*4 for j in range(3)]
            clean=head["clean_source"](original,ref["voiceScale"],offset)*plan["commonScale"]
            noise=head["repeated_noise"](noises[ref["keyboard"]],offset)*plan["commonScale"]
            inputs=[clean.astype("<i2"),(clean+noise).astype("<i2")]
            gate["verify_inputs"](*inputs,ref)
            inputs=[x[:12*48000] for x in inputs]
            for name in ("unchanged","transient"):
                outputs=[]
                clip_counts=[]
                for x in inputs:
                    processed=x if name=="unchanged" else soften_transients(x)
                    clip_counts.append(int(np.count_nonzero((processed>=32767)|(processed<=-32768))))
                    wet=qa["wet_samples"](backend,ceiling,processed.tobytes())[1]
                    out,meta=qa["encode"](wet,voice["Opus"],3002)
                    assert 0<meta["maximumPacketBytes"]<=64
                    outputs.append(out[::3].astype(float))
                cleanref=inputs[0][::3].astype(float)
                lag=core["calibrate_delay"](cleanref,outputs[0])["samples"]
                parts=[probe["word_evidence"](outputs[1],word,at+lag/16000,2000) for word,at in zip(words,starts)]
                gains=core["fixed_gain_rows"](outputs[1],cleanref,words,starts,lag,0)
                rows.append(dict(case=case,method=name,delayMs=lag/16,preFilterClipSamples=clip_counts,
                    outputClipSamples=[int(np.count_nonzero((x>=32767)|(x<=-32768))) for x in outputs],
                    partScores=[[p["score"] for p in row] for row in parts],
                    minProjectionDb=min(r["gainDb"] if r["gainDb"] is not None else -999 for r in gains)))
    finally:
        backend.close()
    destination.mkdir()
    (destination/"screen.json").write_text(json.dumps(rows,allow_nan=False),encoding="utf-8")
    print([(r["case"],r["method"],r["partScores"][1][1]) for r in rows])


if __name__=="__main__":
    main(Path(sys.argv[1]),Path(sys.argv[2]))
