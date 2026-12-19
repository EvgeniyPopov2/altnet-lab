"""Дополнительная копия для быстрого профиля. Работает только в клиенте."""
import asyncio
from contextlib import closing, suppress
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import sqlite3
import ssl
import stat
import time
import sys

if __name__=="__main__":sys.path.insert(0,str(Path(__file__).resolve().parent))

import attachment_store as store
from contact_sync import b64,check,mac,route,valid_id

PORT=17923
SLOT="keeper1"
FOLDER=Path.home()/".config/altnet-keeper"
LOCAL="/run/altnet-keeper/publish"
ERRORS=(ValueError,TypeError,KeyError,AttributeError,OSError,sqlite3.Error,asyncio.TimeoutError,asyncio.IncompleteReadError)


def config_path(owner,device):
    return FOLDER/(store.peer_key(owner,device)+".json")


def read_private(path):
    with os.fdopen(os.open(path,os.O_NOFOLLOW|os.O_NONBLOCK|os.O_RDONLY),"rb") as f:
        info=os.fstat(f.fileno())
        check(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and info.st_uid==os.getuid()
              and not info.st_mode&0o077 and 0<info.st_size<=1024)
        return json.loads(f.read(1025))


def configuration(owner,device):
    path=config_path(owner,device)
    if not path.exists():return None
    check(path.resolve()==path and FOLDER.stat().st_uid==os.getuid() and not FOLDER.stat().st_mode&0o077)
    cfg=read_private(path)
    check(set(cfg)=={"address","pin","token","local"} and type(cfg["local"]) is bool and valid_id(cfg["token"]))
    route(cfg["address"],cfg["pin"])
    return cfg


def link(path,scope,local):
    check(valid_id(scope))
    cfg=read_private(path)
    check(set(cfg)=={"address","pin","token"} and valid_id(cfg["token"]))
    route(cfg["address"],cfg["pin"])
    FOLDER.mkdir(mode=0o700,parents=True,exist_ok=True)
    check(FOLDER.resolve()==FOLDER and FOLDER.stat().st_uid==os.getuid() and not FOLDER.stat().st_mode&0o077)
    dst=FOLDER/(scope+".json")
    with os.fdopen(os.open(dst,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600),"w") as f:
        json.dump(dict(cfg,local=local),f)
        f.flush()
        os.fsync(f.fileno())


def scoped(key,pin,custodian,reader):
    # Отдельный ключ доступа к copy1 для пары устройств и конкретного
    # сертификата хранилища. На службу не отправляется исходный ключ пары.
    return mac(key,"altnet-keeper-copy-v1:"+pin+":"+custodian+":"+reader)


def address(data):
    check(type(data) is dict and (set(data)=={"address","pin","until"} or (set(data)=={"address","pin","until","inbox"} and data["inbox"] is True)))
    check(isinstance(data["address"],str) and type(data["until"]) is int and
          time.time()<data["until"]<=time.time()+store.TTL+90)
    return route(data["address"],data["pin"])+(PORT,)


def remember(sync,p,value):
    if p.get("own") or not getattr(sync,"mail",None):return
    if value is not None:address(value)
    with sync.mail.transaction():
        sync.mail.remove(SLOT,p["dev"])
        if value is not None:sync.mail.put(SLOT,"",p["dev"],value,value["until"])


def local_capacity(copies,query,data,chosen):
    # Только локальный ответ интерфейсу. Не доверяем меткам собеседника.
    # Одинаковый узел Yggdrasil или сертификат у нескольких профилей
    # нельзя учитывать как разные хранилища. Метки меняются между сеансами.
    if query.get("mode")=="reserveCapacity":
        info=json.loads(data)
    elif query.get("mode") in ("capacity","stripeCapacity","sixCapacity") and "target" in query:
        info=dict(room=int(data),permanent=False)
    else:return data
    if info==0:return b"0"
    check(type(info) is dict and type(info.get("permanent")) is bool and type(info.get("room")) is int)
    address,pin=route(*chosen[:2])
    def marker(kind,value):
        return hmac.digest(copies.keeper.placement_key,(kind+":"+value).encode(),"sha256").hex()
    local=dict(room=info["room"],permanent=info["permanent"],
        autonomous=info.get("autonomous") is True and len(chosen)==3,
        localHost=marker("mesh",address),localPin=marker("tls",pin))
    if local["autonomous"]:
        if info.get("refill") is True:local["refill"]=True
        if info.get("pool") is True:local["pool"]=True
        for name in ("spare3","spare6"):
            if name in info:
                check(type(info[name]) is int and 0<=info[name]<=info["room"])
                local[name]=info[name]
        # Скорость вычисляет только отправитель. Чужие оценки не принимаем.
        if hasattr(copies.keeper,"speed"):
            speed=copies.keeper.speed(chosen)
            if speed:local["localKiB"]=speed
    return json.dumps(local,separators=(",",":")).encode()


async def retrieve(copies,p,query):
    sync=copies.sync
    check(not p["own"] and copies.idle())
    capacity=query.get("mode") in ("capacity","stripeCapacity","sixCapacity","reserveCapacity")
    prepare=query=={"mode":"primeIndex"}
    eligible=capacity or prepare or query.get("mode") in ("forward","proof","index","probe","share")
    entry=sync.mail.get(SLOT,p["dev"]) if eligible and getattr(sync,"mail",None) else None
    if entry and (not capacity or (entry.get("inbox") and "target" in query)):
        try:
            chosen=address(entry)
            peer=dict(p,route=chosen,key=scoped(p["key"],chosen[1],p["dev"],sync.self_device))
            check(sync.peers.get(p["dev"]) is p)
            result=await sync.fetch_copy(peer,None,None,attachment=query,**({"setup_timeout":12} if prepare else {}))
            check(sync.peers.get(p["dev"]) is p and copies.idle())
            if result not in (b"[]",b"-"):return local_capacity(copies,query,result,chosen)
        except ERRORS:
            if prepare:return b"0"
            # При закрытом клиенте альтернативного маршрута нет. Сохраняем
            # исходную причину для корректной обработки тайм-аута и обрыва.
            if not p.get("route"):raise
    if prepare:return b"0"
    check(p.get("route") and sync.peers.get(p["dev"]) is p and copies.idle())
    endpoint=p["route"]
    result=await sync.fetch_copy(p,None,None,attachment={"mode":query["mode"]} if capacity else query)
    check(sync.peers.get(p["dev"]) is p and p.get("route")==endpoint)
    return local_capacity(copies,query,result,endpoint)


def snapshot(owner):
    with closing(store.database("fast",owner)) as db:
        state=store.availability(db)
        if state["paused"] or not state["permanent"] or not state["mode"]:return [],False
        # В синхронизацию включаются только полные автоматические копии.
        rows=[]
        for i,origin,target,header,until,size,digest in db.execute("""SELECT id,source,target,header,expires,size,digest
                FROM copies JOIN auto_copies USING(id) WHERE complete=1 AND expires>?""",(int(time.time()),)):
            row=db.execute("SELECT lane,record FROM tickets WHERE id=?",(i,)).fetchone()
            plan=json.loads(row[1])["plan"] if row else None
            rows.append((dict(id=i,origin=origin,target=target,header=header,until=until,size=size,digest=digest,
                              lane=row[0] if row else 0,lanes=len(plan["hashes"]) if plan else 1),
                         plan["members"] if plan else []))
        return rows,state["enabled"]


def portion(owner,i,pos):
    with closing(store.database("fast",owner)) as db,db:
        db.execute("BEGIN IMMEDIATE")
        quota,mode,paused=store.preferences(db)
        check(quota>=1024 and not paused and store.duty(db)["permanent"] and store.environment(mode))
        check(db.execute("""SELECT 1 FROM copies JOIN auto_copies USING(id)
                         WHERE id=? AND complete=1 AND expires>?""",(i,int(time.time()))).fetchone())
        data=db.execute("SELECT pos,payload FROM sealed WHERE id=? AND pos>=? ORDER BY pos LIMIT 8",(i,pos)).fetchall()
        check(data and all(n==pos+j for j,(n,_) in enumerate(data)))
        payload=b"".join(b for _,b in data)
        store.charge(db,len(payload),True)
        return payload


async def publisher(sync,cfg):
    address,pin=route(cfg["address"],cfg["pin"])
    if cfg["local"]:
        ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.minimum_version=ctx.maximum_version=ssl.TLSVersion.TLSv1_3
        ctx.check_hostname=False
        ctx.verify_mode=ssl.CERT_NONE
        r,w=await asyncio.open_unix_connection(LOCAL,ssl=ctx,server_hostname="",ssl_handshake_timeout=5)
    else:
        r,w=await sync.open_peer((address,pin,PORT))
    try:
        # И на локальном сокете проверяем точное совпадение до первого ответа.
        check(hmac.compare_digest(hashlib.sha256(w.get_extra_info("ssl_object").getpeercert(True)).hexdigest(),pin))
        challenge=(await sync.read(r))["challenge"]
        check(valid_id(challenge))
        key=bytes.fromhex(cfg["token"])
        nonce=secrets.token_hex(32)
        await sync.write(w,dict(copy1=True,nonce=nonce,tag="publisher",proof=b64(mac(key,"copy-login:"+challenge+pin))))
        check(hmac.compare_digest((await sync.read(r))["proof"],b64(mac(key,"copy-server:"+nonce+challenge+pin))))
        return r,w
    except BaseException:
        w.close()
        raise


def report(owner,device,ready):
    with closing(store.database("fast",owner)) as db,db:
        db.execute("INSERT OR REPLACE INTO keeper_status VALUES(?,?,?)",(device,ready,int(time.time())))


def repair_base(key,source,destination):
    return mac(key,"altnet-keeper-repair-v1:"+source+":"+destination)


async def repair_request(sync,hello,challenge,r,w):
    # Отдельная область полномочий. Этот вход не участвует в обмене
    # сообщениями, изменении адресов, встречах или запросах личных файлов.
    check(set(hello)=={"mend1","tag","until","nonce","proof"} and valid_id(hello["tag"]) and valid_id(hello["nonce"]))
    check(type(hello["until"]) is int and time.time()<hello["until"]<=time.time()+store.TTL+90)
    p=next((v for v in sync.peers.values() if not v["own"] and store.peer_key(v["id"],v["dev"])==hello["tag"]),None)
    check(p and sync.copies)
    key=mac(repair_base(p["key"],p["dev"],sync.self_device),str(hello["until"]))
    check(hmac.compare_digest(b64(mac(key,"mend-login:"+challenge+sync.local_pin)),hello["proof"]))
    await sync.write(w,{"proof":b64(mac(key,"mend-server:"+hello["nonce"]+challenge+sync.local_pin))})
    request=await sync.read(r)
    check(set(request)=={"attachment"} and request["attachment"]["mode"] in ("share","probe"))
    check(sync.peers.get(p["dev"]) is p and time.time()<hello["until"])
    await sync.copies.send(p,request,w)
    await asyncio.wait_for(r.read(1),8)


def delegated(owner,device):
    with closing(store.database("fast",owner)) as db:
        cfg=db.execute("SELECT peers,changed FROM keeper_inbox WHERE device=? AND enabled=1",(device,)).fetchone()
        quota,mode,paused=store.preferences(db)
        if not cfg or paused or not mode or quota<1024 or not store.duty(db)["permanent"]:return [],0
        # Срок нельзя продлевать без свежего решения интерфейса о доверии.
        deadline=cfg[1]//3600*3600+store.TTL
        return (json.loads(cfg[0]),deadline) if deadline>time.time()+30 else ([],0)


def inbox_request(c,cfg,allowed,deadline):
    sync=c.sync
    owner=store.peer_key(c.owner,sync.self_device)
    records=[]
    notices={}
    for p in sync.peers.values():
        peer=store.peer_key(p["id"],p["dev"])
        if p["own"] or peer not in allowed:continue
        routes=[]
        if getattr(sync,"mail",None):
            dst=sync.mail.get(SLOT,p["dev"])
            if dst and dst.get("inbox") is True:routes.append(address(dst))
        if p.get("route"):routes.append(route(*p["route"])+(17908,))
        key=scoped(p["key"],cfg["pin"],sync.self_device,p["dev"])
        records.append(dict(peer=peer,tag=b64(mac(key,"peer:"+p["dev"])),key=key.hex(),
            inbound=repair_base(p["key"],p["dev"],sync.self_device).hex(),caller=owner,
            outbound=mac(repair_base(p["key"],sync.self_device,p["dev"]),str(deadline)).hex(),routes=routes))
        notices[p["dev"]]=dict(address=cfg["address"],pin=cfg["pin"],until=deadline,inbox=True)
    return dict(owner=owner,until=deadline or int(time.time())+600,peers=records),notices


def incoming_report(owner,device,stats,until):
    check(all(type(stats[k]) is int and 0<=stats[k]<=32 for k in ("peers","ready","total")))
    with closing(store.database("fast",owner)) as db,db:
        waiting,covered=stats.get("waiting",0),stats.get("covered",0)
        check(all(type(count) is int and 0<=count<=32 for count in (waiting,covered)))
        copying,preventive=stats.get("copying",0),stats.get("preventive",0)
        check(all(type(count) is int and 0<=count<=32 for count in (copying,preventive)))
        check(preventive<=covered and copying+preventive<=stats["total"])
        queued,replenished=stats.get("queued",0),stats.get("replenished",0)
        check(all(type(count) is int and 0<=count<=32 for count in (queued,replenished)))
        check(queued+replenished<=waiting)
        candidates=stats.get("candidates",0)
        check(type(candidates) is int and 0<=candidates<=64)
        db.execute("INSERT OR REPLACE INTO keeper_pool VALUES(?,?)",(device,candidates))
        db.execute("INSERT OR REPLACE INTO keeper_refills VALUES(?,?,?)",(device,queued,replenished))
        db.execute("INSERT OR REPLACE INTO keeper_forecast VALUES(?,?,?)",(device,copying,preventive))
        db.execute("INSERT OR REPLACE INTO keeper_spares VALUES(?,?,?)",(device,waiting,covered))
        db.execute("INSERT OR REPLACE INTO keeper_report VALUES(?,?,?,?,?)",
                   (device,stats["peers"],stats["ready"],stats["total"],until))


def scheduled(owner,permitted):
    with closing(store.database("fast",owner)) as db:
        jobs=[]
        for i,h,t,until,size,d,peer in db.execute("""SELECT id,header,peer,expires,size,digest,places.helper
            FROM items JOIN tasks USING(id) JOIN places USING(id)
            WHERE outgoing=1 AND automatic=1 AND paused=0 AND expires>? ORDER BY items.rowid DESC""",(int(time.time()),)):
            if peer not in permitted:continue
            job=store.offer(db,i,h,t,until,size,d,1,peer)
            job.setdefault("plan",None)
            jobs.append((peer,job))
            if len(jobs)>=256:break
        # До начала больших передач отдать небольшие резервные поручения.
        return sorted(jobs,key=lambda entry:0 if is_reserve(entry[1]) else 1)


def is_reserve(job):
    return bool(job["plan"] and job["plan"]["lane"]>=len(job["plan"]["hashes"]))


def read_outgoing(owner,peer,job,pos,span):
    with closing(store.database("fast",owner)) as db:
        db.execute("BEGIN")
        i=job["id"]
        check(db.execute("""SELECT 1 FROM items JOIN places USING(id)
            WHERE id=? AND helper=? AND automatic=1 AND outgoing=1 AND paused=0 AND expires>?""",
            (i,peer,int(time.time()))).fetchone())
        return b"".join(store.offline_request(db,peer,dict(mode="pick",id=i,part=j)) for j in range(pos,pos+span))


async def push(c,p,dst,job):
    sync=c.sync
    chosen=address(dst)
    key=scoped(p["key"],chosen[1],p["dev"],sync.self_device)
    def allowed():
        check(c.idle() and c.window.allows(True) and sync.peers.get(p["dev"]) is p)
        check(sync.mail.get(SLOT,p["dev"])==dst and time.time()<dst["until"])
    allowed()
    await c.window.require_budget(upload=True)
    r,w=await sync.open_peer(chosen)
    try:
        challenge=(await sync.read(r))["challenge"]
        check(valid_id(challenge))
        nonce=secrets.token_hex(32)
        await sync.write(w,dict(copy1=True,nonce=nonce,tag=b64(mac(key,"peer:"+sync.self_device)),
            proof=b64(mac(key,"copy-login:"+challenge+chosen[1]))))
        check(hmac.compare_digest((await sync.read(r))["proof"],b64(mac(key,"copy-server:"+nonce+challenge+chosen[1]))))
        allowed()
        await sync.write(w,dict(offer=job))
        state=await sync.read(r)
        if is_reserve(job):
            check(state=={"assigned":True})
            return True
        count=len(job["plan"]["hashes"]) if job["plan"] else 1
        width=store.CHUNK if count==1 else store.width_of(count)
        total=(job["size"]+width-1)//width
        for _ in range(128):
            if state["ready"]:return True
            pos=state["pos"]
            check(type(pos) is int and 0<=pos<total<=store.MAX_PARTS)
            span=min(8,total-pos)
            allowed()
            payload=await asyncio.to_thread(read_outgoing,c.owner,store.peer_key(p["id"],p["dev"]),job,pos,span)
            for off in range(0,len(payload),store.CHUNK):
                n=min(store.CHUNK,len(payload)-off)
                await c.window.resources.pace(n,True)
                await c.window.debit(n,True)
            allowed()
            started=time.monotonic()
            await sync.write(w,dict(pos=pos,length=len(payload)))
            w.write(payload)
            await asyncio.wait_for(w.drain(),40)
            c.outgoingBytes+=len(payload)
            state=await sync.read(r,timeout=45)
            check(type(state["pos"]) is int and pos<state["pos"]<=total)
            allowed()
            if state["pos"]==pos+span and len(payload)>=65536:
                c.keeper.measure(chosen,len(payload),time.monotonic()-started)
        return state["ready"]
    finally:w.close()


class Publisher:
    def __init__(self,copies):
        self.copies=copies
        self.placement_key=secrets.token_bytes(32)
        self.task=None
        self.due=0
        self.sent={}
        self.routes={}
        self.rates={}

    def speed(self,chosen):
        row=self.rates.get(chosen)
        if row and 0<=time.monotonic()-row[0]<900:return row[1]

    def measure(self,chosen,size,elapsed):
        # Только подтверждённая порция. Время подготовки на диске и ожидание
        # локального ограничителя трафика к скорости канала не относятся.
        current=min(1048576,max(1,round(size/1024/max(.001,elapsed))))
        old=self.speed(chosen)
        self.rates.pop(chosen,None)
        self.rates[chosen]=(time.monotonic(),round((3*old+current)/4) if old else current)
        if len(self.rates)>64:self.rates.pop(next(iter(self.rates)))

    def notice(self,peer):
        value=self.routes.get(peer["dev"])
        return {SLOT:value} if value and value["until"]>time.time() else {}

    def tick(self):
        if self.task and not self.task.done():return
        if not self.copies.idle() or time.monotonic()<self.due:return
        self.due=time.monotonic()+15
        self.task=asyncio.create_task(self.update())

    async def update(self):
        c=self.copies
        try:
            cfg=configuration(c.owner,c.sync.self_device)
            if not cfg:self.routes={}
            else:await asyncio.wait_for(self.publish(cfg),150)
        except ERRORS:
            with suppress(*ERRORS):await asyncio.to_thread(report,c.owner,c.sync.self_device,-1)
            self.due=time.monotonic()+30
        if c.idle():
            with suppress(*ERRORS):await self.deliver()

    async def deliver(self):
        c=self.copies
        sync=c.sync
        if not getattr(sync,"mail",None) or not c.window.allows(True):return
        peers={}
        for p in sync.peers.values():
            if p["own"]:continue
            dst=sync.mail.get(SLOT,p["dev"])
            if dst and dst.get("inbox") is True:peers[store.peer_key(p["id"],p["dev"])]=(p,dst)
        if not peers:return
        jobs=await asyncio.to_thread(scheduled,c.owner,peers)
        now=time.monotonic()
        self.sent={k:v for k,v in self.sent.items() if v>now}
        for peer,job in jobs:
            p,dst=peers[peer]
            token=(peer,job["id"],dst["pin"])
            if token in self.sent:continue
            self.sent[token]=now+60
            before=c.outgoingBytes
            try:
                if await asyncio.wait_for(push(c,p,dst,job),120):
                    self.sent[token]=now+900
                else:self.sent.pop(token,None)
                self.due=time.monotonic()+1
                break
            except ERRORS:
                if c.outgoingBytes>before:self.sent.pop(token,None)
                self.due=time.monotonic()+5
                break

    async def close(self):
        self.rates.clear()
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task,return_exceptions=True)

    def plan(self,rows,cfg):
        sync=self.copies.sync
        known={store.peer_key(p["id"],p["dev"]):p for p in sync.peers.values() if not p["own"]}
        for item,members in rows:
            if item["target"] not in known or item["origin"] not in known:continue
            acl=[]
            readers=[]
            for tag,role in [(item["target"],"read"),(item["origin"],"proof")]+[(m,"repair") for m in members]:
                p=known.get(tag)
                if not p:continue
                key=scoped(p["key"],cfg["pin"],sync.self_device,p["dev"])
                acl.append(dict(role=role,key=key.hex(),tag=b64(mac(key,"peer:"+p["dev"]))))
                readers.append(p)
            yield dict(item,access=acl),readers

    async def publish(self,cfg):
        c=self.copies
        sync=c.sync
        rows,enabled=await asyncio.to_thread(snapshot,c.owner)
        jobs=list(self.plan(rows,cfg))
        check(c.idle())
        # При неопределённом тарифе сохраняем прежние поручения, новые байты
        # не отправляем. Отзыв остаётся возможным через управляющий запрос.
        allowed,deadline=await asyncio.to_thread(delegated,c.owner,sync.self_device)
        if (jobs or allowed) and not c.window.allows(True):return
        request,notices=inbox_request(c,cfg,allowed,deadline)
        r,w=await publisher(sync,cfg)
        try:
            await sync.write(w,request)
            stats=await sync.read(r)
            await asyncio.to_thread(incoming_report,c.owner,sync.self_device,stats,deadline)
            if jobs and not enabled:
                self.routes=notices
                return
            await sync.write(w,{"keep":[job["id"] for job,_ in jobs]})
            await sync.read(r)
            calls=0
            for job,readers in jobs:
                check(c.idle() and all(sync.peers.get(p["dev"]) is p for p in readers))
                await sync.write(w,{"begin":job})
                status=await sync.read(r)
                if status.get("managed") is True:continue
                while not status["ready"]:
                    if calls>=400:
                        self.due=0
                        return
                    pos=status["pos"]
                    check(type(pos) is int and 0<=pos<store.MAX_PARTS)
                    check(c.idle() and c.window.allows(True) and all(sync.peers.get(p["dev"]) is p for p in readers))
                    data=await asyncio.to_thread(portion,c.owner,job["id"],pos)
                    for off in range(0,len(data),store.CHUNK):
                        size=min(store.CHUNK,len(data)-off)
                        await c.window.resources.pace(size,True)
                        await c.window.debit(size,True)
                    check(c.idle() and c.window.allows(True))
                    await sync.write(w,dict(block=job["id"],pos=pos,length=len(data)))
                    w.write(data)
                    await asyncio.wait_for(w.drain(),15)
                    c.outgoingBytes+=len(data)
                    status=await sync.read(r)
                    check(status["pos"]>pos)
                    calls+=1
                for peer in readers:
                    dev=peer["dev"]
                    if notices.get(dev,{}).get("inbox"):continue
                    notices[dev]=dict(address=cfg["address"],pin=cfg["pin"],
                                      until=max(job["until"],notices.get(dev,{}).get("until",0)))
            if self.routes!=notices:
                for dev in set(self.routes)|set(notices):
                    if dev in sync.peers:sync.peers[dev]["next"]=0
                sync.copy_wake.set()
            self.routes=notices
            await asyncio.to_thread(report,c.owner,sync.self_device,len(jobs))
        finally:w.close()


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description="Связать быстрый профиль с автономным хранителем")
    parser.add_argument("scope",help="Код из раздела «Помощь друзьям»")
    parser.add_argument("file",type=Path,help="Личный файл привязки с правами 0600")
    parser.add_argument("--local",action="store_true",help="Служба на этом же ПК")
    options=parser.parse_args()
    link(options.file,options.scope,options.local)
    print("Привязка сохранена. Включите дежурство в быстром профиле.")
