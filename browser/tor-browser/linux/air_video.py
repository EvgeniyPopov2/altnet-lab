"""Камера принятого «Эфира». Отдельный поток только между проверенными контактами комнаты."""
import asyncio
import base64
import os
import re
from pathlib import Path
import time

WIDTH, HEIGHT, FPS, MAX_JPEG = 320, 180, 6, 24576
RECONNECT_SECONDS = 90


def frame_ok(frame):
    # Проверяем размеры до передачи из сетевого процесса в декодер изображений.
    if not 16 < len(frame) <= MAX_JPEG or not frame.startswith(b"\xff\xd8") or not frame.endswith(b"\xff\xd9"):
        return False
    at, geometry = 2, False
    while at + 4 < len(frame):
        if frame[at] != 255:
            return False
        marker = frame[at + 1]
        size = int.from_bytes(frame[at+2:at+4], "big")
        if size < 2 or at+size+2 > len(frame):
            return False
        if marker == 0xc0:
            if geometry or size != 17 or frame[at+4:at+10] != bytes([8, HEIGHT >> 8, HEIGHT & 255, WIDTH >> 8, WIDTH & 255, 3]):
                return False
            geometry = True
        elif marker == 0xda:
            if not geometry or size != 12 or frame[at+4] != 3:
                return False
            # Один baseline scan. Внутри допустимы экранированные FF и restart-маркеры.
            return re.search(b"\xff[^\x00\xd0-\xd7]", frame[at+size+2:-2]) is None
        elif marker == 0xe0:
            if size != 16 or frame[at+4:at+9] != b"JFIF\x00" or frame[at+16:at+18] != b"\x00\x00":
                return False
        elif marker not in (0xdb, 0xc4, 0xdd):
            return False
        at += size + 2
    return False


def camera_devices():
    devices = {}
    for entry in sorted(Path("/sys/class/video4linux").glob("video[0-9]*")):
        if len(devices) >= 32 or not re.fullmatch(r"video[0-9]{1,4}", entry.name):
            continue
        try:
            title = (entry / "name").read_text().strip()
            if (Path("/dev") / entry.name).is_char_device():
                devices[entry.name] = title[:80] if title.isprintable() else entry.name
        except OSError:
            continue
    return devices


def camera_args(selected):
    devices = camera_devices()
    device = selected or next(iter(devices), None)
    if device not in devices:
        raise ValueError("Для Эфира нужна доступная камера. Подключите её и повторите.")
    camera = Path("/dev") / device
    return ["/usr/bin/ffmpeg", "-nostdin", "-loglevel", "error", "-f", "video4linux2", "-i", str(camera)]


def camera_identity(device):
    entry = Path("/sys/class/video4linux") / device
    node = (Path("/dev") / device).stat()
    return entry.resolve(strict=True), entry.stat().st_ino, node.st_rdev, node.st_ino


def encode_args():
    return ["-an", "-threads", "1", "-filter_threads", "1", "-vf",
            f"fps={FPS},scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease,pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2",
            "-map_metadata", "-1", "-c:v", "mjpeg", "-flags:v", "+bitexact", "-pix_fmt", "yuvj420p", "-q:v", "8", "-f", "image2pipe", "pipe:1"]


class Video:
    def __init__(self, lobby):
        self.lobby = lobby
        self.capture = self.process = self.local = None
        self.error = ""
        self.targets = {}
        self.writers = {}
        self.remote = {}
        self.serial = 0
        self.devices, self.next_scan = {}, 0
        self.resume = None
        self.resume_until = 0

    def connection(self, who):
        room = self.lobby.session.room
        if self.lobby.room and room and self.lobby.session.phase == "connected":
            return room.members.get(who)
        return None

    def start(self, selected, allow_resume=False):
        if self.capture:
            return
        self.stop()
        peers = {p["id"]: self.connection(p["id"]) for p in self.lobby.roster
                 if p["id"] in self.lobby.known and self.lobby.known[p["id"]][0] == p and self.connection(p["id"])}
        if not peers:
            raise ValueError("Для Эфира включите камеру после соединения с проверенным контактом.")
        if allow_resume:
            selected = selected or next(iter(camera_devices()), None)
        args = camera_args(selected)
        if allow_resume:
            self.resume = (self.lobby.room, [p.copy() for p in self.lobby.roster], set(peers), selected, camera_identity(selected))
        self.open_capture(args, peers)

    def open_capture(self, args, peers):
        self.error = ""
        try:
            self.process = self.lobby.voice.start_audio(args + encode_args(), True)
        except OSError as exc:
            self.stop()
            raise ValueError("Для Эфира требуется установленная поддержка камеры FFmpeg.") from exc
        self.targets = peers
        self.capture = asyncio.create_task(self.publish())

    def stop(self):
        self.resume = None
        self.resume_until = 0
        self.release_capture()

    def release_capture(self):
        task, self.capture = self.capture, None
        if task and task is not asyncio.current_task():
            task.cancel()
        self.lobby.voice.stop_process(self.process)
        self.process = self.local = None
        self.targets.clear()

    def disconnected(self, who):
        if who in self.targets:
            self.release_capture()
            if self.resume:
                self.resume_until = time.monotonic() + RECONNECT_SECONDS
            else:
                self.error = "Связь с участником прервалась. Чтобы вернуть видео, включите камеру."
        writer = self.writers.pop(who, None)
        if writer:
            writer.close()
        self.remote.pop(who, None)

    def check_resume(self):
        if not self.resume or not self.resume_until:
            return
        room, roster, recipients, device, identity = self.resume
        if (time.monotonic() >= self.resume_until or self.lobby.room != room or self.lobby.roster != roster
                or any(p["id"] in recipients and self.lobby.known.get(p["id"], (None,))[0] != p for p in roster)):
            self.stop()
            self.error = "Восстановление видео завершено. Чтобы передавать изображение, включите камеру."
            return
        peers = {who:self.connection(who) for who in recipients}
        if not all(peers.values()):
            return
        try:
            if camera_identity(device) != identity:
                raise ValueError("Камера изменилась")
            self.open_capture(camera_args(device), peers)
            self.resume_until = 0
        except (OSError, ValueError):
            self.stop()
            self.error = "Не удалось вернуть прежнюю камеру. Выберите устройство и включите видео."

    def close(self):
        self.stop()
        for who in list(self.writers):
            self.disconnected(who)
        self.remote.clear()
        self.error = ""

    async def publish(self):
        tasks = []
        pipe = None
        try:
            reader = asyncio.StreamReader(limit=128 * 1024)
            pipe, _ = await asyncio.get_running_loop().connect_read_pipe(
                lambda: asyncio.StreamReaderProtocol(reader), os.fdopen(os.dup(self.process.stdout.fileno()), "rb", buffering=0))
            for who, membership in self.targets.items():
                tasks.append(asyncio.create_task(self.send(who, membership)))
            while True:
                jpeg = await asyncio.wait_for(reader.readuntil(b"\xff\xd9"), 5)
                if not frame_ok(jpeg):
                    if len(jpeg) > MAX_JPEG:
                        continue
                    raise ValueError("Неподдерживаемый кадр камеры")
                self.serial += 1
                self.local = (self.serial, jpeg)
        except (OSError, ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError):
            self.error = "Камера не передаёт изображение. Проверьте устройство и доступ к нему."
        finally:
            for task in tasks:
                task.cancel()
            if pipe:
                pipe.close()
            if self.capture is asyncio.current_task():
                self.stop()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def send(self, who, membership):
        peer, cert = self.lobby.known[who]
        room = self.lobby.room
        while self.connection(who) is membership and self.lobby.room == room:
            writer = None
            try:
                reader, writer = await self.lobby.signal_stream(peer, cert)
                await self.lobby.write_video_hello(writer, room)
                if await asyncio.wait_for(reader.readexactly(1), 5) != b"V":
                    return
                previous = None
                while self.connection(who) is membership and self.lobby.room == room:
                    sample = self.local
                    if sample and sample[0] != previous:
                        previous, jpeg = sample
                        writer.write(len(jpeg).to_bytes(2, "big") + jpeg)
                        await asyncio.wait_for(writer.drain(), 3)
                        if await asyncio.wait_for(reader.readexactly(1), 5) != b"V":
                            return
                    await asyncio.sleep(1/FPS)
            except (OSError, ValueError, asyncio.IncompleteReadError, asyncio.TimeoutError):
                pass
            finally:
                if writer:
                    writer.close()
            await asyncio.sleep(2)

    async def receive(self, who, room, reader, writer):
        membership = self.connection(who)
        contact = self.lobby.known.get(who)
        if (not membership or not contact or contact[0] not in self.lobby.roster
                or self.lobby.room != room or who in self.writers):
            return
        self.writers[who] = writer
        try:
            writer.write(b"V")
            await writer.drain()
            while self.connection(who) is membership:
                size = int.from_bytes(await asyncio.wait_for(reader.readexactly(2), 6), "big")
                if not 16 < size <= MAX_JPEG:
                    return
                data = await asyncio.wait_for(reader.readexactly(size), 3)
                if self.connection(who) is not membership or self.lobby.room != room or not frame_ok(data):
                    return
                self.serial += 1
                self.remote[who] = (self.serial, data, time.monotonic())
                writer.write(b"V")
                await writer.drain()
                await asyncio.sleep(1/FPS)
        finally:
            if self.writers.get(who) is writer:
                self.writers.pop(who)
                self.remote.pop(who, None)

    def snapshot(self, known):
        self.check_resume()
        now = time.monotonic()
        if now >= self.next_scan:
            self.devices, self.next_scan = camera_devices(), now + 5
        frames = {who: item[:2] for who,item in self.remote.items()
                  if now - item[2] < 2 and self.connection(who)}
        if self.local:
            frames["self"] = self.local
        return {"active": self.capture is not None, "reconnecting": bool(self.resume_until), "error": self.error, "devices": self.devices,
                "frames": {who: {"serial": n, **({"jpeg": base64.b64encode(jpeg).decode("ascii")}
                           if known.get(who) != n else {})} for who,(n,jpeg) in frames.items()}}
