"""Изолированное подключение QA через две временные закрытые точки стенда."""
import asyncio
import ipaddress
import json
import os
from pathlib import Path
import re
import runpy
import subprocess

HERE=Path(__file__).resolve().parent
exchange=runpy.run_path(str(HERE/"external-air-guest.py"))["exchange"]


async def connect(cfg,root,stack,check_job,stage,six=False):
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
    large=check_job(job)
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
    return job,slot,ip,count,rx,tx,proc,stop
