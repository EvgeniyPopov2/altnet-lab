"""Зашифрованные вложения. В сетевой запрос попадает только номер части и случайный идентификатор."""
from contextlib import closing
import hashlib
import subprocess
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import time

CHUNK = 192*1024+16
MAX_PARTS = 16384
LIMIT = MAX_PARTS*CHUNK
TTL = 7*86400
ROOT = Path.home()/".local/share/altnet/attachments-v1"


MIB=1024**2
BATCH=8


def environment(mode):
    # На компьютере с аккумулятором фоновые копии принимаем только от сети.
    if mode==0:return False
    try:
        supply=Path("/sys/class/power_supply")
        for device in supply.iterdir():
            if (device/"type").read_text().strip()=="Battery" and (device/"status").read_text().strip() not in ("Charging","Full"):
                return False
        if mode==2:return True
        status=subprocess.run(["/usr/bin/nmcli","-t","-f","GENERAL.METERED","device","show"],
            env={"LC_ALL":"C"},timeout=2,capture_output=True,check=True)
        values=[line.split(b":",1)[1] for line in status.stdout.splitlines() if line.startswith(b"GENERAL.METERED:")]
        return bool(values) and all(v==b"no" for v in values)
    except (OSError,ValueError,subprocess.SubprocessError):
        return False


def preferences(db):
    return db.execute("SELECT quota,mode,paused FROM policy WHERE singleton=1").fetchone()


def availability(db):
    quota,mode,paused=preferences(db)
    count,used,done=db.execute("SELECT COUNT(*),COALESCE(SUM(size),0),COALESCE(SUM(complete),0) FROM copies").fetchone()
    reserve=128*MIB
    remaining=max(0,min(quota*MIB-used,shutil.disk_usage(ROOT).free-reserve-used+db.execute(
        "SELECT COALESCE(SUM(length(payload)),0) FROM sealed").fetchone()[0]))
    return dict(quota=quota,mode=mode,paused=bool(paused),count=count,used=used,done=done,
                free=remaining if count<32 else 0,enabled=not paused and environment(mode))


def store_settings(db,command):
    if command["action"]!="usage":db.execute("DELETE FROM grants")
    if command["action"]=="settings":
        q,m,p=command["quota"],command["mode"],command["paused"]
        check(type(q) is int and 0<=q<=32768 and type(m) is int and m in (0,1,2) and type(p) is bool)
        db.execute("UPDATE policy SET quota=?,mode=?,paused=? WHERE singleton=1",(q,m,p))
    if command["action"]=="purge":
        db.execute("DELETE FROM copies")
        db.execute("UPDATE policy SET mode=0 WHERE singleton=1")
    return json.dumps(availability(db),separators=(",",":")).encode()


def assign(db,i,peer,helpers,size,header,data=None,automatic=False):
    check(type(helpers) is list and len(helpers)<=2 and len(set(helpers))==len(helpers))
    if not helpers:return
    sha=hashlib.sha256(header.encode())
    if data is not None:sha.update(data)
    else:
        for piece, in db.execute("SELECT payload FROM parts WHERE id=? ORDER BY pos",(i,)):
            sha.update(piece)
    db.execute("INSERT INTO tasks VALUES(?,?,?,?)",(i,ident(helpers[0]),size,sha.hexdigest()))
    for h in helpers:
        check(ident(h)!=peer)
        db.execute("INSERT INTO places VALUES(?,?,?)",(i,h,int(automatic)))


def store_stream(db,command,peer,i,data,now):
    action=command["action"]
    if action=="begin":
        size=command["size"]
        header=command["header"]
        check(type(size) is int and 16<size<=LIMIT and (size-1)%CHUNK>=16)
        check(isinstance(header,str) and re.fullmatch(r"[A-Za-z0-9._-]{64,4096}",header))
        check(shutil.disk_usage(ROOT).free>128*MIB+size+size//50)
        check(db.execute("SELECT COUNT(*) FROM items WHERE peer=? AND outgoing IN (1,2)",(peer,)).fetchone()[0]<16)
        check(db.execute("SELECT COUNT(*) FROM items").fetchone()[0]<256)
        db.execute("INSERT INTO items VALUES(?,?,2,?,?,0)",(i,peer,header,now+3600))
        db.execute("INSERT INTO drafts VALUES(?,?,0)",(i,size))
        return b"ok"
    row=db.execute("""SELECT size,position,header FROM drafts JOIN items USING(id)
        WHERE id=? AND peer=? AND outgoing=2""",(i,peer)).fetchone()
    check(row)
    size,position,header=row
    if action=="commit":
        check(position*CHUNK>=size)
        assign(db,i,peer,command.get("helpers",[]),size,header,automatic=command.get("automatic") is True)
        db.execute("DELETE FROM drafts WHERE id=?",(i,))
        db.execute("UPDATE items SET outgoing=1,expires=? WHERE id=?",(now+TTL,i))
    else:
        check(type(command["part"]) is int and command["part"]==position)
        check(len(data)==min(CHUNK*BATCH,size-position*CHUNK) and len(data)>16)
        for offset in range(0,len(data),CHUNK):
            db.execute("INSERT INTO parts VALUES(?,?,?)",(i,position,data[offset:offset+CHUNK]))
            position+=1
        db.execute("UPDATE drafts SET position=? WHERE id=?",(position,i))
        db.execute("UPDATE items SET expires=? WHERE id=?",(now+3600,i))
    return b"ok"


def check(ok):
    if not ok:
        raise ValueError()


def ident(s):
    check(isinstance(s, str) and re.fullmatch("[0-9a-f]{64}", s))
    return s


def peer_key(issuer, device):
    return hashlib.sha256(("AltNet attachment peer v1:"+ident(issuer)+":"+ident(device)).encode()).hexdigest()


def database(profile, owner):
    check(profile in ("anon", "fast"))
    path = ROOT/(profile+"-"+ident(owner)+".sqlite")
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    check(ROOT.resolve() == ROOT and ROOT.stat().st_uid == os.getuid() and not ROOT.stat().st_mode & 0o077)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        s = os.fstat(fd)
        check(s.st_nlink == 1 and s.st_uid == os.getuid() and not s.st_mode & 0o077 and path.is_file())
    finally:
        os.close(fd)
    db = sqlite3.connect(path, timeout=3)
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA max_page_count=10485760")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS items(
            id TEXT PRIMARY KEY, peer TEXT NOT NULL, outgoing INTEGER NOT NULL,
            header TEXT NOT NULL, expires INTEGER NOT NULL, paused INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS parts(
            id TEXT REFERENCES items(id) ON DELETE CASCADE,
            pos INTEGER NOT NULL, payload BLOB NOT NULL, PRIMARY KEY(id,pos));
        CREATE TABLE IF NOT EXISTS tasks(
            id TEXT PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE, helper TEXT NOT NULL,
            size INTEGER NOT NULL,digest TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS policy(singleton INTEGER PRIMARY KEY,quota INTEGER,mode INTEGER,paused INTEGER);
        INSERT OR IGNORE INTO policy VALUES(1,128,0,0);
        CREATE TABLE IF NOT EXISTS auto_copies(id TEXT PRIMARY KEY REFERENCES copies(id) ON DELETE CASCADE);
        CREATE TABLE IF NOT EXISTS grants(peer TEXT PRIMARY KEY,expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS places(id TEXT REFERENCES tasks(id) ON DELETE CASCADE,
            helper TEXT NOT NULL, automatic INTEGER NOT NULL, PRIMARY KEY(id,helper));
        INSERT OR IGNORE INTO places SELECT id,helper,0 FROM tasks;
        CREATE TABLE IF NOT EXISTS drafts(id TEXT PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,size INTEGER,position INTEGER);
        CREATE TABLE IF NOT EXISTS copies(
            id TEXT PRIMARY KEY, source TEXT NOT NULL,target TEXT NOT NULL,header TEXT NOT NULL,
            expires INTEGER NOT NULL,size INTEGER NOT NULL,digest TEXT NOT NULL,complete INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS sealed(
            id TEXT REFERENCES copies(id) ON DELETE CASCADE,
            pos INTEGER NOT NULL,payload BLOB NOT NULL,PRIMARY KEY(id,pos));
    """)
    return db


def query(db, peer, outgoing, request, remote=False):
    check(isinstance(request, dict))
    now = int(time.time())
    if request == {"list": True} and request["list"] is True:
        rows = db.execute("""SELECT id,header,paused,
            (SELECT COUNT(*) FROM parts WHERE id=items.id) FROM items
            WHERE peer=? AND outgoing=? AND expires>? ORDER BY rowid DESC LIMIT 16""", (peer, outgoing, now))
        def local_fields(i,p,n):
            if remote:return {}
            job=db.execute("SELECT helper,digest FROM tasks WHERE id=?",(i,)).fetchone()
            assigned=db.execute("SELECT helper,automatic FROM places WHERE id=?",(i,)).fetchall() if job else []
            return dict(paused=bool(p),count=n,**(dict(helper=job[0],digest=job[1],helpers=[h for h,_ in assigned],
                automatic=any(flag for _,flag in assigned)) if job else {}))
        return json.dumps([dict(id=i, header=h, **local_fields(i,p,n))
                           for i, h, p, n in rows], separators=(",", ":")).encode()
    check(set(request) == {"id", "part"})
    i, pos = ident(request["id"]), request["part"]
    check(type(pos) is int and 0 <= pos < MAX_PARTS)
    row = db.execute("""SELECT payload FROM parts JOIN items USING(id) WHERE
        id=? AND peer=? AND outgoing=? AND pos=? AND expires>?""", (i, peer, outgoing, pos, now)).fetchone()
    check(row and 16 < len(row[0]) <= CHUNK)
    return row[0]


def offline_request(db, peer, request):
    now = int(time.time())
    mode = request.get("mode")
    if mode=="capacity" and set(request)=={"mode"}:
        if not db.execute("SELECT 1 FROM grants WHERE peer=? AND expires>?",(peer,now)).fetchone():return b"0"
        a=availability(db)
        # Не раскрывать размер диска, заряд и точный остаток.
        tiers=(1,8,32,64,96,128,256,512,1024,1536,2048,3073,4096)
        return str(max((n for n in tiers if a["free"]>=n*MIB),default=0) if a["enabled"] else 0).encode()
    if mode in ("index","forward","proof"):
        _,policy_mode,paused=preferences(db)
        check(not paused)
        # Не продолжать автоматическую раздачу при переходе на платное подключение.
        allow_auto=not db.execute("SELECT 1 FROM auto_copies LIMIT 1").fetchone() or environment(policy_mode)
        if "id" in request and not allow_auto:
            check(not db.execute("SELECT 1 FROM auto_copies WHERE id=?",(ident(request["id"]),)).fetchone())
    if mode=="index" and set(request)=={"mode"}:
        rows=db.execute("""SELECT id,header FROM copies WHERE target=? AND complete=1 AND expires>?
            AND (? OR id NOT IN (SELECT id FROM auto_copies)) ORDER BY rowid DESC LIMIT 32""",(peer,now,allow_auto))
        return json.dumps([dict(id=i,header=h) for i,h in rows],separators=(",",":")).encode()
    if mode == "offers" and set(request) == {"mode"}:
        # Только конкретный доброволец, указанный отправителем. Адресат представлен отпечатком.
        rows = db.execute("""SELECT id,header,peer,expires,size,digest,automatic FROM items JOIN tasks USING(id) JOIN places USING(id)
            WHERE places.helper=? AND outgoing=1 AND expires>? ORDER BY items.rowid DESC LIMIT 16""", (peer,now))
        return json.dumps([dict(id=i,header=h,target=p,until=t,size=s,digest=d,automatic=bool(a))
                           for i,h,p,t,s,d,a in rows],separators=(",",":")).encode()
    if mode == "proof" and set(request) == {"mode","id"}:
        row=db.execute("SELECT digest FROM copies WHERE id=? AND source=? AND complete=1 AND expires>?",
                       (ident(request["id"]),peer,now)).fetchone()
        return (row[0] if row else "-").encode()
    if mode == "forward":
        origin=ident(request["origin"])
        if set(request)=={"mode","origin"}:
            rows=db.execute("""SELECT id,header FROM copies WHERE source=? AND target=? AND complete=1
                            AND expires>? AND (? OR id NOT IN (SELECT id FROM auto_copies))
                            ORDER BY rowid DESC LIMIT 16""",(origin,peer,now,allow_auto))
            return json.dumps([dict(id=i,header=h) for i,h in rows],separators=(",",":")).encode()
        check(set(request)=={"mode","id","origin","part"})
        pos=request["part"]
        check(type(pos) is int and 0<=pos<MAX_PARTS)
        row=db.execute("""SELECT payload FROM sealed JOIN copies USING(id) WHERE source=? AND target=?
                       AND complete=1 AND expires>? AND id=? AND pos=?""",
                       (origin,peer,now,ident(request["id"]),pos)).fetchone()
    else:
        check(mode=="pick" and set(request)=={"mode","id","part"})
        pos=request["part"]
        check(type(pos) is int and 0<=pos<MAX_PARTS)
        row=db.execute("""SELECT payload FROM parts JOIN items USING(id) JOIN places USING(id)
                       WHERE places.helper=? AND outgoing=1 AND expires>? AND id=? AND pos=?""",
                       (peer,now,ident(request["id"]),pos)).fetchone()
    check(row and 16<len(row[0])<=CHUNK)
    return row[0]


def serve(profile, owner, peer, request):
    # Роль определяется аутентифицированным соединением, а не идентификатором в запросе.
    ident(peer)
    check(isinstance(request,dict))
    count=request.get("span",1)
    check(type(count) is int and 1<=count<=BATCH)
    if profile=="fast" and count>1:check(request.get("batch")==1)
    if "batch" in request:
        check("span" in request and request["batch"]==1)
        request={k:v for k,v in request.items() if k!="batch"}
    with closing(database(profile, owner)) as db:
        def get(q):
            return offline_request(db,peer,q) if "mode" in q else query(db,peer,True,q,remote=True)
        if "span" not in request:
            return get(request)
        check(type(request.get("part")) is int)
        q={k:v for k,v in request.items() if k!="span"}
        return b"".join(get(dict(q,part=q["part"]+n)) for n in range(count))


def custody(db, peer, command, data, now):
    action=command["action"]
    if action=="held":
        if command.get("automatic") is True and availability(db)["enabled"]:
            db.execute("DELETE FROM grants WHERE expires<=?",(now,))
            db.execute("INSERT OR REPLACE INTO grants VALUES(?,?)",(peer,now+180))
        rows=db.execute("""SELECT id,size,expires,complete,(SELECT COUNT(*) FROM sealed WHERE id=copies.id)
                       FROM copies WHERE source=? ORDER BY rowid DESC""",(peer,))
        return json.dumps([dict(id=i,size=s,until=t,complete=bool(c),count=n) for i,s,t,c,n in rows]).encode()
    i=ident(command["id"])
    if action=="drop":
        db.execute("DELETE FROM copies WHERE id=? AND source=?",(i,peer))
        return b"ok"
    check(shutil.disk_usage(ROOT).free > 128*1024*1024+len(data))
    quota,mode,paused=preferences(db)
    check(not paused)
    if command.get("automatic") is True:check(environment(mode))
    if action=="keep":
        size,until,header=command["size"],command["until"],command["header"]
        check(type(size) is int and 16<size<=LIMIT and (size-1)%CHUNK>=16)
        check(type(until) is int and now<until<=now+TTL+3600)
        check(isinstance(header,str) and re.fullmatch(r"[A-Za-z0-9._-]{64,4096}",header))
        target,digest=ident(command["target"]),ident(command["digest"])
        check(target!=peer)
        existing=db.execute("SELECT source,target,size,digest,header FROM copies WHERE id=?",(i,)).fetchone()
        if existing:
            check(existing==(peer,target,size,digest,header))
        else:
            check(availability(db)["free"]>=size)
            check(shutil.disk_usage(ROOT).free>128*1024*1024+size)
            db.execute("INSERT INTO copies VALUES(?,?,?,?,?,?,?,0)",(i,peer,target,header,until,size,digest))
            if command.get("automatic") is True:
                db.execute("INSERT INTO auto_copies VALUES(?)",(i,))
        return str(db.execute("SELECT COUNT(*) FROM sealed WHERE id=?",(i,)).fetchone()[0]).encode()
    check(action=="seal")
    pos=command["part"]
    check(type(pos) is int and 0<=pos<MAX_PARTS)
    row=db.execute("""SELECT size,digest,header FROM copies WHERE source=? AND id=? AND complete=0
                   AND COALESCE((SELECT MAX(pos)+1 FROM sealed WHERE id=?),0)=?""",(peer,i,i,pos)).fetchone()
    check(row and len(data)==min(CHUNK,row[0]-pos*CHUNK) and len(data)>16)
    db.execute("INSERT INTO sealed VALUES(?,?,?)",(i,pos,data))
    if pos*CHUNK+len(data)==row[0]:
        proof=hashlib.sha256(row[2].encode())
        for part, in db.execute("SELECT payload FROM sealed WHERE id=? ORDER BY pos",(i,)):
            proof.update(part)
        if proof.hexdigest()!=row[1]:
            db.execute("DELETE FROM copies WHERE id=?",(i,))
            return b"corrupt"
        db.execute("UPDATE copies SET complete=1 WHERE id=?",(i,))
    return b"ok"


def local(command, data):
    peer = peer_key(command["issuer"], command["device"])
    action = command["action"]
    now = int(time.time())
    with closing(database(command["profile"], command["owner"])) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM items WHERE expires<=?", (now,))
        db.execute("DELETE FROM copies WHERE expires<=?",(now,))
        if action in ("usage","settings","purge"):return store_settings(db,command)
        if action in ("seal","append") and len(data)>CHUNK:
            check(len(data)<=CHUNK*BATCH and type(command["part"]) is int)
            for n,pos in enumerate(range(0,len(data),CHUNK)):
                req=dict(command,part=command["part"]+n)
                piece=data[pos:pos+CHUNK]
                result=custody(db,peer,req,piece,now) if action=="seal" else append(db,peer,req,piece)
                if result!=b"ok":return result
            return b"ok"
        if action=="read" and "span" in command:
            span=command["span"]
            check(type(span) is int and 1<=span<=BATCH)
            return b"".join(query(db,peer,False,dict(id=command["id"],part=command["part"]+n)) for n in range(span))
        if action in ("keep","held","drop","seal"):
            return custody(db,peer,command,data,now)
        if action in ("inbox", "outbox", "read"):
            request = {"list": True} if action != "read" else {"id": command["id"], "part": command["part"]}
            return query(db, peer, action == "outbox", request)
        i = ident(command["id"])
        if action in ("begin","stage","commit"):
            check(shutil.disk_usage(ROOT).free>128*MIB+len(data))
            return store_stream(db,command,peer,i,data,now)
        if action == "forget":
            db.execute("DELETE FROM items WHERE peer=? AND id=?", (peer, i))
            return b"ok"
        if action in ("pause", "resume"):
            check(db.execute("UPDATE items SET paused=? WHERE peer=? AND id=? AND outgoing=0",
                             (action == "pause", peer, i)).rowcount == 1)
            return b"ok"
        check(shutil.disk_usage(ROOT).free > 128*1024*1024+len(data))
        if action in ("send", "start"):
            header = command["header"]
            check(isinstance(header, str) and re.fullmatch(r"[A-Za-z0-9._-]{64,4096}", header))
            check(db.execute("SELECT COUNT(*) FROM items WHERE peer=? AND outgoing=?",
                             (peer, action == "send")).fetchone()[0] < 16)
            check(db.execute("SELECT COUNT(*) FROM items").fetchone()[0] < 256)
            db.execute("INSERT INTO items VALUES(?,?,?,?,?,0)", (i, peer, action == "send", header, now+TTL))
            if action == "send":
                check(16 < len(data) <= LIMIT)
                helpers=command.get("helpers",[command["helper"]] if "helper" in command else [])
                assign(db,i,peer,helpers,len(data),header,data,command.get("automatic") is True)
                for pos, index in enumerate(range(0, len(data), CHUNK)):
                    piece = data[index:index+CHUNK]
                    check(len(piece) > 16)
                    db.execute("INSERT INTO parts VALUES(?,?,?)", (i, pos, piece))
            else:
                check(not data)
        else:
            check(action=="append")
            return append(db,peer,command,data)
        return b"ok"


def append(db,peer,command,data):
    i,pos=ident(command["id"]),command["part"]
    check(shutil.disk_usage(ROOT).free>128*MIB+len(data))
    check(type(pos) is int and 0<=pos<MAX_PARTS and 16<len(data)<=CHUNK)
    check(db.execute("""SELECT 1 FROM items WHERE peer=? AND id=? AND outgoing=0 AND paused=0
        AND COALESCE((SELECT MAX(pos)+1 FROM parts WHERE id=?),0)=?""",(peer,i,i,pos)).fetchone())
    db.execute("INSERT INTO parts VALUES(?,?,?)",(i,pos,data))
    return b"ok"


if __name__ == "__main__":
    try:
        os.umask(0o077)
        cmd = json.loads(sys.stdin.buffer.readline(8192))
        value = sys.stdin.buffer.read(65*MIB+1)
        check(len(value)<=65*MIB)
        result = local(cmd, value)
        sys.stdout.buffer.write(result)
    except Exception:
        sys.exit(1)
