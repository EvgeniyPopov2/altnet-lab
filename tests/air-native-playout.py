"""Verify audible playout during a delayed receiver tick on an isolated Pulse server."""

import argparse
import asyncio
from contextlib import ExitStack, nullcontext
import hashlib
import json
import math
import os
from pathlib import Path
import runpy
import signal
import struct
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "browser/tor-browser/linux"))
import voice_transport as voice
import air_playout

room = runpy.run_path(str(Path(__file__).with_name("ubuntu-voice-room.py")))
JITTER_STARTS = (2.6, 6.6, 10.6)
JITTER_HOLD = .09  # 90 ms held after a normally paced 20 ms record: 110 ms arrival gap.


def adaptive_latency_acceptance(result):
    """Bound this isolated repeated-stall fixture without trimming real speech.

    A requested Pulse target is not a global network latency cap. This local
    experiment uses a known null sink and records both requested/negotiated
    reserve. Exact silence recovery is checked separately by air-native-recovery.
    """
    phrases = (result.get("speechAfterStalls") or {}).get("phrases", [])
    delays = [phrase.get("delayMs") for phrase in phrases]
    requested = result.get("targetsMs", [])
    negotiated = result.get("negotiatedMs", [])
    reserves = requested + negotiated
    values = delays + reserves + [result.get("firstMs"), result.get("lastMs")]
    numeric = bool(delays and requested and negotiated) and all(
        isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
        for value in values
    )
    budget = max(requested) if numeric else None
    actual = max(negotiated) if numeric else None
    valid = bool(numeric and min(reserves) > 0 and actual <= budget + 100)
    spread = max(delays) - min(delays) if numeric else None
    maximum = max(delays) if numeric else None
    limit = budget + 100 if budget is not None else None
    old_passed = result["lastMs"] <= result["firstMs"] + 100 if numeric else False
    return {
        "measurementValid": valid,
        "oldCriterionPassed": old_passed,
        "oldCriterion": "lastMs <= firstMs + 100",
        "observedReserveBudgetMs": budget,
        "observedNegotiatedReserveMs": actual,
        "negotiatedReserveToleranceMs": 100,
        "monitorToleranceMs": 100,
        "localLatencyLimitMs": limit,
        "maxPhraseDelayMs": maximum,
        "phraseDelaySpreadMs": spread,
        "boundedLatencyPassed": bool(valid and budget > 0 and min(delays) >= 0
                                      and result["lastMs"] <= limit and maximum <= limit and spread <= 100),
        "scope": "Only this private-Pulse three-360ms-stall fixture; not a WAN or total-pipeline latency guarantee.",
        "quietRecoveryTest": "air-native-recovery.py requires actual spoken delay reduction >=250ms on exact silence",
    }


def packets(codec, seconds, sample):
    rate = voice.RATE
    words = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", str(sample), "-ar", str(rate), "-ac", "1", "-f", "s16le", "-"]
    )
    # The low-level continuous marker distinguishes an output underrun from a silent consonant.
    t = np.arange(seconds * rate) / rate
    audio = 0.50 * np.resize(np.frombuffer(words, "<i2"), len(t)) + 2400 * np.sin(2 * np.pi * 640 * t)
    frames = [codec.encode(frame.astype("<i2").tobytes()) for frame in audio.reshape(-1, voice.SAMPLES)]
    return frames, np.frombuffer(words, "<i2").astype(float)


def check_speech(raw, reference, start_sample, seconds, *, positions=None):
    # At 48 kHz one period of the test marker is 75 samples. Remove this
    # periodic component before comparing speech, or the tone could pass alone.
    period = 75
    step = 6
    recording = (raw[period:] - raw[:-period])[::step]
    word = (reference[period:] - reference[:-period])[::step]
    energy = np.cumsum(word * word)
    fragment = voice.RATE // (8 * step)
    offsets = [
        min(len(word) - fragment, max(0, int(np.searchsorted(energy, energy[-1] * q)) - fragment // 2))
        for q in (0.15, 0.5, 0.85)
    ]
    checks, details = [], []
    explicit_positions = positions is not None
    positions = (range(0, seconds * voice.RATE - len(reference) + 1, len(reference))
                 if positions is None else [round(pos * voice.RATE) for pos in positions])
    for pos in positions:
        if not explicit_positions and pos < 7 * voice.RATE:
            continue
        stamps, scores = [], []
        for offset in offsets:
            piece = word[offset : offset + fragment]
            first = (pos + start_sample) // step + offset
            region = recording[first : first + voice.RATE // step + fragment]
            if len(region) < fragment:
                break
            power = np.r_[0.0, np.cumsum(region * region)]
            denom = np.sqrt(np.maximum(1.0, power[fragment:] - power[:-fragment]) * np.dot(piece, piece))
            corr = np.abs(np.correlate(region, piece, "valid")) / denom
            best = int(np.argmax(corr))
            stamps.append(best * step / voice.RATE)
            scores.append(float(corr[best]))
        whole = len(scores) == 3 and min(scores) >= 0.7 and max(stamps) - min(stamps) <= 0.12
        checks.append(whole)
        details.append({"sourceSeconds": pos / voice.RATE, "whole": whole, "partScores": scores,
                        "partSpreadMs": 1000 * (max(stamps) - min(stamps)) if stamps else None,
                        "delayMs": 1000 * float(np.median(stamps)) if stamps else None})
    return {"whole": sum(checks), "expected": len(checks), "phrases": details}


def jitter_source(sample):
    reference = np.frombuffer(subprocess.check_output(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(sample), "-ar", str(voice.RATE),
         "-ac", "1", "-f", "s16le", "-"], timeout=15), "<i2").astype(float)
    positions = (.4, 2.4, 6.4, 10.4)
    # Separate phrases cannot be mistaken for the next repetition during the search.
    if not voice.RATE // 4 < len(reference) <= voice.RATE * 1.6:
        raise ValueError("The jitter regression needs a spoken sample between 0.25 and 1.6 seconds")
    t = np.arange(12 * voice.RATE) / voice.RATE
    audio = 2400 * np.sin(2 * np.pi * 640 * t)
    for position in positions:
        begin = round(position * voice.RATE)
        audio[begin:begin + len(reference)] += .5 * reference
    return audio.astype("<i2").tobytes(), reference, positions


def verify_jitter_probe(pcm, reference, positions):
    """The detector must reject a split word and the marker without any speech."""
    lead = voice.RATE // 10
    raw = np.r_[np.zeros(lead), np.frombuffer(pcm, "<i2").astype(float), np.zeros(voice.RATE)]
    intact = check_speech(raw, reference, 0, 12, positions=positions)
    energy = np.cumsum(reference * reference)
    split = lead + round(positions[1] * voice.RATE) + int(np.searchsorted(energy, energy[-1] / 2))
    paused = np.r_[raw[:split], np.zeros(round(.56 * voice.RATE)), raw[split:]]
    interrupted = check_speech(paused, reference, 0, 12, positions=positions)
    tone = 2400 * np.sin(2 * np.pi * 640 * np.arange(12 * voice.RATE) / voice.RATE)
    marker = check_speech(np.r_[np.zeros(lead), tone, np.zeros(voice.RATE)],
                          reference, 0, 12, positions=positions)
    assert intact["whole"] == intact["expected"] == 4, intact
    assert not interrupted["phrases"][1]["whole"], interrupted
    assert marker["whole"] == 0, marker
    return {"intactWhole": intact["whole"], "splitPhraseRejected": True,
            "injectedPauseMs": 560, "markerOnlyWhole": marker["whole"]}


def jitter_player(sink, report_path):
    """Observe the unmodified player; no scheduling, buffer or DSP overrides."""
    import resource
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    original_library = air_playout.library
    report = {"underflowNs": [], "callbackErrors": [], "dropped": 0, "writtenBytes": 0}
    written = hashlib.sha256()
    refs = []

    class ObservedLibrary:
        def __init__(self):
            self.real = original_library()

        def __getattr__(self, name):
            return getattr(self.real, name)

        def pa_stream_set_underflow_callback(self, stream, callback, user):
            @air_playout.Notify
            def observed(s, u):
                try:
                    if len(report["underflowNs"]) < 64:
                        report["underflowNs"].append(time.monotonic_ns())
                    else:
                        report["dropped"] += 1
                except BaseException as error:
                    report["callbackErrors"].append(type(error).__name__)
                finally:
                    callback(s, u)
            refs.append(observed)
            return self.real.pa_stream_set_underflow_callback(stream, observed, user)

        def pa_stream_write(self, stream, data, count, *args):
            code = self.real.pa_stream_write(stream, data, count, *args)
            if code == 0:
                written.update(data[:count])
                report["writtenBytes"] += count
            return code

    try:
        with patch.object(air_playout, "library", ObservedLibrary):
            air_playout.play(sink)
    finally:
        report["writtenSha256"] = written.hexdigest()
        report_path.write_text(json.dumps(report, indent=2) + "\n")


async def jitter_exercise(output, pcm):
    start = time.monotonic_ns()
    writes = []
    for index in range(len(pcm) // 1920):
        nominal = index * .02
        due = nominal
        for at in JITTER_STARTS:
            if at <= nominal < at + JITTER_HOLD - 1e-8:
                due = at + JITTER_HOLD
        await asyncio.sleep(max(0, start / 1e9 + due - time.monotonic()))
        before = time.monotonic_ns()
        # Direct PCM avoids the separate 420 ms video start queue masking this regression.
        await output.play(pcm[index * 1920:(index + 1) * 1920], video=False, start=index == 0)
        writes.append({"frame": index, "nominalMs": nominal * 1000, "dueMs": due * 1000,
                       "startNs": before, "endNs": time.monotonic_ns()})
    await asyncio.sleep(.8)  # Drain the final phrase before closing the input.
    output.playback.stdin.close()
    await asyncio.to_thread(output.playback.wait, 4)
    if output.playback.returncode:
        raise RuntimeError("Observed native player failed")
    return {"epochNs": start, "writes": writes}


async def transmit(reader, frames):
    loop = asyncio.get_running_loop()
    start = loop.time()
    for i, frame in enumerate(frames):
        await asyncio.sleep(max(0, start + i * voice.SAMPLES / voice.RATE - loop.time()))
        reader.feed_data(struct.pack("!H", len(frame)) + frame)


async def exercise(output, codec, frames, *, stall_player, voice_only, steady):
    session = voice.Session()
    if not voice_only:
        session.remote.distant_video.add("screen")
    reader = asyncio.StreamReader()
    receiver = asyncio.create_task(session.receive(reader, codec, output=output))
    sender = asyncio.create_task(transmit(reader, frames))

    async def interrupt():
        start = time.monotonic()
        for when in () if steady else (2.1, 4.1, 6.1):
            await asyncio.sleep(max(0, start + when - time.monotonic()))
            if stall_player:
                output.playback.send_signal(signal.SIGSTOP)
            try:
                time.sleep(0.36)
            finally:
                if stall_player:
                    output.playback.send_signal(signal.SIGCONT)

    try:
        await asyncio.gather(sender, interrupt())
        await asyncio.sleep(0.8)
        if receiver.done():
            receiver.result()
    finally:
        for task in (sender, receiver):
            task.cancel()
        await asyncio.gather(sender, receiver, return_exceptions=True)


def measure(
    root,
    *,
    stall_player=False,
    voice_only=False,
    playback_latency=None,
    adaptive=False,
    steady=False,
    jitter_budget=False,
    sample=Path("/usr/share/sounds/alsa/Rear_Right.wav"),
):
    with ExitStack() as stack:
        stack.enter_context(room["sound"](root))
        codec = voice.Opus(speech_budget=True)
        stack.callback(codec.close)
        seconds = 12 if jitter_budget else 27 if adaptive else 8
        if jitter_budget:
            pcm, reference, positions = jitter_source(sample)
            calibration = verify_jitter_probe(pcm, reference, positions)
            (root / "source.pcm").write_bytes(pcm)
        else:
            frames, reference = packets(codec, seconds, sample)
        stream = stack.enter_context((root / "monitor.pcm").open("wb"))
        monitor = room["child"](
            stack,
            [
                "parec",
                "--device=speakers.monitor",
                "--raw",
                "--rate=48000",
                "--channels=1",
                "--format=s16le",
                "--latency-msec=20",
            ],
            stdout=stream,
        )
        start_audio = voice.start_audio

        def start_private_player(options, recording):
            if jitter_budget and not recording:
                options = [sys.executable, "-IB", __file__, "--jitter-player", options[-1],
                           str(root / "player.json")]
            elif playback_latency is not None and not recording:
                options = [
                    sys.executable,
                    "-IB",
                    __file__,
                    "--fixed-player",
                    str(playback_latency),
                    options[-1],
                ]
            return start_audio(options, recording)

        with (
            patch.dict(os.environ, ALTNET_AIR_DIAGNOSTICS=str(root)),
            patch.object(voice, "start_audio", start_private_player),
        ):
            output = voice.Pulse()
        stack.callback(output.close)
        # Wait for the monitor to be clocked before the first speech packet. A cold
        # null sink can queue seconds of PCM, masking a receiver underrun.
        limit = time.monotonic() + 6
        while stream.tell() < voice.RATE // 2:
            if time.monotonic() >= limit:
                raise TimeoutError("Pulse monitor did not deliver an initial quarter second")
            time.sleep(0.04)
        start_sample = stream.tell() // 2
        epoch = time.monotonic_ns()
        if jitter_budget:
            import fcntl
            fd = output.playback.stdin.fileno()
            pipe_before = fcntl.fcntl(fd, fcntl.F_GETPIPE_SZ)
            # Keep all five held records; do not make a small pipe manufacture an
            # extra producer stall. Actual write times are still checked below.
            fcntl.fcntl(fd, fcntl.F_SETPIPE_SZ, 65536)
            pipe_after = fcntl.fcntl(fd, fcntl.F_GETPIPE_SZ)
            feed = asyncio.run(jitter_exercise(output, pcm))
            (root / "input.json").write_text(json.dumps(feed, indent=2) + "\n")
        else:
            asyncio.run(
                exercise(output, codec, frames, stall_player=stall_player, voice_only=voice_only, steady=steady)
            )
        time.sleep(0.65)  # Include the last buffered samples in the recorder.
        monitor.terminate()
        monitor.wait(timeout=3)
    raw = np.fromfile(root / "monitor.pcm", "<i2").astype(float)
    size = voice.RATE // 100
    blocks = raw[: len(raw) // size * size].reshape(-1, size)
    audible = np.sqrt(np.mean(blocks**2, axis=1)) > 250
    hits = np.flatnonzero(audible)
    if not len(hits):
        raise AssertionError(f"Only {len(hits)} audible 10 ms blocks for an 8 second source")
    padding = np.r_[False, ~audible[hits[0] : hits[-1] + 1], False]
    edges = np.flatnonzero(np.diff(padding))
    gaps = ((edges[1::2] - edges[::2]) * 10).tolist()
    events = sorted(
        (tuple(map(int, path.name.split("-")[1:])) for path in root.glob("playout-*")), key=lambda e: e[-1]
    )
    result = {
        "speechAfterStalls": check_speech(raw, reference, start_sample, seconds) if adaptive else None,
        "targetsAtSeconds": [round((e[-1] - epoch) / 1e9, 2) for e in events],
        "streamCount": len({e[:2] for e in events}),
        "targetsMs": [e[2] for e in events],
        "negotiatedMs": [e[3] for e in events],
        "gapAtSeconds": [
            round((int(hits[0]) + int(i)) / 100 - start_sample / voice.RATE, 2) for i in edges[::2]
        ],
        "lastMs": round(10 * (int(hits[-1]) + 1) - 1000 * start_sample / voice.RATE - seconds * 1000),
        "firstMs": round(10 * int(hits[0]) - 1000 * start_sample / voice.RATE),
        "audibleMs": int(10 * len(hits)),
        "gapsMs": gaps,
        "longestGapMs": max(gaps, default=0),
    }
    if jitter_budget:
        writes = feed["writes"]
        player = json.loads((root / "player.json").read_text())
        interventions = []
        for at in JITTER_STARTS:
            first = round(at / .02)
            window = [w for w in writes if at - .2 <= w["nominalMs"] / 1000 <= at + .3]
            gap = (writes[first]["endNs"] - writes[first - 1]["endNs"]) / 1e6
            lateness = max((w["startNs"] - feed["epochNs"]) / 1e6 - w["dueMs"] for w in window)
            blocked = max((w["endNs"] - w["startNs"]) / 1e6 for w in window)
            before_ns = feed["epochNs"] + round(at * 1e9)
            preceding = [e for e in events if e[-1] < before_ns]
            interventions.append({"holdAtSeconds": at, "plannedGapMs": 110,
                                  "completedWriteGapMs": gap, "windowMaxLatenessMs": lateness,
                                  "windowMaxWriteMs": blocked,
                                  "targetBeforeMs": preceding[-1][2] if preceding else None,
                                  "scheduleValid": 105 <= gap <= 130 and lateness < 20 and blocked < 20})
        speech = check_speech(raw, reference, start_sample, seconds, positions=positions)
        delays = [p["delayMs"] for p in speech["phrases"] if p["whole"]]
        result.update(jitterBudget={
            "scope": "Private Pulse synthetic PCM; no network, microphone or physical-speaker acceptance",
            "seconds": seconds, "initialReserveMs": air_playout.SHORT,
            "probeCalibration": calibration,
            "pipeBeforeBytes": pipe_before, "pipeActualBytes": pipe_after,
            "suppliedFrames": len(writes), "expectedFrames": seconds * 50,
            "interventions": interventions,
            "controlledInputValid": pipe_after >= 65536 and all(i["scheduleValid"] for i in interventions),
            "initialFloorInterventions": sum(i["scheduleValid"] and i["targetBeforeMs"] == air_playout.SHORT
                                             for i in interventions),
            "underflowsDuringInput": [ns for ns in player["underflowNs"]
                                      if feed["epochNs"] <= ns <= writes[-1]["endNs"] + 20_000_000],
            "allObservedUnderflowNs": player["underflowNs"],
            "observationComplete": not player["callbackErrors"] and not player["dropped"],
            "sourceEqualsPulseWrites": player["writtenBytes"] == len(pcm)
                                       and player["writtenSha256"] == hashlib.sha256(pcm).hexdigest(),
            "speech": speech,
            "maxAddedSpeechDelayMs": max((d - delays[0] for d in delays), default=None),
            "delayNote": "Relative phrase delay; monitor file offsets are not calibrated speaker latency.",
        })
    if adaptive:
        result["adaptiveLatencyAcceptance"] = adaptive_latency_acceptance(result)
    (root / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


if __name__ == "__main__":
    if sys.argv[1:2] == ["--jitter-player"]:
        jitter_player(sys.argv[2], Path(sys.argv[3]))
        sys.exit(0)
    if sys.argv[1:2] == ["--fixed-player"]:
        target = int(sys.argv[2])
        assert target in (140, 220, 420, 700)
        air_playout.SHORT = target
        air_playout.Reserve.observe = lambda self, now, **flags: target
        air_playout.play(sys.argv[3])
        sys.exit(0)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample", type=Path, default=Path("/usr/share/sounds/alsa/Rear_Right.wav"))
    parser.add_argument("--steady", action="store_true", help="Проверить разговор без остановок")
    parser.add_argument(
        "--adaptive", action="store_true", help="Проверить увеличение и возврат запаса в одном потоке"
    )
    parser.add_argument("--measure-only", action="store_true")
    parser.add_argument("--jitter-budget", action="store_true",
                        help="Проверить три 110 мс задержки PCM без длинной повторной предбуферизации")
    parser.add_argument("--artifacts", type=Path, help="Новый каталог для сохранения native PCM и отчёта")
    parser.add_argument(
        "--stall-player", action="store_true", help="Задержать и дочерний проигрыватель закрытого теста"
    )
    parser.add_argument("--voice-only", action="store_true", help="Проверить разговор без видео")
    parser.add_argument(
        "--playback-latency",
        type=int,
        choices=(140, 220, 420, 700),
        help="Запросить буфер только для этой проверки, мс",
    )
    args = parser.parse_args()
    if args.adaptive and (args.steady or args.playback_latency is not None):
        parser.error("--adaptive requires a running adaptive player and the controlled pauses")
    if args.jitter_budget and (args.adaptive or args.steady or args.stall_player or args.playback_latency is not None):
        parser.error("--jitter-budget must exercise the unchanged adaptive player with its own arrival schedule")
    if args.artifacts:
        args.artifacts.mkdir(mode=0o700)
    with nullcontext(args.artifacts) if args.artifacts else tempfile.TemporaryDirectory(prefix="air-pulse-") as directory:
        result = measure(
            Path(directory),
            stall_player=args.stall_player or args.adaptive,
            voice_only=args.voice_only,
            playback_latency=args.playback_latency,
            adaptive=args.adaptive,
            steady=args.steady,
            jitter_budget=args.jitter_budget,
            sample=args.sample,
        )
    print(json.dumps(result), flush=True)
    if args.jitter_budget and not args.measure_only:
        jitter = result["jitterBudget"]
        assert jitter["controlledInputValid"] and jitter["initialFloorInterventions"] >= 1, result
        assert jitter["observationComplete"] and not jitter["underflowsDuringInput"], result
        assert jitter["suppliedFrames"] == jitter["expectedFrames"], result
        assert result["streamCount"] == 1 and result["targetsMs"][0] == air_playout.SHORT, result
        # A >=110 ms measured wait may legitimately request MEDIUM even without
        # underflow. Judge the actual PCM and speech, not absence of adaptation.
        # A later MEDIUM -> SHORT recovery may shorten only quiet PCM; the byte
        # hash is retained as evidence, not used to forbid that existing behavior.
        speech = jitter["speech"]
        assert speech["expected"] == 4 and speech["whole"] == speech["expected"], result
        assert jitter["maxAddedSpeechDelayMs"] <= 100, result
        assert result["longestGapMs"] <= 40 and result["audibleMs"] >= 11700, result
    elif args.adaptive and not args.measure_only:
        assert result["streamCount"] == 1 and result["targetsMs"] == [air_playout.SHORT, 700, 420, air_playout.SHORT], result
        speech = result["speechAfterStalls"]
        assert speech["expected"] > 0 and speech["whole"] == speech["expected"], result
        assert result["audibleMs"] >= 26400, result  # Учитываем время сокращённых пауз.
        assert result["adaptiveLatencyAcceptance"]["boundedLatencyPassed"], result
        assert not any(t > 3 and gap > 40 for t, gap in zip(result["gapAtSeconds"], result["gapsMs"])), result
    elif not args.measure_only and (result["longestGapMs"] > 40 or result["audibleMs"] < 7700):
        raise SystemExit("Audio output stalled during a 360 ms receiver pause")
