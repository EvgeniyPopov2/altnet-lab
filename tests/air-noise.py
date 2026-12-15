"""Сравнивает уровни помех и сохранность записанной речи на входе нативного Opus."""
import array
import argparse
import json
import math
from pathlib import Path
import random
import sys
import time
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "browser/tor-browser/linux"))
from voice_transport import MicrophoneFilter, RATE, SAMPLES


def rms(frame):
    return math.sqrt(sum(x*x for x in frame) / max(1, len(frame)))


def compare(reference, signal):
    power = sum(x*x for x in reference)
    gain = sum(a*b for a,b in zip(reference,signal)) / power
    residual = rms([b-gain*a for a,b in zip(reference,signal)])
    return round(20*math.log10(max(.001,abs(gain))),2), round(20*math.log10(max(.001,abs(gain)*rms(reference))/max(.001,residual)),2)


def check(write_to, recording=None):
    with wave.open("/usr/share/sounds/alsa/Front_Center.wav") as fixture:
        assert (fixture.getframerate(),fixture.getsampwidth(),fixture.getnchannels()) == (RATE,2,1)
        speech = array.array("h", fixture.readframes(fixture.getnframes()))
    reference = ([0]*RATE + list(speech) + [0]*(RATE//2))*2 + [0]*RATE
    ref = reference + [0]*(-len(reference)%SAMPLES)
    split = RATE + len(speech)
    recorded = None
    if recording:
        with wave.open(str(recording)) as w:
            assert (w.getframerate(),w.getsampwidth(),w.getnchannels())==(RATE,2,1)
            recorded = array.array("h",w.readframes(len(ref)))
        assert len(recorded)==len(ref)
        recorded_gain = 850/rms(recorded)
    rng = random.Random(764)
    mixed = array.array("h")
    slow = click = 0.
    for i,s in enumerate(ref):
        slow = .95*slow + rng.gauss(0, 190)
        if i%11523==900: click = 10500
        click *= .975
        noise = slow + 600*math.sin(2*math.pi*180*i/RATE) + click*rng.uniform(-1,1)
        if recorded is not None: noise = recorded[i]*recorded_gain
        mixed.append(round(min(32767,max(-32768,s+noise))))
    metrics = {}
    audio = mixed.tobytes()
    if write_to: write_to.mkdir(parents=True,exist_ok=True)
    for preset in MicrophoneFilter.presets:
        filter_ = MicrophoneFilter()
        filter_.configure(preset)
        start = time.process_time()
        try:
            out = b"".join(filter_.process(audio[n:n+SAMPLES*2]) for n in range(0,len(audio),SAMPLES*2))
        finally:
            filter_.reset()
        cpu = 100*(time.process_time()-start)/(len(mixed)/RATE)
        if preset in ("off","music"):
            assert audio == out
        samples = array.array("h",out)
        delay = 960 if preset in ("strong","balanced") else 0
        aligned = samples[delay:]
        # Первая дорожка Typing начинается почти с тишины. Измеряем все окна
        # с известным отсутствием речи, включая печать после обеих фраз.
        quiet = [i for i in range(RATE//4,len(aligned)-1920,480)
                 if not any(ref[i-960:i+1440])]
        quiet_in = [v for i in quiet for v in mixed[i:i+480]]
        quiet_out = [v for i in quiet for v in aligned[i:i+480]]
        clicks = sorted(quiet,key=lambda i:rms(mixed[i:i+480]),reverse=True)[:max(1,len(quiet)//10)]
        noisy = [v for i in clicks for v in mixed[i:i+480]]
        filtered = [v for i in clicks for v in aligned[i:i+480]]
        gain,score = compare(ref[RATE:split],aligned[RATE:split])
        metrics[preset] = dict(background_dB=round(20*math.log10(rms(quiet_in)/max(.001,rms(quiet_out))),2),
            keyboard_dB=round(20*math.log10(rms(noisy)/max(.001,rms(filtered))),2),
            speech_gain_dB=gain,speech_si_sdr_dB=score,cpu_percent_one_core=round(cpu,2))
        if write_to and preset in ("off","strong","balanced"):
            with wave.open(str(write_to/(preset+".wav")), "wb") as w:
                w.setparams((1,2,RATE,0,"NONE","not compressed"))
                w.writeframes(out)
    print(json.dumps(metrics,indent=2),flush=True)
    for mode in ("balanced","strong"):
        assert metrics[mode]["keyboard_dB"] > 6 and metrics[mode]["background_dB"] > 6
        assert -7 < metrics[mode]["speech_gain_dB"] < 3
        assert metrics[mode]["speech_si_sdr_dB"] > metrics["off"]["speech_si_sdr_dB"]
    return metrics

if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-audio",type=Path)
    parser.add_argument("--recorded-noise", type=Path, help="Моно PCM16 48 кГц с записью клавиатуры")
    args=parser.parse_args()
    check(args.write_audio,args.recorded_noise)
