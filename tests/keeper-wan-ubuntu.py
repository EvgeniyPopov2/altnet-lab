"""Одноразовый хранитель GitHub Actions. Работает только с искусственными контактами."""
import asyncio
import hashlib
import json
import os
import re
from pathlib import Path
import runpy
import sys
import tempfile
import traceback
from contextlib import ExitStack

HERE=Path(__file__).resolve().parent
LINUX=HERE.parent/"browser/tor-browser/linux"
SCRIPTS=HERE.parent/"scripts"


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
    def check_job(job):
        assert set(job)=={"ids","size"} and len(job["ids"]) in ((10,11) if six else (8,))
        large=six and len(job["ids"])==10 and job["size"] in (32*1024**2+1,64*1024**2+1)
        assert type(job["size"]) is int and (large or 8*1024**2<=job["size"]<=16*1024**2)
        assert all(re.fullmatch("[a-f0-9]{64}",v) for v in job["ids"])
        return large
    mesh=runpy.run_path(str(HERE/"wan-mesh.py"))
    job,slot,ip,count,rx,tx,proc,stop=await mesh["connect"](cfg,root,stack,check_job,stage,six)
    large=check_job(job)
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
