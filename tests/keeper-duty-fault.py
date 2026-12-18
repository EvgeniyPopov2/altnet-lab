"""Одноразовая точка отказа на Ubuntu Actions. Подтверждает наличие части, данных не выдаёт."""
import asyncio
import hmac
import os
import pwd
import socket
import sqlite3
import ssl
import sys
import time

sys.path.insert(0,"/usr/local/lib/altnet-keeper")
import keeper_service as ks


class Probes(ks.Vault):
    def __init__(self):
        self.root=ks.HOME
        self.db=sqlite3.connect((ks.HOME/"vault.sqlite").as_uri()+"?mode=ro",uri=True)
        self.db.execute("PRAGMA query_only=ON")

    def reader_key(self,tag):
        raise ValueError()


class Fault(ks.Server):
    # Второй порт тестовой машины использует проверку mend1 штатной службы.
    # Нет сокета владельца и прав записи. Обрыв после опроса воспроизводим.
    def __init__(self):
        self.vault=Probes()
        self.lock=asyncio.Lock()
        self.pin=ks.fingerprint(ks.HOME)
        self.clients=self.dropped=0

    async def serve_parts(self,r,w,tag,request,key,repair):
        ks.require(repair and set(request)=={"attachment"})
        base,until=repair
        ks.require(time.time()<until and hmac.compare_digest(base,bytes.fromhex(self.vault.lease(tag)["inbound"])))
        q=request["attachment"]
        if q["mode"]=="share":
            self.dropped+=1
            return
        ks.require(q["mode"]=="probe")
        data=self.vault.read(tag,q)
        ks.require(data==b"0")
        await ks.write_json(w,{"bytes":1})
        w.write(data)
        await w.drain()


async def run():
    assert __debug__ and os.getuid()==pwd.getpwnam("altnet-keeper").pw_uid!=0
    iface,ip=ks.mesh()
    srv=Fault()
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version=ctx.maximum_version=ssl.TLSVersion.TLSv1_3
    ctx.load_cert_chain(ks.HOME/"tls.pem",ks.HOME/"tls.key")
    with socket.socket(socket.AF_INET6,socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET,socket.SO_BINDTODEVICE,iface.encode()+b"\x00")
        s.setsockopt(socket.IPPROTO_IPV6,socket.IPV6_V6ONLY,1)
        s.bind((ip,17908))
        s.setblocking(False)
        async with await asyncio.start_server(srv.accept,sock=s,ssl=ctx,ssl_handshake_timeout=6):
            print("ready",flush=True)
            await asyncio.to_thread(sys.stdin.readline)
    print(srv.dropped,flush=True)


if __name__=="__main__":asyncio.run(run())
