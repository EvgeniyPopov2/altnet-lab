"""Invitations between verified fast contacts on their Yggdrasil interfaces."""
import asyncio
import base64
from contextlib import suppress
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import runpy
import signal
import socket
import sqlite3
import ssl
from collections import Counter
import subprocess
import sys
import tempfile
import time

SIGNAL_PORT, MEDIA_PORT = 17910, 17911
LIMIT = 192 * 1024
NETWORK = ipaddress.IPv6Network("200::/8")
entry_control = runpy.run_path(str(Path(__file__).with_name("entry_control.py")))


def require(condition, message="Некорректное приглашение в Эфир."):
    if not condition:
        raise ValueError(message)


def tunnel(name):
    # Yggdrasil on Linux assigns its address to a layer-three TUN device.
    if not re.fullmatch("[A-Za-z0-9_.-]{1,15}",name):return False
    try:
        return int((Path("/sys/class/net")/name/"tun_flags").read_text().strip(),16) & 3 == 1
    except (OSError,ValueError):
        return False


def mesh_paths():
    # Второй TUN создаёт локальная сетевая служба. Ни карточка контакта,
    # ни сообщение ведущего не могут выбрать интерфейс или внешний адрес.
    rows = json.loads(subprocess.check_output(["/usr/sbin/ip", "-j", "-6", "address", "show", "up"], timeout=3))
    choices = [(row["ifname"], str(ipaddress.IPv6Address(a["local"]))) for row in rows for a in row["addr_info"]
               if ipaddress.IPv6Address(a["local"]) in NETWORK and a["scope"] == "global"
               and tunnel(row["ifname"])]
    owner = os.environ.get("ALTNET_AIR_RESERVE_DEVICE", "")
    backup = [row for row in choices if row[0]=="altair0"] if re.fullmatch("[a-f0-9]{64}",owner) else []
    choices = [row for row in choices if row not in backup]
    require(len(choices) == 1, "Для Эфира нужен активный интерфейс Yggdrasil с однозначным адресом.")
    spare = backup[0] if len(backup)==1 and backup[0][1]!=choices[0][1] else None
    return choices[0], spare


def mesh_address():
    return mesh_paths()[0]


def identity(device):
    require(isinstance(device,str) and re.fullmatch("[0-9a-f]{64}", device))
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home()/".local/share")/"altnet"/"air-devices"/device
    base.mkdir(mode=0o700,parents=True,exist_ok=True)
    require(base.is_dir() and not base.is_symlink() and base.stat().st_uid == os.geteuid() and not base.stat().st_mode & 0o077)
    pair = base/"tls"
    with (base/".lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if not pair.exists():
            with tempfile.TemporaryDirectory(dir=base) as tmp:
                stage = Path(tmp)/"tls"
                stage.mkdir(mode=0o700)
                subprocess.run(["/usr/bin/openssl","req","-x509","-newkey","ed25519","-nodes","-days","730",
                    "-subj","/CN=AltNet Air","-addext","basicConstraints=critical,CA:FALSE",
                    "-addext","keyUsage=critical,digitalSignature","-addext","extendedKeyUsage=serverAuth,clientAuth",
                    "-keyout",str(stage/"key"),"-out",str(stage/"cert")],check=True,timeout=5,capture_output=True)
                stage.rename(pair)
        elif subprocess.run(["/usr/bin/openssl","x509","-in",str(pair/"cert"),"-checkend","604800","-noout"],
                            capture_output=True,timeout=3).returncode:
            with tempfile.TemporaryDirectory(dir=base) as tmp:
                renewed=Path(tmp)/"cert"
                subprocess.run(["/usr/bin/openssl","req","-x509","-key",str(pair/"key"),"-days","730",
                    "-subj","/CN=AltNet Air","-addext","basicConstraints=critical,CA:FALSE",
                    "-addext","keyUsage=critical,digitalSignature","-addext","extendedKeyUsage=serverAuth,clientAuth",
                    "-out",str(renewed)],check=True,timeout=5,capture_output=True)
                os.replace(renewed,pair/"cert")
    der = ssl.PEM_cert_to_DER_cert((pair/"cert").read_text(encoding="ascii"))
    interface,address = mesh_address()
    return pair,interface,{"device":device,"address":address,"certificate":base64.b64encode(der).decode("ascii")}


def member(value):
    require(isinstance(value,dict) and set(value)=={"id","device","address","certificate","name"})
    for k in ("id","device"):
        require(isinstance(value[k],str) and re.fullmatch("[a-f0-9]{64}",value[k]))
    require(isinstance(value["name"],str) and value["name"].strip() and value["name"].isprintable() and len(value["name"])<=64)
    address=ipaddress.IPv6Address(value["address"])
    require(address in NETWORK and "%" not in value["address"])
    require(isinstance(value["certificate"],str) and len(value["certificate"])<=2048)
    der=base64.b64decode(value["certificate"],validate=True)
    require(128<=len(der)<=1400)
    return {**value,"address":str(address)},der


def tls(pair, server, certs):
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname=False
    ctx.minimum_version=ctx.maximum_version=ssl.TLSVersion.TLSv1_3
    ctx.verify_mode=ssl.CERT_REQUIRED
    # В голосовых каналах этот список заменяется согласованием RoomChannels.
    # Незнакомые с расширением клиенты продолжают использовать обычную камеру.
    ctx.set_alpn_protocols([video_module["HD_PROTOCOL"]])
    ctx.verify_flags |= getattr(ssl,"VERIFY_X509_PARTIAL_CHAIN",0)
    if certs: ctx.load_verify_locations(cadata="".join(ssl.DER_cert_to_PEM_cert(d) for d in certs))
    ctx.load_cert_chain(pair/"cert",pair/"key")
    if server: ctx.num_tickets=0
    return ctx


async def read_packet(reader):
    length=int.from_bytes(await reader.readexactly(4),"big")
    require(0<length<=LIMIT)
    return json.loads(await reader.readexactly(length))


async def write_packet(writer,obj):
    body=json.dumps(obj,ensure_ascii=False,separators=(",",":")).encode()
    require(len(body)<=LIMIT,"Карточки участников слишком велики для приглашения.")
    writer.write(len(body).to_bytes(4,"big")+body)
    await writer.drain()


video_module = runpy.run_path(str(Path(__file__).with_name("air_video.py")))
track_module = runpy.run_path(str(Path(__file__).with_name("air_tracks.py")))
capture_module = runpy.run_path(str(Path(__file__).with_name("air_capture.py")))


live_module = runpy.run_path(str(Path(__file__).with_name("air_live.py")))



class FastSurvey:
    """One bounded, authenticated speed sample per contact, kept only while unlocked."""
    SIZE = 64*1024
    TTL = 60

    def __init__(self, lobby):
        self.lobby = lobby
        self.selected = ()
        self.results = {}
        self.sent, self.received = {}, {}
        self.job = None

    def route(self):
        transport = self.lobby.links.transport if self.lobby.links else None
        pool = transport.fast if transport else None
        return (pool, pool.generation if pool else 0, bool(transport and transport.current.onion))

    def allowed(self):
        lobby = self.lobby
        return (lobby.me and not lobby.room and not lobby.live.active and lobby.route_current()
                and not (lobby.links and lobby.links.transport.current.onion))

    def limit(self, who, times):
        now = time.monotonic()
        for key in list(times):
            if now-times[key] >= self.TTL:
                del times[key]
        require(self.allowed() and who in self.lobby.known and who not in times and len(times) < 8)
        times[who] = now

    async def allowance(self):
        window = getattr(getattr(self.lobby.sync, "copies", None), "window", None)
        require(window)
        await window.probe()  # May reuse the resource guard's previous 5s snapshot.
        guard = window.resources
        require(guard.ready and window.allows() and window.allows(True)
                and not (guard.low or guard.hot or guard.warm or guard.tight_ram))
        for upload in (True, False):
            await window.require_budget(upload)
        return window, self.SIZE//2 if guard.economical() else self.SIZE

    async def budget(self, window, size):
        for upload in (True, False):
            await window.debit(size, upload)
        require(self.allowed())

    async def answer(self, who, limit, reader, writer):
        self.limit(who, self.received)
        window, cap = await self.allowance()
        size = min(limit, cap)
        await self.budget(window, size)
        writer.write(b"R" if size == self.SIZE else b"S")
        await writer.drain()
        require(await reader.readexactly(1) == b"?" and self.allowed())
        writer.write(b"!")
        await writer.drain()
        data = await reader.readexactly(size)
        require(self.allowed())
        writer.write(b"+"+data)
        await writer.drain()

    async def measure(self, who):
        self.limit(who, self.sent)
        peer = self.lobby.known[who]
        window, cap = await self.allowance()
        try:
            reader, writer = await self.lobby.signal_stream(*peer)
        except (ConnectionRefusedError, ConnectionResetError, asyncio.IncompleteReadError):
            # Two freshly trusted clients may still be rebuilding their TLS
            # listeners. Retry once, before sending any measurement request.
            await asyncio.sleep(1.75)
            require(self.allowed() and self.lobby.known.get(who) == peer)
            window, cap = await self.allowance()
            reader, writer = await self.lobby.signal_stream(*peer)
        try:
            require(self.allowed() and self.lobby.known.get(who) == peer)
            await write_packet(writer, {"fastProbe":1, "size":cap})
            reply = await reader.readexactly(1)
            require(reply in (b"R", b"S"))
            size = self.SIZE if reply == b"R" else self.SIZE//2
            require(size <= cap)
            await self.budget(window, size)
            data = secrets.token_bytes(size)
            start = time.monotonic()
            writer.write(b"?")
            await writer.drain()
            require(await reader.readexactly(1) == b"!")
            before = time.monotonic()
            latency = before-start
            require(self.allowed())
            writer.write(data)
            await writer.drain()
            require(await reader.readexactly(1) == b"+")
            middle = time.monotonic()
            require(await reader.readexactly(size) == data)
            finish = time.monotonic()
            require(self.allowed() and self.lobby.known.get(who) == peer)
            # Charge half a round trip to each direction. This includes
            # acknowledgement time and avoids inferring line speed from a burst.
            def speed(seconds):
                return max(1, round(8*size/1000/max(.001, seconds)))
            return dict(rtt=max(1, round(latency*1000)),
                        up=speed(max(latency/2, middle-before-latency/2)),
                        down=speed(finish-middle+latency/2))
        finally:
            writer.close()

    async def collect(self, selected):
        # A concurrent upload to two contacts would measure their share
        # of the uplink, then divide that number by the group size again.
        await asyncio.sleep(.25)
        # Rebuilding the contact book also restarts the temporary entry
        # workers. Bind the sample to the first ready path, not generation 0.
        # A LAN-only peer must still work when both external entries are down.
        for _ in range(30):
            pool, generation, onion = self.route()
            if not self.allowed() or onion:
                return
            if not pool or generation:
                break
            await asyncio.sleep(.1)
        route = self.route()
        for who in selected:
            if not self.allowed() or self.route() != route:
                break
            if self.recent(who):
                continue
            try:
                sample = await asyncio.wait_for(self.measure(who), 5)
            except (OSError, ValueError, asyncio.IncompleteReadError, asyncio.TimeoutError):
                continue
            if self.route() == route:
                self.results[who] = (time.monotonic(), route, sample)

    def recent(self, who):
        stamp, route, sample = self.results.get(who, (0, None, None))
        if route == self.route() and not route[-1] and time.monotonic()-stamp < self.TTL:
            return sample

    async def select(self, contacts):
        require(isinstance(contacts, list) and len(contacts) <= 7
                and all(isinstance(who, str) for who in contacts))
        chosen = tuple(dict.fromkeys(who for who in contacts if who in self.lobby.known))
        if not self.allowed():
            chosen = ()
        if self.selected == chosen:
            return
        await self.stop()
        self.selected = chosen
        if chosen:
            self.job = asyncio.create_task(self.collect(chosen))

    async def stop(self):
        if self.job:
            self.job.cancel()
            await asyncio.gather(self.job, return_exceptions=True)
        self.job = None
        self.selected = ()

    def estimate(self, contacts, modes):
        samples = [self.recent(who) for who in contacts]
        good = [sample for sample in samples if sample]
        if not good:
            return {"checked":0}
        rtt = max(s["rtt"] for s in good)
        up = min(s["up"] for s in good)
        down = min(s["down"] for s in good)
        budget = min(up/len(contacts), down)*.75-80
        level = next((i for i, mode in enumerate(modes) if mode[3]/1000 <= budget), len(modes)-1)
        level = max(level, 2 if rtt >= 450 else 1 if rtt >= 240 else 0)
        return dict(checked=len(good), rtt=rtt, up=up, down=down, level=level,
                    reason="latency" if rtt >= 240 else "speed" if level else "ok")

    def report(self):
        if not self.selected:
            return None
        estimate = self.estimate(self.selected, track_module["spatial_modes"]("720p30"))
        return dict(estimate, total=len(self.selected), running=bool(self.job and not self.job.done()))


class Lobby:
    def __init__(self,voice):
        self.voice=voice
        self.session=voice.Session()
        self.video=video_module["Video"](self)
        self.tracks = track_module["Tracks"](self, write_packet)
        self.live = live_module["Live"](self, track_module, capture_module, video_module, write_packet)
        self.bridge_lease_job=None
        self.next_bridge_lease=0
        self.session.on_peer_left = self.peer_left
        self.device=self.pair=self.interface=self.endpoint=self.me=self.server=None
        self.check_route_at=0
        self.watch_route=None
        self.next_cert_check=0
        self.cert_stamp=None
        self.air_reserve=None
        self.survey=FastSurvey(self)
        self.known={}
        self.pending={}
        self.cinema=None
        self.seats={}
        self.policy_timer=None
        self.seen={}
        self.delivery={}
        self.jobs=set()
        self.guests=set()
        self.sync=None
        self.links=None
        self.wakes={}
        self.room=self.host=None
        self.last_connected_room=None
        self.roster=[]

    def address(self,device):
        if self.device!=device:
            require(self.device is None)
            self.pair,self.interface,self.endpoint=identity(device)
            self.device=device
            self.refresh_reserve()
            self.cert_stamp=(self.pair/"cert").stat().st_mtime_ns
            self.next_cert_check=time.monotonic()+86400
            try:
                self.watch_route=socket.socket(socket.AF_NETLINK,socket.SOCK_RAW,socket.NETLINK_ROUTE)
                self.watch_route.bind((0,0x101))  # RTMGRP_LINK | RTMGRP_IPV6_IFADDR
                self.watch_route.setblocking(False)
            except OSError:
                if self.watch_route:self.watch_route.close()
                self.watch_route=None
        return self.endpoint

    def refresh_reserve(self):
        self.air_reserve = None
        if self.device and self.device==os.environ.get("ALTNET_AIR_RESERVE_DEVICE"):
            main, spare = mesh_paths()
            if main==(self.interface,self.endpoint["address"]):
                self.air_reserve = spare

    def route_current(self):
        if not self.endpoint:return True
        now=time.monotonic()
        if now<self.check_route_at:return True
        self.check_route_at=now+3 if self.watch_route else now+30
        changed=not self.watch_route
        if self.watch_route:
            with suppress(BlockingIOError):
                for _ in range(32):
                    self.watch_route.recv(65536)
                    changed=True
        stamp=(self.pair/"cert").stat().st_mtime_ns
        if not changed and stamp==self.cert_stamp and now<self.next_cert_check:return True
        _,interface,endpoint=identity(self.device)
        self.refresh_reserve()
        self.next_cert_check=now+86400
        self.cert_stamp=(self.pair/"cert").stat().st_mtime_ns
        return interface==self.interface and endpoint==self.endpoint

    def bound(self,peer,port,listen=False):
        return self.voice.bound_socket({"interface":self.interface,"source":self.endpoint["address"],"peer":peer,"port":port},listen)

    async def configure(self,me,contacts,settings,own_card,versions):
        own,_=member(me)
        require(self.address(own["device"])=={k:own[k] for k in self.endpoint})
        require(isinstance(contacts,list) and len(contacts)<=256)
        people=[]
        for contact in contacts:
            try:
                peer,der=member(contact)
                probe=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                probe.load_verify_locations(cadata=ssl.DER_cert_to_PEM_cert(der))
                people.append((peer,der))
            except (ValueError,TypeError,KeyError,ssl.SSLError):
                continue
        keys=("id","certificate","address")
        counts={k:Counter([own[k]]+[v[k] for v,_ in people]) for k in keys}
        people=[(v,d) for v,d in people if all(counts[k][v[k]]==1 for k in keys)]
        await self.shutdown()
        self.me=own
        self.known={v["id"]:(v,d) for v,d in people}
        if people:
            sock=self.bound(None,SIGNAL_PORT,True)
            try:
                self.server=await asyncio.start_server(self.receive,sock=sock,ssl=tls(self.pair,True,[d for _,d in people]),
                                                       ssl_handshake_timeout=3,limit=LIMIT+4,backlog=8)
            except BaseException:
                sock.close()
                raise

        module=runpy.run_path(str(Path(__file__).with_name("contact_sync.py")))
        self.sync=module["Sync"](self)
        await self.sync.start(settings,own_card,versions)
        links=runpy.run_path(str(Path(__file__).with_name("join_link.py")))
        self.links=links["Links"](self.sync,read_packet,write_packet)
        await self.links.listen()
        await self.links.restore_transport()

    def peer_left(self, who):
        self.tracks.disconnected(who)
        self.video.disconnected(who)

    def wake_delivery(self,person):
        if person in self.wakes:self.wakes[person].set()

    def expire(self):
        now=time.monotonic()
        self.pending={i:v for i,v in self.pending.items() if v[0]>now}
        self.seen={i:t for i,t in self.seen.items() if t>now}

    async def receive(self,reader,writer):
        this=asyncio.current_task()
        offer=disconnected=decision=None
        try:
            if len(self.guests)>=12: return
            self.guests.add(this)
            cert=writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
            address=writer.get_extra_info("peername")[0]
            sender,=[v for v,d in self.known.values() if d==cert]
            secondary = sender["address"]!=address
            if secondary:
                # Только обратный путь зрителя, зарегистрированный из его
                # основной сессии. Никогда не используем его для звонков.
                network = self.live.network
                require(network and network.accepts_return(sender["id"],address))
            packet=await asyncio.wait_for(read_packet(reader),4)
            if secondary:
                require(isinstance(packet,dict) and network is self.live.network
                        and network.accepts_return(sender["id"],address)
                        and packet.get("part") in ("guard","listen-audio","listen-video","audio","video")
                        and packet.get("dist")==1 and packet.get("live")==self.live.active)
                await network.serve(sender,packet,reader,writer)
                return
            if isinstance(packet, dict) and set(packet) == {"fastProbe", "size"}:
                require(type(packet["size"]) is int and packet["size"] in (FastSurvey.SIZE, FastSurvey.SIZE//2))
                require(type(packet["fastProbe"]) is int and packet["fastProbe"] == 1)
                await asyncio.wait_for(self.survey.answer(sender["id"], packet["size"], reader, writer), 5)
                return
            if isinstance(packet, dict) and "live" in packet:
                await self.live.serve(sender, packet, reader, writer)
                return
            require(not self.live.active)
            if isinstance(packet,dict) and set(packet)=={"room","trackFormats"}:
                require(type(packet["trackFormats"]) is int and packet["trackFormats"]==1)
                mask=self.tracks.format_mask(sender["id"],packet["room"])
                writer.write(bytes([mask])+(b"S" if mask and self.tracks.spatial else b"")
                             +(b"R" if mask and self.tracks.reserve_feedback else b""))
                await writer.drain()
                return
            if isinstance(packet, dict) and set(packet) == {"track", "room"}:
                require(not self.cinema)
                await self.tracks.receive(sender["id"], packet["room"], packet["track"], reader, writer)
                return
            if isinstance(packet, dict) and set(packet) == {"video", "room"} and type(packet["video"]) is int and packet["video"] in (1,2,3,4,5,6):
                require(self.permit(sender["id"],2))
                await self.video.receive(sender["id"], packet["room"], reader, writer,packet["video"])
                return
            self.expire()
            cinema=packet.get("cinema")
            if "cinema" in packet:
                require(isinstance(cinema,str) and re.fullmatch(r"c[a-f0-9]{15}:[1-9][0-9]{0,15}",cinema))
            require(set(packet)-{"cinema"}=={"room","offer","cards","until"} and isinstance(packet["room"],str)
                    and re.fullmatch("[a-f0-9]{64}",packet["room"]) and type(packet["until"]) is int and 0<packet["until"]-time.time()<=125)
            room,offer=packet["room"],packet["offer"]
            require(isinstance(offer,str) and re.fullmatch("[a-f0-9]{64}",offer))
            require(isinstance(packet["cards"],list) and 2<=len(packet["cards"])<=8 and all(isinstance(c,str) for c in packet["cards"]))
            if ((self.room and (room!=self.room or sender["id"]!=self.host)) or offer in self.seen
                    or len(self.pending)>=8 or len(self.seen)>=256):
                await write_packet(writer,{"delivered":False})
                return
            self.seen[offer]=time.monotonic()+130
            decision=asyncio.get_running_loop().create_future()
            ttl=min(120,packet["until"]-time.time())
            self.pending[offer]=(time.monotonic()+ttl,sender["id"],packet["cards"],decision,room,cinema)
            await write_packet(writer,{"delivered":True})
            disconnected=asyncio.create_task(reader.read(1))
            done,_=await asyncio.wait([decision,disconnected],timeout=ttl,return_when=asyncio.FIRST_COMPLETED)
            if decision in done:
                await write_packet(writer,{"answer":decision.result()})
        except (ValueError,TypeError,KeyError,OSError,asyncio.TimeoutError,asyncio.IncompleteReadError):
            pass
        finally:
            if disconnected:
                disconnected.cancel()
                await asyncio.gather(disconnected,return_exceptions=True)
            if decision is not None and self.pending.get(offer,(None,None,None,None))[3] is decision:
                self.pending.pop(offer,None)
            self.guests.discard(this)
            writer.close()

    async def signal_stream(self,peer,der,*,reserve=None):
        writer=None
        if reserve is None:
            sock=self.bound(peer["address"],SIGNAL_PORT)
        else:
            require(self.route_current() and self.air_reserve==reserve and reserve[0]=="altair0"
                    and self.device==os.environ.get("ALTNET_AIR_RESERVE_DEVICE")
                    and self.known.get(peer["id"])==(peer,der))
            sock=self.voice.bound_socket(dict(interface=reserve[0],source=reserve[1],
                                               peer=peer["address"],port=SIGNAL_PORT),False)
        try:
            # The first overlay SYN after unlocking can need a route lookup.
            # Keep that connection alive across retransmissions on the cold path.
            path=self.links.transport.current.onion if self.links else None
            # Отдельная цепочка Tor может ещё согласовывать маршрут.
            # Не сбрасываем начатую аутентификацию на коротком таймере.
            cold=bool((path and path.cold_path) or self.air_reserve)
            await asyncio.wait_for(asyncio.get_running_loop().sock_connect(sock,(peer["address"],SIGNAL_PORT)),15 if cold else 5)
            reader,writer=await asyncio.open_connection(sock=sock,ssl=tls(self.pair,False,[der]),server_hostname="",
                                                         ssl_handshake_timeout=8 if cold else 3,limit=2048)
            require(writer.get_extra_info("ssl_object").getpeercert(binary_form=True)==der)
            return reader, writer
        except BaseException:
            if writer: writer.close()
            else: sock.close()
            raise

    @staticmethod
    async def write_video_hello(writer, room, version=1):
        await write_packet(writer, {"video": version, "room": room})

    async def send(self,peer,der,packet):
        reader,writer = await self.signal_stream(peer,der)
        try:
            await write_packet(writer,packet)
            reply=await asyncio.wait_for(read_packet(reader),5)
            if reply!={"delivered":True}:return "unavailable"
            self.delivery[peer["id"]]="delivered"
            answer=await asyncio.wait_for(read_packet(reader),125)
            return "accepted" if answer=={"answer":True} else "declined"
        finally:
            writer.close()

    async def deliver(self,peer,der,packet):
        who=peer["id"]
        wake=self.wakes[who]=asyncio.Event()
        delay=2
        try:
            while time.time()<packet["until"]:
                wake.clear()
                try:
                    status=await self.send(peer,der,packet)
                    if status in ("accepted","declined"):
                        self.delivery[who]=status
                        return
                except (ValueError,OSError,asyncio.TimeoutError,asyncio.IncompleteReadError):
                    pass
                self.delivery[who]="queued"
                with suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(wake.wait(),max(.1,min(delay,packet["until"]-time.time())))
                delay=min(delay*2,20)
            self.delivery[who]="queued"
        finally:
            self.wakes.pop(who,None)

    def permit(self, who, capability):
        return not self.cinema or bool(self.seats.get(who,0) & capability)

    def cinema_policy(self, policy, host, ids):
        require(isinstance(policy,dict) and policy.get("host")==host and
                isinstance(policy.get("key"),str) and re.fullmatch(r"c[a-f0-9]{15}:[1-9][0-9]{0,15}",policy["key"]))
        seats=policy.get("seats")
        require(isinstance(seats,dict) and len(seats)<=33 and seats.get(host)==3 and
                all(i in seats and type(seats[i]) is int and 0<=seats[i]<=3 for i in ids))
        require(not self.cinema or self.cinema==policy["key"])
        self.cinema=policy["key"]
        self.seats={i:seats[i] for i in ids}
        if self.policy_timer:self.policy_timer.cancel()
        self.policy_timer=asyncio.get_running_loop().call_later(7,self.silence)
        self.apply_seats()

    def silence(self):
        if self.cinema:
            self.seats={}
            self.apply_seats()

    def apply_seats(self):
        # Истечение разрешения выключает захват. Продление не включает его обратно.
        own=self.me["id"]
        if not self.permit(own,1) and not self.session.muted:self.session.mute(True)
        if not self.permit(own,2) and (self.video.capture or self.video.resume_until):self.video.stop()
        for who in list(self.video.writers):
            if not self.permit(who,2):
                # Снимаем только входящую камеру. Собственное видео разрешено отдельно.
                self.video.writers.pop(who).close()
                self.video.remote.pop(who,None)

    def start(self,room,members,host,policy=None):
        require(not self.live.active)
        require(self.me and self.room in (None,room) and isinstance(members,list) and 2<=len(members)<=8)
        people=[member(v) for v in members]
        require(people[0][0]["id"]==host)
        entries=[v for v,_ in people]
        require(not self.room or (self.host==host and entries[:len(self.roster)]==self.roster and len(entries)>len(self.roster)))
        for k in ("id","device","address","certificate"):
            require(len({v[k] for v,_ in people})==len(people))
        own=self.me["id"]
        require(any(v==self.me for v,d in people))
        routes=[]
        # Appending people keeps every existing port and TLS stream in place.
        edges=[(people[j][0],people[k][0]) for k in range(len(people)) for j in range(k)]
        existing={v["id"] for v in self.roster}
        for i,(a,b) in enumerate(edges):
            if a["id"] in existing and b["id"] in existing:continue
            if own not in (a["id"],b["id"]):continue
            server=a["id"]==own
            peer=b if server else a
            der=base64.b64decode(peer["certificate"])
            route={"interface":self.interface,"source":self.endpoint["address"],"peer":peer["address"],"port":MEDIA_PORT+i,
                   "selfName":self.me["name"],"peerName":peer["name"],"mode":"listen" if server else "connect"}
            context = tls(self.pair,server,[der])
            observes_route=bool(self.links and any(entry.startswith("onion://") for entry in self.links.saved))
            # Координатор с управляемым прямым пулом первым обнаруживает смену
            # пира. Стандартное согласование ALPN оставляет старые версии доступными.
            route["fastRoom"] = bool(self.links and not observes_route and
                                     not self.links.transport.current.onion and len(people)==2)
            managed = route["fastRoom"] and self.links.transport.fast is not None
            context.set_alpn_protocols(self.voice.RoomChannels.protocols(server,observes_route or managed))
            routes.append((route,context,der,peer["id"]))
        if policy is not None:
            require(not self.room)
            self.cinema_policy(policy,host,[v["id"] for v in entries])
            self.session.cinema_playout=True
            self.session.may_hear=lambda who:self.permit(who,1)
        if self.room:
            require(not self.cinema)
            require(self.session.phase=="connected" and self.session.room)
            self.session.room.extend(routes)
            self.tracks.close()  # Захват экрана одобрен для прежнего состава.
        else:
            if self.links:
                self.links.next_restore=0
            self.session.dynamic=(routes,b"ALTNET-CONTACT-AIR\x02"+bytes.fromhex(room))
            self.session.join(bool(self.cinema))
        self.room,self.host,self.roster=room,host,entries

    async def end(self):
        self.tracks.close()
        self.video.close()
        for job in self.jobs: job.cancel()
        if self.jobs: await asyncio.gather(*list(self.jobs),return_exceptions=True)
        await self.session.leave()
        self.session.dynamic=None
        if self.policy_timer:self.policy_timer.cancel()
        self.policy_timer=None
        self.cinema=None
        self.seats={}
        self.session.cinema_playout=False
        self.session.may_hear=None
        self.session.room=None
        self.room=self.host=None
        self.roster=[]
        self.delivery.clear()

    async def update_bridge_lease(self, remove=False):
        enabled=Path.home()/".local/share/altnet/bridge-client/enabled"
        if not enabled.exists(): return
        if not hasattr(self,"bridge_runtime"):
            self.bridge_runtime=runpy.run_path(str(Path(__file__).with_name("bridge_runtime.py")))
        value=None if remove else [self.interface,self.endpoint["address"],[p["address"] for p,_ in self.known.values()][:64]]
        try:
            await asyncio.to_thread(self.bridge_runtime["rpc"],"lease",value)
        except (OSError,ValueError):
            pass

    async def shutdown(self):
        await self.survey.stop()
        self.survey=FastSurvey(self)
        self.live.close()
        if self.bridge_lease_job:
            await self.bridge_lease_job
            await self.update_bridge_lease(True)
            self.bridge_lease_job=None
        if self.links:
            await self.links.close()
            self.links=None
        if self.sync:
            await self.sync.close()
            self.sync=None
        if self.server:
            self.server.close()
            await self.server.wait_closed()
            self.server=None
        guests=list(self.guests)
        for task in guests: task.cancel()
        await asyncio.gather(*guests,return_exceptions=True)
        await self.end()
        self.pending.clear()
        self.known.clear()
        self.me=None

    async def command(self,op,arg):
        self.expire()
        if op in ("airCreate","airAccept","airTrackOpen","airLinkRoute","airLinkRedeem","airLinkCancel"):
            await self.survey.stop()
        if op in ("airTrackOpen","airTrackPoll","airTrackStop") and isinstance(arg,dict) and "live" in arg:
            if op!="airTrackStop":
                require(self.me and not self.room and self.route_current())
            if self.links and self.links.transport.fast:
                self.links.transport.fast.busy = True
            try:
                return await self.live.command(op,arg)
            finally:
                if self.links and self.links.transport.fast:
                    self.links.transport.fast.busy = bool(self.live.active or self.room)
        if op=="airEndpoint":return self.address(arg["device"])
        if op=="airEnable":
            self.session.noise.configure(arg.get("noise", "off"))
            await self.configure(arg["me"],arg["contacts"],arg["sync"],arg["own"],arg["versions"])
            return {"available":list(self.known)}
        elif op in ("airCreate","airAdd"):
            contacts=arg["contacts"]
            require(isinstance(contacts,list) and 1<=len(contacts)<=7 and len(set(contacts))==len(contacts))
            peers=[self.known[i] for i in contacts]
            if op=="airAdd":
                require(self.room and self.host==self.me["id"])
                require(all(self.delivery.get(v["id"])=="accepted" for v in self.roster[1:]))
            else:require(self.room is None)
            room=self.room or secrets.token_hex(32)
            packet={"room":room,"offer":secrets.token_hex(32),"cards":arg["cards"],"until":int(time.time())+120}
            require(len(packet["cards"])==len(peers)+1 and len(json.dumps(packet).encode())<LIMIT)
            policy=arg.get("cinema")
            self.start(room,[self.me]+[v for v,d in peers],self.me["id"],policy)
            if policy is not None:packet["cinema"]=policy["key"]
            try:
                self.sync.notify(contacts,packet["offer"])
            except Exception:
                await self.end()
                raise
            for v,d in peers:
                self.delivery[v["id"]]="sending"
                t=asyncio.create_task(self.deliver(v,d,packet))
                self.jobs.add(t); t.add_done_callback(self.jobs.discard)
        elif (op.startswith("airLink") or op.startswith("airEntry")) and not self.links:
            raise ValueError("Для Эфира дождитесь подключения быстрого профиля.")
        elif op in ("airEntryStatus", "airEntryStart", "airEntryStop"):
            require(arg == {})
            if op=="airEntryStart" and (Path.home()/".local/share/altnet/bridge-client/enabled").is_file():
                raise ValueError("Входящая точка Эфира использует системный Tor. При управляемых мостах доступен исходящий вход по приглашению.")
            if op != "airEntryStatus":
                await asyncio.to_thread(entry_control["change"], "start" if op == "airEntryStart" else "stop")
            return await asyncio.to_thread(entry_control["status"], self.links.transport_api)
        elif op=="airLinkCreate":
            generation = arg.get("generation")
            require(generation is None or isinstance(generation, str) and re.fullmatch("[a-f0-9]{64}", generation))
            return await self.links.create(generation)
        elif op=="airLinkRedeem":
            self.links.redeem(arg["link"],arg.get("allowMixed",False))
        elif op=="airLinkRoute":
            if "recommendations" in arg:
                require(set(arg) == {"recommendations"})
                self.links.recommendations.set_enabled(arg["recommendations"])
            else:
                await self.links.mixed_permission(arg.get("enable"))
        elif op=="airLinkApprove":
            self.links.approve(arg["pin"],arg["owner"])
        elif op=="airLinkCancel":
            self.links.cancel(arg["side"])
        elif op=="airNetworkInvite":
            require(self.sync and arg["contact"] in self.known)
            dev=self.known[arg["contact"]][0]["device"]
            self.sync.network.issue(self.sync.peers[dev])
        elif op in ("airNetworkJoin","airNetworkDecline"):
            require(self.sync is not None)
            self.sync.network.decide(arg["offer"],op=="airNetworkJoin")
            if op=="airNetworkJoin":await self.sync.refresh_directory()
        elif op=="airSkipUpdate":
            self.sync.skip(arg["device"],arg["hash"],arg.get("defer") is True and bool(self.room or self.live.active))
        elif op in ("airReputationSend","airChannelSync"):
            live = set(arg)=={"contact","token","device","stream","epoch"}
            require(self.sync and (live or (op=="airReputationSend" and set(arg) in ({"contact","token"},{"contact","token","device"})))
                    and arg["contact"] in self.known)
            return {"id":self.sync.reputation.queue(arg["contact"],arg["token"],arg.get("device"),
                    stream=arg.get("stream"),epoch=arg.get("epoch"),automatic=op=="airChannelSync")}
        elif op=="airReputationNext":
            require(self.sync and arg=={})
            return self.sync.reputation.next()
        elif op=="airReputationAck":
            require(self.sync and set(arg)=={"sender","device","id"})
            self.sync.reputation.acknowledge(arg["sender"],arg["device"],arg["id"])
            return None
        elif op=="airReputationDiscard":
            require(self.sync and set(arg)=={"sender","device","id"})
            self.sync.reputation.acknowledge(arg["sender"],arg["device"],arg["id"],discard=True)
            return None
        elif op=="airReputationStatus":
            require(self.sync and set(arg)=={"contact","id"})
            return self.sync.reputation.status(arg["contact"],arg["id"])
        elif op=="airOwnSyncSend":
            require(self.sync and set(arg)=={"device","token","version"})
            return {"id":self.sync.own_devices.queue(arg["device"],arg["token"],arg["version"])}
        elif op=="airOwnSyncNext":
            require(self.sync and arg=={})
            return self.sync.own_devices.next()
        elif op=="airOwnSyncAck":
            require(self.sync and set(arg)=={"device","id"})
            self.sync.own_devices.acknowledge(arg["device"],arg["id"])
            return None
        elif op=="airOwnSyncStatus":
            require(self.sync and set(arg)=={"device"})
            return self.sync.own_devices.status(arg["device"])
        elif op=="airPresented":
            offer=arg["offer"]
            require(offer in self.pending)
            self.sync.seen(offer)
        elif op=="airReadMissed":
            offer=arg["offer"]
            require(any(m["offer"]==offer for m in self.sync.missed()))
            self.sync.seen(offer)
        elif op=="airAccept":
            entry=self.pending[arg["room"]]
            known=self.known[entry[1]][0]
            require(any(all(v[k]==known[k] for k in ("id","address","certificate","device")) for v in arg["members"]))
            policy=arg.get("cinema")
            require((policy is None and entry[5] is None) or
                    (isinstance(policy,dict) and policy.get("key")==entry[5] and entry[5] is not None))
            self.start(entry[4],arg["members"],entry[1],policy)
            for key,other in list(self.pending.items()):
                if not other[3].done():other[3].set_result(key==arg["room"])
                self.pending.pop(key,None)
        elif op=="airDecline":
            entry=self.pending.pop(arg["room"],None)
            if entry and not entry[3].done():entry[3].set_result(False)
        elif op=="airLeave":await self.end()
        elif op=="airNoise":
            self.session.noise.configure(arg["preset"])
        elif op in ("airTrackOpen", "airTrackPush", "airTrackPoll", "airTrackStop"):
            require(self.room and self.room == arg.get("room"))
            if op == "airTrackOpen":
                require(not self.cinema)
                native = arg.get("native", False)
                device = arg.get("device", "")
                require(type(native) is bool and isinstance(device,str) and len(device)<=16)
                if native:
                    require(capture_module["capabilities"]().get(arg["source"]))
                source,fmt=arg.get("source"),arg.get("format")
                negotiate=arg.get("negotiate",False)
                require(type(negotiate) is bool)
                if negotiate and arg.get("asyncOpen") is True:
                    async def prepare(pending):
                        # Опрос пиров не занимает очередь команд голоса. Окно
                        # выбора открывается сразу, захват начнётся после согласия.
                        jobs=[asyncio.create_task(self.tracks.agreed_mode(source,fmt,arg.get("encoders"),arg.get("spatial") is True, arg.get("reserveFeedback") is True))]
                        if native and source=="screen":
                            jobs.append(asyncio.create_task(capture_module["screen_input"](track_module["FORMATS"][fmt][2])))
                        try:
                            answers=await asyncio.gather(*jobs)
                            if self.tracks.opening is not pending:return
                            selected,version=answers[0]
                            self.tracks.start(source,selected,pending,version)
                            if native:
                                self.tracks.job(capture_module["run"](self.tracks,self.tracks.local,
                                    track_module["FORMATS"][selected],video_module["camera_args"],device,
                                    track_module["MAX_FRAME"],answers[1] if len(answers)>1 else None,
                                    track_module["spatial_modes"](selected,version) if version>=2 else None))
                        finally:
                            for job in jobs:job.cancel()
                            await asyncio.gather(*jobs,return_exceptions=True)
                    return self.tracks.begin(source,fmt,prepare)
                if negotiate:
                    fmt = await self.tracks.agreed_format(source, fmt, arg.get("encoders"))
                track_id = self.tracks.start(source,fmt)
                if native:
                    self.tracks.job(capture_module["run"](self.tracks,self.tracks.local,
                        track_module["FORMATS"][fmt],video_module["camera_args"],device,track_module["MAX_FRAME"]))
                return {"id":track_id,"format":fmt} if negotiate else track_id
            if op == "airTrackPush":
                return self.tracks.push(arg)
            if op == "airTrackPoll":
                if arg.get("stageCounts") is True:
                    require(self.session.phase=="connected" and self.tracks.room==self.room)
                    return dict(self.tracks.stages)
                if "openStatus" in arg:return self.tracks.status(arg["openStatus"])
                return {**self.tracks.snapshot(arg.get("formats"), arg.get("busy"), arg.get("spatial"), arg.get("reserveFeedback")), "capture":capture_module["capabilities"]()}
            desc=self.tracks.local or self.tracks.opening
            if desc and desc["id"] == arg.get("id"):
                self.tracks.stop()
            return None
        elif op in ("airCameraOn", "airCameraOff", "airVideoFrames"):
            require(self.room and self.room == arg.get("room"))
            if op == "airCameraOn":
                require(self.permit(self.me["id"],2))
                require(self.tracks.local is None and self.tracks.opening is None)
                device = arg.get("device", "")
                require(isinstance(device, str) and len(device) <= 16)
                resume = arg.get("resume", False)
                require(type(resume) is bool)
                self.video.start(device, resume)
            elif op == "airCameraOff":
                self.video.stop()
            known = arg.get("known", {})
            require(isinstance(known, dict) and len(known) <= 8)
            return self.video.snapshot(known)
        elif op=="airMute":
            require(type(arg.get("muted")) is bool and self.room)
            require(arg["muted"] or self.permit(self.me["id"],1))
            self.session.mute(arg["muted"])
        elif op=="airReplica":
            require(self.sync and self.sync.copies)
            return await self.sync.copies.command(arg)
        elif op=="airPoll":
            if self.cinema:
                policy=arg.get("cinema") if isinstance(arg,dict) else None
                if not policy or policy.get("key")!=self.cinema or not all(
                        v["id"] in policy.get("seats",{}) for v in self.roster):
                    await self.end()
                else:
                    self.cinema_policy(policy,self.host,[v["id"] for v in self.roster])
            if not self.route_current():
                await self.shutdown()
                raise ValueError("Локальный маршрут изменился.")
            if isinstance(arg,dict) and "probe" in arg:
                await self.survey.select(arg["probe"])
            if self.me and time.monotonic()>=self.next_bridge_lease and (not self.bridge_lease_job or self.bridge_lease_job.done()):
                self.next_bridge_lease=time.monotonic()+5
                self.bridge_lease_job=asyncio.create_task(self.update_bridge_lease())
        else:raise ValueError("Неизвестное действие.")
        state=self.session.state()
        await self.advance_call(state["phase"])
        inv=next(iter(self.pending.items()),None)
        update=self.sync.next_update() if self.sync else None
        return {"survey":self.survey.report(),"liveActive":bool(self.live.active),"replicas":self.sync.copies.report() if self.sync and self.sync.copies else None,
                **({"cinema":self.cinema} if self.cinema else {}),
                "links":await self.links.status() if self.links else {}, "room":self.room,"host":self.host,"roster":[v["id"] for v in self.roster],"state":state,"delivery":self.delivery,
                "update":update,"missed":self.sync.missed() if self.sync else [],
                "networkInvites":self.sync.network.pending() if self.sync else [],
                "invite":({"room":inv[0],"group":inv[1][4],"sender":inv[1][1],"cards":inv[1][2],**({"cinema":inv[1][5]} if inv[1][5] else {})} if inv else None)}


    async def advance_call(self, phase):
        if phase == "connected" or not self.room:
            self.last_connected_room = self.room
        if self.links:
            if getattr(self.links.transport, "fast", None):
                self.links.transport.fast.busy = bool(self.room or self.live.active)
                if self.room and getattr(self.links, "recommendations", None):
                    # An in-progress call does not extend an expired peer lease.
                    await self.links.restore_transport(pending_call=True)
            waiting = bool(self.room and self.room == self.last_connected_room and phase == "waiting")
            if self.room and phase == "waiting" and not waiting:
                # The invitation can be queued while the signed entry is down.
                # Keep restoring the saved primary before the first acceptance.
                if await self.links.restore_transport(pending_call=True):
                    for wake in self.wakes.values():
                        wake.set()
                # A pinned signalling answer (or our acceptance of an inbound
                # call) authorizes preparing both network paths before first PCM.
                waiting = self.host != self.me["id"] or "accepted" in self.delivery.values()
            await self.links.transport.recover_call(waiting, connected=bool(self.room and phase == "connected"))
            if self.session.room:
                self.session.room.route_received(self.links.transport.last_incoming(),self.links.transport.last_guard_return(),
                                                 self.links.transport.pinned_received,
                                                 getattr(self.links.transport.fast,"returned_at",0))

    async def commands(self, reader):
        # Keep recovery and UI commands serialized. A background window can
        # throttle its timers, so an accepted call owns its own wakeup.
        while True:
            pending = asyncio.create_task(reader.readline())
            try:
                while self.links and (self.room or self.links.saved or getattr(self.links,'operator',None)
                                   or (getattr(self.links,'recommendations',None) and self.known)):
                    recovering = self.last_connected_room == self.room and self.session.phase == "waiting"
                    timeout = (.35 if recovering else 1) if self.room else max(.2, self.links.next_restore - time.monotonic())
                    done, _ = await asyncio.wait([pending], timeout=timeout)
                    if done:
                        break
                    if not self.route_current():
                        await self.shutdown()
                        break
                    try:
                        if self.room:
                            await self.advance_call(self.session.phase)
                        else:
                            await self.links.restore_transport()
                    except OSError:
                        continue
                line = await pending
            finally:
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
            if not line:
                return
            yield line
            # An unlocked profile can receive UI commands faster than the idle
            # timer. Service its deadline after the command, including lock/close.
            if self.links and not self.room and (self.links.saved or getattr(self.links,'operator',None)
                                   or (getattr(self.links,'recommendations',None) and self.known)) and time.monotonic() >= self.links.next_restore:
                if self.route_current():
                    await self.links.restore_transport()
                else:
                    await self.shutdown()


async def serve(voice):
    lobby=Lobby(voice)
    loop=asyncio.get_running_loop()
    reader=asyncio.StreamReader(limit=512*1024)
    pipe,_=await loop.connect_read_pipe(lambda:asyncio.StreamReaderProtocol(reader),sys.stdin.buffer)
    task=asyncio.current_task()
    for sig in (signal.SIGINT,signal.SIGTERM):loop.add_signal_handler(sig,task.cancel)
    try:
        async for line in lobby.commands(reader):
            try:
                cmd=json.loads(line)
                value=await lobby.command(cmd["op"],cmd["arg"])
                result={"value":value}
            except track_module["TrackUnavailable"] as exc:
                result={"error":str(exc)}
            except (KeyError,ValueError,TypeError,OSError,sqlite3.Error,subprocess.SubprocessError,voice.VoiceError) as exc:
                result={"error":str(exc)[:160] if isinstance(exc,ValueError) and str(exc).startswith(("Для приглашения","Это устройство уже подключено","Приглашение больше недоступно","Для Эфира","Несколько контактов","Карточки участников")) else "Не удалось выполнить действие. Проверьте быстрый профиль и подключение к Yggdrasil."}
            print(json.dumps(result,ensure_ascii=True),flush=True)
    finally:
        pipe.close()
        await lobby.shutdown()
        if lobby.watch_route:lobby.watch_route.close()
