"""Восстановление всей части при закрытых клиентах. Только для выделенного стенда."""
from contextlib import ExitStack,closing,contextmanager
import hashlib
import json
from pathlib import Path
import re
import runpy
import secrets
import shlex
import time

HERE=Path(__file__).resolve().parent
wan=runpy.run_path(str(HERE/"verify-keeper-wan.py"))
six=wan["six"]
UNIT=98312


def local(c,op,**kw):
    source=(HERE/"keeper-duty-local.py").read_text("utf-8")
    i,o,_=c.exec_command("sudo -n -u altnet-keeper python3 -IB -c "+shlex.quote(source),timeout=30)
    i.write(json.dumps(dict(op=op,**kw)))
    i.flush()
    o.channel.shutdown_write()
    data=o.read()
    assert o.channel.recv_exit_status()==0,op
    return json.loads(data)


def quiet(c):
    assert not six.run(c,"pgrep -x 'firefox|firefox.real|firefox-bin' || true")
    assert not six.run(c,"find /dev/shm -maxdepth 1 -name 'altnet-six.*' -print")
    assert not six.run(c,"ss -H -ltn 'sport >= :17908 and sport <= :17915' | grep -v ':17910 ' || true")


@contextmanager
def worker(c,directory,config):
    root=six.run(c,"umask 077; mktemp -d /dev/shm/altnet-six.XXXXXXXX")
    assert re.fullmatch(r"/dev/shm/altnet-six\.[a-zA-Z0-9]{8}",root)
    try:
        tar=directory/"node-v24.13.0-linux-x64.tar.xz"
        with c.open_sftp() as sf:
            for src,dst in [(tar,"node.tar.xz"),(directory/"codec.cjs","codec.cjs"),
                            (HERE/"attachment-six-lab.py","worker.py"),(HERE/"keeper-duty-peer.py","peer.py")]:
                sf.put(str(src),root+"/"+dst)
        h=hashlib.sha256(tar.read_bytes()).hexdigest()
        assert six.run(c,f'cd {root} && test "$(sha256sum node.tar.xz|cut -d" " -f1)" = {h} && tar -xJf node.tar.xz --strip-components=2 node-v24.13.0-linux-x64/bin/node && ./node --version',120)=="v24.13.0"
        duration,quiet_limit=(2400,1250) if config.get("large") else (1000,600)
        # Первичная раскладка шести долей включает выбор маршрутов и
        # обработку видео. Не обрываем последнюю передачу общим таймером.
        if config.get("video") and config["n"]==1:duration=1550
        i,o,e=c.exec_command(f"cd {root} && HOME={root} TMPDIR={root} timeout {duration} python3 -IBu peer.py",timeout=quiet_limit)
        def send(**row):
            i.write(json.dumps(row)+"\n")
            i.flush()
        def receive():
            while True:
                line=o.readline()
                if not line:raise RuntimeError("worker exited")
                msg=json.loads(line)
                if "progress" in msg:continue
                if "failed" in msg:
                    print("worker",msg["failed"],msg["where"],flush=True)
                    raise RuntimeError("worker failed")
                return msg
        try:
            send(**config)
            yield send,receive
            assert o.channel.recv_exit_status()==0
        finally:
            o.channel.shutdown_write()
            o.channel.settimeout(120)
            o.read()
    finally:
        six.py(c,"from pathlib import Path\nimport shutil,os\np=Path("+repr(root)+")\nassert p.resolve(strict=True)==p and p.parent==Path('/dev/shm') and p.name.startswith('altnet-six.') and p.stat().st_uid==os.getuid()\nshutil.rmtree(p)\nassert not p.exists()")


def verify(directory,delivery,compare=False):
    assert __debug__ and (directory/"isolated-keeper-lab").is_file()
    assert not (directory/"duty.json").exists()
    six.prepare(directory)
    size=8400001
    package=json.loads((directory/"manifest.json").read_text("utf-8"))
    sha=package["entries"]["Browser/altnet-linux/keeper_service.py"]
    assert hashlib.sha256((HERE.parent/"browser/tor-browser/linux/keeper_service.py").read_bytes().replace(b"\r\n",b"\n")).hexdigest()==sha
    report=dict(bytes=size,ubuntu=package["package"],service=sha,events=[],synthetic=True)
    start=time.monotonic()
    def event(key,value=True):
        row=dict(event=key,seconds=round(time.monotonic()-start,2),data=value)
        print(row,flush=True)
        report["events"].append(row)
        (directory/"duty.json").write_text(json.dumps(report,indent=2))
    guest=runpy.run_path(str(HERE/"keeper-wan-ubuntu.py"))
    people=[six.identity() for _ in range(2)]
    ids=[secrets.token_hex(32) for i in range(6)]+[p["endpoint"]["device"] for p in people]
    pairs={k:{} for k in (0,2,4,6,7)}
    for k in pairs:
        for j in pairs:
            if k>j:pairs[k][j]=pairs[j][k]=secrets.token_hex(32)
    with ExitStack() as hosts:
        apps={n:hosts.enter_context(closing(six.ssh(n))) for n in (1,2,3)}
        for c in apps.values():
            c.get_transport().set_keepalive(10)
            quiet(c)
            assert six.run(c,"cat /opt/altnet-browser/BUILD-SHA256")==package["package"]
        home=apps[3]
        def pid():return int(six.run(home,"systemctl show -p MainPID --value altnet-keeper"))
        instance=pid()
        assert instance>1
        hello={0:local(home,"hello",sha=sha)}
        with ExitStack() as stack:
            # Оба входа в сеть независимы от машины, на которой восстанавливается часть.
            gates={n:[wan["Gate"](stack,apps[j],n,guest["modules"]()) for j in js]
                   for n,js in ((4,[1,2]),(5,[2,1]))}
            def offer(n,slot,data):
                for gate in gates[n]:gate.exchange(slot,value=data)
            for n,(first,backup) in gates.items():
                first.invite.update(backup=backup.invite,duty=True)
                offer(n,"config",dict(ids=ids,size=size))
            status=stack.enter_context(delivery({k:g[0].invite for k,g in gates.items()}))
            event("started")
            def wait(n,slot,limit=450):
                deadline=time.monotonic()+limit
                check=time.monotonic()
                while time.monotonic()<deadline:
                    for gate in gates[n]:
                        result=gate.exchange(slot)
                        if result is not None:return result
                    if time.monotonic()>=check:
                        status()
                        check=time.monotonic()+12
                    time.sleep(2)
                raise TimeoutError((n,slot))
            for n in gates:
                hello[2*n-6]=wait(n,"hello",530)
                event("remoteService",n)
            assert len({r["ip"] for r in hello.values()})==len({r["pin"] for r in hello.values()})==3
            until=int(time.time())+1800
            cards={k:dict(address=v["ip"],pin=v["pin"],until=until,inbox=True) for k,v in hello.items()}
            def config(n):
                address=six.run(apps[n],"ip -6 -o addr show tun0 scope global|awk '{print $4}'|cut -d/ -f1")
                return dict(sha=package["package"],size=size,n=n,wan=True,three=True,address=address,
                            ids=ids,pairs=pairs if n==1 else {7:pairs[7]},dest=cards,until=until,
                            crypto=dict(secret=people[n-1]["secret"],me=people[n-1]["endpoint"],peer=people[2-n]["endpoint"]))
            sender=config(1)
            reader=config(2)
            assert len({r["ip"] for r in hello.values()}|{sender["address"],reader["address"]})==5
            with worker(apps[1],directory,sender) as (send,receive):
                plans=receive()["enroll"]
                def revoke():
                    assert local(home,"cleanup",owner=plans["0"]["owner"])
                stack.callback(revoke)
                assert local(home,"enroll",request=plans["0"])
                for n in gates:offer(n,"link",plans[str(2*n-6)])
                for n in gates:assert wait(n,"ready") is True
                event("delegated")
                send(send=True)
                assert receive()["reachable"]
                event("routesReady")
                msg=receive()
                uid=msg["order"]
                assert re.fullmatch("[a-f0-9]{64}",uid)
                hashes=msg["digests"]
                for n in gates:offer(n,"take",dict(id=uid,lane=n-3,digest=hashes[n-3]))
                event("sent",receive()["sent"])
            for n in gates:
                row=wait(n,"stored")
                assert row==dict(lane=n-3,bytes=43*UNIT)
                event("stored",row)
            for c in apps.values():quiet(c)
            event("allClientsExited")
            before=local(home,"lose",id=uid,lane=0,blocks=43)
            assert before["digest"]==hashes[0]
            event("lost",before["blocks"])
            deadline=time.monotonic()+620
            previous=-1
            check=time.monotonic()
            while time.monotonic()<deadline:
                row=local(home,"status",id=uid,lane=0)
                if row["ready"]:break
                if previous!=row["blocks"]:
                    previous=row["blocks"]
                    event("savedBlocks",previous)
                if time.monotonic()>=check:
                    status()
                    check=time.monotonic()+20
                time.sleep(2)
            else:raise TimeoutError("service repair")
            assert instance==pid() and row["ready"] and row["digest"]==hashes[0] and row["blocks"]==43
            for c in apps.values():quiet(c)
            received=row["rx"]-before["rx"]
            assert received>=2*43*UNIT
            event("autonomousRepair",dict(blocks=43,sameProcess=True,received=received,verified=True))
            for n in gates:
                assert wait(n,"ready") is True
            reads=[("cloudOnly",[0,1],[2,4]),("homeAndCloud",[2,3],[0,4])]
            if compare:reads.insert(1,("freshSessions",[0,1],[2,4]))
            for name,offline,roles in reads:
                with worker(apps[2],directory,dict(reader,offline=offline,fresh=name=="freshSessions")) as (_,receive):
                    result=receive()
                a=result["download"]
                assert sorted(a["providers"].values())==roles and a["blocks"]==43 and a["bytes"]==size
                assert a["sha256"] and a["gcm"] and a["verifiedHeader"]
                event(name,result)
                if compare and name=="cloudOnly":continue
                if name=="freshSessions":assert result["dials"]>=14
                n=5 if name=="homeAndCloud" else 4
                offer(n,"finish",True)
                assert wait(n,"closed",120) is True
                event("stopped",n)
        event("gatesClosed")
        for c in apps.values():quiet(c)
        assert local(home,"hello",sha=sha)==hello[0]
        report["accepted"]=True
        event("cleaned",3)
