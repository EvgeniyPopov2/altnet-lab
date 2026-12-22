"""Поток VP8 для дальнего Эфира. Кодек работает в отдельном процессе без доступа к камере."""
import asyncio
from collections import deque
from contextlib import asynccontextmanager
import io
import os
import sys
import time


# width, height, fps, целевой битрейт без заголовков транспорта.
MODES = ((160, 90, 15, 16000), (320, 180, 15, 32000), (160, 90, 6, 10000), (160, 90, 15, 10500),
         (1280,720,15,270000), (1280,720,15,160000))
HD = 4
# Только настройка локального кодера. На проводе это тот же профиль
# 720p. Переход на полный битрейт начинается с нового опорного кадра.
HD_START = 5
# The lean 15-fps encoder produces ordinary 160x90 VP8. Existing receivers
# already present these pictures at 15 fps using wire profile zero.
WIRE_MODE = (0, 1, 2, 0, HD, HD)
# Бюджет отправителя включает запас на заголовки IP, TCP и TLS каждой записи.
WIRE_BPS = (29500, 46000, 18500, 20500, 352000, 214000)
RECORD_BYTES = 880
RECORD_OVERHEAD = 108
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
                if im.size not in ((640,360),(1280,720)) or (mode in (HD,HD_START) and im.size!=(1280,720)):
                    raise ValueError("camera geometry")
                frame = av.VideoFrame.from_image(im).reformat(width, height, "yuv420p")
            frame.pts = pts
            pts += 1
            packet, = codec.encode(frame)
            result = bytes(packet)
            if mode in (HD,HD_START) and len(result)>WIRE_LIMIT:
                # Только внутренний ответ кодера. Не отправляем неполный
                # опорный кадр и не продолжаем цепочку зависимых кадров.
                current=None
                sink.write(bytes(2))
                sink.flush()
                continue
            if not valid_packet(result, mode, reset):
                raise ValueError("encoder output")
        else:
            frame, = codec.decode(av.Packet(data))
            if (frame.width, frame.height) != (width, height):
                raise ValueError("decoded geometry")
            picture=frame.to_image()
            for quality in (76,56,36,22,10,5):
                out=io.BytesIO()
                picture.save(out,"JPEG",quality=quality,subsampling=2)
                result=out.getvalue()
                if len(result)<=JPEG_LIMIT:break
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
    cold=True
    async def convert(mode, data):
        nonlocal cold
        proc.stdin.write(bytes([mode]) + len(data).to_bytes(2, "big") + data)
        await asyncio.wait_for(proc.stdin.drain(), 2)
        # На первом кадре изолированный процесс ещё загружает PyAV.
        # После старта прежние сроки обязательны для каждого кадра.
        size = int.from_bytes(await asyncio.wait_for(proc.stdout.readexactly(2), 9 if cold else 4), "big")
        cold=False
        if size==0 and mode in (HD,HD_START) and direction=="encode":return None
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


def allow_hd(rate, latency, baseline, late, queued):
    return rate>=11 and not late and queued<=min(52,round(16*baseline)+12) and latency<=baseline+max(.45,baseline*.3)


def voice_warning(meter):
    reserve=meter.reserve_ms()
    if reserve is None:
        return meter.audio_delayed()
    return reserve<100


async def send(reader, writer, active, latest, rtt, report, *, pending_probe=False, voice_waiting=lambda:False, hd=False):
    if hd:
        from PIL import Image
    pending = deque()
    mode = 1
    baseline = max(.04, min(rtt, 3.5))
    last_ack = None
    next_upgrade = 0.
    reduced_at = 0.
    have_source = False
    full_hd_after = 0.
    # Меняем разрешение только между кадрами, после подтверждений от
    # получателя. Пропущенный срок отправки кадра важнее средней скорости.
    def leave_hd(now):
        nonlocal mode,next_upgrade
        mode=1
        next_upgrade=now+7
    def reduce(now):
        nonlocal mode, reduced_at, next_upgrade
        # One delayed group of acknowledgements can describe the same short stall.
        # Drop resolution first. Reduce cadence only if the smaller pictures
        # have had a full feedback interval and still interfere with the call.
        if mode == HD:
            leave_hd(now)
            return
        if mode == 1:
            mode, reduced_at = 0, now
        elif mode == 0 and now-reduced_at >= max(3.2,baseline):
            mode, reduced_at = 3, now
        else:
            return
        next_upgrade = now + 4
    async def feedback():
        nonlocal baseline, mode, next_upgrade, last_ack, reduced_at, full_hd_after
        start = None
        frames = size = late = 0
        if pending_probe and await asyncio.wait_for(reader.readexactly(1),12) != b"P":
            raise ValueError("Подтверждение пробы")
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
            if mode==HD and (reply==b"S" or latency>baseline+max(.85,baseline*.6)):
                leave_hd(now)
            elif reply == b"S" and latency > baseline + .35:
                reduce(now)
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
                if mode==HD and (rate<9 or overloaded or congested):
                    leave_hd(now)
                elif mode==1 and hd and have_source and now>=next_upgrade and allow_hd(rate,latency,baseline,late,len(pending)):
                    mode=HD
                    # Одна проверка на 320×180 не доказывает, что с голосом
                    # останется запас для полного потока дальнего канала.
                    full_hd_after=now+12 if baseline>.12 else 0.
                elif mode==HD and full_hd_after and now>=full_hd_after and rate>=13 and not late:
                    full_hd_after=0.
                elif mode in (0,1) and overloaded:
                    reduce(now)
                elif mode == 3 and now-reduced_at>=max(6,baseline*2) and rate<7 and late*ACK_EVERY>frames*.65:
                    mode, reduced_at, next_upgrade = 2, now, now+4
                elif mode == 2 and now >= next_upgrade and (rate >= MODES[2][2]*.8 or late==0):
                    mode, reduced_at, next_upgrade = 3, now, now+3
                elif mode == 3 and now >= next_upgrade and rate >= 11 and not congested:
                    mode, reduced_at = 0, now
                    next_upgrade = now + 3
                elif mode == 0 and now >= next_upgrade and rate >= 12 and not congested and late*ACK_EVERY <= frames*.25:
                    mode = 1
                    next_upgrade = now + 3
                if not congested or rate >= MODES[mode][2]*.8:
                    baseline += .25*(latency-baseline)
                report(mode,round(size*8/elapsed/1000),round(latency*1000),late,frames)
                start, frames, size, late = now, 0, 0, 0
    outgoing = asyncio.Queue(maxsize=1)
    async def transmit():
        due = 0.
        while active():
            group, budget = await outgoing.get()
            payload = b"".join(group)
            for offset in range(0,len(payload),RECORD_BYTES):
                await asyncio.sleep(max(0,due-time.monotonic()))
                # Голосовой поток на своём TLS-соединении получает возможность
                # опустошить очередь перед следующей порцией изображения.
                while active() and voice_waiting():
                    await asyncio.sleep(.015)
                if not active():
                    return
                now = time.monotonic()
                if not offset:
                    pending.extend((now,len(frame)) for frame in group)
                chunk = payload[offset:offset+RECORD_BYTES]
                writer.write(chunk)
                await asyncio.wait_for(writer.drain(),3)
                due = now + 8*(len(chunk)+RECORD_OVERHEAD)/min(budget,WIRE_BPS[mode])
    tasks = [asyncio.create_task(feedback()),asyncio.create_task(transmit())]
    batch = []
    batch_budget = max(WIRE_BPS)
    try:
        async with codec_worker("encode") as encode:
            previous = None
            last_frame = 0.
            while active():
                for task in tasks:
                    if task.done():
                        task.result()
                now = time.monotonic()
                if pending and now - (last_ack or pending[0][0]) > 16:
                    raise TimeoutError("Поток камеры")
                if mode==HD and (voice_waiting() or (pending and now-pending[0][0]>baseline+1.1)):
                    leave_hd(now)
                if (mode == 1 and last_ack is not None and now-last_ack > max(1.3, baseline*.75)
                        and len(pending) > max(30, baseline*15+8) and now-pending[0][0] > baseline+.80):
                    reduce(now)
                # Останавливаем подачу новых картинок, пока не пройдёт очередь
                # на маршруте. Уже отправленные опорные кадры остаются в потоке.
                if batch and (mode==HD or len(batch)>=3 or now-last_frame>.14 or mode==2):
                    if outgoing.full():
                        await asyncio.sleep(.008)
                        continue
                    outgoing.put_nowait((batch,batch_budget))
                    batch = []
                    batch_budget = max(WIRE_BPS)
                sample = latest()
                if (not sample or sample[0] == previous or (mode == 2 and now < last_frame + 1 / MODES[mode][2] - .007)
                        or voice_waiting() or len(pending) >= 90 or sum(n for _, n in pending) > 48000):
                    await asyncio.sleep(.005)
                    continue
                previous,jpeg=sample
                if hd:
                    with Image.open(io.BytesIO(jpeg)) as image:
                        have_source=image.size==(1280,720)
                    if mode==HD and not have_source:leave_hd(now)
                selected=HD_START if mode==HD and full_hd_after else mode
                data=await encode(selected,jpeg)
                if selected in (HD,HD_START) and (not data or time.monotonic()-now>.14 or mode!=HD):
                    # При перегрузке не накапливаем HD в очереди. Смена
                    # режима сбрасывает кодер и даёт новый опорный кадр.
                    leave_hd(time.monotonic())
                    selected=mode
                    data=await encode(selected,jpeg)
                if not active():
                    return
                batch.append(bytes([WIRE_MODE[selected]]) + len(data).to_bytes(2, "big") + data)
                batch_budget = min(batch_budget,WIRE_BPS[selected])
                last_frame = now
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def receive(reader, writer, active, display, meter, *, hd=False):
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
                header = await asyncio.wait_for(reader.readexactly(3), 16)
                mode, size = header[0], int.from_bytes(header[1:], "big")
                if (mode>2 and not (hd and mode==HD)) or not 3 < size <= WIRE_LIMIT:
                    raise ValueError("Размер видеопакета")
                now = time.monotonic()
                allowance = min(36., allowance + (now - updated) * 18) - 1
                # A delayed TCP stream can release seconds of valid pictures in
                # a burst. Keep the decoding budget and apply backpressure.
                if allowance < 0:
                    await asyncio.sleep(-allowance/18)
                    allowance = 0.
                updated = time.monotonic()
                data = await asyncio.wait_for(reader.readexactly(size), 16)
                if not valid_packet(data, mode, mode != last_mode):
                    raise ValueError("Формат видеопакета")
                jpeg = await decode(mode, data)
                if not active():
                    return
                last_mode = mode
                pictures.append((mode, jpeg))
                count += 1
                if count % ACK_EVERY == 0:
                    # Report the speech gap even if the delayed audio arrived
                    # just before the fourth picture that triggers this ACK.
                    delayed=voice_warning(meter) if hd else meter.audio_delayed()
                    writer.write(b"S" if delayed else b"V")
                    await writer.drain()
    finally:
        playback.cancel()
        await asyncio.gather(playback, return_exceptions=True)


if __name__ == "__main__" and sys.argv[1:] in (["encode"], ["decode"]):
    worker(sys.argv[1])
