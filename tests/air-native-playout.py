"""Verify audible playout during a delayed receiver tick on an isolated Pulse server."""

import argparse
import asyncio
from contextlib import ExitStack
import json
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


def check_speech(raw, reference, start_sample, seconds):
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
    checks = []
    for pos in range(0, seconds * voice.RATE - len(reference) + 1, len(reference)):
        if pos < 7 * voice.RATE:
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
        checks.append(len(scores) == 3 and min(scores) >= 0.7 and max(stamps) - min(stamps) <= 0.12)
    return {"whole": sum(checks), "expected": len(checks)}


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
    sample=Path("/usr/share/sounds/alsa/Rear_Right.wav"),
):
    with ExitStack() as stack:
        stack.enter_context(room["sound"](root))
        codec = voice.Opus(speech_budget=True)
        stack.callback(codec.close)
        seconds = 27 if adaptive else 8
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
            if playback_latency is not None and not recording:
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
    return {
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


if __name__ == "__main__":
    if sys.argv[1:2] == ["--fixed-player"]:
        target = int(sys.argv[2])
        assert target in (140, 420, 700)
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
    parser.add_argument(
        "--stall-player", action="store_true", help="Задержать и дочерний проигрыватель закрытого теста"
    )
    parser.add_argument("--voice-only", action="store_true", help="Проверить разговор без видео")
    parser.add_argument(
        "--playback-latency",
        type=int,
        choices=(140, 420, 700),
        help="Запросить буфер только для этой проверки, мс",
    )
    args = parser.parse_args()
    if args.adaptive and (args.steady or args.playback_latency is not None):
        parser.error("--adaptive requires a running adaptive player and the controlled pauses")
    with tempfile.TemporaryDirectory(prefix="air-pulse-") as directory:
        result = measure(
            Path(directory),
            stall_player=args.stall_player or args.adaptive,
            voice_only=args.voice_only,
            playback_latency=args.playback_latency,
            adaptive=args.adaptive,
            steady=args.steady,
            sample=args.sample,
        )
    print(json.dumps(result), flush=True)
    if args.adaptive and not args.measure_only:
        assert result["streamCount"] == 1 and result["targetsMs"] == [140, 700, 420, 140], result
        speech = result["speechAfterStalls"]
        assert speech["expected"] > 0 and speech["whole"] == speech["expected"], result
        assert result["audibleMs"] >= 26400, result  # Учитываем время сокращённых пауз.
        assert result["lastMs"] <= result["firstMs"] + 100, result
        assert not any(t > 3 and gap > 40 for t, gap in zip(result["gapAtSeconds"], result["gapsMs"])), result
    elif not args.measure_only and (result["longestGapMs"] > 40 or result["audibleMs"] < 7700):
        raise SystemExit("Audio output stalled during a 360 ms receiver pause")
