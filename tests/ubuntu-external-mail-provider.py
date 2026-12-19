"""Isolated test provider. In-memory .test recipients only, no outbound delivery."""
import asyncio
import base64
import datetime
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import sys
import tempfile

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID


def certificate(tmp):
    key=ec.generate_private_key(ec.SECP256R1())
    name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,"AltNet isolated mail test")])
    now=datetime.datetime.now(datetime.timezone.utc)
    cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now-datetime.timedelta(hours=8))
          .not_valid_after(now+datetime.timedelta(hours=8))
          .add_extension(x509.BasicConstraints(ca=False,path_length=None),critical=True)
          .add_extension(x509.SubjectAlternativeName([x509.DNSName(h+".mail.test") for h in ["imap","smtp"]]),critical=False)
          .sign(key,hashes.SHA256()))
    pem=cert.public_bytes(serialization.Encoding.PEM)
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    path=Path(tmp)/"pair.pem"
    path.write_bytes(pem+key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    ctx.load_cert_chain(str(path))
    path.unlink()
    return ctx,pem


async def serve():
    assert __debug__ and os.geteuid()!=0
    config=json.loads(sys.stdin.readline())
    names=("north@mail.test","south@mail.test")
    auth=dict(zip(names,config["passwords"],strict=True))
    boxes={k:[] for k in names}
    stats=dict(sent=0,read=0,login=0,denied=0)
    peer=ipaddress.IPv6Address(config["gateway"])
    assert peer in ipaddress.IPv6Network("200::/8")
    with tempfile.TemporaryDirectory(dir="/dev/shm") as tmp:
        ctx,pem=certificate(tmp)

    def verify(user,password):
        if user not in auth or not secrets.compare_digest(auth[user],password):
            stats["denied"]+=1
            return False
        stats["login"]+=1
        return True

    async def protocol(reader,writer,kind):
        if ipaddress.IPv6Address(writer.get_extra_info("peername")[0])!=peer:return
        def put(line):
            writer.write(line.encode("ascii")+b"\r\n")

        async def get():
            line=await reader.readline()
            if not line.endswith(b"\r\n"):raise EOFError()
            return line[:-2].decode("ascii")

        user=rcpt=None
        if kind=="smtp":
            put("220 smtp.mail.test ready")
            while True:
                s=await get()
                if s=="ehlo mail.invalid" or s=="EHLO mail.invalid":
                    put("250-smtp.mail.test")
                    put("250 AUTH PLAIN")
                elif s.startswith("AUTH PLAIN "):
                    _,u,p=base64.b64decode(s.split()[-1],validate=True).decode().split("\0")
                    if not verify(u,p):
                        put("535 Denied")
                        return
                    user=u
                    put("235 OK")
                elif user and s.lower()==f"mail from:<{user}>":
                    put("250 OK")
                elif user and re.fullmatch("rcpt to:<[a-z]+@mail[.]test>",s.lower()):
                    rcpt=s.split("<")[1][:-1]
                    put("250 OK" if rcpt in boxes else "550 Unknown")
                elif user and rcpt in boxes and s.lower()=="data":
                    put("354 Send")
                    data=await reader.readuntil(b"\r\n.\r\n")
                    if len(data)>8*1024**2 or len(boxes[rcpt])>=40:return
                    boxes[rcpt].append(data[:-3].replace(b"\r\n..",b"\r\n."))
                    stats["sent"]+=1
                    put("250 queued")
                    return
                else:
                    put("502 Unsupported")
                    return
                await writer.drain()
        put("* OK imap.mail.test ready")
        while True:
            tag,cmd,*args=(await get()).split(" ")
            if cmd=="CAPABILITY":put("* CAPABILITY IMAP4rev1")
            elif cmd=="LOGIN":
                u,p=args
                if not verify(u,p.strip('"')):
                    put(tag+" NO Denied")
                    return
                user=u
            elif cmd=="LOGOUT":
                put("* BYE")
                put(tag+" OK")
                return
            elif user and cmd=="EXAMINE" and args==["INBOX"]:
                put(f"* {len(boxes[user])} EXISTS")
                put("* OK [UIDVALIDITY 417] Valid")
            elif user and cmd=="FETCH" and "BODY.PEEK[HEADER.FIELDS" in " ".join(args):
                a,b=map(int,args[0].split(":"))
                assert 1<=a<=b<=len(boxes[user]) and b-a<20
                for uid in range(a,b+1):
                    raw=boxes[user][uid-1].split(b"\r\n\r\n")[0]+b"\r\n\r\n"
                    put(f"* {uid} FETCH (BODY[HEADER.FIELDS (FROM SUBJECT DATE)]<0> "+"{"+str(len(raw))+"}")
                    writer.write(raw)
                    put(f" UID {uid})")
            elif user and cmd=="UID" and args[0]=="FETCH" and args[3]=="BODY.PEEK[]<0.8388609>)":
                uid=int(args[1])
                raw=boxes[user][uid-1]
                stats["read"]+=1
                put(f"* {uid} FETCH (UID {uid} BODY[]<0> "+"{"+str(len(raw))+"}")
                writer.write(raw)
                put(")")
            else:
                put(tag+" BAD")
                return
            put(tag+" OK done")
            await writer.drain()

    async def connection(reader,writer,kind):
        try:await asyncio.wait_for(protocol(reader,writer,kind),35)
        except (EOFError,ConnectionError,asyncio.TimeoutError):pass
        finally:
            writer.close()

    servers=[]
    for fd,kind,port in zip(config["fds"],["smtp","imap"],[465,993],strict=True):
        sock=socket.socket(fileno=fd)
        assert sock.getsockname()[1]==port and ipaddress.IPv6Address(sock.getsockname()[0]) in ipaddress.IPv6Network("200::/8")
        assert sock.getsockopt(socket.SOL_SOCKET,socket.SO_BINDTODEVICE,32)==b"tun0\0"
        servers.append(await asyncio.start_server(lambda r,w,k=kind:connection(r,w,k),sock=sock,ssl=ctx,limit=9*1024**2))
    print(json.dumps({"pem":base64.b64encode(pem).decode()}),flush=True)
    await asyncio.get_running_loop().run_in_executor(None,sys.stdin.readline)
    for server in servers:server.close()
    print(json.dumps(stats),flush=True)


if __name__=="__main__":
    asyncio.run(serve())
