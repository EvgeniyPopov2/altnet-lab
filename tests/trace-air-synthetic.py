"""Испытательный модуль для двух синтетических устройств в закрытом сеансе PulseAudio."""
import hashlib
from pathlib import Path
import struct
import subprocess
import sys

HEADER = struct.Struct("!QI")
STAGES = ("capture", "wire", "arrival", "play", "drop")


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
    if qa_audio.folder is None:
        return
    if stage not in qa_audio.files:
        path = qa_audio.folder / ("synthetic-" + stage)
        qa_audio.files[stage] = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    os.write(qa_audio.files[stage], struct.pack("!QI", time.monotonic_ns(), len(data)) + data)


def instrument(source):
    import inspect
    insertions = [
        ("class VoiceError(Exception):", inspect.getsource(qa_audio) + "\n\nclass VoiceError(Exception):"),
        ("                    pcm = self.session.noise.process(pcm)", '                    qa_audio("capture", pcm)\n                    pcm = self.session.noise.process(pcm)'),
        ("                    if queue.full():\n                        queue.get_nowait()", '                    if queue.full():\n                        qa_audio("drop")\n                        queue.get_nowait()'),
        ('            writer.write(b"".join(group))', '            for record in group:\n                qa_audio("wire", record[2:])\n            writer.write(b"".join(group))'),
        ("                meter.packet_received()\n", '                qa_audio("arrival", packet)\n                meter.packet_received()\n'),
        ("                await output.play(pcm)\n", '                await output.play(pcm)\n                qa_audio("play", pcm)\n'),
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
    return result


if __name__ == "__main__":
    source, target = map(Path, sys.argv[1:])
    if source.resolve() == target.resolve():
        raise ValueError("Требуется отдельная испытательная копия")
    target.write_text(instrument(source.read_text()), encoding="utf-8")
