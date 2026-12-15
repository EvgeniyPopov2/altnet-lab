"""Подписанный каталог служб быстрого профиля и его зеркала в Yggdrasil."""
import asyncio
from contextlib import suppress
import ipaddress
import json
import os
from pathlib import Path
import runpy

import struct
import sys
import tempfile
import time

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

NETWORK = Path("/etc/altnet-browser/meeting-network.json")
PORT = 17941
LIMIT = 8192
MAGIC = b"AltNet meeting catalog v1\x00"
TIMES = struct.Struct(">QQQ")
MAX_AGE = 48*3600
ERRORS = (ValueError, TypeError, KeyError, OSError, InvalidSignature, InvalidTag, asyncio.TimeoutError,
          asyncio.IncompleteReadError, RecursionError, OverflowError)


def key(value):
    if not isinstance(value,str) or len(value)!=64 or any(c not in "0123456789abcdef" for c in value):
        raise ValueError("Некорректный ключ каталога")
    return bytes.fromhex(value)


def address(value):
    if not isinstance(value,str):
        raise ValueError("Нужен адрес Yggdrasil")
    ip=ipaddress.IPv6Address(value)
    if ip not in ipaddress.IPv6Network("200::/8") or ip.scope_id is not None:
        raise ValueError("Нужен адрес Yggdrasil")
    return str(ip)


def mirrors(values):
    if not isinstance(values,list) or not 1<=len(values)<=4:
        raise ValueError("Нужны от одного до четырёх зеркал")
    return list(dict.fromkeys(address(v) for v in values))


def entries(rows):
    if not isinstance(rows,list) or len(rows)>8:
        raise ValueError("Некорректный список служб")
    result=[]
    for r in rows:
        if not isinstance(r,dict) or set(r)!={"address","pin","access"}:
            raise ValueError("Некорректное описание службы")
        result.append((address(r["address"]),key(r["pin"]),key(r["access"])))
    if len({e[0] for e in result})!=len(result):
        raise ValueError("Повтор адреса службы")
    return result


def issue(rows, seed, read_key, revision, now):
    entries(rows)
    header=MAGIC+TIMES.pack(revision,now,now+MAX_AGE)
    nonce=os.urandom(12)
    cipher=ChaCha20Poly1305(read_key).encrypt(nonce,json.dumps(rows,separators=(",",":")).encode(),header)
    body=header+nonce+cipher
    return body+Ed25519PrivateKey.from_private_bytes(seed).sign(body)


def verify(packet, public, now, read_key=None, allow_expired=False):
    offset=len(MAGIC)+TIMES.size
    if not offset+12+16+64<=len(packet)<=LIMIT or not packet.startswith(MAGIC):
        raise ValueError("Некорректный каталог")
    body=packet[:-64]
    Ed25519PublicKey.from_public_bytes(public).verify(packet[-64:],body)
    rev,start,end=TIMES.unpack(packet[len(MAGIC):offset])
    if not 0<rev<2**63 or start>now+60 or not start<end<=start+MAX_AGE or (not allow_expired and end<=now):
        raise ValueError("Каталог вне срока действия")
    endpoints=None
    if read_key is not None:
        plain=ChaCha20Poly1305(read_key).decrypt(body[offset:offset+12],body[offset+12:],body[:offset])
        endpoints=entries(json.loads(plain))
    return rev,end,endpoints


async def fetch(bound, mirror):
    sock=bound(mirror,PORT)
    writer=None
    try:
        await asyncio.get_running_loop().sock_connect(sock,(mirror,PORT))
        reader,writer=await asyncio.open_connection(sock=sock,limit=LIMIT+4)
        size=int.from_bytes(await reader.readexactly(4),"big")
        if not 0<size<=LIMIT:
            raise ValueError("Неверный размер каталога")
        return await reader.readexactly(size)
    finally:
        if writer:writer.close()
        else:sock.close()


class Catalog:
    def __init__(self, sync, config):
        self.sync=sync
        self.public=key(config["issuer"])
        self.read_key=key(config["readKey"])
        self.mirrors=mirrors(config["mirrors"])
        self.wake=asyncio.Event()
        self.db=sync.mail.db
        self.db.execute("CREATE TABLE IF NOT EXISTS directory_catalog (issuer BLOB PRIMARY KEY, rev INTEGER NOT NULL, packet BLOB NOT NULL)")
        self.rev,self.until,self.services=0,0,[]
        self.reload()

    def reload(self):
        row=self.db.execute("SELECT rev,packet FROM directory_catalog WHERE issuer=?",(self.public,)).fetchone()
        if row:
            self.rev,self.until,self.services=row[0],0,[]
            try:rev,end,endpoints=verify(row[1],self.public,int(time.time()),self.read_key,allow_expired=True)
            except ERRORS:return
            if rev==self.rev:self.until,self.services=end,endpoints

    def accept(self,packet):
        rev,end,endpoints=verify(packet,self.public,int(time.time()),self.read_key)
        # Запоздалый ответ другого зеркала или параллельного сеанса не отменяет отзыв службы.
        changed=self.db.execute("INSERT INTO directory_catalog VALUES(?,?,?) ON CONFLICT(issuer) DO UPDATE SET rev=excluded.rev, packet=excluded.packet WHERE excluded.rev>directory_catalog.rev",
                                (self.public,rev,packet)).rowcount
        if changed:self.rev,self.until,self.services=rev,end,endpoints
        else:self.reload()

    def current(self):
        return self.services if time.time()<self.until else []

    async def follow(self):
        while True:
            self.wake.clear()
            async def contact(mirror):
                try:self.accept(await asyncio.wait_for(fetch(self.sync.lobby.bound,mirror),5))
                except ERRORS:pass
            await asyncio.gather(*(contact(m) for m in self.mirrors))
            # Общая пауза ограничивает частоту обращений и при полной недоступности сети.
            await asyncio.sleep(8)
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.wake.wait(),240 if self.current() else 12)


def open_network(sync,path=NETWORK):
    # Только отсутствие регистрации допускает прежний локальный формат.
    try:
        with path.open("rb") as file:
            raw=file.read(LIMIT+1)
    except FileNotFoundError:
        if not getattr(sync,"network",None):return None
        config=sync.mail.get("network-member","current")
        return Catalog(sync,config) if config else None
    if len(raw)>LIMIT:raise ValueError("Слишком большой файл регистрации сети")
    return Catalog(sync,json.loads(raw))


def atomic(path, data):
    fd,name=tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(name,path)
        parent=os.open(path.parent,os.O_RDONLY)
        try:os.fsync(parent)
        finally:os.close(parent)
    finally:
        Path(name).unlink(missing_ok=True)


async def serve(config, state):
    folder=Path(__file__).resolve().parent
    iface,local=runpy.run_path(str(folder/"contact_air.py"))["mesh_address"]()
    bind=runpy.run_path(str(folder/"voice_transport.py"))["bound_socket"]
    def bound(peer,port,listen=False):
        return bind(dict(interface=iface,source=local,port=port,peer=peer),listen)
    pub=key(config["issuer"])
    path=state/"catalog.bin"
    packet=path.read_bytes() if path.exists() else b""
    revision,expires=0,0
    if packet:
        revision,expires,_=verify(packet,pub,int(time.time()),allow_expired=True)
    changed=False
    if config["role"]=="publisher":
        seed,read_key=key(config["seed"]),key(config["readKey"])
        rows=config["services"]
        approved=entries(rows)
        # Перечитываем утверждённый список при перезапуске, включая отзыв всех служб.
        changed=not packet or verify(packet,pub,int(time.time()),read_key,allow_expired=True)[2]!=approved
    elif config["role"]=="mirror":
        sources=mirrors(config["upstream"])
    else:raise ValueError("Неизвестная роль каталога")

    async def refresh():
        nonlocal packet,revision,expires,changed
        if config["role"]=="publisher":
            now=int(time.time())
            if changed or expires-now<MAX_AGE//2:
                fresh=issue(rows,seed,read_key,max(revision+1,now),now)
                rev,end,_=verify(fresh,pub,now,read_key)
                atomic(path,fresh)
                packet,revision,expires=fresh,rev,end
                changed=False
        else:
            for source in sources:
                try:
                    fresh=await asyncio.wait_for(fetch(bound,source),5)
                    rev,end,_=verify(fresh,pub,int(time.time()))
                    if rev>revision:
                        atomic(path,fresh)
                        packet,revision,expires=fresh,rev,end
                except ERRORS:continue

    async def answer(reader,writer):
        try:
            if packet and time.time()<expires:
                writer.write(len(packet).to_bytes(4,"big")+packet)
                await asyncio.wait_for(writer.drain(),2)
        except (OSError,asyncio.TimeoutError):pass
        finally:writer.close()

    await refresh()
    async with await asyncio.start_server(answer,sock=bound(None,PORT,True),backlog=16,limit=1024):
        while True:
            await asyncio.sleep(30)
            await refresh()


if __name__=="__main__":
    asyncio.run(serve(json.loads(Path(sys.argv[1]).read_bytes()),Path(os.environ["STATE_DIRECTORY"])))
