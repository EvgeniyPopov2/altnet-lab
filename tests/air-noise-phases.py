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


def check_segment_evidence():
    rate=probe["RATE"]
    words=np.random.default_rng(29).normal(size=(3,rate))
    endpoints=[(1.,1.,0),(9.,1.,2)]
    recording=np.zeros(11*rate)
    middle=5*rate
    for n in range(3):
        a,b=n*rate//3,(n+1)*rate//3
        shift=n*rate//50
        recording[middle+a+shift:middle+b+shift]=words[1,a:b]
    detect=lambda:probe["segment_matches"](recording,words,endpoints)
    assert len(detect())==1
    recording[middle+2*rate//3:]=0
    assert detect()==[]
    recording.fill(0)
    assert detect()==[]

    # В удалённом тесте совпадение большей части слова ещё может скрывать обрыв.
    # Сохраняем две трети каждого третьего слова и проверяем отдельный счётчик.
    recording=np.zeros(36*rate)
    for i in range(9):
        start=(4*i+1)*rate
        recording[start:start+rate]=words[i%3]
    assert probe["speech_train"](recording,words,True)["threePartMatches"]==9
    for i in (2,5,8):
        start=(4*i+1)*rate
        recording[start+rate*2//3:start+rate]=0
    damaged = probe["speech_train"](recording,words,True)
    assert damaged["threePartMatches"]==6
    assert len(damaged["incomplete"])==3
    assert all("lateTailMs" not in word for word in damaged["incomplete"])

    # Те же окончания приходят на 300 мс позже. Пауза всё ещё проваливает строгую проверку.
    for i in (2,5,8):
        start = (4*i+1)*rate + 2*rate//3 + 3*rate//10
        tail = words[i%3,2*rate//3:]
        recording[start:start+len(tail)] = tail
    late = probe["speech_train"](recording,words,True)
    assert late["threePartMatches"]==6 and late["completeInterior"]==6
    assert [word.get("lateTailMs") for word in late["incomplete"]] == [300]*3

    # Показания на краю записи диагностические. Частичное слово не засчитывается.
    recording=np.zeros(15*rate)
    anchors={"phraseSeconds":[1.,5.,9.],"phraseSequence":[0,1,2]}
    def tail():
        return probe["edge_evidence"](recording,words,anchors)[0]
    assert tail()["peak"]==0 and max(p["score"] for p in tail()["parts"])==0
    for i in range(3):
        part=words[0,i*rate//3:(i+1)*rate//3]
        start=13*rate+i*rate//100+i*rate//3
        recording[start:start+len(part)]=part
    assert min(p["score"] for p in tail()["parts"])>.7
    recording[13*rate+2*rate//3:]=0
    assert min(p["score"] for p in tail()["parts"])<.7



def check_scoped_voice_counters():
    from tempfile import TemporaryDirectory
    from unittest.mock import patch

    # A busy unrelated socket and an unavailable observer must never look like the test peer.
    rows = ("2 4 example-a example-b ino:83\n    rtt:3/1 bytes_received:321\n"
            "0 9 example-c example-d ino:97\n    rtt:5.5/2 bytes_received:42 bytes_acked:15\n")
    with TemporaryDirectory() as folder, patch.dict(os.environ, ALTNET_AIR_DIAGNOSTICS=folder):
        call = probe["voice_socket"]
        with patch("subprocess.check_output", return_value=rows) as report:
            assert call() == {}
            report.assert_not_called()
            (Path(folder)/"97").touch()
            assert call() == {"recvQueue":0, "sendQueue":9, "tcpRttMs":5.5, "bytes_received":42, "bytes_acked":15}
        with patch("subprocess.check_output", side_effect=FileNotFoundError):
            assert call() == {}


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
    check_segment_evidence()
    check_scoped_voice_counters()
    check("node1", args.first)
    check("node2", args.second)
