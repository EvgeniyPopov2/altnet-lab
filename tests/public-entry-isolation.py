"""Закрытая проверка пограничного маршрутизатора и правил клиента на Ubuntu с systemd и Yggdrasil."""
import ipaddress
import json
import os
from pathlib import Path
import runpy
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def run(*args, check=True):
    return subprocess.run([str(arg) for arg in args],check=check,capture_output=True,text=True,timeout=20)


def wait_for(fn,seconds=35):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        if fn():return
        time.sleep(.3)
    raise AssertionError("Истекло время ожидания тестового соединения")


def main(root):
    entry=runpy.run_path(str(root/"scripts/install-public-entry.py"))
    ident="aq"+secrets.token_hex(4)
    router,a,b=[ident+s for s in ("r","a","b")]
    mesh_if="qa-ygg"
    local=ipaddress.IPv4Address("192.0.2.1")
    def cfg():
        return json.loads(run("/usr/sbin/yggdrasil","-genconf","-json").stdout)
    def addr(ns):
        rows=json.loads(run("ip","-n",ns,"-j","-6","addr","show").stdout)
        return next((a["local"] for row in rows if row["ifname"]==mesh_if for a in row["addr_info"]
                     if a["scope"]=="global"),None)
    def peer(ns,*args):
        return run("ip","netns","exec",ns,*args)
    with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
        tmp=Path(temp)
        for ns in (router,a,b):
            run("ip","netns","add",ns)
            stack.callback(run,"ip","netns","del",ns)
            run("ip","-n",ns,"link","set","lo","up")
        run("ip","-n",router,"link","add","lan","type","bridge")
        run("ip","-n",router,"addr","add",str(local)+"/24","dev","lan")
        run("ip","-n",router,"link","set","lan","up")
        for i,ns in enumerate((a,b),2):
            port="port"+str(i)
            run("ip","-n",router,"link","add",port,"type","veth","peer","name","access","netns",ns)
            run("ip","-n",router,"link","set",port,"master","lan","up")
            run("ip","-n",ns,"addr","add",f"192.0.2.{i}/24","dev","access")
            run("ip","-n",ns,"link","set","access","multicast","off","up")
        settings=entry["config_for"](local,cfg())
        path=tmp/"router.json"
        path.write_text(json.dumps(settings));path.chmod(0o600)
        key=Ed25519PrivateKey.from_private_bytes(bytes.fromhex(settings["PrivateKey"])[:32])
        pin=key.public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw).hex()
        uri=entry["uri"](local)+"?key="+pin
        # Exact installed restrictions and credential delivery, with an isolated network namespace.
        testunit=Path("/run/systemd/system")/(ident+".service")
        with testunit.open("x") as f:
            f.write(entry["UNIT_TEXT"].replace("/etc/altnet-public-entry/router.json",str(path))
                    .replace("[Service]","[Service]\nNetworkNamespacePath=/run/netns/"+router))
        def cleanup_unit():
            run("systemctl","stop",testunit.name,check=False)
            testunit.unlink()
            run("systemctl","daemon-reload")
        stack.callback(cleanup_unit)
        run("systemctl","daemon-reload")
        run("systemctl","start",testunit.name)
        wait_for(lambda:"192.0.2.1:17907" in peer(router,"ss","-H","-ltn").stdout)
        assert not any(item["ifname"] not in ("lo","lan","port2","port3") for item in json.loads(run("ip","-n",router,"-j","link").stdout))
        def start(ns,*cmd):
            proc=subprocess.Popen(["ip","netns","exec",ns,*map(str,cmd)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            def stop():
                proc.terminate()
                proc.wait(timeout=8)
            stack.callback(stop)
        for ns in (a,b):
            config=cfg()
            config.update(IfName=mesh_if, MulticastInterfaces=[],InterfacePeers={},Listen=[],Peers=[uri],AdminListen="none")
            p=tmp/(ns+".json")
            p.write_text(json.dumps(config));p.chmod(0o600)
            start(ns,"/usr/sbin/yggdrasil","-useconffile",p)
        wait_for(lambda:addr(a) and addr(b))
        target=addr(a)
        wait_for(lambda:run("ip","netns","exec",b,"ping","-6","-c1","-W1",target,check=False).returncode==0)
        print("PASS two isolated clients exchanged traffic through the transport-only peer",flush=True)
        guard=root/"scripts/fast-ingress.py"
        for _ in range(2):peer(a,"python3","-IB",guard)
        assert len(json.loads(peer(a,"nft","-j","list","table","ip6","altnet_fast_ingress").stdout)["nftables"])>3
        serve="""import selectors,socket
s=selectors.DefaultSelector()
for port in (22,4001,17909):
 sock=socket.socket(socket.AF_INET6);sock.setsockopt(socket.IPPROTO_IPV6,socket.IPV6_V6ONLY,0);sock.bind(('::',port));sock.listen();s.register(sock,selectors.EVENT_READ)
while True:
 for key,mask in s.select():
  conn,_=key.fileobj.accept();conn.sendall(b'ok');conn.close()
"""
        start(a,sys.executable,"-IB","-c",serve)
        probe="""import socket,sys
try:
 with socket.create_connection((sys.argv[1],int(sys.argv[2])),1.5) as s:ok=s.recv(2)==b'ok'
except OSError:ok=False
sys.exit(0 if ok else 1)
"""
        def connects(host,port):
            return run("ip","netns","exec",b,sys.executable,"-IB","-c",probe,host,port,check=False).returncode==0
        wait_for(lambda:connects(target,17909))
        assert connects("192.0.2.2",22) and not connects(target,22) and not connects(target,4001)
        peer(a,"python3","-IB",guard,"--remove")
        assert connects(target,22)
        print("PASS enrollment allowed, system services filtered only on the overlay, rollback verified")


if __name__=="__main__":
    if os.geteuid()!=0:raise SystemExit("Run as root on the test VM")
    main(Path(__file__).resolve().parents[1])

