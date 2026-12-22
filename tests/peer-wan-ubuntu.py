"""Координатор гостя. Ни приглашение, ни адреса и ключи не попадают в журнал."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import traceback

here=Path(__file__).resolve().parent
exchange=runpy.run_path(str(here/"external-air-guest.py"))["exchange"]


def start(stack, root, entry):
    assert set(entry)=={"onion","token","auth"}
    assert re.fullmatch(r"[a-z2-7]{56}\.onion",entry["onion"])
    assert re.fullmatch("[A-Z2-7]{52}",entry["auth"])
    auth=root/"auth"
    auth.mkdir(parents=True,mode=0o700)
    (auth/"client.auth_private").write_text(entry["onion"][:-6]+":descriptor:x25519:"+entry.pop("auth")+"\n")
    port=19052+int(root.name)
    conf=root/"torrc"
    conf.write_text(f"ClientOnly 1\nSocksPort 127.0.0.1:{port}\n")
    binary=Path(os.environ["RUNNER_TEMP"])/"keeper-deps/usr/sbin/tor"
    proc=subprocess.Popen([str(binary),"-f",str(conf),"--DataDirectory",str(root/"tor"),
        "--ClientOnionAuthDir",str(auth)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    def stop():
        if proc.poll() is None:
            proc.terminate()
            try:proc.wait(timeout=10)
            except subprocess.TimeoutExpired:proc.kill();proc.wait()
    stack.callback(stop)
    entry["control_port"]=port
    # Для повторов управляющего запроса используем новую изоляцию SOCKS.
    entry["isolate_control"]=True
    return proc


def main():
    os.umask(0o077)
    assert __debug__ and os.geteuid()>0
    credentials=json.loads(os.environ.pop("PEER_INVITE"))
    assert len(credentials)==2 and credentials[0]["onion"]!=credentials[1]["onion"]
    video=sys.argv[1:]==["--video"]
    modules="contact_air contact_sync invite_transport join_link meeting_catalog voice_transport".split()
    if video:modules+=["air_video","air_motion"]
    linux=here.parent/"browser/tor-browser/linux"
    digest="".join(hashlib.sha256((linux/(name+".py")).read_bytes()).hexdigest() for name in modules)
    expected=dict(purpose="fast-call-v1" if video else "fast-entry-v1",code=hashlib.sha256(digest.encode()).hexdigest())
    with ExitStack() as stack:
        root=Path(stack.enter_context(tempfile.TemporaryDirectory(dir="/dev/shm")))
        processes=[start(stack,root/str(i),c) for i,c in enumerate(credentials)]
        with ThreadPoolExecutor(2) as pool:
            configs=list(pool.map(lambda c:exchange(c,"config",timeout=255),credentials))
        assert configs==[expected,expected] and all(p.poll() is None for p in processes)
        print("Two authenticated WAN gates, same client modules",flush=True)
        link=exchange(credentials[0],"link",timeout=55)
        assert re.fullmatch("alt://join/v2/[a-zA-Z0-9_-]{260,1400}",link)
        profile=Path(os.environ["RUNNER_TEMP"])/"identity.mjs"
        assert profile.is_file()
        guest=root/"guest"
        guest.mkdir()
        command=["sudo","-n","/usr/bin/python3","-IBu",str(here/"peer-wan-guest.py")]
        with subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,cwd=guest,
                              stderr=subprocess.DEVNULL) as child:
            # Закрытый канал содержит только приглашение и настройки
            # лабораторных сетевых адаптеров. Резервного ключа здесь нет.
            cfg=dict(video=video,node=shutil.which("node"),profile=str(profile),link=link,
                     onions=[c["onion"] for c in credentials],isolations=[c["control_isolation"] for c in credentials])
            child.stdin.write(json.dumps(cfg).encode()+b"\n")
            child.stdin.flush()
            try:
                events=["confirm","accepted","ready","promoted","timing","closed"]
                if video:events.insert(4,"media")
                for event in events:
                    while True:
                        line=child.stdout.readline()
                        if not line:raise RuntimeError("guest stopped")
                        frame=json.loads(line)
                        if frame.get("event")=="signals":
                            counts=frame["values"]
                            assert video and len(counts)==9 and all(type(n) is int and 0<=n<100000 for n in counts)
                            print("Signals",counts,flush=True)
                            continue
                        if frame.get("event")!="health":break
                        values=frame["values"]
                        assert len(values)==16 and all(type(v) is int and 0<=v<10000 for v in values)
                        print("Health",event,values,flush=True)
                    if frame.get("event")=="error":
                        if re.fullmatch("[A-Za-z0-9_]{1,60}",frame["kind"]) and all(
                                type(n) is int and 0<n<100000 for n in frame["lines"]):
                            print(frame["kind"],frame["lines"],flush=True)
                        raise RuntimeError("guest failed")
                    assert frame.get("event")==event
                    if event=="confirm":
                        assert re.fullmatch("[a-f0-9]{64}",frame["value"])
                        exchange(credentials[1],event,frame["value"],60)
                    elif event=="accepted":
                        assert type(frame.get("value")) is int and 0<frame["value"]<300000
                        print("Invitation accepted ms",frame["value"],flush=True)
                    elif event=="ready":
                        exchange(credentials[1],event,True,60)
                    elif event=="media":
                        info=frame["value"]
                        valid=runpy.run_path(str(here/"keeper-wan-gate.py"))["valid"]
                        assert valid("media",info)
                        print("Decoded media",info,flush=True)
                        exchange(credentials[1],"media",info,60)
                        assert exchange(credentials[1],"measured",timeout=120) is True
                        child.stdin.write(b"measured\n")
                        child.stdin.flush()
                    elif event=="timing":
                        info=frame["value"]
                        assert set(info)=={"switchMs","echoMs","bytes","resumed"}
                        assert all(type(v) is int and 0<v<300000 for v in info.values())
                        print("Verified",info,flush=True)
                        exchange(credentials[1],event,info,60)
                    elif event=="closed":
                        assert child.wait(timeout=20)==0
                        assert exchange(credentials[1],"finish",timeout=60) is True
                        exchange(credentials[1],"closed",True,60)
                    print("Stage",event,flush=True)
            finally:
                if child.poll() is None:child.terminate()


if __name__=="__main__":
    try:main()
    except Exception as exc:
        print("Failed",type(exc).__name__,[f.lineno for f in traceback.extract_tb(exc.__traceback__)[-5:]],flush=True)
        sys.exit(1)
