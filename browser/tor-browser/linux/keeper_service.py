"""Автономная выдача заранее порученных шифротекстов. Без импорта клиента."""
import argparse
from contextlib import nullcontext
import asyncio
import base64
import datetime
import hashlib
import hmac
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sqlite3
import ssl
import stat
import struct
import subprocess
import time

PORT = 17923
MESH = ipaddress.IPv6Network("200::/8")
UNIT = 192*1024+16
MONTH = 1024**2
WEEK = 7*86400
FAILURES=(ValueError,TypeError,KeyError,IndexError,OverflowError,RecursionError,sqlite3.Error,
          asyncio.IncompleteReadError,asyncio.TimeoutError,OSError)
HOME = Path("/var/lib/altnet-keeper")


def require(ok):
    if not ok:
        raise ValueError("Недопустимый запрос к хранилищу")


def ident(value):
    require(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}",value))
    return value


def linked_reader(profile, peer, item, grant):
    """Single-file delegation. peer comes only from the authenticated connection."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    require(isinstance(grant,str) and len(grant)<=1024)
    def decode(text):
        require(isinstance(text,str) and re.fullmatch(r"[a-zA-Z0-9_-]+",text))
        raw=base64.urlsafe_b64decode(text+"="*(-len(text)%4))
        require(base64.urlsafe_b64encode(raw).rstrip(b"=").decode()==text)
        return raw
    header,payload,signature=grant.split(".")
    require(decode(header)==b'{"alg":"EdDSA","typ":"altnet-linked-part-v1+jws"}')
    raw=decode(payload)
    claim=json.loads(raw)
    require(type(claim) is dict and list(claim)==["profile","owner","x","reader","id","sent","expires"])
    require(json.dumps(claim,separators=(",",":")).encode()==raw)
    now=int(time.time()*1000)
    require(profile==claim["profile"] and ident(item)==claim["id"] and type(claim["sent"]) is bool and
            type(claim["expires"]) is int and now<claim["expires"]<=now+8*86400000)
    x=claim["x"]
    public=Ed25519PublicKey.from_public_bytes(decode(x))
    try:public.verify(decode(signature),(header+"."+payload).encode())
    except InvalidSignature:raise ValueError() from None
    by=hashlib.sha256(json.dumps(dict(crv="Ed25519",kty="OKP",x=x),separators=(",",":")).encode()).hexdigest()
    def tag(device):
        return hashlib.sha256(("AltNet attachment peer v1:"+ident(claim["owner"])+":"+ident(device)).encode()).hexdigest()
    require(by!=claim["reader"] and tag(claim["reader"])==peer)
    return tag(by),claim["sent"]


def mesh():
    rows=json.loads(subprocess.check_output(["/usr/sbin/ip","-j","-6","address","show","up"],timeout=4))
    found=[]
    for row in rows:
        name=row["ifname"]
        for item in row["addr_info"]:
            if item["family"]!="inet6" or item["scope"]!="global":continue
            ip=ipaddress.IPv6Address(item["local"])
            if ip in MESH and re.fullmatch("[a-zA-Z0-9_.-]{1,15}",name):
                path=Path("/sys/class/net")/name/"tun_flags"
                if path.exists() and int(path.read_text().strip(),16)&3==1:
                    found.append((name,str(ip)))
    require(len(found)==1)
    return found[0]


def secret_file(path, data):
    with os.fdopen(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600),"wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())


def init(root):
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization,hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    require(not any(root.iterdir()))
    key=ec.generate_private_key(ec.SECP256R1())
    name=x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME,"AltNet keeper")])
    now=datetime.datetime.now(datetime.timezone.utc)
    cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now-datetime.timedelta(minutes=5))
          .not_valid_after(now+datetime.timedelta(days=730)).sign(key,hashes.SHA256()))
    secret_file(root/"tls.key",key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    secret_file(root/"tls.pem",cert.public_bytes(serialization.Encoding.PEM))
    secret_file(root/"publisher",secrets.token_bytes(32))


def fingerprint(root):
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert((root/"tls.pem").read_text())).hexdigest()


def validate(row):
    require(set(row)=={"id","header","origin","target","until","size","digest","lane","lanes","access"})
    for key in ("id","origin","target","digest"):ident(row[key])
    require(row["origin"]!=row["target"])
    require(isinstance(row["header"],str) and re.fullmatch("[A-Za-z0-9._-]{64,4096}",row["header"]))
    require(type(row["until"]) is int and time.time()<row["until"]<=time.time()+WEEK+90)
    lane,count,size=row["lane"],row["lanes"],row["size"]
    require(type(lane) is int and type(count) is int and count in (1,3,6) and 0<=lane<count)
    width=UNIT//{1:1,3:2,6:4}[count]
    require(type(size) is int and 16<size<=16384*width)
    require(size%width==0 if count!=1 else (size-1)%width>=16)
    acl=row["access"]
    require(type(acl) is list and 1<=len(acl)<=13)
    roles=set()
    for entry in acl:
        require(set(entry)=={"tag","key","role"} and entry["role"] in ("read","proof","repair"))
        ident(entry["key"])
        require(isinstance(entry["tag"],str) and re.fullmatch("[a-zA-Z0-9_-]{43}",entry["tag"]))
        require(entry["tag"] not in roles)
        roles.add(entry["tag"])
    require(sum(a["role"]=="read" for a in acl)==1)
    return width


def checked_destination(dst):
    require(type(dst) is list and len(dst)==3)
    ip,pin,port=dst
    require(type(ip) is str and "%" not in ip and ipaddress.IPv6Address(ip) in MESH)
    require(ident(pin) and type(port) is int and port in (17908,PORT))
    return ip,pin,port


# Те же полосы P и Q, что у клиента AltNet. Коэффициенты получаем
# исключением Гаусса над GF(256). Расшифровка файла здесь не нужна.
def multiply(a,b):
    v=0
    while b:
        if b&1:v^=a
        a=(a<<1) ^ (0x11d if a&128 else 0)
        b>>=1
    return v


def restore(lanes,wanted,available,blocks):
    require(lanes in (3,6))
    k=4 if lanes==6 else 2
    require(type(wanted) is int and 0<=wanted<lanes and len(available)==len(set(available))==len(blocks)==k)
    require(all(type(j) is int and 0<=j<lanes and j!=wanted for j in available))
    require(len({len(x) for x in blocks})==1 and 0<len(blocks[0])<=8*UNIT//k)
    unit=[[int(i==j) for j in range(k)] for i in range(k)]
    rows=unit+[[1]*k,[1,2,4,8]]
    matrix=[rows[j]+unit[i] for i,j in enumerate(available)]+[rows[wanted]+[0]*k]
    for j in range(k):
        pick=next(i for i in range(j,k) if matrix[i][j])
        matrix[j],matrix[pick]=matrix[pick],matrix[j]
        inv=next(x for x in range(1,256) if multiply(x,matrix[j][j])==1)
        matrix[j]=[multiply(inv,x) for x in matrix[j]]
        for i in range(j+1,k+1):
            factor=matrix[i][j]
            matrix[i]=[x^multiply(factor,y) for x,y in zip(matrix[i],matrix[j])]
    out=0
    for coefficient,data in zip(matrix[-1][k:],blocks):
        if coefficient!=1:data=data.translate(bytes(multiply(x,coefficient) for x in range(256)))
        out^=int.from_bytes(data,"little")
    return out.to_bytes(len(blocks[0]),"little")


def pool_start(plan):
    return 10 if len(plan["hashes"])==6 else 5


def predecessor(plan):
    if plan["lane"]>=pool_start(plan):return plan.get("parent")
    count=len(plan["hashes"])
    width=2 if count==6 else 1
    return plan["lane"]-width if plan["lane"]>=count+width else None


def survey_members(plan):
    # В одной цепочке следующий резерв не может получить блоки, пока
    # текущий не завершил ремонт. Сохраняем исходную нумерацию частей.
    # После второго выбора из пула порядок вступления уже произвольный.
    members=plan["members"]
    if plan.get("pool") and len(plan["hashes"])==3 and plan.get("parent",-1)<pool_start(plan):
        return members[:min(plan["lane"],pool_start(plan))]
    return members


def secondary_slot(plan):
    return len(plan["hashes"])==6 and plan.get("slot",plan["lane"]%2)==1


def receipt(job,lane):
    # Обе службы уже знают поручение. Сверяем его целиком, включая срок,
    # состав участников и хеш части, без выдачи адресов или ключей.
    plan=job["plan"]
    fields=[job[k] for k in ("id","origin","target","until","size","header")]
    fields.extend([plan["wire"],plan["members"],plan["hashes"],lane])
    return hashlib.sha256(json.dumps(fields,separators=(",",":")).encode()).digest()


def missing_lane(plan,available):
    count=len(plan["hashes"])
    missing=[n for n in range(count) if n not in available]
    if not missing or len(missing)>(2 if count==6 else 1):return None
    secondary=secondary_slot(plan)
    lane=missing[-1] if secondary else missing[0]
    return lane,180 if secondary and len(missing)==1 else 60


class Watch:
    """Непрерывное наблюдение. После перезапуска отсчёт начинается заново."""
    def __init__(self):
        self.first=None
        self.last=None
        self.lane=None
        self.due=0
        self.partial=0
        self.stamp=None

    def observe(self,plan,available,working,now,started=None):
        # Обычный интервал считаем между началами опросов. Не добавляем
        # длительность соединений Tor к каждой минуте и не догоняем часы
        # серией запросов. При неполном ответе сохраняется прежняя пауза.
        start=now if started is None or started>now else started
        candidate=None if working else missing_lane(plan,available)
        if candidate is None:
            incomplete=not working and len(available)<len(plan["hashes"])
            # Один неполный опрос ничего не подтверждает. Если часть
            # вернулась, идёт ремонт или истекло окно, начинаем заново.
            if (not incomplete or self.lane in available or self.last is None
                    or not 0<=now-self.last<=100):
                self.first=self.last=self.lane=None
            self.partial=min(4,self.partial+1) if incomplete else 0
            self.due=now+30 if working else max(now+10,start+60)
            if incomplete:self.due=now+(10,20,40,60)[self.partial-1]
            return
        max_gap=100 if self.partial else 600
        self.partial=0
        lane,delay=candidate
        if lane!=self.lane or self.last is None or now<self.last or now-self.last>max_gap:
            self.lane=lane
            self.first=now
        self.last=now
        # Интервал защиты по-прежнему измеряем между двумя завершёнными
        # опросами. К сроку подтверждения избегаем лишнего промежуточного
        # цикла, если он завершится прямо перед границей 60 или 180 секунд.
        self.due=max(now+10,start+20)
        deadline=self.first+delay
        if self.due<deadline<self.due+20:
            lead=min(12,max(0,now-start-2))
            self.due=max(self.due,deadline-lead)
        if now>=deadline:return lane


class Vault:
    def __init__(self,root,quota,budget):
        require(1<=quota<=1048576 and 1<=budget<=8388608)
        self.root=root
        self.quota=quota*MONTH
        self.budget=budget*MONTH
        self.db=sqlite3.connect(root/"vault.sqlite",check_same_thread=False)
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA trusted_schema=OFF")
        self.db.execute("PRAGMA secure_delete=ON")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript("""
          CREATE TABLE IF NOT EXISTS objects(
            id TEXT PRIMARY KEY, until INTEGER, size INTEGER, width INTEGER, meta TEXT, pos INTEGER, ready INTEGER);
          CREATE TABLE IF NOT EXISTS grants(
            id TEXT REFERENCES objects ON DELETE CASCADE,tag TEXT, secret TEXT, role TEXT,PRIMARY KEY(id,tag));
          CREATE TABLE IF NOT EXISTS blocks(
            id TEXT REFERENCES objects ON DELETE CASCADE, pos INTEGER, data BLOB, digest BLOB,PRIMARY KEY(id,pos));
          CREATE TABLE IF NOT EXISTS leases(
            peer TEXT PRIMARY KEY,tag TEXT UNIQUE,until INTEGER,actor TEXT,record TEXT);
          CREATE TABLE IF NOT EXISTS orders(
            id TEXT PRIMARY KEY REFERENCES objects ON DELETE CASCADE,members TEXT,
            touched INTEGER,cursor INTEGER DEFAULT 0,attempts INTEGER DEFAULT 0);
          CREATE TABLE IF NOT EXISTS spares(
            id TEXT PRIMARY KEY,proposal TEXT NOT NULL,until INTEGER NOT NULL,size INTEGER NOT NULL,suspect INTEGER);
          CREATE TABLE IF NOT EXISTS refills(
            id TEXT PRIMARY KEY REFERENCES spares ON DELETE CASCADE,
            active INTEGER NOT NULL DEFAULT 0 CHECK(active IN (0,1)));
          CREATE TABLE IF NOT EXISTS promotions(
            id TEXT PRIMARY KEY REFERENCES orders ON DELETE CASCADE,proposal TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS pool_permits(
            id TEXT PRIMARY KEY,proposal TEXT NOT NULL,until INTEGER NOT NULL);
          CREATE TABLE IF NOT EXISTS pool_holds(
            id TEXT PRIMARY KEY REFERENCES spares ON DELETE CASCADE,deadline INTEGER NOT NULL);
          CREATE TABLE IF NOT EXISTS pool_choices(
            id TEXT PRIMARY KEY REFERENCES promotions ON DELETE CASCADE,
            winner TEXT NOT NULL,deadline INTEGER NOT NULL,confirmed INTEGER NOT NULL);
          CREATE TABLE IF NOT EXISTS observations(
            id TEXT PRIMARY KEY REFERENCES spares ON DELETE CASCADE,
            stamp BLOB NOT NULL,updated INTEGER NOT NULL,history TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS preventive(
            id TEXT PRIMARY KEY REFERENCES promotions ON DELETE CASCADE);
          CREATE TABLE IF NOT EXISTS meter(id INTEGER PRIMARY KEY,month TEXT,rx INTEGER,tx INTEGER);
          INSERT OR IGNORE INTO meter VALUES(1,'',0,0);
        """)

    def lease(self,tag):
        row=self.db.execute("SELECT record FROM leases WHERE tag=? AND until>?",(tag,int(time.time()))).fetchone()
        require(row)
        return json.loads(row[0])

    def spare_cost(self,exclude=None):
        # Оставляем запас на полное восстановление уже выданных поручений.
        return sum(size*(4 if len(json.loads(raw)["plan"]["hashes"])==6 else 2)+64
                   for i,size,raw in self.db.execute("SELECT id,size,proposal FROM spares WHERE until>?",(int(time.time()),))
                   if i!=exclude)

    def capacity(self,tag,request):
        self.lease(tag)
        require(set(request)=={"mode","target"} and self.db.execute(
            "SELECT 1 FROM leases WHERE peer=? AND tag!=? AND until>?",(ident(request["target"]),tag,int(time.time()))).fetchone())
        s=self.usage()
        left=s["budget"]-s["received"]-s["sent"]-self.spare_cost()
        free=min(s["capacity"]-s["used"],left,shutil.disk_usage(self.root).free-128*MONTH-s["reserved"])
        def bucket(space):
            return max((n for n in (1,4,8,16,32,64,96,128,256,512,1024,1536,2048,3073,4096)
                        if n*MONTH<=space and s["items"]<32),default=0)
        room=bucket(free)
        if request["mode"]=="reserveCapacity":
            # Эта же грубая шкала учитывает стоимость ремонта. Не раскрываем
            # точный остаток трафика, число файлов или параметры устройства.
            return json.dumps(dict(room=room,permanent=bool(room and left>=4*MONTH),autonomous=True,refill=True,pool=True,
                                   spare6=bucket(min(free,(left-64)//4)),spare3=bucket(min(free,(left-64)//2)))).encode()
        return str(room).encode()

    def authorized_spare(self,job):
        # Доверие и адреса поступают от владельца службы, а не от автора файла.
        now=int(time.time())
        peers={k:json.loads(v) for k,v in self.db.execute("SELECT peer,record FROM leases WHERE until>?",(now,))}
        if job["origin"] not in peers or job["target"] not in peers:return False
        plan=job["plan"]
        if plan["members"][plan["lane"]]!=peers[job["origin"]]["owner"]:return False
        required=plan["members"][:len(plan["hashes"])]
        seat=predecessor(plan)
        if seat is not None:required.append(plan["members"][seat])
        return all(peer in peers and peers[peer]["routes"] for peer in required)

    def register_pool(self,job):
        # Решение автора передано по его собственному аутентифицированному
        # каналу. Здесь нет роли, блоков, обещания хранения или занятой квоты.
        i=job["id"]
        require(self.authorized_spare(job))
        packed=json.dumps(job,sort_keys=True,separators=(",",":"))
        saved=self.db.execute("SELECT proposal FROM pool_permits WHERE id=?",(i,)).fetchone()
        if saved:
            require(saved[0]==packed)
            return dict(assigned=True)
        require(not self.db.execute("SELECT id FROM objects WHERE id=? UNION SELECT id FROM spares WHERE id=?",(i,i)).fetchone())
        require(self.db.execute("SELECT count(*) FROM pool_permits").fetchone()[0]<64)
        with self.db:self.db.execute("INSERT INTO pool_permits VALUES(?,?,?)",(i,packed,job["until"]))
        return dict(assigned=True)

    def pool_request(self,tag,query):
        # Отбор не принимает новых адресов, ключей, сроков или планов.
        require(set(query)=={"mode","id","origin","receipt","slot"})
        i=ident(query["id"])
        entry=self.lease(tag)
        saved=self.db.execute("SELECT proposal FROM pool_permits WHERE id=? AND until>?",(i,int(time.time()))).fetchone()
        require(saved)
        job=json.loads(saved[0])
        plan=job["plan"]
        start=pool_start(plan)
        width=2 if len(plan["hashes"])==6 else 1
        slot=query["slot"]
        require(type(slot) is int and 0<=slot<width)
        parent=plan["members"].index(entry["peer"])
        require(parent==start-width+slot or parent>=start)
        require(job["origin"]==query["origin"] and entry["routes"])
        proof=bytes.fromhex(ident(query["receipt"]))
        require(any(hmac.compare_digest(receipt(job,n),proof) for n in range(len(plan["hashes"]))))
        plan.update(parent=parent,slot=slot)
        require(self.authorized_spare(job))
        if self.db.execute("SELECT 1 FROM objects WHERE id=? UNION SELECT 1 FROM spares WHERE id=?",(i,i)).fetchone():
            return b"0"
        status=self.usage()
        cost=4 if width==2 else 2
        traffic=self.budget-status["received"]-status["sent"]-self.spare_cost()-128
        room=min(self.quota-status["used"],shutil.disk_usage(self.root).free-128*MONTH-status["reserved"],traffic//cost)
        if room<job["size"] or status["items"]>=32:return b"0"
        if query["mode"]=="poolRoom":
            # Только число возможных ремонтов с насыщением, без точных объёмов.
            return str(min(4,room//job["size"])).encode()
        require(query["mode"]=="poolHold")
        self.reserve(job)
        return b"1"

    def recruiters(self):
        # Только готовая замена последнего поколения может выбрать сменщика.
        now=int(time.time())
        for i,packed,meta in self.db.execute("""SELECT id,proposal,meta FROM promotions
                JOIN objects USING(id) LEFT JOIN pool_choices USING(id)
                WHERE ready=1 AND objects.until>? AND (winner IS NULL OR (confirmed=0 AND deadline<=?))
                ORDER BY coalesce(deadline,0),objects.rowid""",(now,now)):
            job=json.loads(packed)
            plan=job["plan"]
            start=pool_start(plan)
            width=2 if len(plan["hashes"])==6 else 1
            if len(plan["members"])>start and plan["lane"]>=start-width:
                yield i,job,json.loads(meta)["lane"]

    def choose(self,i,job,lane,entry):
        require((i,job,lane) in self.recruiters() and self.lease(entry["tag"])==entry)
        require(entry["peer"] in job["plan"]["members"][pool_start(job["plan"]):])
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO pool_choices VALUES(?,?,?,0)",(i,entry["peer"],int(time.time())+180))

    def confirm_pool(self,i,peer):
        # Сначала фиксируем победителя, затем выдаём подтверждение. После
        # потери ответа запрос можно повторить, в том числе после перезапуска.
        with self.db:
            return self.db.execute("""UPDATE pool_choices SET confirmed=1 WHERE id=? AND winner=?
                AND (confirmed=1 OR deadline>?)""",(i,peer,int(time.time()))).rowcount==1

    def reserve(self,job):
        # Храним только поручение и учитываем будущую часть в квоте.
        # Повторный запрос после потери подтверждения не продлевает срок.
        i=job["id"]
        packed=json.dumps(job,sort_keys=True,separators=(",",":"))
        for table in ("spares","promotions"):
            saved=self.db.execute("SELECT proposal FROM "+table+" WHERE id=?",(i,)).fetchone()
            if saved:
                require(saved[0]==packed)
                return dict(assigned=True)
        require(not self.db.execute("SELECT 1 FROM objects WHERE id=?",(i,)).fetchone())
        require(self.authorized_spare(job))
        size=job["size"]
        status=self.usage()
        require(status["items"]<32 and status["used"]+size<=self.quota)
        require(shutil.disk_usage(self.root).free>=128*MONTH+status["reserved"]+size)
        need=4 if len(job["plan"]["hashes"])==6 else 2
        require(status["received"]+status["sent"]+self.spare_cost()+need*size+64<=self.budget)
        with self.db:
            self.db.execute("INSERT INTO spares(id,proposal,until,size) VALUES(?,?,?,?)",(i,packed,job["until"],size))
            if "parent" in job["plan"]:
                self.db.execute("INSERT INTO pool_holds VALUES(?,?)",(i,int(time.time())+240))
            if predecessor(job["plan"]) is not None:self.db.execute("INSERT INTO refills(id) VALUES(?)",(i,))
        return dict(assigned=True)

    def queued(self,i):
        return bool(self.db.execute("SELECT 1 FROM refills WHERE id=? AND active=0",(i,)).fetchone())

    def refill_source(self,job):
        # Приём поручения уже зарезервировал место и стоимость восстановления.
        plan=job["plan"]
        seat=predecessor(plan)
        require(seat is not None and self.queued(job["id"]) and self.authorized_spare(job))
        row=self.db.execute("SELECT proposal FROM spares WHERE id=? AND until>?",(job["id"],int(time.time()))).fetchone()
        require(row and json.loads(row[0])==job)
        tag=self.db.execute("SELECT tag FROM leases WHERE peer=?",(plan["members"][seat],)).fetchone()
        require(tag)
        return self.lease(tag[0])

    def activate(self,job,source,ack):
        require(self.refill_source(job)==source)
        require(any(hmac.compare_digest(receipt(job,n),ack) for n in range(len(job["plan"]["hashes"]))))
        status=self.usage()
        require(status["used"]<=self.quota and status["received"]+status["sent"]+self.spare_cost()<=self.budget)
        require(shutil.disk_usage(self.root).free>=128*MONTH+status["reserved"])
        with self.db:
            self.db.execute("DELETE FROM pool_holds WHERE id=?",(job["id"],))
            require(self.db.execute("UPDATE refills SET active=1 WHERE id=? AND active=0",(job["id"],)).rowcount==1)

    def refill_counts(self):
        queued,active=self.db.execute("""SELECT count(*)-coalesce(sum(active),0),coalesce(sum(active),0)
            FROM refills JOIN spares USING(id) WHERE until>?""",(int(time.time()),)).fetchone()
        candidates=self.db.execute("""SELECT count(*) FROM pool_permits WHERE until>?
            AND id NOT IN (SELECT id FROM spares UNION SELECT id FROM objects)""",(int(time.time()),)).fetchone()[0]
        return dict(queued=queued,replenished=active,candidates=candidates)

    def watches(self):
        return [json.loads(packed) for packed, in self.db.execute(
            "SELECT proposal FROM spares WHERE until>? ORDER BY rowid",(int(time.time()),))]

    def route_stamp(self,job):
        # Продление тех же прав не стирает наблюдения. При смене адреса,
        # ключа или участника начинаем заново. Исходные адреса не дублируем.
        records={peer:json.loads(r) for peer,r in self.db.execute(
            "SELECT peer,record FROM leases WHERE until>?",(int(time.time()),))}
        primary=job["plan"]["members"][:len(job["plan"]["hashes"])]
        routes=[(peer,records[peer]["routes"],records[peer]["inbound"]) for peer in primary]
        # Наблюдения относятся к конкретному плану и месту резерва в нём.
        scope=[job["plan"],routes]
        return hashlib.sha256(json.dumps(scope,sort_keys=True,separators=(",",":")).encode()).digest()

    def forecast(self,job,sources,busy,stamp,now,covered=()):
        # В истории нет адресов. Одиночные значения совместимы с предыдущей
        # версией. Для двух пропавших ролей сохраняем только их номера.
        i=job["id"]
        plan=job["plan"]
        count=len(plan["hashes"])
        missing=sorted(set(range(count))-sources.keys())
        if (busy or len(missing)>(2 if count==6 else 1) or
                any(plan["members"][n]!=p["peer"] for n,p,_ in sources.values())):
            with self.db:self.db.execute("DELETE FROM observations WHERE id=?",(i,))
            return None
        row=self.db.execute("SELECT stamp,history FROM observations WHERE id=?",(i,)).fetchone()
        history=json.loads(row[1]) if row and row[0]==stamp else []
        if history:
            gap=now-history[-1][0]
            if gap<0 or gap>600:history=[]
            elif gap<20:return None
        history=[v for v in history[-11:] if now-v[0]<=900]
        history.append([now,missing if len(missing)>1 else missing[0] if missing else -1])
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO observations VALUES(?,?,?,?)",
                            (i,stamp,now,json.dumps(history,separators=(",",":"))))
        if missing:return None
        # Сбой засчитывается между двумя полными опросами. Даже если ответы
        # пришли в разное время, один непрерывный сбой учитывается один раз.
        episodes=[]
        absent=None
        for _,value in history:
            if value==-1:
                if absent:episodes.append(absent)
                absent=set()
            elif absent is not None:
                absent.update(value if isinstance(value,list) else [value])
        if len(episodes)<2:return None
        # Две нестабильные роли могут пропадать и по очереди.
        recent=episodes[-4:]
        risks=sorted(n for n in range(count) if sum(n in event for event in recent)>=2)
        if not any(n in episodes[-1] for n in risks):return None
        if len(risks) not in (1,2):return None
        # При двух одновременных рисках выбираем противоположные роли
        # независимо от скорости сети и порядка прихода ответов.
        second=secondary_slot(plan)
        free=[n for n in risks if n not in covered]
        if not free or (second and len(risks)==1 and not covered):return None
        return free[-1 if second else 0]

    def forecast_counts(self):
        copying,protected=self.db.execute("""SELECT count(*)-coalesce(sum(ready),0),coalesce(sum(ready),0)
            FROM preventive JOIN objects USING(id) WHERE until>?""",(int(time.time()),)).fetchone()
        return dict(copying=copying,preventive=protected)

    def promote(self,job,lane,*,preventive=False):
        i=job["id"]
        row=self.db.execute("SELECT proposal FROM spares WHERE id=? AND until>?",(i,int(time.time()))).fetchone()
        require(row and json.loads(row[0])==job and self.authorized_spare(job) and not self.queued(i))
        plan=job["plan"]
        count=len(plan["hashes"])
        require(type(lane) is int and 0<=lane<count)
        meta={k:job[k] for k in ("id","origin","target","until","size","header")}
        meta.update(lane=lane,lanes=count,digest=plan["hashes"][lane])
        s=self.usage()
        reserve=self.spare_cost(i) if preventive else 0
        require(s["received"]+s["sent"]+reserve+job["size"]*(4 if count==6 else 2)<=self.budget)
        # Роль и запись для дозагрузки фиксируются до первого запроса данных.
        with self.db:
            self.db.execute("DELETE FROM spares WHERE id=?",(i,))
            meta["access"]=self.rules(meta,plan["members"],plan["lane"])
            self.begin(meta,delegated=True)
            self.db.execute("INSERT INTO orders(id,members,touched) VALUES(?,?,0)",
                            (i,json.dumps(plan["members"])))
            self.db.execute("INSERT INTO promotions VALUES(?,?)",(i,row[0]))
            if preventive:self.db.execute("INSERT INTO preventive VALUES(?)",(i,))
        del meta["access"]
        return meta

    def spare_status(self,tag,i):
        row=self.db.execute("SELECT proposal FROM spares WHERE id=? AND until>?",(i,int(time.time()))).fetchone()
        if not row:return False
        return self.lease(tag)["peer"]==json.loads(row[0])["origin"]

    def authorize(self,owner,until,peers):
        ident(owner)
        require(type(peers) is list and len(peers)<=24 and type(until) is int)
        require(time.time()<until<=time.time()+WEEK+90)
        for p in peers:
            require(type(p) is dict and set(p)=={"peer","tag","key","inbound","outbound","caller","routes"})
            require(ident(p["peer"])!=owner)
            for k in ("key","inbound","outbound"):ident(p[k])
            require(p["caller"]==owner)
            require(isinstance(p["tag"],str) and re.fullmatch("[a-zA-Z0-9_-]{43}",p["tag"]))
            require(type(p["routes"]) is list and len(p["routes"])<=2)
            for dst in p["routes"]:checked_destination(dst)
        with self.db:
            self.db.execute("DELETE FROM leases")
            for p in peers:
                self.db.execute("INSERT INTO leases VALUES(?,?,?,?,?)",
                    (p["peer"],p["tag"],until,owner,json.dumps(dict(p,until=until,owner=owner))))
            for i,packed in self.db.execute("SELECT id,proposal FROM pool_permits").fetchall():
                if not self.authorized_spare(json.loads(packed)):
                    self.db.execute("DELETE FROM pool_permits WHERE id=?",(i,))
            for job in self.watches():
                if not self.authorized_spare(job):
                    self.db.execute("DELETE FROM spares WHERE id=?",(job["id"],))
            for i,packed,members in self.db.execute(
                    "SELECT id,meta,members FROM objects JOIN orders USING(id)").fetchall():
                row=json.loads(packed)
                try:rules=self.rules(row,json.loads(members))
                except ValueError:
                    self.db.execute("DELETE FROM objects WHERE id=?",(i,))
                    continue
                self.db.execute("DELETE FROM grants WHERE id=?",(i,))
                for item in rules:
                    self.db.execute("INSERT INTO grants VALUES(?,?,?,?)",(i,item["tag"],item["key"],item["role"]))
        return self.counts()

    def counts(self):
        n,ready=self.db.execute("SELECT count(*),coalesce(sum(ready),0) FROM orders JOIN objects USING(id)").fetchone()
        waiting=self.db.execute("SELECT count(*) FROM spares WHERE until>?",(int(time.time()),)).fetchone()[0]
        covered=self.db.execute("SELECT count(*) FROM promotions JOIN objects USING(id) WHERE ready=1 AND until>?",(int(time.time()),)).fetchone()[0]
        return dict(total=n,ready=ready,waiting=waiting,covered=covered,**self.forecast_counts(),**self.refill_counts(),peers=self.db.execute("SELECT count(*) FROM leases WHERE until>?",(int(time.time()),)).fetchone()[0])

    def rules(self,row,members,seat=None):
        now=int(time.time())
        peers={k:json.loads(v) for k,v in self.db.execute("SELECT peer,record FROM leases WHERE until>?",(now,))}
        require(row["origin"] in peers and row["target"] in peers)
        owner=peers[row["origin"]]["owner"]
        if members:
            if seat is None:
                saved=self.db.execute("SELECT proposal FROM promotions WHERE id=?",(row["id"],)).fetchone()
                seat=json.loads(saved[0])["plan"]["lane"] if saved else row["lane"]
            require(members[seat]==owner)
        def grant(peer,role):
            return dict(tag=peers[peer]["tag"],key=peers[peer]["key"],role=role)
        return [grant(row["origin"],"proof"),grant(row["target"],"read")]+[
            grant(peer,"repair") for peer in members if peer in peers]

    def admit(self,tag,offer):
        # Источник определяется соединением. Владелец не делегирует отправителю
        # ни выбор ключей, ни права на чтение чужих поручений.
        source=self.lease(tag)
        require(type(offer) is dict and set(offer)=={"id","target","until","size","header","digest","automatic","plan"})
        require(offer["automatic"] is True)
        row={k:offer[k] for k in ("id","target","until","size","header","digest")}
        i=ident(row["id"])
        row.update(origin=source["peer"],lane=0,lanes=1)
        ident(row["target"])
        members=[]
        plan=offer["plan"]
        if plan is not None:
            require(type(plan) is dict and set(plan)=={"lane","wire","members","hashes"}|({"pool"} if plan.get("pool") is True else set()))
            members=plan["members"]
            require(type(members) is list and 3<=len(members)<=12 and all(ident(k) for k in members))
            require(len(set(members))==len(members) and row["target"] not in members and row["origin"] not in members)
            require(type(plan["hashes"]) is list)
            count=len(plan["hashes"])
            require((plan.get("pool") is True)==(len(members)>pool_start(plan)))
            require((count==3 and len(members)<=8) or (count==6 and len(members)>=6))
            lane=plan["lane"]
            require(type(lane) is int and 0<=lane<len(members) and members[lane]==source["owner"])
            require(type(plan["hashes"]) is list and len(plan["hashes"])==count and all(ident(k) for k in plan["hashes"]))
            require(plan["hashes"][lane%count]==row["digest"])
            wire=plan["wire"]
            require(type(wire) is int and 8*MONTH<=wire<=16384*UNIT and (wire-1)%UNIT>=16)
            require(row["size"]==((wire+UNIT-1)//UNIT)*(UNIT//(4 if count==6 else 2)))
            if lane>=count:
                # Валидируем заголовок и размеры теми же правилами, что и у обычной части.
                sample=dict(row,lane=lane%count,lanes=count)
                validate(dict(sample,access=self.rules(sample,members,lane)))
                if lane>=pool_start(plan):return self.register_pool(dict(row,plan=plan))
                require(not self.db.execute("SELECT 1 FROM pool_permits WHERE id=?",(i,)).fetchone())
                return self.reserve(dict(row,plan=plan))
            row.update(lane=lane,lanes=count)
        require(not self.db.execute("SELECT 1 FROM spares WHERE id=?",(i,)).fetchone())
        require(not self.db.execute("SELECT 1 FROM pool_permits WHERE id=?",(i,)).fetchone())
        row["access"]=self.rules(row,members)
        validate(row)
        old=self.db.execute("SELECT meta,members,pos,ready FROM objects LEFT JOIN orders USING(id) WHERE id=?",(i,)).fetchone()
        if old:
            require(json.loads(old[0])=={k:v for k,v in row.items() if k!="access"})
            require(old[1] is None or json.loads(old[1])==members)
            require(old[1] is not None or old[3])
            return dict(pos=old[2],ready=bool(old[3]))
        with self.db:
            status=self.begin(row,delegated=True)
            self.db.execute("INSERT INTO orders(id,members,touched) VALUES(?,?,?)",
                            (i,json.dumps(members),int(time.time())))
        return status

    def pending(self,tag,i,pos,size):
        source=self.lease(tag)
        entry=self.db.execute("""SELECT meta,width,size FROM orders JOIN objects USING(id)
            WHERE id=? AND ready=0 AND pos=? AND until>?""",(ident(i),pos,int(time.time()))).fetchone()
        require(entry and json.loads(entry[0])["origin"]==source["peer"] and type(pos) is int)
        require(type(size) is int and 0<size<=8*entry[1] and size+pos*entry[1]<=entry[2])

    def inspect(self,resuming=()):
        # Короткая фоновая проверка и немедленное обнаружение пропавших блоков.
        now=int(time.time())
        jobs=[]
        for i,ready,size,width,meta,members,cursor,touched,attempts in self.db.execute("""
                SELECT id,ready,size,width,meta,members,cursor,touched,attempts
                FROM orders JOIN objects USING(id) WHERE until>? ORDER BY touched""",(now,)).fetchall():
            last=(size+width-1)//width
            if ready:
                bad=self.db.execute("SELECT count(*) FROM blocks WHERE id=?",(i,)).fetchone()[0]!=last
                with self.db:
                    end=min(cursor+32,last)
                    for pos,b,digest in self.db.execute("SELECT pos,data,digest FROM blocks WHERE id=? AND pos>=? AND pos<?",
                                                       (i,cursor,end)).fetchall():
                        if hashlib.sha256(b).digest()!=digest:
                            self.db.execute("DELETE FROM blocks WHERE id=? AND pos=?",(i,pos))
                            bad=True
                    self.db.execute("UPDATE orders SET cursor=? WHERE id=?",(end%last,i))
                    if bad:self.rewind(i,last)
                if not bad:continue
            elif i not in resuming:
                # Только назначенная замена вправе начать без ожидания автора.
                # Первые два повтора остаются короткими. При длительном
                # отсутствии источников возвращаемся к редким проверкам.
                delay=min(1800,45*(2**min(6,attempts)))
                if now-touched<delay and attempts<3 and self.db.execute("SELECT 1 FROM promotions WHERE id=?",(i,)).fetchone():
                    delay=15*attempts
                if now-touched<delay:continue
            row=json.loads(meta)
            if row["lanes"]>1:jobs.append((i,row,json.loads(members)))
        return jobs

    def yield_repair(self,i,elapsed):
        if elapsed<90:return False
        if elapsed>=300:return True
        return bool(self.db.execute("""SELECT 1 FROM orders JOIN objects USING(id)
            WHERE id<>? AND ready=0 AND until>? LIMIT 1""",(i,int(time.time()))).fetchone())

    def rewind(self,i,last):
        gap=0
        for pos, in self.db.execute("SELECT pos FROM blocks WHERE id=? ORDER BY pos",(i,)):
            if gap!=pos:break
            gap+=1
        require(gap<last)
        self.db.execute("UPDATE objects SET ready=0,pos=? WHERE id=?",(gap,i))

    def gap(self,i,meta):
        entry=self.db.execute("""SELECT pos,width,size,meta FROM orders JOIN objects USING(id)
            WHERE id=? AND ready=0 AND until>?""",(i,int(time.time()))).fetchone()
        require(entry and json.loads(entry[3])==meta)
        pos,width,size,_=entry
        nextpos=self.db.execute("SELECT min(pos) FROM blocks WHERE id=? AND pos>?",(i,pos)).fetchone()[0]
        return pos,min(8,(nextpos or size//width)-pos),width

    def usage(self):
        month=time.strftime("%Y-%m",time.gmtime())
        old,rx,tx=self.db.execute("SELECT month,rx,tx FROM meter WHERE id=1").fetchone()
        if month>old:old,rx,tx=month,0,0
        used,count,ready=self.db.execute("SELECT coalesce(sum(size),0),count(*),coalesce(sum(ready),0) FROM objects").fetchone()
        reserved,waiting=self.db.execute("SELECT coalesce(sum(size),0),count(*) FROM spares").fetchone()
        return dict(month=old,received=rx,sent=tx,used=used+reserved,items=count+waiting,ready=ready,
                    reserved=reserved,waiting=waiting,capacity=self.quota,budget=self.budget,**self.forecast_counts(),**self.refill_counts(),
                    suspect=self.db.execute("SELECT count(suspect) FROM spares").fetchone()[0],
                    covered=self.db.execute("SELECT count(*) FROM promotions JOIN objects USING(id) WHERE ready=1").fetchone()[0])

    def charge(self,size,outgoing):
        state=self.usage()
        require(type(size) is int and 0<size<=8*UNIT)
        require(state["received"]+state["sent"]+size<=self.budget)
        state["sent" if outgoing else "received"]+=size
        with self.db:self.db.execute("UPDATE meter SET month=?,rx=?,tx=? WHERE id=1",
            (state["month"],state["received"],state["sent"]))

    def prune(self):
        now=int(time.time())
        with self.db:
            self.db.execute("DELETE FROM leases WHERE until<=?",(now,))
            self.db.execute("DELETE FROM observations WHERE updated<? OR updated>?",(now-600,now))
            self.db.execute("DELETE FROM spares WHERE id IN (SELECT id FROM pool_holds WHERE deadline<=?)",(now,))
            self.db.execute("DELETE FROM spares WHERE until<=? OR NOT EXISTS(SELECT 1 FROM leases)",(now,))
            self.db.execute("DELETE FROM pool_permits WHERE until<=? OR NOT EXISTS(SELECT 1 FROM leases)",(now,))
            self.db.execute("""DELETE FROM objects WHERE until<=? OR
                (id IN (SELECT id FROM orders) AND NOT EXISTS(SELECT 1 FROM leases))""",(now,))

    def sync(self,ids,*,reset=True):
        require(type(ids) is list and len(ids)<=32)
        keep={ident(i) for i in ids}
        with self.db:
            if reset:
                self.db.execute("DELETE FROM leases")
                self.db.execute("DELETE FROM spares")
                self.db.execute("DELETE FROM pool_permits")
            for i, in self.db.execute("SELECT id FROM objects WHERE ? OR id NOT IN (SELECT id FROM orders)",(int(reset),)).fetchall():
                if i not in keep:self.db.execute("DELETE FROM objects WHERE id=?",(i,))
        return self.usage()

    def begin(self,row,delegated=False):
        width=validate(row)
        meta=json.dumps({k:v for k,v in row.items() if k!="access"},sort_keys=True)
        i=row["id"]
        with (nullcontext() if delegated else self.db):
            old=self.db.execute("SELECT meta,pos,ready FROM objects WHERE id=?",(i,)).fetchone()
            if old:
                require(old[0]==meta)
                if self.db.execute("SELECT 1 FROM orders WHERE id=?",(i,)).fetchone():
                    return dict(pos=old[1],ready=bool(old[2]))
            else:
                status=self.usage()
                require(status["items"]<32 and status["used"]+row["size"]<=self.quota)
                require(not self.db.execute("SELECT 1 FROM spares WHERE id=?",(i,)).fetchone())
                require(shutil.disk_usage(self.root).free>=row["size"]+status["reserved"]+128*MONTH)
                self.db.execute("INSERT INTO objects VALUES(?,?,?,?,?,0,0)",(i,row["until"],row["size"],width,meta))
            self.db.execute("DELETE FROM grants WHERE id=?",(i,))
            for a in row["access"]:
                self.db.execute("INSERT INTO grants VALUES(?,?,?,?)",(i,a["tag"],a["key"],a["role"]))
        return dict(pos=old[1] if old else 0,ready=bool(old and old[2]))

    def append(self,i,pos,data):
        head=self.db.execute("SELECT pos,width,size,meta FROM objects WHERE id=? AND ready=0 AND until>?",
                             (ident(i),int(time.time()))).fetchone()
        require(head and type(pos) is int and pos==head[0])
        _,width,size,meta=head
        require(0<len(data)<=8*width and pos*width+len(data)<=size)
        final=pos*width+len(data)==size
        require(final or len(data)%width==0)
        require(shutil.disk_usage(self.root).free>=128*MONTH+len(data))
        valid=True
        with self.db:
            for start in range(0,len(data),width):
                block=data[start:start+width]
                self.db.execute("INSERT OR REPLACE INTO blocks VALUES(?,?,?,?)",(i,pos,block,hashlib.sha256(block).digest()))
                pos+=1
            managed=self.db.execute("SELECT 1 FROM orders WHERE id=?",(i,)).fetchone()
            if managed:
                self.db.execute("UPDATE orders SET touched=?,attempts=0 WHERE id=?",(int(time.time()),i))
                for n, in self.db.execute("SELECT pos FROM blocks WHERE id=? AND pos>=? ORDER BY pos",(i,pos)):
                    if pos!=n:break
                    pos+=1
                final=pos*width>=size
            if final:
                info=json.loads(meta)
                proof=hashlib.sha256(info["header"].encode())
                for b, in self.db.execute("SELECT data FROM blocks WHERE id=? ORDER BY pos",(i,)):
                    proof.update(b)
                valid=proof.hexdigest()==info["digest"]
            if valid:self.db.execute("UPDATE objects SET pos=?,ready=? WHERE id=?",(pos,int(final),i))
            elif managed:
                self.db.execute("DELETE FROM blocks WHERE id=?",(i,))
                self.db.execute("UPDATE objects SET ready=0,pos=0 WHERE id=?",(i,))
                self.db.execute("UPDATE orders SET attempts=attempts+1 WHERE id=?",(i,))
            else:self.db.execute("DELETE FROM objects WHERE id=?",(i,))
        require(valid)
        return dict(pos=pos,ready=final)

    def reader_key(self,tag):
        require(isinstance(tag,str) and len(tag)==43)
        row=self.db.execute("""SELECT secret FROM grants JOIN objects USING(id)
            WHERE tag=? AND ready=1 AND until>? AND (id NOT IN (SELECT id FROM orders) OR
            EXISTS(SELECT 1 FROM leases WHERE tag=grants.tag AND until>?)) LIMIT 1""",
            (tag,int(time.time()),int(time.time()))).fetchone()
        return bytes.fromhex(row[0] if row else self.lease(tag)["key"])

    def read(self,tag,request):
        mode=request["mode"]
        if mode in ("capacity","stripeCapacity","sixCapacity","reserveCapacity"):
            return self.capacity(tag,request)
        if "grant" in request:
            # Both the reader's current lease and the original object's grant must exist.
            require(mode=="forward" and set(request)<={"mode","id","grant","part","span","batch"})
            i=ident(request["id"])
            original,sent=linked_reader("fast",self.lease(tag)["peer"],i,request["grant"])
            row=self.db.execute("""SELECT meta FROM objects JOIN grants USING(id)
                WHERE id=? AND ready=1 AND until>? AND role=? AND (id NOT IN (SELECT id FROM orders)
                OR EXISTS(SELECT 1 FROM leases WHERE tag=grants.tag AND until>?))""",
                (i,int(time.time()),"proof" if sent else "read",int(time.time()))).fetchone()
            require(row)
            obj=json.loads(row[0])
            require(obj["origin" if sent else "target"]==original)
            if "part" not in request:
                require(set(request)=={"mode","id","grant"})
                return json.dumps(dict(lane=obj["lane"],lanes=obj["lanes"]) if obj["lanes"]>1 else {}).encode()
            return self.blocks(i,request)
        role={"index":"read","forward":"read","proof":"proof","share":"repair","probe":"repair","refill":"repair"}[mode]
        rows=self.db.execute("""SELECT meta FROM objects JOIN grants USING(id)
          WHERE ready=1 AND until>? AND tag=? AND role=? AND (id NOT IN (SELECT id FROM orders) OR
            EXISTS(SELECT 1 FROM leases WHERE tag=grants.tag AND until>?)) ORDER BY objects.rowid DESC""",
          (int(time.time()),tag,role,int(time.time())))
        allowed=[json.loads(r[0]) for r in rows]
        if mode=="index" or (mode=="forward" and "id" not in request):
            require(set(request)==({"mode"} if mode=="index" else {"mode","origin"}))
            result=[dict(id=r["id"],header=r["header"],**(dict(lane=r["lane"],lanes=r["lanes"]) if r["lanes"]>1 else {}))
                    for r in allowed if mode=="index" or request["origin"]==r["origin"]]
            return json.dumps(result[:32 if mode=="index" else 16],separators=(",",":")).encode()
        i=ident(request["id"])
        row=next((x for x in allowed if x["id"]==i),None)
        if not row and mode=="proof" and set(request)=={"mode","id"} and self.spare_status(tag,i):
            return b"standby"
        if not row and mode=="probe" and set(request)=={"mode","id","origin"}:
            now=int(time.time())
            pending=self.db.execute("""SELECT meta FROM objects JOIN orders USING(id) JOIN grants USING(id)
                WHERE id=? AND ready=0 AND until>? AND touched>? AND tag=? AND role='repair'""",
                (i,now,now-120,tag)).fetchone()
            require(pending and json.loads(pending[0])["origin"]==request["origin"])
            self.lease(tag)
            return b"working"
        require(row)
        if mode=="proof":
            require(set(request)=={"mode","id"})
            return row["digest"].encode()
        require(request["origin"]==row["origin"])
        if mode=="refill":
            promoted=self.db.execute("SELECT proposal FROM promotions WHERE id=?",(i,)).fetchone()
            require(promoted)
            job=json.loads(promoted[0])
            plan=job["plan"]
            next_seat=plan["lane"]+(2 if row["lanes"]==6 else 1)
            peer=self.lease(tag)["peer"]
            if next_seat>=pool_start(plan) and peer in plan["members"][pool_start(plan):]:
                require(set(request)=={"mode","id","origin","slot","scope"})
                require(type(request["slot"]) is int and request["slot"]==int(secondary_slot(plan)))
                require(request["scope"]==receipt(job,0).hex())
                if not self.confirm_pool(i,peer):return bytes(32)
            else:
                require(set(request)=={"mode","id","origin"})
                require(next_seat<min(pool_start(plan),len(plan["members"])) and plan["members"][next_seat]==peer)
            require(plan["hashes"][row["lane"]]==row["digest"])
            return receipt(job,row["lane"])
        if mode in ("probe","share"):require(row["lanes"]>1)
        if mode=="probe":
            require(set(request)=={"mode","id","origin"})
            return str(row["lane"]).encode()
        require(set(request)<={"mode","id","origin","part","span","batch"})
        return self.blocks(i,request)

    def blocks(self,i,request):
        pos,span=request["part"],request.get("span",1)
        require(type(pos) is int and 0<=pos<16384 and type(span) is int and 1<=span<=8)
        blocks=self.db.execute("SELECT data,digest FROM blocks WHERE id=? AND pos>=? AND pos<? ORDER BY pos",
                               (i,pos,pos+span)).fetchall()
        require(len(blocks)==span and all(hashlib.sha256(b).digest()==h for b,h in blocks))
        return b"".join(b for b,_ in blocks)


def proof(key,label):
    return base64.urlsafe_b64encode(hmac.digest(key,label.encode(),"sha256")).rstrip(b"=").decode()


async def read_json(reader,timeout=6):
    size=int.from_bytes(await asyncio.wait_for(reader.readexactly(4),timeout),"big")
    require(0<size<=32768)
    data=json.loads(await asyncio.wait_for(reader.readexactly(size),6))
    require(isinstance(data,dict))
    return data


async def write_json(writer,msg):
    data=json.dumps(msg,separators=(",",":")).encode()
    writer.write(struct.pack(">I",len(data))+data)
    await asyncio.wait_for(writer.drain(),6)


class Server:
    def __init__(self,vault):
        self.vault=vault
        self.secret=(vault.root/"publisher").read_bytes()
        require(len(self.secret)==32)
        self.pin=fingerprint(vault.root)
        self.clients=0
        self.watches={}
        self.repairs={}
        self.active_paths={}
        self.preferred={}
        self.switches=0
        self.alternate_probes=0
        self.resuming=set()
        self.confirmed={}
        self.repair_due=asyncio.Event()
        with vault.db:vault.db.execute("UPDATE spares SET suspect=NULL WHERE suspect IS NOT NULL")
        self.lock=asyncio.Lock()

    async def connect(self,source,dst):
        addr,pin,port=checked_destination(dst)
        iface,own=self.endpoint
        require(addr!=own)
        sock=socket.socket(socket.AF_INET6,socket.SOCK_STREAM)
        writer=None
        try:
            sock.setsockopt(socket.SOL_SOCKET,socket.SO_BINDTODEVICE,iface.encode()+b"\x00")
            sock.bind((own,0))
            sock.setblocking(False)
            await asyncio.wait_for(asyncio.get_running_loop().sock_connect(sock,(addr,port)),10)
            r,writer=await asyncio.open_connection(sock=sock,ssl=self.outgoing,server_hostname="",ssl_handshake_timeout=10)
            require(hmac.compare_digest(hashlib.sha256(writer.get_extra_info("ssl_object").getpeercert(True)).hexdigest(),pin))
            challenge=ident((await read_json(r,12))["challenge"])
            key=bytes.fromhex(source["outbound"])
            nonce=secrets.token_hex(32)
            await write_json(writer,dict(mend1=True,tag=source["caller"],nonce=nonce,until=source["until"],
                proof=proof(key,"mend-login:"+challenge+pin)))
            reply=await read_json(r,12)
            require(hmac.compare_digest(reply["proof"],proof(key,"mend-server:"+nonce+challenge+pin)))
            return r,writer,reply.get("parts1") is True
        except BaseException:
            if writer:writer.close()
            else:sock.close()
            raise

    async def request_piece(self,source,dst,query,expected):
        # Повторно используем только соединение текущего ремонта. Опросы,
        # другие поручения и другие маршруты никогда не получают этот поток.
        streams=self.repairs.get(query["id"]) if query["mode"]=="share" else None
        slot=(source["tag"],tuple(dst))
        saved=streams.pop(slot,None) if streams is not None else None
        if saved and (saved[0].at_eof() or saved[1].is_closing()):
            saved[1].close()
            saved=None
        if saved:
            r,writer,left=saved
        else:
            r,writer,again=await self.connect(source,dst)
            left=16 if again else 1
        try:
            async with self.lock:
                require(self.vault.lease(source["tag"])==source)
                self.vault.charge(expected,False)
            await write_json(writer,{"attachment":query})
            size=(await read_json(r,15 if query["mode"]=="share" else 12))["bytes"]
            require(type(size) is int)
            if query["mode"]=="probe" and size==7:
                async with self.lock:self.vault.charge(size-expected,False)
            else:require(size==expected)
            data=await asyncio.wait_for(r.readexactly(size),45)
            # После 16 ответов другая сторона ждёт закрытия. Не посылаем
            # 17-й запрос в завершённый поток и не списываем его дважды.
            if left>1 and streams is not None:
                streams[slot]=(r,writer,left-1)
                writer=None
            return data
        finally:
            if writer:writer.close()

    def candidates(self,entry):
        # Метка включает адреса, ключи и срок из текущего разрешения. При
        # отзыве она бесполезна. Адресов вне утверждённого списка здесь нет.
        routes=entry["routes"]
        if len(routes)<2:return routes
        stamp=self.source_stamp(entry)
        if self.preferred.get(stamp,0)>time.monotonic():return routes[::-1]
        return routes

    def prefer(self,entry,dst):
        if len(entry["routes"])<2:return
        stamp=self.source_stamp(entry)
        if dst==entry["routes"][0]:
            self.preferred.pop(stamp,None)
        else:
            if len(self.preferred)>=24:self.preferred.pop(next(iter(self.preferred)))
            self.preferred[stamp]=time.monotonic()+180

    async def routed_piece(self,lane,entry,dst,query,expected):
        # Если связь оборвалась после опроса, повторяем только текущую
        # порцию. Другой адрес должен подтвердить ту же роль в этом файле.
        routes=entry["routes"]
        chosen=self.active_paths.get(query["id"],{})
        first=chosen.get(entry["tag"],dst)
        require(dst in routes and first in routes)
        async def allowed():
            async with self.lock:
                require(self.vault.lease(entry["tag"])==entry)
        async def read(route,verify):
            await allowed()
            if verify:
                q=dict(mode="probe",id=query["id"],origin=query["origin"])
                require(await self.request_piece(entry,route,q,1)==str(lane).encode())
                await allowed()
            return await self.request_piece(entry,route,query,expected)
        try:
            data=await read(first,False)
        except (OSError,asyncio.TimeoutError,asyncio.IncompleteReadError):
            alternate=next((r for r in routes if r!=first),None)
            if alternate is None:raise
            data=await read(alternate,True)
            await allowed()
            chosen[entry["tag"]]=alternate
            self.prefer(entry,alternate)
            self.switches+=1
            return data
        return data

    async def collect(self,sources,query,expected):
        # Два независимых чтения. Освободившееся место сразу получает
        # следующий источник. Номер в результате соответствует входной роли.
        require(1<=len(sources)<=4)
        result=[None]*len(sources)
        pending=iter(enumerate(sources))
        missing=[]
        async def worker():
            for index,(lane,p,r) in pending:
                try:
                    result[index]=await self.routed_piece(lane,p,r,query,expected)
                except (asyncio.TimeoutError,asyncio.IncompleteReadError,ConnectionError):
                    # Для 4 из 6 сохраняем три успешных ответа только в этой
                    # порции. Две ошибки возвращают обычный режим ожидания.
                    if len(sources)!=4 or missing:raise
                    missing.append(index)
        tasks=[asyncio.create_task(worker()) for _ in range(min(2,len(sources)))]
        try:await asyncio.gather(*tasks)
        finally:
            for task in tasks:task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
        if missing:
            [index]=missing
            # Никаких повторов при отзыве, несовпадении роли или нехватке
            # бюджета. Сам запрос проходит обычную проверку и тарификацию.
            async with self.lock:
                require(all(self.vault.lease(p["tag"])==p for _,p,_ in sources))
            lane,p,r=sources[index]
            result[index]=await self.routed_piece(lane,p,r,query,expected)
        return result

    async def survey(self,i,origin,members,count,covered=None):
        async with self.lock:
            entries={p:self.vault.lease(tag) for p,tag in self.vault.db.execute(
                "SELECT peer,tag FROM leases WHERE until>?",(int(time.time()),)) if p in members}
        retryable=set()
        async def probe(peer,entry):
            for index,route in enumerate(self.candidates(entry)):
                try:
                    async with self.lock:
                        require(self.vault.lease(entry["tag"])==entry)
                    q=dict(mode="probe",id=i,origin=origin)
                    result=await self.request_piece(entry,route,q,1)
                    if result==b"working":return "working"
                    require(result in [str(j).encode() for j in range(count)])
                    lane=int(result)
                    require(members.index(peer)==lane or members.index(peer)>=count)
                    if index:
                        self.prefer(entry,route)
                        self.alternate_probes+=1
                    return lane,entry,route
                except (asyncio.TimeoutError,asyncio.IncompleteReadError,ConnectionError):
                    retryable.add(peer)
                except FAILURES:continue
            return None
        # До четырёх коротких опросов одновременно, чтобы отключённые
        # хранители не задерживали ответы живых. Блоки читаем только парами.
        limit=asyncio.Semaphore(4)
        async def limited(peer,entry):
            async with limit:return await probe(peer,entry)
        async def poll(peers):
            tasks=[asyncio.create_task(limited(peer,entries[peer])) for peer in peers]
            try:return await asyncio.gather(*tasks)
            finally:
                for task in tasks:task.cancel()
                await asyncio.gather(*tasks,return_exceptions=True)
        started=time.monotonic()
        results=await poll(entries)
        # Сохраняем удачные ответы внутри одного опроса. При частичном
        # обрыве повторяем только недостающие запросы, один раз. Полный
        # отказ связи не порождает дополнительную волну подключений.
        distinct={r[0] for r in results if r and r!="working"}
        if (0<len(distinct)<(4 if count==6 else 2) and "working" not in results
                and time.monotonic()-started<18):
            failed=[p for p,r in zip(entries,results) if r is None and p in retryable]
            if failed:
                try:results.extend(await asyncio.wait_for(poll(failed),14))
                except asyncio.TimeoutError:pass
        sources={}
        for result in results:
            if result and result!="working":
                # Сохраняем ответ резерва, если часть уже продублирована.
                lane,entry,_=result
                spare=entry["peer"]!=members[lane]
                if covered is not None and spare:covered.add(lane)
                # При наблюдении отличаем возврат оригинала от копии у соседа.
                if lane not in sources or spare==(covered is None):sources[lane]=result
        return sources,"working" in results

    async def check_reserve(self,job,watch):
        plan=job["plan"]
        async with self.lock:
            require(self.vault.authorized_spare(job))
            stamp=self.vault.route_stamp(job)
            source=self.vault.refill_source(job) if self.vault.queued(job["id"]) else None
        if source:
            # До подтверждения от назначенной службы не опрашиваем всю сеть.
            # Незавершённое восстановление, тайм-аут и старый ключ не подходят.
            query=dict(mode="refill",id=job["id"],origin=job["origin"])
            if "parent" in plan:
                query.update(slot=plan["slot"],scope=receipt(job,0).hex())
            for route in self.candidates(source):
                try:ack=await self.request_piece(source,route,query,32)
                except FAILURES:continue
                async with self.lock:
                    require(self.vault.route_stamp(job)==stamp)
                    if ack==bytes(32) and "parent" in plan:
                        require(self.vault.refill_source(job)==source)
                        with self.vault.db:self.vault.db.execute("DELETE FROM spares WHERE id=?",(job["id"],))
                        return
                    self.vault.activate(job,source,ack)
                watch.due=0
                return
            watch.due=time.monotonic()+30
            return
        covered=set()
        count=len(plan["hashes"])
        started=time.monotonic()
        sources,working=await self.survey(job["id"],job["origin"],survey_members(plan),count,covered)
        async with self.lock:
            require(self.vault.authorized_spare(job) and self.vault.route_stamp(job)==stamp)
            require(all(self.vault.lease(p["tag"])==p for _,p,_ in sources.values()))
            if watch.stamp!=stamp:
                watch.first=watch.last=watch.lane=None
                watch.partial=0
                watch.stamp=stamp
            lane=watch.observe(plan,sources,working,time.monotonic(),started)
            if lane is not None:
                self.vault.promote(job,lane)
                self.remember_sources(job,lane,sources)
                self.repair_due.set()
                return
            # Наличие всех оригиналов разрешает соседу параллельно готовить
            # вторую роль. Отсутствие хотя бы одного сохраняет приоритет ремонта.
            risk=self.vault.forecast(job,sources,working and len(sources)<count,stamp,int(time.time()),covered)
            if risk is not None:
                self.vault.promote(job,risk,preventive=True)
                self.remember_sources(job,risk,sources)
                self.repair_due.set()

    def remember_sources(self,job,lane,sources):
        # Одноразовая подсказка для первого чтения. Ключи и соединения
        # опроса не сохраняем. Для передачи нужна новая аутентификация.
        now=time.monotonic()
        self.confirmed={i:v for i,v in self.confirmed.items() if v[0]>now}
        if len(self.confirmed)>=32:return
        points=[(n,p["tag"],self.source_stamp(p),p["routes"].index(route))
                for n,p,route in sources.values()]
        self.confirmed[job["id"]]=(now+30,receipt(job,lane),points)

    @staticmethod
    def source_stamp(entry):
        return hashlib.sha256(json.dumps(entry,sort_keys=True).encode()).digest()

    def take_sources(self,i,row):
        hint=self.confirmed.pop(i,None)
        if not hint or hint[0]<=time.monotonic():return
        saved=self.vault.db.execute("SELECT proposal FROM promotions WHERE id=?",(i,)).fetchone()
        if not saved:return
        job=json.loads(saved[0])
        if receipt(job,row["lane"])!=hint[1]:return
        result={}
        for lane,tag,stamp,index in hint[2]:
            try:entry=self.vault.lease(tag)
            except ValueError:return
            if self.source_stamp(entry)!=stamp:return
            result[lane]=(lane,entry,entry["routes"][index])
        return result

    async def patrol(self):
        async with self.lock:pending={j["id"]:j for j in self.vault.watches()}
        # Наблюдение не переживает отзыв, смену поручения и перезапуск процесса.
        for i in list(self.watches):
            if self.watches[i][0]!=pending.get(i):del self.watches[i]
        for i,job in pending.items():
            if i not in self.watches:self.watches[i]=(job,Watch())
        for job,watch in sorted(self.watches.values(),key=lambda entry:entry[1].due)[:4]:
            if watch.due>time.monotonic():break
            previous=watch.lane
            timeout=75 if len(job["plan"]["hashes"])==6 or job["plan"].get("pool") else 35
            try:await asyncio.wait_for(self.check_reserve(job,watch),timeout)
            except FAILURES:
                watch.observe(job["plan"],{},True,time.monotonic())
                async with self.lock:
                    with self.vault.db:
                        self.vault.db.execute("DELETE FROM observations WHERE id=?",(job["id"],))
            if watch.lane!=previous:
                async with self.lock:
                    with self.vault.db:
                        self.vault.db.execute("UPDATE spares SET suspect=? WHERE id=?",(watch.lane,job["id"]))

    async def recruit(self,i,job,lane):
        plan=job["plan"]
        pool=plan["members"][pool_start(plan):]
        query=dict(id=i,origin=job["origin"],slot=int(secondary_slot(plan)),receipt=receipt(job,lane).hex())
        async with self.lock:
            entries={p:self.vault.lease(tag) for p,tag in self.vault.db.execute(
                "SELECT peer,tag FROM leases WHERE until>?",(int(time.time()),)) if p in pool}

        async def ask(peer,mode):
            entry=entries[peer]
            for route in self.candidates(entry):
                try:
                    async with self.lock:
                        require(self.vault.lease(entry["tag"])==entry)
                    result=await self.request_piece(entry,route,dict(query,mode=mode),1)
                    if result in (b"0",b"1",b"2",b"3",b"4"):
                        if route!=entry["routes"][0]:self.prefer(entry,route)
                        return int(result)
                except FAILURES:continue
            return 0

        # Не более двух запросов одновременно. При равном доступном месте
        # сохраняем порядок, рассчитанный по наблюдениям отправителя.
        bids=[]
        peers=[p for p in pool if p in entries]
        for pos in range(0,len(peers),2):
            pair=peers[pos:pos+2]
            rooms=await asyncio.gather(*(ask(p,"poolRoom") for p in pair))
            bids.extend((room,p) for room,p in zip(rooms,pair) if room)
        for _,peer in sorted(bids,key=lambda x:-x[0]):
            async with self.lock:self.vault.choose(i,job,lane,entries[peer])
            # Даже если ответ потерялся, до конца окна кандидат может
            # подтвердить назначение. При явном отказе пробуем следующего.
            try:
                entry=entries[peer]
                route=self.candidates(entry)[0]
                reply=await self.request_piece(entry,route,dict(query,mode="poolHold"),1)
            except FAILURES:return
            if reply!=b"0":return
            async with self.lock:
                with self.vault.db:
                    self.vault.db.execute("DELETE FROM pool_choices WHERE id=? AND winner=? AND confirmed=0",(i,peer))

    async def replenish(self):
        due={}
        while True:
            async with self.lock:jobs=list(self.vault.recruiters())
            due={i:due.get(i,0) for i,_,_ in jobs}
            for i,job,lane in sorted(jobs,key=lambda item:due[item[0]])[:2]:
                if due[i]>time.monotonic():break
                try:await asyncio.wait_for(self.recruit(i,job,lane),90)
                except FAILURES:pass
                due[i]=time.monotonic()+60
            await asyncio.sleep(10)

    async def monitor(self):
        while True:
            await self.patrol()
            # Не округляем срок до следующего десятисекундного такта.
            # Просроченная очередь по-прежнему обрабатывается по 4 за такт.
            now=time.monotonic()
            delay=min((w.due-now for _,w in self.watches.values() if w.due>now),default=10)
            await asyncio.sleep(min(10,max(1,delay)))

    async def mend(self,i,row,members):
        require(i not in self.repairs)
        self.repairs[i]={}
        self.active_paths[i]={}
        try:await self.mend_parts(i,row,members)
        finally:
            self.active_paths.pop(i)
            for _,writer,_ in self.repairs.pop(i).values():writer.close()

    async def mend_parts(self,i,row,members):
        started=time.monotonic()
        needed=4 if row["lanes"]==6 else 2
        async with self.lock:
            state=self.vault.db.execute("""SELECT attempts,preventive.id IS NOT NULL
                FROM orders LEFT JOIN preventive USING(id) WHERE orders.id=?""",(i,)).fetchone()
            require(state)
            attempt,preventive=state
            pooled=row["lanes"]==3 and len(members)>5
            saved=self.vault.db.execute("SELECT proposal FROM promotions WHERE id=?",(i,)).fetchone()
            job=json.loads(saved[0]) if saved else None
            if job:
                plan=job["plan"]
                require(plan["members"]==members)
                if pooled:members=survey_members(plan)
            available=self.take_sources(i,row) if not attempt else None
        if not available:
            available,_=await self.survey(i,row["origin"],members,row["lanes"])
        original=available.pop(row["lane"],None)
        sources=list(available.values())
        # При раннем копировании нужен всего один поток. При пропаже
        # устройства добираем оставшиеся блоки из независимых ролей.
        direct=original if preventive and (not attempt or len(sources)<needed) else None
        require(direct or len(sources)>=needed)
        start=attempt%max(len(sources),1)
        fallback=(sources[start:]+sources[:start])[:needed]
        # Два резерва начинают с разных пар, даже если локальный порядок
        # контактов различается. Это не меняет выбранные роли и пути.
        if needed==4 and job and len(fallback)==4:
            fallback.sort(key=lambda item:item[0])
            if secondary_slot(plan):fallback=fallback[2:]+fallback[:2]
        for _ in range(32 if pooled else 16):
            async with self.lock:gap=self.vault.gap(i,row)
            pos,span,width=gap
            # В 2 из 3 блок вдвое больше. Ограничиваем невосстановленный
            # объём одного потока так же, как при четырёх источниках.
            if needed==2:span=min(span,2 if attempt else 4)
            elif attempt:span=min(span,4)
            q=dict(mode="share",id=i,origin=row["origin"],part=pos,span=span,batch=1)
            if direct:
                _,p,r=direct
                try:data=await self.routed_piece(row["lane"],p,r,q,width*span)
                except FAILURES:
                    if len(fallback)<needed:raise
                    direct=None
            if not direct:
                blocks=await self.collect(fallback,q,width*span)
                data=restore(row["lanes"],row["lane"],[lane for lane,p,r in fallback],blocks)
            selected=[direct] if direct else fallback
            async with self.lock:
                require(all(self.vault.lease(p["tag"])==p for lane,p,r in selected))
                require(self.vault.gap(i,row)==gap)
                if (await self.commit(i,pos,data))["ready"]:return
                if needed==4:attempt=0
                # Через 90 секунд уступаем другим заданиям на границе порций.
                # Один ремонт 4 из 6 может продолжать работу как ремонт с пулом.
                elapsed=time.monotonic()-started
                if elapsed>=90 and (not (pooled or needed==4) or self.vault.yield_repair(i,elapsed)):break
        self.resuming.add(i)
        if needed==4 and job and not direct:
            # Продолжение только после успешной записи. Оставляем на 30 с
            # индексы сработавших путей, а не соединения или ключи. Следующий
            # цикл заново проверит очередь, разрешения и подпись поручения.
            paths=self.active_paths[i]
            recent={k:(k,p,paths.get(p["tag"],r)) for k,p,r in fallback}
            self.remember_sources(job,row["lane"],recent)
            self.repair_due.set()

    async def maintain(self):
        while True:
            self.repair_due.clear()
            require(mesh()==self.endpoint)
            async with self.lock:
                self.vault.prune()
                jobs=self.vault.inspect(self.resuming)
                self.resuming.intersection_update(i for i,_,_ in jobs)
            for i,row,members in jobs[:2]:
                self.resuming.discard(i)
                try:
                    timeout=375 if row["lanes"]==6 or (row["lanes"]==3 and len(members)>5) else 165
                    await asyncio.wait_for(self.mend(i,row,members),timeout)
                except FAILURES:
                    async with self.lock:
                        with self.vault.db:
                            self.vault.db.execute("UPDATE orders SET attempts=attempts+1,touched=? WHERE id=?",
                                                  (int(time.time()),i))
            try:await asyncio.wait_for(self.repair_due.wait(),15)
            except asyncio.TimeoutError:pass

    async def commit(self,i,pos,data):
        job=asyncio.create_task(asyncio.to_thread(self.vault.append,i,pos,data))
        try:return await asyncio.shield(job)
        except asyncio.CancelledError:
            await job
            raise

    async def incoming(self,r,w,tag,key,offer):
        async with self.lock:
            require(hmac.compare_digest(key,self.vault.reader_key(tag)))
            state=self.vault.admit(tag,offer)
        await write_json(w,state)
        if state.get("assigned"):return
        for _ in range(128):
            if state["ready"]:return
            req=await read_json(r)
            require(set(req)=={"pos","length"})
            pos,size=req["pos"],req["length"]
            async with self.lock:
                self.vault.pending(tag,offer["id"],pos,size)
                self.vault.charge(size,False)
            data=await asyncio.wait_for(r.readexactly(size),45)
            async with self.lock:
                require(hmac.compare_digest(key,self.vault.reader_key(tag)))
                self.vault.pending(tag,offer["id"],pos,size)
                state=await self.commit(offer["id"],pos,data)
            await write_json(w,state)

    async def serve_parts(self,r,w,tag,request,key,repair):
        scope=None
        listed=None
        for seq in range(16):
            require(set(request)=={"attachment"})
            query=request["attachment"]
            mode=query["mode"]
            current=(mode,query.get("id"),query.get("origin"))
            if seq==1 and listed is not None:
                # После оглавления разрешён только переход к выдаче одного
                # из показанных вложений. Полномочия и бюджет проверяем заново.
                require(not repair and mode=="forward" and "part" in query and query.get("id") in listed)
            elif seq:require(scope==current)
            # Повторно проверяем разрешение даже на уже открытом TLS.
            async with self.lock:
                if repair:
                    base,until=repair
                    require(mode in ("share","probe","refill","poolRoom","poolHold") and time.time()<until)
                    require(hmac.compare_digest(base,bytes.fromhex(self.vault.lease(tag)["inbound"])))
                else:require(hmac.compare_digest(key,self.vault.reader_key(tag)))
                if mode=="refill" and "scope" in query:require(repair)
                if mode in ("poolRoom","poolHold"):
                    require(repair)
                    data=self.vault.pool_request(tag,query)
                else:data=self.vault.read(tag,query)
                self.vault.charge(len(data),True)
            await write_json(w,{"bytes":len(data)})
            w.write(data)
            await asyncio.wait_for(w.drain(),40)
            if seq==0 and mode=="index" and not repair and data!=b"[]":
                listed={item["id"] for item in json.loads(data)}
                request=await read_json(r,50)
                continue
            if mode not in ("forward","share") or "part" not in query or seq==15:
                await asyncio.wait_for(r.read(1),8)
                return
            scope=current
            request=await read_json(r,50)

    async def session(self,r,w):
        # Обычный обмен copy1 поверх TLS 1.3. Для управляющего доступа
        # используется отдельный случайный секрет, ни один ключ чата сюда не попадает.
        local=w.get_extra_info("socket").family==socket.AF_UNIX
        if not local:require(ipaddress.ip_address(w.get_extra_info("peername")[0]) in MESH)
        challenge=secrets.token_hex(32)
        await write_json(w,dict(challenge=challenge))
        msg=await read_json(r)
        mend=msg.get("mend1") is True
        if mend:
            require(not local and set(msg)=={"tag","nonce","proof","until","mend1"})
            require(type(msg["until"]) is int and time.time()<msg["until"]<=time.time()+WEEK+90)
        else:require(set(msg)=={"tag","nonce","proof","copy1"} and msg["copy1"] is True)
        tag=msg["tag"]
        nonce=ident(msg["nonce"])
        control=tag=="publisher"
        require(control or not local)
        async with self.lock:
            if mend:
                who=self.vault.db.execute("SELECT tag FROM leases WHERE peer=? AND until>?",(ident(tag),int(time.time()))).fetchone()
                require(who)
                tag=who[0]
                base=bytes.fromhex(self.vault.lease(tag)["inbound"])
                key=hmac.digest(base,str(msg["until"]).encode(),"sha256")
            else:key=self.secret if control else self.vault.reader_key(tag)
        prefix="mend" if mend else "copy"
        require(hmac.compare_digest(msg["proof"],proof(key,prefix+"-login:"+challenge+self.pin)))
        reply=dict(proof=proof(key,prefix+"-server:"+nonce+challenge+self.pin))
        if not control:reply["parts1"]=True
        if not control and not mend:reply["index1"]=True
        await write_json(w,reply)
        if not control:
            request=await read_json(r,15)
            if not mend and set(request)=={"offer"}:
                return await self.incoming(r,w,tag,key,request["offer"])
            return await self.serve_parts(r,w,tag,request,key,(base,msg["until"]) if mend else None)
        for _ in range(512):
            request=await read_json(r)
            if set(request)=={"block","pos","length"}:
                size=request["length"]
                async with self.lock:self.vault.charge(size,False)
                data=await asyncio.wait_for(r.readexactly(size),30)
                async with self.lock:
                    result=await self.commit(request["block"],request["pos"],data)
            elif set(request)=={"owner","until","peers"}:
                async with self.lock:
                    result=self.vault.authorize(**request)
                    if not request["peers"]:self.preferred.clear()
            elif request=={"routeStats":True}:
                # Только управляющий Unix-сокет. Без идентификаторов и адресов.
                result=dict(probes=self.alternate_probes,switches=self.switches)
            elif set(request)=={"begin"}:
                async with self.lock:
                    row=request["begin"]
                    if self.vault.db.execute("SELECT 1 FROM spares WHERE id=? UNION SELECT 1 FROM promotions WHERE id=? UNION SELECT 1 FROM pool_permits WHERE id=?",
                                             (ident(row["id"]),row["id"],row["id"])).fetchone():
                        result={"managed":True}
                    else:result=self.vault.begin(row)
            elif set(request)=={"keep"}:
                async with self.lock:result=self.vault.sync(request["keep"],reset=False)
            else:raise ValueError()
            await write_json(w,result)

    async def accept(self,r,w):
        if self.clients>=8:
            w.close()
            return
        self.clients+=1
        try:
            await asyncio.wait_for(self.session(r,w),180)
        except (ValueError,TypeError,KeyError,IndexError,OverflowError,RecursionError,sqlite3.Error,
                asyncio.IncompleteReadError,asyncio.TimeoutError,OSError):
            pass
        finally:
            self.clients-=1
            w.close()

    async def run(self):
        self.endpoint=iface,addr=mesh()
        self.outgoing=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.outgoing.minimum_version=self.outgoing.maximum_version=ssl.TLSVersion.TLSv1_3
        self.outgoing.check_hostname=False
        self.outgoing.verify_mode=ssl.CERT_NONE  # Сверяем DER-отпечаток до аутентификации.
        ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version=ctx.maximum_version=ssl.TLSVersion.TLSv1_3
        ctx.load_cert_chain(self.vault.root/"tls.pem",self.vault.root/"tls.key")
        self.vault.prune()
        sock=socket.socket(socket.AF_INET6,socket.SOCK_STREAM)
        sock.setsockopt(socket.IPPROTO_IPV6,socket.IPV6_V6ONLY,1)
        sock.setsockopt(socket.SOL_SOCKET,socket.SO_BINDTODEVICE,iface.encode()+b"\x00")
        sock.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
        sock.bind((addr,PORT))
        sock.setblocking(False)
        path=Path("/run/altnet-keeper/publish")
        # RuntimeDirectory создаёт systemd. На локальном сокете действует та же
        # проверка TLS и секрета владельца, получение копий через него запрещено.
        if path.is_socket():path.unlink()
        local=await asyncio.start_unix_server(self.accept,path,ssl=ctx,ssl_handshake_timeout=6,backlog=4)
        path.chmod(0o666)
        async with local, await asyncio.start_server(self.accept,sock=sock,ssl=ctx,ssl_handshake_timeout=6,backlog=16):
            await asyncio.gather(self.maintain(),self.monitor(),self.replenish())


def main():
    os.umask(0o077)
    parser=argparse.ArgumentParser()
    parser.add_argument("op",choices=["init","serve","status","export","revoke"])
    parser.add_argument("--quota",type=int,default=1024)
    parser.add_argument("--budget",type=int,default=4096)
    args=parser.parse_args()
    require(os.getuid()!=0 and HOME.resolve()==HOME and HOME.stat().st_uid==os.getuid() and not HOME.stat().st_mode&0o077)
    if args.op=="init":
        init(HOME)
        return
    if args.op=="export":
        # Вывод разрешён только в приватный файл, созданный средством установки.
        info=os.fstat(1)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and not info.st_mode&0o077 and info.st_size==0)
        print(json.dumps(dict(address=mesh()[1],pin=fingerprint(HOME),token=(HOME/"publisher").read_bytes().hex())))
        return
    import fcntl
    with (HOME/"instance").open("a") as lock:
        if args.op!="status":fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        vault=Vault(HOME,args.quota,args.budget)
        if args.op=="serve":asyncio.run(Server(vault).run())
        elif args.op=="status":print(json.dumps(vault.usage()))
        elif args.op=="revoke":
            # Только при остановленном сервере. Прежняя привязка становится недействительной.
            vault.sync([])
            secret_file(HOME/"next.token",secrets.token_bytes(32))
            os.replace(HOME/"next.token",HOME/"publisher")


if __name__=="__main__":main()
