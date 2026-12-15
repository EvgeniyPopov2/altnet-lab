"""Отдельный Tor для одного уже открытого onion-пира. Владение привязано к Unix-соединению."""
import asyncio
import base64
from contextlib import contextmanager, ExitStack
from functools import lru_cache
import hashlib
import json
import subprocess
import tempfile

from cryptography.fernet import Fernet, InvalidToken
import ipaddress
import os
from pathlib import Path
import re
import runpy
import secrets
import shutil
import socket
import struct
import sys
import time


HERE = Path(__file__).resolve().parent
command = runpy.run_path(str(HERE/"bridge_tor.py"))["command"]
tor_stream = runpy.run_path(str(HERE/"onion_proxy.py"))["tor_stream"]
SYSTEM = Path("/run/tor")


def event(message):
    print("AltNet-Air-Tor " + message, file=sys.stderr, flush=True)


@contextmanager
def controller(root):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(3)
        sock.connect(str(root/"control"))
        with sock.makefile("rwb",buffering=0) as stream:
            command(stream,b"AUTHENTICATE "+(root/"control.authcookie").read_bytes().hex().encode())
            yield sock, stream


TICKET_LIFETIME = 7 * 24 * 3600
DEFAULTS = Path("/usr/share/tor/tor-service-defaults-torrc")
DAEMON_ARGS = "/usr/bin/tor --defaults-torrc /usr/share/tor/tor-service-defaults-torrc -f /etc/tor/torrc --RunAsDaemon 0"


def policy_digest(rows):
    network = []
    for row in rows:
        if not row or row in ("config-text=", "OK"):
            continue
        name, sep, value = row.partition(" ")
        if not sep or name not in {"Bridge", "ClientTransportPlugin", "UseBridges", "RunAsDaemon",
                                    "HiddenServicePort", "HiddenServiceDir", "HiddenServiceVersion"}:
            raise ValueError("Неизвестная политика Tor")
        if name in ("Bridge", "ClientTransportPlugin", "UseBridges"):
            network.append(row)
    return hashlib.sha256("\n".join(network).encode()).hexdigest()


def parsed_torrc():
    output = subprocess.check_output(["/usr/bin/tor","--dump-config","short"],cwd="/",text=True,
                                     stderr=subprocess.DEVNULL,timeout=5)
    return policy_digest(output.splitlines())


@lru_cache(maxsize=1)
def plain_torrc_digest(contents, defaults):
    # Оба файла без включений полностью определяют входные данные для разбора.
    digest=parsed_torrc()
    if Path("/etc/tor/torrc").read_bytes()!=contents or DEFAULTS.read_bytes()!=defaults:
        raise ValueError("Настройки Tor изменились во время проверки")
    return digest


def disk_policy():
    # Сверяем параметры службы и разбор torrc самим Tor, включая %include.
    # Пользовательские параметры транспорта из defaults требуют живого контроллера.
    args = subprocess.check_output(["systemctl","show","--value","-p","ExecStart","tor@default"],
                                   text=True,timeout=4)
    if "argv[]="+DAEMON_ARGS+" ;" not in args:
        raise ValueError("Неизвестные параметры службы Tor")
    allowed = {"DataDirectory","PidFile","RunAsDaemon","User","Log","SocksPort","ControlSocket",
               "ControlSocketsGroupWritable","CookieAuthentication","CookieAuthFile","CookieAuthFileGroupReadable"}
    defaults = DEFAULTS.read_bytes()
    for line in defaults.decode().splitlines():
        parts = line.split("#",1)[0].split()
        if parts and parts[0] not in allowed:
            raise ValueError("Неизвестные настройки службы Tor")
    contents=Path("/etc/tor/torrc").read_bytes()
    includes=any(b"%" in line for line in contents.splitlines() if not line.lstrip().startswith(b"#"))
    digest=parsed_torrc() if includes else plain_torrc_digest(contents, defaults)
    return [digest, hashlib.sha256(defaults).hexdigest()]


def ticket_cipher():
    state = Path(os.environ["STATE_DIRECTORY"])
    key = state / "ticket.key"
    if not key.exists():
        with tempfile.NamedTemporaryFile(dir=state) as tmp:
            tmp.write(Fernet.generate_key())
            tmp.flush()
            try:
                os.link(tmp.name,key)
            except FileExistsError:
                pass
    return Fernet(key.read_bytes())


def issue_ticket(uid, host, stream):
    stamp = disk_policy()
    effective=command(stream,b"GETINFO config-text").decode().splitlines()
    if policy_digest(effective) != stamp[0]:
        raise ValueError("Политика работающего Tor отличается от сохранённой")
    options = policy(stream,host,effective)
    body = json.dumps([uid,host,stamp,options],separators=(",",":")).encode()
    token = ticket_cipher().encrypt(body)
    if len(token)>8192:
        raise ValueError("Слишком большая политика Tor")
    return token


def restore_policy(uid, host, token):
    owner, endpoint, stamp, options = json.loads(ticket_cipher().decrypt(token,ttl=TICKET_LIFETIME))
    if (owner,endpoint)!=(uid,host) or disk_policy()!=stamp:
        raise ValueError("Разрешение резерва устарело")
    return stamp, options


def live_policy(stamp):
    try:
        with controller(SYSTEM) as (_,stream):
            return policy_digest(command(stream,b"GETINFO config-text").decode().splitlines()) == stamp[0]
    except (FileNotFoundError,ConnectionRefusedError):
        state=subprocess.check_output(["systemctl","show","--value","-p","ActiveState","tor@default"],
                                      text=True,timeout=4).strip()
        return state in ("inactive","failed")


async def watch_policy(stamp):
    while True:
        await asyncio.sleep(3)
        try:
            if await asyncio.to_thread(disk_policy)!=stamp or not await asyncio.to_thread(live_policy,stamp):
                return
        except (OSError,ValueError,RuntimeError,subprocess.SubprocessError):
            return


def policy(stream, host, effective=None, *, media_tag=None, preparing=False):
    # Любая неизвестная настройка маршрута, прокси или транспорта оставляет
    # звонок на системном Tor. Настройки входящей onion-службы ему не нужны.
    text = effective if effective is not None else command(stream,b"GETINFO config-text").decode().splitlines()
    settings = {}
    for row in text:
        if row in ("config-text=", "OK", ""):
            continue
        key, sep, value = row.partition(" ")
        if not sep or key not in {"Bridge","ClientTransportPlugin","UseBridges","RunAsDaemon",
                                  "HiddenServiceDir","HiddenServicePort","HiddenServiceVersion"}:
            raise ValueError("Неподдерживаемая политика Tor")
        settings.setdefault(key, []).append(value)
    streams = command(stream,b"GETINFO stream-status").decode().splitlines()
    ids = {p[2] for row in streams if len(p:=row.split())>=4 and p[1]=="SUCCEEDED" and p[3]==host+(":443" if media_tag is not None else ":17907")}
    circuits=None
    if media_tag is not None:
        if not re.fullmatch(r"[a-f0-9]{48}",media_tag):raise ValueError("Неизвестная изоляция комнаты")
        circuits=command(stream,b"GETINFO circuit-status").decode().splitlines()
        matching={p[0] for row in circuits if len(p:=row.split())>=4
                  and p[1]=="BUILT" and "PURPOSE=HS_CLIENT_REND" in p
                  and f'SOCKS_USERNAME="{media_tag}"' in p
                  and "REND_QUERY="+host.removesuffix(".onion") in p}
        # Пока Tor договаривается о встрече, разрешён только запуск Tor на
        # первом узле этой цепочки. Выдача потока требует повторной строгой проверки.
        if preparing and not ids:
            if len(matching)!=1:raise LookupError("Ожидание цепочки комнаты")
            ids=matching
        else:
            ids.intersection_update(matching)
    if not ids:
        raise ValueError("Нет активного подписанного входа")
    if settings.get("UseBridges") == ["1"]:
        plugins = settings.get("ClientTransportPlugin",[])
        bridges = settings.get("Bridge",[])
        if (plugins != ["obfs4 exec /usr/bin/obfs4proxy"] or not bridges or
                not all(re.fullmatch(r"obfs4 [^\s]+ [a-fA-F0-9]{40} cert=[A-Za-z0-9+/=]+ iat-mode=[012]",b) for b in bridges)):
            raise ValueError("Неподдерживаемый транспорт моста")
        if media_tag is not None:
            guards={p[2][1:41].upper() for row in circuits if len(p:=row.split())>=4 and p[0] in ids
                    and re.match(r"^\$[a-fA-F0-9]{40}[=~,]",p[2])}
            bridges=[b for b in bridges if b.split()[2].upper() in guards]
            if not bridges:raise ValueError("Активный мост гостя не подтверждён")
        return ["UseBridges 1","ClientTransportPlugin "+plugins[0],*("Bridge "+b for b in bridges)]
    if settings.get("UseBridges",["0"])!=["0"] or "Bridge" in settings or "ClientTransportPlugin" in settings:
        raise ValueError("Неоднозначная политика Tor")
    active, other = set(),set()
    if circuits is None:circuits=command(stream,b"GETINFO circuit-status").decode().splitlines()
    for row in circuits:
        p=row.split()
        if (len(p)>=4 and p[1]=="BUILT" and "," in p[2] and "ONEHOP_TUNNEL" not in row
                and (p[0] in ids or {"PURPOSE=GENERAL","PURPOSE=CONFLUX_LINKED","PURPOSE=HS_CLIENT_REND"}.intersection(p))
                and re.match(r"^\$[a-fA-F0-9]{40}(?:[=~,]|$)",p[2])):
            (active if p[0] in ids else other).add(p[2][1:41])
    if not active:
        raise ValueError("Не подтверждён входной узел Tor")
    # Если системный Tor уже использует другой guard, резерв предпочитает его.
    for identity in ([] if media_tag is not None else sorted(other-active)) + sorted(active):
        try:
            desc=command(stream,b"GETINFO ns/id/"+identity.encode()).decode().splitlines()
        except RuntimeError:
            continue
        if not any({"s","Guard","Running","Valid"}.issubset(row.split()) for row in desc):
            continue
        for row in desc:
            p=row.split()
            if p[:1]==["r"] and len(p)>=8:
                addr=ipaddress.IPv4Address(p[-3])
                port=int(p[-2])
                if addr.is_global and 0<port<=65535:
                    return ["EntryNodes $"+identity, "StrictNodes 1", "FascistFirewall 1",
                            f"ReachableAddresses accept {addr}:{port}, reject *:*", "ClientUseIPv6 0"]
    raise ValueError("Нет разрешённого входного узла")


def bound_guard_retries(sock):
    # TCP_RTO_MAX_MS is Linux UAPI 44, also on Python builds that predate it.
    # Keep the ordinary kernel policy on earlier kernels and other sockets.
    cap=getattr(socket,"TCP_RTO_MAX_MS",44)
    try:
        previous=sock.getsockopt(socket.IPPROTO_TCP,cap)
        lifetime=sock.getsockopt(socket.IPPROTO_TCP,socket.TCP_USER_TIMEOUT)
        if previous<=2000:
            return True
        if not lifetime:
            sock.setsockopt(socket.IPPROTO_TCP,socket.TCP_USER_TIMEOUT,180000)
        try:
            sock.setsockopt(socket.IPPROTO_TCP,cap,2000)
        except OSError:
            if not lifetime:
                sock.setsockopt(socket.IPPROTO_TCP,socket.TCP_USER_TIMEOUT,0)
            raise
        return True
    except (OSError,AttributeError):
        return False


class GuardLink:
    """Forward the private Tor's encrypted OR connection to its one approved guard."""
    def __init__(self, endpoint):
        address,port=endpoint.rsplit(":",1)
        self.endpoint=endpoint.encode("ascii")
        self.target=(str(ipaddress.IPv4Address(address)),int(port))
        self.auth="air:"+secrets.token_hex(24)
        self.header=b"Basic "+base64.b64encode(self.auth.encode("ascii"))
        self.handlers=set()
        self.links={}
        self.bounded=set()
        self.connecting=0
        self.dials=asyncio.Semaphore(2)
        self.recovering=False
        self.notify=None
        self.on_tcp_return=None
        self.reachable_at=None
        self.prepared=None
        self.prepared_ready=asyncio.Event()

    async def start(self):
        self.server=await asyncio.start_server(self.handle,"127.0.0.1",0,limit=2048,backlog=8)
        port=self.server.sockets[0].getsockname()[1]
        return [f"HTTPSProxy 127.0.0.1:{port}",f"HTTPSProxyAuthenticator {self.auth}"]

    def signal_tcp_return(self):
        if self.recovering and self.reachable_at is None:
            self.reachable_at=time.monotonic()
        if self.on_tcp_return:
            callback,self.on_tcp_return=self.on_tcp_return,None
            callback()

    def take_prepared(self):
        pair,self.prepared=self.prepared,None
        self.prepared_ready.clear()
        if pair is not None:
            source,remote=pair
            if not source.at_eof() and not remote.is_closing():
                return pair
            remote.close()
        return None

    async def connect_or_take(self, timeout):
        dial=asyncio.create_task(asyncio.open_connection(*self.target,family=socket.AF_INET))
        available=asyncio.create_task(self.prepared_ready.wait()) if self.recovering else None
        tasks=[dial,available] if available else [dial]
        winner=None
        try:
            end=time.monotonic()+timeout
            while True:
                done,_=await asyncio.wait(tasks,timeout=max(0,end-time.monotonic()),
                                          return_when=asyncio.FIRST_COMPLETED)
                if dial in done:
                    if dial.exception() is not None:
                        prepared=self.take_prepared()
                        if prepared is not None:
                            return prepared
                    winner=dial
                    return dial.result()
                if available is None or available not in done:
                    raise TimeoutError("Guard connection expired")
                prepared=self.take_prepared()
                if prepared is not None:
                    return prepared
                # A second authenticated CONNECT can claim the same notification.
                available=asyncio.create_task(self.prepared_ready.wait())
                tasks=[dial,available]
        finally:
            for task in tasks:
                if task is not winner:
                    task.cancel()
            results=await asyncio.gather(*tasks,return_exceptions=True)
            if winner is not dial and isinstance(results[0],tuple):
                results[0][1].close()

    async def connect(self,reader):
        self.connecting+=1
        try:
            deadline=time.monotonic()+45
            attempt=0
            async with self.dials:
                while not reader.at_eof() and time.monotonic()<deadline:
                    prepared=self.take_prepared()
                    if prepared is not None:
                        return prepared
                    attempt+=1
                    timeout=10 if not self.recovering else (5 if attempt%4==0 else 1.75)
                    started=time.monotonic()
                    try:
                        return await self.connect_or_take(timeout)
                    except (OSError,asyncio.TimeoutError):
                        if not self.recovering:
                            raise
                        # Limit repeated refusals as well as dropped SYNs.
                        pause=min(4,attempt) if time.monotonic()-started<.25 else .35
                        await asyncio.sleep(pause)
            raise ConnectionError("Guard connection expired")
        finally:
            self.connecting-=1

    async def handle(self,reader,writer):
        current=asyncio.current_task()
        remote=None
        pumps=[]
        try:
            if len(self.handlers)>=6:
                return
            self.handlers.add(current)
            headers=await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"),3)
            request,*lines=headers.split(b"\r\n")
            if request not in [b"CONNECT "+self.endpoint+b" HTTP/1."+v for v in (b"0",b"1")]:
                return
            auth=[value.strip() for row in lines
                  for key,sep,value in [row.partition(b":")]
                  if sep and key.lower()==b"proxy-authorization"]
            if len(auth)!=1 or not secrets.compare_digest(auth[0],self.header):
                return
            source,remote=await self.connect(reader)
            self.links[remote]=time.monotonic()
            if bound_guard_retries(remote.get_extra_info("socket")):
                self.bounded.add(remote)
            self.signal_tcp_return()
            writer.write(b"HTTP/1.0 200 Connection established\r\n\r\n")
            await writer.drain()
            async def forward(src,dst):
                while data:=await src.read(65536):
                    if src is source:
                        self.links[remote]=time.monotonic()
                        if self.notify:
                            callback,self.notify=self.notify,None
                            callback()
                    dst.write(data)
                    await dst.drain()
            pumps=[asyncio.create_task(forward(source,writer)),asyncio.create_task(forward(reader,remote))]
            await asyncio.wait(pumps,return_when=asyncio.FIRST_COMPLETED)
        except (OSError,asyncio.TimeoutError,asyncio.IncompleteReadError,asyncio.LimitOverrunError):
            pass
        finally:
            self.handlers.discard(current)
            if remote:
                self.links.pop(remote,None)
                self.bounded.discard(remote)
                remote.transport.abort()
            writer.close()
            for pump in pumps:
                pump.cancel()
            await asyncio.gather(*pumps,return_exceptions=True)

    def retire_stalled(self):
        # A blackout alone cannot tell us whether this onion circuit survived.
        # Let it carry traffic as soon as an independent TCP probe sees a return.
        retired=0
        for remote,received in tuple(self.links.items()):
            if remote in self.bounded and (self.reachable_at is None or time.monotonic()-self.reachable_at<4.5):
                continue
            if time.monotonic()-received<6:
                continue
            try:
                info=remote.get_extra_info("socket").getsockopt(socket.IPPROTO_TCP,socket.TCP_INFO,32)
            except OSError:
                continue
            # Linux UAPI tcp_info.tcpi_backoff: a live but quiet socket is
            # valuable. Drop a private OR only when its kernel is backing off.
            if len(info)>=28 and info[4]>=3 and (remote not in self.bounded or struct.unpack_from("=I",info,24)[0]):
                remote.transport.abort()
                retired+=1
        return bool(retired and retired==len(self.links))

    async def prepare_return(self, root):
        # Один короткий TCP-запрос к тому же разрешённому guard. Полученный
        # сокет забирает только Tor после локальной проверки CONNECT.
        while self.recovering:
            if any(time.monotonic()-t < 6 for t in self.links.values()):
                await asyncio.sleep(.5)
                continue
            try:
                async with self.dials:
                    pair = await asyncio.wait_for(asyncio.open_connection(*self.target,family=socket.AF_INET),2)
            except (OSError,asyncio.TimeoutError):
                await asyncio.sleep(.5)
                continue
            try:
                self.prepared = pair
                self.prepared_ready.set()
                self.signal_tcp_return()
                if not self.connecting and not self.links:
                    try:
                        await asyncio.to_thread(guard_repair,root,True)
                    except (OSError,RuntimeError):
                        pass
                for _ in range(16):
                    if self.prepared is not pair:
                        return
                    await asyncio.sleep(.25)
            finally:
                if self.prepared is pair:
                    self.prepared = None
                    self.prepared_ready.clear()
                    pair[1].close()
            if self.links:
                return

    async def close(self):
        self.server.close()
        await self.server.wait_closed()
        tasks=list(self.handlers)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)


def prepare(root, options, *, use_directory_cache=False):
    data=root/"data"
    data.mkdir(mode=0o700)
    if use_directory_cache or not options[0].startswith("UseBridges"):
        for name in ("cached-certs","cached-microdesc-consensus","cached-microdescs","cached-microdescs.new"):
            src=Path("/var/lib/tor")/name
            if src.is_file():
                shutil.copyfile(src,data/name)
    lines=["ClientOnly 1","SafeLogging 1","AvoidDiskWrites 1","Log err stderr",
           f"DataDirectory {data}",f"SocksPort unix:{root}/socks IsolateSOCKSAuth OnionTrafficOnly",
           f"ControlSocket {root}/control","CookieAuthentication 1",f"CookieAuthFile {root}/control.authcookie",
           f"__OwningControllerProcess {os.getpid()}",*options]
    (root/"torrc").write_text("\n".join(lines)+"\n",encoding="ascii")


def guard_repair(root, reset):
    with controller(root) as (_,stream):
        if reset:
            command(stream,b"SETCONF DisableNetwork=1")
            command(stream,b"SETCONF DisableNetwork=0")
            return False
        rows=command(stream,b"GETINFO orconn-status").splitlines()
        return any(row.split()[-1:]==[b"CONNECTED"] for row in rows)


async def repair(root,guard,notice,tcp_return):
    if guard is not None:
        # Keep a quiet existing OR intact. A stalled OR is retired only when
        # Linux reports actual TCP backoff. Tor then requests another tunnel.
        guard.recovering=True
        prepare=None
        try:
            await asyncio.sleep(6)
            guard.notify=notice
            guard.on_tcp_return=tcp_return
            prepare=asyncio.create_task(guard.prepare_return(root))
            until=time.monotonic()+100
            prompt=time.monotonic()+4
            while time.monotonic()<until:
                if guard.retire_stalled() and guard.prepared and not guard.connecting:
                    try:
                        await asyncio.to_thread(guard_repair,root,True)
                    except (OSError,RuntimeError):
                        pass
                if guard.links or guard.connecting or guard.prepared:
                    prompt=time.monotonic()+4
                elif time.monotonic()>=prompt:
                    try:
                        await asyncio.to_thread(guard_repair,root,True)
                    except (OSError,RuntimeError):
                        pass
                    prompt=time.monotonic()+7
                await asyncio.sleep(.75)
        finally:
            guard.recovering=False
            guard.reachable_at=None
            guard.notify=None
            guard.on_tcp_return=None
            if prepare is not None:
                prepare.cancel()
                await asyncio.gather(prepare,return_exceptions=True)
        return
    # Короткий сбой может пережить старая цепочка. Длинный убирает накопленный
    # TCP backoff только в резервном процессе. Живую новую OR-связь сохраняем.
    await asyncio.sleep(12)
    until=time.monotonic()+90
    reset=True
    while time.monotonic()<until:
        try:
            if await asyncio.to_thread(guard_repair,root,reset):
                return
        except (OSError,RuntimeError):
            pass
        await asyncio.sleep(6)
        try:
            if await asyncio.to_thread(guard_repair,root,False):
                return
        except (OSError,RuntimeError):
            pass
        reset=True


async def relay(reader,writer,host,root,uid,clients):
    task=asyncio.current_task()
    foreign=writer.get_extra_info("socket").getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12)
    remote=None
    pumps=[]
    try:
        if struct.unpack("3i",foreign)[1]!=uid or len(clients)>=12:
            return
        clients.add(task)
        size=(await asyncio.wait_for(reader.readexactly(1),3))[0]
        tag=await asyncio.wait_for(reader.readexactly(size),3)
        if not re.fullmatch(rb"(?:air-standby-)?[0-9a-f]{48}",tag):
            return
        async def dial():
            while not (root/"socks").is_socket():
                await asyncio.sleep(.1)
            return await tor_stream(host,tag,asyncio.open_unix_connection(str(root/"socks")))
        # The caller sends no application bytes before the acknowledgement.
        # Stop a pending Tor SOCKS handshake immediately if its caller left.
        connecting=asyncio.create_task(dial())
        disconnected=asyncio.create_task(reader.read(1))
        try:
            done,_=await asyncio.wait([connecting,disconnected],timeout=95,return_when=asyncio.FIRST_COMPLETED)
        finally:
            for pending in (connecting,disconnected):
                if not pending.done():
                    pending.cancel()
            result,_=await asyncio.gather(connecting,disconnected,return_exceptions=True)
            if isinstance(result,tuple):
                source,remote=result
        if disconnected in done or remote is None:
            return
        writer.write(b"+")
        await writer.drain()
        async def forward(src,dst):
            while chunk:=await src.read(65536):
                dst.write(chunk)
                await dst.drain()
        pumps=[asyncio.create_task(forward(reader,remote)),asyncio.create_task(forward(source,writer))]
        await asyncio.wait(pumps,return_when=asyncio.FIRST_COMPLETED)
    except (OSError,asyncio.TimeoutError,asyncio.IncompleteReadError):
        pass
    finally:
        clients.discard(task)
        writer.close()
        if remote:
            remote.close()
        for t in pumps:
            t.cancel()
        await asyncio.gather(*pumps,return_exceptions=True)


class SystemPermit:
    """Резерв передаёт звук только при работающем системном Tor с прежней политикой."""
    def __init__(self):
        self.ready=asyncio.Event()
        self.lost=asyncio.Event()

    async def monitor(self,stamp):
        import select
        next_disk=0
        offline_since=time.monotonic()
        while True:
            if time.monotonic()>=next_disk:
                if await asyncio.to_thread(disk_policy)!=stamp:return
                next_disk=time.monotonic()+3
            try:
                with controller(SYSTEM) as (sock,f):
                    command(f,b"SETEVENTS CONF_CHANGED")
                    if await asyncio.to_thread(disk_policy)!=stamp:return
                    if policy_digest(command(f,b"GETINFO config-text").decode().splitlines())!=stamp[0]:return
                    if b"DisableNetwork=0" not in command(f,b"GETCONF DisableNetwork").splitlines():return
                    self.lost=asyncio.Event()
                    # Основной процесс поднялся с разрешённой конфигурацией. У
                    # отдельного Tor уже есть рабочая цепочка к этому гостю.
                    offline_since=None
                    self.ready.set()
                    while True:
                        if select.select([sock],[],[],0)[0]:
                            if sock.recv(1,socket.MSG_PEEK):return
                            break
                        if time.monotonic()>=next_disk:
                            if await asyncio.to_thread(disk_policy)!=stamp:return
                            next_disk=time.monotonic()+3
                        await asyncio.sleep(.2)
            except (OSError,RuntimeError):
                pass
            finally:
                self.ready.clear()
                self.lost.set()
            if offline_since is None:offline_since=time.monotonic()
            if time.monotonic()-offline_since>180:return
            await asyncio.sleep(.2)


async def guest_reserve(master,reader,writer,root,endpoint,tag,*,overlap=False):
    from array import array
    sys.path.insert(0,str(HERE))
    from site_onion import onion_address
    from anonymous_air import timed_dial
    host=onion_address(endpoint.decode("ascii")).encode("ascii")
    stamp=await asyncio.to_thread(disk_policy)
    def route(preparing=False):
        with controller(SYSTEM) as (_,f):
            effective=command(f,b"GETINFO config-text").decode().splitlines()
            if policy_digest(effective)!=stamp[0]:raise ValueError("Политика Tor изменилась")
            if b"DisableNetwork=0" not in command(f,b"GETCONF DisableNetwork").splitlines():
                raise ValueError("Сеть Tor выключена")
            command(f,b"SETEVENTS EXTENDED")
            return policy(f,host.decode(),effective,media_tag=tag.decode("ascii"),preparing=preparing)
    if overlap:
        deadline=time.monotonic()+120
        while not reader.at_eof() and time.monotonic()<deadline:
            try:
                options=await asyncio.to_thread(route,True)
                break
            except LookupError:
                await asyncio.sleep(.8)
        else:return
    else:
        options=await asyncio.to_thread(route)
        writer.write(b"P")
        await writer.drain()
    prepare(root,options,use_directory_cache=True)
    child=await asyncio.create_subprocess_exec("/usr/bin/tor","--defaults-torrc","/dev/null","-f",str(root/"torrc"),
        stdin=asyncio.subprocess.DEVNULL,stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL)
    permit=SystemPermit()
    isolation=secrets.token_hex(24).encode()
    requests=asyncio.Queue(maxsize=1)
    approved=asyncio.Event()
    async def owner():
        if overlap:
            # Клиент подтверждает сертификат на основном потоке. Тот же
            # активный guard/мост проверяется заново до первого запроса к гостю.
            if await asyncio.wait_for(reader.read(1),120)!=b"A":return
            if await asyncio.to_thread(route)!=options:return
            writer.write(b"P")
            await writer.drain()
        approved.set()
        while await reader.read(1)==b"D":
            if requests.full():return
            requests.put_nowait(True)
    async def dial():
        while not (root/"socks").is_socket():await asyncio.sleep(.2)
        sock=await timed_dial(root/"socks",host.decode("ascii"),443,isolation,retry_after=8)
        try:return await asyncio.open_connection(sock=sock)
        except BaseException:
            sock.close()
            raise
    async def pump(source,dest):
        while buf:=await source.read(65536):
            dest.write(buf)
            await dest.drain()
    async def provide():
        await approved.wait()
        from anonymous_onion import refresh_descriptor,refresh_during
        def refresh():
            with controller(root) as (_,f):
                refresh_descriptor(f,host.removesuffix(b".onion"),missing_only=True)
        async def warm():
            while True:
                try:
                    _,probe=await asyncio.wait_for(dial(),65)
                    probe.close()
                    return
                except (OSError,asyncio.IncompleteReadError,asyncio.TimeoutError):
                    await asyncio.sleep(2)
        await refresh_during(warm(),refresh)
        await permit.ready.wait()
        writer.write(b"W")
        await writer.drain()
        while True:
            try:await asyncio.wait_for(requests.get(),180)
            except asyncio.TimeoutError:
                # Обновляем цепочку без захвата микрофона во время длинного звонка.
                try:
                    _,probe=await asyncio.wait_for(dial(),45)
                    probe.close()
                except (OSError,asyncio.IncompleteReadError,asyncio.TimeoutError):
                    pass
                continue
            while True:
                await permit.ready.wait()
                revoked=permit.lost
                try:remote,up=await asyncio.wait_for(dial(),35)
                except (OSError,asyncio.IncompleteReadError,asyncio.TimeoutError):
                    await asyncio.sleep(.5)
                    continue
                if revoked.is_set() or not permit.ready.is_set():
                    up.close()
                    continue
                break
            tasks=[]
            down=None
            try:
                tx,rx=socket.socketpair()
                with tx,rx:
                    down_reader,down=await asyncio.open_unix_connection(sock=rx.dup())
                    if revoked.is_set():raise OSError("Маршрут сменился")
                    master.sendmsg([b"F"],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,array("i",[tx.fileno()]))])
                    tasks=[asyncio.create_task(pump(remote,down)),asyncio.create_task(pump(down_reader,up)),
                           asyncio.create_task(revoked.wait())]
                    # После выдачи fd локальным концом владеет лишь клиент.
                    tx.close()
                    await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
            finally:
                for t in tasks:t.cancel()
                await asyncio.gather(*tasks,return_exceptions=True)
                if down:down.close()
                up.close()
    tasks=[asyncio.create_task(coro) for coro in (owner(),permit.monitor(stamp),provide(),child.wait())]
    try:
        done,_=await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
        for t in done:t.result()
    finally:
        for t in tasks:t.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        if child.returncode is None:
            child.terminate()
            try:await asyncio.wait_for(child.wait(),3)
            except asyncio.TimeoutError:
                child.kill()
                await child.wait()


async def serve():
    master=socket.socket(fileno=os.dup(0))
    uid=struct.unpack("3i",master.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1]
    master.setblocking(False)
    reader,writer=await asyncio.open_unix_connection(sock=master,limit=9000)
    child=server=repairing=guard=None
    clients=set()
    waits=[]
    loop=asyncio.get_running_loop()
    root=Path(os.environ["RUNTIME_DIRECTORY"])
    try:
        fields=(await asyncio.wait_for(reader.readline(),4)).strip().split()
        if len(fields)==3 and fields[0] in (b"ANONYMOUS-RESERVE/1",b"ANONYMOUS-RESERVE/2"):
            await guest_reserve(master,reader,writer,root,fields[1],fields[2],overlap=fields[0].endswith(b"/2"))
            return
        if len(fields)==2 and fields[0]==b"ANONYMOUS-WATCH/1":
            sys.path.insert(0,str(HERE))
            from anonymous_onion import watch_route
            await watch_route(reader,writer,fields[1].decode("ascii"),lambda:True,lambda:controller(SYSTEM))
            return
        if fields in ([b"ANONYMOUS-AIR/1"], [b"ANONYMOUS-RETURN/1"]):
            sys.path.insert(0,str(HERE))
            from anonymous_onion import publish
            await asyncio.to_thread(publish, master.dup(), lambda:controller(SYSTEM), lambda:True,
                                    return_only=fields==[b"ANONYMOUS-RETURN/1"])
            return
        if not fields or not re.fullmatch(rb"[a-z2-7]{56}\.onion",fields[0]):
            return
        host=fields[0]
        endpoint=host.decode("ascii")
        with ExitStack() as stack:
            if len(fields)==2 and fields[1]==b"remember":
                _,stream=stack.enter_context(controller(SYSTEM))
                writer.write(issue_ticket(uid,endpoint,stream)+b"\n")
                await writer.drain()
                return
            loop=asyncio.get_running_loop()
            if len(fields)==2 and re.fullmatch(rb"[A-Za-z0-9_=-]{80,8192}",fields[1]):
                stamp,options=restore_policy(uid,endpoint,fields[1])
                if not live_policy(stamp):
                    return
                revoked=asyncio.create_task(watch_policy(stamp))
                waits.append(revoked)
            elif len(fields)==1:
                sock,stream=stack.enter_context(controller(SYSTEM))
                command(stream,b"SETEVENTS CONF_CHANGED")
                options=policy(stream,endpoint)
                revoked=loop.create_future()
                def changed():
                    if not revoked.done():
                        revoked.set_result(True)
                loop.add_reader(sock.fileno(),changed)
                stack.callback(loop.remove_reader,sock.fileno())
            else:
                return
            if not options[0].startswith("UseBridges"):
                line=next(o for o in options if o.startswith("ReachableAddresses "))
                match=re.fullmatch(r"ReachableAddresses accept ([0-9.]+:[0-9]+), reject \*:\*",line)
                if not match:
                    raise ValueError("Invalid guard policy")
                guard=GuardLink(match[1])
                options.extend(await guard.start())
            prepare(root,options)
            event("bridge policy accepted" if options[0].startswith("UseBridges") else "guard policy accepted")
            child=await asyncio.create_subprocess_exec("/usr/bin/tor","--defaults-torrc","/dev/null","-f",str(root/"torrc"),
                stdin=asyncio.subprocess.DEVNULL,stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL)
            name="altnet-air-"+secrets.token_hex(24)
            server=await asyncio.start_unix_server(lambda r,w:relay(r,w,host,root,uid,clients),path="\0"+name)
            writer.write(name.encode()+b"\n")
            await writer.drain()
            died=asyncio.create_task(child.wait())
            waits.append(died)
            while True:
                message=asyncio.create_task(reader.read(1))
                waits.append(message)
                done,_=await asyncio.wait([message,died,revoked],return_when=asyncio.FIRST_COMPLETED)
                if revoked in done or died in done or message.result() not in (b"D",b"U"):
                    if died in done:
                        event("Tor exited " + str(child.returncode))
                    break
                waits.remove(message)
                if repairing:
                    repairing.cancel()
                    await asyncio.gather(repairing,return_exceptions=True)
                    repairing=None
                if message.result()==b"D":
                    repairing=asyncio.create_task(repair(root,guard,lambda:writer.write(b"R"),lambda:writer.write(b"T")))
    finally:
        if server:
            server.close()
            await server.wait_closed()
        pending=waits+list(clients)+([repairing] if repairing else [])
        for t in pending:
            t.cancel()
        await asyncio.gather(*pending,return_exceptions=True)
        if guard and hasattr(guard,"server"):
            await guard.close()
        if child and child.returncode is None:
            child.terminate()
            try:
                await asyncio.wait_for(child.wait(),3)
            except asyncio.TimeoutError:
                child.kill()
                await child.wait()
        writer.close()


if __name__=="__main__":
    try:
        asyncio.run(serve())
    except (OSError,ValueError,RuntimeError,InvalidToken,subprocess.SubprocessError,asyncio.TimeoutError) as exc:
        # Emit the type only. Tor configuration can contain private bridge data.
        event("unavailable " + type(exc).__name__)
