"""Обновление быстрых карточек и личные уведомления между проверенными устройствами."""
import asyncio
import base64
from contextlib import suppress
import hashlib
import hmac
import ipaddress
import json
import os
from pathlib import Path
import secrets
import runpy
from contextlib import contextmanager
import socket
import sqlite3
import ssl
import struct
import subprocess
import time

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

PORT = 17908
GROUP = "239.255.179.8"
TTL = 7 * 86400
LIMIT = 384 * 1024
MESH = ipaddress.IPv6Network("200::/8")


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def b64(raw):
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def binary(value):
    return base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)


def mac(key, label):
    return hmac.digest(key, label.encode(), "sha256")


def seal(key, label, value):
    nonce = os.urandom(12)
    return b64(nonce + ChaCha20Poly1305(mac(key, label)).encrypt(nonce, encode(value), label.encode()))


def unseal(key, label, token):
    raw = binary(token)
    return json.loads(ChaCha20Poly1305(mac(key, label)).decrypt(raw[:12], raw[12:], label.encode()))


def valid_id(value):
    return isinstance(value,str) and len(value)==64 and all(c in "0123456789abcdef" for c in value)


def check(ok):
    if not ok:
        raise ValueError("Некорректный обмен карточками.")


def route(address, pin):
    ip=ipaddress.IPv6Address(address)
    check(ip in MESH and "%" not in address and valid_id(pin))
    return str(ip),pin


def pin(value):
    return hashlib.sha256(base64.b64decode(value,validate=True)).hexdigest()


class Mailbox:
    """На диске остаются только зашифрованные записи, сроки и непрозрачные индексы."""
    def __init__(self, path, key):
        self.key=key
        self.db=sqlite3.connect(path,isolation_level=None)
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("CREATE TABLE IF NOT EXISTS mail (slot TEXT, tag TEXT, k TEXT, until INTEGER, body TEXT, PRIMARY KEY(slot,k))")
        self.prune()

    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def prune(self):
        self.db.execute("DELETE FROM mail WHERE until<=?",(int(time.time()),))

    def put(self, slot, tag, ref, value, until, quota=512):
        k=b64(mac(self.key,slot+ref))
        if self.db.execute("SELECT 1 FROM mail WHERE slot=? AND k=?",(slot,k)).fetchone():
            return
        if self.db.execute("SELECT COUNT(*) FROM mail WHERE slot=?",(slot,)).fetchone()[0]>=quota:
            self.prune()
            check(self.db.execute("SELECT COUNT(*) FROM mail WHERE slot=?",(slot,)).fetchone()[0]<quota)
        self.db.execute("INSERT INTO mail VALUES(?,?,?,?,?)",(slot,tag,k,until,seal(self.key,slot,value)))

    def rows(self,slot):
        return [(k,t,unseal(self.key,slot,body)) for k,t,body in self.db.execute(
            "SELECT k,tag,body FROM mail WHERE slot=? AND until>? ORDER BY rowid DESC",(slot,int(time.time())))]

    def get(self,slot,ref):
        row=self.db.execute("SELECT body FROM mail WHERE slot=? AND k=? AND until>?",
                            (slot,b64(mac(self.key,slot+ref)),int(time.time()))).fetchone()
        return unseal(self.key,slot,row[0]) if row else None

    def remove(self,slot,ref):
        self.db.execute("DELETE FROM mail WHERE slot=? AND k=?",(slot,b64(mac(self.key,slot+ref))))

    def has(self,slot,ref):
        return bool(self.db.execute("SELECT 1 FROM mail WHERE slot=? AND k=? AND until>?",(slot,b64(mac(self.key,slot+ref)),int(time.time()))).fetchone())


class Meeting:
    """Посредник сопоставляет короткоживущие парные метки внутри проверенных сеансов."""
    window = 300
    lifetime = 150
    batch = 64
    owner_limit = 512
    total_limit = 4096

    def __init__(self, sync):
        self.sync=sync
        self.db=sync.mail.db
        self.db.execute("CREATE TABLE IF NOT EXISTS meeting (owner TEXT, slot TEXT, expires INTEGER, box TEXT, PRIMARY KEY(owner,slot))")
        self.db.execute("CREATE INDEX IF NOT EXISTS meeting_slot ON meeting(slot)")
        self.owners={p["auth"]:p.get("since",0) for p in sync.peers.values()}
        self.cursor={}
        self.prune()

    def prune(self):
        self.db.execute("DELETE FROM meeting WHERE expires<=?",(int(time.time()),))

    def offers(self, via, now):
        # Здоровое прямое соединение обходится без посредников.
        missing=[p for p in self.sync.peers.values() if p is not via and (not p["route"] or p.get("failed"))]
        start=self.cursor.get(via["dev"],0)%max(1,len(missing))
        batch=(missing[start:]+missing[:start])[:self.batch//2]
        self.cursor[via["dev"]]=start+len(batch)
        requests={}
        rows=[]
        for p in batch:
            epoch=now//self.window
            # Соседние клиенты могут оказаться по разные стороны границы интервала.
            buckets=(epoch,epoch-1) if now%self.window<self.lifetime+45 else (epoch,)
            for bucket in buckets:
                label=b64(mac(p["key"],"meeting-slot-v1:"+str(bucket)))
                cache=p.setdefault("meet_offers",{})
                for old in list(cache):
                    if cache[old]["expires"]<=now:del cache[old]
                if label not in cache or cache[label]["expires"]<=now+self.lifetime-45:
                    info={"slot":label,"at":now,"address":self.sync.me["address"],"pin":self.sync.local_pin}
                    token=seal(p["key"],"meeting-route-v1:"+p["dev"],info)
                    cache[label]={"slot":label,"expires":now+self.lifetime,"box":token}
                rows.append(cache[label])
                requests[label]=p
        return rows,requests

    def valid(self,item,now):
        return (isinstance(item,dict) and set(item)=={"slot","expires","box"}
                and isinstance(item["slot"],str) and len(item["slot"])==43
                and isinstance(item["box"],str) and 64<=len(item["box"])<=640
                and type(item["expires"]) is int and now<item["expires"]<=now+self.lifetime+45)

    def match(self,via,offers,now):
        check(isinstance(offers,list) and len(offers)<=self.batch)
        found=[]
        owner=via["auth"]
        check(owner in self.owners)
        if not offers:return found
        with self.sync.mail.transaction():
            self.db.execute("DELETE FROM meeting WHERE expires<=?",(now,))
            for item in offers:
                if not self.valid(item,now):continue
                slot=item["slot"]
                # Лишь непосредственный автор может оставить предложение. Ответы не пересылаются дальше.
                matches=self.db.execute("SELECT owner,expires,box FROM meeting WHERE slot=? AND owner<>? ORDER BY expires DESC",(slot,owner))
                for author,expires,box in matches:
                    if author in self.owners and expires-self.lifetime>=self.owners[author] and len(found)<self.batch:
                        found.append({"slot":slot,"expires":expires,"box":box})
                previous=self.db.execute("SELECT expires FROM meeting WHERE owner=? AND slot=?",(owner,slot)).fetchone()
                if previous and previous[0]>=item["expires"]:continue
                if not previous and (self.db.execute("SELECT count(*) FROM meeting WHERE owner=?",(owner,)).fetchone()[0]>=self.owner_limit
                                     or self.db.execute("SELECT count(*) FROM meeting").fetchone()[0]>=self.total_limit):continue
                self.db.execute("INSERT OR REPLACE INTO meeting VALUES(?,?,?,?)",(owner,slot,item["expires"],item["box"]))
        return found

    def learn(self,requested,replies,now):
        check(isinstance(replies,list) and len(replies)<=self.batch)
        for row in replies:
            if not self.valid(row,now):continue
            p=requested.get(row["slot"])
            if not p or self.sync.peers.get(p["dev"]) is not p:continue
            try:
                msg=unseal(p["key"],"meeting-route-v1:"+self.sync.self_device,row["box"])
                check(isinstance(msg,dict) and set(msg)=={"slot","at","address","pin"} and msg["slot"]==row["slot"]
                      and type(msg["at"]) is int and msg["at"]>=p.get("since",0)
                      and msg["at"]+self.lifetime==row["expires"] and msg["at"]>p.get("hint_seen",0))
                target=route(msg["address"],msg["pin"])
                check(target[0]!=self.sync.me["address"])
            except (ValueError,TypeError,KeyError,InvalidTag):
                continue
            p["hint_seen"]=msg["at"]
            if (not p["route"] or p.get("failed")) and target!=p["route"]:
                p["candidate"]=(target,row["expires"])
                p["next"]=0


class NetworkInvitations:
    """Персональные приглашения через прямой сеанс двух проверенных устройств."""
    lifetime=86400
    def __init__(self,sync):
        self.sync=sync
        self.mail=sync.mail
        self.api=runpy.run_path(str(Path(__file__).with_name("meeting_catalog.py")))
        self.inbox={item["device"]:item for _,_,item in self.mail.rows("network-in") if item["device"] in sync.peers}

    def catalog(self):
        return self.api["open_network"](self.sync)

    def issue(self,peer):
        catalog=self.catalog()
        if not catalog or catalog.until<=time.time():
            raise ValueError("Для приглашения нужен действующий каталог вашей сети.")
        row=self.mail.db.execute("SELECT packet FROM directory_catalog WHERE issuer=? AND rev=?",
                                 (catalog.public,catalog.rev)).fetchone()
        now=int(time.time())
        until=min(now+self.lifetime,catalog.until)
        if not row or until<=now:raise ValueError("Для приглашения обновите каталог сети.")
        config=dict(issuer=catalog.public.hex(),readKey=catalog.read_key.hex(),mirrors=catalog.mirrors)
        offer=secrets.token_hex(32)
        body=dict(id=offer,at=now,until=until,sender=self.sync.me["id"],device=self.sync.self_device,
                  target=peer["id"],to=peer["dev"],config=config,packet=b64(row[0]))
        envelope=dict(id=offer,box=seal(peer["key"],"network-invite-v1:"+peer["dev"],body))
        with self.mail.transaction():
            self.mail.remove("network-out",peer["dev"])
            self.mail.put("network-out","",peer["dev"],dict(at=now,envelope=envelope),until,256)
        peer["next"]=0

    def outgoing(self,p):
        fields={}
        item=self.mail.get("network-out",p["dev"])
        if item and item["at"]>=p.get("since",0):fields["networkOffer"]=item["envelope"]
        ack=self.mail.get("network-ack",p["dev"])
        if ack:fields["networkReceipt"]=ack
        return fields

    def unpack(self,p,envelope,now):
        check(self.sync.peers.get(p["dev"]) is p and isinstance(envelope,dict) and valid_id(envelope.get("id"))
              and isinstance(envelope.get("box"),str) and len(envelope["box"])<=24576)
        body=unseal(p["key"],"network-invite-v1:"+self.sync.self_device,envelope["box"])
        check(isinstance(body,dict) and body["sender"]==p["id"] and body["device"]==p["dev"]
              and body["to"]==self.sync.self_device and body["target"]==self.sync.me["id"] and body["id"]==envelope["id"]
              and type(body["at"]) is int and type(body["until"]) is int and p.get("since",0)<=body["at"]<=now+60
              and body["at"]<body["until"]<=body["at"]+self.lifetime and now<body["until"])
        cfg=body["config"]
        check(isinstance(cfg,dict) and set(cfg)=={"issuer","readKey","mirrors"})
        self.api["mirrors"](cfg["mirrors"])
        packet=binary(body["packet"])
        _,expiry,_=self.api["verify"](packet,self.api["key"](cfg["issuer"]),now,self.api["key"](cfg["readKey"]))
        check(body["until"]<=expiry)
        return body,packet

    def receive(self,p,data):
        dev=p["dev"]
        ack=data.get("networkReceipt")
        if valid_id(ack):
            item=self.mail.get("network-out",dev)
            if item and item["envelope"]["id"]==ack:self.mail.remove("network-out",dev)
        envelope=data.get("networkOffer")
        if envelope is None:return
        now=int(time.time())
        body,_=self.unpack(p,envelope,now)
        offer=body["id"]
        stored=None
        with self.mail.transaction():
            if not self.mail.has("network-handled",offer) and not self.catalog():
                prior=self.mail.get("network-in",dev)
                if prior and prior["id"]!=offer and prior["at"]>body["at"]:return
                stored=dict(id=offer,at=body["at"],until=body["until"],sender=p["id"],device=dev,issuer=body["config"]["issuer"],envelope=envelope)
                self.mail.remove("network-in",dev)
                self.mail.put("network-in","",dev,stored,body["until"],256)
            self.mail.remove("network-ack",dev)
            self.mail.put("network-ack","",dev,offer,body["until"],256)
        if stored:self.inbox[dev]=stored

    def pending(self):
        now=int(time.time())
        return [{k:v[k] for k in ("id","sender","issuer","until")} for dev,v in self.inbox.items()
                if dev in self.sync.peers and v["at"]>=self.sync.peers[dev].get("since",0) and v["until"]>now]

    def decide(self,offer,join):
        check(valid_id(offer))
        with self.mail.transaction():
            for dev,p in self.sync.peers.items():
                item=self.inbox.get(dev)
                if not item or item["id"]!=offer:continue
                item=self.mail.get("network-in",dev)
                check(item and item["id"]==offer)
                body,packet=self.unpack(p,item["envelope"],int(time.time()))
                if join:
                    config=body["config"]
                    prior=self.catalog()
                    if prior and (prior.public.hex()!=config["issuer"] or prior.read_key.hex()!=config["readKey"]):
                        raise ValueError("Это устройство уже подключено к другой сети.")
                    if not prior:self.mail.put("network-member","","current",config,2**62,1)
                    self.catalog().accept(packet)
                self.mail.put("network-handled","",offer,True,body["until"]+60)
                self.mail.remove("network-in",dev)
                if join:self.mail.db.execute("DELETE FROM mail WHERE slot='network-in'")
                break
            else:raise ValueError("Приглашение больше недоступно.")
        self.inbox.pop(dev,None)
        if join:
            # После выбора сети другие старые предложения больше не являются приглашениями к первому входу.
            self.inbox.clear()


class Beacon(asyncio.DatagramProtocol):
    def __init__(self,sync):
        self.sync=sync

    def datagram_received(self,packet,_addr):
        if len(packet)>500:return
        try:self.sync.hear(packet)
        except Exception:pass


class Sync:
    def __init__(self,lobby):
        self.lobby=lobby
        self.me=lobby.me
        self.self_device=self.me["device"]
        self.local_pin=pin(self.me["certificate"])
        self.peers={}
        self.tokens={}
        self.updates={}
        self.deferred={}
        self.active=set()
        self.handlers=set()
        self.receivers=set()
        self.beacon=None
        self.server=None
        self.worker=None
        self.directory_worker=None
        self.mail=None
        self.interfaces=[]
        self.tags={}
        self.beacon_epoch=None
        self.next_beacons={}
        self.cursor=0

    async def start(self,settings,own,contacts):
        self.own=own
        self.own_hash=hashlib.sha256(own.encode()).hexdigest()
        self.mail=Mailbox(self.lobby.pair.parent/"fast-mail.sqlite",binary(settings["storage"]))
        for p in settings["peers"]:
            who,dev,key=p["id"],p["device"],binary(p["key"])
            check(valid_id(who) and valid_id(dev) and len(key)==32 and dev not in self.peers)
            dst=next((m for m,_ in self.lobby.known.values() if m["id"]==who and m["device"]==dev),None)
            self.peers[dev]={"id":who,"dev":dev,"key":key,"route":route(dst["address"],pin(dst["certificate"])) if dst else None,
                "since":p.get("since",0),"next":0,"delay":2,"last":0,"tx":b64(mac(key,"notice:"+dev)),"rx":b64(mac(key,"notice:"+self.self_device)),
                "auth":b64(mac(key,"peer:"+dev))}
        self.tokens={c["device"]:c["hash"] for c in contacts}
        self.in_tags={p["rx"]:p for p in self.peers.values()}
        self.auth={p["auth"]:p for p in self.peers.values()}
        self.meeting=Meeting(self)
        self.network=NetworkInvitations(self)
        if not self.peers:
            await self.refresh_directory()
            return
        sslctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        sslctx.minimum_version=sslctx.maximum_version=ssl.TLSVersion.TLSv1_3
        sslctx.num_tickets=0
        sslctx.load_cert_chain(self.lobby.pair/"cert",self.lobby.pair/"key")
        sock=self.lobby.bound(None,PORT,True)
        try:
            self.server=await asyncio.start_server(self.receive,sock=sock,ssl=sslctx,ssl_handshake_timeout=4,backlog=8)
        except BaseException:
            sock.close()
            raise
        # Одноадресный обмен работает и без обнаружения соседей в локальной сети.
        with suppress(OSError,subprocess.SubprocessError,ValueError):
            await self.discovery()
        self.worker=asyncio.create_task(self.loop())
        await self.refresh_directory()

    async def refresh_directory(self):
        if self.directory_worker:
            self.directory_worker.cancel()
            await asyncio.gather(self.directory_worker,return_exceptions=True)
        directory=runpy.run_path(str(Path(__file__).with_name("meeting_directory.py")))
        self.directory_worker=asyncio.create_task(directory["discover"](self))

    async def discovery(self):
        rows=json.loads(subprocess.check_output(["/usr/sbin/ip","-j","-4","address","show","up"],timeout=3))
        self.interfaces=[a["local"] for row in rows if "MULTICAST" in row.get("flags",[]) for a in row["addr_info"]
                         if ipaddress.IPv4Address(a["local"]).is_private and not ipaddress.IPv4Address(a["local"]).is_loopback]
        if not self.interfaces:return
        sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
            sock.setsockopt(socket.IPPROTO_IP,socket.IP_MULTICAST_TTL,1)
            sock.bind(("",PORT))
            for local in self.interfaces:
                with suppress(OSError):
                    sock.setsockopt(socket.IPPROTO_IP,socket.IP_ADD_MEMBERSHIP,socket.inet_aton(GROUP)+socket.inet_aton(local))
            self.beacon_sock=sock
            self.beacon,_=await asyncio.get_running_loop().create_datagram_endpoint(lambda:Beacon(self),sock=sock)
        except BaseException:
            sock.close()
            raise

    def hear(self,packet):
        epoch=int(time.time())//60
        if self.beacon_epoch!=epoch:
            self.tags={mac(p["key"],"lan:"+self.self_device+str(t))[:12]:p for p in self.peers.values() for t in (epoch-1,epoch,epoch+1)}
            self.beacon_epoch=epoch
        p=self.tags.get(packet[:12])
        if not p:return
        msg=unseal(p["key"],"beacon:"+self.self_device,packet[12:].decode())
        check(abs(time.time()-msg["at"])<=90 and msg["at"]>p.get("beacon_time",0))
        target=route(msg["address"],msg["pin"])
        p["beacon_time"]=msg["at"]
        if p["route"]!=target or not p["last"]:
            p["route"]=target
            p["next"]=0

    def announce(self,p,now):
        if not self.beacon or now<self.next_beacons.get(p["dev"],0) or (p["last"] and now-p["last"]<90):return False
        self.next_beacons[p["dev"]]=now+min(180,max(12,p["delay"]*2))
        wall=int(time.time())
        label="lan:"+p["dev"]+str(wall//60)
        body={"address":self.me["address"],"pin":self.local_pin,"at":wall}
        packet=mac(p["key"],label)[:12]+seal(p["key"],"beacon:"+p["dev"],body).encode()
        for local in self.interfaces:
            with suppress(OSError):
                self.beacon_sock.setsockopt(socket.IPPROTO_IP,socket.IP_MULTICAST_IF,socket.inet_aton(local))
                self.beacon.sendto(packet,(GROUP,PORT))
        return True

    def notify(self,ids,offer):
        now=int(time.time())
        with self.mail.transaction():
            for p in self.peers.values():
                if p["id"] not in ids:continue
                body={"offer":offer,"at":now}
                box=seal(p["key"],"missed:"+p["dev"],body)
                item={"tag":p["tx"],"box":box,"expires":now+TTL}
                self.mail.put("out",p["tx"],offer+p["dev"],item,now+TTL)
        for p in self.peers.values():p["next"]=0

    def seen(self,offer):
        with self.mail.transaction():
            self.mail.put("seen","",offer,True,int(time.time())+TTL+120,2048)
            self.mail.remove("in",offer)

    def missed(self):
        now=time.time()
        known={p["id"]:p.get("since",0) for p in self.peers.values()}
        return [m for _,_,m in self.mail.rows("in") if m["sender"] in known and m["at"]>=known[m["sender"]]
                and m.get("received",m["at"])<=now-6 and not self.mail.has("seen",m["offer"])][:16]

    def collect(self,wanted):
        items=[v for _,t,v in self.mail.rows("out") if any(p["tx"]==t for p in self.peers.values())]
        items.extend(v for _,t,v in self.mail.rows("relay") if t in wanted)
        if len(items)>24:
            i=self.cursor%len(items)
            self.cursor+=24
            items=(items+items)[i:i+24]
        return items

    def ingest(self,p,items):
        now=int(time.time())
        check(isinstance(items,list) and len(items)<=24)
        for item in items:
            check(isinstance(item,dict) and set(item)=={"tag","box","expires"} and len(item["tag"])==43 and len(item["box"])<=512)
            until=item["expires"]
            if type(until) is not int or not now<until<=now+TTL+90:continue
            source=self.in_tags.get(item["tag"])
            if source:
                msg=unseal(source["key"],"missed:"+self.self_device,item["box"])
                check(valid_id(msg["offer"]) and type(msg["at"]) is int and now-TTL<msg["at"]<=now+90 and until==msg["at"]+TTL)
                if msg["at"]>=source.get("since",0) and not self.mail.has("seen",msg["offer"]):
                    self.mail.put("in",item["tag"],msg["offer"],{**msg,"sender":source["id"],"received":now},until)
            elif item["tag"] not in {v["tx"] for v in self.peers.values()}:
                # Ограничиваем долю диска одного проверенного отправителя.
                ref=hashlib.sha256(item["box"].encode()).hexdigest()
                if self.mail.has("relay",ref):continue
                budget="relay-"+p["auth"]
                if len(self.mail.rows(budget))>=128:continue
                self.mail.put("relay",item["tag"],ref,item,until)
                self.mail.put(budget,"",ref,True,until,128)

    def payload(self,p,seen,wanted):
        return {"card":self.own if seen!=self.own_hash else None,"items":self.collect(wanted),**self.network.outgoing(p)}

    def accept_payload(self,p,data):
        self.ingest(p,data["items"])
        with suppress(*self.network.api["ERRORS"]):
            self.network.receive(p,data)
        token=data["card"]
        if token is not None:
            check(isinstance(token,str) and token.startswith("alt://contact/v1/") and len(token)<300000)
            if hashlib.sha256(token.encode()).hexdigest()!=self.tokens.get(p["dev"]) and token!=self.deferred.get(p["dev"],{}).get("card"):
                self.updates[p["dev"]]={"hash":hashlib.sha256(token.encode()).hexdigest(),"sender":p["id"],"device":p["dev"],"card":token}
        p["last"]=time.monotonic()
        self.lobby.wake_delivery(p["id"])

    def skip(self,dev,version,defer):
        update=self.updates.get(dev)
        if not update or update["hash"]!=version:return
        self.updates.pop(dev)
        if defer:self.deferred[dev]=update
        else:self.tokens[dev]=hashlib.sha256(update["card"].encode()).hexdigest()

    def next_update(self):
        if not self.lobby.room and self.deferred:
            for dev,value in self.deferred.items():self.updates.setdefault(dev,value)
            self.deferred.clear()
        return next(iter(self.updates.values()),None)

    async def read(self,reader):
        n=int.from_bytes(await asyncio.wait_for(reader.readexactly(4),5),"big")
        check(0<n<=LIMIT)
        return json.loads(await asyncio.wait_for(reader.readexactly(n),5))

    async def write(self,w,obj):
        data=encode(obj)
        if len(data)>LIMIT and "meet1" in obj:
            # При большом первом обмене карточками поиск продолжится в следующем сеансе.
            data=encode({k:v for k,v in obj.items() if k!="meet1"})
        check(len(data)<=LIMIT)
        w.write(struct.pack(">I",len(data))+data)
        await asyncio.wait_for(w.drain(),5)

    def wanted(self):
        return list(self.in_tags)[:1024]

    async def receive(self,reader,w):
        task=asyncio.current_task()
        try:
            check(len(self.receivers)<8)
            self.receivers.add(task)
            challenge=secrets.token_hex(32)
            await self.write(w,{"challenge":challenge})
            hello=await self.read(reader)
            p=self.auth[hello["tag"]]
            expected=b64(mac(p["key"],"login:"+challenge+self.local_pin))
            check(hmac.compare_digest(expected,hello["proof"]))
            nonce=hello["nonce"]
            check(valid_id(nonce))
            server_proof=b64(mac(p["key"],"server:"+nonce+challenge+self.local_pin))
            wants=hello["want"]
            check(isinstance(wants,list) and len(wants)<=1024 and all(isinstance(t,str) and len(t)==43 for t in wants))
            reply={"proof":server_proof,"want":self.wanted(),"seen":self.tokens.get(p["dev"]),"payload":self.payload(p,hello["seen"],set(wants))}
            requested={}
            if "meet1" in hello:
                now=int(time.time())
                offers,requested=self.meeting.offers(p,now)
                reply["meet1"]={"offers":offers,"matches":self.meeting.match(p,hello["meet1"],now)}
            await self.write(w,reply)
            data=await self.read(reader)
            self.accept_payload(p,data)
            if requested:self.meeting.learn(requested,data.get("meet1",[]),int(time.time()))
            await self.write(w,{"ok":True})
        except Exception:pass
        finally:
            self.receivers.discard(task)
            w.close()

    async def exchange(self,p):
        w=sock=None
        try:
            candidate=p.pop("candidate",None)
            chosen=candidate[0] if candidate and candidate[1]>time.time() else p["route"]
            if not chosen:return
            addr,digest=chosen
            sock=self.lobby.bound(addr,PORT)
            ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.minimum_version=ctx.maximum_version=ssl.TLSVersion.TLSv1_3
            ctx.check_hostname=False
            ctx.verify_mode=ssl.CERT_NONE  # Точный отпечаток проверяется до чтения и записи данных.
            await asyncio.wait_for(asyncio.get_running_loop().sock_connect(sock,(addr,PORT)),4)
            reader,w=await asyncio.open_connection(sock=sock,ssl=ctx,server_hostname="",ssl_handshake_timeout=4)
            check(hmac.compare_digest(hashlib.sha256(w.get_extra_info("ssl_object").getpeercert(True)).hexdigest(),digest))
            challenge=(await self.read(reader))["challenge"]
            check(valid_id(challenge))
            nonce=secrets.token_hex(32)
            offers,requested=self.meeting.offers(p,int(time.time()))
            await self.write(w,{"meet1":offers,"nonce":nonce,"tag":b64(mac(p["key"],"peer:"+self.self_device)),"proof":b64(mac(p["key"],"login:"+challenge+digest)),
                            "seen":self.tokens.get(p["dev"]),"want":self.wanted()})
            response=await self.read(reader)
            check(hmac.compare_digest(response["proof"],b64(mac(p["key"],"server:"+nonce+challenge+digest))))
            wants=response["want"]
            check(isinstance(wants,list) and len(wants)<=1024 and all(isinstance(t,str) and len(t)==43 for t in wants))
            self.accept_payload(p,response["payload"])
            outgoing=self.payload(p,response["seen"],set(wants))
            if "meet1" in response:
                meeting=response["meet1"]
                now=int(time.time())
                self.meeting.learn(requested,meeting["matches"],now)
                outgoing["meet1"]=self.meeting.match(p,meeting["offers"],now)
            await self.write(w,outgoing)
            check((await self.read(reader))=={"ok":True})
            p["route"]=chosen
            p["failed"]=False
            p["delay"]=2
            recent_search=any(time.monotonic()-v.get("search_since",0)<90 for v in requested.values())
            full_batch=len({v["dev"] for v in requested.values()})>=self.meeting.batch//2
            p["next"]=time.monotonic()+(12 if (recent_search or full_batch) and "meet1" in response else 40)
        except Exception:
            if not p.get("failed"):
                p["failed"]=True
                p["search_since"]=time.monotonic()
                for relay in self.peers.values():
                    if relay is not p and relay["last"]:relay["next"]=0
            p["next"]=0 if p.get("candidate") else time.monotonic()+p["delay"]
            p["delay"]=min(90,p["delay"]*2)
        finally:
            if w:w.close()
            elif sock:sock.close()
            self.active.discard(p["dev"])

    async def loop(self):
        prune_at=0
        while True:
            now=time.monotonic()
            if now>=prune_at:
                self.mail.prune()
                self.meeting.prune()
                prune_at=now+150
            announced=0
            for p in self.peers.values():
                if announced<4 and self.announce(p,now):announced+=1
            due=[p for p in self.peers.values() if (p["route"] or p.get("candidate")) and p["dev"] not in self.active and p["next"]<=now]
            due.sort(key=lambda p:(not bool(p.get("candidate")),p["next"]))
            for p in due[:max(0,2-len(self.active))]:
                self.active.add(p["dev"])
                job=asyncio.create_task(self.exchange(p))
                self.handlers.add(job)
                job.add_done_callback(self.handlers.discard)
            await asyncio.sleep(1)

    async def close(self):
        if self.beacon:self.beacon.close()
        if self.server:
            self.server.close()
            await self.server.wait_closed()
        tasks=list(self.handlers|self.receivers)
        if self.worker:tasks.append(self.worker)
        if self.directory_worker:tasks.append(self.directory_worker)
        for task in tasks:task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        if self.mail:self.mail.db.close()

