"""Камера принятого «Эфира». Отдельный поток только между проверенными контактами комнаты."""
import asyncio
import base64
from collections import namedtuple
import io
import secrets
import math
import os
import re
import runpy
from pathlib import Path
import time

Profile = namedtuple("Profile", "width height fps quality limit")
LOW = Profile(160, 90, 3, 44, 8192)
STANDARD = Profile(320, 180, 6, 56, 24576)
HIGH = Profile(640, 360, 12, 64, 49152)
CAPTURE_FPS = 15
MOTION_SOURCE = HIGH._replace(fps=CAPTURE_FPS)
HD_SOURCE = Profile(1280,720,CAPTURE_FPS,76,HIGH.limit)
HD_PROTOCOL = "altnet-air-camera/7"


def negotiated_hd(writer):
    tls=writer.get_extra_info("ssl_object")
    return bool(tls and tls.selected_alpn_protocol()==HD_PROTOCOL)

PROFILES = (LOW, STANDARD, HIGH)
DISTANT = (Profile(160,90,3,36,1600), Profile(320,180,6,46,4500), Profile(640,360,6,45,9000))
DISTANT_BYTES = 18*1024
RECONNECT_SECONDS = 90
motion_codec = runpy.run_path(str(Path(__file__).with_name("air_motion.py")))


def frame_ok(frame, profiles=PROFILES):
    # Проверяем размеры до передачи из сетевого процесса в декодер изображений.
    if not 16 < len(frame) <= profiles[-1].limit or not frame.startswith(b"\xff\xd8") or not frame.endswith(b"\xff\xd9"):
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
            height = int.from_bytes(frame[at+5:at+7], "big")
            width = int.from_bytes(frame[at+7:at+9], "big")
            if (geometry or size != 17 or frame[at+4] != 8 or frame[at+9] != 3 or
                    not any((p.width,p.height)==(width,height) and len(frame)<=p.limit for p in profiles)):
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


def capture_size(device):
    # Запрашиваем 720p только у устройства, сообщившего этот дискретный
    # режим. Не открываем устройство повторно во время потока.
    import fcntl
    import struct
    try:
        with open(device,"rb",buffering=0,opener=lambda path,flags:os.open(path,flags|os.O_NONBLOCK|os.O_NOFOLLOW)) as camera:
            for i in range(32):
                fmt=bytearray(64)
                struct.pack_into("II",fmt,0,i,1)
                fcntl.ioctl(camera,0xc0405602,fmt)  # VIDIOC_ENUM_FMT
                pixel=bytes(fmt[44:48])
                if pixel not in (b"MJPG",b"YUYV",b"NV12"):continue
                for j in range(64):
                    item=bytearray(44)
                    struct.pack_into("I4s",item,0,j,pixel)
                    try:fcntl.ioctl(camera,0xc02c564a,item)  # VIDIOC_ENUM_FRAMESIZES
                    except OSError:break
                    if struct.unpack_from("III",item,8)==(1,1280,720):
                        return ["-input_format",{b"MJPG":"mjpeg",b"YUYV":"yuyv422",b"NV12":"nv12"}[pixel],
                                "-video_size","1280x720"]
    except OSError:
        pass
    return []


def encode_args(hd=False):
    # Маленькую камеру не растягиваем до HD.
    geometry=("scale=w='if(gte(iw,1280)*gte(ih,720),1280,640)':h='if(gte(iw,1280)*gte(ih,720),720,360)'"
              ":force_original_aspect_ratio=increase,crop=w='if(gte(iw,1280)*gte(ih,720),1280,640)':h='if(gte(iw,1280)*gte(ih,720),720,360)'"
              if hd else "scale=640:360:force_original_aspect_ratio=decrease,pad=640:360:(ow-iw)/2:(oh-ih)/2")
    return ["-an", "-threads", "1", "-filter_threads", "1", "-vf",
            f"fps={CAPTURE_FPS},{geometry}",
            "-map_metadata","-1","-c:v","mjpeg","-flags:v","+bitexact","-pix_fmt","yuvj420p",
            "-q:v","7","-f","image2pipe","pipe:1"]


def encode_frame(jpeg, profiles):
    # Только собственная камера. Входящие сетевые JPEG проходят отдельную проверку.
    from PIL import Image
    encoded = {}
    if (HIGH in profiles or MOTION_SOURCE in profiles) and frame_ok(jpeg,(HIGH,)):
        encoded.update((p,jpeg) for p in profiles if p in (HIGH,MOTION_SOURCE))
    if HD_SOURCE in profiles and frame_ok(jpeg,(HD_SOURCE,)):
        encoded[HD_SOURCE]=jpeg
    remaining=set(profiles)-encoded.keys()
    if remaining:
        with Image.open(io.BytesIO(jpeg)) as image:
            if image.size not in ((640,360),(1280,720)):
                raise ValueError("Неожиданный формат камеры")
            for p in remaining:
                geometries=[HIGH if p==HD_SOURCE and image.width<1280 else p]
                if p in DISTANT:
                    geometries.extend(smaller for smaller in reversed(DISTANT) if smaller.width<p.width)
                for geometry in geometries:
                    size=(geometry.width,geometry.height)
                    scaled = image if image.size==size else image.resize(size, Image.Resampling.BILINEAR if hasattr(Image,"Resampling") else Image.BILINEAR)
                    for quality in (p.quality, 32, 16, 9, 5):
                        out = io.BytesIO()
                        scaled.save(out, format="JPEG", quality=quality, subsampling=2)
                        if out.tell() <= min(p.limit,geometry.limit):
                            encoded[p] = out.getvalue()
                            break
                    if p in encoded:
                        break
    return encoded


class LinkQuality:
    """Один неподтверждённый кадр на получателя. Учитываем доставку сверх RTT пустой пробы."""
    def __init__(self):
        self.level = 1
        self.clear_since = None
        self.slow_frames = 0

    def near_profile(self, cinema, version, rtt):
        # На близком маршруте не прореживаем 15 исходных кадров до неравномерных 12.
        # Разрешение, предел размера, очереди и приоритет звука остаются прежними.
        if cinema and version>=5 and self.level==2 and rtt<.020:
            return MOTION_SOURCE
        return PROFILES[self.level]

    def observe(self, elapsed, rtt, late_audio, now, fps=None):
        load = max(0.,elapsed-rtt) * (fps or PROFILES[self.level].fps)
        if late_audio or load > .65:
            self.clear_since = None
            self.slow_frames += 1
            if late_audio or load > 1.2 or self.slow_frames >= 2:
                self.level = max(0,self.level-1)
                self.slow_frames = 0
        else:
            self.slow_frames = 0
            if load > .14:
                self.clear_since = None
            elif self.clear_since is None:
                self.clear_since = now
            elif now-self.clear_since >= 4:
                self.level = min(2,self.level+1)
                self.clear_since = None


class DistantQuality:
    """Measure sustained delivery over multiple acknowledgements on a high-latency path."""
    def __init__(self,rtt,now,level=1):
        self.rtt=rtt
        self.level=level
        self.low_fps=1 if level==0 else 3
        self.sample_start=now
        self.next_upgrade=now+5
        self.received=self.voice_late=0
        self.fastest=float("inf")
        self.delivery_rates=[]

    def observe(self,profile,elapsed,delayed,now,size,transfer=None):
        if profile!=DISTANT[self.level]:
            return
        if self.sample_start is None:
            self.sample_start=now
            return
        self.received+=1
        self.voice_late+=int(delayed)
        self.fastest=min(self.fastest,elapsed)
        if transfer is not None:
            self.delivery_rates.append(8*size/max(.018,transfer))
        seconds=now-self.sample_start
        if seconds<max(2.2,3*self.rtt):
            return
        rate=self.received/seconds
        sustainable=min(profile.fps,max(1,DISTANT_BYTES//size)/max(self.rtt,.1))
        congested=(self.fastest>self.rtt+max(.38,.65*self.rtt) or rate<sustainable*.48
                   or (self.level==2 and rate<2.2 and self.fastest>self.rtt+.15)
                   or self.voice_late>self.received*.45)
        old_level=self.level
        observation=None
        if self.delivery_rates:
            # Receiver timing excludes propagation in both directions. Use a median
            # because encrypted transports occasionally deliver several records together.
            speed=sorted(self.delivery_rates)[len(self.delivery_rates)//2]
            self.low_fps=1 if speed<115000 or self.voice_late>self.received*.25 else 3
            stalled=self.level>0 and (rate<.95 or
                                      (speed<250000 and self.fastest>self.rtt+.28 and rate<sustainable*.70))
            if self.voice_late>self.received*.45 or stalled or speed<(0,105000,240000)[self.level]:
                self.level=max(0,self.level-1)
                self.next_upgrade=now+3
            elif now>=self.next_upgrade and self.voice_late<=self.received*.35:
                if self.level<2 and speed>(155000,340000)[self.level]:
                    self.level+=1
                    self.next_upgrade=now+3
            observation=(self.level,round(speed/1000),round(1000*self.rtt),self.voice_late,self.received)
        elif congested:
            self.level=max(0,self.level-1)
            self.next_upgrade=now+5
        elif now>=self.next_upgrade and rate>=sustainable*.70 and self.voice_late<=self.received*.25:
            self.level=min(2,self.level+1)
            self.next_upgrade=now+5
        self.sample_start=now if self.level==old_level else None
        self.received=self.voice_late=0
        self.fastest=float("inf")
        self.delivery_rates.clear()
        return observation


class Video:
    def __init__(self, lobby):
        self.lobby = lobby
        self.capture = self.process = self.local = None
        self.error = ""
        self.targets = {}
        self.quality = {}
        self.encoded = {}
        self.frame_ready = asyncio.Event()
        self.writers = {}
        self.motion_contacts = {}
        self.motion_routes = {}
        self.remote = {}
        self.serial = 0
        self.devices, self.next_scan = {}, 0
        self.resume = None
        self.resume_until = 0
        self.reserve_out = self.preparing = None
        self.reserve_in = {}

    def direct_pair(self, who, room, contact):
        c = self.lobby
        return bool(c.room == room and contact and c.known.get(who) == contact
                    and contact[0] in c.roster and len(c.roster)==2 and not getattr(c,"cinema",None)
                    and getattr(c,"links",None) and not c.links.transport.current.onion
                    and not any(e.startswith("onion://") for e in c.links.saved))

    def arm(self, who, membership, room, contact):
        if (not self.resume or not self.direct_pair(who,room,contact)
                or self.preparing or self.reserve_out):
            return
        consent = self.resume
        async def open_idle():
            writer = None
            try:
                # Только после открытия обычного VP8-канала. Никаких кадров
                # и запросов на камеру в резервном канале до возврата голоса.
                await asyncio.sleep(.8)
                if self.connection(who) is not membership or self.resume is not consent:
                    return
                reader, writer = await self.lobby.signal_stream(*contact)
                await self.lobby.write_video_hello(writer, room, 6)
                if (await asyncio.wait_for(reader.readexactly(1),5)==b"W"
                        and self.resume is consent and self.direct_pair(who,room,contact)):
                    self.reserve_out = (who,membership,reader,writer,consent)
                    writer = None
            except (OSError,ValueError,asyncio.TimeoutError,asyncio.IncompleteReadError):
                pass
            finally:
                if writer:writer.close()
                if self.preparing is asyncio.current_task():self.preparing = None
        self.preparing = asyncio.create_task(open_idle())

    def take_idle(self, who, membership, room, contact):
        item = self.reserve_out
        if not item or item[1] is membership:
            return None
        self.reserve_out = None
        _,_,reader,writer,consent = item
        if (item[0]==who and consent is self.resume and consent is not None
                and self.direct_pair(who,room,contact) and self.connection(who) is membership
                and not reader.at_eof() and not writer.is_closing()):
            return reader,writer
        writer.close()
        return None

    async def accept_idle(self, who, room, reader, writer, old, contact):
        if (who in self.reserve_in or not self.direct_pair(who,room,contact)
                or who not in self.writers or self.motion_routes.get(who)!=contact[1]):
            return None
        self.reserve_in[who] = writer
        try:
            writer.write(b"W")
            await writer.drain()
            nonce = await reader.readexactly(16)
            for _ in range(120):
                if (not self.direct_pair(who,room,contact) or not self.lobby.permit(who,2)
                        or self.reserve_in.get(who) is not writer):
                    return None
                current = self.connection(who)
                if current and current is not old and who not in self.writers:
                    writer.write(nonce)
                    return current
                await asyncio.sleep(.04)
            return None
        finally:
            if self.reserve_in.get(who) is writer:self.reserve_in.pop(who)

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
            hd = len(peers)==1 and all(self.direct_pair(who,self.lobby.room,self.lobby.known[who]) for who in peers)
            if hd and args[-1].startswith("/dev/video"):
                args=args[:-2]+capture_size(args[-1])+args[-2:]
            self.process = self.lobby.voice.start_audio(args + encode_args(hd), True)
        except OSError as exc:
            self.stop()
            raise ValueError("Для Эфира требуется установленная поддержка камеры FFmpeg.") from exc
        self.targets = peers
        self.quality = dict.fromkeys(peers, STANDARD)
        self.capture = asyncio.create_task(self.publish())

    def stop(self):
        if self.preparing:
            self.preparing.cancel()
            self.preparing = None
        if self.reserve_out:
            self.reserve_out[3].close()
            self.reserve_out = None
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
        self.encoded.clear()
        self.quality.clear()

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
        for writer in self.reserve_in.values():writer.close()
        self.reserve_in.clear()
        for who in list(self.writers):
            self.disconnected(who)
        self.remote.clear()
        self.motion_contacts.clear()
        self.motion_routes.clear()
        self.error = ""

    async def publish(self):
        tasks = []
        pipe = None
        try:
            reader = asyncio.StreamReader(limit=512 * 1024)
            pipe, _ = await asyncio.get_running_loop().connect_read_pipe(
                lambda: asyncio.StreamReaderProtocol(reader), os.fdopen(os.dup(self.process.stdout.fileno()), "rb", buffering=0))
            for who, membership in self.targets.items():
                tasks.append(asyncio.create_task(self.send(who, membership)))
            tick = 0
            while True:
                raw = await asyncio.wait_for(reader.readuntil(b"\xff\xd9"), 5)
                tick += 1
                wanted = set(self.quality.values())
                for p in self.encoded.keys() - wanted:
                    del self.encoded[p]
                due = [p for p in wanted if tick*p.fps//CAPTURE_FPS != (tick-1)*p.fps//CAPTURE_FPS
                       or p not in self.encoded]
                if not due:
                    continue
                encoded = await asyncio.to_thread(encode_frame,raw,due)
                for p,jpeg in encoded.items():
                    self.serial += 1
                    self.encoded[p] = (self.serial,jpeg)
                if encoded:
                    self.frame_ready.set()
                if wanted:
                    self.local = self.encoded.get(max(wanted,key=lambda p:p.width),self.local)
        except (OSError, ValueError, ImportError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError):
            self.error = "Камера не передаёт изображение. Проверьте устройство и доступ к нему."
        finally:
            for task in tasks:
                task.cancel()
            if pipe:
                pipe.close()
            if self.capture is asyncio.current_task():
                self.stop()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def distant(self,who,membership,room,reader,writer,rtt,version=3,initial_level=1):
        # Only the newest encoded image is eligible. Outstanding frames also have a byte ceiling.
        quality=DistantQuality(rtt,time.monotonic(),initial_level)
        # A single outstanding picture can sustain two images per second up to
        # half a second of RTT. Longer paths need multiple pictures in flight.
        single_flight=False
        direct_quality=LinkQuality()
        direct_quality.level=initial_level
        probing=False
        calibrated=version<4
        fast_probes=long_probes=0
        acknowledgements=asyncio.Queue(maxsize=10)
        outstanding=bytes_pending=0
        nearby_probes=0
        awaiting_since=None
        async def receive_acks():
            nonlocal outstanding,bytes_pending,nearby_probes,awaiting_since,probing
            nonlocal single_flight,calibrated,fast_probes,long_probes
            while True:
                sent,profile,size,was_single=await acknowledgements.get()
                awaiting_since=sent
                ack=await asyncio.wait_for(reader.readexactly(1),6)
                awaiting_since=None
                now=time.monotonic()
                if profile is None:
                    if ack!=b"P":
                        raise ValueError("Некорректное подтверждение пробы")
                    sample=now-sent
                    nearby_probes=nearby_probes+1 if sample<.06 else 0
                    quality.rtt=max(.02,min(quality.rtt*1.03,sample))
                    if version>=4:
                        # The authenticated hello can be delayed by contact and room
                        # checks. Choose the flight window from actual echo replies.
                        fast_probes=fast_probes+1 if sample<=.5 else 0
                        long_probes=long_probes+1 if sample>.8 else 0
                        if not single_flight and fast_probes>=(2 if calibrated else 1):
                            direct_quality.level=quality.level
                            direct_quality.clear_since=None
                            direct_quality.slow_frames=0
                            single_flight=True
                        elif single_flight and (long_probes>=2 or sample>1.2):
                            single_flight=False
                        calibrated=True
                    probing=False
                    continue
                if ack not in (b"S",b"V"):
                    raise ValueError("Некорректное подтверждение видео")
                transfer=None
                if version>=4:
                    ms=int.from_bytes(await asyncio.wait_for(reader.readexactly(2),3),"big")
                    if ms>5000:
                        raise ValueError("Некорректное время доставки видео")
                    transfer=ms/1000
                if was_single:
                    elapsed=now-sent
                    previous_level=direct_quality.level
                    direct_quality.observe(elapsed,quality.rtt,ack==b"S",now)
                    quality.level=direct_quality.level
                    speed=round(8*size/max(.018,elapsed-quality.rtt)/1000)
                    observed=((quality.level,speed,round(1000*quality.rtt),int(ack==b"S"),1)
                              if quality.level!=previous_level else None)
                else:
                    observed=quality.observe(profile,now-sent,ack==b"S",now,size,transfer)
                if observed:
                    self.lobby.voice.media_diagnostic(event="videoQ."+".".join(map(str,observed)))
                outstanding-=1
                bytes_pending-=size
        feedback=asyncio.create_task(receive_acks())
        token=object()
        membership[1].distant_video.add(token)
        previous=None
        next_frame=0
        next_probe=time.monotonic()+(0 if version>=4 else 5)
        try:
            while self.connection(who) is membership and self.lobby.room==room:
                if version < 5 and self.motion_contacts.get(who) == self.lobby.known[who][1]:
                    return True
                if feedback.done():
                    feedback.result()
                if nearby_probes>=2:
                    return True
                profile=DISTANT[quality.level]
                self.quality[who]=profile
                sample=self.encoded.get(profile)
                window=1 if single_flight else min(9,max(2,math.ceil((quality.rtt+.18)*profile.fps)+1))
                now=time.monotonic()
                if now>=next_probe and not acknowledgements.full() and (not single_flight or not outstanding):
                    acknowledgements.put_nowait((now,None,0,False))
                    probing=True
                    writer.write(b"\x00\x00")
                    await asyncio.wait_for(writer.drain(),3)
                    next_probe=now+(3 if single_flight else 5)
                if awaiting_since is not None and now-awaiting_since>quality.rtt+max(.6,.55*quality.rtt):
                    if membership[1].audio_delayed(linger=False):
                        quality.level=0
                        quality.low_fps=1
                        if single_flight:
                            direct_quality.level=0
                            direct_quality.clear_since=None
                    await asyncio.sleep(.04)
                    continue
                if (not calibrated or not sample or sample[0]==previous or outstanding>=window or now<next_frame or (single_flight and probing)
                        or (membership[2] is not None and membership[2].qsize()>=2)
                        or membership[1].audio_delayed(linger=False) or bytes_pending+len(sample[1])>DISTANT_BYTES):
                    await asyncio.sleep(.012)
                    continue
                previous,jpeg=sample
                size=len(jpeg)
                outstanding+=1
                bytes_pending+=size
                acknowledgements.put_nowait((now,profile,size,single_flight))
                header=size.to_bytes(2,"big")+bytes([48])
                if single_flight:
                    writer.write(header+jpeg)
                    await asyncio.wait_for(writer.drain(),3)
                    next_frame=now+1/profile.fps
                    continue
                # Spread a pipelined JPEG across its capture period to leave room for voice.
                if version>=4:
                    writer.write(header)
                    header=b""
                    await asyncio.wait_for(writer.drain(),3)
                    await asyncio.sleep(.022)
                for offset in range(0,size,1536):
                    writer.write(header+jpeg[offset:offset+1536])
                    header=b""
                    await asyncio.wait_for(writer.drain(),3)
                    if offset+1536<size:
                        await asyncio.sleep(.005 if version>=4 else min(.015,.6*1536/(size*profile.fps)))
                cadence=quality.low_fps if quality.level==0 else profile.fps
                next_frame=now+1/cadence
        finally:
            membership[1].distant_video.discard(token)
            feedback.cancel()
            await asyncio.gather(feedback,return_exceptions=True)

    async def send(self, who, membership):
        # На длинном пути заголовки отдельных звуковых пакетов могут
        # заполнить очередь ещё до согласования камеры. Используем ту же
        # упаковку, что и при видео, без доступа к камере у получателя.
        preparing = None
        if (self.connection(who) is membership
                and self.direct_pair(who,self.lobby.room,self.lobby.known.get(who))):
            preparing = object()
            membership[1].camera_senders.add(preparing)
        try:
            await self.send_frames(who, membership)
        finally:
            if preparing is not None:
                membership[1].camera_senders.discard(preparing)

    async def send_frames(self, who, membership):
        peer, cert = self.lobby.known[who]
        room = self.lobby.room
        version = 5
        first_offer = True
        prefer_motion = False
        quality = LinkQuality()
        while self.connection(who) is membership and self.lobby.room == room:
            writer = None
            try:
                if self.motion_contacts.get(who) == cert:
                    version = 5
                idle = self.take_idle(who,membership,room,(peer,cert))
                reader, writer = idle or await self.lobby.signal_stream(peer, cert)
                start = time.monotonic()
                if idle:
                    version = 5
                    nonce = secrets.token_bytes(16)
                    writer.write(nonce)
                    await writer.drain()
                    if not secrets.compare_digest(await asyncio.wait_for(reader.readexactly(16),4),nonce):
                        raise ValueError("Канал камеры не подтверждён.")
                    if self.connection(who) is not membership or not self.resume:
                        return
                    self.lobby.voice.media_diagnostic(event="videoStandby")
                else:
                    await self.lobby.write_video_hello(writer, room, version)
                reply = await asyncio.wait_for(reader.read(1), 12 if version == 5 else 5)
                if version == 5 and reply == b"B":
                    self.motion_contacts[who] = cert
                    await asyncio.sleep(.35)
                    continue
                if version > 1 and not reply:
                    # После обрыва прежний поток на дальней стороне ещё может
                    # закрываться. EOF сам по себе не отменяет подтверждённый VP8.
                    if version == 5 and (first_offer or self.motion_contacts.get(who) == cert):
                        first_offer = False
                        await asyncio.sleep(.35)
                    else:
                        version -= 1
                    continue
                if reply != (b"A" if version>=2 else b"V"):
                    return
                rtt = time.monotonic()-start
                if version == 5:
                    self.motion_contacts[who] = cert
                    # Собеседник уже подтвердил комнату. На известном дальнем
                    # маршруте проба и выбор кодека могут лететь вместе.
                    hd = self.direct_pair(who,room,(peer,cert)) and negotiated_hd(writer)
                    pending_probe = hd or prefer_motion or self.motion_routes.get(who) == cert or rtt >= 1 / HIGH.fps
                    if pending_probe:
                        motion = True
                        writer.write(b"?H" if hd else b"?M")
                    else:
                        start = time.monotonic()
                        writer.write(b"?")
                        await writer.drain()
                        if await asyncio.wait_for(reader.readexactly(1), 8) != b"P":
                            return
                        rtt = time.monotonic() - start
                        motion = rtt >= 1 / HIGH.fps
                        writer.write(b"M" if motion else b"J")
                    await writer.drain()
                    if motion:
                        self.motion_routes[who] = cert
                        self.arm(who,membership,room,(peer,cert))
                        source=HD_SOURCE if hd else MOTION_SOURCE
                        self.quality[who] = source
                        token = object()
                        membership[1].distant_video.add(token)
                        try:
                            await motion_codec["send"](reader, writer,
                                lambda: self.connection(who) is membership and self.lobby.room == room,
                                lambda: self.encoded.get(source), rtt,
                                lambda *values: self.lobby.voice.media_diagnostic(event="videoQ."+".".join(map(str,values))),
                                pending_probe=pending_probe, hd=hd,
                                voice_waiting=lambda: membership[2] is not None and membership[2].qsize()>=3)
                        finally:
                            membership[1].distant_video.discard(token)
                        return
                next_probe = 0.
                previous = None
                while self.connection(who) is membership and self.lobby.room == room:
                    if version < 5 and self.motion_contacts.get(who) == cert:
                        break
                    if version>=3 and rtt>=.08:
                        if version == 5:
                            prefer_motion = True
                            break
                        if await self.distant(who,membership,room,reader,writer,rtt,version,quality.level):
                            # Reopen only the video stream to discard pending ACKs from the old window.
                            break
                        return
                    if version>=2 and time.monotonic()>=next_probe:
                        start=time.monotonic()
                        writer.write(b"\x00\x00")
                        await asyncio.wait_for(writer.drain(),3)
                        if await asyncio.wait_for(reader.readexactly(1),5)!=b"P":
                            return
                        rtt=time.monotonic()-start
                        next_probe=time.monotonic()+4
                    profile = quality.near_profile(getattr(self.lobby,"cinema",None),version,rtt) if version>=2 else STANDARD
                    self.quality[who] = profile
                    sample = self.encoded.get(profile)
                    if sample and sample[0] != previous:
                        previous, jpeg = sample
                        start=time.monotonic()
                        header=len(jpeg).to_bytes(2,"big")
                        if version>=2:
                            # Bound the backlog on nearby peers; avoid a round trip per 2 KiB over an onion route.
                            stride=2 if rtt<.05 else 16
                            chunk=stride*1024
                            header+=bytes([stride])
                            for offset in range(0,len(jpeg),chunk):
                                writer.write(header + jpeg[offset:offset+chunk])
                                header=b""
                                if offset+chunk<len(jpeg):
                                    await asyncio.wait_for(writer.drain(),3)
                                    if await asyncio.wait_for(reader.readexactly(1),5)!=b"C":
                                        return
                        else:
                            writer.write(header + jpeg)
                        await asyncio.wait_for(writer.drain(), 3)
                        ack=await asyncio.wait_for(reader.readexactly(1), 5)
                        if ack!=b"V" and not (version>=2 and ack==b"S"):
                            return
                        elapsed=time.monotonic()-start
                        if version>=2:
                            quality.observe(elapsed,rtt,ack==b"S",time.monotonic(),profile.fps)
                        period = 1. if ack==b"S" and quality.level==0 else 1/profile.fps
                        # В быстром режиме ритм задаёт источник и подтверждение получателя.
                        # Небольшой запас сглаживает разброс планировщика без очереди кадров.
                        if profile is MOTION_SOURCE and ack==b"V":
                            period = 1/16
                        await asyncio.sleep(max(0,period-elapsed))
                    elif getattr(self.lobby,"cinema",None):
                        self.frame_ready.clear()
                        try:
                            await asyncio.wait_for(self.frame_ready.wait(),1)
                        except asyncio.TimeoutError:
                            pass
                    else:
                        await asyncio.sleep(.02)
            except (OSError, ValueError, asyncio.IncompleteReadError, asyncio.TimeoutError):
                quality.level = 0
                quality.clear_since = None
            finally:
                if writer:
                    writer.close()
            await asyncio.sleep(2)

    async def receive(self, who, room, reader, writer, version=1):
        membership = self.connection(who)
        contact = self.lobby.known.get(who)
        if (not membership or not contact or contact[0] not in self.lobby.roster
                or self.lobby.room != room):
            return
        if version == 6:
            membership = await self.accept_idle(who,room,reader,writer,membership,contact)
            if not membership:
                return
            version = 5
        if version == 5:
            self.motion_contacts[who] = contact[1]
        if who in self.writers:
            if version == 5:
                writer.write(b"B")
                await writer.drain()
            return
        self.writers[who] = writer
        token=object()
        try:
            adaptive = version>=2
            profiles = PROFILES if adaptive else (STANDARD,)
            writer.write(b"A" if adaptive else b"V")
            await writer.drain()
            if version == 5:
                if await asyncio.wait_for(reader.readexactly(1), 12) != b"?":
                    return
                writer.write(b"P")
                await writer.drain()
                mode = await asyncio.wait_for(reader.readexactly(1), 12)
                hd = (mode==b"H" and self.direct_pair(who,room,contact) and negotiated_hd(writer))
                if mode == b"M" or hd:
                    self.motion_routes[who] = contact[1]
                    def display(jpeg):
                        self.serial += 1
                        self.remote[who] = self.serial, jpeg, time.monotonic()
                    membership[1].distant_video.add(token)
                    await motion_codec["receive"](reader, writer,
                        lambda: self.connection(who) is membership and self.lobby.room == room
                                and self.writers.get(who) is writer, display, membership[1],hd=hd)
                    return
                if mode != b"J":
                    return
            last_probe = -10.
            last_frame = 0.
            while self.connection(who) is membership:
                size = int.from_bytes(await asyncio.wait_for(reader.readexactly(2), 6), "big")
                if adaptive and size==0:
                    now=time.monotonic()
                    if now-last_probe<1: return
                    last_probe=now
                    writer.write(b"P")
                    await writer.drain()
                    continue
                if not 16 < size <= profiles[-1].limit:
                    return
                if adaptive:
                    stride=(await asyncio.wait_for(reader.readexactly(1),3))[0]
                    if stride not in ((2,16,48) if version>=3 else (2,16)):
                        return
                    if stride==48:
                        membership[1].distant_video.add(token)
                    data=bytearray()
                    started=time.monotonic()
                    deadline=started+5
                    while len(data)<size:
                        length=min(stride*1024,size-len(data))
                        data.extend(await asyncio.wait_for(reader.readexactly(length),deadline-time.monotonic()))
                        if len(data)<size:
                            writer.write(b"C")
                            await writer.drain()
                    data=bytes(data)
                    transfer_ms=min(5000,round((time.monotonic()-started)*1000))
                    await asyncio.sleep(max(0,last_frame+1/16-time.monotonic()))
                    last_frame=time.monotonic()
                else:
                    data = await asyncio.wait_for(reader.readexactly(size), 3)
                if self.connection(who) is not membership or self.lobby.room != room or not frame_ok(data,profiles):
                    return
                self.serial += 1
                self.remote[who] = (self.serial, data, time.monotonic())
                delayed=adaptive and membership[1].audio_delayed(linger=not (version>=3 and stride==48))
                timing=transfer_ms.to_bytes(2,"big") if version>=4 and stride==48 else b""
                writer.write((b"S" if delayed else b"V")+timing)
                await writer.drain()
                if not adaptive:
                    await asyncio.sleep(1/STANDARD.fps)
        finally:
            membership[1].distant_video.discard(token)
            if self.writers.get(who) is writer:
                self.writers.pop(who)
                self.remote.pop(who, None)

    def snapshot(self, known):
        self.check_resume()
        now = time.monotonic()
        if now >= self.next_scan:
            self.devices, self.next_scan = camera_devices(), now + 5
        frames = {who: item[:2] for who,item in self.remote.items()
                  if now - item[2] < 6 and who in self.writers and self.connection(who)}
        if self.local:
            frames["self"] = self.local
        return {"active": self.capture is not None, "reconnecting": bool(self.resume_until), "error": self.error, "devices": self.devices,
                "frames": {who: {"serial": n, **({"jpeg": base64.b64encode(jpeg).decode("ascii")}
                           if known.get(who) != n else {})} for who,(n,jpeg) in frames.items()}}
