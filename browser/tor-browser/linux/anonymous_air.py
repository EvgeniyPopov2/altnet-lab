"""Два участника Эфира через Tor. Учётная запись и карточки устройств не используются."""
import asyncio
import base64
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets
import select
import signal
import ssl
import subprocess
import sys
import tempfile
import time

from anonymous_onion import lease, watch_policy
from onion_proxy import tor_stream
from bridge_runtime import ENABLE, RUNTIME
from site_onion import onion_address

PREFIX = "altnet-air://join#"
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


def contexts(host):
    with tempfile.TemporaryDirectory(dir="/dev/shm",prefix="altnet-air-") as temp:
        pair=Path(temp)
        subprocess.run(["/usr/bin/openssl","req","-x509","-newkey","ed25519","-nodes","-days","1",
                        "-subj","/CN=AltNet Air","-addext","basicConstraints=critical,CA:FALSE",
                        "-addext","keyUsage=critical,digitalSignature","-addext","extendedKeyUsage=serverAuth,clientAuth",
                        "-keyout",str(pair/"key"),"-out",str(pair/"cert")],capture_output=True,check=True,timeout=5)
        der=ssl.PEM_cert_to_DER_cert((pair/"cert").read_text())
        def context(client_cert):
            ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if host else ssl.PROTOCOL_TLS_CLIENT)
            ctx.minimum_version=ctx.maximum_version=ssl.TLSVersion.TLSv1_3
            ctx.check_hostname=False
            ctx.verify_mode=ssl.CERT_REQUIRED if client_cert or not host else ssl.CERT_NONE
            ctx.verify_flags |= getattr(ssl,"VERIFY_X509_PARTIAL_CHAIN",0)
            ctx.load_cert_chain(pair/"cert",pair/"key")
            if host:ctx.num_tickets=0
            return ctx
        return der,context(False),context(True)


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


class Call:
    def __init__(self,voice):
        self.voice=voice
        self.audio=voice.Session()
        self.audio.muted=True
        self.phase="idle"
        self.invite=self.token=self.peer=self.channel=None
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
            "phase":self.phase, "invite":self.invite, "expires":getattr(self,"until",None)}

    def begin(self,link=None):
        if self.job is not None:
            raise ValueError()
        data=unpack(link) if link is not None else None
        self.managed=ENABLE.is_file()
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

    async def run(self,data):
        work=asyncio.create_task(self.guest(data) if data else self.host())
        try:
            while not work.done():
                if ENABLE.is_file()!=self.managed or self.expired():
                    raise ValueError()
                if self.channel and select.select([self.channel],[],[],0)[0]:
                    raise OSError()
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
            for server in self.servers:server.close()
            for server in self.servers:await server.wait_closed()
            for task in tuple(self.handlers):task.cancel()
            await asyncio.gather(*tuple(self.handlers),return_exceptions=True)
            if self.channel:self.channel.close()
            self.audio.mute(True)
            self.invite=self.token=self.peer=self.admission_digest=None
            if self.phase!="error":self.phase="ended"

    async def host(self):
        cert,enroll,media=contexts(True)
        host,self.channel,listeners=await asyncio.to_thread(lease,self.managed,RUNTIME)
        finished=asyncio.Event()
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
                    await self.approval.wait()
                    writer.write(b"A")
                    await writer.drain()
                else:
                    if self.phase not in ("accepted","reconnecting") or self.writer or self.expired():return
                    pin(writer,self.peer)
                    self.writer=writer
                    try:
                        writer.write(b"M")
                        await writer.drain()
                        await self.media_session(reader,writer)
                    except self.voice.PeerHungUp:
                        finished.set()
                    except NETWORK_ERRORS:
                        if self.established:
                            self.recovering()
                        else:
                            self.phase="accepted"
                    except Exception:
                        self.phase="error"
                        finished.set()
                    finally:
                        self.writer=None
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
                sock = await asyncio.wait_for(dial_onion(proxy,host,port,self.isolation),60)
                sock.setblocking(False)
                reader,writer=await asyncio.open_connection(sock=sock,ssl=ctx,server_hostname="",ssl_handshake_timeout=12)
                sock = None
                try:
                    pin(writer,expected)
                except BaseException:
                    writer.close()
                    raise
                return reader,writer
            except ssl.SSLCertVerificationError:
                raise
            except NETWORK_ERRORS:
                await asyncio.sleep(delay)
                delay = min(4,delay*2)
            finally:
                if sock is not None:sock.close()
        raise TimeoutError()

    async def guest(self,data):
        self.channel=await asyncio.to_thread(watch_policy,self.managed,RUNTIME,data["host"])
        cert,enroll,media=contexts(False)
        peer=decode(data["cert"])
        for ctx in (enroll,media):ctx.load_verify_locations(cadata=ssl.DER_cert_to_PEM_cert(peer))
        admission=json.dumps({"token":data.pop("token"),"cert":encode(cert)}).encode()+b"\n"
        while not self.expired():
            reader,writer=await self.connect(data["host"],80,enroll,peer)
            try:
                writer.write(admission)
                await writer.drain()
                self.phase="ringing"
                if await reader.readexactly(1)!=b"A":raise ValueError()
                break
            except NETWORK_ERRORS:
                self.phase="connecting"
            finally:
                writer.close()
            await asyncio.sleep(.5)
        del admission
        while not self.expired():
            reader,writer=await self.connect(data["host"],443,media,peer)
            self.writer=writer
            try:
                if await asyncio.wait_for(reader.readexactly(1),8)!=b"M":raise ValueError()
                await self.media_session(reader,writer)
            except self.voice.PeerHungUp:
                return
            except NETWORK_ERRORS:
                if self.established:
                    self.recovering()
                else:
                    self.phase="accepted"
            finally:
                self.writer=None
                writer.close()
            await asyncio.sleep(.5)
        raise TimeoutError()

    async def media_session(self,reader,writer):
        first=await self.voice.resume_audio(reader,writer)
        self.admission_digest=None
        self.established=True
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
            for task in done:task.result()
        finally:
            for task in tasks:task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
            self.audio.local.reset()
            self.audio.remote.reset()
            self.audio.noise.reset()
            if self.audio.devices:self.audio.devices.close()
            self.audio.devices=None
            codec.close()

    async def close(self):
        self.audio.mute(True)
        if self.writer and self.phase=="connected":
            try:
                self.writer.write(b"\xff\xff")
                await asyncio.wait_for(self.writer.drain(),.3)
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
                if op=="anonCreate":call.begin()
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
