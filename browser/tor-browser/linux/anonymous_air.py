"""Два участника Эфира через Tor. Учётная запись и карточки устройств не используются."""
import asyncio
from array import array
import base64
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets
import select
import signal
import socket
import struct
import ssl
import subprocess
import sys
import tempfile
import time

from anonymous_onion import SYSTEM_BROKER, lease, watch_policy, refresh_during, request_missing
from onion_proxy import tor_stream
from bridge_runtime import ENABLE, RUNTIME
from site_onion import onion_address

PREFIX = "altnet-air://join#"
CALLBACK = "altnet-air-return/1"
RETURN_MEDIA = "altnet-air-return-media/1"
NO_RETURN = bytes(62)
LIFETIME = 300
RECOVERY_WINDOW = 180
NETWORK_ERRORS = (OSError, asyncio.IncompleteReadError, asyncio.TimeoutError)


def encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def decode(text):
    if not isinstance(text,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,4096}",text):
        raise ValueError("Некорректное приглашение")
    return base64.b64decode(text+"="*(-len(text)%4), altchars=b"-_", validate=True)


def unpack(link):
    if not isinstance(link,str) or not link.startswith(PREFIX):
        raise ValueError("Нужна ссылка Эфира")
    data=json.loads(decode(link[len(PREFIX):]))
    if (not isinstance(data,dict) or set(data)!={"v","host","cert","token","until"} or type(data["v"]) is not int
            or data["v"]!=1 or type(data["until"]) is not int or not time.time()<data["until"]<=time.time()+LIFETIME+30
            or len(decode(data["token"]))!=32):
        raise ValueError("Приглашение недействительно")
    onion_address(data["host"])
    if not 128<=len(decode(data["cert"]))<=1152:
        raise ValueError("Некорректный сертификат")
    return data


def contexts(host, *, with_return=False):
    with tempfile.TemporaryDirectory(dir="/dev/shm",prefix="altnet-air-") as temp:
        pair=Path(temp)
        subprocess.run(["/usr/bin/openssl","req","-x509","-newkey","ed25519","-nodes","-days","1",
                        "-subj","/CN=AltNet Air","-addext","basicConstraints=critical,CA:FALSE",
                        "-addext","keyUsage=critical,digitalSignature","-addext","extendedKeyUsage=serverAuth,clientAuth",
                        "-keyout",str(pair/"key"),"-out",str(pair/"cert")],capture_output=True,check=True,timeout=5)
        der=ssl.PEM_cert_to_DER_cert((pair/"cert").read_text())
        def context(server, client_cert, protocol):
            ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
            ctx.minimum_version=ctx.maximum_version=ssl.TLSVersion.TLSv1_3
            ctx.check_hostname=False
            ctx.verify_mode=ssl.CERT_REQUIRED if client_cert or not server else ssl.CERT_NONE
            ctx.verify_flags |= getattr(ssl,"VERIFY_X509_PARTIAL_CHAIN",0)
            ctx.load_cert_chain(pair/"cert",pair/"key")
            ctx.set_alpn_protocols([protocol])
            if server:ctx.num_tickets=0
            return ctx
        primary = der, context(host,False,CALLBACK), context(host,True,CALLBACK)
        return (*primary,context(not host,True,RETURN_MEDIA)) if with_return else primary


def pin(writer, expected):
    tls=writer.get_extra_info("ssl_object")
    if tls is None or not hmac.compare_digest(tls.getpeercert(binary_form=True),expected):
        raise ValueError("Ключ участника изменился")


async def dial_onion(proxy, host, port, isolation):
    reader, writer = await tor_stream(host.encode("ascii"), isolation,
                                      asyncio.open_unix_connection(str(proxy)), port)
    try:
        # TLS начинает гость. Между ответом SOCKS и ClientHello данных приложения нет.
        return writer.get_extra_info("socket").dup()
    finally:
        writer.close()
        await writer.wait_closed()


async def timed_dial(proxy,host,port,isolation, *, retry_after=None):
    # Одна медленная попытка не блокирует звонок на весь тайм-аут SOCKS.
    # При восстановлении допускается вторая попытка с той же изоляцией Tor.
    def start():
        return asyncio.create_task(dial_onion(proxy,host,port,isolation))
    first=start()
    pending={first}
    selected=None
    deadline=asyncio.get_running_loop().time()+60
    try:
        if retry_after is not None:
            done,_=await asyncio.wait(pending,timeout=retry_after)
            if not done:pending.add(start())
        while pending:
            done,_=await asyncio.wait(pending,timeout=max(0,deadline-asyncio.get_running_loop().time()),
                                      return_when=asyncio.FIRST_COMPLETED)
            if not done:raise TimeoutError()
            for task in done:
                try:
                    sock=task.result()
                except NETWORK_ERRORS:
                    pending.remove(task)
                    if not pending:raise
                else:
                    selected=task
                    return sock
    finally:
        # asyncio.wait_for в Python 3.10 может поглотить отмену при одновременном
        # ответе SOCKS. Все выданные проигравшим попыткам сокеты нужно закрыть.
        losers=pending-{selected}
        for task in losers:task.cancel()
        for result in await asyncio.gather(*losers,return_exceptions=True):
            if not isinstance(result,BaseException):result.close()


async def reserve_socket(channel):
    loop=asyncio.get_running_loop()
    while True:
        try:
            data,anc,flags,_=channel.recvmsg(1,socket.CMSG_SPACE(array("i").itemsize),socket.MSG_CMSG_CLOEXEC)
            break
        except BlockingIOError:
            ready=loop.create_future()
            loop.add_reader(channel.fileno(),lambda:None if ready.done() else ready.set_result(None))
            try:await ready
            finally:loop.remove_reader(channel.fileno())
    rights=array("i")
    for level,kind,raw in anc:
        if level==socket.SOL_SOCKET and kind==socket.SCM_RIGHTS:
            rights.frombytes(raw[:len(raw)//rights.itemsize*rights.itemsize])
    if data!=b"F" or len(rights)!=1 or flags&socket.MSG_CTRUNC:
        for fd in rights:socket.close(fd)
        raise ConnectionError("Резерв Tor закрыт")
    sock=socket.socket(fileno=rights[0])
    sock.setblocking(False)
    return sock


def negotiated(writer, protocol):
    return writer.get_extra_info("ssl_object").selected_alpn_protocol()==protocol


class Call:
    def __init__(self,voice):
        self.voice=voice
        self.audio=voice.Session()
        self.audio.muted=True
        self.phase="idle"
        self.invite=self.token=self.peer=self.channel=None
        self.return_address=None
        self.return_channel=None
        self.return_inbox=asyncio.Queue(maxsize=1)
        self.redial=None
        self.redial_job=None
        self.reserve_job=None
        self.reserve_status="off"
        self.recovery=asyncio.Event()
        self.leaving=False
        self.hangup_seen=asyncio.Event()
        self.admission_digest=None
        self.servers=[]
        self.handlers=set()
        self.job=None
        self.writer=None
        self.isolation=secrets.token_hex(24).encode("ascii")
        self.established=False
        self.recover_until=None
        self.next_refresh=0
        self.approval=asyncio.Event()

    def state(self):
        state=self.audio.state()
        return {k:state[k] for k in ("muted","localSpeaking","remoteSpeaking")} | {
            "phase":self.phase, "reserve":self.reserve_status, "invite":self.invite, "expires":getattr(self,"until",None)}

    def begin(self,link=None,*,reserve=False):
        if self.job is not None:
            raise ValueError()
        data=unpack(link) if link is not None else None
        self.managed=ENABLE.is_file()
        if reserve:self.reserve_status="unavailable" if self.managed else "preparing"
        self.phase="connecting"
        self.until=data["until"] if data else int(time.time())+LIFETIME
        self.job=asyncio.create_task(self.run(data))

    def expired(self):
        if not self.established:
            return time.time() >= self.until
        return self.recover_until is not None and time.monotonic() >= self.recover_until

    def recovering(self):
        if self.recover_until is None:
            self.recover_until = time.monotonic() + RECOVERY_WINDOW
            self.next_refresh = 0
        self.phase = "reconnecting"
        self.recovery.set()
        self.start_redial()

    def start_redial(self):
        if self.redial and self.return_address and (not self.redial_job or self.redial_job.done()):
            self.redial_job=asyncio.create_task(self.redial())

    async def run(self,data):
        work=asyncio.create_task(self.guest(data) if data else self.host())
        try:
            while not work.done():
                if ENABLE.is_file()!=self.managed or self.expired():
                    raise ValueError()
                if self.channel and select.select([self.channel],[],[],0)[0]:
                    raise OSError()
                if (self.phase=="connected" and self.writer and self.audio.remote.packet_at
                        and time.monotonic()-self.audio.remote.packet_at>8):
                    # Молчание участника тоже даёт служебные кадры. Если пропали
                    # все кадры, закрываем поток даже при зависшей записи звука.
                    self.voice.media_diagnostic(event="media-stalled")
                    self.writer.transport.abort()
                    self.recovering()
                if not data and self.phase=="reconnecting" and self.writer is None:
                    self.start_redial()
                if data and self.phase=="reconnecting" and self.channel and time.monotonic() >= self.next_refresh:
                    self.channel.sendall(b"R")
                    self.next_refresh = time.monotonic() + 30
                await asyncio.wait([work],timeout=.5)
            await work
        except Exception:
            self.phase="error"
        finally:
            work.cancel()
            await asyncio.gather(work,return_exceptions=True)
            if self.reserve_job:
                self.reserve_job.cancel()
                await asyncio.gather(self.reserve_job,return_exceptions=True)
            if self.redial_job:
                self.redial_job.cancel()
                await asyncio.gather(self.redial_job,return_exceptions=True)
            for server in self.servers:server.close()
            for server in self.servers:await server.wait_closed()
            for task in tuple(self.handlers):task.cancel()
            await asyncio.gather(*tuple(self.handlers),return_exceptions=True)
            if not self.return_inbox.empty():
                self.return_inbox.get_nowait()[1].close()
            if self.return_channel:self.return_channel.close()
            if self.channel:self.channel.close()
            self.audio.mute(True)
            self.invite=self.token=self.peer=self.admission_digest=None
            self.redial=self.return_address=None
            self.reserve_status="off"
            if self.phase!="error":self.phase="ended"

    async def host(self):
        cert,enroll,media,reverse=contexts(True,with_return=True)
        host,self.channel,listeners=await asyncio.to_thread(lease,self.managed,RUNTIME)
        finished=asyncio.Event()
        async def stream(reader,writer,returning=False,reserved=False):
            if self.phase not in ("accepted","reconnecting") or self.writer or self.expired():
                return
            pin(writer,self.peer)
            self.writer=writer
            try:
                if returning:
                    if not negotiated(writer,RETURN_MEDIA):
                        raise ConnectionError("Собеседник не подтвердил обратный канал")
                elif negotiated(writer,CALLBACK):
                    raw=await asyncio.wait_for(reader.readexactly(len(NO_RETURN)),12)
                    address=onion_address(raw.decode("ascii")) if raw!=NO_RETURN else None
                    if self.established and address!=self.return_address:
                        raise ValueError("Изменился обратный адрес комнаты")
                    self.return_address=address
                if not returning and self.redial_job and not self.redial_job.done():
                    self.redial_job.cancel()
                writer.write(b"M\x00\x00" if returning else b"M")
                await writer.drain()
                await self.media_session(reader,writer,"reserve" if reserved else "return" if returning else "primary")
            except self.voice.PeerHungUp:
                finished.set()
            except NETWORK_ERRORS:
                if self.established:self.recovering()
                else:self.phase="accepted"
            except Exception:
                self.phase="error"
                finished.set()
            finally:
                self.writer=None

        async def redial():
            while self.phase=="reconnecting" and not self.expired() and not finished.is_set():
                try:
                    reader,writer=await self.connect(self.return_address,443,reverse,self.peer)
                    try:await stream(reader,writer,returning=True)
                    finally:writer.close()
                except (ValueError,ssl.SSLCertVerificationError):
                    self.redial=None
                    return
                except NETWORK_ERRORS:
                    pass
                await asyncio.sleep(.5)
        async def reserve():
            loop=asyncio.get_running_loop()
            try:
                # Только после принятия и только на проверенном адресе. Первое
                # соединение даёт брокеру цепочку, с которой разрешено взять guard.
                async def broker(version):
                    channel=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
                    channel.setblocking(False)
                    try:
                        await loop.sock_connect(channel,SYSTEM_BROKER)
                        if struct.unpack("3i",channel.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1]!=0:
                            raise PermissionError("Неизвестный владелец службы Tor")
                        await loop.sock_sendall(channel,b"ANONYMOUS-RESERVE/"+version+b" "+self.return_address.encode()+b" "+self.isolation+b"\n")
                        return channel
                    except BaseException:
                        channel.close()
                        raise
                self.voice.media_diagnostic(event="standby-request")
                channel=await broker(b"2")
                try:
                    _,proof=await refresh_during(self.connect(self.return_address,443,reverse,self.peer),
                        lambda:request_missing(False,RUNTIME,self.return_address))
                    self.voice.media_diagnostic(event="standby-proof")
                    try:
                        try:
                            await loop.sock_sendall(channel,b"A")
                            accepted=await asyncio.wait_for(loop.sock_recv(channel,1),8)==b"P"
                        except (OSError,asyncio.TimeoutError):
                            accepted=False
                        if not accepted:
                            # Старый брокер или другой первый узел у принятого потока.
                            channel.close()
                            self.voice.media_diagnostic(event="standby-fallback")
                            channel=await broker(b"1")
                            if await asyncio.wait_for(loop.sock_recv(channel,1),8)!=b"P":return
                    finally:proof.close()
                    if await loop.sock_recv(channel,1)!=b"W":return
                    self.voice.media_diagnostic(event="standby-confirmed")
                    self.reserve_status="ready"
                    while not finished.is_set():
                        recovery=asyncio.create_task(self.recovery.wait())
                        eof=asyncio.create_task(loop.sock_recv(channel,1))
                        try:
                            done,_=await asyncio.wait((recovery,eof),return_when=asyncio.FIRST_COMPLETED)
                            if eof in done:return
                        finally:
                            for t in (recovery,eof):t.cancel()
                            await asyncio.gather(recovery,eof,return_exceptions=True)
                        if self.phase!="reconnecting":
                            self.recovery.clear()
                            continue
                        await loop.sock_sendall(channel,b"D")
                        sock=await reserve_socket(channel)
                        self.voice.media_diagnostic(event="reserve-onion-stream")
                        try:
                            r,w=await asyncio.open_connection(sock=sock,ssl=reverse,server_hostname="",ssl_handshake_timeout=10)
                        except BaseException:
                            sock.close()
                            raise
                        try:
                            pin(w,self.peer)
                            self.voice.media_diagnostic(event="reserve-pinned-tls")
                            await stream(r,w,returning=True,reserved=True)
                        finally:w.close()
                        await asyncio.sleep(.2)
                finally:channel.close()
            except (OSError,ValueError,RuntimeError,asyncio.IncompleteReadError):
                pass
            finally:self.reserve_status="unavailable"
        self.prepare_reserve=reserve
        self.redial=redial
        async def accept(reader,writer,join):
            if len(self.handlers)>=8:
                writer.close()
                return
            task=asyncio.current_task()
            self.handlers.add(task)
            try:
                if join:
                    item=json.loads(await asyncio.wait_for(reader.readline(),30))
                    if not self.accept_enrollment(item,media):
                        writer.write(b"D")
                        await writer.drain()
                        return
                    reverse.load_verify_locations(cadata=ssl.DER_cert_to_PEM_cert(self.peer))
                    await self.approval.wait()
                    writer.write(b"A")
                    await writer.drain()
                else:
                    await stream(reader,writer)
            except (OSError,ValueError,TypeError,asyncio.IncompleteReadError,RuntimeError):
                pass
            finally:
                writer.close()
                self.handlers.discard(task)
        try:
            for i,(sock,ctx) in enumerate(zip(listeners,(enroll,media))):
                self.servers.append(await asyncio.start_server(lambda r,w,join=(i==0):accept(r,w,join),
                    sock=sock,ssl=ctx,ssl_handshake_timeout=8,limit=4096))
        except BaseException:
            for sock in listeners:sock.close()
            raise
        self.token=encode(secrets.token_bytes(32))
        self.invite=PREFIX+encode(json.dumps({"v":1,"host":host,"cert":encode(cert),"token":self.token,
                                "until":self.until},separators=(",",":")).encode())
        self.phase="waiting"
        await finished.wait()

    def accept_enrollment(self,item,media):
        if (time.time() >= self.until or not isinstance(item,dict) or set(item)!={"token","cert"}
                or not isinstance(item["token"],str) or len(item["token"])!=43):
            return False
        peer=decode(item["cert"])
        if not 128 <= len(peer) <= 1152:
            return False
        digest=hashlib.sha256(item["token"].encode("ascii")).digest()
        if self.phase=="waiting" and hmac.compare_digest(item["token"],self.token):
            media.load_verify_locations(cadata=ssl.DER_cert_to_PEM_cert(peer))
            self.admission_digest=digest
            self.peer=peer
            self.invite=self.token=None
            self.phase="incoming"
            return True
        # Повторная доставка того же запроса после утраты ответа. Решение хозяина остаётся прежним.
        return (self.phase in ("incoming","accepted") and self.admission_digest is not None
                and hmac.compare_digest(peer,self.peer) and hmac.compare_digest(digest,self.admission_digest))

    async def connect(self,host,port,ctx,expected):
        delay = .5
        while not self.expired() and ENABLE.is_file()==self.managed:
            sock = None
            writer = None
            try:
                proxy = RUNTIME/"socks" if self.managed else Path("/run/tor/socks")
                sock = await timed_dial(proxy,host,port,self.isolation,retry_after=8 if self.established else None)
                if self.established:self.voice.media_diagnostic(event="recovery-onion-stream")
                sock.setblocking(False)
                reader,writer=await asyncio.open_connection(sock=sock,ssl=ctx,server_hostname="",ssl_handshake_timeout=12)
                sock = None
                try:
                    pin(writer,expected)
                except BaseException:
                    writer.close()
                    raise
                if self.established:self.voice.media_diagnostic(event="recovery-pinned-tls")
                return reader,writer
            except ssl.SSLCertVerificationError:
                raise
            except (FileNotFoundError,ConnectionRefusedError):
                # Пока локальный Tor запускается, проверяем только его Unix-сокет.
                await asyncio.sleep(.5 if self.established else delay)
                delay = min(4,delay*2)
            except NETWORK_ERRORS:
                await asyncio.sleep(delay)
                delay = min(4,delay*2)
            finally:
                if sock is not None:sock.close()
        raise TimeoutError()

    async def open_return(self,ctx,peer):
        try:
            address,self.return_channel,listeners=await asyncio.to_thread(lease,self.managed,RUNTIME,return_only=True)
        except (OSError,ValueError,RuntimeError):
            return
        async def accept(reader,writer):
            task=asyncio.current_task()
            if len(self.handlers)>=2:
                writer.close()
                return
            self.handlers.add(task)
            try:
                pin(writer,peer)
                if not negotiated(writer,RETURN_MEDIA) or not self.established:return
                # После проверки сертификата можно подтвердить готовность пустым
                # кадром. Захват и воспроизведение открываются только после M.
                writer.write(b"\x00\x00")
                await writer.drain()
                if await asyncio.wait_for(reader.readexactly(1),10)!=b"M" or self.return_inbox.full():return
                self.return_inbox.put_nowait((reader,writer))
                writer=None  # Владение переходит единственному потребителю голосового канала.
                if self.writer and self.phase=="connected":
                    self.writer.transport.abort()
            except (ValueError,OSError,asyncio.TimeoutError,asyncio.IncompleteReadError):
                pass
            finally:
                if writer is not None:writer.close()
                self.handlers.discard(task)
        try:
            self.servers.append(await asyncio.start_server(accept,sock=listeners[0],ssl=ctx,ssl_handshake_timeout=8))
            self.return_address=address
        except BaseException as exc:
            listeners[0].close()
            self.return_channel.close()
            self.return_channel=None
            if not isinstance(exc,OSError):raise

    async def guest_media(self,host,media,peer):
        async def primary():
            reader,writer=await self.connect(host,443,media,peer)
            try:
                if negotiated(writer,CALLBACK):
                    writer.write(self.return_address.encode("ascii") if self.return_address else NO_RETURN)
                    await writer.drain()
                if await asyncio.wait_for(reader.readexactly(1),12)!=b"M":raise ValueError()
                return reader,writer
            except BaseException:
                writer.close()
                raise
        if not self.established or not self.return_address:
            reader,writer=await primary()
            return reader,writer,"primary"
        direct=asyncio.create_task(primary())
        callback=asyncio.create_task(self.return_inbox.get())
        selected=None
        try:
            done,_=await asyncio.wait((direct,callback),return_when=asyncio.FIRST_COMPLETED)
            selected=callback if callback in done else direct
            reader,writer=selected.result()
            return reader,writer,"return" if selected is callback else "primary"
        finally:
            for task in (direct,callback):
                if task is not selected:
                    task.cancel()
                    result,=await asyncio.gather(task,return_exceptions=True)
                    if isinstance(result,tuple):result[1].close()

    async def guest(self,data):
        self.channel=await asyncio.to_thread(watch_policy,self.managed,RUNTIME,data["host"])
        cert,enroll,media,reverse=contexts(False,with_return=True)
        peer=decode(data["cert"])
        for ctx in (enroll,media,reverse):ctx.load_verify_locations(cadata=ssl.DER_cert_to_PEM_cert(peer))
        admission=json.dumps({"token":data.pop("token"),"cert":encode(cert)}).encode()+b"\n"
        while not self.expired():
            reader,writer=await refresh_during(self.connect(data["host"],80,enroll,peer),
                lambda:request_missing(self.managed,RUNTIME,data["host"]))
            try:
                writer.write(admission)
                await writer.drain()
                self.phase="ringing"
                if await reader.readexactly(1)!=b"A":raise ValueError()
                if negotiated(writer,CALLBACK):
                    await self.open_return(reverse,peer)
                break
            except NETWORK_ERRORS:
                self.phase="connecting"
            finally:
                writer.close()
            await asyncio.sleep(.5)
        del admission
        while not self.expired():
            writer=None
            try:
                reader,writer,route=await self.guest_media(data["host"],media,peer)
                self.writer=writer
                await self.media_session(reader,writer,route)
            except self.voice.PeerHungUp:
                return
            except NETWORK_ERRORS:
                if self.established:
                    self.recovering()
                else:
                    self.phase="accepted"
            finally:
                self.writer=None
                if writer:writer.close()
            await asyncio.sleep(.5)
        raise TimeoutError()

    async def media_session(self,reader,writer,route):
        first=await self.voice.resume_audio(reader,writer)
        self.admission_digest=None
        self.voice.media_diagnostic(event="anonymous-"+route)
        self.established=True
        self.audio.remote.packet_received()
        self.recovery.clear()
        if self.reserve_status=="preparing" and self.reserve_job is None:
            if self.return_address:self.reserve_job=asyncio.create_task(self.prepare_reserve())
            else:self.reserve_status="unavailable"
        self.recover_until=None
        self.phase="connected"
        await self.talk(reader,writer,first)
        raise ConnectionError("Поток закрыт")

    async def talk(self,reader,writer,first):
        codec=self.voice.Opus()
        tasks=[]
        try:
            self.audio.devices=self.voice.Pulse()
            tasks=[asyncio.create_task(self.audio.send(writer,codec)),asyncio.create_task(self.audio.receive(reader,codec,first_packet=first,allow_hangup=True))]
            done,_=await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
            # При одновременном завершении сначала читаем решение собеседника.
            for task in reversed(tasks):
                if task in done:task.result()
        except self.voice.PeerHungUp:
            self.hangup_seen.set()
            if not self.leaving:
                self.audio.mute(True)
                try:
                    writer.write(b"\xff\xff")
                    await asyncio.wait_for(writer.drain(),.5)
                except (OSError,RuntimeError,asyncio.TimeoutError):
                    pass
            raise
        except NETWORK_ERRORS:
            writer.transport.abort()
            self.recovering()
            raise
        finally:
            for task in tasks:task.cancel()
            devices,self.audio.devices=self.audio.devices,None
            if devices:devices.close()
            await asyncio.gather(*tasks,return_exceptions=True)
            self.audio.local.reset()
            self.audio.remote.reset()
            self.audio.noise.reset()
            codec.close()

    async def close(self):
        self.audio.mute(True)
        self.leaving=True
        if self.writer and self.phase=="connected":
            try:
                self.writer.write(b"\xff\xff")
                await asyncio.wait_for(self.writer.drain(),.3)
                # Остаёмся владельцем onion-службы, пока BYE идёт по сети.
                await asyncio.wait_for(self.hangup_seen.wait(),3)
            except (OSError, RuntimeError, asyncio.TimeoutError):
                pass
        if self.job:
            self.job.cancel()
            await asyncio.gather(self.job,return_exceptions=True)
        self.phase="ended"


async def serve(voice):
    call=Call(voice)
    loop=asyncio.get_running_loop()
    owner=asyncio.current_task()
    for sig in (signal.SIGINT,signal.SIGTERM):loop.add_signal_handler(sig,owner.cancel)
    reader=asyncio.StreamReader(limit=8192)
    pipe,_=await loop.connect_read_pipe(lambda:asyncio.StreamReaderProtocol(reader),sys.stdin.buffer)
    try:
        while line:=await reader.readline():
            try:
                msg=json.loads(line)
                op=msg["op"]
                arg=msg.get("arg")
                if op=="anonCreate" and (arg is None or type(arg) is bool):call.begin(reserve=arg is True)
                elif op=="anonJoin" and isinstance(arg,str):call.begin(arg)
                elif op=="anonApprove" and call.phase=="incoming":
                    call.phase="accepted"
                    call.approval.set()
                elif (op in ("anonMicOn","anonMicOff") and call.phase=="connected" or
                      op=="anonMicOff" and call.phase=="reconnecting"):
                    call.audio.mute(op=="anonMicOff")
                elif op=="anonLeave":await call.close()
                elif op!="anonPoll":raise ValueError()
                result={"value":call.state()}
            except (KeyError,TypeError,ValueError):
                result={"error":"Действие недоступно или приглашение недействительно."}
            print(json.dumps(result,ensure_ascii=False),flush=True)
    finally:
        pipe.close()
        await call.close()
