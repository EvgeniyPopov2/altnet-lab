"""Дорожки VP8 принятого Эфира поверх уже проверенного сигнального TLS-сокета."""
import asyncio
import math
import base64
import copy
from collections import deque
import re
import secrets
import ssl
import struct
import time
import runpy
from pathlib import Path

PRISM = runpy.run_path(str(Path(__file__).with_name("air_prism.py")))

VERSION = 1
FORMATS = {"720p30": (1280, 720, 30), "720p60": (1280, 720, 60),
           "1080p30": (1920, 1080, 30), "1080p60": (1920, 1080, 60)}
MAX_FRAME = 96 * 1024
MAX_QUEUE = 192 * 1024
MAX_SNAPSHOT = 320 * 1024
HEADER = struct.Struct("!II")
# Значения входят в сетевой формат и сохраняются при добавлении новых режимов.
FORMAT_BITS = {"720p30": 1, "720p60": 2, "1080p30": 4, "1080p60": 8}
ALL_FORMATS = sum(FORMAT_BITS.values())


def common_format(source, maximum, masks):
    check(source in ("camera", "screen") and isinstance(maximum, str) and maximum in FORMATS)
    allowed=ALL_FORMATS
    for mask in masks:
        check(type(mask) is int and 0<=mask<=ALL_FORMATS)
        allowed &= mask
    width,_,fps=FORMATS[maximum]
    choices=[name for name,(w,_,rate) in FORMATS.items()
             if w<=width and rate<=fps and allowed & FORMAT_BITS[name]]
    if not choices:raise TrackUnavailable("У участников нет общего режима HD в выбранных пределах.")
    def rank(name):
        w,_,rate=FORMATS[name]
        return (w,rate) if source=="screen" else (rate,w)
    return max(choices,key=rank)


def check(condition):
    if not condition:
        raise ValueError("Некорректная дорожка Эфира.")


def description(value):
    check(isinstance(value, dict) and set(value) == {"v", "id", "source", "format", "codec"})
    check(type(value["v"]) is int and value["v"] in (VERSION, 2, 3))
    check(value["codec"] == "vp8" or (value["v"] == 3 and value["source"] == "screen" and value["codec"] == "altnet-prism-1"))
    check(isinstance(value["id"], str) and re.fullmatch("[0-9a-f]{32}", value["id"]))
    check(value["source"] in ("camera", "screen") and isinstance(value["format"], str) and value["format"] in FORMATS)
    return value


def spatial_modes(fmt, version=2, source=None):
    """Ширина, высота, предел кадров/с и бит/с на каждой ступени."""
    width,height,fps=FORMATS[fmt]
    # При наличии обратной связи о речи сначала уменьшаем частоту и битрейт,
    # сохраняя разрешение для текста и мелких деталей на следующей ступени.
    screen = version >= 3 and source == "screen"
    # На младших ступенях часть кадров экрана заменяется свежей опорой.
    # Даём кодировщику запас частоты при прежнем бюджете байтов.
    economical = (640,360,15 if screen else 12,62000) if version >= 3 else (320,180,12,62000)
    camera = version >= 3 and source == "camera"
    if camera:
        economical = (640,360,min(20,fps),62000)
    smallest = (256,144,15 if screen or camera else 10,32000)
    return ((width,height,fps,round(width*height*fps*.05)),
            (960,540,24 if camera else 20,420000),(640,360,20 if camera else 15,145000),economical,smallest)


def track_ack(request_key, reserve):
    if reserve is None:return b"K" if request_key else b"A"
    return bytes([128 | (64 if request_key else 0) | min(50,max(0,reserve//20))])


async def camera_reports_available(reader):
    # C follows the complete legacy screen-capability suffix. Older peers
    # close the formats stream after P, PZ or PZTM.
    offers = (b"PC", b"PZC", b"PZTMC")
    prefix = b""
    while any(offer.startswith(prefix) for offer in offers):
        byte = await reader.read(1)
        if not byte:
            return False
        prefix += byte
        if prefix in offers:
            return True
    return False


def read_ack(value, version):
    if value in (b"A",b"K"):return value==b"K",None
    code=value[0]
    check(version==3 and code&128 and (code&63)<=50)
    return bool(code&64), (code&63)*20


class PeerPlayout:
    def __init__(self, early_feedback=False):
        self.early_feedback = early_feedback
        self.healthy_since = None
        self.mean_frame_bytes = 0.
        self.ms=None
        self.low=False
        self.until=0.
        self.settle_until=0.

    def update(self, ms, now, picture_size=0):
        if self.early_feedback:
            if picture_size:
                self.mean_frame_bytes = ((7*self.mean_frame_bytes + picture_size)/8
                                         if self.mean_frame_bytes else picture_size)
            if ms is None or ms < 240:
                self.healthy_since = None
            elif (self.healthy_since is None or now > self.until
                  or (self.ms is not None and self.ms - ms >= 120)):
                self.healthy_since = now
        self.ms=ms
        self.until=now+3.
        if ms is None:
            self.low=False
            self.settle_until=0.
        elif ms>=160:
            if self.low:
                self.settle_until = now + (.4 if self.early_feedback else 2.)
            self.low=False
        elif ms<=60:
            self.low=True

    def video_window(self, frames, byte_limit, now):
        # Два изображения продолжают приносить отчёты, пока звук восстанавливается.
        # Одиночный опорный кадр может пройти и при малом байтовом окне.
        if self.ms is not None and self.low and now<=self.until:
            return min(frames,2), min(byte_limit,4000)
        if self.ms is not None and (self.low or now<self.settle_until):
            if self.early_feedback and not self.low:
                return min(frames,12), min(byte_limit,12000)
            return min(frames,6), min(byte_limit,8000)
        return frames, byte_limit

    def screen_window(self, frames, byte_limit, size, pending, rtt, fps, now):
        # Оценка числа и объёма кадров на один измеренный оборот подтверждения.
        if (self.healthy_since is None or now - self.healthy_since < .4 or now > self.until
                or now < self.settle_until or not self.mean_frame_bytes
                or rtt < DISTANT_RTT or size > 12288):
            return frames, byte_limit
        ample = self.ms >= 480
        slots = min(64 if ample else 48, math.ceil(min(fps,30)*(min(rtt,4.)+.25))+3)
        capacity = min(48000 if ample else 32000,
                       max(24000, math.ceil(slots*self.mean_frame_bytes) + size + 4096))
        if pending + size > capacity:
            return frames, byte_limit
        return max(frames,slots), max(byte_limit,capacity)

    def pressure(self, meter, now):
        if self.ms is None or now>self.until:return meter.audio_delayed(linger=True)
        return self.low


def picture_window(version, size, pending, budget, rtt, fps, healthy, voice_late, camera_reserve=0):
    small = version >= 2 and pending <= 24000 and size <= 1600
    slots = 36 if small else 18
    byte_limit = max(budget, 24000 if healthy else 18000) if small and not voice_late else budget
    # More small camera deltas may travel during one measured acknowledgement round trip.
    # This never extends the existing byte allowance or the low-audio window.
    if (version == 3 and small and healthy and not voice_late and camera_reserve >= 320
            and rtt >= DISTANT_RTT and fps <= 20 and pending + size <= min(24000, byte_limit)):
        slots = max(slots, min(64, math.ceil(min(rtt, 4.) * fps) + 2))
    # На длинном маршруте более крупный опорный кадр раньше возвращал лимит
    # к 18 кадрам посреди потока небольших дельт. Разрешаем продолжить в том
    # же ограниченном числе байт, только пока у адресата есть запас речи.
    if version == 3 and healthy and not voice_late and rtt >= DISTANT_RTT and fps <= 15 and 1600 < size <= 8192 and pending + size <= 24000:
        return 36, max(byte_limit, 24000), True
    return slots, byte_limit, small


def keyframe(data, fmt, version=1):
    check(3 < len(data) <= MAX_FRAME)
    tag = int.from_bytes(data[:3], "little")
    check(tag & 16 and (tag >> 1) & 7 <= 3 and tag >> 5 <= len(data)-3)
    key = not tag & 1
    if key:
        check(len(data) >= 10 and data[3:6] == b"\x9d\x01\x2a")
        size = struct.unpack_from("<HH", data, 6)
        allowed = (mode[:2] for mode in spatial_modes(fmt)) if version>=2 else (FORMATS[fmt][:2],)
        check(size in allowed)
    return key


def track_key(data, desc):
    if desc["codec"] == "vp8":
        return keyframe(data, desc["format"], desc["v"])
    sizes = {mode[:2] for mode in spatial_modes(desc["format"], desc["v"], "screen")}
    return PRISM["inspect_record"](data, sizes, lambda part: keyframe(part, desc["format"], desc["v"]))


class TrackUnavailable(ValueError):
    """Сообщение для доверенной панели. Тексты задаёт только местный обработчик."""


class TrackTransient(TrackUnavailable):
    """Временная недоступность прежнего защищённого маршрута, не новое согласие."""


class CameraResume:
    """Одно согласие в памяти процесса: прежняя камера и точный состав комнаты."""
    SECONDS = 90

    def __init__(self, lobby, desc, device, identify, prepare):
        check(desc["source"] == "camera" and re.fullmatch(r"video[0-9]{1,4}", device))
        self.control_id, self.maximum = desc["id"], desc["format"]
        self.room, self.me = lobby.room, copy.deepcopy(lobby.me)
        self.profile_device = getattr(lobby, "device", None)
        self.roster = copy.deepcopy(lobby.roster)
        self.peers = [p for p in self.roster if p["id"] != self.me["id"]]
        check(0 < len(self.peers) <= 7)
        self.pins = {}
        for peer in self.peers:
            record = lobby.known.get(peer["id"])
            check(record and record[0] == peer and isinstance(record[1], bytes) and record[1])
            self.pins[peer["id"]] = record[1]
        self.device, self.identify, self.prepare = device, identify, prepare
        self.physical = identify(device)
        check(self.physical is not None)
        self.deadline = 0.
        self.retry_at = 0.
        self.members = {}
        self.awaiting = set()
        self.level = 0
        self.resumed_quality = False

    def valid(self, lobby):
        if (lobby.room != self.room or lobby.me != self.me or lobby.roster != self.roster
                or getattr(lobby, "device", None) != self.profile_device):
            return False
        for peer in self.peers:
            if lobby.known.get(peer["id"]) != (peer, self.pins[peer["id"]]):
                return False
        try:
            return self.identify(self.device) == self.physical
        except (OSError, ValueError):
            return False


class Quality:
    """Частые перегрузки снижают бюджет быстро, устойчивый запас возвращает его по ступени."""
    def __init__(self, level=0):
        check(type(level) is int and 0 <= level < 5)
        self.level = level
        self.last_change = self.last_pressure = time.monotonic()
        self.since = None

    def observe(self, busy, now, recovered=False, recoverable=True):
        if not recoverable:
            # Время без свежих подтверждений не считается здоровым наблюдением.
            self.last_pressure = now
        if recoverable and recovered and self.level>=3 and now-self.last_change>=10:
            self.level-=1
            self.last_change=self.last_pressure=now
            self.since=None
        elif busy:
            self.last_pressure = now
            if self.since is None:
                self.since = now
            if now - self.since >= .35 and now - self.last_change >= .75 and self.level < 4:
                self.level += 1
                self.last_change = now
        else:
            self.since = None
            if recoverable and self.level and now - max(self.last_change, self.last_pressure) >= 6:
                self.level -= 1
                self.last_change = now
        return self.level


def pacing_rate(delivered, elapsed, media_seconds, rtt, best_rtt, pending, queued_bytes):
    # Скорость вычисляется по подтверждённым байтам конкретного получателя.
    # Пустую очередь и обычную задержку длинного маршрута не ограничиваем.
    if (elapsed <= 0 or media_seconds >= .8*elapsed or pending < 3 or queued_bytes < 8000
            or rtt <= max(.8, best_rtt * 1.4 + .20)):
        return 0
    return max(6000., .80 * delivered / elapsed)


# При таком времени оборота пакета применяем речевой режим дальнего маршрута.
DISTANT_RTT = .45


def flight_limit(current, rtt, best, delivered, elapsed):
    # Даже при позднем первом ответе несколько секунд видео не должны
    # попасть в очередь сети впереди речи. Рост окна требует новых ACK.
    if rtt > max(.8, best*1.5+.2):
        return max(12000, min(current, int(delivered / elapsed * (best+.15))))
    return min(MAX_QUEUE, current + max(4096, min(16000, delivered//2)))


class Pictures:
    """При перегрузке следующий декодируемый участок начинается с опорного кадра."""
    def __init__(self, screen=False, *, live_camera=False):
        self.screen = screen
        self.live_camera = live_camera
        self.panel_drained = None
        self.refresh_requested = False
        self.last_refresh_ms = -1000
        self.audio_ready_until = 0.
        self.pressure_until = 0.
        self.pressure_reason = ""
        self.waiting_for_credit = False
        self.recovery_since = None
        self.recovery_until = 0.
        self.accepted = False
        self.acked_until = 0.
        self.frames = deque()
        self.bytes = 0
        self.waiting_for_key = True
        self.dropped = False
        self.ready = asyncio.Event()

    def delivery_window(self, now, healthy):
        if healthy:
            if self.recovery_since is None or now>self.recovery_until:
                self.recovery_since=now
            self.recovery_until=now+3.5
        else:
            self.recovery_since=None
            self.recovery_until=0.

    def ready_to_probe(self, now):
        return self.recovery_since is not None and self.recovery_since+3<=now<=self.recovery_until

    def report_playout(self, reserve, now):
        self.audio_ready_until = now + 3. if reserve is not None and reserve >= 160 else 0.
        if not self.audio_ready_until:
            self.refresh_requested = False

    @property
    def need_key(self):
        return self.waiting_for_key or self.refresh_requested

    def clear(self):
        self.frames.clear()
        self.bytes = 0
        self.waiting_for_key = True
        self.refresh_requested = False
        self.ready.clear()

    def put(self, stamp, data, key):
        replaced = 0
        # A newly encoded camera keyframe has no dependency on waiting deltas.
        # Only replace an unsent backlog on this accepted outgoing camera.
        if (self.live_camera and self.accepted and key and self.frames
                and stamp - self.frames[0][0] >= 250):
            replaced = len(self.frames)
            self.clear()
        if key and self.screen and not self.waiting_for_key:
            # Общая опора восстанавливает все очереди этой дорожки.
            self.last_refresh_ms = stamp
        if self.screen and self.accepted and self.frames and stamp - self.frames[0][0] >= 300:
            if key:
                # Только опорное изображение может заменить целую цепочку VP8.
                replaced = len(self.frames)
                self.clear()
            elif (len(self.frames) >= 2 and stamp - self.last_refresh_ms >= 1000
                  and time.monotonic() < self.audio_ready_until):
                # Старую цепочку можно передавать до поступления свежей опоры.
                self.refresh_requested = True
                self.last_refresh_ms = stamp
        if key:
            self.refresh_requested = False
        if self.bytes+len(data) > MAX_QUEUE or len(self.frames) >= 18:
            self.clear()
            self.dropped = True
        if self.waiting_for_key and not key:
            return 0
        self.waiting_for_key = False
        self.frames.append((stamp, data))
        self.bytes += len(data)
        self.ready.set()
        return replaced

    def pop(self):
        stamp, data = self.frames.popleft()
        self.bytes -= len(data)
        if not self.frames:
            self.refresh_requested = False
            self.ready.clear()
        return stamp, data


class Tracks:
    def __init__(self, lobby, write_packet):
        self.lobby = lobby
        self.write_packet = write_packet
        self.local = None
        self.opening = None
        self.targets = {}
        self.jobs = set()
        self.incoming = {}
        self.spatial = self.reserve_feedback = self.prism = False
        self.formats = set()
        self.last_poll = 0.
        self.room = None
        self.last_stamp = -1
        self.error = ""
        self.cursor = 0
        self.quality = Quality()
        self.device_until = 0.
        self.device_samples = deque(maxlen=128)
        self.receiver_busy = set()
        self.resume = None
        self.resume_job = None
        self.stages = dict.fromkeys(("cameraHardwareFrames","cameraHardwareFallbacks","tileSent","tileReceived","tileBytesSent","tileDenseBytes","receivePayloadMs","receivePrismMs","receiveVoiceHoldMs","receivePanelHoldMs","panelWaits","panelEarlyAcks","receiveRateHoldMs","lowReserveFrames","prismZstdSent","prismZstdReceived","prismExactSent","prismMotionSent","prismExactReceived","prismMotionReceived","wideScreenFrames","wideByCount","wideByBytes","wideDepthSum","wideBytesSum","wideOver36","wideOver24k","noticeLow","noticeHigh","resumeByNotice","resumeByAck","noticeLeadSamples","noticeLeadMs","resumeFrameSamples","resumeFrameMs","encoded","staleCameraFrames","staleScreenFrames","screenSourceSkips","sent","sentBytes","acked","roundTripMs","creditMs","voiceWindowMs","frameWaitMs","byteWaitMs","picturePaceMs","voiceWaitMs","pacedMs","received","panel","reserveSamples","reserveTotalMs","reserveLow","reserveHealthy"), 0)

    def job(self, work):
        task = asyncio.create_task(work)
        self.jobs.add(task)
        task.add_done_callback(self.jobs.discard)

    def member(self, who):
        return self.lobby.video.connection(who)

    def release(self):
        self.opening = self.local = None
        try:
            current = asyncio.current_task()
        except RuntimeError:
            current = None
        for job in self.jobs:
            # Вызвавшая stop задача сама выходит через finally: не прерываем
            # её ожидание полного закрытия своего захвата/дочернего процесса.
            if job is not current:
                job.cancel()
        self.targets.clear()
        self.device_until = 0.
        self.device_samples.clear()

    def stop(self):
        self.resume = None
        task, self.resume_job = self.resume_job, None
        if task:
            try:
                current = asyncio.current_task()
            except RuntimeError:
                current = None
            if task is not current:
                task.cancel()
        self.release()

    def control_id(self):
        desc = self.local or self.opening
        return self.resume.control_id if self.resume else desc["id"] if desc else None

    def reconnecting(self):
        consent = self.resume
        if not consent or not consent.deadline:
            return None
        return {"id": consent.control_id, "remainingMs": max(0, min(90000,
            math.ceil(1000 * (consent.deadline - time.monotonic()))))}

    def authorize_camera(self, pending):
        consent = self.resume
        if not consent:
            return
        now = time.monotonic()
        if (pending is None or self.opening is not pending or pending["source"] != "camera"
                or not consent.valid(self.lobby) or now-self.last_poll > 4
                or (consent.deadline and now >= consent.deadline)):
            self.stop()
            raise TrackUnavailable("Согласие на восстановление камеры больше не действует.")

    def authorize_capture(self, consent, desc):
        # Отложенная задача старой камеры не вправе открыть устройство или
        # отменить новое согласие. Проверяем срок ещё раз прямо перед spawn.
        if consent is None or self.resume is not consent or self.local is not desc:
            raise TrackUnavailable("Задача захвата больше не принадлежит текущей камере.")
        now = time.monotonic()
        if (desc["source"] != "camera" or not consent.valid(self.lobby)
                or now-self.last_poll > 4 or (consent.deadline and now >= consent.deadline)):
            self.stop()
            raise TrackUnavailable("Согласие на открытие камеры больше не действует.")

    def interrupted(self):
        consent = self.resume
        now = time.monotonic()
        if (not consent or not consent.valid(self.lobby) or now-self.last_poll > 4
                or (consent.deadline and now >= consent.deadline)):
            self.stop()
            return False
        # Повторный разрыв и входящие пакеты не продлевают срок согласия.
        if not consent.deadline:
            consent.deadline = now + CameraResume.SECONDS
        consent.retry_at = now + .25
        if self.local is not None and self.local["source"] == "camera":
            # Бюджет принадлежит только этому ещё действующему согласию.
            # Новая явная передача и экран не наследуют прежнюю ступень.
            consent.level = self.quality.level
            consent.resumed_quality = True
        self.release()
        self.error = ""
        return True

    def confirm_frame(self, who, member, desc):
        consent = self.resume
        if (not consent or not consent.deadline or self.local is not desc
                or consent.members.get(who) is not member or self.member(who) is not member
                or who not in consent.awaiting):
            return False
        now = time.monotonic()
        if not consent.valid(self.lobby) or now-self.last_poll > 4 or now >= consent.deadline:
            self.stop()
            return False
        consent.awaiting.remove(who)
        if not consent.awaiting:
            # ACK не даёт нового согласия. Он подтверждает возвращение всей
            # уже разрешённой группы; пустые dial/spawn срок не продлевают.
            consent.deadline = 0.
            return True
        return False

    async def watch_camera(self, consent):
        try:
            while self.resume is consent:
                now = time.monotonic()
                if (not consent.valid(self.lobby) or now-self.last_poll > 4
                        or (consent.deadline and now >= consent.deadline)):
                    self.stop()
                    self.error = "Восстановление завершено. Проверьте комнату и включите прежнюю камеру вручную."
                    return
                if self.local and any(self.member(who) is not member for who, member in consent.members.items()):
                    self.interrupted()
                elif (consent.deadline and not self.opening and not self.local and now >= consent.retry_at
                      and self.lobby.session.phase == "connected" and all(self.member(p["id"]) for p in consent.peers)
                      and not any(not task.done() for task in self.jobs)):
                    # Старый захват уже завершил finally/закрытие устройства.
                    pending = description({"v": VERSION, "id": secrets.token_hex(16), "source": "camera",
                                           "format": consent.maximum, "codec": "vp8"})
                    self.opening = pending
                    self.job(self.reopen_camera(consent, pending))
                await asyncio.sleep(.25)
        except asyncio.CancelledError:
            pass

    async def reopen_camera(self, consent, pending):
        try:
            await consent.prepare(pending)
        except (TrackTransient, OSError, asyncio.TimeoutError):
            if self.resume is consent and self.opening is pending:
                self.opening = None
                consent.retry_at = time.monotonic() + 1
        except ValueError:
            if self.resume is consent:
                self.stop()
                self.error = "Не удалось безопасно вернуть прежнюю камеру. Включите её вручную."
        finally:
            if self.opening is pending:
                self.opening = None

    def close(self):
        self.stop()
        for _, _, writer in self.incoming.values():
            writer.close()
        self.incoming.clear()
        self.spatial = self.reserve_feedback = self.prism = False
        self.formats.clear()
        self.receiver_busy.clear()
        self.stages.update(dict.fromkeys(self.stages, 0))
        self.room = None
        self.error = ""

    def disconnected(self, who):
        if self.opening or who in self.targets:
            if not self.interrupted():
                self.error = "Состав соединений изменился. Для продолжения включите передачу снова."
        track = self.incoming.pop(who, None)
        if track:
            track[2].close()

    def format_mask(self, who, room):
        if (self.lobby.room!=room or self.room!=room or self.lobby.session.phase!="connected"
                or not self.member(who) or time.monotonic()-self.last_poll>4):
            return 0
        return sum(FORMAT_BITS[name] for name in self.formats)

    async def media_stream(self, peer, pin, room, member):
        # При медленном первом соединении сохраняем то же согласие и тот же TLS-пин.
        for attempt in range(2):
            if (self.lobby.room != room or self.member(peer["id"]) is not member
                    or self.lobby.known.get(peer["id"]) != (peer, pin)):
                raise TrackUnavailable("Во время подключения изменилась карточка участника.")
            try:
                return await _qa_observe_await(15, self.lobby.signal_stream(peer, pin))
            except (asyncio.TimeoutError, ConnectionError):
                if attempt:
                    raise
                await asyncio.sleep(.2)

    async def agreed_format(self, source, maximum, encoders=None):
        fmt,_ = await self.agreed_mode(source,maximum,encoders,False)
        return fmt

    async def agreed_mode(self, source, maximum, encoders, spatial, reserve_feedback=False, prism=False):
        check(source in ("camera", "screen") and isinstance(maximum, str) and maximum in FORMATS)
        if encoders is None:
            encoders = list(FORMATS)
        check(isinstance(encoders, list) and 0 < len(encoders) <= len(FORMATS)
              and all(isinstance(name, str) and name in FORMATS for name in encoders))
        local_mask = sum(FORMAT_BITS[name] for name in set(encoders))
        room=self.lobby.room
        peers=[p for p in self.lobby.roster if p["id"]!=self.lobby.me["id"]]
        members=[self.member(p["id"]) for p in peers]
        if not (room and self.lobby.session.phase=="connected" and 0<len(peers)<=7 and all(members)):
            raise TrackUnavailable("Дождитесь подключения звука у всех участников.")
        async def query(peer, member):
            record=self.lobby.known.get(peer["id"])
            if not record or record[0]!=peer:
                raise TrackUnavailable("Участник изменил карточку. Откройте вызов из проверенных контактов.")
            _,der=record
            reader,writer=await _qa_observe_await(2, self.media_stream(peer,der,room,member))
            try:
                await _qa_observe_await(4, self.write_packet(writer,{"room":room,"trackFormats":1}))
                data=await _qa_observe_await(5, asyncio.wait_for(reader.read(1),8))
                # Прежний обработчик закрывает неизвестный запрос. Предложение
                # выбранного формата всё равно требует обычного подтверждения A.
                version = 1
                if data and spatial:
                    # Старый получатель закроет поток после маски форматов.
                    try:
                        if await _qa_observe_await(6, asyncio.wait_for(reader.read(1),1)) == b"S":
                            version = 2
                            if reserve_feedback and await _qa_observe_await(7, asyncio.wait_for(reader.read(1),1))==b"R":
                                version = 3
                                if source == "screen" and await _qa_observe_await(8, asyncio.wait_for(reader.read(1),1)) == b"P":
                                    version = 4
                                    if prism and await _qa_observe_await(9, asyncio.wait_for(reader.read(1),1)) == b"Z":
                                        version = 5
                                        if await _qa_observe_await(10, asyncio.wait_for(reader.read(1),1)) == b"T":
                                            version = 6
                                            if await _qa_observe_await(11, asyncio.wait_for(reader.read(1),1)) == b"M":
                                                version = 7
                                elif source == "camera" and await _qa_observe_await(12, asyncio.wait_for(camera_reports_available(reader),1)):
                                    version = 4
                    except (asyncio.TimeoutError, ConnectionResetError):
                        pass
                return (data[0] if data else ALL_FORMATS), version
            finally:writer.close()
        jobs=[asyncio.create_task(query(p,m)) for p,m in zip(peers,members)]
        try:
            offers=await _qa_observe_await(13, asyncio.gather(*jobs))
        except ssl.SSLCertVerificationError as exc:
            raise TrackUnavailable("Не удалось подтвердить сертификат участника.") from exc
        except (OSError,asyncio.TimeoutError) as exc:
            raise TrackTransient("Не удалось согласовать режим HD с участниками.") from exc
        finally:
            for job in jobs:job.cancel()
            await _qa_observe_await(14, asyncio.gather(*jobs,return_exceptions=True))
        if (self.lobby.room!=room or peers!=[p for p in self.lobby.roster if p["id"]!=self.lobby.me["id"]]
                or not all(self.member(p["id"]) is m for p,m in zip(peers,members))):
            raise TrackUnavailable("Во время согласования изменилось соединение с участником.")
        masks,versions=zip(*offers)
        return common_format(source, maximum, [local_mask, *masks]), min(versions)

    def begin(self, source, fmt, prepare, camera_resume=None):
        check(not self.local and not self.opening and not self.resume and self.lobby.room and self.lobby.session.phase=="connected")
        check(not self.lobby.video.capture and not self.lobby.video.resume)
        pending = description({"v":VERSION,"id":secrets.token_hex(16),"source":source,"format":fmt,"codec":"vp8"})
        if camera_resume is not None:
            device, identify = camera_resume
            self.resume = CameraResume(self.lobby, pending, device, identify, prepare)
            self.resume_job = asyncio.create_task(self.watch_camera(self.resume))
        self.opening, self.error = pending, ""
        async def open_track():
            try:
                await prepare(pending)
            except (ValueError,OSError,asyncio.TimeoutError) as exc:
                if self.opening is pending:
                    # The first formats query can lose its route before capture
                    # starts. Only the opted-in camera owns a bounded retry.
                    if isinstance(exc, TrackTransient) and self.resume and self.interrupted():
                        return
                    if self.resume:
                        self.stop()
                    self.error=str(exc) if isinstance(exc,ValueError) else "Не удалось открыть дорожку. Проверьте соединение."
            finally:
                if self.opening is pending:self.opening=None
        self.job(open_track())
        return {"id":pending["id"],"format":fmt,"pending":True}

    def status(self, track_id):
        desc=self.local or self.opening
        if self.resume and track_id == self.resume.control_id and not desc:
            return {"format": self.resume.maximum, "pending": True, "reconnecting": self.reconnecting()}
        if not desc or track_id not in (desc["id"], self.control_id()):
            return {"error":self.error or "Передача остановлена."}
        status={"format":desc["format"],"pending":desc is self.opening}
        if self.resume:
            status["reconnecting"] = self.reconnecting()
        if desc["v"]>=2:
            status["modes"]=spatial_modes(desc["format"],desc["v"],desc["source"])
        return status

    def start(self, source, fmt, pending=None, version=1):
        check(self.opening is pending)
        if self.resume:
            self.authorize_camera(pending)
        check(self.local is None and self.lobby.room and self.lobby.session.phase == "connected")
        if self.lobby.video.capture or self.lobby.video.resume:
            raise TrackUnavailable("Выключите обычную камеру перед включением HD.")
        desc = description({"v": 3 if version >= 4 else version, "id": pending["id"] if pending else secrets.token_hex(16), "source": source, "format": fmt, "codec": "altnet-prism-1" if version >= 5 else "vp8"})
        targets = [(p, self.member(p["id"])) for p in self.lobby.roster if p["id"] != self.lobby.me["id"]]
        check(0 < len(targets) <= 7 and all(m and self.lobby.known[p["id"]][0] == p for p,m in targets))
        self.opening=None
        self.prism_zstd = version >= 6
        self.prism_tiles = version >= 7
        # Возраст наблюдений начинается заново; время обрыва не ускоряет рост.
        self.quality = Quality(self.resume.level if self.resume else 0)
        self.device_samples.clear()
        self.device_until = 0.
        self.local, self.room, self.last_stamp, self.error = desc, self.lobby.room, -1, ""
        if self.resume:
            self.resume.members = {p["id"]: member for p, member in targets}
            self.resume.awaiting = set(self.resume.members) if self.resume.deadline else set()
        for peer, member in targets:
            queue = Pictures(screen=source == "screen" and version >= 3,
                             live_camera=source == "camera" and version >= 3)
            self.targets[peer["id"]] = queue
            self.job(self.send(peer, member, desc, queue, playout_events=version >= 4))
        return desc["id"]

    def _camera_context(self, desc, direction):
        try:
            camera = getattr(getattr(self.lobby.voice, "_AUDIO_TRACE", None), "camera", None)
            if camera is not None and desc and desc["source"] == "camera":
                return camera, camera.stream(desc["id"], direction)
        except Exception:
            pass
        return None, 0
    async def send(self, peer, member, desc, queue, playout_events=False):
        writer = None
        who = peer["id"]
        voice_token = object()
        active = lambda: self.local is desc and self.member(who) is member and self.lobby.room == self.room
        qa_camera, qa_epoch = self._camera_context(desc, 1)
        try:
            await queue.ready.wait()
            if not active():
                return
            reader, writer = await self.media_stream(peer, self.lobby.known[who][1], self.room, member)
            if not active():
                return
            offered = time.monotonic()
            track_field = "trackPlayout" if playout_events else "track"
            await self.write_packet(writer, {"room": self.room, track_field: desc})
            if await asyncio.wait_for(reader.readexactly(1), 8) != b"A":
                raise ValueError("unsupported")
            handshake_rtt = time.monotonic()-offered
            if handshake_rtt >= DISTANT_RTT:
                member[1].distant_video.add(voice_token)
            budget = 16000 if handshake_rtt >= DISTANT_RTT else MAX_QUEUE
            queue.accepted = True
            if len(queue.frames)>6:
                queue.clear()
            outstanding = deque()
            screen_feedback = playout_events and desc["source"] == "screen"
            receiver_audio = PeerPlayout(early_feedback=screen_feedback)
            notice_before_ack = resume_before_frame = None
            slow_until = 0.
            latest_rtt = oldest_rtt = handshake_rtt
            pace = pace_until = 0.
            credit = asyncio.Event()
            credit.set()

            async def feedback():
                nonlocal latest_rtt, oldest_rtt, pace, pace_until, budget, slow_until
                nonlocal notice_before_ack, resume_before_frame
                notice_times = deque()
                delivered = confirmed = 0
                last_rtt = handshake_rtt
                window_time = window_stamp = None
                while active():
                    ack = await reader.readexactly(1)
                    now = time.monotonic()
                    if playout_events and ack in (b"L", b"H"):
                        while notice_times and now - notice_times[0] >= 1:
                            notice_times.popleft()
                        check(len(notice_times) < 16)
                        notice_times.append(now)
                        recovered = ack == b"H" and receiver_audio.low
                        reserve = 160 if ack == b"H" else 60
                        receiver_audio.update(reserve, now)
                        queue.report_playout(reserve, now)
                        self.stages["noticeHigh" if ack == b"H" else "noticeLow"] += 1
                        if recovered:
                            self.stages["resumeByNotice"] += 1
                            notice_before_ack = resume_before_frame = now
                        elif ack == b"L":
                            notice_before_ack = resume_before_frame = None
                        # Сигнал о речи не подтверждает доставку ни одного изображения.
                        credit.set()
                        continue
                    check(outstanding)
                    request_key,reserve=read_ack(ack,desc["v"])
                    if playout_events:
                        if notice_before_ack is not None:
                            self.stages["noticeLeadMs"] += round(1000*(now-notice_before_ack))
                            self.stages["noticeLeadSamples"] += 1
                            notice_before_ack = None
                        if reserve is None or reserve <= 60:
                            resume_before_frame = None
                        elif reserve >= 160 and receiver_audio.low:
                            self.stages["resumeByAck"] += 1
                    size, sent, stamp = outstanding.popleft()
                    delivered += size
                    confirmed += 1
                    now = time.monotonic()
                    rtt = latest_rtt = now - sent
                    receiver_audio.update(reserve,now,picture_size=size)
                    if qa_camera:
                        qa_camera.point("ackReceived", qa_epoch, stamp, size, -1 if reserve is None else reserve, int(request_key), len(outstanding), round(rtt*1_000_000))
                    if queue.screen:
                        queue.report_playout(reserve,now)
                    if reserve is not None:
                        self.stages["reserveSamples"]+=1
                        self.stages["reserveTotalMs"]+=reserve
                        self.stages["reserveLow"]+=int(reserve<=60)
                        self.stages["reserveHealthy"]+=int(reserve>=160)
                    if rtt >= DISTANT_RTT:
                        member[1].distant_video.add(voice_token)
                    self.stages["acked"] += 1
                    self.stages["roundTripMs"] += round(1000*rtt)
                    if not request_key:
                        queue.acked_until = now + 3.
                        self.confirm_frame(who, member, desc)
                    oldest_rtt = min(oldest_rtt, rtt)
                    # По Tor RTT меняется даже на свободном канале. Сравниваем
                    # продвижение подтверждённого видео с прошедшим временем.
                    if window_time is None:
                        window_time, window_stamp = now, stamp
                        delivered = confirmed = 0
                    elif now-window_time >= 2:
                        elapsed = now-window_time
                        media_seconds = (stamp-window_stamp)/1000
                        queued_bytes = sum(item[0] for item in outstanding)
                        pace = pacing_rate(delivered, elapsed, media_seconds, rtt, oldest_rtt,
                                           len(outstanding), queued_bytes)
                        if desc["v"]>=2:
                            fps=spatial_modes(desc["format"],desc["v"],desc["source"])[self.quality.level][2]
                            # Рост задержки одновременно с потерей темпа доставки
                            # виден раньше следующего отчёта о запасе речи.
                            if desc["v"] == 3 and (pace or (queued_bytes >= 4000 and rtt > 1.15*last_rtt+.12 and confirmed < .9*fps*elapsed)):
                                slow_until = now + 3.
                            healthy=(confirmed>=.78*fps*elapsed and media_seconds>=.85*elapsed
                                     and rtt<=last_rtt*1.25+.15 and queued_bytes<=24000
                                     and not receiver_audio.pressure(member[1],now))
                            queue.delivery_window(now,healthy)
                            last_rtt=rtt
                        budget = flight_limit(budget, rtt, oldest_rtt, delivered, elapsed)
                        pace_until = now + min(2., elapsed)
                        delivered = confirmed = 0
                        if (media_seconds < .65*elapsed and queued_bytes >= 24000
                                and rtt > oldest_rtt+.4 and len(outstanding) >= 3):
                            queue.pressure_reason = "delivery"
                            queue.pressure_until = now+1.
                        window_time, window_stamp = now, stamp
                    if request_key:
                        queue.delivery_window(now,False)
                        queue.pressure_reason = "receiver"
                        queue.pressure_until = now+.6
                        queue.clear()
                        queue.dropped = True
                    credit.set()

            async def publish():
                nonlocal resume_before_frame
                next_write = 0.
                next_picture = 0.
                previous_stamp = None
                while active():
                    await queue.ready.wait()
                    if not queue.frames:
                        continue
                    # Ограничиваем окно и по количеству кадров, и по байтам.
                    # Несколько кадров могут лететь без ожидания полного RTT.
                    pending_bytes = sum(item[0] for item in outstanding)
                    # При маленьких кадрах дальний маршрут вмещает больше
                    # кадров за один оборот. Байтовое окно продолжает беречь речь.
                    now = time.monotonic()
                    size = len(queue.frames[0][1])
                    fps = spatial_modes(desc["format"],desc["v"],desc["source"])[self.quality.level][2]
                    voice_late = receiver_audio.pressure(member[1],now) or now < slow_until
                    healthy = receiver_audio.ms is not None and now <= receiver_audio.until and receiver_audio.ms >= 160
                    voice_queue_ready = member[2] is None or member[2].qsize() < 3
                    camera_reserve = receiver_audio.ms if desc["source"] == "camera" and healthy and voice_queue_ready else 0
                    frame_limit, byte_limit, small = picture_window(
                        desc["v"], size, pending_bytes, budget, latest_rtt, fps, healthy, voice_late, camera_reserve)
                    baseline_frames, baseline_bytes = frame_limit, byte_limit
                    if screen_feedback and not voice_late and voice_queue_ready:
                        frame_limit, byte_limit = receiver_audio.screen_window(
                            frame_limit, byte_limit, size, pending_bytes, latest_rtt, fps, now)
                    old_frames, old_bytes = frame_limit, byte_limit
                    frame_limit, byte_limit = receiver_audio.video_window(frame_limit, byte_limit, now)
                    byte_blocked = outstanding and pending_bytes+size > byte_limit
                    if len(outstanding) >= frame_limit or byte_blocked:
                        if not small or voice_late or len(queue.frames)>=4:
                            if desc["v"] == 3:
                                queue.waiting_for_credit = True
                            else:
                                queue.pressure_reason = "credit"
                                queue.pressure_until = time.monotonic()+.6
                        waiting_for_voice = len(outstanding) < old_frames and pending_bytes+size <= old_bytes
                        if qa_camera:
                            qa_camera.point("creditBegin", qa_epoch, queue.frames[0][0], size, pending_bytes, len(outstanding), int(waiting_for_voice), int(bool(byte_blocked)), -1 if receiver_audio.ms is None else receiver_audio.ms)
                            qa_camera.point("windowState", qa_epoch, queue.frames[0][0], size, int(healthy), int(voice_late), int(voice_queue_ready), frame_limit, byte_limit)
                        credit.clear()
                        began = time.monotonic()
                        settle = receiver_audio.settle_until - began
                        wake_on_recovery = not receiver_audio.low and waiting_for_voice and 0 < settle < 18
                        try:
                            await asyncio.wait_for(credit.wait(), settle if wake_on_recovery else 18)
                        except asyncio.TimeoutError:
                            if not wake_on_recovery:
                                raise
                            # Просроченный отчёт о речи не даёт нового разрешения:
                            # после задержки таймера ждём ACK в прежнем общем сроке.
                            if time.monotonic() > receiver_audio.until:
                                remaining = began + 18 - time.monotonic()
                                if remaining <= 0:
                                    raise
                                await asyncio.wait_for(credit.wait(), remaining)
                        finally:
                            queue.waiting_for_credit = False
                        waited_ms = round(1000*(time.monotonic()-began))
                        if qa_camera:
                            qa_camera.point("creditEnd", qa_epoch, -1, 0, round((time.monotonic()-began)*1_000_000))
                        self.stages["creditMs"] += waited_ms
                        if waiting_for_voice:
                            self.stages["voiceWindowMs"] += waited_ms
                        self.stages["byteWaitMs" if byte_blocked else "frameWaitMs"] += waited_ms
                        continue
                    beyond_frames = len(outstanding) >= baseline_frames
                    beyond_bytes = bool(outstanding) and pending_bytes + size > baseline_bytes
                    expanded = beyond_frames or beyond_bytes
                    stamp, data = queue.frames[0]
                    if ((small or expanded) and voice_token in member[1].distant_video
                            and latest_rtt >= DISTANT_RTT and previous_stamp is not None):
                        # Единичная долгая обработка кадра не замедляет весь дальнейший
                        # звонок после восстановления короткого времени подтверждения.
                        # После пачки подтверждений не выталкиваем накопленное видео
                        # разом перед речью. При задержке звука оставляем больший интервал.
                        interval=min(.10,max(0.,(stamp-previous_stamp)/1000))
                        delay=next_picture+interval*(1.6 if voice_late else .80)-time.monotonic()
                        if delay>0:
                            before = time.monotonic()
                            if qa_camera:
                                qa_camera.point("picturePaceBegin", qa_epoch, stamp, len(data), round(delay*1_000_000))
                            await asyncio.sleep(delay)
                            if qa_camera:
                                qa_camera.point("picturePaceEnd", qa_epoch, stamp, len(data))
                            self.stages["picturePaceMs"] += round(1000*(time.monotonic()-before))
                            # И у камеры, и у экрана за время паузы могут измениться
                            # голосовой лимит и опорная цепочка. Проверяем их заново,
                            # не удерживая уже удалённую из очереди старую дельту.
                            continue
                    if not active():return
                    stamp, data = queue.pop()
                    previous_stamp=stamp
                    next_picture=time.monotonic()
                    flight = [len(data), next_picture, stamp]
                    outstanding.append(flight)
                    admitted_depth = len(outstanding)
                    header=HEADER.pack(stamp, len(data))
                    if qa_camera:
                        qa_drain_total = qa_drain_max = qa_chunks = 0
                        qa_camera.point("frameAdmitted", qa_epoch, stamp, len(data), pending_bytes, admitted_depth, self.quality.level)
                    waited = 0.
                    at = 0
                    while at < len(data):
                        now = time.monotonic()
                        paced = pace > 0 and now < pace_until
                        if paced and next_write > now:
                            if qa_camera:
                                qa_camera.point("chunkPaceBegin", qa_epoch, stamp, len(data), at)
                            await asyncio.sleep(next_write-now)
                            if qa_camera:
                                qa_camera.point("chunkPaceEnd", qa_epoch, stamp, len(data), at)
                            self.stages["pacedMs"] += round(1000*(time.monotonic()-now))
                        while active() and member[2] is not None and member[2].qsize() >= 3:
                            before = time.monotonic()
                            if qa_camera:
                                qa_camera.point("voiceWaitBegin", qa_epoch, stamp, len(data), at)
                            await asyncio.sleep(.01)
                            if qa_camera:
                                qa_camera.point("voiceWaitEnd", qa_epoch, stamp, len(data), at)
                            waited += time.monotonic()-before
                            self.stages["voiceWaitMs"] += round(1000*(time.monotonic()-before))
                            if waited >= .15:
                                queue.pressure_reason = "voice"
                                queue.pressure_until = time.monotonic()+.6
                        if not active():
                            return
                        chunk = data[at:at+(1024 if paced else 4096)]
                        at += len(chunk)
                        now = time.monotonic()
                        if at == len(data):
                            flight[1] = now
                        next_write = now + len(chunk)/pace if paced and pace > 0 else now
                        # Для маленьких кадров заголовок и данные идут одной записью TLS.
                        if qa_camera and header:
                            qa_camera.point("firstWrite", qa_epoch, stamp, len(data))
                        writer.write(header+chunk if header else chunk)
                        header=b""
                        if qa_camera:
                            qa_drain_begin = time.monotonic_ns()
                        await asyncio.wait_for(writer.drain(), 12)
                        if qa_camera:
                            qa_elapsed = time.monotonic_ns() - qa_drain_begin
                            qa_drain_total += qa_elapsed
                            qa_drain_max = max(qa_drain_max, qa_elapsed)
                            qa_chunks += 1
                    if qa_camera:
                        qa_camera.point("frameDrainEnd", qa_epoch, stamp, len(data), qa_drain_total//1000, qa_drain_max//1000, qa_chunks)
                    if resume_before_frame is not None and next_picture >= resume_before_frame:
                        self.stages["resumeFrameMs"] += round(1000*(time.monotonic()-resume_before_frame))
                        self.stages["resumeFrameSamples"] += 1
                        resume_before_frame = None
                    self.stages["sent"] += 1
                    if desc["codec"] == "altnet-prism-1":
                        if data[3] == (128 | PRISM["TILE_DELTA"]):
                            self.stages["tileSent"] += 1
                            self.stages["tileBytesSent"] += len(data)
                        self.stages["prismZstdSent"] += int(bool(data[3] & 128))
                        self.stages["prismExactSent" if data[3] >= 2 else "prismMotionSent"] += 1
                    self.stages["sentBytes"] += len(data)
                    if expanded:
                        self.stages["wideScreenFrames"] += 1
                        self.stages["wideByCount"] += int(beyond_frames)
                        self.stages["wideByBytes"] += int(beyond_bytes)
                        self.stages["wideDepthSum"] += admitted_depth
                        self.stages["wideBytesSum"] += pending_bytes + len(data)
                        self.stages["wideOver36"] += int(admitted_depth > 36)
                        self.stages["wideOver24k"] += int(pending_bytes + len(data) > 24000)

            tasks = [asyncio.create_task(feedback()), asyncio.create_task(publish())]
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError):
            if active():
                if not self.interrupted():
                    self.error = "Дорожка остановлена. Проверьте связь и поддержку HD у всех участников."
        except ValueError:
            if active():
                self.stop()
                self.error = "Дорожка остановлена. Проверьте связь и поддержку HD у всех участников."
        finally:
            member[1].distant_video.discard(voice_token)
            if writer:
                writer.close()

    def put(self, stamp, data):
        consent = self.resume
        if consent:
            now = time.monotonic()
            # Камера могла измениться между запуском процесса и первым кадром.
            # Проверка перед очередями не отдаёт такое изображение даже на250мс.
            if (not self.local or self.local["source"] != "camera" or not consent.valid(self.lobby)
                    or now-self.last_poll > 4 or (consent.deadline and now >= consent.deadline)):
                self.stop()
                self.error = "Камера или согласие изменились. Включите передачу вручную."
                raise TrackUnavailable(self.error)
            if any(self.member(who) is not member for who, member in consent.members.items()):
                self.interrupted()
                raise TrackTransient("Ожидаем прежних участников без передачи изображения.")
        check(self.local is not None)
        check(type(stamp) is int and self.last_stamp < stamp <= 0xffffffff)
        key = track_key(data, self.local)
        self.last_stamp = stamp
        self.stages["encoded"] += 1
        qa_camera, qa_epoch = self._camera_context(self.local, 1)
        if qa_camera:
            qa_camera.point("queuePut", qa_epoch, stamp, len(data), int(key), self.quality.level, len(self.targets))
        for queue in self.targets.values():
            replaced = queue.put(stamp, data, key)
            if replaced:
                counter = "staleCameraFrames" if queue.live_camera else "staleScreenFrames"
                self.stages[counter] += replaced

    def adapt(self, device_busy=False):
        now = time.monotonic()
        if self.device_samples and now - self.device_samples[-1][0] > 2:
            self.device_samples.clear()
            self.device_until = 0.
        self.device_samples.append((now, bool(device_busy)))
        while len(self.device_samples) > 3 and now - self.device_samples[0][0] > .5:
            self.device_samples.popleft()
        count = len(self.device_samples)
        span = now - self.device_samples[0][0]
        # Редкие задержки опорного кадра не означают устойчивую перегрузку.
        # Проверяем долю медленных кадров за полсекунды, включая быстрые.
        # При медленном захвате сохраняем три последних образца для реакции
        # на устройство, которое успевает обработать лишь 1–2 кадра/с.
        if count >= 3 and span >= .15 and sum(slow for _, slow in self.device_samples) * 2 >= count:
            interval = span / (count - 1)
            self.device_until = now + min(.6, max(.1, 2 * interval))
        live = self.local is not None and self.local["v"] == 3
        pending = ""
        for queue in self.targets.values():
            backlog = queue.accepted and len(queue.frames) >= 5
            if queue.accepted and (queue.dropped or (backlog and not live)):
                if queue.dropped:
                    queue.delivery_window(now, False)
                if now >= queue.pressure_until or queue.pressure_reason in ("queue","credit"):
                    queue.pressure_reason = "queue"
                    queue.pressure_until = now + .6
            queue.dropped = False
            if backlog or queue.waiting_for_credit:
                pending = "queue" if backlog else "credit"
        # Таймер Quality сам проверяет длительность перегрузки. Опустевшая
        # очередь v3 больше не удерживает сигнал ещё 600 мс после одного всплеска.
        reason = "device" if now < self.device_until else next(
            (q.pressure_reason for q in self.targets.values() if now < q.pressure_until), pending)
        previous = self.quality.level
        recovered = (self.local is not None and self.local["v"]>=2 and previous>=3
                     and now>=self.device_until and bool(self.targets)
                     and all(q.ready_to_probe(now) and not q.waiting_for_credit and len(q.frames)<5
                             and (now>=q.pressure_until or q.pressure_reason in ("credit","queue"))
                             for q in self.targets.values()))
        recoverable = (not (self.resume and self.resume.resumed_quality)
                       or (not self.resume.awaiting and bool(self.targets)
                           and all(now <= q.acked_until for q in self.targets.values())))
        level = self.quality.observe(bool(reason), now, recovered, recoverable)
        if level > previous:
            # Пропускаем уже устаревшие дельты. Новая ступень начинается с опорного кадра.
            for queue in self.targets.values():
                if queue.accepted and len(queue.frames)>2:
                    queue.clear()
        if level != previous:
            self.lobby.voice.media_diagnostic(event=f"trackQ.{level}.{('probe' if recovered else 'recover') if level<previous else reason}")
        return level

    def push(self, arg):
        check(self.local and arg.get("id") == self.local["id"] and self.room == self.lobby.room)
        frames = arg.get("frames")
        check(isinstance(frames, list) and 1 <= len(frames) <= 6)
        for frame in frames:
            stamp, encoded = frame["ms"], frame["data"]
            check(isinstance(encoded, str) and len(encoded) <= (MAX_FRAME+2)//3*4)
            data = base64.b64decode(encoded, validate=True)
            self.put(stamp, data)
        level = self.adapt(arg.get("busy") is True)
        return {"needKey": any(q.need_key for q in self.targets.values()), "congested": level > 0, "level": level}

    async def receive(self, who, room, desc, reader, writer, playout_events=False):
        desc = description(desc)
        check(not playout_events or desc["v"] == 3)
        if desc["codec"] == "altnet-prism-1" and not (playout_events and self.prism):
            return
        member = self.member(who)
        if (not member or self.lobby.room != room or self.room != room or who in self.incoming or
                (desc["v"]==3 and not self.reserve_feedback) or (desc["v"]>=2 and not self.spatial) or desc["format"] not in self.formats or time.monotonic()-self.last_poll > 4):
            return
        queue = Pictures()
        self.incoming[who] = (desc, queue, writer)
        qa_camera, qa_epoch = self._camera_context(desc, 2)
        last = -1
        voice_token = object()
        # Даже авторизованный контакт ограничен по частоте и размеру данных.
        width, height, fps = FORMATS[desc["format"]]
        byte_rate = width * height * fps * .12 / 8
        byte_tokens = MAX_QUEUE
        tokens, updated = float(fps), time.monotonic()
        reported_low = False
        monitor = None

        def transition(reserve):
            nonlocal reported_low
            if reserve is None:
                reported_low = False
            elif reserve <= 60 and not reported_low:
                reported_low = True
                return b"L"
            elif reserve >= 160 and reported_low:
                reported_low = False
                return b"H"
            return None

        async def watch_playout():
            try:
                while self.member(who) is member and self.lobby.room == room and self.incoming.get(who, (None,))[0] is desc:
                    await asyncio.sleep(.08)
                    if (self.incoming.get(who, (None,))[0] is not desc or self.member(who) is not member
                            or self.lobby.room != room or not self.reserve_feedback or desc["format"] not in self.formats
                            or time.monotonic() - self.last_poll > 4):
                        return
                    notice = transition(member[1].reserve_ms())
                    if notice:
                        writer.write(notice)
                        await asyncio.wait_for(writer.drain(), 5)
            except (OSError, asyncio.TimeoutError):
                writer.close()

        try:
            accepted = time.monotonic()
            writer.write(b"A")
            await writer.drain()
            if playout_events:
                monitor = asyncio.create_task(watch_playout())
            while self.member(who) is member and self.lobby.room == room and who in self.incoming:
                stamp, size = HEADER.unpack(await asyncio.wait_for(reader.readexactly(HEADER.size), 18))
                check(last < stamp and 3 < size <= MAX_FRAME)
                now = time.monotonic()
                if qa_camera:
                    qa_camera.point("receiveHeader", qa_epoch, stamp, size)
                if last < 0 and now-accepted >= DISTANT_RTT:
                    member[1].distant_video.add(voice_token)
                check(now-self.last_poll <= 4 and desc["format"] in self.formats and (desc["v"]==1 or self.spatial)
                      and (desc["v"]!=3 or self.reserve_feedback))
                elapsed = now - updated
                tokens = min(fps, tokens + elapsed*fps)
                byte_tokens = min(MAX_QUEUE, byte_tokens + elapsed*byte_rate)
                delay = max(0., (1-tokens)/fps, (size-byte_tokens)/byte_rate)
                if delay:
                    before = time.monotonic()
                    await asyncio.sleep(delay)
                    self.stages["receiveRateHoldMs"] += round(1000*(time.monotonic()-before))
                tokens = min(fps, tokens + delay*fps) - 1
                byte_tokens = min(MAX_QUEUE, byte_tokens + delay*byte_rate) - size
                updated = time.monotonic()
                # При низком битрейте опорный кадр может загружаться дольше пяти секунд.
                # Ограничиваем паузу без данных и всю передачу по отдельности.
                async def payload():
                    data = bytearray()
                    while len(data) < size:
                        part = await asyncio.wait_for(reader.read(min(8192,size-len(data))), 10)
                        if not part:
                            raise asyncio.IncompleteReadError(bytes(data),size)
                        data.extend(part)
                    return bytes(data)
                receiving = time.monotonic()
                if qa_camera:
                    qa_camera.point("receivePayloadBegin", qa_epoch, stamp, size)
                data = await asyncio.wait_for(payload(), 30)
                transfer = time.monotonic()-receiving
                if qa_camera:
                    qa_camera.point("receivePayloadEnd", qa_epoch, stamp, size)
                self.stages["receivePayloadMs"] += round(1000*transfer)
                if transfer >= DISTANT_RTT:
                    member[1].distant_video.add(voice_token)
                check(self.member(who) is member and self.room == room and self.incoming.get(who, (None,))[0] is desc)
                key = track_key(data, desc)
                check(last >= 0 or key)
                last = stamp
                if desc["codec"] == "altnet-prism-1" and data[3] & 128:
                    sizes = {mode[:2] for mode in spatial_modes(desc["format"], desc["v"], "screen")}
                    converting = time.monotonic()
                    tiled = data[3] == (128 | PRISM["TILE_DELTA"])
                    data = await asyncio.to_thread(PRISM["panel_record"], data, sizes, MAX_FRAME)
                    self.stages["receivePrismMs"] += round(1000*(time.monotonic()-converting))
                    if self.member(who) is not member or self.room != room or self.incoming.get(who,(None,))[0] is not desc:
                        return
                    self.stages["prismZstdReceived"] += 1
                    if tiled:
                        self.stages["tileReceived"] += 1
                        self.stages["tileDenseBytes"] += len(data)
                self.stages["received"] += 1
                if desc["codec"] == "altnet-prism-1":
                    self.stages["prismExactReceived" if data[3] >= 2 else "prismMotionReceived"] += 1
                queue.put(stamp, data, key)
                if qa_camera:
                    qa_camera.point("receiveQueuePut", qa_epoch, stamp, len(data), int(key), len(queue.frames))
                # Отправитель v3 сразу сужает окно по остатку звука в подтверждении.
                # Для прежних участников задержка подтверждения остаётся сигналом перегрузки.
                reserve = member[1].reserve_ms() if desc["v"] == 3 else None
                if reserve is not None and reserve <= 60:
                    self.stages["lowReserveFrames"] += 1
                if desc["v"] >= 2 and reserve is None and member[1].audio_delayed(linger=False):
                    before = time.monotonic()
                    await asyncio.sleep(.18)
                    self.stages["receiveVoiceHoldMs"] += round(1000*(time.monotonic()-before))
                elif who in self.receiver_busy or len(queue.frames) >= 8:
                    before = time.monotonic()
                    self.stages["panelWaits"] += 1
                    if reserve is None:
                        await asyncio.sleep(.12)
                    else:
                        # Доверенная панель сама видит, когда декодер снова готов.
                        queue.panel_drained = asyncio.get_running_loop().create_future()
                        try:
                            await asyncio.wait_for(queue.panel_drained, .12)
                            self.stages["panelEarlyAcks"] += 1
                        except asyncio.TimeoutError:
                            pass
                        finally:
                            queue.panel_drained = None
                    self.stages["receivePanelHoldMs"] += round(1000*(time.monotonic()-before))
                if (self.member(who) is not member or self.lobby.room != room
                        or self.incoming.get(who,(None,))[0] is not desc or desc["format"] not in self.formats):
                    return
                reserve = member[1].reserve_ms() if desc["v"]==3 else None
                if playout_events:
                    transition(reserve)
                if qa_camera:
                    qa_camera.point("ackWrite", qa_epoch, stamp, size, -1 if reserve is None else reserve, int(queue.need_key))
                writer.write(track_ack(queue.need_key, reserve))
                await writer.drain()
        finally:
            if monitor is not None:
                monitor.cancel()
                await asyncio.gather(monitor, return_exceptions=True)
            member[1].distant_video.discard(voice_token)
            if self.incoming.get(who, (None,))[0] is desc:
                self.incoming.pop(who)

    def snapshot(self, formats, busy=None, spatial=False, reserve_feedback=False, prism=False):
        # Поздний Poll не оживляет истёкшее согласие после закрытия панели.
        if self.resume and time.monotonic()-self.last_poll > 4:
            self.stop()
            self.error = "Восстановление камеры отменено: панель звонка была недоступна."
        if busy is None:
            busy = []
        check(isinstance(busy,list) and len(busy)<=7 and all(isinstance(who,str) for who in busy))
        self.receiver_busy = self.incoming.keys() & set(busy)
        check(isinstance(formats, list) and len(formats) <= len(FORMATS) and all(isinstance(f, str) and f in FORMATS for f in formats))
        self.spatial = spatial is True
        self.reserve_feedback = self.spatial and reserve_feedback is True
        self.prism = self.reserve_feedback and prism is True
        self.formats, self.last_poll, self.room = set(formats), time.monotonic(), self.lobby.room
        if self.resume and not formats:
            self.stop()
            self.error = "Восстановление камеры отменено при скрытии панели."
        available = list(self.incoming.items())
        frames = {}
        budget = MAX_SNAPSHOT
        if available:
            start = self.cursor % len(available)
            self.cursor += 1
            for who,(desc,queue,_) in available[start:]+available[:start]:
                batch = []
                while queue.frames and len(queue.frames[0][1]) <= budget and len(batch) < 8:
                    stamp, data = queue.pop()
                    budget -= len(data)
                    batch.append({"ms": stamp, "data": base64.b64encode(data).decode("ascii")})
                    qa_camera, qa_epoch = self._camera_context(desc, 2)
                    if qa_camera:
                        qa_camera.point("panelExtract", qa_epoch, stamp, len(data), len(batch), len(queue.frames))
                waiter = queue.panel_drained
                if (waiter is not None and not waiter.done() and who not in self.receiver_busy
                        and len(queue.frames) <= 4 and desc["format"] in self.formats):
                    waiter.set_result(None)
                self.stages["panel"] += len(batch)
                frames[who] = {"track": desc, "frames": batch}
        desc = self.local or self.opening
        return {"local": desc, "controlId": self.control_id(), "reconnecting": self.reconnecting(),
                "pending": self.opening is not None, "level": self.quality.level, "tracks": frames, "error": self.error,
                "modes": spatial_modes(desc["format"], desc["v"], desc["source"]) if desc and desc["v"] >= 2 else None}



# BEGIN QA STARTUP OBSERVER
"""QA-only numeric startup spans; embedded into a private air_tracks copy."""
import asyncio as _qa_asyncio
import contextvars as _qa_contextvars
import os as _qa_os
import time as _qa_time
import runpy as _qa_runpy
from pathlib import Path as _qa_Path

_qa_parent = _qa_contextvars.ContextVar('altnet_qa_startup_span', default=0)
_qa_probe = None
_qa_stage_names = {1:'agreed-mode',2:'query-media-stream',3:'media-stream',4:'query-write-format',
    5:'query-read-mask',6:'query-read-spatial',7:'query-read-reserve',8:'query-read-playout',
    9:'query-read-prism',10:'query-read-zstd',11:'query-read-tiles',12:'query-camera-capability',
    13:'query-gather',14:'query-cleanup',15:'signal-stream-from-media',16:'signal-stream',
    17:'signal-tcp-connect',18:'signal-tls-connect',19:'receive-packet',20:'format-reply-drain',
    21:'socket-bind-enter',22:'socket-bind-exit',23:'format-reply-mask',24:'server-receive'}
_qa_error_names = {0:'none',1:'timeout',2:'connection-reset',3:'connection-refused',4:'ssl',
    5:'certificate',6:'os-error',7:'cancelled',8:'incomplete-read',9:'value-error',10:'other'}

def _qa_error_code(error):
    if error is None:return 0,0
    name=type(error).__name__
    code={'TimeoutError':1,'ConnectionResetError':2,'ConnectionRefusedError':3,'SSLError':4,
          'SSLCertVerificationError':5,'CancelledError':7,'IncompleteReadError':8}.get(name)
    if code is None:code=6 if isinstance(error,OSError) else 9 if isinstance(error,ValueError) else 10
    number=getattr(error,'errno',0)
    return code,number if type(number) is int and 0<=number<=4095 else 0

class _QaStartupProbe:
    LIMIT=2048
    DURATION=900_000_000_000
    def __init__(self):
        self.origin=_qa_time.monotonic_ns();self.epoch=_qa_time.time_ns()
        self.rows=[];self.next_id=0;self.dropped=0;self.expired=0;self.errors=0
        self.cost_ns=0;self.max_cost_ns=0;self.early_audio_trace=False
    def point(self,stage,span,parent,kind,elapsed=0,error=None,result=None):
        began=_qa_time.monotonic_ns()
        try:
            if began-self.origin>self.DURATION:self.expired+=1;return
            if len(self.rows)>=self.LIMIT:self.dropped+=1;return
            code,number=_qa_error_code(error);cause,cause_errno=_qa_error_code(getattr(error,'__cause__',None))
            value=-1
            if type(result) is bytes and len(result)==1:value=result[0]
            elif type(result) is bool:value=int(result)
            elif type(result) is int and 0<=result<=255:value=result
            elif (stage==1 and type(result) is tuple and len(result)==2
                    and result[0] in ('720p30','720p60','1080p30','1080p60')
                    and type(result[1]) is int and 1<=result[1]<=7):value=result[1]
            row=[began-self.origin,span,parent,stage,kind,elapsed,code,number,cause,cause_errno,value]
            if stage not in _qa_stage_names or kind not in (0,1,2,3) or any(type(v) is not int for v in row):
                raise ValueError('Invalid numeric startup row')
            self.rows.append(row)
        except Exception:self.errors+=1
        finally:
            cost=_qa_time.monotonic_ns()-began;self.cost_ns+=cost;self.max_cost_ns=max(self.max_cost_ns,cost)
    def report(self):
        return {'schema':'altnet-camera-startup-v1','originNs':self.origin,'epochNs':self.epoch,
            'columns':11,'limit':self.LIMIT,'durationLimitNs':self.DURATION,'stages':_qa_stage_names,
            'errorCodes':_qa_error_names,'rows':[list(r) for r in self.rows],'dropped':self.dropped,
            'expired':self.expired,'errors':self.errors,'hookTotalNs':self.cost_ns,'hookMaxNs':self.max_cost_ns,
            'earlyAudioTraceInitialized':self.early_audio_trace,'rawOrIdentifyingContent':False}

async def _qa_observe_await(stage,awaitable):
    probe=_qa_probe
    if probe is None:return await awaitable
    probe.next_id+=1;span=probe.next_id;parent=_qa_parent.get();token=_qa_parent.set(span)
    began=_qa_time.monotonic_ns();probe.point(stage,span,parent,0)
    try:
        result=await awaitable
    except BaseException as error:
        probe.point(stage,span,parent,2,_qa_time.monotonic_ns()-began,error=error)
        raise
    else:
        probe.point(stage,span,parent,1,_qa_time.monotonic_ns()-began,result=result)
        return result
    finally:_qa_parent.reset(token)

def _qa_wrap(stage,function):
    async def observed(*args,**kwargs):
        return await _qa_observe_await(stage,function(*args,**kwargs))
    return observed

def _qa_point(stage,value=None):
    if _qa_probe is not None:_qa_probe.point(stage,0,_qa_parent.get(),3,result=value)

def _qa_startup_init(voice):
    global _qa_probe
    if _qa_os.environ.get('ALTNET_AIR_STARTUP_TRACE')!='1':return
    if _qa_probe is not None:return
    if _qa_os.environ.get('ALTNET_AIR_TRACE')!='1':raise RuntimeError('Startup QA requires owned audio trace')
    # Только числовой RAM-журнал: служебный airEndpoint может закрыться до звонка.
    _qa_probe=_QaStartupProbe()


def _qa_startup_arm(voice):
    if _qa_probe is None or _qa_probe.early_audio_trace:return
    # Синхронно перед первым Session.join: ещё нет read_audio_packet/Pulse tasks.
    # Уже записанные signalling rows сохраняют исходный отдельный RAM clock.
    if voice._AUDIO_TRACE is None:
        voice._AUDIO_TRACE=_qa_runpy.run_path(str(_qa_Path(__file__).with_name('air_audio_trace.py')))['get_trace']('transport')
    trace=voice._AUDIO_TRACE
    if trace is None:raise RuntimeError('Owned startup trace initialization failed')
    probe=_qa_probe
    original=trace._write
    def write(name,value):
        if value.get('schema')=='altnet-audio-trace-v1' and value.get('role')=='transport':
            value={**value,'startupProbe':probe.report()}
        return original(name,value)
    trace._write=write
    probe.early_audio_trace=True

Tracks.agreed_mode = _qa_wrap(1, Tracks.agreed_mode)
Tracks.media_stream = _qa_wrap(3, Tracks.media_stream)
# END QA STARTUP OBSERVER
