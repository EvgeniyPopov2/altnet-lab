"""Поток VP8 для дальнего Эфира. Кодек работает в отдельном процессе без доступа к камере."""
import asyncio
from collections import deque
from contextlib import asynccontextmanager
import io
import os
import sys
import time


# width, height, fps, целевой битрейт без заголовков транспорта.
MODES = ((160, 90, 15, 19000), (320, 180, 15, 46000), (160, 90, 6, 12000))
WIRE_LIMIT = 16000
JPEG_LIMIT = 49152
ACK_EVERY = 4


def valid_packet(data, mode, first):
    if mode not in range(len(MODES)) or not 3 < len(data) <= WIRE_LIMIT:
        return False
    tag = int.from_bytes(data[:3], "little")
    if not tag & 16 or (tag >> 1) & 7 > 3 or tag >> 5 > len(data) - 3:
        return False
    if tag & 1:
        return not first
    return (len(data) >= 10 and data[3:6] == b"\x9d\x01\x2a"
            and int.from_bytes(data[6:8], "little") == MODES[mode][0]
            and int.from_bytes(data[8:10], "little") == MODES[mode][1])


def worker(direction):
    import resource
    resource.setrlimit(resource.RLIMIT_AS, (768 << 20, 768 << 20))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    import av
    from fractions import Fraction
    from PIL import Image
    source, sink = sys.stdin.buffer, sys.stdout.buffer
    codec = current = None
    while header := source.read(3):
        if len(header) != 3:
            raise ValueError("header")
        mode, size = header[0], int.from_bytes(header[1:], "big")
        if mode >= len(MODES) or not 0 < size <= (JPEG_LIMIT if direction == "encode" else WIRE_LIMIT):
            raise ValueError("size")
        data = source.read(size)
        if len(data) != size:
            raise ValueError("truncated")
        width, height, fps, bitrate = MODES[mode]
        reset = current != mode
        if direction == "decode" and not valid_packet(data, mode, reset):
            raise ValueError("VP8")
        if reset:
            codec = av.CodecContext.create("libvpx" if direction == "encode" else "vp8",
                                           "w" if direction == "encode" else "r")
            codec.thread_count = 1
            if direction == "encode":
                codec.width, codec.height, codec.pix_fmt = width, height, "yuv420p"
                codec.bit_rate, codec.time_base = bitrate, Fraction(1, fps)
                codec.gop_size = fps * 2
                codec.options = {"deadline":"realtime", "cpu-used":"8", "lag-in-frames":"0", "auto-alt-ref":"0"}
            codec.open()
            current, pts = mode, 0
        if direction == "encode":
            with Image.open(io.BytesIO(data)) as im:
                if im.size != (640, 360):
                    raise ValueError("camera geometry")
                frame = av.VideoFrame.from_image(im).reformat(width, height, "yuv420p")
            frame.pts = pts
            pts += 1
            packet, = codec.encode(frame)
            result = bytes(packet)
            if not valid_packet(result, mode, reset):
                raise ValueError("encoder output")
        else:
            frame, = codec.decode(av.Packet(data))
            if (frame.width, frame.height) != (width, height):
                raise ValueError("decoded geometry")
            out = io.BytesIO()
            frame.to_image().save(out, "JPEG", quality=76, subsampling=2)
            result = out.getvalue()
        if not 0 < len(result) <= JPEG_LIMIT:
            raise ValueError("output size")
        sink.write(len(result).to_bytes(2, "big") + result)
        sink.flush()


@asynccontextmanager
async def codec_worker(direction):
    proc = await asyncio.create_subprocess_exec(
        "/usr/bin/python3", "-IB", os.path.abspath(__file__), direction,
        env={"OPENBLAS_NUM_THREADS":"1","OMP_NUM_THREADS":"1","LC_ALL":"C"},
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL)
    async def convert(mode, data):
        proc.stdin.write(bytes([mode]) + len(data).to_bytes(2, "big") + data)
        await asyncio.wait_for(proc.stdin.drain(), 2)
        size = int.from_bytes(await asyncio.wait_for(proc.stdout.readexactly(2), 4), "big")
        if not 0 < size <= (WIRE_LIMIT if direction == "encode" else JPEG_LIMIT):
            raise ValueError("Некорректный размер кадра")
        return await asyncio.wait_for(proc.stdout.readexactly(size), 2)
    try:
        yield convert
    finally:
        proc.stdin.close()
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        await proc.communicate()


async def send(reader, writer, active, latest, meter, rtt, report):
    pending = deque()
    mode = 1
    baseline = max(.04, min(rtt, 3.5))
    last_ack = None
    next_upgrade = 0.
    voice_alerts = deque(maxlen=3)
    async def feedback():
        nonlocal baseline, mode, next_upgrade, last_ack
        start = None
        frames = size = late = 0
        while True:
            reply = await reader.readexactly(1)
            if len(pending) < ACK_EVERY or reply not in (b"S", b"V"):
                raise ValueError("Подтверждение потока")
            for _ in range(ACK_EVERY):
                stamp, octets = pending.popleft()
                size += octets
            now = time.monotonic()
            latency = now - stamp
            last_ack = now
            voice_alerts.append(reply == b"S")
            if mode == 1 and sum(voice_alerts) >= 2:
                mode = 0
                next_upgrade = now + 7
                voice_alerts.clear()
            if start is None:
                # Пустое эхо и медиапакет на Tor могут иметь разную задержку.
                baseline = latency
                start = now
                frames = size = late = 0
                continue
            frames += ACK_EVERY
            late += int(reply == b"S")
            elapsed = now - start
            if elapsed >= max(3.2,baseline*1.8):
                rate = frames / elapsed
                congested = latency > baseline + max(.38,baseline*.30)
                overloaded = (rate < 10.5 and len(pending) > 18 or
                              congested and late*ACK_EVERY > frames*.5 and rate < 13)
                if mode in (0,1) and overloaded:
                    mode = 0 if mode == 1 else 2
                    next_upgrade = now + 7
                elif mode != 1 and now >= next_upgrade and rate >= MODES[mode][2]*.8:
                    mode = 0 if mode == 2 else 1
                    next_upgrade = now + 5
                if not congested or rate >= MODES[mode][2]*.8:
                    baseline += .25*(latency-baseline)
                report(mode,round(size*8/elapsed/1000),round(latency*1000),late,frames)
                start, frames, size, late = now, 0, 0, 0
    task = asyncio.create_task(feedback())
    batch = []
    async def flush():
        sent = time.monotonic()
        pending.extend((sent,len(item)) for item in batch)
        writer.write(b"".join(batch))
        batch.clear()
        await asyncio.wait_for(writer.drain(), 3)
    try:
        async with codec_worker("encode") as encode:
            previous = None
            last_frame = 0.
            slow_audio_since = None
            while active():
                if task.done():
                    task.result()
                now = time.monotonic()
                if meter.audio_delayed(linger=False):
                    if slow_audio_since is None:
                        slow_audio_since = now
                    elif now-slow_audio_since > .30 and mode == 1:
                        mode = 0
                        next_upgrade = now + 7
                else:
                    slow_audio_since = None
                if pending and now - (last_ack or pending[0][0]) > 8:
                    raise TimeoutError("Поток камеры")
                if (mode == 1 and last_ack is not None and now-last_ack > max(1.3, baseline*.75)
                        and len(pending) > max(30, baseline*15+8) and now-pending[0][0] > baseline+.80):
                    mode = 0
                    next_upgrade = now + 7
                # Останавливаем подачу новых картинок, пока не пройдёт очередь
                # на маршруте. Уже отправленные опорные кадры остаются в потоке.
                if batch and now-last_frame > .11:
                    await flush()
                sample = latest()
                if (not sample or sample[0] == previous or (mode == 2 and now < last_frame + 1 / MODES[mode][2] - .007)
                        or len(pending) >= 90 or sum(n for _, n in pending) > 72000):
                    await asyncio.sleep(.005)
                    continue
                selected = mode
                previous, jpeg = sample
                data = await encode(selected, jpeg)
                if not active():
                    return
                batch.append(bytes([selected]) + len(data).to_bytes(2, "big") + data)
                if len(batch) == 2 or selected == 2:
                    await flush()
                last_frame = now
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def receive(reader, writer, active, display, meter):
    pictures = deque(maxlen=14)
    async def present():
        while active():
            if not pictures:
                await asyncio.sleep(.012)
                continue
            mode, jpeg = pictures.popleft()
            display(jpeg)
            await asyncio.sleep((.90 if len(pictures) > 6 else 1) / MODES[mode][2])
    playback = asyncio.create_task(present())
    last_mode = None
    count = 0
    allowance, updated = 36., time.monotonic()
    try:
        async with codec_worker("decode") as decode:
            while active():
                if playback.done():
                    playback.result()
                header = await asyncio.wait_for(reader.readexactly(3), 7)
                mode, size = header[0], int.from_bytes(header[1:], "big")
                if mode >= len(MODES) or not 3 < size <= WIRE_LIMIT:
                    raise ValueError("Размер видеопакета")
                now = time.monotonic()
                allowance = min(36., allowance + (now - updated) * 18) - 1
                updated = now
                if allowance < 0:
                    raise ValueError("Частота видеопакетов")
                data = await asyncio.wait_for(reader.readexactly(size), 4)
                if not valid_packet(data, mode, mode != last_mode):
                    raise ValueError("Формат видеопакета")
                jpeg = await decode(mode, data)
                if not active():
                    return
                last_mode = mode
                pictures.append((mode, jpeg))
                count += 1
                if count % ACK_EVERY == 0:
                    writer.write(b"S" if meter.audio_delayed(linger=False) else b"V")
                    await writer.drain()
    finally:
        playback.cancel()
        await asyncio.gather(playback, return_exceptions=True)


if __name__ == "__main__" and sys.argv[1:] in (["encode"], ["decode"]):
    worker(sys.argv[1])
