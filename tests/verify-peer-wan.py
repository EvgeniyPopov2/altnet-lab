"""Вход из Actions по приглашению node1 с независимыми входами node2 и node3."""
from contextlib import ExitStack, closing
import hashlib
import json
from pathlib import Path
import re
import runpy
import subprocess
import time

here = Path(__file__).resolve().parent
lab = runpy.run_path(str(here/"verify-network-names.py"))
run = lab["run"]
Gate = runpy.run_path(str(here/"verify-keeper-wan.py"))["Gate"]
isolate = runpy.run_path(str(here/"verify-live-balanced.py"))["isolate"]
modules = "contact_air contact_sync invite_transport join_link meeting_catalog voice_transport".split()


# Системные файлы доступны только для чтения. Подменяем каталоги на tmpfs
# только в отдельном пространстве монтирования временного приглашающего.
settings = r"""
assert libc.unshare(0x00020000)==0
subprocess.run(["/usr/bin/mount","--make-rprivate","/"],check=True)
subprocess.run(["/usr/bin/mount","-t","sysfs","-o","ro,nosuid,nodev,noexec","sysfs","/sys"],check=True)
for path in ("/etc/altnet-transport","/etc/altnet-browser","/run"):
    if not Path(path).exists():continue
    assert Path(path).resolve()==Path(path) and Path(path).stat().st_uid==0
    subprocess.run(["/usr/bin/mount","-t","tmpfs","-o","size=64k,mode=755,nosuid,nodev,noexec","tmpfs",path],check=True)
for name,uri in zip(("invite-peers","contact-peers"),test_routes):
    path=Path("/etc/altnet-transport")/(name+".json")
    path.write_text(json.dumps([uri]))
    path.chmod(0o644)
"""
host = r"""
os.environ.update(HOME=os.getcwd(),TMPDIR=os.getcwd(),XDG_DATA_HOME=os.getcwd())
import asyncio,hashlib,secrets,ipaddress
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import contact_air as air, voice_transport as voice

def send(obj):
    print(json.dumps(obj),flush=True)

async def main():
    lobby=air.Lobby(voice)
    received=[]
    call=None
    server=None
    async def echo(reader,writer):
        try:
            ip=str(ipaddress.IPv6Address(writer.get_extra_info("peername")[0]))
            der=writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
            assert any(address["address"]==ip and cert==der for address,cert in lobby.known.values())
            block=await asyncio.wait_for(reader.readexactly(16384),20)
            received.append(hashlib.sha256(block).digest())
            writer.write(block)
            await writer.drain()
        finally:
            writer.close()
    try:
        while raw:=await asyncio.to_thread(sys.stdin.readline):
            req=json.loads(raw)
            op=req["op"]
            if op=="endpoint":
                send(lobby.address(req["device"]))
            if op=="invite":
                await lobby.configure(**req["account"])
                net=lobby.sync.network
                assert not net.catalog()
                # Одноразовый подписанный каталог. Нет доступа к членству
                # установленного пользователя или ключам его сети.
                seed,read=os.urandom(32),os.urandom(32)
                pub=Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes(
                    serialization.Encoding.Raw,serialization.PublicFormat.Raw)
                local=lobby.me["address"]
                conf=dict(issuer=pub.hex(),readKey=read.hex(),mirrors=[local])
                net.mail.put("network-member","","current",conf,2**62)
                packet=net.api["issue"]([dict(address=local,pin=lobby.sync.local_pin,access=secrets.token_hex(32))],
                                         seed,read,1,int(time.time()))
                net.catalog().accept(packet)
                invite=await lobby.links.create()
                assert invite["link"].startswith("alt://join/v2/")
                send(invite["link"])
            if op=="pending":
                send((await lobby.links.status()).get("request"))
            if op=="approve":
                peer=req["account"]["contacts"][0]
                lobby.links.approve(req["pin"],peer["id"])
                await lobby.configure(**req["account"])
                der=lobby.known[peer["id"]][1]
                server=await asyncio.start_server(echo,sock=lobby.bound(None,17911,True),
                    ssl=air.tls(lobby.pair,True,[der]),ssl_handshake_timeout=12)
                if req.get("video"):
                    call=CallProbe(lobby,0,[req["card"],req["account"]["own_card"]])
                send(True)
            if op=="screens":
                send(dict(ready=bool(call.ready_hd()),counts=call.health()))
            if op=="mark":
                call.changed()
                send(True)
            if op=="result":
                send(call.result())
            if op=="stop":
                await call.close()
                call=None
                send(True)
            if op=="verified":
                send(dict(challenges=len(set(received)),sync=any(p["last"] for p in lobby.sync.peers.values())))
    finally:
        if call:await call.close()
        if server:
            server.close()
            await server.wait_closed()
        await lobby.shutdown()

asyncio.run(main())
"""


def account(process, data):
    process.stdin.write(json.dumps(data).encode()+b"\n")
    process.stdin.flush()
    reply=json.loads(process.stdout.readline())
    reply["settings"]=reply.pop("sync")
    reply["own_card"]=reply.pop("own")
    return reply


def verify(folder, manifest, ssh, delivery, profile, *, video=False):
    assert __debug__ and not (folder/"wan.json").exists()
    entry="Browser/altnet-linux/"
    selected=modules+(["air_video","air_motion"] if video else [])
    hashes=[manifest["entries"][entry+m+".py"] for m in selected]
    for m,h in zip(selected,hashes):
        assert hashlib.sha256((here.parent/"browser/tor-browser/linux"/(m+".py")).read_bytes()).hexdigest()==h
    result=dict(overlay="Yggdrasil",transport="Tor",syntheticNat=True)
    with ExitStack() as stack:
        clients=[stack.enter_context(closing(ssh(i))) for i in (1,2,3)]
        for n,c in enumerate(clients,1):
            assert run(c,"hostname;cat /opt/altnet-browser/BUILD-SHA256").splitlines()==["node"+str(n),manifest["package"]]
        c=clients[0]
        code=hashlib.sha256("".join(hashes).encode()).hexdigest()
        first,other=[Gate(stack,client,n,code,peers=True) for n,client in enumerate(clients[1:],2)]
        assert first.invite["key"]!=other.invite["key"] and first.invite["onion"]!=other.invite["onion"]
        routes=["tls://11.%d.179.1:17907?key=%s"%(i,g.invite["key"]) for i,g in enumerate((first,other),250)]
        home=run(c,"umask 077; mktemp -d /dev/shm/altnet-names.XXXXXXXX")
        assert re.fullmatch("/dev/shm/altnet-names[.][a-zA-Z0-9]{8}",home)
        stack.callback(lab["cleanup"],c,home)
        script=("test_routes="+repr(routes)+"\n"+isolate.replace('"55ms"','"1ms"')+
                lab["intro"]+((here/"peer-call-probe.py").read_text()+"\n" if video else "")+host)
        # Новое пространство монтирования требует прав до их сброса.
        script=script.replace("def terminate_with_parent():",settings+"\ndef terminate_with_parent():")
        a=lab["Agent"](stack,c,home,script,privileged=True)
        identity=stack.enter_context(subprocess.Popen(["node",str(profile)],stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL))
        device=json.loads(identity.stdout.readline())
        own=account(identity,a.call("endpoint",device=device))
        link=a.call("invite",account=own)
        assert link.startswith("alt://join/v2/")
        for g in (first,other):
            g.exchange("config",value={"purpose":"fast-call-v1" if video else "fast-entry-v1","code":code})
        first.exchange("link",value=link)
        # Каналу стенда нужны только одноразовые допуски Tor. Ни один
        # открытый ключ Yggdrasil через секрет GitHub не доставляется.
        cfg=[{k:g.invite[k] for k in ("auth","token","onion")} for g in (first,other)]
        print("Signed single-entry invitation ready",flush=True)
        with delivery(cfg) as status:
            def wait(fn,timeout):
                end=time.monotonic()+timeout
                check=0
                while time.monotonic()<end:
                    value=fn()
                    if value:return value
                    if time.monotonic()>=check:
                        status()
                        if video and approved:
                            print("Host media",a.call("screens")["counts"],flush=True)
                        counters=[g.exchange("statistics") for g in (first,other)]
                        print("WAN totals",[(v["open"],v["up"],v["down"]) for v in counters],flush=True)
                        check=time.monotonic()+12
                    time.sleep(.65)
                raise TimeoutError()
            approved=False
            proof=wait(lambda:other.exchange("confirm"),660)
            candidate=wait(lambda:a.call("pending"),165)
            assert hashlib.sha256((link+"|"+candidate["code"]).encode()).hexdigest()==proof
            checked=account(identity,candidate)
            assert a.call("approve",pin=candidate["pin"],account=checked,video=video,card=candidate["card"])
            print("Device and confirmation code verified",flush=True)
            approved=video
            assert wait(lambda:other.exchange("ready"),330 if video else 240) is True
            if video:
                # Резерв мог переподключиться после сигнала гостя, пока
                # встречная камера поднимала разрешение. Основной вход
                # должен оставаться доступен на всём этом участке.
                def ready_to_cut():
                    if not first.exchange("statistics")["open"]:
                        raise ConnectionError("lost primary before cut")
                    return other.exchange("statistics")["open"] and a.call("screens")["ready"]
                assert wait(ready_to_cut,60)
                print("Verified both media before cut",flush=True)
            primary=first.exchange("statistics")
            spare=other.exchange("statistics")
            assert min(primary["open"],spare["open"])>=1 and min(primary["up"],primary["down"])>=16384
            assert a.call("verified")["challenges"]>=1
            start=time.monotonic()
            stopped=first.exchange("disable")
            assert stopped["cut"] and stopped["open"]==0
            print("Primary lab entry disabled, standby up",flush=True)
            if video:
                assert a.call("mark")
                result["guestMedia"]=wait(lambda:other.exchange("media"),225)
                result["hostMedia"]=wait(lambda:a.call("result"),85)
                for target in ("guestMedia","hostMedia"):
                    data=result[target]
                    assert data["audio"][2]>=60 and data["audio"][3]>=60
                    assert min(data["video"][2:4])>=4
                    assert (data["width"],data["height"])==(1280,720) and data["hd"][0]>=30 and data["hd"][2]>=80
                print("Media restored",result["hostMedia"],result["guestMedia"],flush=True)
                approved=False
                other.exchange("measured",value=True)
            result["timing"]=wait(lambda:other.exchange("timing"),170)
            if video:assert a.call("stop")
            result["confirmedMs"]=round(1000*(time.monotonic()-start))
            assert 0<result["timing"]["switchMs"]<=result["timing"]["echoMs"]
            assert result["timing"]["bytes"]==16384 and result["timing"]["resumed"]==1
            after=other.exchange("statistics")
            result["spareBytes"]={k:after[k]-spare[k] for k in ("up","down")}
            assert min(result["spareBytes"].values())>=16384
            assert first.exchange("statistics")==stopped
            result["host"]=a.call("verified")
            assert result["host"]["challenges"]>=2 and result["host"]["sync"]
            other.exchange("finish",value=True)
            assert wait(lambda:other.exchange("closed"),90) is True
            print("Confirmed",result,flush=True)
    (folder/"wan.json").write_text(json.dumps(result,indent=2))
    return result
