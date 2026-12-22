"""Три закрытых пространства имён, настоящие службы Yggdrasil на трёх ВМ.
Учебный внешний адрес существует только на lo в изолированных сетях.
Ни один узел не подключается к этому адресу через интернет.
"""
import base64
from contextlib import ExitStack, closing
import json
from pathlib import Path
import re
import runpy
import secrets
import time

lab = runpy.run_path(str(Path(__file__).with_name("verify-network-names.py")))
isolate = runpy.run_path(str(Path(__file__).with_name("verify-live-balanced.py")))["isolate"]
# Model NAT on the lab intranet. Pin the destination to the lab's first
# operator-approved RFC1918 peer, never to an address from a remote message.
before = r"""
from urllib.parse import urlsplit
import ipaddress
uri=json.loads(Path("/etc/altnet-transport/peers.json").read_bytes())[0]
assert re.fullmatch(r"tls://[0-9.]+:17907\?key=[0-9a-f]{64}",uri)
target=urlsplit(uri).hostname
assert any(ipaddress.ip_address(target) in ipaddress.ip_network(cidr) for cidr in
           ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16"))
if origin:
    net=json.loads(subprocess.check_output(["/usr/sbin/ip","-4","-j","address","show"]))
    assert any(a["local"]==target for r in net for a in r["addr_info"])
nat=[socket.socket() for _ in range(8)]
"""
private = r"""
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
assert libc.unshare(0x00020000)==0
subprocess.run(["/usr/bin/mount","--make-rprivate","/"],check=True)
for path in ("/run","/etc/altnet-transport"):
    assert Path(path).resolve()==Path(path) and Path(path).stat().st_uid==0
    subprocess.run(["/usr/bin/mount","-t","tmpfs","-o","size=64k,mode=755,nosuid,nodev,noexec","tmpfs",path],check=True)
assert not json.loads(subprocess.check_output(["/usr/sbin/ip","-4","-j","route","show","default"]))
alias="11.250.179.1"
subprocess.run(["/usr/sbin/ip","addr","add",alias+"/32","dev","lo"],check=True)
listener=socket.create_server((alias,17907))
conf.update(Listen=["tls://127.0.0.1:17910"])
key=Ed25519PrivateKey.from_private_bytes(bytes.fromhex(conf["PrivateKey"])[:32]).public_key()
public=key.public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw).hex()
Path("/run/yggdrasil").mkdir(mode=0o755)
Path("/run/yggdrasil").chmod(0o755)
path=Path("/run/yggdrasil/altnet-loopback.uri")
path.write_text("tls://127.0.0.1:17910?key="+public)
path.chmod(0o644)
if origin:
    path=Path("/etc/altnet-transport/contact-peers.json")
    path.write_text(json.dumps([uri.replace(target,alias)]))
    path.chmod(0o644)
del uri,public,key
"""
isolate = (isolate.replace('"55ms"','"1ms"')
           .replace("outside=socket.socket()",before+"\noutside=socket.socket()")
           .replace("def terminate_with_parent():",private+"\ndef terminate_with_parent():"))

client = r"""
assert os.geteuid()>0
def forward():
    for sock in nat:
        inbound,_=listener.accept()
        sock.settimeout(8)
        sock.connect((target,17907))
        sock.settimeout(None)
        for pair in ((inbound,sock),(sock,inbound)):
            threading.Thread(target=pump,args=pair,daemon=True).start()
threading.Thread(target=forward,daemon=True).start()
os.environ.update(HOME=os.getcwd(),TMPDIR=os.getcwd(),XDG_DATA_HOME=os.getcwd())
import asyncio,hashlib,secrets
import contact_air as air, voice_transport as voice, contact_sync
def send(obj):
    print(json.dumps(obj),flush=True)

async def main():
    lobby=air.Lobby(voice)
    me=dict(lobby.address(secrets.token_hex(32)),id=secrets.token_hex(32),name="QA")
    send(me)
    storage=contact_sync.b64(os.urandom(32))
    card="alt://contact/v1/qa"
    digest=hashlib.sha256(card.encode()).hexdigest()
    before=[]
    try:
        while True:
            raw=await asyncio.to_thread(sys.stdin.readline)
            if not raw:break
            cmd=json.loads(raw)
            if cmd["op"]=="start":
                peers=cmd["peers"]
                await lobby.configure(me,cmd["contacts"],dict(storage=storage,peers=peers),card,
                    [dict(device=p["device"],hash=digest) for p in peers])
                links=lobby.links
                rec=links.recommendations
                assert not links.operator and not links.saved and not links.transport.current.onion
                send(dict(cached=len(rec.candidates([])),configured=len(lobby.known),enabled=not rec.disabled))
            elif cmd["op"]=="state":
                await links.restore_transport()
                pool=links.transport.fast
                if pool and pool.job.done():await pool.job
                if pool:before.extend(p for p in pool.paths.values() if p not in before)
                status=await links.status()
                assert not links.saved and not links.operator and "entryRoute" not in status
                assert not links.transport.current.onion and not links.transport.reserve
                assert "tls://" not in json.dumps(status)
                send(dict(accepted=len(rec.selected),pending=rec.pending,
                          ready=bool(pool and pool.active and pool.active.attached),
                          hops=sorted(depth for sources in rec.selected.values() for _,_,depth in sources.values()),
                          exchanges=sum(bool(p["last"]) for p in lobby.sync.peers.values()),
                          running=bool(pool)))
            elif cmd["op"]=="disable":
                report=await lobby.command("airLinkRoute",{"recommendations":False})
                send(report["links"]["recommendations"])
            elif cmd["op"]=="lock":
                await lobby.shutdown()
                send(dict(locked=not lobby.links and not lobby.known and
                          all(not p.worker.process and not p.worker.directory for p in before)))
    finally:
        await lobby.shutdown()

asyncio.run(main())
"""


def verify(ssh, run, package):
    assert __debug__ and re.fullmatch("[0-9a-f]{64}",package)
    with ExitStack() as stack:
        agents=[]
        for n in (1,2,3):
            c=stack.enter_context(closing(ssh(n)))
            assert run(c,"hostname;cat /opt/altnet-browser/BUILD-SHA256").splitlines()==["node"+str(n),package]
            home=run(c,"umask 077; mktemp -d /dev/shm/altnet-names.XXXXXXXX")
            assert re.fullmatch("/dev/shm/altnet-names[.][a-zA-Z0-9]{8}",home)
            stack.callback(lab["cleanup"],c,home)
            script=f"origin={n==1}\n"+isolate+lab["intro"]+client
            agents.append(lab["Agent"](stack,c,home,script,privileged=True))
        people=[a.read() for a in agents]
        keys=[base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=") for _ in range(3)]
        def start(i,trust="trusted",circle=False):
            others=[j for j in range(3) if abs(i-j)==1 or (circle and abs(i-j)==2)]
            return agents[i].call("start",contacts=[people[j] for j in others],
                peers=[dict(id=people[j]["id"],device=people[j]["device"],key=keys[min(i,j) if abs(i-j)==1 else 2],
                            since=0,entryTrust=trust if j<i else "verified") for j in others])

        def wait(i, **expected):
            end=time.monotonic()+105
            while time.monotonic()<end:
                state=agents[i].call("state")
                if all(state[k]==v for k,v in expected.items()):
                    return state
                time.sleep(.65)
            raise AssertionError((i+1,expected,state))

        results={}
        assert start(0)["cached"]==0 and start(1,"verified")["cached"]==0
        results["single"]=wait(1,pending=1,ready=False,running=False)
        assert start(1)["cached"]==1
        results["first"]=wait(1,ready=True,hops=[0])
        assert start(2)==dict(cached=0,configured=1,enabled=True)
        results["second"]=wait(2,ready=True,hops=[1])
        assert agents[2].call("lock")["locked"]
        assert start(2)["cached"]==1
        results["restart"]=wait(2,ready=True,hops=[1])
        # Now node3 independently checks the same pin with both contacts,
        # neither of whom has the personal trusted mark in its new roster.
        start(0,circle=True)
        assert start(2,"verified",circle=True)["cached"]==0
        results["quorum"]=wait(2,ready=True,hops=[0,1])
        time.sleep(1.1)
        assert start(1,"caution")["cached"]==0
        results["lostVote"]=wait(2,ready=False,pending=1,accepted=0,running=False)
        assert agents[0].call("disable")==dict(enabled=False,accepted=0,pending=0)
        results["withdrawn"]=wait(2,ready=False,pending=0,accepted=0,running=False)
        assert not start(0,circle=True)["enabled"]
        assert start(2,"verified",circle=True)["cached"]==0
        results["locked"]=[a.call("lock")["locked"] for a in agents]
        assert all(results["locked"])
        return results


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("connections",type=Path)
    parser.add_argument("manifest",type=Path)
    args=parser.parse_args()
    hosts=json.loads(args.connections.read_text(encoding="utf-8-sig"))
    package=json.loads(args.manifest.read_text())["package"]
    pin=runpy.run_path(str(Path(__file__).with_name("verify-identity-mesh.py")))["PinnedSSH"]
    def connect(n):
        return pin({**hosts["node"+str(n)],"authTimeout":50,"bannerTimeout":60})
    print(json.dumps(verify(connect,lab["run"],package),indent=2))
