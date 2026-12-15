"""Временная сеть одной тестовой ВМ. Настройки штатного Yggdrasil и его ключи не используются."""
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import secrets
import socket
import subprocess
import sys
import time
from urllib.parse import urlsplit


def run(*args,check=True):
    return subprocess.run(list(map(str,args)),capture_output=True,text=True,check=check,timeout=20)


def unit(label,*args):
    run("systemd-run","--quiet","--collect","--unit",ns+"-"+label,"--property","RuntimeMaxSec=1800",*args)


def mesh_address():
    rows=json.loads(run("ip","-n",ns,"-j","-6","addr","show","dev","qa-ygg").stdout)
    return next(a["local"] for a in rows[0]["addr_info"] if a["scope"]=="global")


def start_router():
    config=json.loads(run("yggdrasil","-genconf","-json").stdout)
    config.update(IfName="qa-ygg",MulticastInterfaces=[],Listen=["tcp://"+guest+":18001"],
                  AdminListen="unix://"+str(state/"admin.sock"),NodeInfoPrivacy=True,
                  Peers=["tcp://"+gateway+":"+str(18200+j) for j in range(index+1,4)])
    if (state/"directory-uplink").exists():
        config["Peers"].append("tcp://"+gateway+":18204")
    path=state/"ygg.json"
    path.write_text(json.dumps(config))
    unit("router","/usr/sbin/ip","netns","exec",ns,"/usr/sbin/yggdrasil","-useconffile",path)
    end=time.monotonic()+12
    while time.monotonic()<end:
        try:return mesh_address()
        except (subprocess.CalledProcessError,IndexError,StopIteration):time.sleep(.2)
    raise RuntimeError("Тестовый Yggdrasil не поднял интерфейс")


def setup(hosts,port):
    # Собственный ключ ВМ и профиль пользователя не попадают во временную сеть.
    if Path("/run/netns",ns).exists() or Path("/sys/class/net",ns).exists():
        raise RuntimeError("Тестовое имя уже используется")
    state.mkdir(mode=0o700)
    (state/"owner").write_text(owner)
    run("ip","netns","add",ns)
    run("ip","link","add",ns,"type","veth","peer","name",ns+"g")
    run("ip","link","set",ns+"g","netns",ns)
    run("ip","addr","add",gateway+"/30","dev",ns)
    run("ip","link","set",ns,"up")
    run("ip","-n",ns,"link","set","lo","up")
    run("ip","-n",ns,"link","set",ns+"g","name","qa-lan")
    run("ip","-n",ns,"addr","add",guest+"/30","dev","qa-lan")
    run("ip","-n",ns,"link","set","qa-lan","multicast","off","up")
    for j,host in enumerate(hosts,1):
        if j==index:continue
        if j>index:
            listen=f"TCP4-LISTEN:{18200+j},bind={gateway},range={guest}/32,reuseaddr,fork"
            connect=f"TCP4:{host}:{port+index},bind={hosts[index-1]}"
        else:
            listen=f"TCP4-LISTEN:{port+j},bind={hosts[index-1]},range={host}/32,reuseaddr,fork"
            connect=f"TCP4:{guest}:18001"
        unit("wire"+str(j),"/usr/bin/socat",listen,connect)
    return {"subnet":str(subnet)}


def fresh_lan(hosts,port,vid,interface):
    # Emulate an empty Ethernet LAN across physical VM boundaries. No Ygg peer is injected.
    assert not state.exists() and not Path("/run/netns",ns).exists()
    state.mkdir(mode=0o700)
    (state/"owner").write_text(owner)
    run("ip","netns","add",ns)
    run("ip","link","add",ns,"type","vxlan","id",vid,"local",hosts[index-1],"dstport",port,"dev",interface,"nolearning")
    for host in hosts:
        if host!=hosts[index-1]:
            run("bridge","fdb","append","00:00:00:00:00:00","dev",ns,"dst",host)
    run("ip","link","set",ns,"netns",ns)
    run("ip","-n",ns,"link","set",ns,"name","qa-lan")
    run("ip","-n",ns,"link","set","lo","up")
    run("ip","-n",ns,"link","set","qa-lan","up")
    cfg=json.loads(run("yggdrasil","-genconf","-json").stdout)
    assert not cfg["Peers"] and not cfg.get("InterfacePeers") and cfg["MulticastInterfaces"]
    cfg.update(IfName="qa-ygg",AdminListen="unix://"+str(state/"admin.sock"))
    path=state/"fresh-ygg.json"
    path.write_text(json.dumps(cfg))
    unit("router","/usr/sbin/ip","netns","exec",ns,"/usr/sbin/yggdrasil","-useconffile",path)
    for _ in range(45):
        try:return dict(address=mesh_address(),configuredPeers=len(cfg["Peers"]))
        except (subprocess.CalledProcessError,IndexError,StopIteration):time.sleep(.3)
    raise RuntimeError("Yggdrasil startup timed out")


def routed(invitation=False):
    # Three separate lab segments. Forward only the release's TLS entry destinations at the test gateway.
    assert not state.exists() and not Path("/run/netns",ns).exists()
    state.mkdir(mode=0o700)
    (state/"owner").write_text(owner)
    run("ip","netns","add",ns)
    run("ip","link","add",ns,"type","veth","peer","name",ns+"g")
    run("ip","link","set",ns+"g","netns",ns)
    run("ip","addr","add",gateway+"/30","dev",ns)
    run("ip","link","set",ns,"up")
    run("ip","-n",ns,"link","set","lo","up")
    run("ip","-n",ns,"link","set",ns+"g","name","qa-lan")
    run("ip","-n",ns,"addr","add",guest+"/30","dev","qa-lan")
    run("ip","-n",ns,"link","set","qa-lan","multicast","off","up")
    bundle=Path("/opt/altnet-browser/network/transport-peers.json")
    entries=json.loads(bundle.read_bytes())
    assert 1<=len(entries)<=4
    if invitation:
        assert len(entries)==2
    advertised = []
    for i,entry in enumerate(entries):
        address=urlsplit(entry)
        dst=str(ipaddress.IPv4Address(address.hostname))
        port=address.port
        local=18300+i
        # Global-shaped test literals exist only inside this namespace without a default route.
        wire = f"11.250.179.{i+1}" if invitation else dst
        advertised.append(entry.replace(dst,wire))
        run("ip","-n",ns,"route","replace",wire+"/32","via",gateway)
        run("ip","netns","exec",ns,"iptables","-t","nat","-A","OUTPUT","-p","tcp","-d",wire,"--dport",port,
            "-j","DNAT","--to-destination",gateway+":"+str(local))
        unit("entry"+str(i),"/usr/bin/socat",f"TCP4-LISTEN:{local},bind={gateway},range={guest}/32,reuseaddr,fork",f"TCP4:{dst}:{port}")
    cfg=json.loads(run("yggdrasil","-genconf","-json").stdout)
    assert not cfg["Peers"] and not cfg.get("InterfacePeers")
    cfg.update(IfName="qa-ygg",AdminListen="unix://"+str(state/"admin.sock"))
    original=state/"stock.json"
    original.write_text(json.dumps(cfg))
    effective=state/"effective.json"
    source = bundle
    extra = []
    if invitation:
        settings=state/"distribution"
        settings.mkdir(mode=0o755)
        settings.chmod(0o755)
        source=settings/"peers.json"
        if index==3:
            source.write_text(json.dumps(advertised))
            source.chmod(0o644)
        extra=[state/"loop.uri"]
    run("/usr/bin/python3","-IB","/opt/altnet-browser/Browser/altnet-linux/transport_peers.py",source,original,effective,*extra)
    applied=json.loads(effective.read_bytes())
    expected = (advertised if index==3 else []) if invitation else entries
    assert applied["Peers"]==expected and cfg["PrivateKey"]==applied["PrivateKey"]
    assert json.loads(original.read_bytes())==cfg
    unit("router","/usr/sbin/ip","netns","exec",ns,"/usr/sbin/yggdrasil","-useconffile",effective)
    for _ in range(50):
        try:return dict(address=mesh_address(),subnet=str(subnet),configuredPeers=0,distributionEntries=len(expected),multicast=False)
        except (subprocess.CalledProcessError,IndexError,StopIteration):time.sleep(.3)
    raise RuntimeError("Packaged transport startup timed out")


def cleanup():
    if not state.exists():return
    assert state.is_dir() and not state.is_symlink() and state.stat().st_uid==0
    if not (state/"owner").is_file() or (state/"owner").read_text()!=owner:return
    for suffix in [*(f"entry{i}" for i in range(4)),"catalog","router","directory",*(f"wire{j}" for j in range(1,4) if j!=index)]:
        run("systemctl","stop",ns+"-"+suffix+".service",check=False)
    run("ip","netns","del",ns,check=False)
    run("ip","link","del",ns,check=False)
    shutil.rmtree(state)


def main(args):
    mode=args[0]
    if mode=="routed":return routed()
    if mode=="invite-routed":return routed(invitation=True)
    if mode=="fresh-lan":
        hosts=[str(ipaddress.IPv4Address(v)) for v in args[1:4]]
        assert 30000<=int(args[4])<=60000 and 1<=int(args[5])<2**24 and re.fullmatch(r"[a-zA-Z0-9_-]+",args[6])
        return fresh_lan(hosts,args[4],args[5],args[6])
    if mode=="setup":
        hosts=[str(ipaddress.IPv4Address(v)) for v in args[1:4]]
        port=int(args[4])
        assert 30000<=port<=60000 and len(set(hosts))==3
        return setup(hosts,port)
    if mode=="clean":
        cleanup()
        return True
    assert state.is_dir()
    if mode=="lose-first-entry":
        assert (state/"loop.uri").is_file() and index in (1,2)
        probe=["ip","netns","exec",ns,"nc","-z","-w","2"]
        assert all(run(*probe,f"11.250.179.{i}","17907",check=False).returncode==0 for i in (1,2))
        run("systemctl","stop",ns+"-entry0.service")
        return (run(*probe,"11.250.179.1","17907",check=False).returncode!=0 and
                run(*probe,"11.250.179.2","17907",check=False).returncode==0)
    if mode=="entry-evidence":
        rows=run("ip","netns","exec",ns,"ss","-Htn4","state","established").stdout
        return dict(primary="11.250.179.1:17907" in rows,backup="11.250.179.2:17907" in rows)
    if mode=="verified-backup":
        sockets=run("ip","netns","exec",ns,"cat","/proc/net/unix").stdout
        paths=re.findall(r" (/tmp/altnet-invite-[\w-]+/admin\.sock)$",sockets,re.M)
        if len(paths)!=1:return False
        result=run("yggdrasilctl","-json","-endpoint=unix://"+paths[0],"getpeers",check=False)
        if result.returncode:return False
        entries=json.loads(Path("/opt/altnet-browser/network/transport-peers.json").read_bytes())
        key=urlsplit(entries[1]).query[4:]
        return any(row.get("key")==key and row.get("remote","").split("?")[0]=="tls://11.250.179.2:17907"
                   for row in json.loads(result.stdout)["peers"].values())
    if mode=="directory-wire":
        assert index == 1 and Path("/run/netns/altnet-meeting").exists()
        # Only a Yggdrasil peering stream crosses this link, no direct IPv4 path to the service.
        listen=f"TCP4-LISTEN:18204,bind={gateway},range={guest}/32,reuseaddr,fork"
        unit("directory","/usr/bin/socat",listen,"EXEC:/usr/sbin/ip netns exec altnet-meeting /usr/bin/nc 127.0.0.1 18001")
        (state/"directory-uplink").touch()
        return True
    if mode=="start":return start_router()
    if mode=="rotate":
        run("systemctl","stop",ns+"-router")
        return start_router()
    if mode=="topology":
        peer=str(ipaddress.ip_network(args[1])[1])
        lan=json.loads(run("ip","-n",ns,"-j","link","show","qa-lan").stdout)[0]
        routes=json.loads(run("ip","-n",ns,"-4","-j","route").stdout)
        return {"address":mesh_address(),"subnet":str(subnet),"multicast":"MULTICAST" in lan["flags"],
                "defaultRoute":any(r.get("dst")=="default" for r in routes),
                "peerLanRoutable":run("ip","-n",ns,"-4","route","get",peer,check=False).returncode==0}
    if mode in ("catalog-create","catalog-size","catalog-add"):
        assert index==3
        host=state/"catalog-host.json"
        rows=json.loads(Path("/etc/altnet-browser/meeting.json").read_bytes())
        assert len(rows)==2
        if mode=="catalog-create":
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
            seed=secrets.token_bytes(32)
            public=Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw).hex()
            membership=dict(issuer=public,readKey=secrets.token_hex(32),mirrors=[mesh_address()])
            assert not host.exists()
            host.write_text(json.dumps(dict(role="publisher",issuer=public,readKey=membership["readKey"],seed=seed.hex(),services=rows[:1])))
            unit("catalog","/usr/sbin/ip","netns","exec",ns,"/usr/bin/env","STATE_DIRECTORY="+str(state),
                 "/usr/bin/python3","-IB","/opt/altnet-browser/Browser/altnet-linux/meeting_catalog.py",str(host))
            return membership
        config=json.loads(host.read_bytes())
        if mode=="catalog-size":return len(config["services"])
        assert config["services"]==rows[:1]
        host.write_text(json.dumps(dict(config,services=rows)))
        run("systemctl","restart",ns+"-catalog")
        return True
    if mode in ("watch-directory","directory-counts"):
        # Считаем только открытия TCP в тестовом пространстве. Содержимое пакетов не записываем.
        entries=json.loads(Path("/etc/altnet-browser/meeting.json").read_bytes())
        addresses=[str(ipaddress.IPv6Address(item["address"])) for item in entries]
        assert len(addresses)==2 and all(ipaddress.IPv6Address(v) in ipaddress.ip_network("200::/8") for v in addresses)
        base=["ip","netns","exec",ns,"ip6tables","-w","-t","mangle"]
        if mode=="watch-directory":
            for i,dst in enumerate(addresses):
                run(*base,"-A","OUTPUT","-d",dst,"-p","tcp","--dport","17940","--syn","-m","comment","--comment","meet"+str(i))
        output=run(*base,"-L","OUTPUT","-n","-v","-x").stdout
        return [int(re.search(r"^\s*(\d+).*?/\* meet"+str(i)+r" \*/",output,re.M)[1]) for i in range(2)]
    if mode=="only-directory":
        allowed=int(args[1])
        addresses=[str(ipaddress.IPv6Address(v["address"])) for v in json.loads(Path("/etc/altnet-browser/meeting.json").read_bytes())]
        assert len(addresses)==2 and len(set(addresses))==2 and allowed in (0,1)
        assert all(ipaddress.IPv6Address(v) in ipaddress.ip_network("200::/8") for v in addresses)
        marker=state/"excluded-directory"
        if marker.exists():
            previous=str(ipaddress.IPv6Address(marker.read_text()))
            run("ip","-n",ns,"-6","route","del","unreachable",previous+"/128")
        excluded=addresses[1-allowed]
        run("ip","-n",ns,"-6","route","add","unreachable",excluded+"/128")
        marker.write_text(excluded)
        return {"available":addresses[allowed],"excluded":excluded}
    if mode=="probe":
        address=str(ipaddress.IPv6Address(args[1]))
        return run("ip","netns","exec",ns,"/usr/bin/python3","-I","-B","-c",
                   "import socket,sys; s=socket.create_connection((sys.argv[1],17908),1.5); s.close()",address,check=False).returncode==0
    if mode=="ping":
        return run("ip","netns","exec",ns,"ping","-6","-c1","-W1",str(ipaddress.IPv6Address(args[1])),check=False).returncode==0
    if mode=="apply-fast-ingress":
        guard=Path("/usr/local/lib/altnet/fast-ingress.py")
        assert guard.is_file() and guard.stat().st_uid==0
        run("ip","netns","exec",ns,"/usr/bin/python3","-IB",guard)
        return True
    if mode=="media":
        rows=run("ip","netns","exec",ns,"ss","-Htn6","state","established").stdout
        pairs=[]
        for line in rows.splitlines():
            ends=re.findall(r"\[([0-9a-f:]+)(?:%[\w.-]+)?\](?:%[\w.-]+)?:(\d+)",line)
            if len(ends)==2 and any(p=="17911" for _,p in ends):pairs.append([a for a,_ in ends])
        return pairs
    raise ValueError("Неизвестная команда стенда")


if __name__=="__main__":
    ns,owner,number,octet,*args=sys.argv[1:]
    assert re.fullmatch("[0-9a-f]{32}",owner)
    assert re.fullmatch("am[0-9a-f]{8}",ns) and number in ("1","2","3")
    index=int(number)
    assert 1<=int(octet)<=250
    subnet=ipaddress.ip_network(f"198.18.{int(octet)}.{4*index}/30")
    gateway,guest=str(subnet[1]),str(subnet[2])
    state=Path("/run")/ns
    os.umask(0o077)
    print(json.dumps(main(args)))

