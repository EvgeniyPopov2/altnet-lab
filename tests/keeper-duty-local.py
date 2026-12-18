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
        return (await ks.read_json(r))["peers"]
    finally:w.close()


def command(db,msg):
    op=msg["op"]
    if op in ("hello","enroll"):
        for t in ("objects","blocks","orders","spares","grants","leases"):
            assert db.execute("SELECT COUNT(*) FROM "+t).fetchone()==(0,)
        if op=="hello":
            assert hashlib.sha256(Path(ks.__file__).read_bytes()).hexdigest()==msg["sha"]
            return dict(ip=ks.mesh()[1],pin=ks.fingerprint(ks.HOME))
        req=msg["request"]
        assert len(req["peers"])==4 and all(all(dst[2]==ks.PORT for dst in p["routes"]) for p in req["peers"])
        return asyncio.run(authorize(req))==4
    if op=="cleanup":
        # Отзываем только разрешения данного сеанса на изначально пустой службе.
        if db.execute("SELECT count(*) FROM leases").fetchone()==(0,):return True
        assert db.execute("SELECT DISTINCT actor FROM leases").fetchall()==[(ks.ident(msg["owner"]),)]
        return asyncio.run(authorize(dict(owner=msg["owner"],until=int(time.time())+600,peers=[])))==0
    assert op in ("status","lose")
    rows=db.execute("SELECT id,meta,pos,ready FROM objects").fetchall()
    if not rows:
        assert op=="status"
        return dict(ready=False,blocks=0)
    [(i,packed,pos,ready)]=rows
    meta=json.loads(packed)
    assert ks.ident(msg["id"])==i and meta["lane"]==msg["lane"] and meta["lanes"]==3
    blocks=db.execute("SELECT count(*) FROM blocks WHERE id=?",(i,)).fetchone()[0]
    rx,tx=db.execute("SELECT rx,tx FROM meter WHERE id=1").fetchone()
    if not ready or blocks*98312!=meta["size"]:
        assert op=="status"
        return dict(ready=False,blocks=blocks)
    h=hashlib.sha256(meta["header"].encode())
    for n,(index,data) in enumerate(db.execute("SELECT pos,data FROM blocks WHERE id=? ORDER BY pos",(i,))):
        assert n==index and len(data)==98312
        h.update(data)
    assert h.hexdigest()==meta["digest"] and n+1==pos==blocks
    if op=="lose":
        assert msg["lane"]==0 and blocks==msg["blocks"]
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
