"""Только для изолированных профилей испытательного стенда. Команды поступают через SSH."""
import asyncio
import base64
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import socket
import ssl
import struct
import subprocess
import sys
import time
from types import SimpleNamespace, FunctionType, MethodType
from copy import copy
import traceback

root=Path.cwd()
assert root.parent==Path('/dev/shm') and root.name.startswith("altnet-six.") and root.stat().st_uid==os.getuid()
assert not root.stat().st_mode&0o077
os.umask(0o077)
app=Path("/opt/altnet-browser")
sys.path.insert(0,str(app/"Browser/altnet-linux"))
import contact_sync as sync
import attachment_store as store
import network_store
from fast_replicas import FastCopies
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives import hashes
from datetime import datetime,timedelta

def emit(**row):
    print(json.dumps(row),flush=True)

def frame(info):
    body=json.dumps(info).encode()
    return struct.pack('>I',len(body))+body

def make_video():
    # Только синтетика. К службе хранения уходит обычный зашифрованный пакет.
    import document_cdr as cdr
    import tempfile
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        path=Path(tmp)/"signal.webm"
        subprocess.run(["ffmpeg","-v","error","-nostdin","-f","lavfi","-i","testsrc2=s=416x240:r=12:d=48",
                        "-f","lavfi","-i","sine=frequency=525:duration=48","-threads","2","-c:v","libvpx-vp9",
                        "-deadline","realtime","-cpu-used","7","-b:v","365k","-c:a","libopus",
                        "-metadata","title=HIDDEN_TEMP_NAME",str(path)],check=True,timeout=140)
        with path.open("rb") as source,tempfile.TemporaryFile(dir=root) as out:
            cdr.vod_build(source,out,"webm",root)
            data=out.read()
        # Дополняем исходный тестовый WebM стандартным пустым элементом Void.
        # Размер синтетического задания фиксирован правилами входа стенда.
        pad=8400001-len(data)-5
        assert pad>=0 and b"HIDDEN_TEMP_NAME" not in data
        data+=b"\xec"+struct.pack(">I",0x10000000+pad)+bytes(pad)
        return data


def codec(cfg):
    proc=subprocess.Popen(["./node","codec.cjs"],stdin=subprocess.PIPE,stdout=subprocess.PIPE)
    proc.stdin.write(frame(cfg))
    proc.stdin.flush()
    return proc

def cert():
    key=ec.generate_private_key(ec.SECP256R1())
    name=x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME,"AltNet QA")])
    now=datetime.utcnow()
    obj=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(days=1))
        .not_valid_after(now+timedelta(days=1)).sign(key,hashes.SHA256()))
    (root/"tls.key").write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    (root/"tls.pem").write_bytes(obj.public_bytes(serialization.Encoding.PEM))
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version=ssl.TLSVersion.TLSv1_3
    ctx.load_cert_chain(root/"tls.pem",root/"tls.key")
    return ctx,base64.b64encode(obj.public_bytes(serialization.Encoding.DER)).decode()

class Run:
    def __init__(self,cfg):
        self.cfg=cfg
        self.n=cfg['n']
        self.ids=cfg['ids']
        self.tags=[store.peer_key(k,k) for k in self.ids]
        self.size=cfg["size"]
        self.total=(self.size+store.CHUNK-17)//(store.CHUNK-16)
        self.wire=self.size+16*self.total
        self.address=cfg["address"]
        assert ipaddress.ip_address(self.address) in sync.MESH
        if cfg.get("wan") and self.n in (4,5):
            # На временной машине проверяются модули из checkout, без пользовательского профиля.
            assert Path(sync.__file__).resolve().parent==Path(cfg["modules"]).resolve()
        else:assert (app/'BUILD-SHA256').read_text().strip()==cfg['sha']
        store.ROOT=root/"attachments"
        network_store.STATE=root/"policy"
        network_store.STATE.mkdir(mode=0o700,exist_ok=bool(cfg.get("reopen")))
        self.clients={}
        self.servers={}
        if cfg.get("wan"):
            self.roles={1:[6],2:[7],3:[0,1],4:[2,3],5:[4,5]}[self.n]
        else:self.roles={1:[2,3,6],2:[0,1,7],3:[4,5]}[self.n]
        if cfg.get("reopen"):
            assert self.n==2 and cfg.get("rebalance")
            self.roles=[7]
        small=(2,1,0,5) if cfg.get("rebalance") else (2,1,5)
        self.members=[self.tags[i] for i in small] if cfg.get("three") else self.tags[:6]+self.tags[8:]
        if len(self.ids)==10 and self.n!=3 and not cfg.get("wan"):self.roles.append(7+self.n)
        self.misses=[]
        self.ctx,self.certificate=cert()

    def bound(self,addr,port):
        assert ipaddress.ip_address(addr) in sync.MESH
        sock=socket.socket(socket.AF_INET6,socket.SOCK_STREAM)
        sock.setblocking(False)
        sock.bind((self.address,0))
        return sock

    async def start(self):
        for k in self.roles:
            me=dict(id=self.ids[k],device=self.ids[k],certificate=self.certificate)
            conn=sync.Sync(SimpleNamespace(me=me,room=False,route_current=lambda:True,bound=self.bound))
            conn.copies=FastCopies(conn,{})
            conn.auth={}
            self.clients[k]=conn
            self.servers[k]=await asyncio.start_server(conn.receive,self.address,17908 if self.cfg.get("autonomous") and k==3 else 17908+k,ssl=self.ctx,ssl_handshake_timeout=5)
        return dict(ports={k:s.sockets[0].getsockname()[1] for k,s in self.servers.items()},pin=sync.pin(self.certificate))

    def link(self,cfg):
        self.routes=cfg["routes"]
        for k,conn in self.clients.items():
            for j in range(len(self.ids)):
                if k==j:continue
                target=self.ids[j]
                key=bytes.fromhex(cfg['pairs'][str(k)][str(j)])
                address,pin,_=self.routes[j]
                peer=dict(id=target,dev=target,key=key,own=False,route=(address,pin))
                conn.peers[target]=peer
                conn.auth[sync.b64(sync.mac(key,"peer:"+target))]=peer
        return True

    async def get(self,k,other,**req):
        # Отдельные порты на трёх ВМ. Изолируем константу PORT
        # на каждый TLS-запрос, не меняя код проверки адреса и сертификата.
        c=copy(self.clients[k])
        dial=sync.Sync.open_peer
        c.open_peer=MethodType(FunctionType(dial.__code__,dict(dial.__globals__,PORT=self.routes[other][2])),c)
        peer=c.peers[self.ids[other]]
        if "span" in req:req["batch"]=1
        for attempt in range(4):
            try:
                return await c.fetch_copy(peer,None,None,attachment=req)
            except Exception:
                if attempt==3:raise
                await asyncio.sleep(.2*(attempt+1))

    def local(self,k,other,action,payload=b"",**kw):
        return store.local(dict(profile="fast",owner=self.ids[k],issuer=self.ids[other],device=self.ids[other],action=action,**kw),payload)

    def permit(self):
        for k in self.roles:
            if k>=6:continue
            self.local(k,6,"settings",quota=1024,permanent=True,mode=2,paused=False,background=100)
            self.local(k,6,"held",automatic=True)
        return True

    async def place(self):
        import keeper_client
        c=self.clients[6]
        rows=[]
        for j in range(6):
            dial=sync.Sync.open_peer
            original=c.open_peer
            c.open_peer=MethodType(FunctionType(dial.__code__,dict(dial.__globals__,PORT=self.routes[j][2])),c)
            try:
                for attempt in range(5):
                    try:
                        reply=await keeper_client.retrieve(c.copies,c.peers[self.ids[j]],
                            dict(mode="reserveCapacity",target=self.tags[7]))
                        break
                    except (TimeoutError,OSError,asyncio.TimeoutError,asyncio.IncompleteReadError):
                        if attempt==4:raise
                        await asyncio.sleep(2)
            finally:c.open_peer=original
            data=json.loads(reply)
            assert data["room"]>0
            rows.append(data)
        for key in ("localHost","localPin"):
            assert len({r[key] for r in rows})==3 and all(rows[j][key]==rows[j+1][key] for j in (0,2,4))
        proc=codec(dict(action="place",size=self.wire,ids=self.ids,rows=rows))
        choice=json.loads(proc.stdout.readline())
        assert not proc.wait(timeout=20)
        return choice

    async def pair(self,offline):
        sources={}
        for lane,tag in enumerate(self.members):
            j=self.tags.index(tag)
            if j in offline:continue
            [row]=json.loads(await self.get(7,j,mode="index"))
            assert row["lane"]==lane and row["lanes"]==3
            if sources:assert i==row["id"] and h==row["header"]
            else:i,h=row["id"],row["header"]
            sources[lane]=j
        assert len(sources)==2
        received=await self.download(i,h,sources,3)
        if self.cfg.get("wan"):
            assert self.local(7,6,"forget",id=i)==b"ok"
            assert json.loads(self.local(7,6,"inbox"))==[]
        return received

    async def restore_wan(self,k):
        # Испорчена только тестовая роль в /dev/shm. Отправитель уже отключён.
        assert self.cfg.get("wan") and self.n==3 and k in self.roles and not self.servers
        [row]=json.loads(self.local(k,6,"held",automatic=True))
        assert row["complete"] and row["lanes"]==3
        with store.database("fast",self.ids[k]) as db:
            assert db.execute("DELETE FROM sealed WHERE id=? AND pos=13",(row["id"],)).rowcount==1
        [bad]=json.loads(self.local(k,6,"held",automatic=True))
        assert not bad["complete"] and self.local(k,6,"keep",**bad["repair"])==b"13"
        peers=[self.tags.index(t) for t in self.members if t!=self.tags[k]]
        assert sorted(j//2 for j in peers)==[1,2]
        # Восстановление выполняет fileTransfer.heal с тем же лимитом трафика, что в приложении.
        result=await self.heal(k,False)
        assert result["verified"] and result["lane"]==row["lane"] and result["bytes"]==row["size"]
        self.servers[k]=await asyncio.start_server(self.clients[k].receive,self.address,self.routes[k][2],
            ssl=self.ctx,ssl_handshake_timeout=5)
        return dict(block=13,fromRunners=len(peers),complete=True,clientRepair=result)

    def send(self):
        video=self.cfg.get("video")
        proc=codec(dict(self.cfg["crypto"],action="sendFilm" if video else "send",size=self.size))
        if video:
            assert self.size==8400001
            proc.stdin.write(make_video())
            proc.stdin.flush()
        info=json.loads(proc.stdout.readline())
        i=info["id"]
        assert self.local(6,7,"begin",size=self.wire,**info)==b"ok"
        for pos in range(0,self.total,8):
            b=proc.stdout.read(min(self.wire-pos*store.CHUNK,8*store.CHUNK))
            assert self.local(6,7,"stage",b,id=i,part=pos)==b"ok"
        assert not proc.wait(timeout=20)
        layout={"poolLanes":3} if self.cfg.get("pool") else {}
        assert self.local(6,7,"commit",id=i,helpers=self.members,automatic=True,stripe=True,**layout)==b"ok"
        return dict(id=i,blocks=self.total)

    async def deposit(self,k):
        assert k in self.roles and k<6
        if self.cfg.get("wan"):
            assert (self.n,k//2) in ((3,0),(4,1),(5,2))
        else:assert self.n in (1,2,3)
        self.local(k,6,"settings",quota=1024,mode=2,paused=False)
        self.local(k,6,"held",automatic=True)
        [item]=json.loads(await self.get(k,6,mode="offers"))
        count=3 if self.cfg.get("three") else 6
        assert item["plan"]["lane"]==self.members.index(self.tags[k]) and len(item["plan"]["hashes"])==count and item["plan"]["members"]==self.members
        assert self.local(k,6,"keep",**item)==b"0"
        size=0
        for pos in range(0,self.total,8):
            self.local(k,6,"allow",id=item["id"],automatic=True,size=min(8,self.total-pos)*store.width_of(count))
            data=await self.get(k,6,mode="pick",id=item["id"],part=pos,span=min(8,self.total-pos))
            size+=len(data)
            result=self.local(k,6,"seal",data,part=pos,id=item["id"],automatic=True)
            if pos%2048==0:emit(progress=pos,lane=k)
        assert result==b"done" and size==item["size"]
        return dict(lane=item["plan"]["lane"],bytes=size)

    async def proofs(self):
        [outgoing]=json.loads(self.local(6,7,"outbox"))
        for k in range(6):
            digest=(await self.get(6,k,mode="proof",id=outgoing["id"])).decode()
            assert outgoing["hashes"][k]==digest
        for k in range(8,len(self.ids)):
            assert await self.get(6,k,mode="proof",id=outgoing["id"])==b"standby"
        return 6

    async def close(self,roles):
        for k in roles:
            server=self.servers.pop(k)
            server.close()
            await server.wait_closed()
        return roles

    async def repair(self,k):
        [row]=json.loads(self.local(k,6,"held",automatic=True))
        assert row['complete'] and row['lanes']==6
        with store.database("fast",self.ids[k]) as db:
            assert db.execute("DELETE FROM sealed WHERE id=? AND pos=13",(row['id'],)).rowcount==1
        [bad]=json.loads(self.local(k,6,"held",automatic=True))
        assert not bad['complete'] and self.local(k,6,"keep",**bad["repair"])==b"13"
        ids=[j for j in range(6) if j!=k][:4]
        req=dict(mode="share",origin=self.tags[6],id=row['id'],part=13)
        data=b''.join([await self.get(k,j,**req) for j in ids])
        proc=codec(dict(action="repair",lost=k,ids=ids))
        value=proc.communicate(data,timeout=12)[0]
        assert not proc.returncode and self.local(k,6,"seal",value,id=row["id"],part=13,automatic=True)==b"done"
        return dict(restored=k,block=13,verified=True)

    async def standby(self,k):
        assert k>=8 and k in self.roles
        self.local(k,6,"settings",quota=1024,permanent=True,background=32,mode=2,paused=False)
        self.local(k,6,"held",automatic=True)
        [item]=json.loads(await self.get(k,6,mode="offers"))
        assert item["plan"]["lane"]==k-2 and item["plan"]["members"]==self.members
        assert self.local(k,6,"keep",**item)==b"standby"
        policy=json.loads(self.local(k,6,"usage"))
        assert policy["used"]==0 and policy["pending"]==[self.tags[6]]
        return dict(role=k-2,bytes=0)

    async def heal(self,k,resume,restart=False):
        # Оба резерва сначала независимо проверяют доступность. Разрешаем
        # запись после получения обеих заявок, чтобы воспроизвести гонку.
        wan=self.cfg.get("wan")
        assert k in self.roles and (k>=8 or (wan and k<2))
        providers=set()
        if resume:proc=self.healer
        else:proc=codec(dict(action="heal",ids=self.ids,self=k,misses=self.misses))
        while True:
            if resume:
                message=self.request
                resume=False
            else:
                message=json.loads(await asyncio.wait_for(asyncio.to_thread(proc.stdout.readline),100))
                if "healed" in message:
                    assert proc.wait(timeout=15)==0
                    self.misses=message["misses"]
                    if not message["healed"]:
                        assert not wan and len(self.misses)==1
                        return dict(waiting=True)
                    [copy]=json.loads(self.local(k,6,"held",automatic=True))
                    if wan:
                        assert copy["complete"] and sorted(j//2 for j in providers)==[1,2]
                        return dict(verified=True,lane=copy["lane"],bytes=copy["size"],sources=sorted(providers))
                    assert copy["complete"] and copy["lane"]==self.request["payload"]["replacement"]
                    policy=json.loads(self.local(k,6,"usage"))
                    assert policy["incoming"]==copy["size"]*4 and not policy["pending"]
                    return dict(verified=True,lane=copy["lane"],bytes=copy["size"],download=policy["incoming"])
                if message["key"]=="keep" and not restart and not wan:
                    self.request,self.healer=message,proc
                    return dict(chosen=message["payload"]["replacement"])
            action,who,payload=message["key"],message["peer"],message["payload"]
            if action in ("probe","share"):
                assert who!=k and who in [0,1,2,3,4,5,8,9]
                if wan and action=="share":
                    assert payload["part"]==13
                    providers.add(who)
                try:data=await self.get(k,who,mode=action,**payload)
                except (OSError,ValueError,asyncio.IncompleteReadError,asyncio.TimeoutError):
                    if action!="probe":raise
                    data=None
            else:
                assert who==6 and action in ("held","keep","allow","seal")
                data=self.local(k,6,action,base64.b64decode(message["data"],validate=True),**payload)
                if restart and action=="keep":assert data==b"8"
                if action=="seal" and k==8 and not restart and self.total>8:
                    assert payload["part"]==0 and data==b"ok"
                    proc.terminate()
                    proc.wait(timeout=10)
                    self.misses=[]
                    assert json.loads(self.local(k,6,"usage"))["pending"]==[self.tags[6]]
                    return dict(interrupted=True,savedBlocks=8)
            proc.stdin.write(frame(dict(ok=data is not None,data=base64.b64encode(data or b"").decode())))
            proc.stdin.flush()

    async def receive(self,offline):
        assert len(set(offline))==len(self.ids)-6 and all(k in range(6) for k in offline)
        providers={}
        for j in range(len(self.ids)):
            if j==7:continue
            try:rows=json.loads(await self.get(7,j,mode="index"))
            except (OSError,asyncio.TimeoutError):
                assert j==6 or j in offline
                continue
            assert j!=6 and j not in offline and len(rows)==1
            r=rows[0]
            lane=r["lane"]
            assert r["lanes"]==6 and (j==lane if j<6 else lane in offline[:2])
            assert lane not in providers
            if providers:assert r['id']==i and r['header']==h
            else:i,h=r['id'],r['header']
            providers[lane]=j
        live=sorted(providers)
        assert len(live)==4 and sorted(providers.values())==[j for j in range(6) if j not in offline]+list(range(8,len(self.ids)))
        return await self.download(i,h,providers,6)

    async def scheduled(self,proc,providers,req,schedule):
        # Код интерфейса в codec.cjs выбирает роль. Передаём ему только
        # зашифрованные ответы уже назначенных хранителей, максимум два сразу.
        assert schedule in ("fixed","sliding") and len(providers)==4
        active={}
        issued=set()
        try:
            while active or len(issued)<4:
                if not active or schedule=="sliding":
                    while len(active)<2 and len(issued)<4:
                        b=await asyncio.wait_for(asyncio.to_thread(proc.stdout.read,1),10)
                        assert len(b)==1 and b[0] in providers and b[0] not in issued
                        lane=b[0]
                        issued.add(lane)
                        active[asyncio.create_task(self.get(7,providers[lane],**req))]=lane
                ready,_=await asyncio.wait(active,return_when=asyncio.FIRST_COMPLETED)
                task=next(iter(ready))
                lane=active.pop(task)
                data=task.result()
                assert len(data)==req["span"]*store.width_of(6)
                proc.stdin.write(bytes([lane])+data)
                proc.stdin.flush()
            assert issued==set(providers)
        except BaseException:
            if proc.poll() is None:proc.kill()
            proc.wait(timeout=10)
            raise
        finally:
            for task in active:task.cancel()
            await asyncio.gather(*active,return_exceptions=True)

    async def adaptive(self,proc,providers,req):
        # 255 — ожидание ответа, старший бит в ответе — обрыв потока.
        # Повтор того же диапазона может запросить только код клиента.
        active={}
        done=set()
        try:
            while len(done)<4:
                code=await asyncio.wait_for(asyncio.to_thread(proc.stdout.read,1),40)
                assert len(code)==1
                lane=code[0]
                if lane!=255:
                    assert lane in providers and lane not in done and lane not in active.values() and len(active)<2
                    active[asyncio.create_task(self.get(7,providers[lane],**req))]=lane
                    continue
                assert active
                ready,_=await asyncio.wait(active,return_when=asyncio.FIRST_COMPLETED)
                task=next(iter(ready))
                lane=active.pop(task)
                data=task.result()
                if data is None:proc.stdin.write(bytes([lane+128]))
                else:
                    assert len(data)==req["span"]*store.width_of(6)
                    done.add(lane)
                    proc.stdin.write(bytes([lane])+data)
                proc.stdin.flush()
            assert not active and len(done)==4 and done<=set(providers)
        except BaseException:
            if proc.poll() is None:proc.kill()
            proc.wait(timeout=10)
            raise
        finally:
            for task in active:task.cancel()
            await asyncio.gather(*active,return_exceptions=True)

    async def watch(self,i,h,providers,*,cold=False):
        # Панель вызывает fileTransfer.watch. Только ввод и вывод подменены
        # короткими сообщениями стенда. Используются установленные CDR и ClamAV.
        assert sorted(providers)==list(range(6))
        proc=codec(dict(self.cfg["crypto"],action="film",cold=cold,ids=sorted(providers),id=i,size=self.size,lanes=6))
        indices=0
        missed=0
        background=None
        index_peak=0
        indexed_from_cache=False
        primed=0
        prepared=0
        indexed=None
        early=False
        worker=subprocess.Popen([sys.executable,"-IBu",str(app/"Browser/altnet-linux/document_cdr.py"),"--stream"],
                                stdin=subprocess.PIPE,stdout=subprocess.PIPE)
        active={}
        frames=[]
        fetched=set()
        before=time.monotonic()
        def step(msg,b=b""):
            worker.stdin.write(json.dumps(msg).encode()+b"\n"+b)
            worker.stdin.flush()
            binary,n=struct.unpack(">BI",worker.stdout.read(5))
            assert 0<n<=2*1024**2
            data=worker.stdout.read(n)
            assert len(data)==n and (binary or "error" not in json.loads(data))
            return data
        try:
            while True:
                command=proc.stdout.read(1)
                if not command:
                    # Никаких адресов, имён файлов, метаданных или stderr клиента в отчёте.
                    if not indexed:raise ConnectionError("video discovery")
                    if not fetched:raise ConnectionError("video first read")
                    if not frames:raise RuntimeError("video first decode")
                    raise RuntimeError("video continuation")
                op=command[0]
                if op==253:
                    assert not active and not proc.wait(timeout=10)
                    assert [f["start"] for f in frames]==[0,8,16,32,8,16]
                    assert [f["height"] for f in frames[-2:]]==[240,120]
                    assert frames[0]["blocks"]<=3 and len(fetched)<self.total
                    assert indexed and background is not None and 4<=indices-missed<=indices<=34 and 0<=primed<=2
                    if cold:assert index_peak==4 and not primed and not indexed_from_cache
                    return dict(frames=frames,verifiedHeader=True,gcm=True,verifiedClips=True,
                                early=early,indices=indices,missedIndices=missed,indexSeconds=round(indexed,3),
                                primes=primed,prepared=prepared,backgroundSeconds=round(background,3),cold=cold,indexPeak=index_peak,
                                viewerIndexSeconds=round(indexed-background,3),cached=indexed_from_cache,
                                total=self.total,read=len(fetched),positions=sorted(fetched))
                if op==250:
                    length=struct.unpack(">I",proc.stdout.read(4))[0]
                    assert length<=8*1024**2
                    msg=json.loads(proc.stdout.read(length))
                    phase=msg["phase"]
                    raw=base64.b64decode(msg["content"],validate=True)
                    if phase=="foreground":
                        assert not active and not fetched and indices==(0 if cold else 4) and not primed and background is None
                        background=0 if cold else time.monotonic()-before
                        response=b"true"
                    elif phase=="indexed":
                        assert not active and not indexed and 4<=msg["count"]<=6
                        early=msg["partial"]
                        prepared=msg["prepared"]
                        assert 0<=prepared<=primed<=2 and not fetched and background is not None
                        indexed_from_cache=not cold and indices==4 and missed==0 and not primed
                        indexed=time.monotonic()-before
                        response=b"true"
                    elif phase=="open":response=step(dict(kind="clip",receive=False,size=1))
                    elif phase=="write":response=step(dict(n=len(raw)),raw)
                    elif phase in ("poll","read"):response=step(dict(phase=phase))
                    elif phase=="close":response=b"true"
                    else:
                        assert phase=="frame" and msg["start"]<=msg["at"]<msg["end"]
                        # Декодируем в изоляции и считаем кадры изображения и звука.
                        import movie_encoder as media,tempfile
                        with tempfile.TemporaryFile(dir=root) as f:
                            f.write(raw)
                            f.seek(0)
                            cmd=media.sandbox("ffprobe")+["-count_frames","-show_entries",
                                 "stream=codec_type,height,nb_read_frames","-of","json"]+media.input_args("webm")
                            row=subprocess.run(cmd,stdin=f,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                                               preexec_fn=lambda:media.limits(65536),timeout=30,check=True)
                            streams={r["codec_type"]:r for r in json.loads(row.stdout)["streams"]}
                            video=streams["video"]
                            images=int(video["nb_read_frames"])
                            audio=int(streams["audio"]["nb_read_frames"])
                            assert images>=90 and audio>=365 and video["height"]==msg["height"]
                        frames.append(dict(start=msg["start"],height=msg["height"],images=images,audio=audio,
                                           blocks=len(fetched),seconds=round(time.monotonic()-before-indexed,3)))
                        response=b"true"
                    proc.stdin.write(struct.pack(">I",len(response))+response)
                    proc.stdin.flush()
                    continue
                if op==255:
                    assert active
                    ready,_=await asyncio.wait(active,return_when=asyncio.FIRST_COMPLETED)
                    task=next(iter(ready))
                    lane,part,span=active.pop(task)
                    data=task.result()
                    if not span and part==1:
                        assert data in (b"0",b"1") and not fetched
                        primed+=1
                        proc.stdin.write(bytes([lane])+struct.pack(">I",1)+data)
                    elif not span:
                        if data is None:
                            # Нулевая длина обозначает ошибку, а не пустой список.
                            missed+=1
                            data=b""
                        else:assert data and len(data)<=store.CHUNK
                        indices+=1
                        proc.stdin.write(bytes([lane])+struct.pack(">I",len(data))+data)
                    elif data is None:proc.stdin.write(bytes([lane+128]))
                    else:
                        assert len(data)==span*store.width_of(6)
                        fetched.update(range(part,part+span))
                        proc.stdin.write(bytes([lane])+data)
                    proc.stdin.flush()
                else:
                    lane=op
                    span,part=struct.unpack(">BH",proc.stdout.read(3))
                    listing=not span and not part
                    limit=4 if listing and all(not x[2] and not x[1] for x in active.values()) else 2
                    assert lane in providers and len(active)<limit and all(x[0]!=lane for x in active.values())
                    if listing:index_peak=max(index_peak,len(active)+1)
                    assert 0<=part<self.total and 0<=span<=min(8,self.total-part)
                    req=dict(mode="forward",id=i,origin=self.tags[6],part=part,span=span) if span else dict(mode="primeIndex" if part else "index")
                    active[asyncio.create_task(self.get(7,providers[lane],**req))]=(lane,part,span)
        finally:
            for task in active:task.cancel()
            await asyncio.gather(*active,return_exceptions=True)
            if proc.poll() is None:proc.kill()
            proc.wait(timeout=10)
            worker.stdin.close()
            try:worker.wait(timeout=8)
            except subprocess.TimeoutExpired:worker.kill();worker.wait()

    async def pipeline(self,proc,providers,i):
        active={}
        spans=[]
        requested={}
        completed={}
        pos=0
        try:
            while True:
                out=await asyncio.wait_for(asyncio.to_thread(proc.stdout.read,1),50)
                assert len(out)==1
                op=out[0]
                if op==253:
                    assert not active and pos==self.total and not requested and not completed
                    assert not proc.wait(timeout=20)
                    return spans
                if op==254:
                    span=int.from_bytes(proc.stdout.read(1),"big")
                    assert requested.pop(pos)==span and len(completed.pop(pos))==4
                    size=min(self.wire-pos*store.CHUNK,span*store.CHUNK)
                    data=proc.stdout.read(size)
                    assert len(data)==size
                    assert self.local(7,6,"append",data,id=i,part=pos)==b"ok"
                    pos+=span
                    spans.append(span)
                    emit(progress=pos,lane="reader")
                elif op==255:
                    assert active
                    ready,_=await asyncio.wait(active,return_when=asyncio.FIRST_COMPLETED)
                    task=next(iter(ready))
                    lane,part=active.pop(task)
                    data=task.result()
                    if data is None:proc.stdin.write(bytes([lane+128]))
                    else:
                        assert len(data)==requested[part]*store.width_of(6)
                        completed[part].add(lane)
                        proc.stdin.write(bytes([lane])+data)
                    proc.stdin.flush()
                else:
                    lane=op
                    span,part=struct.unpack(">BH",proc.stdout.read(3))
                    assert lane in providers and len(active)<2 and all(x[0]!=lane for x in active.values())
                    assert pos<=part<self.total and 1<=span<=min(8,self.total-part)
                    if part not in requested:
                        assert part==pos+sum(requested.values()) and len(requested)<2
                        requested[part]=span
                        completed[part]=set()
                    assert span==requested[part] and lane not in completed[part]
                    req=dict(mode="forward",id=i,origin=self.tags[6],part=part,span=span)
                    active[asyncio.create_task(self.get(7,providers[lane],**req))]=(lane,part)
        except BaseException:
            if proc.poll() is None:proc.kill()
            proc.wait(timeout=10)
            raise
        finally:
            for task in active:task.cancel()
            await asyncio.gather(*active,return_exceptions=True)

    async def download(self,i,h,providers,lanes,schedule=None):
        live=sorted(providers)
        proc=codec(dict(self.cfg['crypto'],action="receive",ids=live,id=i,header=h,size=self.size,lanes=lanes,schedule=schedule))
        self.local(7,6,"start",id=i,header=h)
        if schedule=="pipeline":
            assert len(live)==lanes==6
            spans=await self.pipeline(proc,providers,i)
            return dict(bytes=self.size,blocks=self.total,receivedFrom=live,providers=providers,
                        sha256=True,gcm=True,verifiedHeader=True,spans=spans)
        pos=0
        spans=[]
        while pos<self.total:
            req=dict(mode="forward",id=i,origin=self.tags[6],part=pos,span=min(8,self.total-pos))
            if schedule in ("adaptive","routes"):
                assert lanes==6 and len(live)==(6 if schedule=="routes" else 4)
                span=int.from_bytes(proc.stdout.read(1),"big")
                assert 1<=span<=min(8,self.total-pos)
                req["span"]=span
                spans.append(span)
                await self.adaptive(proc,providers,req)
            elif schedule:
                await self.scheduled(proc,providers,req,schedule)
            else:
                blocks=await asyncio.gather(*(self.get(7,providers[k],**req) for k in live))
                for b in blocks:
                    assert len(b)==req["span"]*store.width_of(lanes)
                    proc.stdin.write(b)
                proc.stdin.flush()
            size=min(self.wire-pos*store.CHUNK,req["span"]*store.CHUNK)
            data=proc.stdout.read(size)
            assert len(data)==size
            assert self.local(7,6,"append",data,id=i,part=pos)==b"ok"
            if spans or pos%2048==0:emit(progress=pos,lane="reader")
            pos+=req["span"]
        assert proc.stdout.read(2)==b"OK" and not proc.wait(timeout=20)
        return dict(bytes=self.size,blocks=self.total,receivedFrom=live,providers=providers,sha256=True,gcm=True,verifiedHeader=True,**({"spans":spans} if spans else {}))

async def main():
    settings=json.loads(sys.stdin.readline())
    if settings.get("keeper"):
        sys.path.append(str(root))
        from offline import Offline
        class KeeperRun(Offline,Run):pass
        lab=KeeperRun(settings)
    else:lab=Run(settings)
    emit(result=await lab.start())
    while True:
        line=await asyncio.to_thread(sys.stdin.readline)
        if not line:break
        cfg=json.loads(line)
        cmd=cfg["cmd"]
        if cmd=="link":result=lab.link(cfg)
        elif cmd=="permit":result=lab.permit()
        elif cmd=="place":result=await lab.place()
        elif cmd=="members":
            lab.members=[lab.tags[j] for j in cfg["picks"]]
            result=True
        elif cmd=="pair":result=await lab.pair(cfg["offline"])
        elif cmd=="restore-wan":result=await lab.restore_wan(cfg["k"])
        elif cmd=="send":result=lab.send()
        elif cmd=="deposit":result=await lab.deposit(cfg["k"])
        elif cmd=="standby":result=await lab.standby(cfg["k"])
        elif cmd in ("heal","finishRepair"):result=await lab.heal(cfg["k"],cmd=="finishRepair")
        elif cmd=="restartRepair":result=await lab.heal(cfg["k"],False,True)
        elif cmd=="enroll":result=await lab.enroll(cfg["k"],cfg.get("grant"))
        elif cmd=="learn":result=await lab.learn(cfg["k"],cfg["other"])
        elif cmd=="recovered":result=await lab.recovered()
        elif cmd=="extra":result=lab.extra()
        elif cmd=="intake":result=await lab.intake(cfg["verify"])
        elif cmd=="publish":result=await lab.publish(cfg["k"],cfg["grant"])
        elif cmd=="announce":result=await lab.announce()
        elif cmd=="denied":result=await lab.denied()
        elif cmd=="proofs":result=await lab.proofs()
        elif cmd=="repair":result=await lab.repair(cfg["k"])
        elif cmd=="stop":result=await lab.close(cfg["roles"])
        elif cmd=="receive":result=await lab.receive(cfg["offline"])
        elif cmd=="finish":
            await lab.close(list(lab.servers))
            emit(result=True)
            return
        else:raise ValueError()
        emit(result=result)

if __name__=="__main__":
    try:asyncio.run(main())
    except Exception as e:
        emit(error=type(e).__name__,where=[[Path(r.filename).name,r.lineno] for r in traceback.extract_tb(e.__traceback__)[-6:]])
        sys.exit(1)
