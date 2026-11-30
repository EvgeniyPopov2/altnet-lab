"""Check two recorded keyboards at different offsets within a 10 ms RNNoise frame."""
import argparse
import json
import os
from pathlib import Path
import runpy
import sys

here = Path(__file__).resolve().parent
probe = runpy.run_path(str(here / "external-air-av-probe.py"))
np = probe["np"]
sys.path.insert(0, os.environ.get("ALTNET_TEST_LINUX", str(here.parent / "browser/tor-browser/linux")))
import voice_transport as voice


def render(samples, mode):
    codec, mic = voice.Opus(), voice.MicrophoneFilter()
    try:
        mic.configure(mode)
        decoded = bytearray()
        for frame in samples.reshape(-1, 960):
            decoded.extend(codec.decode(codec.encode(mic.process(frame.tobytes()))))
        return np.frombuffer(decoded, dtype="<i2")[::3].astype(float)
    finally:
        mic.reset()
        codec.close()


def check(name, recording):
    noise = probe["pcm"](recording, 48000, 4)
    energy = (noise.reshape(-1, 480)**2).mean(axis=1)
    peak = int(np.argmax(np.convolve(energy, np.ones(35), "same")))
    noise = np.roll(noise, 48000 - peak*480)
    noise *= 850 / max(1, np.sqrt(np.mean(noise**2)))
    words, reference = (probe["clip"](name, rate) for rate in (48000, 16000))
    results = []
    for offset, volume in ((0,1), (120,1), (240,1), (360,1), (479,1), (240,.25)):
        cycles = []
        for word in words:
            mixed = noise.copy()
            mixed[72000:72000+len(word)] += word*volume
            cycles.append(np.clip(mixed, -32768, 32767).astype("<i2"))
        samples = np.roll(np.tile(np.concatenate(cycles), 3), offset)
        dry = probe["compare"](render(samples, "off"), reference[:1])
        received = render(samples, "strong")
        filtered = probe["compare"](received, reference[:1])
        train = probe["speech_train"](received, reference)
        result = {"offsetSamples":offset, "voiceScale":volume, "phrases":train["phrases"],
                  "sequenceBreaks":train.get("sequenceBreaks"),
                  "keyboardReductionDb":round(dry["keyboardDb"]-filtered["keyboardDb"],2),
                  "voiceChangeDb":round(filtered["voiceGainDb"]-dry["voiceGainDb"],2)}
        results.append(result)
    print(name, json.dumps(results), flush=True)
    assert all(r["phrases"]==9 and r["sequenceBreaks"]==0 and r["keyboardReductionDb"]>=6
               and r["voiceChangeDb"]>=-6 for r in results)


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first", type=Path)
    parser.add_argument("second", type=Path)
    args = parser.parse_args()
    check("node1", args.first)
    check("node2", args.second)
