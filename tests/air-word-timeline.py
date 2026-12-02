"""Локализация пауз синтетической речи в изолированном интернет-тесте Ubuntu."""
import base64
import bisect
import hashlib
import inspect
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
import time

# Отсчёты 48 кГц, один голосовой пакет соответствует 20 мс.
FRAME = struct.Struct("!QQQQQH12s1920s")
SENT = struct.Struct("!Q12s")
TICK = struct.Struct("!QQ")
SIZES = {"capture": FRAME, "play": FRAME, "sent": SENT, "tick": TICK}


def fixture_dir():
    folder = Path(os.environ["ALTNET_AIR_DIAGNOSTICS"])
    runtime = folder.parent / "pa"
    if (folder.name != "active-media" or folder.is_symlink() or folder.resolve() != folder
            or folder.stat().st_uid != os.geteuid() or folder.stat().st_mode & 0o077
            or os.environ.get("PULSE_SERVER") != "unix:" + str(runtime / "socket")
            or os.environ.get("PULSE_SOURCE") != "mic.monitor" or os.environ.get("PULSE_SINK") != "speakers"
            or not stat.S_ISSOCK((runtime / "socket").stat().st_mode)):
        raise ValueError("Требуются изолированные синтетические устройства")
    conf = (runtime / "server.pa").read_text().splitlines()
    modules = [line.split()[1] for line in conf if line.startswith("load-module ")]
    if (modules != ["module-native-protocol-unix", "module-null-sink", "module-null-sink"]
            or not any("sink_name=mic " in line for line in conf)
            or not any("sink_name=speakers " in line for line in conf)):
        raise ValueError("Доступны только два тестовых устройства Pulse")
    return folder


def qa_write(stage, record):
    if not hasattr(qa_write, "streams"):
        qa_write.folder = fixture_dir()
        qa_write.streams = {}
    if stage not in qa_write.streams:
        path = qa_write.folder / ("word-" + stage)
        qa_write.streams[stage] = os.open(path, os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_WRONLY, 0o600)
    if os.write(qa_write.streams[stage], record) != len(record):
        raise OSError("Неполная тестовая запись")


def qa_frame(stage, packet, pcm, read_at, decoded=0, begin=0, end=0, until=0, queued=0):
    tag = hashlib.sha256(packet).digest()[:12]
    qa_write(stage, struct.pack("!QQQQQH12s1920s", read_at, decoded, begin, end, until, queued, tag, pcm))


def qa_sent(packet):
    if packet:
        qa_write("sent", struct.pack("!Q12s", time.monotonic_ns(), hashlib.sha256(packet).digest()[:12]))


def instrument(source):
    functions = [fixture_dir, qa_write, qa_frame, qa_sent]
    hooks = [
        ("    latency = 40 if recording else 140",
         "    latency = 40 if recording else 140\n    if not recording:\n        fixture_dir()\n        latency = 700"),
        ("class VoiceError(", "\n".join(inspect.getsource(fn) for fn in functions) + "\n\nclass VoiceError("),
        ("                    pcm = self.session.noise.process(pcm)",
         "                    captured_at = time.monotonic_ns()\n                    pcm = self.session.noise.process(pcm)"),
        ("                            packet = codecs[distant].encode(pcm)",
         "                            packet = codecs[distant].encode(pcm)\n                            qa_frame('capture', packet, pcm, captured_at)"),
        ('            writer.write(b"".join(group))',
         '            writer.write(b"".join(group))\n            for record in group:\n                qa_sent(record[2:])'),
        ("                meter.packet_received()", "                read_at = time.monotonic_ns()\n                meter.packet_received()"),
        ("                await packets.put(pcm)", "                await packets.put((pcm, packet, read_at, time.monotonic_ns()))"),
        ("                pcm = await packets.get()", "                pcm, packet, read_at, decoded = await packets.get()"),
        ("                await output.play(pcm)", "                begin = time.monotonic_ns()\n                await output.play(pcm)"),
        ("                if first_frame:\n", "                qa_frame('play', packet, pcm, read_at, decoded, begin, round(now*1e9), round(reserve.output_until*1e9), packets.qsize())\n                if first_frame:\n"),
    ]
    for anchor, replacement in hooks:
        if source.count(anchor) != 1:
            raise ValueError("Изменилась точка измерения " + anchor.strip())
        source = source.replace(anchor, replacement)
    compile(source, "voice_transport.py", "exec")
    return source


def timer(folder):
    if folder != fixture_dir():
        raise ValueError("Недопустимый каталог таймера")
    previous = time.monotonic_ns()
    finish = previous + 900_000_000_000
    while previous < finish:
        time.sleep(.020)
        now = time.monotonic_ns()
        qa_write("tick", TICK.pack(previous, now))
        previous = now


def offsets(folder):
    result = {}
    for stage, fmt in SIZES.items():
        path = folder / ("word-" + stage)
        size = path.stat().st_size if path.exists() else 0
        result[stage] = size - size % fmt.size
    return result


def entries(folder, stage, start, end):
    if start == end:
        return []
    with (folder / ("word-" + stage)).open("rb") as stream:
        stream.seek(start)
        return list(SIZES[stage].iter_unpack(stream.read(end - start)))


def normalized_pcm(rows):
    import numpy as np
    raw = b"".join(row[-1] for row in rows)
    decoded = subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-f", "s16le", "-ar", "48000",
                                       "-ac", "1", "-i", "pipe:0", "-ar", "16000", "-f", "s16le", "pipe:1"], input=raw)
    return np.frombuffer(decoded, "<i2")


def ms(ns):
    return round(ns / 1e6, 1)


def gap_details(a, b, where, timer_ticks, origin):
    start, end = a[where], b[where]
    overlap = max((max(0, min(end, hi) - max(start, lo))
                   for lo, hi in timer_ticks if hi-lo >= 60_000_000), default=0)
    return {"startMs": ms(start-origin), "ms": ms(end-start), "timerOverlapMs": ms(overlap)}


def word_rows(rows, stamps, raw, evidence, reference, training, origin, timer_ticks, stage, wire):
    import numpy as np
    words = []
    rate = 16000
    for stamp, index in zip(training.get("phraseSeconds", []), training.get("phraseSequence", [])):
        word = reference[index]
        if stamp < .125 or stamp + len(word)/rate + .125 > training["seconds"]:
            continue
        center = bisect.bisect_left(stamps, origin + round(stamp * 1e9))
        # У слова три разных соседа по циклу. Окно короче периода между словами.
        parts = evidence(raw, word, center*.02, round(rate*1.65))
        if len(parts) != 3:
            continue
        # Входная координата word_evidence — предполагаемое начало всего слова.
        energy = np.cumsum(word * word)
        hot = [np.searchsorted(energy, energy[-1]*p)/rate for p in (.15,.5,.85)]
        centers = [p["start"]+t for p,t in zip(parts,hot)]
        lo = max(0, int((min(centers)-.09)/.02))
        hi = min(len(rows), int((max(centers)+.09)/.02)+1)
        selected = rows[lo:hi]
        if len(selected) < 3:
            continue
        row = {"word": index, "monitorSeconds": stamp, "nativeParts": parts,
               "packets": base64.b64encode(b"".join(r[6] for r in selected)).decode("ascii")}
        pairs = list(zip(selected, selected[1:]))
        stage_col = 3 if stage == "play" else 0
        a,b = max(pairs, key=lambda pair: pair[1][stage_col]-pair[0][stage_col])
        row["writeGap" if stage=="play" else "captureGap"] = gap_details(a,b,stage_col,timer_ticks,origin)
        if stage == "play":
            # Индексы и выходное время относятся к одному и тому же кадру.
            a,b = max(pairs, key=lambda pair: pair[1][3]-pair[0][4])
            uncovered = gap_details(a,b,3,timer_ticks,origin)
            uncovered.update(uncoveredMs=ms(max(0,b[3]-a[4])), nativeLeadBeforeMs=ms(a[4]-a[3]),
                             decodedBeforeGap=sum(a[3] >= x[1] for x in selected[selected.index(a)+1:]),
                             queueBefore=a[5], blockedWriteMs=ms(b[3]-b[2]))
            row["leastCoverage"] = uncovered
            a,b = max(pairs, key=lambda pair: pair[1][0]-pair[0][0])
            row["arrivalGap"] = gap_details(a,b,0,timer_ticks,origin)
        else:
            unique = [wire.get(x[6]) for x in selected]
            row["sentMatches"] = sum(isinstance(t,int) for t in unique)
            # Повторяющийся пакет тишины не имеет уникальной позиции.
            sent = [(a,b) for a,b in zip(unique,unique[1:]) if isinstance(a,int) and isinstance(b,int) and b>=a]
            if sent:
                a,b=max(sent,key=lambda pair:pair[1]-pair[0])
                row["sentGap"] = gap_details((a,),(b,),0,timer_ticks,origin)
        words.append(row)
    return words


def analyze(folder, initial, end, origin, local, remote, results, evidence):
    ticks = entries(folder, "tick", initial["tick"], end["tick"])
    if not ticks:
        raise ValueError("Нет независимых отсчётов времени")
    wire = {}
    for stamp, tag in entries(folder,"sent",initial["sent"],end["sent"]):
        wire[tag] = stamp if tag not in wire else None
    report = {"timerMaxMs":max(ms(b-a) for a,b in ticks)}
    for stage, words, train in (("capture",local,results["localMicrophone"]),("play",remote,results)):
        rows = entries(folder,stage,initial[stage],end[stage])
        if not rows:
            report[stage] = []
            continue
        times = [r[3 if stage=="play" else 0] for r in rows]
        report[stage] = word_rows(rows,times,normalized_pcm(rows),evidence,words,train,origin,ticks,stage,wire)
    return report


if __name__ == "__main__":
    if len(sys.argv)==3 and sys.argv[1]=="--timer":
        timer(Path(sys.argv[2]))
    else:
        source, target = map(Path, sys.argv[1:])
        if source.resolve()==target.resolve() or target.exists():
            raise ValueError("Требуется новая испытательная копия")
        target.write_text(instrument(source.read_text()), encoding="utf-8")
