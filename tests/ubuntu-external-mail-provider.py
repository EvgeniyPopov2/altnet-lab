"""Isolated test provider. In-memory .test recipients only, no outbound delivery."""
import asyncio
import base64
import hashlib
import datetime
import email.policy
from email.parser import BytesParser
import shlex
import urllib.parse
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
          .add_extension(x509.SubjectAlternativeName([x509.DNSName(h+".mail.test") for h in ["imap","smtp","id"]]),critical=False)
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
    boxes={k:{f:{} for f in ("INBOX","Sent","Drafts","Junk")} for k in names}
    devices,tokens={},set()
    stats=dict(sent=0,read=0,login=0,denied=0,moved=0,copied=0,oauth=0,starttls=0,unsafe=0,pkce=0,initial=0)
    def add(user,key,data):
        folder=boxes[user][key]
        folder[1+max(folder,default=0)]=data

    def oauth_login(data):
        msg=base64.b64decode(data,validate=True).decode("ascii")
        parts=msg.split("\x01")
        if len(parts)==4 and parts[0]=="user="+names[0] and parts[1].startswith("auth=Bearer ") and parts[1][12:] in tokens:
            stats["login"]+=1
            return names[0]
        stats["denied"]+=1
        return None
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
        if kind=="oauth":
            method,path,_=(await get()).split()
            assert method=="POST"
            headers={}
            while True:
                line=await get()
                if not line:break
                k,v=line.split(":",1)
                headers[k.lower()]=v.strip()
            length=int(headers["content-length"])
            assert 0<length<8192
            issuer=headers["host"].removesuffix(":443")
            form=urllib.parse.parse_qs((await reader.readexactly(length)).decode("ascii"))
            status="200 OK"
            # Only synthetic identities. The TLS endpoint remains id.mail.test.
            if issuer=="oauth2.googleapis.com":
                assert form["client_id"]==["123-lab.apps.googleusercontent.com"]
                assert path=="/token" and form["grant_type"]==["authorization_code"]
                assert form["client_secret"]==["fixture-only"] and re.fullmatch(r"http://127\.0\.0\.1:\d+/",form["redirect_uri"][0])
                digest=hashlib.sha256(form["code_verifier"][0].encode("ascii")).digest()
                assert form["code"]==[base64.urlsafe_b64encode(digest).decode().rstrip("=")]
                token=secrets.token_urlsafe(40)
                tokens.add(token)
                stats["pkce"]+=1
                body=dict(token_type="Bearer",expires_in=3600,scope="https://mail.google.com/",access_token=token)
            else:
                start,finish,client,scope,field,site={
                    "id.mail.test":("/oauth2/device_authorization","/oauth2/token","test-altnet","imap smtp",
                                    "verification_uri","https://id.mail.test/activate"),
                    "oauth.yandex.ru":("/device/code","/token","a"*32,"mail:imap_full mail:smtp",
                                       "verification_url","https://oauth.yandex.ru/device"),
                    "login.microsoftonline.com":("/common/oauth2/v2.0/devicecode","/common/oauth2/v2.0/token",
                           "01234567-0000-0000-0000-000000000001",
                           "https://outlook.office.com/IMAP.AccessAsUser.All https://outlook.office.com/SMTP.Send",
                           "verification_uri","https://microsoft.com/devicelogin"),
                }[issuer]
                assert form["client_id"]==[client]
                if path==start:
                    assert form=={"scope":[scope],"client_id":[client]}
                    device=secrets.token_urlsafe(27)
                    devices[device]=(issuer,False)
                    body=dict(expires_in=300,interval=1,device_code=device,user_code="TEST-CODE")
                    body[field]=site
                else:
                    assert path==finish
                    if issuer=="oauth.yandex.ru":
                        assert form["grant_type"]==["device_code"] and form["client_secret"]==["fixture-only"]
                        device=form["code"][0]
                    else:
                        assert form["grant_type"]==["urn:ietf:params:oauth:grant-type:device_code"]
                        assert "client_secret" not in form
                        device=form["device_code"][0]
                    assert devices[device][0]==issuer
                    if not devices[device][1]:
                        devices[device]=(issuer,True)
                        status="400 Bad Request"
                        body={"error":"authorization_pending"}
                    else:
                        del devices[device]
                        token=secrets.token_urlsafe(40)
                        tokens.add(token)
                        stats["oauth"]+=1
                        body=dict(token_type="Bearer",expires_in=600,access_token=token)
            raw=json.dumps(body).encode()
            put("HTTP/1.1 "+status)
            put("Content-Type: application/json")
            put("Content-Length: "+str(len(raw)))
            put("Connection: close")
            put("")
            writer.write(raw)
            await writer.drain()
            return
        if kind in ("smtp","submission"):
            secure=kind=="smtp"
            put("220 smtp.mail.test ready")
            while True:
                s=await get()
                if s.lower()=="ehlo mail.invalid":
                    put("250-smtp.mail.test")
                    put("250 AUTH PLAIN XOAUTH2" if secure else "250 STARTTLS")
                elif not secure and s=="STARTTLS":
                    put("220 Ready for TLS")
                    await writer.drain()
                    if hasattr(writer,"start_tls"):
                        await writer.start_tls(ctx,ssl_handshake_timeout=10)
                    else:
                        # Python 3.10 в Ubuntu 22.04.
                        transport=writer.transport
                        writer._transport=await asyncio.get_running_loop().start_tls(
                            transport,transport.get_protocol(),ctx,server_side=True,ssl_handshake_timeout=10)
                    secure=True
                    stats["starttls"]+=1
                elif not secure:
                    stats["unsafe"]+=1
                    return
                elif s.startswith("AUTH "):
                    if s.startswith("AUTH PLAIN "):
                        _,u,p=base64.b64decode(s.split()[-1],validate=True).decode().split("\0")
                        user=u if verify(u,p) else None
                    elif s.startswith("AUTH XOAUTH2 "):user=oauth_login(s.split()[-1])
                    if not user:
                        put("535 Denied")
                        return
                    put("235 OK")
                elif user and s.lower()==f"mail from:<{user}>":
                    put("250 OK")
                elif user and re.fullmatch("rcpt to:<[a-z]+@mail[.]test>",s.lower()):
                    rcpt=s.split("<")[1][:-1]
                    put("250 OK" if rcpt in boxes else "550 Unknown")
                elif user and rcpt in boxes and s.lower()=="data":
                    put("354 Send")
                    data=await reader.readuntil(b"\r\n.\r\n")
                    if len(data)>8*1024**2 or len(boxes[rcpt]["INBOX"])>=40:return
                    packet=data[:-3].replace(b"\r\n..",b"\r\n.")
                    if b"Subject: QA spam" in packet:packet=b"X-Spam-Flag: YES\r\n"+packet
                    add(rcpt,"INBOX",packet)
                    stats["sent"]+=1
                    put("250 queued")
                    return
                else:
                    put("502 Unsupported")
                    return
                await writer.drain()
        put("* OK imap.mail.test ready")
        folder=None
        writable=False
        while True:
            command=await get()
            tag,cmd,*args=command.split(" ")
            if cmd=="CAPABILITY":put("* CAPABILITY IMAP4rev1 AUTH=XOAUTH2 MOVE SPECIAL-USE")
            elif cmd in ("LOGIN","AUTHENTICATE"):
                if cmd=="LOGIN":
                    u,p=args
                    user=u if verify(u,p.strip('"')) else None
                else:
                    assert args[0]=="XOAUTH2"
                    if len(args)==2:
                        stats["initial"]+=1
                        user=oauth_login(args[1])
                    else:
                        put("+ ")
                        user=oauth_login(await get())
                if not user:
                    put(tag+" NO Denied")
                    return
            elif cmd=="LOGOUT":
                put("* BYE")
                put(tag+" OK")
                return
            elif user and cmd=="LIST":
                for key in boxes[user]:
                    flag="\\"+key if key in ("Drafts","Junk","Sent") else ""
                    put(f'* LIST ({flag}) "/" "{key}"')
            elif user and cmd=="CREATE":
                key=shlex.split(command)[2]
                assert key not in boxes[user] and re.fullmatch(r"[a-zA-Z0-9 ,+&-]+",key)
                boxes[user][key]={}
            elif user and cmd in ("EXAMINE","SELECT"):
                key=shlex.split(command)[2]
                folder=boxes[user][key]
                writable=cmd=="SELECT"
                put(f"* {len(folder)} EXISTS")
                put(f"* OK [UIDVALIDITY {417+list(boxes[user]).index(key)}] Valid")
            elif user and cmd=="APPEND":
                key=shlex.split(command)[2]
                assert key=="Sent" and "\\Seen" in command
                length=int(args[-1][1:-1])
                assert 0<length<=8*1024**2
                put("+ Ready")
                raw=await reader.readexactly(length)
                assert await get()==""
                add(user,key,raw)
                stats["copied"]+=1
            elif user and cmd=="UID" and args[0]=="SEARCH":
                assert args[1:4]==["CHARSET","UTF-8","TEXT"]
                length=int(args[-1][1:-1])
                assert 0<length<=600
                put("+ Continue")
                query=(await reader.readexactly(length)).decode().lower()
                assert await get()==""
                matches=[]
                for uid,data in folder.items():
                    msg=BytesParser(policy=email.policy.default).parsebytes(data)
                    body=msg.get_body(preferencelist=("plain",))
                    if query in (str(msg["subject"])+" "+(body.get_content() if body else "")).lower():matches.append(str(uid))
                put("* SEARCH "+" ".join(matches))
            elif user and cmd=="UID" and args[0]=="MOVE":
                assert writable
                dest=shlex.split(command)[4]
                assert dest in boxes[user]
                raw=folder.pop(int(args[1]))
                add(user,dest,raw)
                stats["moved"]+=1
            elif user and cmd in ("UID","FETCH") and "BODY.PEEK[HEADER.FIELDS" in command:
                if cmd=="FETCH":
                    a,b=map(int,args[0].split(":"))
                    assert 1<=a<=b<=len(folder) and b-a<20
                    ids=list(folder)[a-1:b]
                else:ids=list(map(int,args[1].split(",")))
                for uid in ids:
                    raw=folder[uid].split(b"\r\n\r\n")[0]+b"\r\n\r\n"
                    put(f"* {uid} FETCH (BODY[HEADER.FIELDS (FROM SUBJECT DATE)]<0> "+"{"+str(len(raw))+"}")
                    writer.write(raw)
                    put(f" UID {uid})")
            elif user and cmd=="UID" and args[0]=="FETCH" and args[3]=="BODY.PEEK[]<0.8388609>)":
                uid=int(args[1])
                raw=folder[uid]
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
    for fd,kind,port in zip(config["fds"],["smtp","imap","oauth","submission"],[465,993,443,587],strict=True):
        sock=socket.socket(fileno=fd)
        assert sock.getsockname()[1]==port and ipaddress.IPv6Address(sock.getsockname()[0]) in ipaddress.IPv6Network("200::/8")
        assert sock.getsockopt(socket.SOL_SOCKET,socket.SO_BINDTODEVICE,32)==b"tun0\0"
        servers.append(await asyncio.start_server(lambda r,w,k=kind:connection(r,w,k),sock=sock,ssl=None if kind=='submission' else ctx,limit=9*1024**2))
    print(json.dumps({"pem":base64.b64encode(pem).decode()}),flush=True)
    await asyncio.get_running_loop().run_in_executor(None,sys.stdin.readline)
    for server in servers:server.close()
    print(json.dumps(stats),flush=True)


if __name__=="__main__":
    asyncio.run(serve())
