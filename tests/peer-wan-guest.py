"""Клиент проверки в отдельном сетевом пространстве Ubuntu runner.

Маршрута по умолчанию нет. Два лабораторных адреса существуют только
на lo и ведут к разным закрытым службам Tor. Пиры и ключи клиент узнаёт
только из приглашения и подписанных рекомендаций быстрого профиля.
"""
import asyncio
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import secrets
import socket
import subprocess
import sys
import time
import traceback

NAT = ("11.250.179.1", "11.251.179.1")
HERE = Path(__file__).resolve().parent
LINUX = HERE.parent/"browser/tor-browser/linux"


def isolate():
    uid,gid = int(os.environ["SUDO_UID"]),int(os.environ["SUDO_GID"])
    assert __debug__ and os.geteuid()==0 and uid>0 and gid>0
    os.umask(0o077)
    # Сокеты принадлежат исходному пространству, используются только для
    # локального SOCKS теста. Никаких маршрутов к адресам публичных узлов.
    sockets = [[socket.socket() for _ in range(40)] for _ in NAT]
    libc = ctypes.CDLL(None,use_errno=True)
    assert libc.unshare(0x40000000 | 0x00020000)==0
    subprocess.run(["/usr/bin/mount","--make-rprivate","/"],check=True)
    subprocess.run(["/usr/bin/mount","-t","tmpfs","-o","size=64k,mode=755,nosuid,nodev,noexec","tmpfs","/run"],check=True)
    # После unshare старый sysfs по-прежнему описывает сеть хоста.
    # Проверка tun_flags должна видеть собственный TUN гостя.
    subprocess.run(["/usr/bin/mount","-t","sysfs","-o","ro,nosuid,nodev,noexec","sysfs","/sys"],check=True)
    ip="/usr/sbin/ip"
    subprocess.run([ip,"link","set","lo","up"],check=True)
    assert not json.loads(subprocess.check_output([ip,"-j","route","show","default"]))
    assert [r["ifname"] for r in json.loads(subprocess.check_output([ip,"-j","link"]))]==["lo"]
    for addr in NAT:
        subprocess.run([ip,"addr","add",addr+"/32","dev","lo"],check=True)
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    binary="/usr/sbin/yggdrasil"
    cfg=json.loads(subprocess.check_output([binary,"-genconf","-json"],stderr=subprocess.DEVNULL))
    cfg.update(IfName="tun0",IfMTU=1400,Peers=[],Listen=["tls://127.0.0.1:17910"],
               InterfacePeers={},AdminListen="none",MulticastInterfaces=[],NodeInfoPrivacy=True)
    key=Ed25519PrivateKey.from_private_bytes(bytes.fromhex(cfg["PrivateKey"])[:32]).public_key()
    public=key.public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw).hex()
    path=Path("/run/yggdrasil/altnet-loopback.uri")
    path.parent.mkdir()
    path.parent.chmod(0o755)
    path.write_text("tls://127.0.0.1:17910?key="+public)
    path.chmod(0o644)
    assert not Path("/etc/altnet-transport").exists() and not Path("/etc/altnet-browser/meeting-network.json").exists()
    def death():
        if libc.prctl(1,9,0,0,0)!=0 or os.getppid()==1:os._exit(1)
    proc=subprocess.Popen([binary,"-useconf"],stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL,preexec_fn=death,cwd="/")
    proc.stdin.write(json.dumps(cfg).encode())
    proc.stdin.close()
    del cfg,key
    child=os.fork()
    if child:
        for pool in sockets:
            for sock in pool:sock.close()
        try:
            _,status=os.waitpid(child,0)
        finally:
            proc.terminate()
            try:proc.wait(timeout=6)
            except subprocess.TimeoutExpired:proc.kill();proc.wait()
        os._exit(0 if status==0 else 1)
    os.setgroups([])
    os.setresgid(gid,gid,gid)
    os.setresuid(uid,uid,uid)
    assert os.geteuid()==uid and os.getegid()==gid
    death()
    for _ in range(50):
        data=json.loads(subprocess.check_output([ip,"-6","-j","address","show","up"]))
        if any(a["scope"]=="global" and not a.get("tentative") for row in data
               if row["ifname"]=="tun0" for a in row["addr_info"]):
            assert Path("/sys/class/net/tun0/tun_flags").is_file()
            return sockets
        time.sleep(.25)
    raise TimeoutError()


class Adapter:
    def __init__(self,index,host,sockets,isolation):
        assert re.fullmatch(r"[a-f0-9]{24}",isolation)
        self.isolation=isolation
        assert re.fullmatch(r"[a-z2-7]{56}\.onion",host)
        self.index,self.host,self.sockets=index,host.encode("ascii"),sockets
        self.connections=self.opened=self.failures=0
        self.closed=0
        self.on_cut=None
        self.active=0

    async def open(self):
        sock=self.sockets.pop()
        sock.setblocking(False)
        try:
            await asyncio.get_running_loop().sock_connect(sock,("127.0.0.1",19052+self.index))
            reader,writer=await asyncio.open_connection(sock=sock)
            # Внутри лаборатории используем подготовленный путь именно
            # этого входа. Для повторов после его отказа изоляция раздельна.
            if self.failures or self.opened > (1 if self.index==0 else 0):
                self.isolation=secrets.token_hex(12)
            user=self.isolation.encode("ascii")
            writer.write(b"\x05\x01\x02")
            assert await reader.readexactly(2)==b"\x05\x02"
            writer.write(b"\x01"+bytes([len(user)])+user+b"\x01x")
            assert await reader.readexactly(2)==b"\x01\x00"
            writer.write(b"\x05\x01\x00\x03"+bytes([len(self.host)])+self.host+(17907).to_bytes(2,"big"))
            assert await reader.readexactly(4)==b"\x05\x00\x00\x01"
            await reader.readexactly(6)
            return reader,writer
        except BaseException:
            sock.close()
            raise

    async def relay(self,reader,writer):
        async def pump(src,dst):
            while data:=await src.read(65536):
                dst.write(data)
                await dst.drain()
        self.connections+=1
        remote=None
        jobs=[]
        try:
            incoming,remote=await asyncio.wait_for(self.open(),18)
            self.active+=1
            self.opened+=1
            jobs=[asyncio.create_task(pump(reader,remote)),asyncio.create_task(pump(incoming,writer))]
            await asyncio.wait(jobs,return_when=asyncio.FIRST_COMPLETED)
        except (OSError,AssertionError,asyncio.TimeoutError,asyncio.IncompleteReadError):
            self.failures+=1
        finally:
            if remote:
                if not self.closed:
                    self.closed=time.monotonic()
                    if self.on_cut:self.on_cut(self.closed)
                self.active-=1
                remote.close()
            writer.close()
            for task in jobs:task.cancel()
            await asyncio.gather(*jobs,return_exceptions=True)


def send(event,**fields):
    print(json.dumps(dict(event=event,**fields)),flush=True)


async def proof(lobby,air,contact):
    member,der=lobby.known[contact]
    sock=lobby.bound(member["address"],17911)
    writer=None
    try:
        await asyncio.get_running_loop().sock_connect(sock,(member["address"],17911))
        reader,writer=await asyncio.open_connection(sock=sock,ssl=air.tls(lobby.pair,False,[der]),
            server_hostname="",ssl_handshake_timeout=10)
        assert writer.get_extra_info("ssl_object").getpeercert(binary_form=True)==der
        body=secrets.token_bytes(16384)
        writer.write(body)
        await writer.drain()
        assert await reader.readexactly(len(body))==body
    finally:
        if writer:writer.close()
        else:sock.close()


async def test(lobby,air,join,adapters,cfg,identity):
    async def configure(data):
        identity.stdin.write(json.dumps(data).encode()+b"\n")
        await identity.stdin.drain()
        account=json.loads(await identity.stdout.readline())
        await lobby.configure(account["me"],account["contacts"],account["sync"],account["own"],account["versions"])
        return account

    call=None
    async def poll(name,predicate,timeout):
        end=time.monotonic()+timeout
        sample=0
        while time.monotonic()<end:
            if call:
                call.health()
                status={}
            else:
                status=await lobby.links.status()
            pool=lobby.links.transport.fast
            assert not lobby.links.transport.current.onion and not lobby.links.transport.reserve
            if pool and pool.job.done():await pool.job
            if time.monotonic()>=sample:
                sample=time.monotonic()+12
                if call:send("signals",values=call.health())
                send("health",values=[int(timeout+time.monotonic()-end),
                    *[value for a in adapters for value in (a.connections,a.opened,a.failures,a.active)],
                    len(pool.entries) if pool else 0,len(pool.paths) if pool else 0,
                    pool.report()["online"] if pool else 0,int(bool(pool and pool.report()["ready"])),
                    pool.generation if pool else 0,sum(bool(p["last"]) for p in lobby.sync.peers.values()),
                    len(lobby.links.recommendations.selected)])
            if predicate(status,pool):return status
            await asyncio.sleep(.2)
        raise TimeoutError(name)

    async def transfer(peer):
        for _ in range(5):
            try:
                await asyncio.wait_for(proof(lobby,air,peer),14)
                return
            except (asyncio.TimeoutError,OSError,asyncio.IncompleteReadError):
                await asyncio.sleep(.5)
        raise TimeoutError("transfer")

    device=json.loads(await identity.stdout.readline())
    await configure(lobby.address(device))
    assert not lobby.known and not lobby.sync.network.catalog() and not lobby.links.operator
    assert not lobby.links.saved and not lobby.links.transport.fast
    link=cfg["link"]
    assert link.startswith(join.V2)
    _,_,owner,_,_,entries=join.decode(link)
    assert len(entries)==1 and entries[0].startswith("tls://"+NAT[0]+":17907?key=")
    primary=entries[0]
    entered=time.monotonic()
    lobby.links.redeem(link)
    status=await lobby.links.status()
    send("confirm",value=hashlib.sha256((link+"|"+status["waiting"]).encode()).hexdigest())
    status=await poll("join",lambda s,p:"ready" in s,155)
    candidate=status["ready"]
    assert candidate["owner"]==owner and not adapters[1].active
    assert await lobby.links.transport.connected()==[primary]
    accept_ms=round((time.monotonic()-entered)*1000)
    send("accepted",value=accept_ms)
    account=await configure(candidate)
    await poll("catalog",lambda s,p:s.get("joined")==owner,35)
    assert lobby.sync.network.catalog().rev==1 and lobby.links.saved==(primary,)
    peer=next(iter(lobby.sync.peers.values()))
    assert peer["id"]==owner and peer["entryTrust"]=="trusted"
    def ready(state,pool):
        if not (pool and pool.active and pool.active.attached and pool.active.uri==primary):
            return False
        return (peer["last"] and state.get("recommendations",{}).get("accepted")==1 and
                pool.report()["backup"] and len(pool.paths)==2 and all(a.active for a in adapters))
    await poll("standby",ready,165)
    pool=lobby.links.transport.fast
    spare,=lobby.links.recommendations.selected
    assert spare.startswith("tls://"+NAT[1]+":17907?key=")
    assert primary.split("=")[1]!=spare.split("=")[1] and spare not in lobby.links.saved
    assert pool.paths[spare].online and not pool.paths[spare].attached
    await transfer(owner)
    assert pool.active.uri==primary and adapters[0].active==1
    # За время контрольного обмена резерв мог заново подключиться.
    # Не начинаем звонок без повторной проверки обеих привязок.
    await poll("standby_after_transfer",ready,45)
    assert pool.paths[spare].online and not pool.paths[spare].attached
    assert pool.active.uri==primary and adapters[0].active==1 and adapters[1].active==1
    if cfg.get("video"):
        probe=runpy.run_path(str(HERE/"peer-call-probe.py"))["CallProbe"]
        call=probe(lobby,1,[account["own"],candidate["card"]])
        lobby.qa_call=call
        # Резерв мог переподключаться, пока камеры начинали передачу.
        # Без двух подтверждённых путей отказ не моделируем.
        def both_live(state,current):
            assert current is pool and current.active and current.active.uri==primary
            return (call.ready_hd() and current.report()["backup"] and current.busy
                    and adapters[0].active==1 and adapters[1].active==1)
        await poll("media",both_live,110)
        assert pool.active.uri==primary and pool.report()["backup"] and pool.busy
        assert adapters[0].active==1 and adapters[1].active
        adapters[0].on_cut=call.changed
    generation=pool.generation
    adapters[0].closed=0
    send("ready")
    await poll("promotion",lambda s,p:p is pool and p.active and p.active.uri==spare and
               p.active.attached and p.generation>generation and not adapters[0].active,95)
    cut=adapters[0].closed
    assert cut>0 and lobby.links.saved==(primary,)
    switched=time.monotonic()
    send("promoted")
    if call:
        assert call.cut==cut and pool.busy
        await poll("playback",lambda s,p:call.result(),110)
        assert pool.active.uri==spare and pool.active.attached and pool.busy
        send("media",value=call.result())
        assert await asyncio.to_thread(sys.stdin.readline)=="measured\n"
        call.health()
        assert pool.active.uri==spare and pool.active.attached and pool.busy
        await call.close()
        lobby.qa_call=call=None
    await transfer(owner)
    echoed=time.monotonic()
    # Помимо нового потока данных должен пройти новый штатный обмен карточками.
    peer["next"]=0
    lobby.sync.copy_wake.set()
    await poll("resync",lambda s,p:peer["last"]>echoed,60)
    assert lobby.links.transport.fast is pool and await lobby.links.transport.connected()==[spare]
    assert lobby.sync.network.catalog().rev==1 and not adapters[0].active
    send("timing",value=dict(switchMs=round(1000*(switched-cut)),echoMs=round(1000*(echoed-cut)),
                             bytes=16384,resumed=1))


async def main(sockets):
    cfg=json.loads(sys.stdin.readline())
    os.environ.update(HOME=os.getcwd(),TMPDIR=os.getcwd(),XDG_DATA_HOME=os.getcwd())
    sys.path.insert(0,str(LINUX))
    import contact_air as air, voice_transport as voice, join_link as join
    identity=await asyncio.create_subprocess_exec(cfg["node"],cfg["profile"],stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
    adapters=[Adapter(i,cfg["onions"][i],sockets[i],cfg["isolations"][i]) for i in range(2)]
    lobby=air.Lobby(voice)
    servers=[]
    try:
        for a,addr in zip(adapters,NAT):
            servers.append(await asyncio.start_server(a.relay,addr,17907))
        await test(lobby,air,join,adapters,cfg,identity)
    finally:
        if getattr(lobby,"qa_call",None):await lobby.qa_call.close()
        await lobby.shutdown()
        for server in servers:server.close()
        identity.stdin.close()
        if identity.returncode is None:
            try:await asyncio.wait_for(identity.wait(),3)
            except asyncio.TimeoutError:identity.kill();await identity.wait()
    assert not lobby.links and not lobby.known
    send("closed")


if __name__=="__main__":
    try:
        asyncio.run(main(isolate()))
    except Exception as exc:
        # Никаких исходных данных, адресов и текстов исключений в Actions.
        send("error",kind=type(exc).__name__,lines=[x.lineno for x in traceback.extract_tb(exc.__traceback__)[-6:]])
        sys.exit(1)
