"""Автономная выдача заранее порученных шифротекстов. Без импорта клиента."""
import argparse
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
HOME = Path("/var/lib/altnet-keeper")


def require(ok):
    if not ok:
        raise ValueError("Недопустимый запрос к хранилищу")


def ident(value):
    require(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}",value))
    return value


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
    require(type(acl) is list and 1<=len(acl)<=9)
    roles=set()
    for entry in acl:
        require(set(entry)=={"tag","key","role"} and entry["role"] in ("read","proof","repair"))
        ident(entry["key"])
        require(isinstance(entry["tag"],str) and re.fullmatch("[a-zA-Z0-9_-]{43}",entry["tag"]))
        require(entry["tag"] not in roles)
        roles.add(entry["tag"])
    require(sum(a["role"]=="read" for a in acl)==1)
    return width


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
          CREATE TABLE IF NOT EXISTS meter(id INTEGER PRIMARY KEY,month TEXT,rx INTEGER,tx INTEGER);
          INSERT OR IGNORE INTO meter VALUES(1,'',0,0);
        """)

    def usage(self):
        month=time.strftime("%Y-%m",time.gmtime())
        old,rx,tx=self.db.execute("SELECT month,rx,tx FROM meter WHERE id=1").fetchone()
        if month>old:old,rx,tx=month,0,0
        used,count,ready=self.db.execute("SELECT coalesce(sum(size),0),count(*),coalesce(sum(ready),0) FROM objects").fetchone()
        return dict(month=old,received=rx,sent=tx,used=used,items=count,ready=ready,capacity=self.quota,budget=self.budget)

    def charge(self,size,outgoing):
        state=self.usage()
        require(type(size) is int and 0<size<=8*UNIT)
        require(state["received"]+state["sent"]+size<=self.budget)
        state["sent" if outgoing else "received"]+=size
        with self.db:self.db.execute("UPDATE meter SET month=?,rx=?,tx=? WHERE id=1",
            (state["month"],state["received"],state["sent"]))

    def prune(self):
        with self.db:self.db.execute("DELETE FROM objects WHERE until<=?",(int(time.time()),))

    def sync(self,ids):
        require(type(ids) is list and len(ids)<=32)
        keep={ident(i) for i in ids}
        with self.db:
            for i, in self.db.execute("SELECT id FROM objects").fetchall():
                if i not in keep:self.db.execute("DELETE FROM objects WHERE id=?",(i,))
        return self.usage()

    def begin(self,row):
        width=validate(row)
        meta=json.dumps({k:v for k,v in row.items() if k!="access"},sort_keys=True)
        i=row["id"]
        with self.db:
            old=self.db.execute("SELECT meta,pos,ready FROM objects WHERE id=?",(i,)).fetchone()
            if old:
                require(old[0]==meta)
            else:
                status=self.usage()
                require(status["items"]<32 and status["used"]+row["size"]<=self.quota)
                require(shutil.disk_usage(self.root).free>=row["size"]+128*MONTH)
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
                self.db.execute("INSERT INTO blocks VALUES(?,?,?,?)",(i,pos,block,hashlib.sha256(block).digest()))
                pos+=1
            if final:
                info=json.loads(meta)
                proof=hashlib.sha256(info["header"].encode())
                for b, in self.db.execute("SELECT data FROM blocks WHERE id=? ORDER BY pos",(i,)):
                    proof.update(b)
                valid=proof.hexdigest()==info["digest"]
            if valid:self.db.execute("UPDATE objects SET pos=?,ready=? WHERE id=?",(pos,int(final),i))
            else:self.db.execute("DELETE FROM objects WHERE id=?",(i,))
        require(valid)
        return dict(pos=pos,ready=final)

    def reader_key(self,tag):
        require(isinstance(tag,str) and len(tag)==43)
        row=self.db.execute("""SELECT secret FROM grants JOIN objects USING(id)
            WHERE tag=? AND ready=1 AND until>? LIMIT 1""",(tag,int(time.time()))).fetchone()
        require(row)
        return bytes.fromhex(row[0])

    def read(self,tag,request):
        mode=request["mode"]
        role={"index":"read","forward":"read","proof":"proof","share":"repair","probe":"repair"}[mode]
        rows=self.db.execute("""SELECT meta FROM objects JOIN grants USING(id)
          WHERE ready=1 AND until>? AND tag=? AND role=? ORDER BY objects.rowid DESC""",
          (int(time.time()),tag,role))
        allowed=[json.loads(r[0]) for r in rows]
        if mode=="index" or (mode=="forward" and "id" not in request):
            require(set(request)==({"mode"} if mode=="index" else {"mode","origin"}))
            result=[dict(id=r["id"],header=r["header"],**(dict(lane=r["lane"],lanes=r["lanes"]) if r["lanes"]>1 else {}))
                    for r in allowed if mode=="index" or request["origin"]==r["origin"]]
            return json.dumps(result[:32 if mode=="index" else 16],separators=(",",":")).encode()
        i=ident(request["id"])
        row=next((x for x in allowed if x["id"]==i),None)
        require(row)
        if mode=="proof":
            require(set(request)=={"mode","id"})
            return row["digest"].encode()
        require(request["origin"]==row["origin"])
        if mode in ("probe","share"):require(row["lanes"]>1)
        if mode=="probe":
            require(set(request)=={"mode","id","origin"})
            return str(row["lane"]).encode()
        pos,span=request["part"],request.get("span",1)
        require(set(request)<={"mode","id","origin","part","span","batch"})
        require(type(pos) is int and 0<=pos<16384 and type(span) is int and 1<=span<=8)
        blocks=self.db.execute("SELECT data,digest FROM blocks WHERE id=? AND pos>=? AND pos<? ORDER BY pos",
                               (i,pos,pos+span)).fetchall()
        require(len(blocks)==span and all(hashlib.sha256(b).digest()==h for b,h in blocks))
        return b"".join(b for b,_ in blocks)


def proof(key,label):
    return base64.urlsafe_b64encode(hmac.digest(key,label.encode(),"sha256")).rstrip(b"=").decode()


async def read_json(reader):
    size=int.from_bytes(await asyncio.wait_for(reader.readexactly(4),5),"big")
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
        self.lock=asyncio.Lock()

    async def session(self,r,w):
        # Обычный обмен copy1 поверх TLS 1.3. Для управляющего доступа
        # используется отдельный случайный секрет, ни один ключ чата сюда не попадает.
        local=w.get_extra_info("socket").family==socket.AF_UNIX
        if not local:require(ipaddress.ip_address(w.get_extra_info("peername")[0]) in MESH)
        challenge=secrets.token_hex(32)
        await write_json(w,dict(challenge=challenge))
        msg=await read_json(r)
        require(set(msg)=={"tag","nonce","proof","copy1"} and msg["copy1"] is True)
        tag=msg["tag"]
        nonce=ident(msg["nonce"])
        control=tag=="publisher"
        require(control or not local)
        async with self.lock:
            key=self.secret if control else self.vault.reader_key(tag)
        require(hmac.compare_digest(msg["proof"],proof(key,"copy-login:"+challenge+self.pin)))
        await write_json(w,dict(proof=proof(key,"copy-server:"+nonce+challenge+self.pin)))
        if not control:
            request=await read_json(r)
            require(set(request)=={"attachment"})
            async with self.lock:
                require(hmac.compare_digest(key,self.vault.reader_key(tag)))
                data=self.vault.read(tag,request["attachment"])
                self.vault.charge(len(data),True)
            await write_json(w,{"bytes":len(data)})
            w.write(data)
            await asyncio.wait_for(w.drain(),20)
            await asyncio.wait_for(r.read(1),8)
            return
        for _ in range(512):
            request=await read_json(r)
            if set(request)=={"block","pos","length"}:
                size=request["length"]
                async with self.lock:self.vault.charge(size,False)
                data=await asyncio.wait_for(r.readexactly(size),30)
                async with self.lock:
                    job=asyncio.create_task(asyncio.to_thread(self.vault.append,request["block"],request["pos"],data))
                    try:result=await asyncio.shield(job)
                    except asyncio.CancelledError:
                        await job
                        raise
            elif set(request)=={"begin"}:
                async with self.lock:result=self.vault.begin(request["begin"])
            elif set(request)=={"keep"}:
                async with self.lock:result=self.vault.sync(request["keep"])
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
        iface,addr=mesh()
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
            while True:
                await asyncio.sleep(30)
                require(mesh()==(iface,addr))
                async with self.lock:self.vault.prune()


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
