"""Private fast-profile rendezvous. Directory records live only in RAM."""
import asyncio
import hashlib
import hmac
import ipaddress
import json
import os
from pathlib import Path
import runpy
import secrets
import ssl
import sys
import subprocess
import time
from types import SimpleNamespace

PORT = 17940
LIMIT = 64 * 1024
MESH = ipaddress.IPv6Network("200::/8")
CONFIG = Path("/etc/altnet-browser/meeting.json")


def digest(value):
    if not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
        raise ValueError("Invalid rendezvous credential")
    return bytes.fromhex(value)


def configured(path=CONFIG):
    try:
        if path.stat().st_size > 8192:
            return []
        entries = json.loads(path.read_bytes())
        if not isinstance(entries, list) or len(entries) > 8:
            return []
        result = {}
        for item in entries:
            try:
                address = ipaddress.IPv6Address(item["address"])
                if address not in MESH or address.scope_id is not None:
                    continue
                result[str(address)] = (str(address), digest(item["pin"]), digest(item["access"]))
            except (TypeError, KeyError, ValueError):
                continue
        return list(result.values())
    except (OSError, ValueError, RecursionError):
        return []


async def receive(reader):
    size = int.from_bytes(await reader.readexactly(4), "big")
    if not 0 < size <= LIMIT:
        raise ValueError("Invalid rendezvous frame")
    return json.loads(await reader.readexactly(size))


async def send(writer, value):
    packet = json.dumps(value, separators=(",", ":")).encode("ascii")
    if len(packet) > LIMIT:
        raise ValueError("Rendezvous frame too large")
    writer.write(len(packet).to_bytes(4, "big") + packet)
    await writer.drain()


def proof(key, nonce):
    return hmac.digest(key, b"AltNet meeting access v1\x00" + digest(nonce), "sha256").hex()


async def query(sync, endpoint, offers):
    address, pin, key = endpoint
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ctx.maximum_version = ssl.TLSVersion.TLSv1_3
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    sock = sync.lobby.bound(address, PORT)
    writer = None
    try:
        await asyncio.get_running_loop().sock_connect(sock, (address, PORT))
        reader, writer = await asyncio.open_connection(sock=sock, ssl=ctx, server_hostname="", ssl_handshake_timeout=4)
        cert = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
        if not hmac.compare_digest(hashlib.sha256(cert).digest(), pin):
            raise ValueError("Rendezvous pin changed")
        nonce = await receive(reader)
        await send(writer, {"proof": proof(key, nonce), "offers": offers})
        return await receive(reader)
    finally:
        if writer:
            writer.close()
        else:
            sock.close()


async def discover(sync):
    api=runpy.run_path(str(Path(__file__).with_name("meeting_catalog.py")))
    try:catalog=api["open_network"](sync)
    except api["ERRORS"]:return
    legacy=[] if catalog is not None else configured()
    if not catalog and not legacy:return
    follower=asyncio.create_task(catalog.follow()) if catalog else None
    preferred=None
    schedule={}
    standby_at=0
    try:
        while True:
            endpoints=catalog.current() if catalog else legacy
            live=set(endpoints)
            schedule={e:v for e,v in schedule.items() if e in live}
            if preferred not in live:preferred=None
            order=sorted(endpoints,key=lambda e:e!=preferred)
            for endpoint in order:
                now=time.monotonic()
                secondary=preferred is not None and endpoint!=preferred
                due,retry=schedule.get(endpoint,(0,3))
                if now<due or (secondary and now<standby_at):
                    continue
                offers,wanted=sync.meeting.offers({"dev":"directory:"+endpoint[0]},int(time.time()))
                if not offers:continue
                try:
                    matches=await asyncio.wait_for(query(sync,endpoint,offers),7)
                    if catalog and endpoint not in catalog.current():continue
                    sync.meeting.learn(wanted,matches,int(time.time()))
                except (OSError,ValueError,TypeError,asyncio.TimeoutError,asyncio.IncompleteReadError,RecursionError):
                    schedule[endpoint]=(now+retry,min(60,retry*2))
                    if endpoint==preferred:
                        preferred=None
                        standby_at=0
                        # Сразу проверить резерв, даже если ранее он уже подтверждал доступность.
                        for e in live-{endpoint}:
                            if schedule.get(e,(0,3))[1]==3:schedule.pop(e,None)
                    if catalog:catalog.wake.set()
                    continue
                recent=any(now-p.get("search_since",0)<120 for p in wanted.values())
                schedule[endpoint]=(now+(12 if recent else 40),3)
                if preferred is None:
                    preferred=endpoint
                    standby_at=now+15
                # При неполной связности второй контакт может видеть только резервную службу.
                if secondary:schedule[endpoint]=(now+45,3)
            await asyncio.sleep(2)
    finally:
        if follower:
            follower.cancel()
            await asyncio.gather(follower,return_exceptions=True)


class Directory:
    def __init__(self, key, sync_api):
        self.key = key
        self.mail = sync_api["Mailbox"](":memory:", os.urandom(32))
        self.book = sync_api["Meeting"](SimpleNamespace(mail=self.mail, peers={}))
        self.last = {}
        self.salt = os.urandom(32)
        self.active = 0

    def prune(self):
        now = time.monotonic()
        self.book.prune()
        for owner, last in list(self.last.items()):
            if now-last > self.book.lifetime+45:
                self.last.pop(owner)
                self.book.owners.pop(owner, None)

    async def handle(self, reader, writer):
        ip = ipaddress.IPv6Address(writer.get_extra_info("peername")[0])
        if ip not in MESH or self.active >= 16:
            writer.close()
            return
        self.active += 1
        try:
            await asyncio.wait_for(self.exchange(reader, writer, ip), 6)
        except (OSError, ValueError, KeyError, TypeError, asyncio.IncompleteReadError, asyncio.TimeoutError, RecursionError):
            pass
        finally:
            self.active -= 1
            writer.close()

    async def exchange(self, reader, writer, ip):
        nonce = secrets.token_hex(32)
        await send(writer, nonce)
        request = await receive(reader)
        if not isinstance(request, dict) or set(request) != {"proof", "offers"} or not hmac.compare_digest(proof(self.key, nonce), request["proof"]):
            return
        owner = hmac.digest(self.salt, ip.packed, "sha256").hex()
        now = time.monotonic()
        if owner in self.last and now-self.last[owner] < 2:
            return
        if owner not in self.last and len(self.last) >= 512:
            return
        self.last[owner] = now
        self.book.owners[owner] = 0
        matches = self.book.match({"auth": owner}, request["offers"], int(time.time()))
        await send(writer, matches)


async def serve(credentials):
    folder = Path(__file__).resolve().parent
    api = runpy.run_path(str(folder/"contact_sync.py"))
    # Netlink describes the service namespace even if systemd mounted the host's read-only sysfs.
    iface = "meet-ygg"
    link, = json.loads(subprocess.check_output(["/usr/sbin/ip","-j","-d","link","show","dev",iface], timeout=3))
    if link["linkinfo"]["info_kind"] != "tun" or link["linkinfo"]["info_data"]["type"] != "tun":
        raise ValueError("The meeting interface must be a Yggdrasil TUN")
    device, = json.loads(subprocess.check_output(["/usr/sbin/ip","-j","-6","addr","show","dev",iface,"up"], timeout=3))
    address, = [v["local"] for v in device["addr_info"] if v["scope"]=="global" and ipaddress.IPv6Address(v["local"]) in MESH]
    sock = runpy.run_path(str(folder/"voice_transport.py"))["bound_socket"]({"interface":iface,"source":address,"port":PORT}, True)
    service = Directory(digest((credentials/"access").read_text().strip()), api)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ctx.maximum_version = ssl.TLSVersion.TLSv1_3
    ctx.num_tickets = 0
    ctx.load_cert_chain(credentials/"cert.pem", credentials/"key.pem")
    try:
        async with await asyncio.start_server(service.handle, sock=sock, ssl=ctx, ssl_handshake_timeout=4, limit=LIMIT+4, backlog=16):
            while True:
                await asyncio.sleep(15)
                service.prune()
    finally:
        sock.close()
        service.mail.db.close()


if __name__ == "__main__":
    asyncio.run(serve(Path(sys.argv[1])))
