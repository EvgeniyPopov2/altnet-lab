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


async def connect(cfg,root,stack,check_job,stage,six=False,independent=None):
    auth=root/"auth"
    auth.mkdir(mode=0o700)
    for i,entry in enumerate((cfg,cfg["backup"])):
        assert re.fullmatch("[A-Z2-7]{52}",entry["auth"]) and re.fullmatch("[a-f0-9]{64}",entry["key"])
        assert re.fullmatch(r"[a-z2-7]{56}\.onion",entry["onion"])
        (auth/f"qa{i}.auth_private").write_text(entry["onion"][:-6]+":descriptor:x25519:"+entry["auth"]+"\n")
    assert cfg["backup"]["key"]!=cfg["key"]
    binary=Path(os.environ["RUNNER_TEMP"])/"keeper-deps/usr/sbin"
    stage("starting isolated Tor")
    def start_tor(name,ports):
        conf=root/(name+".conf")
        conf.write_text("ClientOnly 1\n"+"".join(f"SocksPort 127.0.0.1:{port}\n" for port in ports))
        process=subprocess.Popen([str(binary/"tor"),"-f",str(conf),"--DataDirectory",str(root/name),
                "--ClientOnionAuthDir",str(auth)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        def end():
            if process.poll() is None:
                process.terminate()
                try:process.wait(timeout=10)
                except subprocess.TimeoutExpired:process.kill();process.wait()
        stack.callback(end)
        return process
    # Служебный обмен стенда проходит через оставшийся процесс даже после
    # полного отключения Tor, через который зритель принимал основную ветвь.
    tor=start_tor("tor",[19050,19051])
    if independent is not None:
        assert not six and cfg["backup"]["onion"]!=cfg["onion"]
        independent["primary"]=start_tor("first",[19052])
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
    if independent is not None:
        # Каждый клиент сначала получает тот же ответ через свою закрытую
        # точку. Иначе Yggdrasil может уйти в длительное ожидание нового
        # подключения ещё до готовности Tor и публикации дескриптора.
        async def ready(entry,port):
            reply=await asyncio.to_thread(exchange,dict(entry,control_port=port),"config",None,230)
            stage("authenticated isolated entry "+str(1 if port==19052 else 2))
            return reply
        job,other=await asyncio.gather(ready(cfg,19052),ready(cfg["backup"],19051))
        assert other==job and independent["primary"].poll() is None
        paths.reverse()
    else:
        job=await slot("config")
    stage("authenticated control channel")
    # Сначала пробуем вход, который уже ответил на запрос конфигурации.
    # Ключи обоих пиров остаются привязаны к своим адресам.
    def peer(p,port):
        return f"socks://127.0.0.1:{port}/"+p["onion"]+":17907?key="+p["key"]
    routes=[peer(p,19050+i) for i,p in enumerate(paths)] if independent is None else [peer(cfg,19052)]
    large=check_job(job)
    assert not Path("/sys/class/net/tun0").exists()
    ygg=str(binary/"yggdrasil")
    async def overlay(interface,entries):
        assert not (Path("/sys/class/net")/interface).exists()
        conf=json.loads(subprocess.check_output([ygg,"-genconf","-json"],stderr=subprocess.DEVNULL))
        conf.update(IfName=interface,AdminListen="none",Listen=[],MulticastInterfaces=[],InterfacePeers={},
            NodeInfoPrivacy=True,IfMTU=1400,Peers=entries)
        # Временный процесс, без установки службы и без открытых входящих портов.
        unit="altnet-keeper-qa-"+str(os.getpid())+"-"+interface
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
            if (Path("/sys/class/net")/interface).exists():
                net=json.loads(subprocess.check_output(["ip","-6","-j","address","show","dev",interface]))
                ips=[a["local"] for a in net[0]["addr_info"] if a["scope"]=="global" and not a.get("tentative")]
                if len(ips)==1:break
        else:raise TimeoutError()
        ip=ips[0]
        assert ipaddress.ip_address(ip) in ipaddress.ip_network("200::/8")
        return ip,proc,stop
    ip,proc,end_main=await overlay("tun0",routes)
    interfaces=["tun0"]
    if independent is not None:
        other,second,end_second=await overlay("altair0",[peer(cfg["backup"],19051)])
        assert ip!=other and proc.poll() is None and second.poll() is None
        independent.update(ip=other,overlay=second,backup=tor)
        interfaces.append("altair0")
        stage("two distinct private Tor clients and pinned Yggdrasil entries")
    def stop():
        if independent is not None:end_second()
        end_main()
    def count(k):
        return sum(int((Path("/sys/class/net")/i/"statistics"/(k+"_bytes")).read_text()) for i in interfaces)
    rx,tx=count("rx"),count("tx")
    return job,slot,ip,count,rx,tx,proc,stop
