"""One-to-many live media over the existing authenticated AltNet transport."""
import asyncio
import base64
import json
import os
import re
import runpy
import select
import struct
import subprocess
import sys
import time
from fractions import Fraction
from pathlib import Path

VIDEO = struct.Struct("!IIB")
RECORD = struct.Struct("!IIBB")
MAX_VIEWERS = 12
LEASE = 6
MAX_FRAME = 96 * 1024


def check(ok):
    if not ok:
        raise ValueError("Недоступная трансляция или устройство.")


def modes(geometry):
    width, height, fps = geometry
    return ((width, height, fps, round(width*height*fps*.065)),
            (960, 540, 24, 680000), (640, 360, 15, 265000),
            (320, 180, 12, 88000), (256, 144, 8, 40000))


def layers(requests):
    # At most three encoders. Rounding toward smaller frames respects every cap.
    wanted = sorted(set(requests)) or [0]
    active = wanted if len(wanted) <= 3 else [wanted[0], wanted[len(wanted)//2], wanted[-1]]
    return {i: next(k for k in active if k >= i) for i in wanted}


class Vaapi:
    """Bounded raw frame -> IVF exchange with a local render node. No filenames from peers."""
    def __init__(self, path, mode):
        w, h, fps, rate = mode
        self.proc = subprocess.Popen([
            "/usr/bin/ffmpeg", "-nostdin", "-loglevel", "error", "-vaapi_device", str(path),
            "-probesize", "32", "-analyzeduration", "0", "-f", "rawvideo", "-pix_fmt", "nv12",
            "-s", f"{w}x{h}", "-r", str(fps), "-i", "pipe:0", "-vf", "hwupload",
            "-c:v", "vp8_vaapi", "-async_depth", "1", "-g", str(fps), "-b:v", str(rate),
            "-flush_packets", "1", "-f", "ivf", "pipe:1"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        self.first = True
        os.set_blocking(self.proc.stdin.fileno(), False)

    def encode(self, frame):
        raw = frame.reformat(format="nv12")
        payload = memoryview(b"".join(memoryview(p)[i*p.line_size:i*p.line_size+raw.width]
                                      for p in raw.planes for i in range(p.height)))
        end = time.monotonic() + (.8 if self.first else .24)

        def read(size):
            data = bytearray()
            while len(data) < size:
                check(select.select([self.proc.stdout], [], [], max(0, end-time.monotonic()))[0])
                chunk = os.read(self.proc.stdout.fileno(), size-len(data))
                check(chunk)
                data.extend(chunk)
            return bytes(data)

        while payload:
            check(select.select([], [self.proc.stdin], [], max(0, end-time.monotonic()))[1])
            payload = payload[os.write(self.proc.stdin.fileno(), payload):]
        if self.first:
            header = read(32)
            check(header[:4] == b"DKIF" and header[8:12] == b"VP80")
            self.first = False
        length = int.from_bytes(read(12)[:4], "little")
        check(3 < length <= MAX_FRAME)
        return read(length)

    def close(self):
        self.proc.kill()
        self.proc.wait()
        self.proc.stdin.close()
        self.proc.stdout.close()


class Layer:
    def __init__(self, frame, mode, hardware):
        from av.filter import Graph
        self.mode = mode
        w, h, fps, rate = mode
        self.graph = graph = Graph()
        chain = [graph.add_buffer(template=frame),
                 graph.add("scale", f"{w}:{h}:force_original_aspect_ratio=decrease"),
                 graph.add("pad", f"{w}:{h}:(ow-iw)/2:(oh-ih)/2"),
                 graph.add("format", "pix_fmts=yuv420p"), graph.add("buffersink")]
        for a, b in zip(chain, chain[1:]):
            a.link_to(b)
        graph.configure()
        self.gpu = None
        self.hardware = hardware
        self.encoder = None
        self.due = 0
        self.force_key = True

    def close(self):
        if self.gpu:
            self.gpu.close()
            self.gpu = None

    def encode(self, frame, stamp):
        import av
        w, h, fps, rate = self.mode
        self.graph.push(frame)
        out = self.graph.pull()
        if self.hardware and not self.encoder:
            try:
                if not self.gpu:
                    self.gpu = Vaapi(self.hardware[0], self.mode)
                data = self.gpu.encode(out)
                if not data[0] & 1:
                    check(data[3:6] == b"\x9d\x01\x2a" and struct.unpack_from("<HH", data, 6) == (w, h))
                return data
            except Exception:
                self.close()
                self.hardware.clear()
        if not self.encoder:
            enc = self.encoder = av.CodecContext.create("libvpx", "w")
            enc.width, enc.height, enc.pix_fmt = w, h, "yuv420p"
            enc.time_base, enc.framerate = Fraction(1, 1000), Fraction(fps, 1)
            enc.bit_rate, enc.gop_size, enc.thread_count = rate, fps, 2
            enc.options = {"deadline":"realtime", "cpu-used":"8", "lag-in-frames":"0",
                           "maxrate":str(rate), "bufsize":str(rate//2)}
            enc.open()
        out.pts, out.time_base = stamp, self.encoder.time_base
        out.pict_type = "I" if self.force_key else "NONE"
        self.force_key = False
        return b"".join(bytes(p) for p in self.encoder.encode(out))


def worker(settings):
    import av
    geometry, kind, source, options, accelerate = settings
    profiles = modes(geometry)
    devices = [p for p in sorted(Path("/dev/dri").glob("renderD*"))
               if re.fullmatch("renderD[0-9]+", p.name) and p.is_char_device()
               and os.access(p, os.R_OK | os.W_OK)] if accelerate else []
    active = {}
    control = sys.stdin.fileno()
    mask = 1
    try:
        with av.open(source, format=kind, options=options) as capture:
            start = time.monotonic()
            for frame in capture.decode(video=0):
                if select.select([control], [], [], 0)[0]:
                    commands = os.read(control, 256)
                    if not commands:
                        return
                    mask = commands[-1] & 31
                    if any(c & 32 for c in commands):
                        for layer in active.values():
                            layer.force_key = True
                for i in list(active):
                    if not mask & (1 << i):
                        active.pop(i).close()
                now = time.monotonic()
                stamp = int((now-start)*1000)
                for i, mode in enumerate(profiles):
                    if not mask & (1 << i):
                        continue
                    if i not in active:
                        active[i] = Layer(frame, mode, devices)
                    layer = active[i]
                    if now+min(.006, .18/mode[2]) < layer.due:
                        continue
                    interval = 1/mode[2]
                    layer.due = max(now+interval*.5, (layer.due or now)+interval)
                    data = layer.encode(frame, stamp)
                    busy = time.monotonic()-now > .95/geometry[2]
                    if len(data) > MAX_FRAME or not data:
                        active.pop(i).close()
                        data, busy = b"", True
                    flags = int(busy) | (2 if layer.gpu else 0)
                    sys.stdout.buffer.write(RECORD.pack(len(data), stamp, i, flags)+data)
                    sys.stdout.buffer.flush()
    finally:
        for layer in active.values():
            layer.close()


if __name__ == "__main__":
    worker(json.loads(sys.argv[1]))


class Viewer:
    def __init__(self, track, limit):
        self.quality = track["Quality"]()
        self.queue = track["Pictures"]()
        self.limit = limit
        self.level = None
        self.pressure = 0.
        self.kbps = 0
        self.fps = 0
        self.healthy = None
        self.promoted = self.cooldown = 0.

    def acknowledge(self, now, spare):
        if not spare:
            self.healthy = None
        elif self.healthy is None:
            self.healthy = now

    def choose(self, now, pressure):
        q = self.quality
        old = q.level
        busy = now < max(pressure, self.pressure)
        q.observe(busy, now)
        if busy:
            self.healthy = None
        if q.level > old and now-self.promoted < 4:
            self.cooldown = now+15
        # A recently failed probe keeps the conservative six-second ramp.
        # Healthy low-latency viewers can try the next layer after 2 seconds.
        if (q.level == old and old > self.limit and self.healthy is not None
                and now >= self.cooldown and now-max(self.healthy, q.last_change, q.last_pressure) >= 2):
            q.level -= 1
            q.last_change = now
        if q.level < old:
            self.promoted = now
            self.healthy = None
        return max(self.limit, q.level)

    def put(self, level, stamp, data, key):
        if self.level != level:
            self.queue.clear()
            self.level = level
        if not data:
            self.queue.clear()
            return
        self.queue.put(stamp, data, key)


class Live:
    def __init__(self, lobby, track, capture, video, send):
        self.lobby, self.track, self.capture, self.video, self.send = lobby, track, capture, video, send
        self.active = None
        self.tasks = set()
        self.peers = {}
        self.sound = {}
        self.connections = {}
        self.error = ""
        self.network = None

    def job(self, coro):
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    def close(self):
        self.active = None
        if self.network:
            self.network.close()
            self.network = None
        for task in tuple(self.tasks):
            if task is not asyncio.current_task():
                task.cancel()
        self.tasks.clear()
        self.connections.clear()
        self.sound.clear()
        self.peers.clear()
        self.mic = None
        self.preview = None

    def permitted(self, allow):
        check(isinstance(allow, list) and len(allow) <= 256)
        return {(p["id"], p["epoch"]) for p in allow if p["id"] in self.lobby.known
                and type(p["epoch"]) is int and p["epoch"] > 0
                and self.lobby.known[p["id"]][0]["device"] == p["device"]}

    async def command(self, op, arg):
        key = arg["live"]
        check(isinstance(key, str) and re.fullmatch(r"c[a-f0-9]{15}:[1-9][0-9]{0,15}", key))
        action = arg.get("action")
        limit = arg.get("limit", 0)
        check(type(limit) is int and 0 <= limit <= 4)
        if op == "airTrackOpen" and action in ("host", "watch"):
            check(not self.active and not self.lobby.pending)
            self.source, self.fmt = arg["source"], arg["format"]
            check(self.source in ("camera", "screen") and self.fmt in self.track["FORMATS"])
            self.geometry = self.track["FORMATS"][self.fmt]
            self.profiles = modes(self.geometry)
            self.host = action == "host"
            if self.host:
                self.allowed = self.permitted(arg["allow"])
                self.checked = time.monotonic()
                check(self.allowed)
            else:
                self.owner = arg["host"]
                check(self.owner in self.lobby.known and self.lobby.known[self.owner][0]["device"] == arg["device"])
            if arg.get("distributed") is True:
                factory = runpy.run_path(str(Path(__file__).with_name("air_relay.py")))["Network"]
                self.network = factory(self, lambda cap: Viewer(self.track, cap), layers,
                                       arg.get("slots", 0), not arg.get("only", False), key)
            self.active, self.seen = key, time.monotonic()
            self.limit, self.busy = limit, False
            self.mic, self.error = None, ""
            self.connected = set()
            self.preview = Viewer(self.track, 0)
            self.engines = {}
            self.silent = self.muted = True
            self.job(self.guard())
            if self.network:
                self.network.start()
            if self.host:
                self.job(self.produce(arg.get("accelerate") is True))
            elif not self.network:
                self.job(self.connect("audio"))
                self.job(self.connect("video"))
            return {"live": key}
        if not self.active and self.error:
            raise self.track["TrackUnavailable"](self.error)
        check(self.active == key)
        if op == "airTrackStop":
            if action == "mute" and self.host:
                if self.mic:
                    self.mic.cancel()
                    self.mic = None
                for queue in self.sound.values():
                    while not queue.empty():
                        queue.get_nowait()
            else:
                self.close()
            return {}
        if op == "airTrackOpen":
            check(self.host and action == "mic" and not self.mic)
            self.error = ""
            self.mic = self.job(self.microphone())
            return {}
        check(op == "airTrackPoll")
        if self.host:
            if "allow" in arg or not self.network:
                self.allowed &= self.permitted(arg["allow"])
                self.checked = time.monotonic()
                if self.network:
                    self.network.revoke(self.allowed)
            elif time.monotonic()-self.checked > 3:
                self.close()
                raise ValueError("Истекло подтверждение прав.")
            for (who, _), task in list(self.connections.items()):
                if not any(who == i for i, _ in self.allowed):
                    task.cancel()
        self.busy, self.limit = arg.get("busy") is True, limit
        mute = arg.get("muted") is True
        if mute and not self.muted and self.network and self.network.playout:
            self.network.playout.discard("audio")
        self.muted = mute
        self.seen = time.monotonic()
        frames = []
        q = self.preview.queue
        while q.frames and len(frames) < 6:
            stamp, data = q.pop()
            frames.append({"ms":stamp, "data":base64.b64encode(data).decode("ascii")})
        links = getattr(self.lobby, "links", None)
        transport = links.transport if links else None
        return {"frames":frames, "mic":bool(self.mic), "error":self.error,
                "entryTor":bool(transport and transport.current.onion),
                "peers":transport.fast.report() if transport and transport.fast else None,
                "audio":bool(self.mic) if self.host else "audio" in self.connected and not self.silent,
                "video":self.preview.level is not None if self.host else "video" in self.connected,
                "gpu":any(self.engines.values()), "level":self.preview.level,
                "viewers":[{"id":who, "level":peer.level, "fps":peer.fps, "kbps":peer.kbps,
                            "audio":who in self.sound} for who, peer in self.peers.items()],
                **(self.network.status() if self.network and arg.get("stats") is not False else {})}

    async def guard(self):
        try:
            while time.monotonic()-self.seen < LEASE and self.lobby.route_current():
                await asyncio.sleep(.5)
        except Exception:
            self.error = "Маршрут изменился. Проверьте подключение к сети."
        finally:
            if asyncio.current_task() in self.tasks:
                self.close()

    async def serve(self, sender, packet, reader, writer):
        if self.network:
            await self.network.serve(sender, packet, reader, writer)
            return
        who, part = sender["id"], packet["part"]
        check(self.active and self.host and any(who == i for i, _ in self.allowed) and self.lobby.route_current()
              and packet == {"live":self.active, "source":self.source, "format":self.fmt,
                             "part":part, "limit":packet["limit"]}
              and part in ("audio", "video") and type(packet["limit"]) is int and 0 <= packet["limit"] <= 4)
        check((who, part) not in self.connections and len(set(self.peers) | set(self.sound) | {who}) <= MAX_VIEWERS)
        task = asyncio.current_task()
        self.lobby.guests.discard(task)
        self.tasks.add(task)
        self.connections[who, part] = task
        writer.write(b"A")
        try:
            if part == "video":
                peer = self.peers[who] = Viewer(self.track, packet["limit"])
                await self.push_video(peer, reader, writer)
            else:
                queue = self.sound[who] = asyncio.Queue(6)
                while True:
                    try:
                        data = await asyncio.wait_for(queue.get(), .25)
                    except asyncio.TimeoutError:
                        data = b""
                    check(not reader.at_eof())
                    writer.write(len(data).to_bytes(2, "big")+data)
                    await asyncio.wait_for(writer.drain(), 2)
        finally:
            if self.connections.get((who, part)) is task:
                del self.connections[who, part]
                (self.sound if part == "audio" else self.peers).pop(who, None)
            self.tasks.discard(task)

    async def push_video(self, peer, reader, writer):
        # ACKs and credit belong only to this viewer. A slow drain never blocks capture or voice.
        q = peer.queue
        pending = []
        credit = asyncio.Event()
        credit.set()

        async def transmit():
            while True:
                await credit.wait()
                await q.ready.wait()
                if len(q.frames) > 5:
                    q.clear()
                    peer.pressure = time.monotonic()+1
                    continue
                stamp, data = q.pop()
                pending.append((time.monotonic(), len(data)))
                if len(pending) >= 5 or sum(n for _, n in pending) >= MAX_FRAME:
                    credit.clear()
                writer.write(VIDEO.pack(len(data), stamp, peer.level)+data)
                await asyncio.wait_for(writer.drain(), 3)

        tx = asyncio.create_task(transmit())
        start = time.monotonic()
        size = count = 0
        best = float("inf")
        try:
            while True:
                flags = (await asyncio.wait_for(reader.readexactly(1), 12))[0]
                check(pending and flags < 32 and (flags & 7) <= 4)
                sent, length = pending.pop(0)
                credit.set()
                now = time.monotonic()
                best = min(best, now-sent)
                peer.limit = flags & 7
                if flags & 16:
                    q.clear()
                if flags & 24 or q.dropped or len(q.frames) >= 3 or now-sent > max(.25, best+.16):
                    peer.pressure = now+(.55 if q.dropped else .22)
                peer.acknowledge(now, now >= peer.pressure and now-sent < .16 and
                                 len(pending) < 3 and not q.frames)
                q.dropped = False
                size += length
                count += 1
                if now-start >= 1:
                    peer.kbps, peer.fps = round(size*.008/(now-start)), round(count/(now-start))
                    size = count = 0
                    start = now
        finally:
            tx.cancel()
            await asyncio.gather(tx, return_exceptions=True)

    async def microphone(self):
        voice = self.lobby.voice
        pulse = codec = None
        try:
            pulse = voice.Pulse(playback=False)
            codec = voice.Opus()
            self.lobby.session.noise.reset()
            while True:
                pcm = await pulse.read()
                data = codec.encode(self.lobby.session.noise.process(pcm))
                if self.network:
                    self.network.publish(5, 0, False, data)
                for queue in self.sound.values():
                    if queue.full():
                        queue.get_nowait()
                    queue.put_nowait(data)
        except Exception:
            self.error = "Микрофон недоступен. Проверьте устройство ввода."
        finally:
            if self.mic is asyncio.current_task():
                self.mic = None
            if pulse:
                pulse.close()
            if codec:
                codec.close()

    async def connect(self, part):
        delay = .5
        while True:
            writer = None
            try:
                reader, writer = await self.lobby.signal_stream(*self.lobby.known[self.owner])
                await self.send(writer, {"live":self.active, "part":part, "source":self.source,
                                         "format":self.fmt, "limit":self.limit})
                check(await asyncio.wait_for(reader.readexactly(1), 5) == b"A")
                self.connected.add(part)
                delay = .5
                if part == "video":
                    await self.read_video(reader, writer)
                else:
                    await self.play(reader)
            except Exception:
                pass
            finally:
                self.connected.discard(part)
                if writer:
                    writer.close()
            await asyncio.sleep(delay)
            delay = min(5, delay*2)

    async def play(self, reader):
        voice = self.lobby.voice
        pulse = None
        codec = voice.Opus()
        owner = self.network
        buffer = []
        started = False
        start = time.monotonic()
        count = 0
        try:
            while True:
                size = int.from_bytes(await asyncio.wait_for(reader.readexactly(2), 4), "big")
                now = time.monotonic()
                if now-start >= 1:
                    count = 0
                    start = now
                count += 1
                check(size <= 1275 and count <= 100)
                if owner and (owner.closed or owner.playout.player is not asyncio.current_task()):
                    return
                self.silent = not size
                if not size or self.muted:
                    if size:
                        await asyncio.wait_for(reader.readexactly(size), 2)
                    if pulse:
                        pulse.close()
                        pulse = None
                    buffer.clear()
                    started = False
                    continue
                packet = await asyncio.wait_for(reader.readexactly(size), 2)
                if owner and (owner.closed or owner.playout.player is not asyncio.current_task()):
                    return
                buffer.append(codec.decode(packet))
                # У распределённого зрителя уже есть синхронный буфер обеих дорожек.
                if not started and not self.network and len(buffer) < 4:
                    continue
                started = True
                if not pulse:
                    pulse = voice.Pulse()
                while buffer:
                    await pulse.play(buffer.pop(0))
        finally:
            if pulse:
                pulse.close()
            codec.close()

    async def read_video(self, reader, writer):
        self.preview.queue.clear()
        last, current = -1, None
        start = time.monotonic()
        count = size = 0
        while True:
            header = await asyncio.wait_for(reader.readexactly(VIDEO.size), 8)
            n, stamp, level = VIDEO.unpack(header)
            check(3 < n <= MAX_FRAME and level <= 4 and stamp > last)
            now = time.monotonic()
            if now-start >= 1:
                count = size = 0
                start = now
            count += 1
            size += n
            check(count <= 90 and size <= 2200000)
            data = await asyncio.wait_for(reader.readexactly(n), 3)
            key = self.track["keyframe"](data, self.fmt, 2)
            if key:
                check(struct.unpack_from("<HH", data, 6) == self.profiles[level][:2])
                current = level
            check(level == current)
            last = stamp
            self.preview.put(level, stamp, data, key)
            q = self.preview.queue
            writer.write(bytes([self.limit | (8 if self.busy or len(q.frames)>4 else 0) | (16 if q.dropped else 0)]))
            q.dropped = False
            await writer.drain()

    async def input(self):
        if self.source == "camera":
            args = self.video["camera_args"]("")
            return "video4linux2", args[args.index("-i")+1], {}
        args = await self.capture["screen_input"](self.geometry[2])
        return "x11grab", args[-1], {k.lstrip("-"):v for k, v in zip(args[2:-2:2], args[3:-2:2])}

    async def produce(self, accelerate):
        proc = None
        try:
            settings = json.dumps([self.geometry, *await self.input(), accelerate])
            proc = await asyncio.create_subprocess_exec(sys.executable, "-IB", str(Path(__file__).resolve()), settings,
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            mask = 1
            last_key = 0.
            pressure = 0.
            window = time.monotonic()
            slow = total = 0
            while True:
                header = await asyncio.wait_for(proc.stdout.readexactly(RECORD.size), 10)
                n, stamp, level, flags = RECORD.unpack(header)
                check(n <= MAX_FRAME and level <= 4)
                data = await asyncio.wait_for(proc.stdout.readexactly(n), 3)
                key = bool(n and self.track["keyframe"](data, self.fmt, 2))
                now = time.monotonic()
                # Ignore one-off allocation, keyframe and scheduling spikes. Only
                # sustained encoder overload is common to all recipients.
                if level == (mask & -mask).bit_length()-1:
                    slow += flags & 1
                    total += 1
                    if now-window >= .85:
                        if total >= 3 and slow/total > .45:
                            pressure = now+.8
                        slow = total = 0
                        window = now
                self.engines[level] = bool(flags & 2)
                requests = {p:p.choose(now, pressure)
                            for p in self.peers.values()}
                if self.network:
                    self.network.since = pressure
                    target = layers(self.network.demand)
                    if n and level in self.network.demand:
                        self.network.publish(level, stamp, key, data)
                else:
                    target = layers(requests.values() or [self.preview.quality.observe(now < pressure, now)])
                for peer, wanted in requests.items():
                    if target[wanted] == level:
                        peer.put(level, stamp, data, key)
                if level == min(target.values()):
                    self.preview.put(level, stamp, data, key)
                new_mask = sum(1 << v for v in set(target.values()))
                force = any(p.queue.need_key for p in self.peers.values()) and now-last_key > .5
                if self.network and self.network.forced and now-last_key > .5:
                    force = True
                    self.network.forced = False
                if mask != new_mask or force:
                    if force:
                        last_key = now
                    self.engines = {i:g for i,g in self.engines.items() if new_mask & (1 << i)}
                    mask = new_mask
                    proc.stdin.write(bytes([mask | (32 if force else 0)]))
                    await proc.stdin.drain()
        except Exception:
            self.error = "Захват остановлен. Проверьте доступ к камере или выбранному окну."
            self.close()
        finally:
            if proc:
                await self.capture["terminate"](proc)
