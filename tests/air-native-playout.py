"""Verify audible playout during a delayed receiver tick on an isolated Pulse server."""
import argparse
import asyncio
from contextlib import ExitStack, suppress
import json
from pathlib import Path
import runpy
import struct
import subprocess
import sys
import tempfile
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "browser/tor-browser/linux"))
import voice_transport as voice

room = runpy.run_path(str(Path(__file__).with_name("ubuntu-voice-room.py")))


def packets(codec):
    rate = voice.RATE
    words = subprocess.check_output(["ffmpeg", "-v", "error", "-i", "/usr/share/sounds/alsa/Rear_Right.wav",
                                     "-ar", str(rate), "-ac", "1", "-f", "s16le", "-"])
    # The low-level continuous marker distinguishes an output underrun from a silent consonant.
    t = np.arange(8 * rate) / rate
    audio = .50 * np.resize(np.frombuffer(words, "<i2"), len(t)) + 2400 * np.sin(2*np.pi*640*t)
    return [codec.encode(frame.astype("<i2").tobytes()) for frame in audio.reshape(-1, voice.SAMPLES)]


async def transmit(reader, frames):
    loop = asyncio.get_running_loop()
    start = loop.time()
    for i, frame in enumerate(frames):
        await asyncio.sleep(max(0, start + i * voice.SAMPLES / voice.RATE - loop.time()))
        reader.feed_data(struct.pack("!H", len(frame)) + frame)


async def exercise(output, codec, frames):
    session = voice.Session()
    session.remote.distant_video.add("screen")
    reader = asyncio.StreamReader()
    receiver = asyncio.create_task(session.receive(reader, codec, output=output))
    sender = asyncio.create_task(transmit(reader, frames))
    async def interrupt():
        start = time.monotonic()
        for when in (2.1, 4.1, 6.1):
            await asyncio.sleep(max(0, start + when - time.monotonic()))
            time.sleep(.36)  # Only this test process stalls; the Pulse server and recorder stay runnable.
    try:
        await asyncio.gather(sender, interrupt())
        await asyncio.sleep(.8)
        if receiver.done():
            receiver.result()
    finally:
        for task in (sender, receiver):
            task.cancel()
        await asyncio.gather(sender, receiver, return_exceptions=True)


def measure(root):
    with ExitStack() as stack:
        stack.enter_context(room["sound"](root))
        codec = voice.Opus(speech_budget=True)
        stack.callback(codec.close)
        frames = packets(codec)
        stream = stack.enter_context((root / "monitor.pcm").open("wb"))
        monitor = room["child"](stack, ["parec", "--device=speakers.monitor", "--raw", "--rate=48000",
                                       "--channels=1", "--format=s16le", "--latency-msec=20"], stdout=stream)
        output = voice.Pulse()
        stack.callback(output.close)
        # Wait for the monitor to be clocked before the first speech packet. A cold
        # null sink can queue seconds of PCM, masking a receiver underrun.
        limit = time.monotonic() + 6
        while stream.tell() < voice.RATE // 2:
            if time.monotonic() >= limit:
                raise TimeoutError("Pulse monitor did not deliver an initial quarter second")
            time.sleep(.04)
        asyncio.run(exercise(output, codec, frames))
        monitor.terminate()
        monitor.wait(timeout=3)
    raw = np.fromfile(root / "monitor.pcm", "<i2").astype(float)
    size = voice.RATE // 100
    blocks = raw[:len(raw)//size*size].reshape(-1, size)
    audible = np.sqrt(np.mean(blocks**2, axis=1)) > 250
    hits = np.flatnonzero(audible)
    if not len(hits):
        raise AssertionError(f"Only {len(hits)} audible 10 ms blocks for an 8 second source")
    padding = np.r_[False, ~audible[hits[0]:hits[-1]+1], False]
    edges = np.flatnonzero(np.diff(padding))
    gaps = ((edges[1::2] - edges[::2])*10).tolist()
    return {"audibleMs": int(10*len(hits)), "gapsMs": gaps, "longestGapMs": max(gaps, default=0)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--measure-only", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="air-pulse-") as directory:
        result = measure(Path(directory))
    print(json.dumps(result), flush=True)
    if not args.measure_only and (result["longestGapMs"] > 40 or result["audibleMs"] < 7700):
        raise SystemExit("Audio output stalled during a 360 ms receiver pause")
