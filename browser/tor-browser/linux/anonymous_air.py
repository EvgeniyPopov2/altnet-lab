"""Два участника Эфира через Tor. Учётная запись и карточки устройств не используются."""
import asyncio
import base64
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

from anonymous_onion import lease
from bridge_runtime import ENABLE, RUNTIME
from site_onion import connect_onion, onion_address

PREFIX = "altnet-air://join#"
LIFETIME = 300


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


class Call:
    def __init__(self,voice):
        self.voice=voice
        self.audio=voice.Session()
        self.audio.muted=True
        self.phase="idle"
        self.invite=self.token=self.peer=self.channel=None
        self.servers=[]
        self.handlers=set()
        self.job=None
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

    async def run(self,data):
        work=asyncio.create_task(self.guest(data) if data else self.host())
        try:
            while not work.done():
                if ENABLE.is_file()!=self.managed or (self.phase!="connected" and time.time()>=self.until):
                    raise ValueError()
                if self.channel and select.select([self.channel],[],[],0)[0]:
                    raise OSError()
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
            self.invite=self.token=self.peer=None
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
            owns_slot=False
            try:
                if join:
                    line=await asyncio.wait_for(reader.readline(),8)
                    item=json.loads(line)
                    if (self.phase!="waiting" or time.time()>=self.until or not isinstance(item,dict)
                            or set(item)!={"token","cert"} or not isinstance(item["token"],str)
                            or not hmac.compare_digest(item["token"],self.token)):
                        return
                    peer=decode(item["cert"])
                    if not 128<=len(peer)<=1152:return
                    media.load_verify_locations(cadata=ssl.DER_cert_to_PEM_cert(peer))
                    self.peer=peer
                    self.invite=self.token=None
                    self.phase="incoming"
                    owns_slot=True
                    await self.approval.wait()
                    writer.write(b"A")
                    await writer.drain()
                    owns_slot=False
                else:
                    if self.phase!="accepted" or time.time()>=self.until:return
                    pin(writer,self.peer)
                    self.phase="connected"
                    owns_slot=True
                    writer.write(b"M")
                    await writer.drain()
                    await self.talk(reader,writer)
            except (OSError,ValueError,TypeError,asyncio.IncompleteReadError,RuntimeError):
                pass
            finally:
                if owns_slot:finished.set()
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

    async def connect(self,host,port,ctx,expected):
        while time.time()<self.until and ENABLE.is_file()==self.managed:
            try:
                sock=await asyncio.to_thread(connect_onion,RUNTIME/"socks" if self.managed else Path("/run/tor/socks"),host,port)
            except OSError:
                await asyncio.sleep(1)
                continue
            try:
                sock.setblocking(False)
                reader,writer=await asyncio.open_connection(sock=sock,ssl=ctx,server_hostname="",ssl_handshake_timeout=12)
            except BaseException:
                sock.close()
                raise
            try:pin(writer,expected)
            except BaseException:
                writer.close()
                raise
            return reader,writer
        raise TimeoutError()

    async def guest(self,data):
        cert,enroll,media=contexts(False)
        peer=decode(data["cert"])
        for ctx in (enroll,media):ctx.load_verify_locations(cadata=ssl.DER_cert_to_PEM_cert(peer))
        reader,writer=await self.connect(data["host"],80,enroll,peer)
        try:
            writer.write(json.dumps({"token":data["token"],"cert":encode(cert)}).encode()+b"\n")
            await writer.drain()
            self.phase="ringing"
            if await reader.readexactly(1)!=b"A":raise ValueError()
        finally:writer.close()
        reader,writer=await self.connect(data["host"],443,media,peer)
        try:
            if await reader.readexactly(1)!=b"M":raise ValueError()
            self.phase="connected"
            await self.talk(reader,writer)
        finally:writer.close()

    async def talk(self,reader,writer):
        codec=self.voice.Opus()
        tasks=[]
        try:
            self.audio.devices=self.voice.Pulse()
            tasks=[asyncio.create_task(self.audio.send(writer,codec)),asyncio.create_task(self.audio.receive(reader,codec))]
            done,_=await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
            for task in done:task.result()
        finally:
            for task in tasks:task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
            self.audio.mute(True)
            if self.audio.devices:self.audio.devices.close()
            self.audio.devices=None
            codec.close()

    async def close(self):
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
                elif op in ("anonMicOn","anonMicOff") and call.phase=="connected":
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
