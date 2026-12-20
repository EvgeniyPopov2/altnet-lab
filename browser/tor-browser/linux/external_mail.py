"""Одна явная операция внешней почты. Только Yggdrasil, затем TLS до провайдера."""
import base64
import datetime
import email.policy
import email.utils
import hashlib
import time
import http.client
import urllib.parse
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


def mail_tls():
    context=ssl.create_default_context(cafile="/etc/ssl/certs/ca-certificates.crt")
    context.minimum_version=ssl.TLSVersion.TLSv1_2
    context.hostname_checks_common_name=False
    return context


def connect_via(gateway,kind,hostname):
    check(kind in ("smtp","imap","oauth","submission"))
    target=mesh_ip(gateway)
    hostname=host(hostname)
    context=mail_tls()
    raw=mesh_socket()
    try:
        check(raw.getsockname()[0]!=target)
        raw.connect((target,PORT))
        check(str(ipaddress.IPv6Address(raw.getpeername()[0]))==target)
        raw.sendall(("AM1 "+kind+" "+hostname+"\n").encode("ascii"))
        if raw.recv(1)!=b"+":raise ConnectionError()
        if kind=='submission':return raw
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


GOOGLE_SCOPE="https://mail.google.com/"
YANDEX_SCOPE="mail:imap_full mail:smtp"
MS_HOST="login.microsoftonline.com"
MS_SCOPES="https://outlook.office.com/IMAP.AccessAsUser.All https://outlook.office.com/SMTP.Send"


def provider(box):
    # Список назначений фиксирован отдельно от ответов сервера авторизации.
    mode=box.get("auth","password")
    if mode=="password":return None
    client=box["clientId"]
    check(isinstance(client,str) and re.fullmatch(r"[a-zA-Z0-9._-]{3,128}",client))
    if mode=="gmail":
        check(re.fullmatch(r"[0-9]+(?:-[a-zA-Z0-9_-]+)?\.apps\.googleusercontent\.com",client))
        check(box["imap"]=="imap.gmail.com" and box["smtp"]=="smtp.gmail.com")
        return ("oauth2.googleapis.com",None,"/token",(),GOOGLE_SCOPE)
    if mode=="yandex":
        check(re.fullmatch(r"[a-f0-9]{32}",client))
        check(box["imap"]=="imap.yandex.com" and box["smtp"]=="smtp.yandex.com")
        return ("oauth.yandex.ru","/device/code","/token",("https://oauth.yandex.ru/device",),YANDEX_SCOPE)
    if mode=="microsoft":
        check(re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}",client))
        check(box["imap"]=="outlook.office365.com" and box["smtp"] in ("smtp.office365.com","smtp-mail.outlook.com"))
        return (MS_HOST,"/common/oauth2/v2.0/devicecode","/common/oauth2/v2.0/token",
                ("https://microsoft.com/devicelogin","https://www.microsoft.com/devicelogin"),MS_SCOPES)
    check(mode=="domain")
    domain=address(box["email"]).split("@")[1].lower()
    check(box["imap"]=="imap."+domain and box["smtp"]=="smtp."+domain)
    name=host("id."+domain)
    return (name,"/oauth2/device_authorization","/oauth2/token",("https://"+name+"/activate",),"imap smtp")


class IdentityConnection(http.client.HTTPConnection):
    def __init__(self,box,name):
        self.gateway=box["gateway"]
        super().__init__(name,443,timeout=12)

    def connect(self):
        self.sock=connect_via(self.gateway,"oauth",self.host)


def token_result(data,mode):
    # Некоторые долгоживущие токены Яндекса выходят за пределы 32 бит.
    expiry=data.get("expires_in",610) if mode=="yandex" else data["expires_in"]
    check(type(expiry) is int and 15<expiry<2**63)
    check(data["token_type"].lower()=="bearer")
    if mode in ("gmail","yandex") and "scope" in data:
        expected=GOOGLE_SCOPE if mode=="gmail" else YANDEX_SCOPE
        check(set(data["scope"].split())==set(expected.split()))
    # Никогда не передаём refresh_token, id_token или произвольные поля сервера.
    return dict(token=bearer(data["access_token"]),expires=min(600,expiry-10))


def identity_post(box,path,fields):
    conn=IdentityConnection(box,provider(box)[0])
    try:
        conn.request("POST",path,urllib.parse.urlencode(fields).encode("ascii"),
                     {"Content-Type":"application/x-www-form-urlencoded","Accept":"application/json","Connection":"close"})
        res=conn.getresponse()
        check(res.status in (200,400,401,403) and res.headers.get_content_type()=="application/json")
        raw=res.read(65537)
        check(len(raw)<=65536)
        data=json.loads(raw)
        check(isinstance(data,dict))
        if res.status!=200 or "error" in data:
            return {"error":data.get("error","denied")}
        return data
    finally:conn.close()


def client_secret(req):
    # Только из отдельного диалога родительского процесса, через stdin.
    value=req["clientSecret"]
    check(isinstance(value,str) and re.fullmatch(r"[!-~]{8,512}",value))
    return value


def authorize(box,req):
    _,begin,poll,sites,scope=provider(box)
    mode=box["auth"]
    if mode=="gmail":
        check(req["op"]=="authorize")
        return google_desktop(box,client_secret(req) if req.get("clientSecret") else None)
    start=req["op"]=="authorize"
    fields={"client_id":box["clientId"]}
    if start:fields["scope"]=scope
    else:
        device=req["device"]
        check(isinstance(device,str) and re.fullmatch(r"[!-~]{8,4096}",device))
        if mode=="yandex":
            fields.update(grant_type="device_code",code=device,client_secret=client_secret(req))
        else:
            fields.update(grant_type="urn:ietf:params:oauth:grant-type:device_code",device_code=device)
    data=identity_post(box,begin if start else poll,fields)
    if "error" in data:
        if not start and data["error"] in ("authorization_pending","slow_down"):
            return dict(wait=data["error"])
        return dict(error="denied")
    if not start:return token_result(data,mode)
    interval=uint(data.get("interval",5))
    site=data["verification_url" if mode=="yandex" else "verification_uri"]
    # Яндекс также возвращает короткую ссылку. Не следуем редиректам
    # и показываем пользователю только закреплённый адрес входа.
    if mode=="yandex" and site=="https://ya.ru/device":
        site="https://oauth.yandex.ru/device"
    check(interval<=60 and site in sites)
    check(re.fullmatch(r"[!-~]{8,4096}",data["device_code"]) and
          re.fullmatch(r"[a-zA-Z0-9-]{4,24}",data["user_code"]))
    return dict(device=data["device_code"],code=data["user_code"],site=site,
                expires=min(600,uint(data["expires_in"])),interval=interval)


def google_prompt(url):
    # Отдельная строка для привилегированного диалога. Веб-страница не получает URL.
    print(json.dumps({"google":url}),flush=True)


def google_callback(peer,authority,state,deadline):
    buf=bytearray()
    while b"\r\n\r\n" not in buf:
        peer.settimeout(max(0.01,min(2,deadline-time.monotonic())))
        chunk=peer.recv(2048)
        check(chunk and time.monotonic()<deadline)
        buf.extend(chunk)
        check(len(buf)<=16384)
    head,rest=buf.split(b"\r\n\r\n",1)
    first,*headers=head.decode("ascii").split("\r\n")
    check(not rest and re.fullmatch(r"GET /\?[!-~]{1,8192} HTTP/1\.[01]",first))
    hosts=[]
    for line in headers:
        key,sep,value=line.partition(":")
        check(sep and re.fullmatch(r"[A-Za-z0-9_-]+",key))
        if key.lower()=="host":hosts.append(value.strip())
    check(hosts==[authority])
    args=urllib.parse.parse_qs(first.split(" ")[1][2:],keep_blank_values=True,max_num_fields=24)
    check(all(len(x)==1 for x in args.values()) and
          secrets.compare_digest(args["state"][0],state) and
          args.get("iss",["https://accounts.google.com"])==["https://accounts.google.com"])
    check(("code" in args)!=("error" in args))
    if "error" in args:return ""
    code=args["code"][0]
    check(re.fullmatch(r"[!-~]{1,4096}",code))
    return code


def google_desktop(box,secret):
    verifier=secrets.token_urlsafe(48)
    challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode()
    state=secrets.token_urlsafe(32)
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1",0))
        listener.listen(4)
        authority="127.0.0.1:"+str(listener.getsockname()[1])
        redirect="http://"+authority+"/"
        params=dict(response_type="code",access_type="online",client_id=box["clientId"],
                    scope=GOOGLE_SCOPE,redirect_uri=redirect,state=state,
                    code_challenge=challenge,code_challenge_method="S256",prompt="select_account")
        deadline=time.monotonic()+300
        google_prompt("https://accounts.google.com/o/oauth2/v2/auth?"+urllib.parse.urlencode(params))
        while True:
            remain=deadline-time.monotonic()
            if remain<=0:return dict(error="expired")
            listener.settimeout(remain)
            try:peer,_=listener.accept()
            except TimeoutError:return dict(error="expired")
            with peer:
                try:code=google_callback(peer,authority,state,deadline)
                except (KeyError,TypeError,ValueError,OSError):code=None
                status=b"400 Bad Request" if code is None else b"200 OK"
                try:
                    peer.sendall(b"HTTP/1.1 "+status+b"\r\nConnection: close\r\nCache-Control: no-store\r\n"
                                 b"Content-Security-Policy: default-src 'none'; frame-ancestors 'none'\r\n"
                                 b"Referrer-Policy: no-referrer\r\nContent-Type: text/plain; charset=UTF-8\r\n\r\n"
                                 +("Вернитесь в AltNet." if code is not None else "Invalid request").encode())
                except OSError:pass
                if code is not None:break
    if not code:return dict(error="denied")
    fields=dict(grant_type="authorization_code",code=code,client_id=box["clientId"],
                code_verifier=verifier,redirect_uri=redirect)
    if secret:fields["client_secret"]=secret
    data=identity_post(box,"/token",fields)
    return dict(error="denied") if "error" in data else token_result(data,"gmail")


def bearer(value):
    check(isinstance(value,str) and re.fullmatch(r"[A-Za-z0-9._~+/-]{8,16384}=*",value) and len(value)<=16384)
    return value


def xoauth(user,token):
    return "user="+address(user)+"\x01auth=Bearer "+bearer(token)+"\x01\x01"


class SecureSubmission(Submission):
    # До STARTTLS разрешены только приветствие и переход на TLS.
    def __init__(self,box):
        self.gateway=box["gateway"]
        smtplib.SMTP.__init__(self,box["smtp"],587,local_hostname="mail.invalid",timeout=12)
        try:
            if self.ehlo()[0]!=250 or not self.has_extn("starttls"):raise ssl.SSLError()
            try:self.starttls(context=mail_tls())
            except smtplib.SMTPException as exc:raise ssl.SSLError() from exc
        except BaseException:
            self.close()
            raise

    def _get_socket(self,host,port,timeout):
        check(port==587)
        return connect_via(self.gateway,"submission",host)


def login_imap(client,sender,secret,oauth):
    if not oauth:return client.login(sender,secret)
    if oauth=="yandex" and client.host=="imap.yandex.com":
        # Яндекс требует SASL initial response в той же строке, но не объявляет XOAUTH2.
        initial=base64.b64encode(xoauth(sender,secret).encode("ascii"))
        status,data=client._simple_command("AUTHENTICATE","XOAUTH2",initial)
        if status!="OK":raise imaplib.IMAP4.error()
        client.state="AUTH"
        return status,data
    if "AUTH=XOAUTH2" not in client.capabilities:raise imaplib.IMAP4.error()
    token=iter([xoauth(sender,secret).encode("ascii"),b""])
    return client.authenticate("XOAUTH2",lambda _:next(token,None))


def login_smtp(client,sender,secret,oauth):
    check(client.ehlo()[0]==250 and client.has_extn("auth"))
    if not oauth:return client.login(sender,secret)
    check("XOAUTH2" in client.esmtp_features["auth"].upper().split())
    client.auth("XOAUTH2",lambda challenge=None:xoauth(sender,secret) if challenge is None else "")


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
    return dict(**screen_header(msg,uid),text=visible(text,100000),truncated=len(text)>100000,files=files)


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


def utf7_name(label):
    check(isinstance(label,str) and 0<len(label)<=100 and label==line(label))
    result=""
    for segment in re.findall(r"[ -~]+|[^ -~]+",label):
        if segment.isascii():result+=segment.replace("&","&-")
        else:result+="&"+base64.b64encode(segment.encode("utf-16-be")).decode().rstrip("=").replace("/",",")+"-"
    return wire_name(result)


def wire_name(name):
    check(isinstance(name,str) and re.fullmatch(r"[ -~]{1,512}",name))
    return name


def human_name(name):
    def decode(match):
        if not match[1]:return "&"
        code=match[1].replace(",","/")
        return base64.b64decode(code+"="*(-len(code)%4),validate=True).decode("utf-16-be")
    return line(re.sub(r"&([A-Za-z0-9+,]*)-",decode,name))


def quoted(name):
    return '"'+wire_name(name).replace("\\","\\\\").replace('"','\\"')+'"'


def folders(client):
    status,rows=client.list('""','"*"')
    check(status=="OK" and len(rows)<=4096)
    result={"INBOX":dict(key="INBOX",label="Входящие",kind="inbox")}
    for row in rows:
        try:
            if isinstance(row,tuple):
                row=re.sub(rb'\{\d+\}$',b'',row[0])+quoted(row[1].decode("ascii")).encode("ascii")
            if not row or len(row)>2048:continue
            parts=re.fullmatch(rb'\(([^)]*)\) (?:NIL|"(?:\\.|[^"\\])*") (.+)',row)
            if not parts:continue
            flags=parts[1].decode("ascii").lower().split()
            if "\\noselect" in flags or "\\nonexistent" in flags:continue
            key=parts[2].decode("ascii")
            if key.startswith('"') and key.endswith('"'):key=re.sub(r'\\(["\\])',r'\1',key[1:-1])
            wire_name(key)
            if key.upper()=="INBOX":continue
            label=human_name(key)
            if not label:continue
            kind=next((k for k in ("sent","drafts","junk","trash","archive","all","flagged") if "\\"+k in flags),"folder")
            result[key]=dict(key=key,label=label,kind=kind)
        except (ValueError,TypeError,UnicodeError):continue
    return list(result.values())


def screen_header(msg,uid):
    data=summary(msg,uid)
    hints=[]
    if not data["sender"]:hints.append("Неоднозначный отправитель")
    if line(msg["X-Spam-Flag"]).upper()=="YES" or re.match(r"yes\b",line(msg["X-Spam-Status"]),re.I):
        hints.append("Пометка антиспама сервера")
    if re.search(r"\bdmarc=fail\b",line(msg["Authentication-Results"]),re.I):
        hints.append("В заголовке указан отказ DMARC")
    if re.search(r"(?:срочно|немедленно|urgent|immediately).{0,55}(?:парол|карт[ыу]|password|verify|кошел)|"
                 r"(?:вы выиграли|you have won).{0,55}(?:приз|лотере|prize|lottery)",data["subject"],re.I):
        hints.append("Подозрительная тема")
    return dict(**data,hints=hints)


def fetch(client,req):
    op=req["op"]
    if op=="create":
        name=utf7_name(req["label"])
        check(name.upper()!="INBOX" and client.create(quoted(name))[0]=="OK")
        try:return {"created":True,"folders":folders(client)}
        except Exception:return {"created":True}
    key=wire_name(req.get("folder","INBOX"))
    status,rows=client.select(quoted(key),readonly=op!="move")
    check(status=="OK" and len(rows)==1)
    count=int(rows[0])
    check(0<=count<2**32)
    validity=uint(int(client.response("UIDVALIDITY")[1][0]))
    if op in ("list","open"):
        offset=req.get("offset",0)
        query=req.get("query","")
        check(type(offset) is int and 0<=offset<2**32)
        check(isinstance(query,str) and len(query)<=150 and line(query)==query)
        ids=None
        if query:
            # Буквальный UTF-8, без подстановки строки в синтаксис IMAP.
            client.literal=query.encode("utf8")
            status,raw=client.uid("SEARCH","CHARSET","UTF-8","TEXT")
            if status!="OK":return dict(error="search")
            check(len(raw)==1 and len(raw[0] or b"")<=2*MIB)
            ids=sorted({uint(int(num)) for num in (raw[0] or b"").split()})
            count=len(ids)
        if offset>=count:offset=0
        stop=max(0,count-offset)
        start=max(1,stop-19)
        items=[]
        if stop:
            headers="(UID BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE X-SPAM-FLAG X-SPAM-STATUS AUTHENTICATION-RESULTS)]<0.4096>)"
            if ids is None:result=client.fetch(f"{start}:{stop}",headers)
            else:
                chunk=ids[start-1:stop]
                result=client.uid("FETCH",",".join(map(str,chunk)),headers)
            for uid,raw in literals(result):
                check(len(raw)<=4096 and (ids is None or uid in chunk))
                try:items.append(screen_header(BytesParser(policy=email.policy.default).parsebytes(raw,headersonly=True),uid))
                except Exception:items.append(dict(uid=uid,subject="Повреждён заголовок",sender="",date="",hints=["Повреждён заголовок"]))
        data=dict(validity=validity,count=count,items=sorted(items,key=lambda r:-r["uid"]),offset=offset,
                  folder=key,query=query,move="MOVE" in client.capabilities)
        if op=="open" or req.get("refresh"):
            data["folders"]=folders(client)
        return data
    check(validity==uint(req["validity"]))
    uid=uint(req["uid"])
    if op=="move":
        dest=wire_name(req["dest"])
        check(key!=dest and "MOVE" in client.capabilities)
        check(client.uid("MOVE",str(uid),quoted(dest))[0]=="OK")
        return dict(moved=True)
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
    box,req,password=task["box"],task["request"],task.get("password","")
    check(task["profile"]=="fast" and req["op"] in ("open","list","read","part","send","move","create","authorize","poll"))
    sender=address(box["email"])
    host(box["smtp"])
    host(box["imap"])
    mesh_ip(box["gateway"])
    oauth=box["auth"] if provider(box) is not None else None
    if req["op"] in ("authorize","poll"):
        check(oauth and not password)
        return authorize(box,req)
    if oauth:bearer(password)
    else:check(isinstance(password,str) and re.fullmatch(r"[ -~]{1,256}",password))
    if req["op"]=="send":
        to,packet=compose(sender,req)
        folder=req.get("sentFolder")
        if folder:quoted(folder)
        client=SecureSubmission(box) if oauth in ("microsoft","domain") else Submission(box)
        try:
            login_smtp(client,sender,password,oauth)
            try:
                refused=client.sendmail(sender,[to],packet)
                check(not refused)
            except smtplib.SMTPResponseException:
                return dict(error="refused")
            except smtplib.SMTPRecipientsRefused:
                return dict(error="refused")
            except Exception:
                return dict(error="uncertain")
        finally:client.close()
        # SMTP уже принял письмо. Сбой APPEND нельзя трактовать как отказ отправки.
        copied=False
        if folder:
            try:
                incoming=Inbox(box)
                try:
                    login_imap(incoming,sender,password,oauth)
                    copied=incoming.append(quoted(folder),r"(\Seen)",None,packet)[0]=="OK"
                finally:incoming.shutdown()
            except Exception:pass
        return dict(accepted=True,copied=copied)
    client=Inbox(box)
    try:
        try:login_imap(client,sender,password,oauth)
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
