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
    check(type(data) is dict and set(data)=={"address","pin","until"})
    check(isinstance(data["address"],str) and type(data["until"]) is int and
          time.time()<data["until"]<=time.time()+store.TTL+90)
    return route(data["address"],data["pin"])+(PORT,)


def remember(sync,p,value):
    if p.get("own") or not getattr(sync,"mail",None):return
    if value is not None:address(value)
    with sync.mail.transaction():
        sync.mail.remove(SLOT,p["dev"])
        if value is not None:sync.mail.put(SLOT,"",p["dev"],value,value["until"])


async def retrieve(copies,p,query):
    sync=copies.sync
    check(not p["own"] and copies.idle())
    eligible=query.get("mode") in ("forward","proof","index","probe","share")
    entry=sync.mail.get(SLOT,p["dev"]) if eligible and getattr(sync,"mail",None) else None
    if entry:
        try:
            chosen=address(entry)
            peer=dict(p,route=chosen,key=scoped(p["key"],chosen[1],p["dev"],sync.self_device))
            check(sync.peers.get(p["dev"]) is p)
            result=await sync.fetch_copy(peer,None,None,attachment=query)
            check(sync.peers.get(p["dev"]) is p and copies.idle())
            if result not in (b"[]",b"-"):return result
        except ERRORS:
            pass
    check(p.get("route") and sync.peers.get(p["dev"]) is p and copies.idle())
    return await sync.fetch_copy(p,None,None,attachment=query)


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


class Publisher:
    def __init__(self,copies):
        self.copies=copies
        self.task=None
        self.due=0
        self.routes={}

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
            if not cfg:
                self.routes={}
                return
            await asyncio.wait_for(self.publish(cfg),150)
        except ERRORS:
            with suppress(*ERRORS):await asyncio.to_thread(report,c.owner,c.sync.self_device,-1)
            self.due=time.monotonic()+30

    async def close(self):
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
        if jobs and not enabled:return
        if jobs:check(c.window.allows(True))
        r,w=await publisher(sync,cfg)
        notices={}
        try:
            await sync.write(w,{"keep":[job["id"] for job,_ in jobs]})
            await sync.read(r)
            calls=0
            for job,readers in jobs:
                check(c.idle() and all(sync.peers.get(p["dev"]) is p for p in readers))
                await sync.write(w,{"begin":job})
                status=await sync.read(r)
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
