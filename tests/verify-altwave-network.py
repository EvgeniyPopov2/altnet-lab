"""Проверка реального обмена музыкой в изолированных профилях Ubuntu."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import re
import runpy
import shlex
import subprocess
import time

tests = Path(__file__).resolve().parent
lab = runpy.run_path(str(tests/"verify-mailbox-3vm.py"))
qa = lab["qa"]
ssh = runpy.run_path(str(tests/"verify-identity-mesh.py"))["PinnedSSH"]
nodes = ("node1", "node2", "node3")
command = qa["command"]
start = time.monotonic()


def log(*args):
    print(round(time.monotonic()-start,1), *args, flush=True)


def guest(stage, home, profile, mode):
    d = stage.directory
    assert re.fullmatch(r"/dev/shm/altnet-gecko-child-qa\.[A-Za-z0-9]{8}",d)
    private = mode=="offline"
    commands = [
        "mount -t tmpfs -o mode=1777,size=300m tmpfs /tmp",
        "mount -t tmpfs -o mode=0755,size=4m tmpfs /run/user",
        "install -o vagrant -g vagrant -d -m 0700 /tmp/home /run/user/$(id -u vagrant)",
        "mount --bind "+home+" /tmp/home",
        "mount -t tmpfs -o mode=0755,size=4m tmpfs /etc/altnet-browser",
    ]
    if private:
        commands += ["ip link set lo up",
                     "if test -d /run/tor; then mount -t tmpfs -o mode=0755,size=64k tmpfs /run/tor; fi"]
    base="/opt/altnet-browser/Browser"
    for name in ("omni.ja","voice_transport.py","contact_air.py","contact_sync.py","network_store.py","fast_replicas.py","replica_car.py","reputation_mailbox.py","mailbox_bridge.py"):
        target=base+("/" if name=="omni.ja" else "/altnet-linux/")+name
        commands += ["mount --bind "+d+"/"+name+" "+target,"mount -o remount,bind,ro "+target]
    commands.append('exec runuser -u vagrant -- env HOME=/tmp/home XDG_RUNTIME_DIR=/run/user/$(id -u vagrant) TMPDIR=/tmp "$@"')
    cmd=["sudo","-n","unshare","--mount","--propagation","private"]+(["--net"] if private else [])
    cmd+=["sh","-ec","; ".join(commands),"qa","timeout","850","dbus-run-session","--","xvfb-run","-a",
          "-s","-screen 0 1440x1000x24 -nolisten tcp","python3","-IBu",d+"/ubuntu-altwave-network.py",profile,mode,stage.node]
    return stage.ssh.exec_command(shlex.join(cmd),timeout=390)


def clean(client, home):
    assert re.fullmatch(r"/dev/shm/altwave-net-[a-zA-Z0-9]{8}", home)
    code="""
import os,stat,sys,shutil
path=sys.argv[1]
s=os.lstat(path)
assert stat.S_ISDIR(s.st_mode) and s.st_uid==os.getuid() and stat.S_IMODE(s.st_mode)==0o700
assert not os.path.ismount(path)
shutil.rmtree(path)
"""
    command(client,"python3 -IB -c "+shlex.quote(code)+" "+home)


def test(stages, profile):
    homes={}
    workers={}
    checks={}
    tones={n:440+120*i+(30 if profile=="anon" else 0) for i,n in enumerate(nodes)}
    previous={n:nodes[i-1] for i,n in enumerate(nodes)}
    def send(n, **data):
        stream=workers[n][0]
        stream.write((json.dumps(data)+"\n").encode())
        stream.flush()
    def expect(n, event):
        out=workers[n][1]
        while True:
            line=out.readline()
            if not line or len(line)>300000:
                raise RuntimeError(n+" unexpected end at "+event+" status "+str(out.channel.recv_exit_status()))
            reply=json.loads(line)
            if reply["event"]=="progress":
                log(n, reply["phase"], reply["paired"])
                continue
            if reply["event"]!=event:
                if reply["event"]=="failed":
                    log(n, reply["stage"],reply["kind"],reply["lines"],reply["phase"],reply.get("details",""))
                raise RuntimeError(n+" expected "+event)
            log(n,event)
            return reply
    def close(n):
        stream,out,_=workers[n]
        stream.channel.shutdown_write()
        assert out.channel.recv_exit_status()==0
        assert not out.read().strip()
        del workers[n]
    with ExitStack() as stack:
        def stop():
            for stream,_,_ in workers.values():
                stream.channel.shutdown_write()
            for stream,_,_ in workers.values():
                stream.channel.recv_exit_status()
        for n in nodes:
            client=stages[n].ssh
            homes[n]=command(client,"umask 077; mktemp -d /dev/shm/altwave-net-XXXXXXXX").strip()
            assert re.fullmatch(r"/dev/shm/altwave-net-[a-zA-Z0-9]{8}",homes[n])
            stack.callback(clean,client,homes[n])
        stack.callback(stop)
        log(profile,"online")
        for n in nodes:
            workers[n]=guest(stages[n],homes[n],profile,"online")
        cards={n:expect(n,"card")["card"] for n in nodes}
        assert len({c["issuer"] for c in cards.values()})==3
        for n in nodes:
            send(n, peers=[cards[k] for k in nodes if k!=n])
        for n in nodes:
            expect(n,"ready")
        for n in nodes:
            song,=json.loads(subprocess.check_output(["node","tests/movie-fixture.mjs","--song","--tone="+str(tones[n])],cwd=tests.parent/"ui/altnet-ui",timeout=30))
            send(n,song=song)
        roots={n:expect(n,"published")["cid"] for n in nodes}
        assert len(set(roots.values()))==3
        for n in nodes:
            send(n,cid=roots[previous[n]])
        for n in nodes:
            result=expect(n,"saved")
            checks[n]=dict(source=previous[n],downloadMs=result["ms"],
                           incoming=result["incoming"],outgoing=result["outgoing"])
        for n in nodes:
            send(n,op="close")
        for n in nodes:
            expect(n,"closed")
            close(n)
        log(profile,"all clients closed, starting isolated network namespaces")
        for n in nodes:
            workers[n]=guest(stages[n],homes[n],profile,"offline")
            send(n,cid=roots[previous[n]],hz=tones[previous[n]])
        for n in nodes:
            result=expect(n,"played")
            assert result["loopbackOnly"] and result["signalMs"]>=4800 and result["hz"]==tones[previous[n]]
            checks[n].update(result)
            expect(n,"closed")
            close(n)
        log(profile,checks)
    return checks


def main(args):
    cfg=json.loads(args.connections.read_text(encoding="utf-8-sig"))
    assert __debug__ and not args.out.exists()
    files=lab["build"](args.dist.resolve())
    for name in ("ubuntu-altwave-network.py","ubuntu-voice-room.py","ubuntu-identity-guest.py"):
        files[name]=(tests/name).read_bytes()
    for name in ("contact_air.py","contact_sync.py","voice_transport.py","fast_replicas.py"):
        files[name]=(tests.parent/"browser/tor-browser/linux"/name).read_bytes()
    report={"build":hashlib.sha256(files["omni.ja"]).hexdigest(),"results":{}}
    log("built",report["build"][:10])
    with ExitStack() as stack, ThreadPoolExecutor(max_workers=3) as pool:
        def prepare(n):
            client=ssh({**cfg[n],"authTimeout":45})
            stack.callback(client.close)
            assert command(client,"hostname").strip()==n
            stage=qa["Stage"](n,client,files)
            stack.callback(stage.cleanup)
            log(n,"staged")
            return stage
        stages=dict(zip(nodes,pool.map(prepare,nodes)))
        for profile in args.profiles:
            report["results"][profile]=test(stages,profile)
    with args.out.open("x", encoding="utf-8") as f:
        json.dump(report,f,indent=2)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    for key in ("dist","connections","out"):
        parser.add_argument(key,type=Path)
    parser.add_argument("--profiles",choices=["anon","fast"],nargs="+",default=["fast","anon"])
    main(parser.parse_args())
