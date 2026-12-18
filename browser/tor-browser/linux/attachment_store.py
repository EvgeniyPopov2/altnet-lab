"""Зашифрованные вложения. В сетевой запрос попадает только номер части и случайный идентификатор."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import time

CHUNK = 192*1024+16
MAX_PARTS = 342
LIMIT = 64*1024*1024+MAX_PARTS*16
TTL = 7*86400
ROOT = Path.home()/".local/share/altnet/attachments-v1"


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
    db.execute("PRAGMA max_page_count=98304")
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
            return dict(paused=bool(p),count=n,**(dict(helper=job[0],digest=job[1]) if job else {}))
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
    if mode == "offers" and set(request) == {"mode"}:
        # Только конкретный доброволец, указанный отправителем. Адресат представлен отпечатком.
        rows = db.execute("""SELECT id,header,peer,expires,size,digest FROM items JOIN tasks USING(id)
            WHERE helper=? AND outgoing=1 AND expires>? ORDER BY items.rowid DESC LIMIT 16""", (peer,now))
        return json.dumps([dict(id=i,header=h,target=p,until=t,size=s,digest=d)
                           for i,h,p,t,s,d in rows],separators=(",",":")).encode()
    if mode == "proof" and set(request) == {"mode","id"}:
        row=db.execute("SELECT digest FROM copies WHERE id=? AND source=? AND complete=1 AND expires>?",
                       (ident(request["id"]),peer,now)).fetchone()
        return (row[0] if row else "-").encode()
    if mode == "forward":
        origin=ident(request["origin"])
        if set(request)=={"mode","origin"}:
            rows=db.execute("""SELECT id,header FROM copies WHERE source=? AND target=? AND complete=1
                            AND expires>? ORDER BY rowid DESC LIMIT 16""",(origin,peer,now))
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
        row=db.execute("""SELECT payload FROM parts JOIN items USING(id) JOIN tasks USING(id)
                       WHERE helper=? AND outgoing=1 AND expires>? AND id=? AND pos=?""",
                       (peer,now,ident(request["id"]),pos)).fetchone()
    check(row and 16<len(row[0])<=CHUNK)
    return row[0]


def serve(profile, owner, peer, request):
    # Роль определяется аутентифицированным соединением, а не идентификатором в запросе.
    ident(peer)
    check(isinstance(request,dict))
    count=request.get("span",1)
    check(type(count) is int and 1<=count<=(8 if profile=="anon" else 1))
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
        rows=db.execute("""SELECT id,size,expires,complete,(SELECT COUNT(*) FROM sealed WHERE id=copies.id)
                       FROM copies WHERE source=? ORDER BY rowid DESC""",(peer,))
        return json.dumps([dict(id=i,size=s,until=t,complete=bool(c),count=n) for i,s,t,c,n in rows]).encode()
    i=ident(command["id"])
    if action=="drop":
        db.execute("DELETE FROM copies WHERE id=? AND source=?",(i,peer))
        return b"ok"
    check(shutil.disk_usage(ROOT).free > 128*1024*1024+len(data))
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
            count,used=db.execute("SELECT COUNT(*),COALESCE(SUM(size),0) FROM copies").fetchone()
            check(count<32 and used+size<=128*1024*1024)
            check(shutil.disk_usage(ROOT).free>128*1024*1024+size)
            db.execute("INSERT INTO copies VALUES(?,?,?,?,?,?,?,0)",(i,peer,target,header,until,size,digest))
        return str(db.execute("SELECT COUNT(*) FROM sealed WHERE id=?",(i,)).fetchone()[0]).encode()
    check(action=="seal")
    pos=command["part"]
    check(type(pos) is int and 0<=pos<MAX_PARTS)
    row=db.execute("""SELECT size,digest,header FROM copies WHERE source=? AND id=? AND complete=0
                   AND (SELECT COUNT(*) FROM sealed WHERE id=?)=?""",(peer,i,i,pos)).fetchone()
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
        if action in ("keep","held","drop","seal"):
            return custody(db,peer,command,data,now)
        if action in ("inbox", "outbox", "read"):
            request = {"list": True} if action != "read" else {"id": command["id"], "part": command["part"]}
            return query(db, peer, action == "outbox", request)
        i = ident(command["id"])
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
                if "helper" in command:
                    helper=ident(command["helper"])
                    check(helper!=peer)
                    sha=hashlib.sha256(header.encode())
                    sha.update(data)
                    db.execute("INSERT INTO tasks VALUES(?,?,?,?)",(i,helper,len(data),sha.hexdigest()))
                for pos, index in enumerate(range(0, len(data), CHUNK)):
                    piece = data[index:index+CHUNK]
                    check(len(piece) > 16)
                    db.execute("INSERT INTO parts VALUES(?,?,?)", (i, pos, piece))
            else:
                check(not data)
        else:
            pos = command["part"]
            check(action == "append" and type(pos) is int and 0 <= pos < MAX_PARTS and 16 < len(data) <= CHUNK)
            check(db.execute("""SELECT 1 FROM items WHERE peer=? AND id=? AND outgoing=0 AND paused=0
                    AND (SELECT COUNT(*) FROM parts WHERE id=?)=?""", (peer, i, i, pos)).fetchone())
            db.execute("INSERT INTO parts VALUES(?,?,?)", (i, pos, data))
        return b"ok"


if __name__ == "__main__":
    try:
        os.umask(0o077)
        cmd = json.loads(sys.stdin.buffer.readline(8192))
        value = sys.stdin.buffer.read(LIMIT+1)
        result = local(cmd, value)
        sys.stdout.buffer.write(result)
    except Exception:
        sys.exit(1)
