"""Испытательный модуль для двух синтетических устройств в закрытом сеансе PulseAudio."""
import hashlib
from pathlib import Path
import struct
import subprocess
import sys

HEADER = struct.Struct("!QI")
STAGES = ("capture", "wire", "arrival", "play", "drop", "buffer")


def qa_monitor(folder):
    import asyncio
    import os
    import sys
    import threading
    import time
    main_thread = threading.get_ident()
    loop = asyncio.get_running_loop()
    stats = Path(f"/proc/self/task/{os.getpid()}/schedstat")
    # Stored only in the private, synthetic Pulse fixture. Count runnable wait separately from CPU.
    def frames(frame):
        parts = []
        while frame and len(parts) < 12:
            parts.append(f"{Path(frame.f_code.co_filename).name}:{frame.f_code.co_name}:{frame.f_lineno}")
            frame = frame.f_back
        return "|".join(parts)
    def sample():
        with (folder / "synthetic-scheduler").open("a", buffering=1) as log:
            while not loop.is_closed():
                cpu, wait, _ = stats.read_text().split()
                top = sys._current_frames().get(main_thread)
                print(time.monotonic_ns(),cpu,wait,frames(top),file=log)
                time.sleep(.025)
    threading.Thread(target=sample, daemon=True).start()
    original = asyncio.events.Handle._run
    log = (folder / "synthetic-callbacks").open("a", buffering=1)
    def observed(handle):
        cb = handle._callback
        target = getattr(cb, "__self__", None)
        coroutine = target.get_coro() if isinstance(target, asyncio.Task) else None
        name = getattr(coroutine, "__qualname__", None) or getattr(cb, "__qualname__", type(cb).__name__)
        before = time.monotonic_ns()
        cpu = time.thread_time_ns()
        try:
            return original(handle)
        finally:
            after = time.monotonic_ns()
            if after-before > 50_000_000:
                print(before,after,time.thread_time_ns()-cpu,name,file=log)
    asyncio.events.Handle._run = observed


def scheduler_window(folder, start, end, stalls):
    samples = []
    for line in (folder / "synthetic-scheduler").read_text().splitlines():
        bits=line.split(" ",3)
        if len(bits)==4 and start-100_000_000 <= int(bits[0]) <= end+100_000_000:
            samples.append((int(bits[0]),int(bits[1]),int(bits[2]),bits[3]))
    callbacks = []
    for line in (folder / "synthetic-callbacks").read_text().splitlines():
        bits=line.split(" ",3)
        if len(bits)==4 and start <= int(bits[1]) <= end:
            callbacks.append((int(bits[0]),int(bits[1]),int(bits[2]),bits[3]))
    result=[]
    for seconds,duration in sorted(stalls,key=lambda x:-x[1])[:10]:
        hi = start+round(seconds*1e9)
        lo = hi-duration*1_000_000
        # Samples either side bound the CPU and run-queue accounting error.
        earlier = [s for s in samples if s[0]<=lo]
        later = [s for s in samples if s[0]>=hi]
        if not earlier or not later:continue
        x,y=earlier[-1],later[0]
        stacks={}
        times=[]
        for t,_,_,stack in samples:
            if x[0]<=t<=y[0]:
                stacks[stack]=stacks.get(stack,0)+1
                times.append(t)
        result.append(dict(sec=seconds,gapMs=duration,spanMs=round((y[0]-x[0])/1e6),cpuMs=round((y[1]-x[1])/1e6),runnableWaitMs=round((y[2]-x[2])/1e6),
            samplerGapMs=max([round((b-a)/1e6) for a,b in zip(times,times[1:])] or [0]),
            stacks=sorted(stacks.items(),key=lambda v:-v[1])[:3],
            callbacks=[[round((b-a)/1e6),round(cpu/1e6),name] for a,b,cpu,name in callbacks if a<=hi and b>=lo][:8]))
    return result


def qa_audio(stage, data=b""):
    import os
    import stat
    import time
    if not hasattr(qa_audio, "files"):
        qa_audio.files = {}
        folder = Path(os.environ.get("ALTNET_AIR_DIAGNOSTICS", "/nonexistent"))
        runtime = folder.parent / "pa"
        qa_audio.folder = None
        if (folder.name == "active-media" and folder.is_dir()
                and os.environ.get("PULSE_SERVER") == "unix:" + str(runtime / "socket")
                and os.environ.get("PULSE_SOURCE") == "mic.monitor"
                and os.environ.get("PULSE_SINK") == "speakers"
                and stat.S_ISSOCK((runtime / "socket").stat().st_mode)
                and folder.stat().st_uid == os.geteuid() and folder.stat().st_mode & 0o077 == 0):
            qa_audio.folder = folder
            qa_monitor(folder)
    if qa_audio.folder is None:
        return
    if stage not in qa_audio.files:
        path = qa_audio.folder / ("synthetic-" + stage)
        qa_audio.files[stage] = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    os.write(qa_audio.files[stage], struct.pack("!QI", time.monotonic_ns(), len(data)) + data)


def instrument(source):
    import inspect
    insertions = [
        ("class VoiceError(Exception):", inspect.getsource(qa_monitor) + "\n\n" + inspect.getsource(qa_audio) + "\n\nclass VoiceError(Exception):"),
        ("                    pcm = self.session.noise.process(pcm)", '                    qa_audio("capture", pcm)\n                    pcm = self.session.noise.process(pcm)'),
        ("                    if queue.full():\n                        queue.get_nowait()", '                    if queue.full():\n                        qa_audio("drop")\n                        queue.get_nowait()'),
        ('            writer.write(b"".join(group))', '            for record in group:\n                qa_audio("wire", record[2:])\n            writer.write(b"".join(group))'),
        ("                meter.packet_received()\n", '                qa_audio("arrival", packet)\n                meter.packet_received()\n'),
        ("                await output.play(pcm)\n", '                await output.play(pcm)\n                qa_audio("play", pcm)\n                qa_audio("buffer", struct.pack("!HH",packets.qsize(), reserve.milliseconds(time.monotonic()) or 0))\n'),
    ]
    for key, replacement in insertions:
        if source.count(key) != 1:
            raise ValueError(f"Исходная точка измерения изменилась: {key.strip()}")
        source = source.replace(key, replacement)
    compile(source, "voice_transport.py", "exec")
    return source


def entries(path, start, end):
    if start == end:
        return []
    with path.open("rb") as stream:
        stream.seek(start)
        raw = stream.read(end-start)
    pos = 0
    rows = []
    while pos < len(raw):
        stamp, length = HEADER.unpack_from(raw, pos)
        pos += HEADER.size
        if length > 1920 or pos + length > len(raw):
            raise ValueError("Повреждена граница измерения")
        rows.append((stamp, raw[pos:pos+length]))
        pos += length
    return rows


def packet_spans(rows):
    # Равные участки на двух машинах сравниваются без синхронизации часов.
    spans = []
    previous = anchor = None
    count = 0
    digest = hashlib.sha256()
    for _, packet in rows:
        digest.update(struct.pack("!H", len(packet)) + packet)
        count += 1
        key = hashlib.sha256(packet).digest()
        if (key[0] & 31) == 0 and key != previous:
            if anchor is not None:
                spans.append([anchor, key[:8].hex(), count, digest.hexdigest()[:32]])
            anchor = key[:8].hex()
            count = 0
            digest = hashlib.sha256()
        previous = key
    return spans


def offsets(folder):
    return {stage: path.stat().st_size if path.exists() else 0
            for stage in STAGES for path in [folder / ("synthetic-" + stage)]}


def inspect_interval(folder, initial, end, started, local, remote, train, codec_type):
    import numpy as np
    result = {}
    for stage in STAGES:
        rows = entries(folder/("synthetic-"+stage), initial[stage], end[stage])
        r = result[stage] = {"frames": len(rows)}
        if not rows:
            continue
        stamps = [s for s,_ in rows]
        r["stalls"] = [[round((b-started)/1e9, 3), round((b-a)/1e6)] for a,b in zip(stamps,stamps[1:]) if b-a>100_000_000][:100]
        if stage == "buffer":
            queue = [(t, *struct.unpack("!HH", data)) for t,data in rows]
            r["aroundStalls"] = [[round((b[0]-started)/1e9,3), round((b[0]-a[0])/1e6), *a[1:], *b[1:]]
                 for a,b in zip(queue,queue[1:]) if b[0]-a[0]>100_000_000][:100]
            continue
        if stage == "drop":
            continue
        if stage in ("wire", "arrival"):
            r["spans"] = packet_spans(rows)
        if stage == "arrival":
            continue
        if stage == "wire":
            codec = codec_type()
            try:
                pcm = b"".join(codec.decode(data) for _,data in rows if data)
            finally:
                codec.close()
        else:
            pcm = b"".join(data for _,data in rows)
        # Тот же полосовой фильтр ffmpeg, которым создаётся эталон 16 кГц.
        samples = subprocess.run(["ffmpeg","-nostdin","-v","error","-f","s16le","-ar","48000","-ac","1","-i","pipe:0","-ar","16000","-f","s16le","pipe:1"],
                                 input=pcm,stdout=subprocess.PIPE,check=True).stdout
        reference = remote if stage == "play" else local
        r["speech"] = train(np.frombuffer(samples,dtype="<i2"), reference, True)
    result["scheduling"] = scheduler_window(folder, started, __import__("time").monotonic_ns(), result["play"].get("stalls",[]))
    return result


if __name__ == "__main__":
    source, target = map(Path, sys.argv[1:])
    if source.resolve() == target.resolve():
        raise ValueError("Требуется отдельная испытательная копия")
    target.write_text(instrument(source.read_text()), encoding="utf-8")
