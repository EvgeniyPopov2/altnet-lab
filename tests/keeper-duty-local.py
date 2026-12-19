"""Только на пустом тестовом стенде, от имени отдельного пользователя службы."""
import asyncio
import hashlib
import hmac
import json
import os
from pathlib import Path
import pwd
import secrets
import sqlite3
import ssl
import sys
import time

sys.path.insert(0,"/usr/local/lib/altnet-keeper")
import keeper_service as ks


async def authorize(request):
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version=ctx.maximum_version=ssl.TLSVersion.TLSv1_3
    ctx.check_hostname=False
    ctx.verify_mode=ssl.CERT_NONE
    r,w=await asyncio.open_unix_connection("/run/altnet-keeper/publish",ssl=ctx,server_hostname="")
    try:
        pin=ks.fingerprint(ks.HOME)
        assert hashlib.sha256(w.get_extra_info("ssl_object").getpeercert(True)).hexdigest()==pin
        challenge=ks.ident((await ks.read_json(r))["challenge"])
        nonce=secrets.token_hex(32)
        secret=(ks.HOME/"publisher").read_bytes()
        await ks.write_json(w,dict(copy1=True,tag="publisher",nonce=nonce,
                             proof=ks.proof(secret,"copy-login:"+challenge+pin)))
        assert hmac.compare_digest((await ks.read_json(r))["proof"],ks.proof(secret,"copy-server:"+nonce+challenge+pin))
        await ks.write_json(w,request)
        response=await ks.read_json(r)
        return response if "routeStats" in request else response["peers"]
    finally:w.close()


def command(db,msg):
    op=msg["op"]
    if op=="stats":return asyncio.run(authorize({"routeStats":True}))
    if op in ("hello","enroll"):
        for t in ("objects","blocks","orders","spares","grants","leases","pool_permits","pool_choices","pool_holds"):
            assert db.execute("SELECT COUNT(*) FROM "+t).fetchone()==(0,)
        if op=="hello":
            assert hashlib.sha256(Path(ks.__file__).read_bytes()).hexdigest()==msg["sha"]
            return dict(ip=ks.mesh()[1],pin=ks.fingerprint(ks.HOME))
        req=msg["request"]
        n=(10 if msg.get("refill") else 9) if msg.get("six") else 4
        assert len(req["peers"])==n
        for p in req["peers"]:
            routes=p["routes"]
            if len(routes)==2:
                assert n==9 and routes[0]==routes[1][:2]+[17908]
            if routes:assert routes[-1][2]==ks.PORT
        return asyncio.run(authorize(req))==n
    if op=="cleanup":
        # Отзываем только разрешения данного сеанса на изначально пустой службе.
        if db.execute("SELECT count(*) FROM leases").fetchone()==(0,):return True
        assert db.execute("SELECT DISTINCT actor FROM leases").fetchall()==[(ks.ident(msg["owner"]),)]
        return asyncio.run(authorize(dict(owner=msg["owner"],until=int(time.time())+600,peers=[])))==0
    if op=="pool":
        i=ks.ident(msg["id"])
        def count(table):return db.execute("SELECT COUNT(*) FROM "+table+" WHERE id=?",(i,)).fetchone()[0]
        return dict(permit=count("pool_permits"),blocks=count("blocks"),reserved=count("spares"),
                    joined=db.execute("SELECT active FROM refills WHERE id=?",(i,)).fetchone()==(1,),
                    chosen=db.execute("SELECT confirmed FROM pool_choices WHERE id=?",(i,)).fetchone()==(1,),
                    sent=db.execute("SELECT tx FROM meter").fetchone()[0])
    assert op in ("status","lose","standby","sample")
    if op=="sample":
        i=ks.ident(msg["id"])
        row=db.execute("SELECT history FROM observations WHERE id=?",(i,)).fetchone()
        return dict(observed=json.loads(row[0])[-1][1] if row else None,
                    blocks=db.execute("SELECT COUNT(*) FROM blocks WHERE id=?",(i,)).fetchone()[0],
                    preventive=bool(db.execute("SELECT 1 FROM preventive WHERE id=?",(i,)).fetchone()))
    if op=="standby":
        assert db.execute("SELECT id FROM spares").fetchall()==[(ks.ident(msg["id"]),)]
        assert db.execute("SELECT count(*) FROM blocks").fetchone()==(0,)
        item=db.execute("SELECT active FROM refills WHERE id=?",(msg["id"],)).fetchone()
        return dict(rx=db.execute("SELECT rx FROM meter").fetchone()[0],waiting=True,
                    refill=item[0] if item else None)
    rows=db.execute("SELECT id,meta,pos,ready FROM objects").fetchall()
    if not rows:
        assert op=="status"
        state=db.execute("SELECT suspect FROM spares WHERE id=?",(ks.ident(msg["id"]),)).fetchone()
        return dict(ready=False,blocks=0,suspect=state[0] if state else None)
    [(i,packed,pos,ready)]=rows
    meta=json.loads(packed)
    lanes=6 if msg.get("six") else 3
    assert ks.ident(msg["id"])==i and meta["lane"]==msg["lane"] and meta["lanes"]==lanes
    width=ks.UNIT//(4 if lanes==6 else 2)
    blocks=db.execute("SELECT count(*) FROM blocks WHERE id=?",(i,)).fetchone()[0]
    rx,tx=db.execute("SELECT rx,tx FROM meter WHERE id=1").fetchone()
    if not ready or blocks*width!=meta["size"]:
        assert op=="status"
        return dict(ready=False,blocks=blocks,repairing=True)
    h=hashlib.sha256(meta["header"].encode())
    for n,(index,data) in enumerate(db.execute("SELECT pos,data FROM blocks WHERE id=? ORDER BY pos",(i,))):
        assert n==index and len(data)==width
        h.update(data)
    assert h.hexdigest()==meta["digest"] and n+1==pos==blocks
    if op=="lose":
        assert lanes==3 and msg["lane"]==0 and blocks==msg["blocks"]
        assert db.execute("DELETE FROM blocks WHERE id=?",(i,)).rowcount==blocks
    return dict(ready=True,blocks=blocks,rx=rx,tx=tx,bytes=meta["size"],digest=meta["digest"])


if __name__=="__main__":
    assert __debug__ and os.getuid()==pwd.getpwnam("altnet-keeper").pw_uid!=0
    msg=json.load(sys.stdin)
    db=sqlite3.connect("file:/var/lib/altnet-keeper/vault.sqlite?mode="+("rw" if msg["op"]=="lose" else "ro"),uri=True)
    with db:
        if msg["op"]=="lose":db.execute("BEGIN IMMEDIATE")
        value=command(db,msg)
    print(json.dumps(value),flush=True)
