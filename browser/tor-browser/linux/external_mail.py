"""Одна явная операция внешней почты. Только Yggdrasil, затем TLS до провайдера."""
import base64
import datetime
import email.policy
import email.utils
import imaplib
import ipaddress
import json
from pathlib import Path
import re
import secrets
import smtplib
import socket
import ssl
import sys
import unicodedata
from email.message import EmailMessage
from email.parser import BytesParser
from html.parser import HTMLParser

MESH = ipaddress.IPv6Network("200::/8")
PORT = 17948
MIB = 1024**2
MAX_FILE = 5*MIB
MAIL_TYPES = {"txt":"text/plain", "pdf":"application/pdf", "zip":"application/zip", "png":"image/png"}
DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", re.ASCII)


def check(test):
    if not test:
        raise ValueError()


def host(value):
    check(isinstance(value,str) and len(value)<=253 and DOMAIN.fullmatch(value))
    check(value.rsplit(".",1)[-1] not in {"onion","alt","localhost","local","internal","invalid"})
    return value


def address(value):
    check(isinstance(value,str) and len(value)<=254 and value.count("@")==1)
    local,domain=value.split("@")
    check(re.fullmatch(r"[a-zA-Z0-9_+.%=-]{1,64}",local) and ".." not in local
          and not local.startswith(".") and not local.endswith("."))
    host(domain.lower())
    return value


def mesh_ip(value):
    check(isinstance(value,str) and "%" not in value)
    ip=ipaddress.IPv6Address(value)
    check(ip in MESH)
    return str(ip)


def mesh_socket():
    # Используем тот же выбор TUN, что и у «Эфира». Локальный DNS для почты не нужен.
    import runpy
    iface,local=runpy.run_path(str(Path(__file__).with_name("contact_air.py")))["mesh_address"]()
    raw=socket.socket(socket.AF_INET6,socket.SOCK_STREAM)
    try:
        raw.setsockopt(socket.IPPROTO_IPV6,socket.IPV6_V6ONLY,1)
        raw.setsockopt(socket.SOL_SOCKET,socket.SO_BINDTODEVICE,iface.encode("ascii")+b"\0")
        raw.settimeout(12)
        raw.bind((mesh_ip(local),0))
        return raw
    except BaseException:
        raw.close()
        raise


def connect_via(gateway,kind,hostname):
    check(kind in ("smtp","imap"))
    target=mesh_ip(gateway)
    hostname=host(hostname)
    context=ssl.create_default_context(cafile="/etc/ssl/certs/ca-certificates.crt")
    context.minimum_version=ssl.TLSVersion.TLSv1_2
    context.hostname_checks_common_name=False
    raw=mesh_socket()
    try:
        check(raw.getsockname()[0]!=target)
        raw.connect((target,PORT))
        check(str(ipaddress.IPv6Address(raw.getpeername()[0]))==target)
        raw.sendall(("AM1 "+kind+" "+hostname+"\n").encode("ascii"))
        if raw.recv(1)!=b"+":raise ConnectionError()
        return context.wrap_socket(raw,server_hostname=hostname)
    except BaseException:
        raw.close()
        raise


class Inbox(imaplib.IMAP4):
    def __init__(self,box):
        self.gateway=box["gateway"]
        self.limit=11*MIB
        super().__init__(box["imap"],993,timeout=12)

    def _create_socket(self,timeout):
        return connect_via(self.gateway,"imap",self.host)

    def read(self,size):
        check(type(size) is int and 0<=size<=9*MIB and size<=self.limit)
        self.limit-=size
        data=super().read(size)
        check(len(data)==size)
        return data

    def readline(self):
        line=super().readline()
        self.limit-=len(line)
        check(self.limit>=0 and len(line)<65536)
        return line


class Submission(smtplib.SMTP):
    def __init__(self,box):
        self.gateway=box["gateway"]
        # Не посылаем системное имя, IP, позывной или идентификатор устройства.
        super().__init__(box["smtp"],465,local_hostname="mail.invalid",timeout=12)

    def _get_socket(self,host,port,timeout):
        check(port==465)
        return connect_via(self.gateway,"smtp",host)


def visible(value,limit=250):
    return "".join(ch for ch in str(value or "")[:limit] if ch in "\n\t" or
                   unicodedata.category(ch) not in ("Cc","Cf","Zl","Zp")).strip()


def line(value):
    return " ".join(visible(value).split())


class PlainHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.chunks=[]
        self.hidden=0

    def handle_starttag(self,tag,attrs):
        if tag in {"style","script","head","template"}:self.hidden+=1
        if tag in {"br","p","div","li","tr"}:self.chunks.append("\n")

    def handle_endtag(self,tag):
        if tag in {"style","script","head","template"}:self.hidden=max(0,self.hidden-1)

    def handle_data(self,data):
        if not self.hidden:self.chunks.append(data)


def summary(msg,uid):
    sender=""
    try:
        fields=msg.get_all("from",[])
        if len(fields)==1 and len(fields[0].addresses)==1 and not fields[0].defects:
            sender=address(fields[0].addresses[0].addr_spec)
    except Exception:
        pass
    return dict(uid=uid,sender=sender,subject=line(msg["subject"]),date=line(msg["date"]))


def decode_message(data,uid,part=None):
    msg=BytesParser(policy=email.policy.default).parsebytes(data)
    plain=html=None
    files=[]
    for i,item in enumerate(msg.walk()):
        check(i<96)
        if item.get_content_maintype()=="message":raise ValueError()
        if item.is_multipart():continue
        mime=item.get_content_type()
        if not item.is_attachment() and not item.get_filename() and mime in ("text/plain","text/html"):
            if mime=="text/plain" and plain is None:plain=item
            if mime=="text/html" and html is None:html=item
            continue
        kind=next((k for k,v in MAIL_TYPES.items() if v==mime),None)
        payload=item.get_payload(decode=True) or b""
        allowed=kind is not None and 0<len(payload)<=MAX_FILE
        if part is not None and part==len(files):
            check(allowed)
            return dict(kind=kind,bytes=base64.b64encode(payload).decode("ascii"))
        files.append(dict(kind=kind if allowed else "blocked",size=len(payload)))
    check(part is None)
    text=""
    if plain is not None:text=plain.get_content()
    elif html is not None:
        parser=PlainHTML()
        parser.feed(html.get_content()[:300000])
        parser.close()
        text="".join(parser.chunks)
    return dict(**summary(msg,uid),text=visible(text,100000),truncated=len(text)>100000,files=files)


def uint(value):
    check(type(value) is int and 0<value<2**32)
    return value


def literals(reply):
    status,rows=reply
    check(status=="OK" and len(rows)<=60)
    # UID может стоять до или после литерала.
    for i,row in enumerate(rows):
        if isinstance(row,tuple):
            tail=rows[i+1] if i+1<len(rows) and isinstance(rows[i+1],bytes) else b""
            ids=re.findall(rb"\bUID ([1-9][0-9]{0,9})\b",row[0]+b" "+tail)
            check(len(ids)==1)
            yield uint(int(ids[0])),row[1]


def fetch(client,req):
    status,rows=client.select("INBOX",readonly=True)
    check(status=="OK" and len(rows)==1)
    count=int(rows[0])
    check(0<=count<2**32)
    validity=uint(int(client.response("UIDVALIDITY")[1][0]))
    if req["op"] in ("list","open"):
        offset=req.get("offset",0)
        check(type(offset) is int and 0<=offset<2**32)
        stop=max(0,count-offset)
        start=max(1,stop-19)
        items=[]
        if stop:
            result=client.fetch(f"{start}:{stop}","(UID BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)]<0.4096>)")
            for uid,raw in literals(result):
                check(len(raw)<=4096)
                try:items.append(summary(BytesParser(policy=email.policy.default).parsebytes(raw,headersonly=True),uid))
                except Exception:items.append(dict(uid=uid,subject="Повреждён заголовок",sender="",date=""))
        return dict(validity=validity,count=count,items=sorted(items,key=lambda r:-r["uid"]),offset=offset)
    check(validity==uint(req["validity"]))
    uid=uint(req["uid"])
    # Запрашиваем не более лимита плюс один байт. Усечённое письмо не выдаём.
    [(actual,raw)]=literals(client.uid("FETCH",str(uid),"(UID BODY.PEEK[]<0.8388609>)"))
    check(actual==uid and 0<len(raw)<=8*MIB)
    part=req.get("part")
    if req["op"]=="part":check(type(part) is int and 0<=part<96)
    else:check(part is None)
    return decode_message(raw,uid,part)


def compose(sender,req):
    target=address(req["to"])
    subject,text=req["subject"],req["text"]
    check(isinstance(subject,str) and 0<len(subject.strip())<=160 and len(subject)<=160 and subject==line(subject))
    check(isinstance(text,str) and len(text)<=50000 and visible(text,50000)==text.strip() and
          (text.strip() or "file" in req))
    msg=EmailMessage(policy=email.policy.SMTP)
    msg["From"]=address(sender)
    msg["To"]=target
    msg["Date"]=email.utils.format_datetime(datetime.datetime.now(datetime.timezone.utc))
    msg["Subject"]=subject
    msg["Message-ID"]="<"+secrets.token_hex(24)+"@"+sender.split("@")[1]+">"
    msg.set_content(text,charset="utf-8",cte="base64")
    if "file" in req:
        obj=req["file"]
        kind=obj["kind"]
        main,sub=MAIL_TYPES[kind].split("/")
        data=base64.b64decode(obj["bytes"],validate=True)
        check(0<len(data)<=MAX_FILE)
        msg.add_attachment(data,maintype=main,subtype=sub,filename="attachment."+kind)
    return target,msg.as_bytes()


def execute(task):
    box,req,password=task["box"],task["request"],task["password"]
    check(task["profile"]=="fast" and req["op"] in ("open","list","read","part","send"))
    sender=address(box["email"])
    host(box["smtp"])
    host(box["imap"])
    mesh_ip(box["gateway"])
    check(isinstance(password,str) and re.fullmatch(r"[ -~]{1,256}",password))
    if req["op"]=="send":
        to,packet=compose(sender,req)
        client=Submission(box)
        try:
            check(client.ehlo()[0]==250 and client.has_extn("auth"))
            client.login(sender,password)
            try:
                refused=client.sendmail(sender,[to],packet)
                check(not refused)
            except smtplib.SMTPResponseException:
                return dict(error="refused")
            except smtplib.SMTPRecipientsRefused:
                return dict(error="refused")
            except Exception:
                return dict(error="uncertain")
            return dict(accepted=True)
        finally:
            client.close()
    client=Inbox(box)
    try:
        try:client.login(sender,password)
        except imaplib.IMAP4.abort:raise
        except imaplib.IMAP4.error:return dict(error="auth")
        return fetch(client,req)
    finally:
        try:client.logout()
        except Exception:pass


def main():
    import resource
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    resource.setrlimit(resource.RLIMIT_AS,(320*MIB,320*MIB))
    resource.setrlimit(resource.RLIMIT_CPU,(20,25))
    try:
        raw=sys.stdin.buffer.read(8*MIB+1)
        check(len(raw)<=8*MIB)
        result=execute(json.loads(raw))
    except ssl.SSLError:result=dict(error="tls")
    except smtplib.SMTPAuthenticationError:result=dict(error="auth")
    except (OSError,smtplib.SMTPServerDisconnected,imaplib.IMAP4.abort):result=dict(error="route")
    except Exception:result=dict(error="invalid")
    # Не возвращаем исключения, ответы серверов и данные авторизации.
    print(json.dumps(result,ensure_ascii=True,separators=(",",":")))


if __name__=="__main__":
    main()
