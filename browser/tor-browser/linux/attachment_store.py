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
LIMIT = 10*1024*1024+54*16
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
    db.execute("PRAGMA max_page_count=32768")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS items(
            id TEXT PRIMARY KEY, peer TEXT NOT NULL, outgoing INTEGER NOT NULL,
            header TEXT NOT NULL, expires INTEGER NOT NULL, paused INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS parts(
            id TEXT REFERENCES items(id) ON DELETE CASCADE,
            pos INTEGER NOT NULL, payload BLOB NOT NULL, PRIMARY KEY(id,pos));
    """)
    return db


def query(db, peer, outgoing, request, remote=False):
    check(isinstance(request, dict))
    now = int(time.time())
    if request == {"list": True} and request["list"] is True:
        rows = db.execute("""SELECT id,header,paused,
            (SELECT COUNT(*) FROM parts WHERE id=items.id) FROM items
            WHERE peer=? AND outgoing=? AND expires>? ORDER BY rowid DESC LIMIT 16""", (peer, outgoing, now))
        return json.dumps([dict(id=i, header=h, **({} if remote else dict(paused=bool(p), count=n)))
                           for i, h, p, n in rows], separators=(",", ":")).encode()
    check(set(request) == {"id", "part"})
    i, pos = ident(request["id"]), request["part"]
    check(type(pos) is int and 0 <= pos < 54)
    row = db.execute("""SELECT payload FROM parts JOIN items USING(id) WHERE
        id=? AND peer=? AND outgoing=? AND pos=? AND expires>?""", (i, peer, outgoing, pos, now)).fetchone()
    check(row and 16 < len(row[0]) <= CHUNK)
    return row[0]


def serve(profile, owner, peer, request):
    # Отправитель и направление определены аутентифицированным соединением.
    with closing(database(profile, owner)) as db:
        return query(db, ident(peer), True, request, remote=True)


def local(command, data):
    peer = peer_key(command["issuer"], command["device"])
    action = command["action"]
    now = int(time.time())
    with closing(database(command["profile"], command["owner"])) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM items WHERE expires<=?", (now,))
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
                for pos, index in enumerate(range(0, len(data), CHUNK)):
                    piece = data[index:index+CHUNK]
                    check(len(piece) > 16)
                    db.execute("INSERT INTO parts VALUES(?,?,?)", (i, pos, piece))
            else:
                check(not data)
        else:
            pos = command["part"]
            check(action == "append" and type(pos) is int and 0 <= pos < 54 and 16 < len(data) <= CHUNK)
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
