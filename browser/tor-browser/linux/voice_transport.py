#!/usr/bin/env python3
"""Native stdin/stdout endpoint for one configured, mutually authenticated voice peer."""
import asyncio
import array
from collections import deque
import base64
import ctypes as C
import errno
import hashlib
import hmac
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import secrets
import signal
import socket
import ssl
import stat
import struct
import subprocess
import sys
import time

_AUDIO_TRACE = None

CONFIG = Path("/etc/altnet-browser/voice.json")
NODES = ipaddress.IPv6Network("200::/8")
RATE, SAMPLES, MAX_PACKET = 48000, 960, 1275
# Reuse the distant-video jitter buffer as native playout headroom.
# Voice-only calls keep the audio device's normal buffering.
VIDEO_PLAYOUT_RESERVE = .42
PLAYOUT_FEEDBACK = struct.Struct("!4sIQQQQQQ")
PLAYOUT_FEEDBACK_MAX_AGE_NS = 200_000_000
PREFACE = b"ALTNET-VOICE\x01"
FIELDS = {"interface", "source", "peer", "port", "mode", "selfName", "peerName", "cert", "key", "peerCert"}


class VoiceError(Exception):
    """Only messages from this class are safe to return to the UI."""


def trusted_file(path, private=False):
    for parent in path.parents:
        directory = parent.lstat()
        if not stat.S_ISDIR(directory.st_mode) or directory.st_uid != 0 or directory.st_mode & 0o022:
            raise VoiceError("Каталог ключей должен контролироваться администратором.")
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & (0o027 if private else 0o022):
        raise VoiceError("Проверьте владельца и права файлов голосовой связи.")


def load_route():
    trusted_file(CONFIG)
    if CONFIG.stat().st_size > 8192:
        raise VoiceError("Некорректная конфигурация голосовой связи.")
    return validate_route(json.loads(CONFIG.read_bytes()))


def validate_route(data):
    if not isinstance(data, dict) or data.keys() != FIELDS:
        raise VoiceError("Некорректная конфигурация голосовой связи.")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,15}", data["interface"]):
        raise VoiceError("Некорректный сетевой интерфейс.")
    for key in ("source", "peer"):
        value = data[key]
        if not isinstance(value, str) or "%" in value or ipaddress.IPv6Address(value) not in NODES:
            raise VoiceError("Нужен адрес узла Yggdrasil.")
        data[key] = str(ipaddress.IPv6Address(value))
    if data["source"] == data["peer"] or data["mode"] not in ("listen", "connect"):
        raise VoiceError("Некорректная пара узлов.")
    if type(data["port"]) is not int or not 1 <= data["port"] <= 65535:
        raise VoiceError("Некорректный порт.")
    for key in ("selfName", "peerName"):
        name = data[key]
        if not isinstance(name, str) or not name.strip() or len(name) > 64 or not name.isprintable():
            raise VoiceError("Некорректный позывной.")
    for key in ("cert", "key", "peerCert"):
        path = Path(data[key])
        if not path.is_absolute():
            raise VoiceError("Нужен абсолютный путь к ключам голосовой связи.")
        trusted_file(path, private=key == "key")
    return data


def credentials(route):
    server = route["mode"] == "listen"
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False  # Identity is the exact provisioned peer certificate, never a host name.
    ctx.minimum_version = ctx.maximum_version = ssl.TLSVersion.TLSv1_3
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.verify_flags |= getattr(ssl, "VERIFY_X509_PARTIAL_CHAIN", 0)
    pem = Path(route["peerCert"]).read_text(encoding="ascii").strip()
    if pem.count("-----BEGIN CERTIFICATE-----") != 1 or not pem.endswith("-----END CERTIFICATE-----"):
        raise VoiceError("Ожидался один сертификат собеседника.")
    pinned = ssl.PEM_cert_to_DER_cert(pem)
    if hmac.compare_digest(pinned, ssl.PEM_cert_to_DER_cert(Path(route["cert"]).read_text(encoding="ascii"))):
        raise VoiceError("Участникам нужны разные сертификаты.")
    ctx.load_verify_locations(cadata=pem)
    ctx.load_cert_chain(route["cert"], route["key"], password=lambda: b"")
    if server:
        ctx.num_tickets = 0
    return ctx, pinned


def bound_socket(route, listening):
    sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM, socket.IPPROTO_TCP)
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, route["interface"].encode("ascii") + b"\0")
        if listening:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((route["source"], route["port"] if listening else 0))
        sock.setblocking(False)
        return sock
    except BaseException:
        sock.close()
        raise


def voice_identity(route):
    return {key: hashlib.sha256(ssl.PEM_cert_to_DER_cert(Path(route[field]).read_text(encoding="ascii"))).hexdigest()
            for key, field in (("localCert", "cert"), ("peerCert", "peerCert"))}


def media_diagnostic(writer=None, *, event=None):
    """Owner-only local observations of recovery and authenticated media."""
    location = os.environ.get("ALTNET_AIR_DIAGNOSTICS")
    if location:
        try:
            directory = Path(location)
            info = directory.lstat()
            if stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid() and not info.st_mode & 0o077:
                name = f"{event}-{time.monotonic_ns()}" if event else str(os.fstat(writer.get_extra_info("socket").fileno()).st_ino)
                path = directory / name
                path.touch(mode=0o600, exist_ok=False)
                return path
        except OSError:
            pass
    return None


class RoomDial:
    """Бюджет TCP только для повторного соединения с принятым собеседником."""

    def __init__(self):
        self.last_connect = None

    def timeout(self, attempt, seconds_waiting):
        if self.last_connect is None or attempt % 4 == 3 or seconds_waiting >= 90:
            return 4
        return min(4, max(1.1, 3*self.last_connect + .15))


async def connect_room_peer(route, timeout, peer_return=None):
    loop = asyncio.get_running_loop()

    async def connect():
        sock = bound_socket(route, False)
        try:
            await asyncio.wait_for(loop.sock_connect(sock, (route["peer"], route["port"])), timeout)
            return sock
        except BaseException:
            sock.close()
            raise

    if peer_return is None or peer_return.is_set():
        return await connect()
    # A SYN sent while only the Tor guard was reachable may be in TCP
    # retransmission backoff. Keep it alive and allow one fresh SYN when
    # bytes arrive on the pinned mesh peer. Only one socket proceeds to TLS.
    started = loop.time()
    first = asyncio.create_task(connect())
    notice = asyncio.create_task(peer_return.wait())
    attempts = {first}
    chosen = None
    try:
        await asyncio.wait((first, notice), return_when=asyncio.FIRST_COMPLETED)
        if first.done() or loop.time() - started < .8:
            chosen = await first
        else:
            media_diagnostic(event="peerRedial")
            attempts.add(asyncio.create_task(connect()))
            pending = set(attempts)
            while pending:
                ready, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                for candidate in ready:
                    try:
                        chosen = candidate.result()
                        break
                    except (asyncio.TimeoutError, ConnectionError) as exc:
                        failure = exc
                if chosen is not None:
                    break
                if not pending:
                    raise failure
        return chosen
    finally:
        notice.cancel()
        for task in attempts:
            task.cancel()
        await asyncio.gather(notice, return_exceptions=True)
        for sock in await asyncio.gather(*attempts, return_exceptions=True):
            if not isinstance(sock, BaseException) and sock is not chosen:
                sock.close()


async def routed_stream(route, ctx, pinned, preface=PREFACE, timing=None, *, defer_preface=False, reverse_tcp=False, peer_return=None):
    loop = asyncio.get_running_loop()
    server = route["mode"] == "listen"
    # Роли TLS привязаны к участникам. При восстановлении TCP может открыть
    # первым тот участник, который уже увидел возврат маршрута.
    listening = server != reverse_tcp
    if listening:
        with bound_socket(route, True) as listener:
            listener.listen(2)
            while True:
                sock, address = await loop.sock_accept(listener)
                if address[0] == route["peer"]:
                    break
                sock.close()
    else:
        started, attempt = loop.time(), 0
        while True:
            try:
                sent = loop.time()
                budget = timing.timeout(attempt, sent-started) if timing else 4
                if reverse_tcp or (defer_preface and attempt%4==3):
                    budget=10
                sock = await connect_room_peer(route, budget, peer_return)
                elapsed = loop.time()-sent
                break
            except (ConnectionRefusedError, asyncio.TimeoutError) as exc:
                attempt += 1
                # При отказе узла сохраняем паузу. После истёкшего короткого
                # ожидания SYN можно заново отправлять по восстановленному пути.
                await asyncio.sleep(.15 if isinstance(exc, asyncio.TimeoutError) and budget < 4 else .65)
    reader,writer=await authenticate_stream(sock,route,ctx,pinned,preface,
                                            server=server,timing=timing,elapsed=None if listening else elapsed,defer_preface=defer_preface,
                                            handshake_timeout=8 if reverse_tcp or defer_preface else 4)
    if reverse_tcp and RoomChannels.selected_protocol(writer) not in RoomChannels.reverse_protocols:
        writer.transport.abort()
        raise ConnectionError("Собеседник не согласовал встречное подключение.")
    return reader,writer


async def authenticate_stream(sock,route,ctx,pinned,preface,*,server,timing=None,elapsed=None,defer_preface=False,handshake_timeout=4):
    loop=asyncio.get_running_loop()
    writer = None
    try:
        if sock.getsockname()[0] != route["source"] or sock.getpeername()[0] != route["peer"]:
            raise VoiceError("Соединение вышло за пределы настроенного маршрута.")
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        media_diagnostic(event="mediaTcp")
        if server:
            reader = asyncio.StreamReader(limit=8192)
            protocol = asyncio.StreamReaderProtocol(reader)
            transport, _ = await loop.connect_accepted_socket(lambda: protocol, sock, ssl=ctx, ssl_handshake_timeout=handshake_timeout)
            writer = asyncio.StreamWriter(transport, protocol, reader, loop)
        else:
            reader, writer = await asyncio.open_connection(sock=sock, ssl=ctx, server_hostname="", ssl_handshake_timeout=handshake_timeout, limit=8192)
        identity = writer.get_extra_info("ssl_object")
        if identity.version() != "TLSv1.3" or not hmac.compare_digest(identity.getpeercert(binary_form=True), pinned):
            raise VoiceError("Сертификат собеседника не совпадает.")
        media_diagnostic(event="mediaTls")
        # Проверяем сертификаты обеих сторон до открытия звуковых устройств.
        confirmed=RoomChannels.selected_protocol(writer) in RoomChannels.confirmed_protocols
        responder=RoomChannels.responds(server,writer)
        if RoomChannels.selected_protocol(writer)==RoomChannels.dual_protocol:
            # Редкий управляющий кадр на резерве не должен ждать повторной
            # передачи так же долго, как очередь непрерывного потока.
            try:
                sock.setsockopt(socket.IPPROTO_TCP,getattr(socket,"TCP_THIN_LINEAR_TIMEOUTS",16),1)
            except OSError:
                pass
        # В версии 3 ответ слушателя подтверждает сверку комнаты и сертификата
        # инициатора. Выбирать соединение для звука можно только после ответа.
        if not (confirmed and responder):
            writer.write(preface)
            await writer.drain()
        if confirmed or server or not defer_preface or not RoomChannels.negotiated(writer):
            if await asyncio.wait_for(reader.readexactly(len(preface)), 8 if confirmed else 4) != preface:
                raise VoiceError("Несовместимый протокол голосовой связи.")
        if confirmed and responder:
            writer.write(preface)
            await writer.drain()
        if confirmed:
            media_diagnostic(event="roomVerified")
        if timing and elapsed is not None:
            timing.last_connect = elapsed
        return reader, writer
    except BaseException:
        if writer:
            writer.transport.abort()
        sock.close()
        raise


async def read_room_commit(reader,writer):
    command=await reader.readexactly(1)
    if command==b"?":
        writer.write(b"!")
        await writer.drain()
        command=await reader.readexactly(1)
    if command!=b"C":
        raise VoiceError("Неверное подтверждение канала Эфира.")


async def candidate_ready(pair,server):
    reader,writer=pair
    try:
        if RoomChannels.negotiated(writer) and RoomChannels.responds(server,writer):
            await asyncio.wait_for(read_room_commit(reader,writer),8)
        return pair
    except BaseException:
        writer.transport.abort()
        raise


async def accept_committed_stream(route,context,pin,preface,*,recovering=False):
    """Keep listening while a slow candidate completes TLS and confirms the room."""
    loop=asyncio.get_running_loop()
    async def verified(sock):
        reader,writer=await authenticate_stream(sock,route,context,pin,preface,server=True,handshake_timeout=8 if recovering else 4)
        return await candidate_ready((reader,writer),True)

    with bound_socket(route,True) as listener:
        listener.listen(4)
        accepting=None
        jobs={}
        try:
            while True:
                if accepting is None and len(jobs)<2:
                    accepting=asyncio.create_task(loop.sock_accept(listener))
                pending=[*jobs,accepting] if accepting else list(jobs)
                done,_=await asyncio.wait(pending,return_when=asyncio.FIRST_COMPLETED)
                completed = [job for job in done if job is not accepting]
                for job in completed:
                    if job.exception() is None:
                        jobs.pop(job)
                        return job.result()
                for job in completed:
                    sock=jobs.pop(job)
                    try:
                        job.result()
                    except (OSError,asyncio.IncompleteReadError,asyncio.TimeoutError) as exc:
                        sock.close()
                        if not RoomChannels.recoverable(exc):
                            raise
                if accepting in done:
                    sock,address=accepting.result()
                    accepting=None
                    if address[0]==route["peer"]:
                        jobs[asyncio.create_task(verified(sock))]=sock
                    else:
                        sock.close()
        finally:
            if accepting:
                accepting.cancel()
                outcome,=await asyncio.gather(accepting,return_exceptions=True)
                if isinstance(outcome,tuple):
                    outcome[0].close()
            for job in jobs:
                job.cancel()
            for sock,outcome in zip(jobs.values(),await asyncio.gather(*jobs,return_exceptions=True)):
                if isinstance(outcome,tuple):
                    outcome[1].transport.abort()
                else:
                    sock.close()


async def wait_mesh_echo(route):
    """Подсказка для уже подтверждённого собеседника. Захват звука требует ответа по TLS."""
    if any(ipaddress.IPv6Address(route[key]) not in NODES for key in ("peer", "source")):
        return False
    loop = asyncio.get_running_loop()
    started = loop.time()
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM, socket.IPPROTO_ICMPV6) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, route["interface"].encode("ascii") + b"\0")
            sock.bind((route["source"], 0))
            sock.connect((route["peer"], 0))
            sock.setblocking(False)
            seq = 0
            recent = {}
            while True:
                sent = loop.time()
                period = .5 if sent - started < 90 else 5
                recent={proof:t for proof,t in recent.items() if sent-t<8}
                seq = (seq + 1) & 65535
                proof = struct.pack("!H", seq) + secrets.token_bytes(16)
                try:
                    await loop.sock_sendall(sock, b"\x80\0\0\0\0\0" + proof)
                    recent[proof]=sent
                    while (remaining:=sent+period-loop.time())>0:
                        reply = await asyncio.wait_for(loop.sock_recv(sock,128),remaining)
                        stamp=recent.get(reply[6:])
                        if reply[:2]==b"\x81\0" and stamp is not None and loop.time()-stamp<8:
                            return True
                except (OSError, asyncio.TimeoutError):
                    pass
                await asyncio.sleep(max(0,period-(loop.time()-sent)))
    except OSError:
        # В системах без непривилегированного ICMP продолжают работать TLS и уведомление пира.
        return False


class RoomChannels:
    """Один тихий запасной TLS-поток на принятого собеседника в комнате."""
    protocol = "altnet-air-standby/1"
    return_protocol = "altnet-air-return/2"
    resume_protocol = "altnet-air-resume/3"
    wake_protocol = "altnet-air-wake/4"
    dual_protocol = "altnet-air-dual/5"
    confirmed_protocols=(dual_protocol,wake_protocol,resume_protocol)
    reverse_protocols=(*confirmed_protocols,return_protocol)

    @classmethod
    def protocols(cls,server,observes_route):
        # Встречный выбор разрешают обе стороны, когда только слушатель
        # видит возврат своего транспорта. В остальных случаях выбирает клиент.
        standard=[cls.resume_protocol,cls.return_protocol,cls.protocol]
        return [cls.dual_protocol,cls.wake_protocol,*standard] if server==observes_route else standard

    @classmethod
    def responds(cls,server,writer):
        return server != (cls.selected_protocol(writer) in (cls.dual_protocol,cls.wake_protocol))

    def __init__(self, dial, server, route=None, accept_cold=None, reconnect=None, preface=None, reverse=None):
        self.reverse=reverse
        self.reverse_negotiated=False
        self.accept_cold=accept_cold
        self.reconnect=reconnect
        self.preface=preface
        self.ever_connected=False
        self.route = route
        self.retry_after = 0
        self.dial = dial
        self.server = server
        self.spare = None
        self.early_spare = None
        self.early_retry_after = 0
        self.media_ready = False
        self.late_waits_for_echo = False
        self.wake = asyncio.Event()
        self.mesh_hint = asyncio.Event()
        self.peer_return = asyncio.Event()
        self.confirmed_peer = asyncio.Event()
        self.waiting_since = None

    @staticmethod
    def recoverable(exc):
        return isinstance(exc, (ConnectionError, asyncio.IncompleteReadError, asyncio.TimeoutError)) or (
            isinstance(exc, OSError) and exc.errno in (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN,
                                                       errno.EHOSTDOWN, errno.ENODEV, errno.EADDRNOTAVAIL))

    @staticmethod
    def selected_protocol(writer):
        tls=writer.get_extra_info("ssl_object")
        return tls.selected_alpn_protocol() if tls else None

    @classmethod
    def negotiated(cls, writer):
        return cls.selected_protocol(writer) in (*cls.reverse_protocols,cls.protocol)

    @staticmethod
    async def discard(tasks):
        for task in tasks:
            task.cancel()
        for result in await asyncio.gather(*tasks, return_exceptions=True):
            if isinstance(result, tuple):
                result[1].transport.abort()

    async def close(self):
        slots = [task for task in (self.spare, self.early_spare) if task is not None]
        self.spare = self.early_spare = None
        await self.discard(slots)

    def prepare(self, writer):
        protocol = self.selected_protocol(writer)
        self.reverse_negotiated = protocol in self.reverse_protocols
        if self.negotiated(writer):
            self.spare = asyncio.create_task(self.dial())
        if protocol == self.dual_protocol and self.reverse is not None:
            self.early_spare = asyncio.create_task(self.reverse())

    @staticmethod
    def refresh_slot(task, retry_after, dial):
        if not task or not task.done() or time.monotonic() < retry_after:
            return task, retry_after
        if not task.cancelled() and task.exception() is None:
            reader, writer = task.result()
            if not reader.at_eof() and not writer.is_closing():
                return task, retry_after
            writer.transport.abort()
        return asyncio.create_task(dial()), time.monotonic() + 3

    def refresh(self):
        self.spare, self.retry_after = self.refresh_slot(self.spare, self.retry_after, self.dial)
        self.early_spare, self.early_retry_after = self.refresh_slot(self.early_spare, self.early_retry_after, self.reverse)

    @staticmethod
    async def signal_route(writer, payload, wake):
        await wake.wait()
        writer.write(payload)
        await writer.drain()

    async def propose(self, stream=None, *, trigger=None):
        warm = stream is not None
        trigger = self.wake if trigger is None else trigger
        reader, writer = stream if warm else await self.dial()
        signal = None
        keep = False
        try:
            if self.negotiated(writer):
                responder=self.responds(self.server,writer)
                if warm:
                    confirmed=self.selected_protocol(writer) in self.confirmed_protocols
                    nonce=secrets.token_bytes(16) if confirmed and not responder else None
                    payload=b"!" if responder else b"P"+nonce if confirmed else b"?"
                    dual=self.selected_protocol(writer)==self.dual_protocol
                    # На позднем резерве обе стороны сохраняют чистую очередь
                    # TCP до запроса выбирающего участника. Ранняя подсказка
                    # имеет отдельный канал и не задержит ответ на позднем.
                    if not (dual and responder and self.late_waits_for_echo and trigger is self.wake):
                        signal = asyncio.create_task(self.signal_route(writer,payload,trigger))
                    if confirmed and responder:
                        if await reader.readexactly(1)!=b"P":
                            raise VoiceError("Отсутствует запрос проверки резервного канала.")
                        proof=await reader.readexactly(16)
                        # После R поток больше не содержит необязательных подсказок.
                        if signal:
                            signal.cancel()
                            await asyncio.gather(signal,return_exceptions=True)
                            signal=None
                        writer.write(b"R"+proof+(b"\0\0" if dual else b""))
                        await writer.drain()
                    elif confirmed:
                        response=await reader.readexactly(1)
                        if response==b"!":
                            trigger.set()
                            response=await reader.readexactly(1)
                        if response!=b"R" or not hmac.compare_digest(await reader.readexactly(16),nonce):
                            raise VoiceError("Резервный канал не подтвердил текущий запрос.")
                        if dual and await reader.readexactly(2) != b"\0\0":
                            raise VoiceError("Собеседник не подтвердил готовность к звуку.")
                if responder:
                    if warm:
                        await read_room_commit(reader,writer)
                        if dual and await reader.readexactly(2) != b"\0\0":
                            raise VoiceError("Собеседник не подтвердил готовность к звуку.")
                    else:
                        await asyncio.wait_for(read_room_commit(reader,writer),8)
                elif warm and not confirmed:
                    # Эхо от mesh-узла запускает пробу. Резерв может победить
                    # только после ответа на самом TLS-соединении.
                    if await reader.readexactly(1) != b"!":
                        raise VoiceError("Неверный ответ резервного канала.")
            keep = True
            return reader, writer
        finally:
            if not keep:
                writer.transport.abort()
            if signal:
                signal.cancel()
                await asyncio.gather(signal, return_exceptions=True)

    async def acquire(self):
        # Только соединяющая сторона выбирает победителя. Слушающая принимает
        # C ровно на выбранном сокете. До A микрофон остаётся закрытым.
        def ready_slot(task):
            if task and task.done() and not task.cancelled() and task.exception() is None:
                reader, writer = task.result()
                if not reader.at_eof() and not writer.is_closing():
                    return reader, writer
            return None

        warm, early = ready_slot(self.spare), ready_slot(self.early_spare)
        unused = [task for task, stream in ((self.spare, warm), (self.early_spare, early)) if task and stream is None]
        self.spare = self.early_spare = None
        self.media_ready = False
        self.late_waits_for_echo = bool(warm and early)
        await self.discard(unused)
        self.wake.clear()
        self.mesh_hint.clear()
        self.peer_return.clear()
        self.confirmed_peer.clear()
        self.waiting_since = time.monotonic()
        async def fresh():
            while True:
                try:
                    if self.accept_cold:
                        return await self.accept_cold()
                    if self.ever_connected and self.reconnect:
                        return await candidate_ready(await self.reconnect(),self.server)
                    return await self.propose()
                except (OSError, asyncio.IncompleteReadError, asyncio.TimeoutError) as exc:
                    if not (warm or self.ever_connected) or not self.recoverable(exc):
                        raise
                    await asyncio.sleep(.35)
        candidates = {asyncio.create_task(fresh())}
        parked=None
        if warm:
            parked=asyncio.create_task(self.propose(warm))
            candidates.add(parked)
        early_task=None
        if early:
            media_diagnostic(event="dualReadyAtLoss")
            early_task=asyncio.create_task(self.propose(early,trigger=self.confirmed_peer))
            candidates.add(early_task)
        async def wake_on_echo():
            if not await wait_mesh_echo(self.route):
                # Systems without ping sockets can still test a warm TLS stream
                # when the private mesh worker receives new data.
                fallback = self.peer_return if self.late_waits_for_echo else self.mesh_hint
                await fallback.wait()
            else:
                media_diagnostic(event="meshEcho")
                self.confirmed_peer.set()
            self.wake.set()
            self.mesh_hint.set()
        hedge=self.ever_connected and not self.server and self.route is not None
        if hedge:
            async def dial_after_return():
                # An incoming packet can start a new TCP socket immediately.
                # Keep the parked stream quiet until the round trip is verified.
                await self.mesh_hint.wait()
                media_diagnostic(event="freshDial")
                return await fresh()
            candidates.add(asyncio.create_task(dial_after_return()))
        reverse_task=None
        if self.ever_connected and self.reverse_negotiated and self.reverse:
            async def reverse_candidate():
                if self.server:
                    await self.mesh_hint.wait()
                    media_diagnostic(event="reverseDial")
                while True:
                    try:
                        return await candidate_ready(await self.reverse(),self.server)
                    except (OSError,asyncio.IncompleteReadError,asyncio.TimeoutError) as exc:
                        if not self.recoverable(exc) and getattr(exc,"errno",None)!=errno.EADDRINUSE:
                            raise
                        await asyncio.sleep(.65)
            reverse_task=asyncio.create_task(reverse_candidate())
            candidates.add(reverse_task)
        probe = asyncio.create_task(wake_on_echo()) if self.route and (warm or early or hedge or reverse_task) else None
        pending = candidates.copy()
        winner = None
        writer = None
        success = False
        try:
            while pending:
                done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    try:
                        reader, writer = task.result()
                    except (OSError, asyncio.IncompleteReadError, asyncio.TimeoutError) as exc:
                        if not self.recoverable(exc):
                            raise
                        if pending or any(other is not task and other.exception() is None for other in done):
                            continue
                        raise
                    winner = task
                    break
                if winner:
                    break
            if self.negotiated(writer):
                confirmed=self.selected_protocol(writer) in self.confirmed_protocols
                responder=self.responds(self.server,writer)
                # Для уже подготовленного v5 ответ на свежий запрос и выбор
                # победителя сразу несут пустой кадр готовности этой комнаты.
                self.media_ready = (self.selected_protocol(writer)==self.dual_protocol and
                                    winner in (parked,early_task))
                if not responder or not confirmed:
                    writer.write(b"A" if responder else (b"C\0\0" if self.media_ready else b"C"))
                    await writer.drain()
                if not responder and not confirmed:
                    async def acknowledged():
                        # Соединение уже проверено по ключу. Мы отправили C только
                        # победителю. Проверяем комнату и ответ до включения звука.
                        if self.ever_connected and self.reconnect and winner is not parked:
                            if await reader.readexactly(len(self.preface)) != self.preface:
                                raise VoiceError("Собеседник подтвердил другую комнату.")
                        for _ in range(3):
                            answer = await reader.readexactly(1)
                            if answer == b"A":
                                return
                            if answer != b"!":
                                break
                        raise VoiceError("Собеседник не подтвердил канал Эфира.")
                    await asyncio.wait_for(acknowledged(), 5)
            if self.ever_connected:
                media_diagnostic(event="earlyMedia" if winner is early_task else "reverseMedia" if winner is reverse_task else "parkedMedia" if winner is parked else "forwardMedia")
            success = True
            self.ever_connected=True
            return reader, writer
        finally:
            self.waiting_since = None
            if probe:
                probe.cancel()
                await asyncio.gather(probe, return_exceptions=True)
            if writer and not success:
                writer.transport.abort()
            await self.discard(candidates - {winner})
            for stream in (warm,early):
                if stream and (not success or writer is not stream[1]):
                    stream[1].transport.abort()


class PeerHungUp(Exception):
    """Завершение анонимного вызова по защищённому каналу."""


async def read_audio_packet(reader, header_timeout=6, *, allow_hangup=False):
    if _AUDIO_TRACE is not None:
        trace_begin = time.monotonic_ns()
    header = await asyncio.wait_for(reader.readexactly(2), header_timeout)
    if _AUDIO_TRACE is not None:
        _AUDIO_TRACE.point("header", _AUDIO_TRACE.flow(reader), begin=trace_begin)
    size, = struct.unpack("!H", header)
    if allow_hangup and size == 0xffff:
        raise PeerHungUp()
    if size > MAX_PACKET:
        raise VoiceError("Превышен размер речевого кадра.")
    if _AUDIO_TRACE is not None:
        trace_begin = time.monotonic_ns()
    packet = await asyncio.wait_for(reader.readexactly(size), 4) if size else b""
    if _AUDIO_TRACE is not None:
        _AUDIO_TRACE.point("payload", _AUDIO_TRACE.flow(reader), begin=trace_begin, values=(size,))
    return packet


async def resume_audio(reader, writer):
    # Both sides can finish the room handshake before the switched path is
    # carrying media in both directions. Keep capture closed while waiting.
    # Ordinary mute frames also work with a peer that already sends speech.
    incoming = asyncio.create_task(asyncio.wait_for(read_audio_packet(reader, 10), 10))
    try:
        while True:
            writer.write(b"\x00\x00")
            await asyncio.wait_for(writer.drain(), 2)
            done, _ = await asyncio.wait((incoming,), timeout=1)
            if done:
                return incoming.result()
    finally:
        incoming.cancel()
        await asyncio.gather(incoming, return_exceptions=True)


class Opus:
    def __init__(self, *, speech_budget=False):
        lib = self.lib = C.CDLL("libopus.so.0")
        i, p, ptr = C.c_int, C.c_void_p, C.POINTER
        signatures = {
            "opus_encoder_create": (p, [i, i, i, ptr(i)]),
            "opus_decoder_create": (p, [i, i, ptr(i)]),
            "opus_encode": (i, [p, p, i, p, i]),
            "opus_decode": (i, [p, p, i, p, i, i]),
            "opus_encoder_destroy": (None, [p]),
            "opus_decoder_destroy": (None, [p]),
        }
        for name, (result, args) in signatures.items():
            fn = getattr(lib, name)
            fn.restype, fn.argtypes = result, args
        error = i()
        self.encoder = lib.opus_encoder_create(RATE, 1, 2048, C.byref(error))  # OPUS_APPLICATION_VOIP
        self.decoder = lib.opus_decoder_create(RATE, 1, C.byref(error))
        if not self.encoder or not self.decoder:
            self.close()
            raise VoiceError("Не удалось открыть речевой кодек Opus.")
        self.packet_limit = MAX_PACKET
        if speech_budget:
            # OPUS_SET_BITRATE и OPUS_SET_VBR_CONSTRAINT. Фиксируем также
            # тип указателя перед вариативными аргументами libopus на x86-64.
            ctl = lib.opus_encoder_ctl
            ctl.argtypes = [p, i]
            ctl.restype = i
            if ctl(self.encoder, 4002, i(20000)) or ctl(self.encoder, 4020, i(1)):
                self.close()
                raise VoiceError("Не удалось настроить речевой поток.")
            self.packet_limit = 64

    def strong_hint(self, enabled):
        value = 3002 if enabled else -1000  # OPUS_SIGNAL_MUSIC / OPUS_AUTO
        if getattr(self, "_strong_hint", -1000) == value:
            return
        ctl = self.lib.opus_encoder_ctl
        ctl.argtypes, ctl.restype = [C.c_void_p, C.c_int], C.c_int
        if ctl(self.encoder, 4024, C.c_int(value)):
            raise VoiceError("Не удалось настроить речевой поток.")
        self._strong_hint = value

    def encode(self, frame):
        if _AUDIO_TRACE is not None:
            trace_begin = time.monotonic_ns()
        data = C.create_string_buffer(MAX_PACKET)
        if len(frame) != SAMPLES * 2:
            raise VoiceError("Неполный аудиокадр.")
        n = self.lib.opus_encode(self.encoder, frame, SAMPLES, data, self.packet_limit)
        if n <= 0:
            raise VoiceError("Не удалось закодировать звук.")
        if _AUDIO_TRACE is not None:
            _AUDIO_TRACE.point("encode", _AUDIO_TRACE.flow(self), begin=trace_begin, values=(n,))
        return data.raw[:n]

    def decode(self, packet):
        if _AUDIO_TRACE is not None:
            trace_begin = time.monotonic_ns()
        data = C.create_string_buffer(SAMPLES * 2)
        if not 0 < len(packet) <= MAX_PACKET or self.lib.opus_decode(self.decoder, packet, len(packet), data, SAMPLES, 0) != SAMPLES:
            raise VoiceError("Некорректный речевой кадр.")
        if _AUDIO_TRACE is not None:
            _AUDIO_TRACE.point("decode", _AUDIO_TRACE.flow(self), begin=trace_begin, values=(len(packet),))
        return data.raw

    def close(self):
        if self.encoder:
            self.lib.opus_encoder_destroy(self.encoder)
            self.encoder = None
        if self.decoder:
            self.lib.opus_decoder_destroy(self.decoder)
            self.decoder = None


class PlayerFeedback:
    """One fixed, bounded observation from the owned native player's stdout."""
    def __init__(self):
        self.buffer = bytearray()
        self.sample = None
        self.sequence = self.last_stamp = self.underflow_at = self.underflows = 0
        self.failed = False

    def invalidate(self):
        self.failed = True
        self.sample = None
        self.buffer.clear()

    def close(self):
        self.invalidate()

    def feed(self, data, now_ns):
        if self.failed:
            return
        if not data or len(data) > PLAYOUT_FEEDBACK.size * 16:
            self.invalidate()
            return
        self.buffer.extend(data)
        while len(self.buffer) >= PLAYOUT_FEEDBACK.size:
            record = PLAYOUT_FEEDBACK.unpack(self.buffer[:PLAYOUT_FEEDBACK.size])
            del self.buffer[:PLAYOUT_FEEDBACK.size]
            magic, flags, sequence, stamp, ready_us, underflow_at, underflows, timing_age = record
            if (magic != b"APF1" or flags not in (0, 1) or not self.sequence < sequence < 2**63
                    or not self.last_stamp <= stamp <= now_ns or not stamp
                    or ready_us > 4_000_000 or (not flags and ready_us)
                    or not self.underflow_at <= underflow_at <= stamp
                    or not self.underflows <= underflows < 2**63
                    or bool(underflow_at) != bool(underflows)
                    or (underflows == self.underflows and underflow_at != self.underflow_at)
                    or timing_age > stamp or (flags and timing_age > PLAYOUT_FEEDBACK_MAX_AGE_NS)):
                self.invalidate()
                return
            self.sequence, self.last_stamp = sequence, stamp
            self.underflow_at, self.underflows = underflow_at, underflows
            self.sample = (flags, stamp, ready_us, timing_age)

    def reserve_ms(self, started_at, queued_ms, now):
        if self.failed or self.sample is None or not math.isfinite(now) or not math.isfinite(started_at):
            return 0
        if type(queued_ms) is not int or not 0 <= queued_ms <= 44*20 or queued_ms % 20:
            return 0
        flags, stamp, ready_us, timing_age = self.sample
        now_ns, started_ns = round(now*1e9), round(started_at*1e9)
        age = now_ns-stamp
        if (not flags or not 0 < started_ns <= now_ns or age < 0
                or age + timing_age > PLAYOUT_FEEDBACK_MAX_AGE_NS):
            return 0
        if self.underflow_at >= started_ns and now_ns-self.underflow_at < 2_000_000_000:
            return 0
        # Child ready already excludes its timing-request age. Do not count the
        # unread pipe, the child's current frame or the parent's output_until.
        ready = max(0, ready_us-(age+999)//1000)//1000
        return min(4000, ready+queued_ms)


class PlaybackFeedback(PlayerFeedback):
    def __init__(self, owner, process):
        super().__init__()
        self.owner, self.process = owner, process
        self.loop = asyncio.get_running_loop()
        self.fd = process.stdout.fileno()
        self.closed = False
        self.loop.add_reader(self.fd, self.drain)

    def owned(self):
        return (not self.closed and not self.loop.is_closed() and self.owner.playback is self.process
                and self.process.poll() is None)

    def drain(self):
        if not self.owned():
            self.close()
            return
        try:
            data = os.read(self.fd, PLAYOUT_FEEDBACK.size*16)
        except BlockingIOError:
            return
        except OSError:
            self.close()
            return
        self.feed(data, time.monotonic_ns())
        if self.failed:
            self.close()

    def reserve_ms(self, started_at, queued_ms, now):
        return super().reserve_ms(started_at, queued_ms, now) if self.owned() else 0

    def close(self):
        if not self.closed:
            self.closed = True
            if not self.loop.is_closed():
                self.loop.remove_reader(self.fd)
        self.invalidate()


class PlayoutReserve:
    """Непрерывный декодированный звук до следующей метки выключенного микрофона."""
    def __init__(self, native_feedback=None):
        self.runs=deque([0])
        self.started=False
        self.started_at=0.
        self.native_feedback=native_feedback
        self.output_until=0.
        self.gap_until = 0.

    def arriving(self, now):
        # В момент следующего видеоподтверждения очередь уже может пополниться.
        if self.started and len(self.runs) == 1 and not self.runs[0] and now - self.output_until >= .06:
            self.gap_until = now + 2.

    def feedback_ms(self, now):
        if self.started and self.native_feedback is not None:
            actual = self.native_feedback(self.started_at, self.runs[0]*20, now)
            if actual is not None:
                return actual
        current = self.milliseconds(now)
        return 0 if current is not None and now < self.gap_until else current

    def queued(self, pcm):
        if pcm:self.runs[-1]+=1
        else:self.runs.append(0)

    def taking(self, pcm):
        if pcm:self.runs[0]-=1
        else:
            self.runs.popleft()
            self.started=False
            self.started_at=0.
            self.output_until=0.
            self.gap_until=0.

    def submitted(self, now, limit=.12):
        # Если вывод задержался, полная очередь декодера сама по себе
        # не подтверждает, что в это время речь поступала в динамик.
        if self.started and now - self.output_until >= .06:
            self.gap_until = now + 2.
        if not self.started:
            self.started_at=now
        self.started=True
        # Это оценка отданного Pulse остатка. При заблокированной записи
        # новый кадр ещё не учитывается. Задержку устройства не прибавляем.
        self.output_until=min(now+limit,max(now,self.output_until)+SAMPLES/RATE)

    def milliseconds(self, now):
        if not self.started:return None
        return round(1000*(self.runs[0]*SAMPLES/RATE+max(0.,self.output_until-now)))


class Meter:
    def __init__(self):
        self.pending_levels = deque()
        self.reset()
        self.packet_at = self.late_until = 0.
        self.distant_video=set()
        self.playout=None

    def reserve_ms(self):
        if self.playout is None or not self.distant_video:return None
        return self.playout.feedback_ms(time.monotonic())

    def packet_received(self):
        now = time.monotonic()
        if self.packet_at and now-self.packet_at > .24:
            self.late_until = now+1
        self.packet_at = now

    def audio_delayed(self,linger=True):
        now = time.monotonic()
        return bool(self.packet_at and ((linger and now < self.late_until) or now-self.packet_at > .24))

    def reset(self):
        self.pending_levels.clear()
        self.level, self.last, self.voice = 0., 0., 0.

    def _advance(self, now):
        while self.pending_levels and self.pending_levels[0][0] <= now:
            stamp, rms = self.pending_levels.popleft()
            if rms is None:
                self.level, self.last, self.voice = 0., 0., 0.
            else:
                self.last = stamp
                self.level = min(1., rms * 4)
                if rms >= .018:
                    self.voice = stamp

    def _queue_level(self, rms, play_at):
        now = time.monotonic()
        # A profile change can coincide with the last already-submitted frames.
        stamp = max(now, play_at, self.pending_levels[-1][0] if self.pending_levels else 0.)
        self.pending_levels.append((stamp, rms))
        self._advance(now)

    def mute_at(self, play_at):
        self._queue_level(None, play_at)

    def feed(self, pcm, play_at=0.):
        samples = array.array("h", pcm)
        if sys.byteorder != "little":
            samples.byteswap()
        rms = math.sqrt(sum(x * x for x in samples) / SAMPLES) / 32768
        self._queue_level(rms, play_at)

    def snapshot(self):
        now = time.monotonic()
        self._advance(now)
        return (round(self.level, 3) if now - self.last < .30 else 0., now - self.voice < .19)


_LIBC = C.CDLL(None)


def start_audio(args, recording):
    # In addition to orderly EOF/leave, SIGKILL of the helper tears down its audio children.
    parent_pid = os.getpid()
    def child_lifetime():
        if _LIBC.prctl(1, signal.SIGKILL, 0, 0, 0) != 0 or os.getppid() != parent_pid:
            os._exit(1)
    feedback = not recording and "--feedback" in args
    proc = subprocess.Popen(args, stdin=subprocess.DEVNULL if recording else subprocess.PIPE,
                            stdout=subprocess.PIPE if recording or feedback else subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, bufsize=0, close_fds=True, preexec_fn=child_lifetime)
    os.set_blocking((proc.stdout if recording else proc.stdin).fileno(), False)
    proc.air_feedback = feedback
    if feedback:
        os.set_blocking(proc.stdout.fileno(), False)
    return proc


def pactl(*command):
    try:
        return subprocess.check_output(["/usr/bin/pactl", *command], env={**os.environ, "LC_ALL": "C"},
                                       stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       timeout=.8, encoding="utf-8", errors="replace").strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise VoiceError("Не удалось определить аудиоустройства PulseAudio.") from exc


def pulse_device(kind):
    selected = os.environ.get("PULSE_" + kind.upper())
    if not selected or selected == "@DEFAULT_" + kind.upper() + "@":
        selected = pactl("get-default-" + kind)
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,255}", selected) or selected.isdecimal():
        raise VoiceError("Выберите микрофон и устройство вывода в настройках звука Ubuntu.")
    return selected


def private_pulse_socket():
    server = os.environ.get("PULSE_SERVER", "")
    if not server.startswith("unix:/"):
        return False
    path = Path(server.removeprefix("unix:"))
    try:
        entry, directory = path.lstat(), path.parent.lstat()
        return (stat.S_ISSOCK(entry.st_mode) and stat.S_ISDIR(directory.st_mode)
                and entry.st_uid == directory.st_uid == os.geteuid() and not directory.st_mode & 0o077)
    except OSError:
        return False


def microphone_for(sink):
    source = pulse_device("source")
    # Monitor identity comes from Pulse itself, even if the source has a custom name.
    for record in re.split(r"(?m)^Source #\d+\n", pactl("list", "sources"))[1:]:
        if f"\tName: {source}\n" not in record:
            continue
        role = re.search(r"(?m)^\tMonitor of Sink: (.+)$", record)
        if role:
            monitor = role.group(1)
            if monitor == "n/a" and not source.endswith(".monitor"):
                return source
            if (monitor not in ("n/a", sink) and source != sink + ".monitor"
                    and os.environ.get("PULSE_SOURCE") == source and os.environ.get("PULSE_SINK") == sink
                    and private_pulse_socket()):
                return source
        break
    raise VoiceError("Микрофон недоступен. Подключите микрофон и выберите его в настройках звука Ubuntu.")


def audio_process(program, *, recording, sink):
    if not recording:
        return start_audio([program, "-IB", str(Path(__file__).with_name("air_playout.py")), "--feedback", sink], False)
    device = microphone_for(sink)
    args = [program, "--device=" + device, "--raw", f"--rate={RATE}", "--channels=1", "--format=s16le",
            "--latency-msec=40", "--process-time-msec=20"]
    return start_audio(args, recording)


def stop_process(proc):
    if proc is not None:
        if proc.poll() is None:
            proc.kill()
        for stream in (proc.stdout, proc.stdin):
            if stream:
                stream.close()
        proc.wait()


async def pipe_ready(fd, writing, future):
    loop = asyncio.get_running_loop()
    def wake():
        if not future.done():
            future.set_result(None)
    (loop.add_writer if writing else loop.add_reader)(fd, wake)
    try:
        await asyncio.wait_for(future, 5)
    finally:
        (loop.remove_writer if writing else loop.remove_reader)(fd)


class MicrophoneFilter:
    presets = ("off", "balanced", "strong", "music")

    def __init__(self):
        self.mode = "off"
        self.library = self.state = None

    def reset(self):
        if self.state:
            self.library.air_noise_destroy(self.state)
            self.state = None

    def configure(self, mode):
        if mode not in self.presets:
            raise ValueError("Неизвестный режим шумоподавления.")
        if mode in ("balanced", "strong") and self.library is None:
            lib = C.CDLL(str(Path(__file__).with_name("rnnoise") / "librnnoise.so"))
            lib.air_noise_create.argtypes = []
            lib.air_noise_create.restype = C.c_void_p
            lib.air_noise_destroy.argtypes = [C.c_void_p]
            lib.air_noise_destroy.restype = None
            lib.air_noise_process.argtypes = [C.c_void_p, C.c_void_p, C.c_void_p, C.c_int]
            lib.air_noise_process.restype = None
            self.library = lib
        if mode != self.mode:
            self.reset()
            self.mode = mode

    def process(self, pcm):
        if self.mode in ("off", "music"):
            return pcm
        if len(pcm) != SAMPLES * 2:
            raise VoiceError("Неверный размер аудиокадра.")
        if not self.state:
            self.state = self.library.air_noise_create()
            if not self.state:
                raise VoiceError("Не удалось запустить шумоподавление.")
        frame = C.create_string_buffer(pcm, len(pcm))
        output = C.create_string_buffer(len(pcm))
        for offset in (0, 960):
            self.library.air_noise_process(self.state, C.byref(frame, offset),
                                           C.byref(output, offset), self.mode == "balanced")
        return output.raw


class Pulse:
    def __init__(self, playback=True):
        global _AUDIO_TRACE
        if _AUDIO_TRACE is None and os.environ.get("ALTNET_AIR_TRACE") == "1":
            import runpy
            _AUDIO_TRACE = runpy.run_path(str(Path(__file__).with_name("air_audio_trace.py")))["get_trace"]("transport")
        self.capture, self.waiter = None, None
        self.sink = pulse_device("sink")
        self.playback = audio_process(sys.executable, recording=False, sink=self.sink) if playback else None
        self.feedback_expected = getattr(self.playback, "air_feedback", False) is True
        self.feedback = None

    def mute(self):
        if self.waiter and not self.waiter.done():
            self.waiter.set_result(None)
        capture, self.capture = self.capture, None
        stop_process(capture)

    async def read(self):
        if _AUDIO_TRACE is not None:
            trace_begin = time.monotonic_ns()
        if self.capture is None:
            self.capture = audio_process("/usr/bin/parec", recording=True, sink=self.sink)
        capture = self.capture
        data = bytearray()
        while len(data) < SAMPLES * 2:
            fd = capture.stdout.fileno()
            try:
                part = os.read(fd, SAMPLES * 2 - len(data))
            except BlockingIOError:
                self.waiter = asyncio.get_running_loop().create_future()
                try:
                    await pipe_ready(fd, False, self.waiter)
                finally:
                    self.waiter = None
                if self.capture is not capture:
                    return None
                continue
            if not part:
                raise VoiceError("Микрофон недоступен.")
            data.extend(part)
        if _AUDIO_TRACE is not None:
            _AUDIO_TRACE.point("capture", _AUDIO_TRACE.flow(self), begin=trace_begin, values=(len(data),))
        return bytes(data)

    async def play(self, frame, *, video, start):
        if _AUDIO_TRACE is not None:
            trace_begin = time.monotonic_ns()
        if self.playback.poll() is not None:
            raise VoiceError("Аудиовыход недоступен.")
        if self.feedback_expected and self.feedback is None:
            try:
                self.feedback = PlaybackFeedback(self, self.playback)
            except (OSError, ValueError, RuntimeError, NotImplementedError):
                self.feedback = PlayerFeedback()
                self.feedback.invalidate()
        fd = self.playback.stdin.fileno()
        frame = bytes([int(video) | (int(start) << 1)]) + frame
        while frame:
            try:
                n = os.write(fd, frame)
                frame = frame[n:]
            except BlockingIOError:
                await pipe_ready(fd, True, asyncio.get_running_loop().create_future())
        if _AUDIO_TRACE is not None:
            _AUDIO_TRACE.point("pipe", _AUDIO_TRACE.flow(self), begin=trace_begin,
                values=(self.playback.pid, int(video), int(start)))

    def reserve_feedback(self, started_at, queued_ms, now):
        if not self.feedback_expected:
            return None
        return self.feedback.reserve_ms(started_at, queued_ms, now) if self.feedback is not None else 0

    def close(self):
        self.mute()
        if self.feedback is not None:
            self.feedback.close()
            self.feedback = None
        stop_process(self.playback)
        self.playback = None


def load_room():
    path = CONFIG.with_name("voice-room.json")
    # A missing room keeps the existing two-party setup. Invalid installed files fail closed.
    try:
        path.lstat()
    except FileNotFoundError:
        return None
    trusted_file(path)
    if path.stat().st_size > 8192:
        raise VoiceError("Некорректный список участников эфира.")
    data = json.loads(path.read_bytes())
    common = {"interface", "source", "selfName", "key", "cert"}
    if not isinstance(data, dict) or set(data) != common | {"peers"} or not isinstance(data["peers"], list) or not 1 <= len(data["peers"]) <= 7:
        raise VoiceError("Некорректный список участников эфира.")
    routes, ids, addresses, names, ports = [], set(), set(), {data["selfName"]}, set()
    for peer in data["peers"]:
        if not isinstance(peer, dict):
            raise VoiceError("Некорректный участник эфира.")
        if set(peer) != FIELDS - common:
            raise VoiceError("Некорректный маршрут участника.")
        route = validate_route({**{k:data[k] for k in common}, **peer})
        context, pin = credentials(route)
        identity = hashlib.sha256(pin).hexdigest()
        if (identity in ids or route["peer"] in addresses or route["peerName"] in names
                or (route["mode"] == "listen" and route["port"] in ports)):
            raise VoiceError("Участники эфира должны иметь разные маршруты и сертификаты.")
        ids.add(identity)
        addresses.add(route["peer"])
        names.add(route["peerName"])
        if route["mode"] == "listen":
            ports.add(route["port"])
        routes.append((route, context, pin, identity))
    ids.add(voice_identity(routes[0][0])["localCert"])
    roster = hashlib.sha256("".join(sorted(ids)).encode("ascii")).digest()
    return routes, b"ALTNET-ROOM\x01" + roster


class Room:
    """One microphone/encoder, one pinned TLS stream and one playback/meter per peer."""
    def __init__(self, session, config):
        self.session = session
        self.routes, self.preface = config
        self.members = {}
        self.ready = asyncio.Event()
        self.channels = set()
        self.session.self_name = self.routes[0][0]["selfName"]

    def people(self):
        people = []
        for identity, (name, meter, _) in self.members.items():
            level, speaking = meter.snapshot()
            people.append({"id": identity, "name": name, "level": level, "speaking": speaking})
        return sorted(people, key=lambda p:p["name"])

    async def broadcast(self):
        codecs = {}
        try:
            while True:
                await self.ready.wait()
                frames = {}
                if self.session.muted:
                    pcm = None
                    await asyncio.sleep(.12)
                else:
                    device = self.session.devices
                    scope = self.session.noise_scope(device,self)
                    pcm = await device.read()
                    if pcm is None or self.session.muted or not self.members:
                        continue
                    filtered = await self.session.filter_microphone(pcm,device,self,scope)
                    if filtered is None:
                        continue
                    pcm, strong_hint = filtered
                    self.session.local.feed(pcm)
                for _, meter, queue in self.members.values():
                    distant = bool(meter.distant_video)
                    if distant not in frames:
                        packet = b""
                        if pcm is not None:
                            if distant not in codecs:
                                codecs[distant] = Opus(speech_budget=distant)
                            if self.session.strong_factory:
                                codecs[distant].strong_hint(strong_hint)
                            packet = codecs[distant].encode(pcm)
                        frames[distant] = struct.pack("!H", len(packet)) + packet
                    if queue.full():
                        if _AUDIO_TRACE is not None:
                            _AUDIO_TRACE.point("drop", _AUDIO_TRACE.flow(queue), values=(queue.qsize(),), force=True)
                        queue.get_nowait()
                    queue.put_nowait(frames[distant])
                    if _AUDIO_TRACE is not None:
                        _AUDIO_TRACE.point("queued", _AUDIO_TRACE.flow(queue),
                            values=(queue.qsize(), 0, int(distant)))
                # parec иногда отдаёт накопленные кадры одной пачкой. Даём
                # каждому соединению опустошить очередь между чтениями.
                await asyncio.sleep(0)
        finally:
            for codec in codecs.values():
                codec.close()

    async def transmit(self, writer, queue, meter):
        speech_started = False
        last_sent = None
        while True:
            first=await queue.get()
            group=[first]
            # First/resumed speech and mute are immediate. For ongoing distant
            # video only, at most one future 20 ms record may share a TLS write.
            # A 25 ms deadline tolerates a small producer scheduling offset; it
            # is never extended by another record or a slow writer.
            now = time.monotonic()
            if (meter.distant_video and speech_started and first != b"\x00\x00"
                    and last_sent is not None and now - last_sent < .04 and queue.empty()):
                following = asyncio.create_task(queue.get())
                try:
                    ready, _ = await asyncio.wait((following,), timeout=.025)
                    if ready:
                        group.append(following.result())
                finally:
                    if not following.done():
                        following.cancel()
                    await asyncio.gather(following, return_exceptions=True)
                # Cancellation intentionally sends nothing: leaving/locking a
                # room revokes this stream's authority, including held audio.
            # Already queued records retain the original bounded drain/order.
            while len(group) < 5 and not queue.empty():
                group.append(queue.get_nowait())
            writer.write(b"".join(group))
            last_sent = time.monotonic()
            speech_started = group[-1] != b"\x00\x00"
            if _AUDIO_TRACE is not None:
                _AUDIO_TRACE.point("send", _AUDIO_TRACE.flow(writer),
                    values=(len(group), queue.qsize(), _AUDIO_TRACE.flow(queue)))
                trace_begin = time.monotonic_ns()
            await asyncio.wait_for(writer.drain(), 5)
            if _AUDIO_TRACE is not None:
                _AUDIO_TRACE.point("drain", _AUDIO_TRACE.flow(writer), begin=trace_begin)

    async def link(self, route, context, pin, identity):
        timing = RoomDial()
        def dial():
            return routed_stream(route, context, pin, self.preface, timing)
        server=route.get("mode")=="listen"
        def accept():
            return accept_committed_stream(route,context,pin,self.preface,recovering=channels.ever_connected)
        def reconnect():
            return routed_stream(route,context,pin,self.preface,timing,defer_preface=True)
        def reverse():
            return routed_stream(route,context,pin,self.preface,timing,defer_preface=not server,reverse_tcp=True,
                                       peer_return=channels.peer_return if server else None)
        channels = RoomChannels(dial,server,route,accept if server else None,None if server else reconnect,self.preface,reverse)
        self.channels.add(channels)
        try:
            await self.media_loop(route, identity, channels)
        finally:
            self.channels.discard(channels)
            await channels.close()

    def route_received(self, stamp, guard_return=0, pinned_stamp=0):
        for channel in self.channels:
            channel.refresh()
            if channel.waiting_since is None:
                continue
            if pinned_stamp>channel.waiting_since and not channel.confirmed_peer.is_set():
                media_diagnostic(event="pinnedWake")
                channel.confirmed_peer.set()
            if guard_return>channel.waiting_since and channel.reverse_negotiated:
                # Успешный TCP к прежнему guard запускает подготовку. Звук
                # по-прежнему требует ответа проверенного собеседника в комнате.
                if not channel.mesh_hint.is_set():
                    media_diagnostic(event="guardWake")
                channel.mesh_hint.set()
            if stamp > channel.waiting_since:
                channel.peer_return.set()
                if not channel.mesh_hint.is_set():
                    media_diagnostic(event="peerWake")
                channel.mesh_hint.set()
                # Слушатель уже владеет проверенным запасным TLS-соединением.
                # Ответ по нему может дойти раньше отдельного ICMP-эха.
                # Инициатор по-прежнему выбирает единственный канал через C/A.
                # Когда подготовлены оба потока, поздний ждёт сквозного эха.
                # Встречный поток ждёт трафика именно от проверенного пира.
                if channel.server and not channel.late_waits_for_echo:
                    channel.wake.set()

    async def media_loop(self, route, identity, channels):
        while True:
            writer = codec = output = None
            pumps = []
            marker = None
            try:
                recovering = channels.ever_connected
                reader, writer = await channels.acquire()
                channels.prepare(writer)
                first_packet = None
                if recovering:
                    media_diagnostic(event="awaitingMedia")
                    first_packet = b"" if channels.media_ready else await resume_audio(reader, writer)
                    media_diagnostic(event="mediaReady")
                marker = media_diagnostic(writer)
                output, codec = Pulse(), Opus()
                meter, queue = Meter(), asyncio.Queue(maxsize=28)
                self.members[identity] = (route["peerName"], meter, queue)
                self.session.phase = "connected"
                self.ready.set()
                pumps = [asyncio.create_task(self.transmit(writer, queue, meter)),
                         asyncio.create_task(self.session.receive(reader, codec, meter, output, first_packet))]
                await asyncio.gather(*pumps)
            except (asyncio.IncompleteReadError, ConnectionError, ssl.SSLError, asyncio.TimeoutError):
                pass
            except OSError as error:
                # Linux может временно потерять маршрут, интерфейс или его адрес.
                # Та же комната повторит соединение с ранее подтверждённым собеседником.
                if error.errno not in (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN,
                                       errno.EHOSTDOWN, errno.ENODEV, errno.EADDRNOTAVAIL):
                    raise
            finally:
                if marker:
                    marker.unlink(missing_ok=True)
                if writer:
                    writer.transport.abort()
                for pump in pumps:
                    pump.cancel()
                await asyncio.gather(*pumps, return_exceptions=True)
                if output:
                    output.close()
                if codec:
                    codec.close()
                if self.members.pop(identity, None) and self.session.on_peer_left:
                    self.session.on_peer_left(identity)
                if not self.members:
                    self.ready.clear()
                    self.session.devices.mute()
                    self.session.noise.reset()
                    self.session.local.reset()
                    self.session.phase = "waiting"
            # После потери живого канала сразу открываем слушатель и резерв.
            # Быстрые отказы открытия ограничены паузой.
            await asyncio.sleep(0 if writer else .45)

    def extend(self, routes):
        for route in routes:
            task=asyncio.create_task(self.link(*route))
            self.workers.append(task)
            task.add_done_callback(self.worker_finished)

    def worker_finished(self, task):
        if not self.failure.done() and not task.cancelled():
            self.failure.set_exception(task.exception() or VoiceError("Соединение Эфира завершилось."))

    async def run(self):
        self.session.devices = Pulse(playback=False)
        self.failure=asyncio.get_running_loop().create_future()
        capture=asyncio.create_task(self.broadcast())
        self.workers=[capture]
        capture.add_done_callback(self.worker_finished)
        try:
            self.extend(self.routes)
            await self.failure
        finally:
            self.failure.cancel()
            for task in self.workers:
                task.cancel()
            await asyncio.gather(*self.workers, return_exceptions=True)


def _optional_strong_factory():
    """Test addon: fixed trusted sibling only; unavailable means original RNNoise."""
    import hashlib
    import os
    from pathlib import Path
    import stat
    import sys
    if sys.platform != 'linux':
        return None
    path = Path(__file__).absolute().parent / 'air_strong_loader.py'
    try:
        for parent in reversed(path.parents):
            info = parent.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
                return None
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022 or info.st_size > 65536:
            return None
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        with os.fdopen(fd, 'rb') as stream:
            opened = os.fstat(stream.fileno())
            if (opened.st_ino, opened.st_dev) != (info.st_ino, info.st_dev):
                return None
            raw = stream.read(65537)
        if len(raw) > 65536 or hashlib.sha256(raw).hexdigest() != 'd079cea82273230159b2bac2299ebdd0f15c1f66496b889404cd0bd0e512b3f3':
            return None
        namespace = {'__name__': '_altnet_strong_loader', '__file__': str(path)}
        exec(compile(raw, str(path), 'exec'), namespace)
        return namespace['factory']()
    except Exception:
        return None


class Session:
    def __init__(self, *, strong_factory=None):
        self.task, self.devices = None, None
        self.phase, self.error = "idle", ""
        self.self_name, self.peer_name = "", ""
        self.muted = False
        self.local, self.remote = Meter(), Meter()
        self.intent, self.pins, self.gate = None, None, None
        self.dynamic = None
        # QA-only dependency injection; default runtime remains unchanged.
        if strong_factory is None:
            strong_factory = _optional_strong_factory()
        self.strong_factory = strong_factory
        self.strong_scope = None
        self.strong_loading = None
        self.noise = strong_factory(MicrophoneFilter) if strong_factory else MicrophoneFilter()
        if strong_factory:
            self.noise.on_strong = self.ensure_strong_preload
        self.on_peer_left = None
        self.room = None
        self.challenge = {}

    def state(self):
        local, speaking = self.local.snapshot()
        remote, hearing = self.remote.snapshot()
        return {"phase": self.phase, "self": self.self_name, "peer": self.peer_name,
                "muted": self.muted, "localLevel": local, "remoteLevel": remote,
                "localSpeaking": speaking, "remoteSpeaking": hearing, **self.challenge,
                **({"participants": self.room.people()} if self.room else {}), **({"error": self.error} if self.error else {}),
                **({"noiseProcessing": self.noise.status()} if self.strong_factory else {})}

    def ensure_strong_preload(self):
        if (self.strong_factory and self.noise.mode == "strong"
                and self.phase not in ("idle", "error") and self.strong_loading is None):
            self.strong_loading = asyncio.create_task(self.noise.preload())
        return self.strong_loading

    async def close_strong(self):
        if self.strong_loading is not None:
            self.strong_loading.cancel()
            await asyncio.gather(self.strong_loading,return_exceptions=True)
            self.strong_loading = None
        if self.strong_factory:
            await self.noise.close()

    def noise_scope(self, device, room=None):
        return (self.noise, device, room, self.task, self.phase,
                getattr(self.noise, "generation", None),
                tuple(room.members.items()) if room else ())

    @staticmethod
    def same_noise_scope(left, right):
        return (all(left[i] is right[i] for i in range(4))
                and left[4:6] == right[4:6] and len(left[6]) == len(right[6])
                and all(a == b and x is y for (a,x),(b,y) in zip(left[6],right[6])))

    async def filter_microphone(self, pcm, device, room, scope):
        if not self.strong_factory:
            return self.noise.process(pcm), False
        self.ensure_strong_preload()
        def current():
            return (not self.muted and self.devices is device and self.room is room
                    and self.same_noise_scope(scope,self.noise_scope(device,room)))
        if not current():
            return None
        if self.strong_scope is None or not self.same_noise_scope(self.strong_scope,scope):
            self.noise.reset()
            scope = self.noise_scope(device,room)
            self.strong_scope = scope
        return await self.noise.process(pcm,current)

    def join(self, muted, intent=None, pins=None):
        if self.task and not self.task.done():
            return
        self.error = ""
        self.room = None
        self.muted = muted
        self.intent, self.pins = intent, pins
        self.phase = "waiting"
        self.task = asyncio.create_task(self.run())

    async def decision(self, phase, details, timeout):
        self.gate = asyncio.get_running_loop().create_future()
        self.challenge, self.phase = details, phase
        try:
            return await asyncio.wait_for(self.gate, timeout)
        finally:
            self.gate, self.challenge = None, {}

    async def authenticate(self, reader, writer):
        nonce = secrets.token_bytes(32)
        calling = self.intent == "dial"
        writer.write(bytes([int(calling)]) + nonce)
        await writer.drain()
        hello = await reader.readexactly(33)
        if hello[0] != int(not calling) or hello[1:] == nonce:
            raise VoiceError("Один участник должен позвонить, а второй включить приём.")
        def encode(value):
            return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")
        challenge = {"nonce": encode(nonce), "peerNonce": encode(hello[1:])}
        proof = (await self.decision("proving", challenge, 12)).encode("ascii")
        writer.write(struct.pack("!H", len(proof)) + proof)
        await writer.drain()
        size, = struct.unpack("!H", await reader.readexactly(2))
        if not 1 <= size <= 3000:
            raise VoiceError("Некорректная подпись устройства.")
        peer_proof = (await reader.readexactly(size)).decode("ascii")
        if not re.fullmatch(r"[\w-]+\.[\w-]+\.[\w-]+", peer_proof, re.ASCII):
            raise VoiceError("Некорректная подпись устройства.")
        await self.decision("checking", {**challenge, "peerProof": peer_proof}, 12)
        writer.write(b"V")
        await writer.drain()
        if await reader.readexactly(1) != b"V":
            raise VoiceError("Собеседник не подтвердил устройство.")
        if calling:
            self.phase = "ringing"
            if await reader.readexactly(1) != b"A":
                raise VoiceError("Собеседник не принял вызов.")
        else:
            accepted = asyncio.create_task(self.decision("incoming", {}, 60))
            disconnected = asyncio.create_task(reader.read(1))
            try:
                await asyncio.wait([accepted, disconnected], return_when=asyncio.FIRST_COMPLETED)
                if disconnected.done():
                    raise VoiceError("Собеседник завершил вызов.")
                await accepted
            finally:
                for task in (accepted, disconnected):
                    task.cancel()
                await asyncio.gather(accepted, disconnected, return_exceptions=True)
            writer.write(b"A")
            await writer.drain()

    def mute(self, muted):
        self.muted = muted
        if muted:
            self.noise.reset()
            self.local.reset()
            if self.devices:
                self.devices.mute()

    async def send(self, writer, codec):
        while True:
            if self.muted:
                writer.write(b"\0\0")
                await asyncio.wait_for(writer.drain(), 5)
                await asyncio.sleep(.15)
                continue
            device = self.devices
            scope = self.noise_scope(device)
            pcm = await device.read()
            if pcm is None or self.muted:
                continue
            filtered = await self.filter_microphone(pcm,device,None,scope)
            if filtered is None:
                continue
            pcm, strong_hint = filtered
            self.local.feed(pcm)
            if self.strong_factory:
                codec.strong_hint(strong_hint)
            packet = codec.encode(pcm)
            writer.write(struct.pack("!H", len(packet)) + packet)
            if _AUDIO_TRACE is not None:
                _AUDIO_TRACE.point("send", _AUDIO_TRACE.flow(writer), values=(1, 0, 0))
                trace_begin = time.monotonic_ns()
            await asyncio.wait_for(writer.drain(), 5)
            if _AUDIO_TRACE is not None:
                _AUDIO_TRACE.point("drain", _AUDIO_TRACE.flow(writer), begin=trace_begin)

    async def receive(self, reader, codec, meter=None, output=None, first_packet=None, *, allow_hangup=False):
        meter = meter or self.remote
        output = output or self.devices
        packets = asyncio.Queue(maxsize=42)
        reserve=meter.playout=PlayoutReserve(getattr(output, "reserve_feedback", None))
        if _AUDIO_TRACE is not None:
            _AUDIO_TRACE.point("link", _AUDIO_TRACE.flow(packets), values=(
                _AUDIO_TRACE.flow(reader), _AUDIO_TRACE.flow(codec), _AUDIO_TRACE.flow(output),
                getattr(getattr(output, "playback", None), "pid", 0)), force=True)
        async def ingress():
            packet = first_packet
            while True:
                if packet is None:
                    packet = await read_audio_packet(reader, allow_hangup=allow_hangup)
                meter.packet_received()
                if _AUDIO_TRACE is not None:
                    _AUDIO_TRACE.point("receive", _AUDIO_TRACE.flow(packets), values=(len(packet), packets.qsize()))
                pcm=codec.decode(packet) if packet else b""
                if _AUDIO_TRACE is not None:
                    trace_begin = time.monotonic_ns()
                await packets.put(pcm)
                if _AUDIO_TRACE is not None:
                    _AUDIO_TRACE.point("queued", _AUDIO_TRACE.flow(packets), begin=trace_begin,
                        values=(packets.qsize(), 1, int(bool(meter.distant_video))))
                if pcm and meter.distant_video:
                    reserve.arriving(time.monotonic())
                reserve.queued(pcm)
                packet = None
        async def playout():
            video_started = False
            first_frame = True
            while True:
                if _AUDIO_TRACE is not None:
                    trace_begin = time.monotonic_ns()
                pcm = await packets.get()
                if _AUDIO_TRACE is not None:
                    _AUDIO_TRACE.point("dequeued", _AUDIO_TRACE.flow(packets), begin=trace_begin,
                        values=(packets.qsize(), int(bool(pcm))))
                if not pcm:
                    if reserve.started:
                        meter.mute_at(reserve.output_until if video_started else 0.)
                    reserve.taking(pcm)
                    video_started = False
                    continue
                video = bool(meter.distant_video)
                if video:
                    # Запас набираем перед началом речи. Включение камеры
                    # во время разговора не должно останавливать готовый звук.
                    if not video_started and not reserve.started:
                        if _AUDIO_TRACE is not None:
                            trace_begin = time.monotonic_ns()
                        await asyncio.sleep(VIDEO_PLAYOUT_RESERVE)
                        if _AUDIO_TRACE is not None:
                            _AUDIO_TRACE.point("pacing", _AUDIO_TRACE.flow(packets), begin=trace_begin,
                                values=(1, VIDEO_PLAYOUT_RESERVE), force=True)
                    # Hand decoded audio to the native player while it is writable.
                    # Limit its lead to the same budget used for the initial fill.
                    delay = reserve.output_until + SAMPLES / RATE - time.monotonic() - VIDEO_PLAYOUT_RESERVE
                    if delay > 0:
                        if _AUDIO_TRACE is not None:
                            trace_begin = time.monotonic_ns()
                        await asyncio.sleep(delay)
                        if _AUDIO_TRACE is not None:
                            _AUDIO_TRACE.point("pacing", _AUDIO_TRACE.flow(packets), begin=trace_begin,
                                values=(0, delay))
                video_started = video
                reserve.taking(pcm)
                await output.play(pcm, video=video, start=not reserve.started)
                now = time.monotonic()
                meter.feed(pcm, reserve.output_until if video else 0.)
                reserve.submitted(now, VIDEO_PLAYOUT_RESERVE if video else .12)
                if first_frame:
                    first_frame = False
                    media_diagnostic(event="firstDecoded")
        pumps = [asyncio.create_task(ingress()), asyncio.create_task(playout())]
        try:
            await asyncio.gather(*pumps)
        finally:
            for pump in pumps:
                pump.cancel()
            await asyncio.gather(*pumps, return_exceptions=True)
            if meter.playout is reserve:meter.playout=None
            if _AUDIO_TRACE is not None:
                _AUDIO_TRACE.point("unlink", _AUDIO_TRACE.flow(packets), force=True)

    async def run(self):
        writer, codec, pumps = None, None, []
        try:
            if self.strong_factory:
                mode = self.noise.mode
                await self.close_strong()
                self.noise = self.strong_factory(MicrophoneFilter)
                self.noise.on_strong = self.ensure_strong_preload
                self.noise.configure(mode)
                self.ensure_strong_preload()
            config = None if self.intent else (self.dynamic or load_room())
            if config is not None:
                self.room = Room(self, config)
                await self.room.run()
                return
            route = load_route()
            self.self_name, self.peer_name = route["selfName"], route["peerName"]
            ctx, pinned = credentials(route)
            if self.intent:
                if self.pins != voice_identity(route):
                    raise VoiceError("Изменился сертификат голосового маршрута.")
                reader, writer = await asyncio.wait_for(routed_stream(route, ctx, pinned, b"ALTNET-VOICE\x02"), 120)
                await asyncio.wait_for(self.authenticate(reader, writer), 90)
            else:
                reader, writer = await routed_stream(route, ctx, pinned)
            codec = Opus()
            self.devices = Pulse()
            self.phase = "connected"
            pumps = [asyncio.create_task(self.send(writer, codec)), asyncio.create_task(self.receive(reader, codec))]
            await asyncio.gather(*pumps)
        except VoiceError as exc:
            self.error = str(exc)
        except ssl.SSLError:
            self.error = "Не удалось подтвердить сертификат собеседника."
        except (asyncio.IncompleteReadError, ConnectionError, asyncio.TimeoutError):
            self.error = "Голосовое соединение прервано."
        except (ValueError, KeyError, TypeError, OSError):
            self.error = "Проверьте маршрут, конфигурацию голоса и системные аудиоустройства."
        finally:
            if writer:
                writer.transport.abort()
            for pump in pumps:
                pump.cancel()
            if self.devices:
                self.devices.close()
                self.devices = None
            if pumps:
                await asyncio.gather(*pumps, return_exceptions=True)
            if codec:
                codec.close()
            self.local.reset()
            self.remote.reset()
            self.noise.reset()
            if self.strong_factory:
                await self.close_strong()
            self.phase = "error" if self.error else "idle"

    async def leave(self):
        self.noise.reset()  # Revoke any in-flight and delayed PCM immediately.
        self.strong_scope = None
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
        if self.strong_factory:
            await self.close_strong()
        self.phase, self.error, self.muted = "idle", "", False
        self.noise.reset()
        self.local.reset()
        self.remote.reset()

    async def command(self, cmd):
        if not isinstance(cmd, dict) or type(cmd.get("id")) not in (int, str):
            raise VoiceError("Некорректная команда.")
        op = cmd.get("op")
        keys = {"id", "op"}
        if op in ("dial", "listen"):
            keys.update(("localCert", "peerCert"))
            if any(not isinstance(cmd.get(k), str) or not re.fullmatch("[a-f0-9]{64}", cmd[k]) for k in ("localCert", "peerCert")):
                raise VoiceError("Некорректные отпечатки.")
        if op == "prove":
            keys.add("proof")
            if not isinstance(cmd.get("proof"), str) or len(cmd["proof"]) > 3000 or not re.fullmatch(r"[\w-]+\.[\w-]+\.[\w-]+", cmd["proof"], re.ASCII):
                raise VoiceError("Некорректная подпись.")
        if op in ("mute", "join") and "muted" in cmd:
            keys.add("muted")
        if set(cmd) != keys or ("muted" in cmd and type(cmd["muted"]) is not bool):
            raise VoiceError("Некорректные параметры команды.")
        if op == "join":
            self.join(cmd.get("muted", False))
        elif op in ("dial", "listen"):
            self.join(False, op, {k: cmd[k] for k in ("localCert", "peerCert")})
        elif op in ("prove", "verified", "accept"):
            if self.phase != {"prove":"proving", "verified":"checking", "accept":"incoming"}[op] or not self.gate or self.gate.done():
                raise VoiceError("Вызов изменился.")
            self.gate.set_result(cmd.get("proof", True))
        elif op == "leave":
            await self.leave()
        elif op == "mute" and "muted" in cmd:
            self.mute(cmd["muted"])
        elif op != "status":
            raise VoiceError("Неизвестная команда.")
        return self.state()


async def serve():
    session = Session()
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader(limit=4096)
    pipe, _ = await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin.buffer)
    waiter = asyncio.current_task()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, waiter.cancel)
    try:
        while True:
            line = await reader.readline()
            if not line:
                break
            cid = None
            try:
                cmd = json.loads(line)
                if isinstance(cmd, dict) and type(cmd.get("id")) in (str, int):
                    cid = cmd["id"]
                state = await session.command(cmd)
            except (ValueError, RecursionError, VoiceError):
                state = {**session.state(), "error": "Некорректная команда голосовой связи."}
            print(json.dumps({"id": cid, "state": state}, ensure_ascii=False, allow_nan=False), flush=True)
    except (ValueError, BrokenPipeError, asyncio.CancelledError):
        pass
    finally:
        pipe.close()
        await session.leave()


if __name__ == "__main__":
    if sys.argv[1:] == ["--identity"]:
        try:
            print(json.dumps(voice_identity(load_route())))
        except (ValueError, OSError, VoiceError, TypeError, KeyError):
            sys.exit(1)
    elif sys.argv[1:] in (["--contact-air"], ["--anonymous-air"]):
        # Завершение браузера должно сразу освобождать микрофон и слушающий порт,
        # в том числе когда канал команд ещё открыт во время сетевого ожидания.
        parent = os.getppid()
        if parent == 1 or _LIBC.prctl(1, signal.SIGKILL, 0, 0, 0) or os.getppid() != parent:
            sys.exit(1)
        import runpy
        if sys.argv[1:] == ["--anonymous-air"]:
            sys.path.insert(0,str(Path(__file__).resolve().parent))
            from anonymous_air import serve as anonymous_serve
            asyncio.run(anonymous_serve(sys.modules[__name__]))
        else:
            asyncio.run(runpy.run_path(str(Path(__file__).with_name("contact_air.py")))["serve"](sys.modules[__name__]))
    elif not sys.argv[1:]:
        asyncio.run(serve())
    else:
        sys.exit(2)

