"""Зашифрованные вложения. Связанному устройству требуется подписанный допуск на один файл."""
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


def duty(db):
    permanent,cap,month,received,sent=db.execute("SELECT permanent,cap,month,received,sent FROM duty WHERE singleton=1").fetchone()
    current=time.strftime("%Y-%m",time.gmtime())
    if current>month:
        month,received,sent=current,0,0
    return dict(permanent=bool(permanent),background=cap,month=month,incoming=received,outgoing=sent,
                exhausted=bool(cap and received+sent>=cap*MIB))


def charge(db,size,upload):
    # Резервируем объём до приёма или выдачи. Неудачная попытка тоже учитывается.
    check(type(size) is int and 0<size<=BATCH*CHUNK)
    state=duty(db)
    cap=state["background"]*MIB
    check(not cap or state["incoming"]+state["outgoing"]+size<=cap)
    state["outgoing" if upload else "incoming"]+=size
    db.execute("UPDATE duty SET month=?,received=?,sent=? WHERE singleton=1",
               (state["month"],state["incoming"],state["outgoing"]))


def availability(db):
    quota,mode,paused=preferences(db)
    count,used,done=db.execute("SELECT COUNT(*),COALESCE(SUM(size),0),COALESCE(SUM(complete),0) FROM copies").fetchone()
    reserve=128*MIB
    remaining=max(0,min(quota*MIB-used,shutil.disk_usage(ROOT).free-reserve-used+db.execute(
        "SELECT COALESCE(SUM(length(payload)),0) FROM sealed").fetchone()[0]))
    # У старого плана роль 3 — запасная. В схеме 4/6 это полноправный хранитель.
    lanes=[(lane,len(json.loads(record)["plan"]["hashes"])) for lane,record in db.execute("SELECT lane,record FROM tickets")]
    reserve=sum(lane>=count for lane,count in lanes)
    fragments=len(lanes)-reserve
    state=duty(db)
    pending=[r[0] for r in db.execute("""SELECT DISTINCT tickets.source FROM tickets LEFT JOIN copies USING(id)
        WHERE COALESCE(copies.complete,0)=0 ORDER BY tickets.rowid LIMIT 32""")]
    return dict(**state,pending=pending,quota=quota,mode=mode,paused=bool(paused),count=count,used=used,done=done,fragments=fragments,reserve=reserve,
                free=remaining if count<32 else 0,enabled=not paused and not state["exhausted"] and environment(mode))


def store_settings(db,command):
    if command["action"]!="usage":db.execute("DELETE FROM grants")
    if command["action"]=="settings":
        q,m,p=command["quota"],command["mode"],command["paused"]
        check(type(q) is int and 0<=q<=32768 and type(m) is int and m in (0,1,2) and type(p) is bool)
        prior=duty(db)
        cap=command.get("background",prior["background"])
        permanent=command.get("permanent",prior["permanent"] and q>=1024 and bool(m))
        check(type(cap) is int and 0<=cap<=8388608)
        check(type(permanent) is bool and (not permanent or (q>=1024 and m)))
        if not permanent:
            # Отказ от новых замещений не удаляет уже принятые данные.
            db.execute("DELETE FROM tickets WHERE lane>=6 AND id NOT IN (SELECT id FROM copies)")
        db.execute("UPDATE duty SET permanent=?,cap=? WHERE singleton=1",(permanent,cap))
        db.execute("UPDATE policy SET quota=?,mode=?,paused=? WHERE singleton=1",(q,m,p))
    if command["action"]=="purge":
        db.execute("DELETE FROM tickets")
        db.execute("DELETE FROM copies")
        db.execute("UPDATE duty SET permanent=0 WHERE singleton=1")
        db.execute("UPDATE policy SET mode=0 WHERE singleton=1")
    return json.dumps(availability(db),separators=(",",":")).encode()


# Старые планы 2/3 и новые 4/6 работают параллельно, не меняя шифротекст.
# Фиксированный размер позволяет получать и восстанавливать произвольную часть.
WIDTH=CHUNK//2
STRIPE_MIN=8*MIB


# Те же строки P и Q, что в replica_car. Процесс хранилища запускается
# изолированно (-I) и не загружает зависимости сайтов. Умножение в GF(256).
def _double(x):
    return (x<<1) ^ (0x11d if x&128 else 0)


_TABLES=tuple(bytes(fn(x) for x in range(256)) for fn in
              (_double,lambda x:_double(_double(x)),lambda x:_double(_double(_double(x)))))


def width_of(count):
    check(count in (3,6))
    return CHUNK//(4 if count==6 else 2)


def split_block(block,count=3,only=None):
    check(16<len(block)<=CHUNK)
    block=block.ljust(CHUNK,b"\0")
    width=width_of(count)
    pieces=tuple(block[i:i+width] for i in range(0,CHUNK,width))
    if only is not None and only<len(pieces):return pieces[only]
    def parity(weighted):
        value=0
        for n,piece in enumerate(pieces):
            if weighted and n:piece=piece.translate(_TABLES[n-1])
            value^=int.from_bytes(piece,"little")
        return value.to_bytes(width,"little")
    if only is not None:return parity(only==5)
    return pieces+(parity(False),)+((parity(True),) if count==6 else ())


def stripe_size(wire,count=3):
    check(type(wire) is int and STRIPE_MIN<=wire<=LIMIT and (wire-1)%CHUNK>=16)
    return ((wire+CHUNK-1)//CHUNK)*width_of(count)


def assign(db,i,peer,helpers,size,header,data=None,automatic=False,stripe=False,pool_lanes=None):
    check(type(helpers) is list and len(set(helpers))==len(helpers))
    if pool_lanes is not None:
        check(type(pool_lanes) is int and automatic and stripe)
        check((pool_lanes==3 and 6<=len(helpers)<=8) or (pool_lanes==6 and 11<=len(helpers)<=12))
        count=pool_lanes
    else:
        check((automatic and 3<=len(helpers)<=10) if stripe else len(helpers)<=2)
        count=6 if len(helpers)>=6 else 3
    if not helpers:return
    lanes=[hashlib.sha256(header.encode()) for _ in range(count if stripe else 1)]
    if stripe:stripe_size(size,count)
    parts=(data[p:p+CHUNK] for p in range(0,size,CHUNK)) if data is not None else (
        b for b, in db.execute("SELECT payload FROM parts WHERE id=? ORDER BY pos",(i,)))
    for piece in parts:
        for h,b in zip(lanes,split_block(piece,count) if stripe else (piece,)):h.update(b)
    digests=[h.hexdigest() for h in lanes]
    db.execute("INSERT INTO tasks VALUES(?,?,?,?)",(i,ident(helpers[0]),size,digests[0]))
    for h in helpers:
        check(ident(h)!=peer)
        db.execute("INSERT INTO places VALUES(?,?,?)",(i,h,int(automatic)))
    if stripe:
        plan=dict(wire=size,members=helpers,hashes=digests)
        if pool_lanes is not None:plan["pool"]=True
        db.execute("INSERT INTO stripes VALUES(?,?)",(i,json.dumps(plan,separators=(",",":"))))


def layout(db,i):
    row=db.execute("SELECT plan FROM stripes WHERE id=?",(i,)).fetchone()
    return json.loads(row[0]) if row else None


def offer(db,i,h,p,t,s,d,a,peer):
    plan=layout(db,i)
    if plan:
        plan["lane"]=plan["members"].index(peer)
        d=plan["hashes"][plan["lane"]%len(plan["hashes"])]
        s=stripe_size(s,len(plan["hashes"]))
    return dict(id=i,header=h,target=p,until=t,size=s,digest=d,automatic=bool(a),**({"plan":plan} if plan else {}))


def ticket(db,i,peer,command):
    plan=command["plan"]
    check(isinstance(plan,dict) and set(plan)=={"lane","wire","members","hashes"}|({"pool"} if plan.get("pool") is True else set()))
    members=plan["members"]
    hashes=plan["hashes"]
    lane=plan["lane"]
    check(type(members) is list and 3<=len(members)<=12 and len(set(members))==len(members))
    check(type(hashes) is list and type(lane) is int and 0<=lane<len(members))
    check((plan.get("pool") is True)==(len(members)>(10 if len(hashes)==6 else 5)))
    # Приглашение в пул может принять только автономная служба владельца.
    check((len(hashes)==3 and lane<5 and len(members)<=8) or (len(hashes)==6 and lane<10 and len(members)>=6))
    check(all(ident(k) for k in members+hashes) and peer not in members and command["target"] not in members)
    check(command.get("automatic") is True and stripe_size(plan["wire"],len(hashes))==command["size"])
    check(command["digest"]==hashes[lane%len(hashes)])
    return json.dumps(dict(id=i,automatic=True,**{k:command[k] for k in ("size","until","target","header","digest","plan")}),
                      separators=(",",":"),sort_keys=True)


def inspect_tickets(db,peer,now):
    # Не перечитываем гигабайты при каждом опросе. Следим за числом частей
    # и проверяем по одному блоку каждой копии за цикл.
    for i,packed,cursor in db.execute("SELECT id,record,cursor FROM tickets WHERE source=?",(peer,)).fetchall():
        info=json.loads(packed)
        if info["until"]<=now:continue
        row=db.execute("SELECT complete FROM copies WHERE id=?",(i,)).fetchone()
        if not row or not row[0]:continue
        total=info["size"]//width_of(len(info["plan"]["hashes"]))
        pos=cursor%total
        stored=db.execute("SELECT count(*) FROM sealed WHERE id=?",(i,)).fetchone()[0]
        piece=db.execute("SELECT payload,checksum FROM sealed JOIN checksums USING(id,pos) WHERE id=? AND pos=?",(i,pos)).fetchone()
        if not piece or hashlib.sha256(piece[0]).digest()!=piece[1]:
            db.execute("DELETE FROM sealed WHERE id=? AND pos=?",(i,pos))
            stored=0
        if stored!=total:db.execute("UPDATE copies SET complete=0 WHERE id=?",(i,))
        db.execute("UPDATE tickets SET cursor=? WHERE id=?",((pos+1)%total,i))


def next_gap(db,i):
    row=db.execute("""SELECT pos+1 FROM sealed a WHERE id=? AND NOT EXISTS
        (SELECT 1 FROM sealed b WHERE b.id=a.id AND b.pos=a.pos+1) ORDER BY pos LIMIT 1""",(i,)).fetchone()
    if not row or not db.execute("SELECT 1 FROM sealed WHERE id=? AND pos=0",(i,)).fetchone():return 0
    return row[0]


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
        assign(db,i,peer,command.get("helpers",[]),size,header,automatic=command.get("automatic") is True,stripe=command.get("stripe") is True,pool_lanes=command.get("poolLanes"))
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
        CREATE TABLE IF NOT EXISTS duty(singleton INTEGER PRIMARY KEY,permanent INTEGER,cap INTEGER,month TEXT,received INTEGER,sent INTEGER);
        INSERT OR IGNORE INTO duty VALUES(1,0,0,'',0,0);
        CREATE TABLE IF NOT EXISTS keeper_inbox(device TEXT PRIMARY KEY,enabled INTEGER,peers TEXT,changed INTEGER);
        CREATE TABLE IF NOT EXISTS keeper_forecast(device TEXT PRIMARY KEY,copying INTEGER,preventive INTEGER);
        CREATE TABLE IF NOT EXISTS keeper_pool(device TEXT PRIMARY KEY,candidates INTEGER);
        CREATE TABLE IF NOT EXISTS keeper_refills(device TEXT PRIMARY KEY,queued INTEGER,replenished INTEGER);
        CREATE TABLE IF NOT EXISTS keeper_spares(device TEXT PRIMARY KEY,waiting INTEGER,covered INTEGER);
        CREATE TABLE IF NOT EXISTS keeper_report(device TEXT PRIMARY KEY,active INTEGER,ready INTEGER,total INTEGER,until INTEGER);
        CREATE TABLE IF NOT EXISTS keeper_status(device TEXT PRIMARY KEY,ready INTEGER,checked INTEGER);
        CREATE TABLE IF NOT EXISTS auto_copies(id TEXT PRIMARY KEY REFERENCES copies(id) ON DELETE CASCADE);
        CREATE TABLE IF NOT EXISTS stripes(id TEXT PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,plan TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS tickets(id TEXT PRIMARY KEY,source TEXT NOT NULL,record TEXT NOT NULL,
            lane INTEGER NOT NULL,expires INTEGER NOT NULL,cursor INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS declined(id TEXT PRIMARY KEY,expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS checksums(id TEXT,pos INTEGER,checksum BLOB NOT NULL,
            PRIMARY KEY(id,pos),FOREIGN KEY(id,pos) REFERENCES sealed(id,pos) ON DELETE CASCADE);
        CREATE TABLE IF NOT EXISTS grants(peer TEXT PRIMARY KEY,expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS places(id TEXT REFERENCES tasks(id) ON DELETE CASCADE,
            helper TEXT NOT NULL, automatic INTEGER NOT NULL, PRIMARY KEY(id,helper));
        INSERT OR IGNORE INTO places SELECT id,helper,0 FROM tasks;
        CREATE TABLE IF NOT EXISTS drafts(id TEXT PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,size INTEGER,position INTEGER);
        CREATE TABLE IF NOT EXISTS copies(
            id TEXT PRIMARY KEY, source TEXT NOT NULL,target TEXT NOT NULL,header TEXT NOT NULL,
            expires INTEGER NOT NULL,size INTEGER NOT NULL,digest TEXT NOT NULL,complete INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS write_progress(id TEXT PRIMARY KEY REFERENCES copies(id) ON DELETE CASCADE,touched INTEGER NOT NULL);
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
            plan=layout(db,i) if job else None
            if plan:return dict(paused=bool(p),count=n,helper=job[0],digest=job[1],helpers=plan["members"],hashes=plan["hashes"],automatic=True)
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


def indexed(db,i,h):
    row=db.execute("SELECT lane,record FROM tickets WHERE id=?",(i,)).fetchone()
    return dict(id=i,header=h,**({"lane":row[0],"lanes":len(json.loads(row[1])["plan"]["hashes"])} if row else {}))


def checked_piece(db,i,pos,width=None):
    if width is None:
        record=db.execute("SELECT record FROM tickets WHERE id=?",(i,)).fetchone()[0]
        width=width_of(len(json.loads(record)["plan"]["hashes"]))
    row=db.execute("SELECT payload,checksum FROM sealed JOIN checksums USING(id,pos) WHERE id=? AND pos=?",(i,pos)).fetchone()
    check(row and len(row[0])==width and hashlib.sha256(row[0]).digest()==row[1])
    return row[0]


def offline_request(db, peer, request):
    now = int(time.time())
    mode = request.get("mode")
    if mode in ("capacity","stripeCapacity","sixCapacity","reserveCapacity") and set(request)=={"mode"}:
        if not db.execute("SELECT 1 FROM grants WHERE peer=? AND expires>?",(peer,now)).fetchone():return b"0"
        a=availability(db)
        # Не раскрывать размер диска, заряд и точный остаток.
        tiers=(1,8,32,64,96,128,256,512,1024,1536,2048,3073,4096)
        room=max((n for n in tiers if a["free"]>=n*MIB),default=0) if a["enabled"] else 0
        if mode=="reserveCapacity" and room:
            return json.dumps(dict(room=room,permanent=a["permanent"]),separators=(",",":")).encode()
        return str(room).encode()
    if mode in ("index","forward","proof","share","probe"):
        _,policy_mode,paused=preferences(db)
        check(not paused)
        # Не продолжать автоматическую раздачу при переходе на платное подключение.
        allow_auto=not db.execute("SELECT 1 FROM auto_copies LIMIT 1").fetchone() or (not duty(db)["exhausted"] and environment(policy_mode))
        if "id" in request and not allow_auto:
            check(not db.execute("SELECT 1 FROM auto_copies WHERE id=?",(ident(request["id"]),)).fetchone())
    if mode in ("share","probe"):
        check(allow_auto)
        i=ident(request["id"])
        row=db.execute("""SELECT record,lane FROM tickets JOIN copies USING(id) WHERE id=? AND tickets.source=?
            AND complete=1 AND copies.expires>?""",(i,ident(request["origin"]),now)).fetchone()
        if mode=="probe" and not row:
            pending=db.execute("""SELECT record,lane FROM tickets JOIN copies USING(id) WHERE id=? AND tickets.source=?
                AND complete=0 AND copies.expires>? AND EXISTS(SELECT 1 FROM write_progress w WHERE w.id=copies.id AND touched>?)""",(i,request["origin"],now,now-120)).fetchone()
            check(pending and peer in json.loads(pending[0])["plan"]["members"] and set(request)=={"mode","origin","id"})
            return b"working"
        check(row and peer in json.loads(row[0])["plan"]["members"])
        if mode=="probe":
            check(set(request)=={"mode","origin","id"})
            return str(row[1]).encode()
        check(set(request)=={"mode","origin","id","part"} and type(request["part"]) is int and 0<=request["part"]<MAX_PARTS)
        return checked_piece(db,i,request["part"])
    if mode=="index" and set(request)=={"mode"}:
        rows=db.execute("""SELECT id,header FROM copies WHERE target=? AND complete=1 AND expires>?
            AND (? OR id NOT IN (SELECT id FROM auto_copies)) ORDER BY rowid DESC LIMIT 32""",(peer,now,allow_auto))
        return json.dumps([indexed(db,i,h) for i,h in rows],separators=(",",":")).encode()
    if mode == "offers" and set(request) == {"mode"}:
        # Только конкретный доброволец, указанный отправителем. Адресат представлен отпечатком.
        rows = db.execute("""SELECT id,header,peer,expires,size,digest,automatic FROM items JOIN tasks USING(id) JOIN places USING(id)
            WHERE places.helper=? AND outgoing=1 AND expires>? ORDER BY items.rowid DESC LIMIT 16""", (peer,now))
        return json.dumps([offer(db,i,h,p,t,s,d,a,peer)
                           for i,h,p,t,s,d,a in rows],separators=(",",":")).encode()
    if mode == "proof" and set(request) == {"mode","id"}:
        row=db.execute("SELECT digest FROM copies WHERE id=? AND source=? AND complete=1 AND expires>?",
                       (ident(request["id"]),peer,now)).fetchone()
        if not row and allow_auto and duty(db)["permanent"]:
            pending=db.execute("SELECT 1 FROM tickets WHERE id=? AND source=? AND lane>=6 AND expires>?",
                               (request["id"],peer,now)).fetchone()
            if pending:return b"standby"
        return (row[0] if row else "-").encode()
    if mode == "forward":
        origin=ident(request["origin"])
        if set(request)=={"mode","origin"}:
            rows=db.execute("""SELECT id,header FROM copies WHERE source=? AND target=? AND complete=1
                            AND expires>? AND (? OR id NOT IN (SELECT id FROM auto_copies))
                            ORDER BY rowid DESC LIMIT 16""",(origin,peer,now,allow_auto))
            return json.dumps([indexed(db,i,h) for i,h in rows],separators=(",",":")).encode()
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
    if mode=="pick":
        plan=layout(db,request["id"])
        if plan:
            lane=plan["members"].index(peer)
            count=len(plan["hashes"])
            check(lane<count)
            return split_block(row[0],count,lane)
    elif db.execute("SELECT 1 FROM tickets WHERE id=?",(request["id"],)).fetchone():
        return checked_piece(db,request["id"],pos)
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
        if "grant" in request:
            from keeper_service import linked_reader
            check(request.get("mode") in ("forward","linked") and
                  set(request)<={"id","mode","grant","span","part"})
            item=ident(request["id"])
            original,sent=linked_reader(profile,peer,item,request["grant"])
            if request["mode"]=="forward":
                now=int(time.time())
                row=db.execute("""SELECT source,target,header FROM copies WHERE id=? AND complete=1 AND expires>?""",
                               (item,now)).fetchone()
                check(row and row[0 if sent else 1]==original)
                if "part" not in request:
                    check(set(request)=={"mode","id","grant"})
                    _,policy,paused=preferences(db)
                    check(not paused and (not db.execute("SELECT 1 FROM auto_copies WHERE id=?",(item,)).fetchone()
                          or (not duty(db)["exhausted"] and environment(policy))))
                    hint=indexed(db,item,row[2])
                    return json.dumps({k:hint[k] for k in ("lane","lanes") if k in hint}).encode()
                # Resolve the original pair from storage. No delegated listing or repair.
                request={k:v for k,v in request.items() if k!="grant"}
                request["origin"],peer=row[:2]
            else:
                # A contact's private downloads are never an upload source.
                check("part" in request and not sent)
                peer=original
                request={k:v for k,v in request.items() if k not in ("grant","mode")}
        def get(q):
            return offline_request(db,peer,q) if "mode" in q else query(db,peer,True,q,remote=True)
        if "span" not in request:
            data=get(request)
        else:
            check(type(request.get("part")) is int)
            q={k:v for k,v in request.items() if k!="span"}
            data=b"".join(get(dict(q,part=q["part"]+n)) for n in range(count))
        if request.get("mode") in ("forward","share") and "part" in request:
            with db:
                db.execute("BEGIN IMMEDIATE")
                active=db.execute("""SELECT automatic.id FROM copies LEFT JOIN auto_copies automatic USING(id)
                    WHERE copies.id=? AND copies.expires>? AND copies.complete=1""",(request["id"],int(time.time()))).fetchone()
                check(active and not preferences(db)[2])
                if active[0]:charge(db,len(data),True)
        return data


def custody(db, peer, command, data, now):
    action=command["action"]
    if action=="held":
        announce=command.get("automatic") is True and availability(db)["enabled"]
        if announce:
            db.execute("DELETE FROM grants WHERE expires<=?",(now,))
            db.execute("INSERT OR REPLACE INTO grants VALUES(?,?)",(peer,now+180))
            inspect_tickets(db,peer,now)
        rows=db.execute("""SELECT id,size,expires,complete,(SELECT COUNT(*) FROM sealed WHERE id=copies.id)
                       FROM copies WHERE source=? ORDER BY rowid DESC""",(peer,))
        items={i:dict(id=i,size=s,until=t,complete=bool(c),count=n) for i,s,t,c,n in rows}
        for i,lane,packed in db.execute("SELECT id,lane,record FROM tickets WHERE source=?",(peer,)):
            if i in items:items[i].update(lane=lane,lanes=len(json.loads(packed)["plan"]["hashes"]))
        for i,packed,lane in db.execute("SELECT id,record,lane FROM tickets WHERE source=? AND expires>?",(peer,now)):
            if items.get(i,{}).get("complete"):continue
            info=json.loads(packed)
            count=len(info["plan"]["hashes"])
            if not announce and lane<count:continue
            row=items.setdefault(i,dict(id=i,size=info["size"],until=info["until"],complete=False,count=0))
            row.update(lane=lane,lanes=count)
            if announce:row["repair"]=info
        return json.dumps(list(items.values()),separators=(",",":")).encode()
    i=ident(command["id"])
    if action=="drop":
        db.execute("""INSERT OR REPLACE INTO declined SELECT id,expires FROM copies
            WHERE id=? AND source=?""",(i,peer))
        db.execute("INSERT OR REPLACE INTO declined SELECT id,expires FROM tickets WHERE id=? AND source=?",(i,peer))
        db.execute("DELETE FROM tickets WHERE id=? AND source=?",(i,peer))
        db.execute("DELETE FROM copies WHERE id=? AND source=?",(i,peer))
        return b"ok"
    check(shutil.disk_usage(ROOT).free>128*MIB+len(data))
    quota,mode,paused=preferences(db)
    check(not paused)
    if command.get("automatic") is True:check(environment(mode))
    stored=db.execute("SELECT source,record,lane FROM tickets WHERE id=?",(i,)).fetchone()
    if stored:check(stored[0]==peer and command.get("automatic") is True)
    if action=="allow":
        check(command.get("automatic") is True)
        check(db.execute("""SELECT 1 FROM auto_copies JOIN copies USING(id)
            WHERE id=? AND source=? AND complete=0 AND expires>?""",(i,peer,now)).fetchone())
        charge(db,command["size"],False)
        return b"ok"
    if action=="keep":
        size,until,header=command["size"],command["until"],command["header"]
        plan=command.get("plan")
        check(type(size) is int and 16<size<=LIMIT and (plan is not None or (size-1)%CHUNK>=16))
        check(type(until) is int and now<until<=now+TTL+3600)
        check(isinstance(header,str) and re.fullmatch(r"[A-Za-z0-9._-]{64,4096}",header))
        target,digest=ident(command["target"]),ident(command["digest"])
        check(target!=peer)
        if command.get("automatic") is True:check(not db.execute("SELECT 1 FROM declined WHERE id=?",(i,)).fetchone())
        existing=db.execute("SELECT source,target,size,digest,header FROM copies WHERE id=?",(i,)).fetchone()
        if plan is not None:
            packed=ticket(db,i,peer,command)
            if stored:check(stored[1]==packed)
            else:
                check(not existing and db.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]<32)
                db.execute("INSERT INTO tickets(id,source,record,lane,expires) VALUES(?,?,?,?,?)",(i,peer,packed,plan["lane"],until))
            lane=plan["lane"]
            count=len(plan["hashes"])
            if lane<count:check("replacement" not in command)
            else:
                if count==6 and not existing:check(duty(db)["permanent"])
                if "replacement" not in command:
                    check(not existing)
                    return b"standby"
                assigned=lane
                lane=command["replacement"]
                check(stored and type(lane) is int and 0<=lane<count and stored[2] in (lane,assigned))
                db.execute("UPDATE tickets SET lane=? WHERE id=?",(lane,i))
                digest=plan["hashes"][lane]
        else:check(not stored)
        if existing:check(existing==(peer,target,size,digest,header))
        else:
            check(availability(db)["free"]>=size)
            check(shutil.disk_usage(ROOT).free>128*MIB+size)
            db.execute("INSERT INTO copies VALUES(?,?,?,?,?,?,?,0)",(i,peer,target,header,until,size,digest))
            if command.get("automatic") is True:db.execute("INSERT INTO auto_copies VALUES(?)",(i,))
        if plan is not None:return str(next_gap(db,i)).encode()
        return str(db.execute("SELECT COUNT(*) FROM sealed WHERE id=?",(i,)).fetchone()[0]).encode()
    check(action=="seal")
    pos=command["part"]
    check(type(pos) is int and 0<=pos<MAX_PARTS)
    width=width_of(len(json.loads(stored[1])["plan"]["hashes"])) if stored else CHUNK
    row=db.execute("SELECT size,digest,header FROM copies WHERE source=? AND id=? AND complete=0",(peer,i)).fetchone()
    check(row and pos*width<row[0] and 16<len(data)<=BATCH*width)
    check(len(data)%width==0 or pos*width+len(data)==row[0])
    check(pos*width+len(data)<=row[0])
    if not stored:
        check(db.execute("SELECT COALESCE(MAX(pos)+1,0) FROM sealed WHERE id=?",(i,)).fetchone()[0]==pos)
    for off in range(0,len(data),width):
        piece=data[off:off+width]
        check(len(piece)>16)
        n=pos+off//width
        if stored:
            if n>0:check(db.execute("SELECT 1 FROM sealed WHERE id=? AND pos=?",(i,n-1)).fetchone())
            if db.execute("SELECT 1 FROM sealed WHERE id=? AND pos=?",(i,n)).fetchone():
                check(checked_piece(db,i,n,width)==piece)
                continue
        db.execute("INSERT INTO sealed VALUES(?,?,?)",(i,n,piece))
        if stored:
            db.execute("INSERT INTO checksums VALUES(?,?,?)",(i,n,hashlib.sha256(piece).digest()))
            db.execute("INSERT OR REPLACE INTO write_progress VALUES(?,?)",(i,now))
    total=(row[0]+width-1)//width
    if stored and pos*width+len(data)<row[0] and not db.execute("SELECT 1 FROM sealed WHERE id=? AND pos=?",(i,total-1)).fetchone():
        return b"ok"
    if (stored and db.execute("SELECT COUNT(*) FROM sealed WHERE id=?",(i,)).fetchone()[0]==total) or pos*width+len(data)==row[0]:
        proof=hashlib.sha256(row[2].encode())
        for part, in db.execute("SELECT payload FROM sealed WHERE id=? ORDER BY pos",(i,)):
            proof.update(part)
        if proof.hexdigest()!=row[1]:
            db.execute("DELETE FROM copies WHERE id=?",(i,))
            return b"corrupt"
        db.execute("UPDATE copies SET complete=1 WHERE id=?",(i,))
        if stored:return b"done"
    return b"ok"


def local(command, data):
    if "poolLanes" in command:check(command["profile"]=="fast" and command["action"] in ("commit","send"))
    peer = peer_key(command["issuer"], command["device"])
    action = command["action"]
    now = int(time.time())
    with closing(database(command["profile"], command["owner"])) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM items WHERE expires<=?", (now,))
        db.execute("DELETE FROM copies WHERE expires<=?",(now,))
        db.execute("DELETE FROM declined WHERE expires<=?",(now,))
        db.execute("DELETE FROM tickets WHERE expires<=?",(now,))
        if action in ("usage","settings","purge"):
            state=store_settings(db,command)
            if command["profile"]=="fast" and command["issuer"]==command["owner"]:
                info=dict(scope=peer,paired=(Path.home()/".config/altnet-keeper"/(peer+".json")).is_file())
                dev=command["device"]
                if action=="purge":db.execute("DELETE FROM keeper_inbox")
                prior=db.execute("SELECT enabled,peers FROM keeper_inbox WHERE device=?",(dev,)).fetchone()
                enabled=bool(prior and prior[0])
                if action=="settings":
                    enabled=command.get("autonomous",enabled) and duty(db)["permanent"]
                    check(type(enabled) is bool and (not enabled or info["paired"]))
                peers=command.get("delegates")
                if peers is not None or action=="settings":
                    if peers is None:peers=json.loads(prior[1]) if prior else []
                    check(type(peers) is list and len(peers)<=24 and all(ident(k)!=peer for k in peers))
                    if not enabled:peers=[]
                    db.execute("INSERT OR REPLACE INTO keeper_inbox VALUES(?,?,?,?)",(dev,int(enabled),json.dumps(sorted(set(peers))),now))
                info["autonomous"]=enabled
                ahead=db.execute("SELECT copying,preventive FROM keeper_forecast WHERE device=?",(dev,)).fetchone()
                if info["paired"] and ahead:info.update(copying=ahead[0],preventive=ahead[1])
                pool=db.execute("SELECT candidates FROM keeper_pool WHERE device=?",(dev,)).fetchone()
                if info["paired"] and pool:info.update(candidates=pool[0])
                refill=db.execute("SELECT queued,replenished FROM keeper_refills WHERE device=?",(dev,)).fetchone()
                if info["paired"] and refill:info.update(queued=refill[0],replenished=refill[1])
                spare=db.execute("SELECT waiting,covered FROM keeper_spares WHERE device=?",(dev,)).fetchone()
                if info["paired"] and spare:info.update(waiting=spare[0],covered=spare[1])
                stats=db.execute("SELECT active,ready,total,until FROM keeper_report WHERE device=?",(dev,)).fetchone()
                if info["paired"] and stats:info.update(active=stats[0],stored=stats[1],total=stats[2],until=stats[3])
                row=db.execute("SELECT ready,checked FROM keeper_status WHERE device=?",(dev,)).fetchone()
                if info["paired"] and row:info.update(ready=row[0],checked=row[1])
                state=json.dumps(dict(json.loads(state),keeper=info),separators=(",",":")).encode()
            return state
        if action=="append" and len(data)>CHUNK:
            check(len(data)<=CHUNK*BATCH and type(command["part"]) is int)
            for n,pos in enumerate(range(0,len(data),CHUNK)):
                req=dict(command,part=command["part"]+n)
                piece=data[pos:pos+CHUNK]
                result=append(db,peer,req,piece)
                if result!=b"ok":return result
            return b"ok"
        if action=="reread" or (action=="read" and "span" in command):
            span=command["span"]
            check(type(span) is int and 1<=span<=BATCH)
            return b"".join(query(db,peer,action=="reread",dict(id=command["id"],part=command["part"]+n)) for n in range(span))
        if action in ("keep","held","drop","seal","allow"):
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
                assign(db,i,peer,helpers,len(data),header,data,command.get("automatic") is True,command.get("stripe") is True,command.get("poolLanes"))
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
