"""Одноразовый хранитель GitHub Actions. Работает только с искусственными контактами."""
import asyncio
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile
import traceback
from contextlib import ExitStack

HERE=Path(__file__).resolve().parent
LINUX=HERE.parent/"browser/tor-browser/linux"
SCRIPTS=HERE.parent/"scripts"
exchange=runpy.run_path(str(HERE/"external-air-guest.py"))["exchange"]


def stage(name):
    print("AltNet QA",name,flush=True)


def modules():
    h=hashlib.sha256()
    for name in ("contact_sync","fast_replicas","network_store","attachment_store","keeper_client","keeper_service",
                 "replica_car","bridge_route","site_onion"):
        src=(SCRIPTS if name in ("bridge_route","site_onion") else LINUX)/(name+".py")
        h.update(hashlib.sha256(src.read_bytes().replace(b"\r\n",b"\n")).digest())
    return h.hexdigest()


async def run(cfg,root,stack):
    six=cfg.get("duty") is True and cfg.get("six") is True
    assert cfg["code"]==modules() and cfg["n"] in range(4,10 if six else 6)
    auth=root/"auth"
    auth.mkdir(mode=0o700)
    for i,entry in enumerate((cfg,cfg["backup"])):
        assert re.fullmatch("[A-Z2-7]{52}",entry["auth"]) and re.fullmatch("[a-f0-9]{64}",entry["key"])
        assert re.fullmatch(r"[a-z2-7]{56}\.onion",entry["onion"])
        (auth/f"qa{i}.auth_private").write_text(entry["onion"][:-6]+":descriptor:x25519:"+entry["auth"]+"\n")
    assert cfg["backup"]["key"]!=cfg["key"]
    binary=Path(os.environ["RUNNER_TEMP"])/"keeper-deps/usr/sbin"
    stage("starting isolated Tor")
    # Два локальных входа в один Tor. Yggdrasil получает разные адреса
    # SOCKS даже для двух закрытых точек на одном и том же компьютере.
    (root/"torrc").write_text("ClientOnly 1\nSocksPort 127.0.0.1:19050\nSocksPort 127.0.0.1:19051\n")
    tor=subprocess.Popen([str(binary/"tor"),"-f",str(root/"torrc"),"--DataDirectory",str(root/"tor"),
            "--ClientOnionAuthDir",str(auth)],
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    def end():
        tor.terminate()
        try:tor.wait(timeout=10)
        except subprocess.TimeoutExpired:tor.kill();tor.wait()
    stack.callback(end)
    paths=[dict(entry,control_port=19050) for entry in (cfg,cfg["backup"])]
    async def slot(name,value=None,timeout=360):
        deadline=asyncio.get_running_loop().time()+timeout
        while (left:=deadline-asyncio.get_running_loop().time())>0:
            assert tor.poll() is None
            try:return await asyncio.to_thread(exchange,paths[0],name,value,min(left,35))
            except RuntimeError:paths.reverse()
        raise TimeoutError()
    await asyncio.sleep(2)
    if tor.poll() is not None:raise RuntimeError()
    job=await slot("config")
    stage("authenticated control channel")
    # Сначала пробуем вход, который уже ответил на запрос конфигурации.
    # Ключи обоих пиров остаются привязаны к своим адресам.
    routes=[f"socks://127.0.0.1:{19050+i}/"+p["onion"]+":17907?key="+p["key"] for i,p in enumerate(paths)]
    assert set(job)=={"ids","size"} and len(job["ids"]) in ((10,11) if six else (8,))
    large=six and len(job["ids"])==10 and job["size"] in (32*1024**2+1,64*1024**2+1)
    assert type(job["size"]) is int and (large or 8*1024**2<=job["size"]<=16*1024**2)
    assert all(re.fullmatch("[a-f0-9]{64}",v) for v in job["ids"])
    assert not Path("/sys/class/net/tun0").exists()
    ygg=str(binary/"yggdrasil")
    conf=json.loads(subprocess.check_output([ygg,"-genconf","-json"],stderr=subprocess.DEVNULL))
    conf.update(IfName="tun0",AdminListen="none",Listen=[],MulticastInterfaces=[],InterfacePeers={},
        NodeInfoPrivacy=True,IfMTU=1400,Peers=routes)
    # Временный процесс, без установки службы и без открытых входящих портов.
    unit="altnet-keeper-qa-"+str(os.getpid())
    proc=subprocess.Popen(["sudo","-n","systemd-run","--unit="+unit,"--quiet","--pipe","--collect",
             "--property=RuntimeMaxSec="+("5300" if large else "2440" if six else "1700"),ygg,"-useconf"],stdin=subprocess.PIPE,
             stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    def stop():
        if proc.poll() is None:
            subprocess.run(["sudo","-n","systemctl","stop",unit],timeout=30,check=True)
            proc.wait(timeout=20)
    stack.callback(stop)
    proc.stdin.write(json.dumps(conf).encode())
    proc.stdin.close()
    for _ in range(40):
        await asyncio.sleep(.5)
        assert proc.poll() is None
        if Path("/sys/class/net/tun0").exists():
            net=json.loads(subprocess.check_output(["ip","-6","-j","address","show","dev","tun0"]))
            ips=[a["local"] for a in net[0]["addr_info"] if a["scope"]=="global" and not a.get("tentative")]
            if len(ips)==1:break
    else:raise TimeoutError()
    ip=ips[0]
    assert ipaddress.ip_address(ip) in ipaddress.ip_network("200::/8")
    def count(k):return int(Path("/sys/class/net/tun0/statistics/"+k+"_bytes").read_text())
    rx,tx=count("rx"),count("tx")
    if cfg.get("duty") is True:
        task=runpy.run_path(str(HERE/"keeper-duty-ubuntu.py"))
        await task["serve"](root,ip,slot,lambda k:count(k)-(rx if k=="rx" else tx),six=six,lane=cfg["n"]-4,large=large)
        stop()
        assert not Path("/sys/class/net/tun0").exists()
        assert await slot("closed",True)
        stage("share served, isolated mesh stopped")
        return
    sys.path[:0]=[str(LINUX),str(SCRIPTS)]
    worker=runpy.run_path(str(HERE/"attachment-six-lab.py"))
    lab=worker["Run"](dict(job,wan=True,n=cfg["n"],modules=str(LINUX),address=ip,three=True))
    info=await lab.start()
    try:
        assert await slot("hello",dict(ip=ip,pin=info["pin"]))
        link=await slot("link")
        assert lab.link(link)
        # Проверяем именно аутентифицированный ответ отправителя по Yggdrasil.
        stage("contact routes loaded")
        for _ in range(12):
            try:
                assert json.loads(await lab.get(lab.roles[0],6,mode="offers"))==[]
                break
            except (OSError,ValueError,asyncio.TimeoutError,asyncio.IncompleteReadError):
                await asyncio.sleep(2)
        else:raise TimeoutError()
        assert lab.permit() and await slot("ready",True)
        stage("Yggdrasil verified, TLS peer confirmed")
        # Как и открытый клиент, продлеваем согласие только на время ожидания.
        pending=asyncio.create_task(slot("take",timeout=550))
        while not pending.done():
            await asyncio.wait([pending],timeout=45)
            if not pending.done():assert lab.permit()
        picks=await pending
        assert sorted(k//2 for k in picks)==[0,1,2]
        lab.members=[lab.tags[k] for k in picks]
        [mine]=[k for k in picks if k in lab.roles]
        result=await lab.deposit(mine)
        assert count("rx")-rx>=result["bytes"]
        assert await slot("stored",result)
        stage("encrypted share verified, bytes "+str(result["bytes"]))
        assert await slot("finish",timeout=600)
        assert proc.poll() is None and count("tx")-tx>=result["bytes"]
    finally:
        await lab.close(list(lab.servers))
    stop()
    assert not Path("/sys/class/net/tun0").exists()
    assert await slot("closed",True)
    stage("share served, isolated mesh stopped")


def main():
    assert __debug__ and os.environ.get("GITHUB_ACTIONS")=="true" and os.getuid()!=0
    os.umask(0o077)
    cfg=json.loads(os.environ.pop("KEEPER_INVITE"))
    with ExitStack() as stack:
        root=Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="altnet-six.",dir="/dev/shm")))
        os.chdir(root)
        os.environ["HOME"]=str(root)
        asyncio.run(run(cfg,root,stack))


if __name__=="__main__":
    try:main()
    except Exception as exc:
        # Не печатать адреса, заголовки, содержимое исключений и приглашения.
        trace=" ".join(f"{Path(f.filename).name}:{f.lineno}" for f in traceback.extract_tb(exc.__traceback__)[-7:])
        sys.exit("QA failed "+type(exc).__name__+" "+trace)
