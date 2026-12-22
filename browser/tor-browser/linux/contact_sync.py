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
import sqlite3
import ssl
import struct
import time

from cryptography.exceptions import InvalidTag, InvalidSignature
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

PORT = 17908
TTL = 7 * 86400
LIMIT = 384 * 1024
REPUTATION_LIMIT = 60000
DEVICE_PACKET_LIMIT = 220000
# Очередь данных своих устройств не истекает: удаляется только после ACK.
# Повторные ACK/seen могут истекать; старая запись тогда будет снова проверена UI.
DEVICE_PENDING_UNTIL = 2**62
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

    def clear_slot(self, slot):
        self.db.execute("DELETE FROM mail WHERE slot=?", (slot,))

    def remove(self,slot,ref):
        self.db.execute("DELETE FROM mail WHERE slot=? AND k=?",(slot,b64(mac(self.key,slot+ref))))

    def has(self,slot,ref):
        return bool(self.db.execute("SELECT 1 FROM mail WHERE slot=? AND k=? AND until>?",(slot,b64(mac(self.key,slot+ref)),int(time.time()))).fetchone())


class ReputationDelivery:
    """Durable, explicit delivery between already authenticated fast contacts."""
    def __init__(self, sync):
        self.sync = sync
        self.cursors = {}

    def rotate(self, slot):
        rows = [value for _, _, value in self.sync.mail.rows(slot)]
        if not rows:
            return []
        cursor = self.cursors.get(slot, 0) % len(rows)
        self.cursors[slot] = cursor + min(32, len(rows))
        return (rows + rows)[cursor:cursor + min(32, len(rows))]

    def queue(self, contact, token, device=None, *, stream=None, epoch=None, automatic=False):
        check(valid_id(contact) and isinstance(token, str))
        if stream is not None or automatic or epoch is not None:
            check(token.startswith("alt://community/v1/") and valid_id(stream) and type(epoch) is int
                  and 0 <= epoch < 2**53 and (epoch or not automatic))
        if token.startswith("alt://community/v1/"):
            check(valid_id(device))
        else:
            check(device is None and token.startswith(("alt://reputation/v1/", "alt://reputation-graph/v2/")))
        check(len(token.encode("utf-8")) <= REPUTATION_LIMIT)
        peers = [p for p in self.sync.peers.values() if p["id"] == contact and (device is None or device == p["dev"])]
        check(bool(peers))
        ident = hashlib.sha256(token.encode("utf-8")).hexdigest()
        until = int(time.time()) + TTL
        with self.sync.mail.transaction():
            self.sync.mail.prune()
            if stream is not None:
                # Только ручная отправка с жестом открывает право фоновой
                # доставки. Индекс непрозрачный и остаётся на устройстве.
                key = device + stream
                old = self.sync.mail.get("chat-authority", key)
                if automatic:
                    check(old and old["contact"] == contact and old["auth"] == peers[0]["auth"] and old["epoch"] == epoch)
                if old:
                    self.sync.mail.remove("chat-authority", key)
                    self.sync.mail.remove("rep-out-" + device, old["last"])
                if epoch:
                    self.sync.mail.put("chat-authority", peers[0]["auth"], key,
                        {"contact":contact, "epoch":epoch, "auth":peers[0]["auth"], "last":ident},
                        int(time.time()) + 28 * 86400)
            used = self.sync.mail.db.execute("SELECT COUNT(*) FROM mail WHERE slot LIKE 'rep-out-%'").fetchone()[0]
            new = sum(not self.sync.mail.has("rep-out-" + p["dev"], ident) for p in peers)
            check(used + new <= (256 if stream is not None else 128))
            for peer in peers:
                self.sync.mail.put("rep-out-" + peer["dev"], peer["auth"], ident,
                                   {"id": ident, "token": token}, until, 32)
        for peer in peers:
            peer["next"] = 0
        return ident

    def outgoing(self, peer):
        # Acks are tied to the authenticated device and can be repeated until
        # their TTL expires. The recipient never confirms unexamined data.
        acks = self.rotate("rep-ack-" + peer["dev"])
        rejects = self.rotate("rep-reject-" + peer["dev"])
        rows = self.sync.mail.rows("rep-out-" + peer["dev"])
        return {"repAcks1": acks, "repRejects1": rejects, **({"rep1": rows[-1][2]} if rows else {})}

    def receive(self, peer, data):
        acks = data.get("repAcks1", [])
        check(isinstance(acks, list) and len(acks) <= 32 and all(valid_id(x) for x in acks))
        rejects = data.get("repRejects1", [])
        check(isinstance(rejects, list) and len(rejects) <= 32 and all(valid_id(x) for x in rejects))
        check(not set(acks).intersection(rejects))
        item = data.get("rep1")
        if item is not None:
            check(isinstance(item, dict) and set(item) == {"id", "token"})
            token, ident = item["token"], item["id"]
            check(valid_id(ident) and isinstance(token, str) and token.startswith(("alt://reputation/v1/", "alt://reputation-graph/v2/", "alt://community/v1/")))
            check(len(token.encode("utf-8")) <= REPUTATION_LIMIT)
            check(hashlib.sha256(token.encode("utf-8")).hexdigest() == ident)
        now = int(time.time())
        with self.sync.mail.transaction():
            for ident in acks:
                if self.sync.mail.has("rep-out-" + peer["dev"], ident):
                    self.sync.mail.put("rep-sent", peer["dev"], peer["dev"]+ident, "accepted", now + TTL, 2048)
                self.sync.mail.remove("rep-out-" + peer["dev"], ident)
            for ident in rejects:
                if self.sync.mail.has("rep-out-" + peer["dev"], ident):
                    self.sync.mail.put("rep-sent", peer["dev"], peer["dev"]+ident, "rejected", now + TTL, 2048)
                self.sync.mail.remove("rep-out-" + peer["dev"], ident)
            if item is not None:
                ref = peer["dev"] + item["id"]
                if self.sync.mail.has("rep-seen", ref):
                    self.sync.mail.put("rep-ack-" + peer["dev"], "", item["id"], item["id"], now + TTL, 512)
                elif self.sync.mail.has("rep-dropped", ref):
                    self.sync.mail.put("rep-reject-" + peer["dev"], "", item["id"], item["id"], now + TTL, 512)
                else:
                    check(len([1 for _, tag, _ in self.sync.mail.rows("rep-in") if tag == peer["auth"]]) < 32)
                    self.sync.mail.put("rep-in", peer["auth"], ref,
                        {"id": item["id"], "sender": peer["id"], "device": peer["dev"], "token": item["token"]},
                        now + TTL, 128)

    def next(self):
        peers = {p["dev"]: p for p in self.sync.peers.values()}
        for _, tag, item in reversed(self.sync.mail.rows("rep-in")):
            peer = peers.get(item["device"])
            if peer and peer["id"] == item["sender"] and peer["auth"] == tag:
                return item
        return None

    def acknowledge(self, sender, device, ident, *, discard=False):
        check(valid_id(sender) and valid_id(device) and valid_id(ident))
        peer = self.sync.peers.get(device)
        check(peer and peer["id"] == sender)
        ref = device + ident
        with self.sync.mail.transaction():
            item = self.sync.mail.get("rep-in", ref)
            check(item and item["sender"] == sender and item["device"] == device and item["id"] == ident)
            now = int(time.time())
            self.sync.mail.put("rep-dropped" if discard else "rep-seen", "", ref, True, now + TTL, 2048)
            self.sync.mail.put(("rep-reject-" if discard else "rep-ack-") + device, "", ident, ident, now + TTL, 512)
            self.sync.mail.remove("rep-in", ref)
        peer["next"] = 0

    def status(self, contact, ident):
        check(valid_id(contact) and valid_id(ident))
        peers = [p for p in self.sync.peers.values() if p["id"] == contact]
        check(bool(peers))
        return [{"device":p["dev"],"state":("pending" if self.sync.mail.has("rep-out-"+p["dev"],ident) else
                self.sync.mail.get("rep-sent",p["dev"]+ident) or "unknown")} for p in peers]


class OwnDeviceDelivery:
    """Очередь исключительно между устройствами одной быстрой персоны.

    Содержимое дополнительно зашифровано приложением адресному устройству.
    Получение подтверждается только после атомарной фиксации в приложении.
    """
    def __init__(self,sync):
        self.sync=sync
        self.cursors={}

    def rotate(self,slot,count):
        rows=[value for _,_,value in self.sync.mail.rows(slot)]
        if not rows:return []
        index=self.cursors.get(slot,0)%len(rows)
        self.cursors[slot]=index+min(count,len(rows))
        return (rows+rows)[index:index+min(count,len(rows))]

    def peer(self,device):
        p=self.sync.peers.get(device)
        check(p and p.get("own") is True and p["id"]==self.sync.me["id"] and device!=self.sync.self_device)
        return p

    def queue(self,device,token,version):
        p=self.peer(device)
        check(valid_id(version) and isinstance(token,str) and token.startswith(("alt-device-sync-v2.","alt-device-roster-v1.")) and
              len(token.encode("utf-8"))<=DEVICE_PACKET_LIMIT)
        ident=hashlib.sha256(token.encode()).hexdigest()
        kind="roster" if token.startswith("alt-device-roster-v1.") else "data"
        last=self.sync.mail.get("device-last",device)
        if last and last.get("version")==version and last.get("kind","data")==kind:
            old=last.get("id")
            if valid_id(old) and (self.sync.mail.has("device-out-"+device,old) or self.sync.mail.has("device-sent",device+old)):
                return old
        with self.sync.mail.transaction():
            self.sync.mail.prune()
            used=self.sync.mail.db.execute("SELECT COUNT(*) FROM mail WHERE slot LIKE 'device-out-%'").fetchone()[0]
            check(used<128)
            self.sync.mail.put("device-out-"+device,p["auth"],ident,{"id":ident,"token":token},DEVICE_PENDING_UNTIL,32)
            # Use remove+put because Mailbox.put is intentionally insert-only.
            self.sync.mail.remove("device-last",device)
            self.sync.mail.put("device-last","",device,{"version":version,"id":ident,
                "kind":kind},DEVICE_PENDING_UNTIL,128)
        p["next"]=0
        return ident

    def outgoing(self,p):
        check(self.peer(p["dev"]) is p)
        acks=self.rotate("device-ack-"+p["dev"],32)
        rows=self.rotate("device-out-"+p["dev"],1)
        return {"deviceAcks1":acks,**({"device1":rows[0]} if rows else {})}

    def receive(self,p,data):
        check(self.peer(p["dev"]) is p)
        check(isinstance(data,dict) and set(data).issubset({"deviceAcks1","device1"}))
        acks=data.get("deviceAcks1",[])
        check(isinstance(acks,list) and len(acks)<=32 and all(valid_id(x) for x in acks))
        item=data.get("device1")
        if item is not None:
            check(isinstance(item,dict) and set(item)=={"id","token"})
            ident,token=item["id"],item["token"]
            check(valid_id(ident) and isinstance(token,str) and token.startswith(("alt-device-sync-v2.","alt-device-roster-v1.")) and
                  len(token.encode("utf-8"))<=DEVICE_PACKET_LIMIT and hashlib.sha256(token.encode()).hexdigest()==ident)
        now=int(time.time())
        with self.sync.mail.transaction():
            for ident in acks:
                if self.sync.mail.has("device-out-"+p["dev"],ident):
                    self.sync.mail.put("device-sent",p["auth"],p["dev"]+ident,True,now+TTL,2048)
                self.sync.mail.remove("device-out-"+p["dev"],ident)
            if item is not None:
                ref=p["dev"]+item["id"]
                if self.sync.mail.has("device-seen",ref):
                    self.sync.mail.put("device-ack-"+p["dev"],"",item["id"],item["id"],now+TTL,512)
                else:
                    check(len([1 for _,tag,_ in self.sync.mail.rows("device-in") if tag==p["auth"]])<32)
                    self.sync.mail.put("device-in",p["auth"],ref,{"id":item["id"],"device":p["dev"],"token":item["token"]},DEVICE_PENDING_UNTIL,128)

    def next(self):
        rows=self.sync.mail.rows("device-in")
        if not rows:return None
        cursor=self.cursors.get("device-in",0)%len(rows)
        self.cursors["device-in"]=cursor+1
        for _,tag,item in (rows+rows)[cursor:cursor+len(rows)]:
            p=self.sync.peers.get(item["device"])
            if p and p.get("own") is True and p["id"]==self.sync.me["id"] and p["auth"]==tag:return item
        return None

    def acknowledge(self,device,ident):
        p=self.peer(device);check(valid_id(ident));ref=device+ident
        with self.sync.mail.transaction():
            item=self.sync.mail.get("device-in",ref)
            check(item and item["device"]==device and item["id"]==ident)
            now=int(time.time())
            self.sync.mail.put("device-seen","",ref,True,now+TTL,2048)
            self.sync.mail.put("device-ack-"+device,"",ident,ident,now+TTL,512)
            self.sync.mail.remove("device-in",ref)
        p["next"]=0

    def status(self,device):
        p=self.peer(device)
        last=self.sync.mail.get("device-last",device)
        ident=last.get("id") if last else None
        state="none" if not valid_id(ident) else "pending" if self.sync.mail.has("device-out-"+device,ident) else \
            "accepted" if self.sync.mail.has("device-sent",device+ident) else "none"
        return {"device":device,"route":"connected" if p["route"] and not p.get("failed") else "searching",
                "state":state,"version":last.get("version") if last and state!="none" else None,
                "kind":last.get("kind","data") if last and state!="none" else None}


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
        self.copy_wake=asyncio.Event()
        self.handlers=set()
        self.receivers=set()
        self.keeper_streams={}
        self.server=None
        self.worker=None
        self.directory_worker=None
        self.mail=None
        self.cursor=0
        self.copies=None
        self.reputation=ReputationDelivery(self)
        self.own_devices=OwnDeviceDelivery(self)

    async def start(self,settings,own,contacts):
        if "sites" in settings:
            import sys
            folder=str(Path(__file__).resolve().parent)
            if folder not in sys.path:sys.path.insert(0,folder)
            from fast_replicas import FastCopies
            self.copies=FastCopies(self,settings["sites"])
        self.own=own
        self.own_hash=hashlib.sha256(own.encode()).hexdigest()
        self.mail=Mailbox(self.lobby.pair.parent/"fast-mail.sqlite",binary(settings["storage"]))
        for p in settings["peers"]:
            who,dev,key=p["id"],p["device"],binary(p["key"])
            check(valid_id(who) and valid_id(dev) and len(key)==32 and dev not in self.peers and dev!=self.self_device)
            dst=next((m for m,_ in self.lobby.known.values() if m["id"]==who and m["device"]==dev),None)
            self.peers[dev]={"id":who,"dev":dev,"key":key,"route":route(dst["address"],pin(dst["certificate"])) if dst else None,
                "entryTrust":p.get("entryTrust"),"own":who==self.me["id"],"since":p.get("since",0),"next":0,"delay":2,"last":0,"tx":b64(mac(key,"notice:"+dev)),"rx":b64(mac(key,"notice:"+self.self_device)),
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
        # Поиск выполняется только через Yggdrasil и доверенных участников.
        # IPv4 multicast не запускается ни для контактов, ни для своих устройств.
        self.worker=asyncio.create_task(self.loop())
        await self.refresh_directory()

    async def refresh_directory(self):
        if self.directory_worker:
            self.directory_worker.cancel()
            await asyncio.gather(self.directory_worker,return_exceptions=True)
        directory=runpy.run_path(str(Path(__file__).with_name("meeting_directory.py")))
        self.directory_worker=asyncio.create_task(directory["discover"](self))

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
        if p.get("own") is True:return self.own_devices.outgoing(p)
        exchange = getattr(getattr(self.lobby, "links", None), "recommendations", None)
        entries = None
        if exchange:
            with suppress(ValueError, TypeError, KeyError, OSError, sqlite3.Error):
                entries = exchange.offer(p)
        offer=neighbor=None
        if self.copies:
            with suppress(ValueError,TypeError,KeyError,OSError):
                offer=self.copies.announce()
                neighbor=self.copies.neighbor_payload(p,offer)
        keeper=getattr(self.copies,"keeper",None)
        return {**({"entries1":entries} if entries else {}), **(keeper.notice(p) if keeper else {}),**({"copies1":offer} if offer else {}),**({"neighbor1":neighbor} if neighbor else {}),
                "card":self.own if seen!=self.own_hash else None,"items":self.collect(wanted),
                **self.network.outgoing(p),**self.reputation.outgoing(p)}

    def accept_payload(self,p,data):
        if p.get("own") is True:
            self.own_devices.receive(p,data)
            p["last"]=time.monotonic()
            return
        self.ingest(p,data["items"])
        exchange = getattr(getattr(self.lobby, "links", None), "recommendations", None)
        if exchange and "entries1" in data:
            with suppress(InvalidSignature, ValueError, TypeError, KeyError, OSError, sqlite3.Error):
                exchange.receive(p, data["entries1"])
        if self.copies and "keeper1" in data:
            from keeper_client import remember
            with suppress(ValueError,TypeError,KeyError,OSError,sqlite3.Error):remember(self,p,data["keeper1"])
        if self.copies:self.copies.observe(p,data.get("copies1"),data.get("neighbor1"))
        self.reputation.receive(p,data)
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
        if not self.lobby.room and self.deferred and not getattr(getattr(self.lobby,"live",None),"active",None):
            for dev,value in self.deferred.items():self.updates.setdefault(dev,value)
            self.deferred.clear()
        return next(iter(self.updates.values()),None)

    async def read(self,reader,timeout=5):
        n=int.from_bytes(await asyncio.wait_for(reader.readexactly(4),timeout),"big")
        check(0<n<=LIMIT)
        return json.loads(await asyncio.wait_for(reader.readexactly(n),5))

    async def write(self,w,obj):
        data=encode(obj)
        if len(data)>LIMIT and "meet1" in obj:
            # При большом первом обмене карточками поиск продолжится в следующем сеансе.
            data=encode({k:v for k,v in obj.items() if k!="meet1"})
        # На первом обмене с большой карточкой объявления копий могут подождать.
        if len(data)>LIMIT and isinstance(obj,dict):
            lean=json.loads(data)
            for field in ("entries1","copies1","neighbor1","keeper1"):lean.get("payload",lean).pop(field,None)
            data=encode(lean)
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
            if hello.get("mend1") is True:
                from keeper_client import repair_request
                return await repair_request(self,hello,challenge,reader,w)
            p=self.auth[hello["tag"]]
            check(not p.get("own") or "meet1" not in hello)
            if hello.get("copy1") is True:
                check(self.copies and not p["own"] and valid_id(hello["nonce"]))
                check(hmac.compare_digest(b64(mac(p["key"],"copy-login:"+challenge+self.local_pin)),hello["proof"]))
                await self.write(w,{"slices":True,"proof":b64(mac(p["key"],"copy-server:"+hello["nonce"]+challenge+self.local_pin))})
                await self.copies.send(p,await self.read(reader),w)
                # drain освобождает очередь ОС, но получатель ещё может читать
                # с ограничением скорости. В asyncio 3.10 раннее закрытие TLS
                # ломает resume_reading на последнем блоке. Принимающая сторона
                # сама закрывает одноразовый поток в finally у fetch_copy.
                # Не держим слот раздачи и не ждём зависшего клиента бессрочно.
                await asyncio.wait_for(reader.read(1),8)
                return
            expected=b64(mac(p["key"],"login:"+challenge+self.local_pin))
            check(hmac.compare_digest(expected,hello["proof"]))
            nonce=hello["nonce"]
            check(valid_id(nonce))
            server_proof=b64(mac(p["key"],"server:"+nonce+challenge+self.local_pin))
            wants=hello["want"]
            check(isinstance(wants,list) and len(wants)<=1024 and all(isinstance(t,str) and len(t)==43 for t in wants))
            check(not p.get("own") or not wants)
            reply={"proof":server_proof,"want":[] if p.get("own") else self.wanted(),"seen":self.tokens.get(p["dev"]),"payload":self.payload(p,hello["seen"],set(wants))}
            requested={}
            if "meet1" in hello and not p.get("own"):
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

    async def open_peer(self,chosen):
        addr,digest=chosen[:2]
        port=PORT
        if len(chosen)!=2:
            from keeper_client import PORT as keeper_port
            check(len(chosen)==3 and chosen[2]==keeper_port and route(addr,digest)==(addr,digest))
            port=keeper_port
        sock=self.lobby.bound(addr,port)
        writer=None
        try:
            ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.minimum_version=ctx.maximum_version=ssl.TLSVersion.TLSv1_3
            ctx.check_hostname=False
            ctx.verify_mode=ssl.CERT_NONE  # До обмена сверяем точный отпечаток карточки.
            timeout=10 if len(chosen)==3 else 4
            await asyncio.wait_for(asyncio.get_running_loop().sock_connect(sock,(addr,port)),timeout)
            reader,writer=await asyncio.open_connection(sock=sock,ssl=ctx,server_hostname="",ssl_handshake_timeout=timeout)
            check(hmac.compare_digest(hashlib.sha256(writer.get_extra_info("ssl_object").getpeercert(True)).hexdigest(),digest))
            return reader,writer
        except BaseException:
            if writer:writer.close()
            else:sock.close()
            raise

    def release_stream(self,slot):
        entry=self.keeper_streams.pop(slot,None)
        if entry:
            reader,writer,left,timer=entry
            timer.cancel()
            if not reader.at_eof() and not writer.is_closing():return reader,writer,left
            writer.close()

    def drop_stream(self,slot):
        entry=self.release_stream(slot)
        if entry:entry[1].close()

    def save_stream(self,slot,reader,writer,left):
        self.drop_stream(slot)
        if len(self.keeper_streams)>=4:self.drop_stream(next(iter(self.keeper_streams)))
        # У оглавления оставляем время на ответы соседей и выбор зрителя.
        ttl=35 if isinstance(slot,tuple) and slot[3]=="index" else 12
        if isinstance(slot,tuple) and slot[3]=="primeIndex":ttl=10
        timer=asyncio.get_running_loop().call_later(ttl,self.drop_stream,slot)
        self.keeper_streams[slot]=(reader,writer,left,timer)

    async def fetch_copy(self,p,cid,size,*,via=False,setup_timeout=None,select=None,permitted=None,progress=None,attachment=None):
        # Свой запрос в отдельном потоке TLS. Репутация, приглашения и звук не ждут файл.
        check(not p.get("own") and self.copies and self.copies.idle())
        await self.copies.window.require_budget()
        chosen=p["route"]
        def check_route():
            check(self.copies.idle() and p.get("route")==chosen and (permitted is None or permitted()))
        check_route()
        w=None
        slot=None
        left=0
        # Только служба с подтверждённым маршрутом, одной парой и одним вложением.
        if (len(chosen)==3 and isinstance(attachment,dict) and attachment.get("mode") in ("forward","share")
                and "part" in attachment and valid_id(attachment.get("id")) and valid_id(attachment.get("origin"))):
            slot=(chosen,p["dev"],p["key"],attachment["mode"],attachment["id"],attachment["origin"])
        listing=len(chosen)==3 and attachment=={"mode":"index"}
        prepare=attachment=={"mode":"primeIndex"}
        if prepare:check(len(chosen)==3 and cid is None and size is None and not via and not select)
        prime=(chosen,p["dev"],p["key"],"primeIndex") if listing or prepare else None
        async def header(reader):
            # Во время параллельной выдачи через Tor заголовок может
            # стоять в очереди за данными другого хранителя.
            if len(chosen)==3:return await self.read(reader,timeout=15)
            return await self.read(reader)
        async def begin():
            nonlocal w,left
            # Только локальная подсказка. До запроса списка не передаём
            # ни идентификатор вложения, ни запрос на чтение.
            if prepare and (prime in self.keeper_streams or len(self.keeper_streams)>=4):
                return None,0
            saved=self.release_stream(prime) if listing else self.release_stream(slot) if slot else None
            if not saved and slot and slot[3]=="forward":
                # Только тот же удостоверенный TLS, устройство и ключ пары.
                indexed=next((k for k in self.keeper_streams if k[:3]==slot[:3] and
                    k[3]=="index" and slot[4] in k[4]),None)
                if indexed:saved=self.release_stream(indexed)
            if saved:
                reader,w,left=saved
                return await request(reader)
            reader,w=await self.open_peer(chosen)
            challenge=(await header(reader))["challenge"]
            check(valid_id(challenge))
            nonce=secrets.token_hex(32)
            digest=chosen[1]
            await self.write(w,{"copy1":True,"nonce":nonce,"tag":b64(mac(p["key"],"peer:"+self.self_device)),
                "proof":b64(mac(p["key"],"copy-login:"+challenge+digest))})
            response=await header(reader)
            check(hmac.compare_digest(response["proof"],b64(mac(p["key"],"copy-server:"+nonce+challenge+digest))))
            check_route()
            p["slice_route"]=chosen if response.get("slices") is True else None
            if permitted is not None:check(response.get("slices") is True)
            if prepare:
                if (response.get("parts1") is True and response.get("index1") is True
                        and self.copies.window.allows() and len(self.keeper_streams)<4):
                    self.save_stream(prime,reader,w,16)
                    w=None
                return None,0
            if response.get("parts1") is True and (slot or (listing and response.get("index1") is True)):
                left=16
            return await request(reader,response.get("slices") is True)

        async def request(reader,slices=False):
            check_route()
            request={"cid":cid,"auto":size is not None,**({"via":True} if via else {})}
            if select is not None and size is None and not via and slices:
                request["select"]=select
            if attachment is not None:
                check(not via and size is None and permitted is None and select is None)
                request={"attachment":attachment}
            await self.write(w,request)
            length=(await header(reader))["bytes"]
            if attachment is not None:
                span=attachment.get("span",1)
                check(type(span) is int and 1<=span<=8 and type(length) is int and length<=(192*1024+16)*span)
            check(type(length) is int and 0<length<=72*1024*1024 and (size is None or size==length))
            if permitted is not None:
                from replica_car import slice_limit
                check(length<=slice_limit(len(select)))
            return reader,length
        try:
            # При нескольких источниках ограничиваем только ожидание заголовка.
            # Для самого архива сохраняем полный срок передачи.
            reader,length=await asyncio.wait_for(begin(),setup_timeout)
            if prepare:
                check_route()
                return b"1" if prime in self.keeper_streams else b"0"
            async def body():
                data=bytearray()
                while len(data)<length:
                    check_route()
                    check((size is None and attachment is None) or self.copies.window.allows())
                    count=min((64 if permitted else 192)*1024,length-len(data))
                    await self.copies.window.debit(count,False)
                    read=self.copies.window.resources.read(reader,count,size is not None)
                    if permitted is not None:
                        # Молчание после начала ответа отличается от медленного чтения.
                        part=await asyncio.wait_for(read,10)
                        if progress:progress(len(part))
                    else:part=await read
                    self.copies.incomingBytes+=len(part)
                    data.extend(part)
                return bytes(data)
            result=await asyncio.wait_for(body(),75)
            if listing and left>1:
                rows=json.loads(result)
                check(isinstance(rows,list) and len(rows)<=32 and
                      all(isinstance(row,dict) and valid_id(row.get("id")) for row in rows))
                if rows:slot=(chosen,p["dev"],p["key"],"index",frozenset(r["id"] for r in rows))
            if slot and left>1:
                check_route()
                self.save_stream(slot,reader,w,left-1)
                w=None
            return result
        except (OSError,asyncio.TimeoutError):
            self.copies.window.resources.observe(0,0,True)
            raise
        finally:
            if w:w.close()

    async def exchange(self,p):
        w=None
        try:
            candidate=p.pop("candidate",None)
            chosen=candidate[0] if candidate and candidate[1]>time.time() else p["route"]
            if not chosen:return
            digest=chosen[1]
            reader,w=await self.open_peer(chosen)
            challenge=(await self.read(reader))["challenge"]
            check(valid_id(challenge))
            nonce=secrets.token_hex(32)
            offers,requested=([],{}) if p.get("own") else self.meeting.offers(p,int(time.time()))
            await self.write(w,{**({} if p.get("own") else {"meet1":offers}),"nonce":nonce,"tag":b64(mac(p["key"],"peer:"+self.self_device)),"proof":b64(mac(p["key"],"login:"+challenge+digest)),
                            "seen":self.tokens.get(p["dev"]),"want":[] if p.get("own") else self.wanted()})
            response=await self.read(reader)
            check(hmac.compare_digest(response["proof"],b64(mac(p["key"],"server:"+nonce+challenge+digest))))
            wants=response["want"]
            check(isinstance(wants,list) and len(wants)<=1024 and all(isinstance(t,str) and len(t)==43 for t in wants))
            check(not p.get("own") or not wants)
            self.accept_payload(p,response["payload"])
            version=p.get("copy_version")
            outgoing=self.payload(p,response["seen"],set(wants))
            if "meet1" in response and not p.get("own"):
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
            # Во время подтверждения предыдущего пакета могла завершиться запись на диск.
            if version!=p.get("copy_version"):
                p["next"]=0
                self.copy_wake.set()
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
            self.active.discard(p["dev"])

    async def loop(self):
        prune_at=0
        while True:
            now=time.monotonic()
            if now>=prune_at:
                self.mail.prune()
                self.meeting.prune()
                prune_at=now+150
            if self.copies:
                with suppress(OSError,ValueError,TypeError,KeyError):
                    await self.copies.tick()
            due=[p for p in self.peers.values() if (p["route"] or p.get("candidate")) and p["dev"] not in self.active and p["next"]<=now]
            due.sort(key=lambda p:(not bool(p.get("candidate")),p["next"]))
            for p in due[:max(0,2-len(self.active))]:
                self.active.add(p["dev"])
                job=asyncio.create_task(self.exchange(p))
                self.handlers.add(job)
                job.add_done_callback(self.handlers.discard)
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.copy_wake.wait(),1)
            self.copy_wake.clear()

    async def close(self):
        if self.server:
            self.server.close()
            await self.server.wait_closed()
        tasks=list(self.handlers|self.receivers)
        if self.worker:tasks.append(self.worker)
        if self.directory_worker:tasks.append(self.directory_worker)
        for task in tasks:task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        if self.copies:await self.copies.close()
        for slot in list(self.keeper_streams):self.drop_stream(slot)
        if self.mail:self.mail.db.close()

