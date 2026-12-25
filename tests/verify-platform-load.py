"""Совместный прогон AltNet. Только для трёх выделенных Ubuntu с закреплёнными SSH-ключами."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from pathlib import Path
import argparse
import json
import runpy
import subprocess
import sys
import time

tests = Path(__file__).resolve().parent
repo = tests.parent
lab = runpy.run_path(str(tests/"verify-attachment-six.py"))
stage = runpy.run_path(str(tests/"story-lab-hosts.py"))
node = "node-v24.13.0-linux-x64.tar.xz"
service = ("sudo -n systemd-run --quiet --pipe --wait --collect --service-type=exec "
           "-p DynamicUser=yes -p NoNewPrivileges=yes -p ProtectSystem=strict -p ProtectHome=yes "
           "-p PrivateNetwork=yes -p MemoryMax=512M -p MemorySwapMax=0 -p RuntimeMaxSec=135 "
           "-p TemporaryFileSystem=/mnt:size=12M,mode=1777 -p RestrictAddressFamilies=AF_UNIX "
           "--setenv=HOME=/dev/shm /usr/bin/python3 -IBu -")


def pressure(n, path, source, rounds, hold):
    with closing(lab["ssh"](n)) as c:
        i,o,e = c.exec_command(service,timeout=155)
        i.write(("candidate="+ascii(source)+"\nrounds="+str(rounds)+"\nhold="+str(hold)+"\n").encode())
        i.write((tests/"platform-pressure-guest.py").read_bytes())
        i.flush()
        i.channel.shutdown_write()
        rows = [json.loads(line) for line in o]
        status = o.channel.recv_exit_status()
        if status:
            (path/f"node{n}-partial.json").write_text(json.dumps(rows,indent=2))
            raise RuntimeError(n,status,e.read().decode(errors="replace")[-800:])
        assert len(rows)==rounds
        (path/f"node{n}.json").write_text(json.dumps(rows,indent=2))
        return all(r["ok"] for r in rows)


def run_pressure(path, installed=False, rounds=1, hold=0):
    source = None if installed else (repo/"browser/tor-browser/linux/network_store.py").read_text(encoding="utf-8")
    with ThreadPoolExecutor(3) as pool:
        jobs = [pool.submit(pressure,n,path,source,rounds,hold) for n in (1,2,3)]
        statuses = [j.result() for j in jobs]
        print("pressure",statuses,flush=True)
        assert all(statuses), "Ресурсные ограничения нарушены"


def mixed(out,args):
    import os
    from shutil import copyfile
    if not args.dist or args.installed:
        raise ValueError("Для совместного теста нужен --dist со свежей сборкой")
    dist=args.dist.resolve(strict=True)
    assert (dist/"index.html").is_file()
    native=dist.parent/("load-"+out.name+".json")
    assert not native.exists()
    ui=repo/"ui/altnet-ui"
    jobs={}
    info={"accepted":False,"pressure":"sustained" if args.sustained else "burst","seconds":{},"exit":{}}
    start=time.monotonic()
    def elapsed():
        return round(time.monotonic()-start,3)
    def note(message):
        print(elapsed(),message,flush=True)
    with ExitStack() as stack:
        def launch(name,*cmd):
            opts=dict(cwd=ui if name=="ui" else repo,env=dict(os.environ,ALTNET_QA_BARRIER=str(out)),
                      stdout=stack.enter_context((out/(name+".log")).open("xb")),stderr=subprocess.STDOUT)
            jobs[name]=subprocess.Popen(cmd,**opts)
            note("start "+name)
        def script(name,f,*extra):
            launch(name,sys.executable,"-Bu",tests/f,*extra)
        def observe():
            for name,proc in jobs.items():
                status=proc.poll()
                if status is not None and name not in info["exit"]:
                    info["exit"][name]=status
                    info["seconds"][name]=elapsed()
                    note(name+" exit "+str(status))
        def wait_until(predicate,seconds):
            deadline=time.monotonic()+seconds
            while not predicate():
                observe()
                if info["exit"] or time.monotonic()>deadline:
                    raise RuntimeError("Не все участники готовы")
                time.sleep(.2)
        try:
            # Каталоги и порты тестов не пересекаются. Перед барьером успевают
            # распаковаться Node и подготовиться декодируемый фильм и авторизованные onion.
            script("tor","verify-device-tor-3vm.py",dist,native,"--sections")
            script("mail","verify-profile-mail.py",out,"anon","--attachments")
            launch("ui","node","tests/platform-concurrent.mjs",out)
            wait_until(lambda:"three isolated profiles" in (out/"tor.log").read_text(encoding="utf-8",errors="replace"),145)
            script("air","verify-cinema-air.py",out,"--disconnect","--candidate")
            script("groups","verify-groups.py",out,"fast")
            script("dialogs","verify-profile-mail.py",out,"fast","--dialogs")
            wait_until(lambda:all((out/("ready" if n=="ui" else n+".ready")).exists() for n in jobs),115)
            info["release"]=elapsed()
            released_at=time.time()
            (out/"release").touch(exist_ok=False)
            note("all ready")
            with ThreadPoolExecutor(1) as pool:
                if args.sustained:
                    load=pool.submit(run_pressure,out,rounds=1,hold=50)
                else:
                    load=pool.submit(run_pressure,out,rounds=9,hold=4)
                while not load.done():
                    observe()
                    time.sleep(.2)
                load.result()
            info["pressureDone"]=elapsed()
            info["started"]=dict((name,round(float((out/(name+".started")).read_text())-start,3))
                                 for name in jobs if name!="ui")
            info["started"]["ui"]=round(info["release"]+int((out/"ui.started").read_text())/1000-released_at,3)
            assert max(info["started"].values()) < min(info["seconds"].values(),default=info["pressureDone"])
        finally:
            (out/"cancel").touch()
            while any(p.poll() is None for p in jobs.values()):
                observe()
                time.sleep(.4)
            observe()
            if native.exists():copyfile(native,out/"tor.json")
            (out/"load.json").write_text(json.dumps(info,indent=2))
    assert not any(info["exit"].values()),info["exit"]
    def report(name):
        return json.loads((out/(name+".json")).read_text(encoding="utf-8"))
    tor=report("tor")
    assert tor["accepted"] and tor["cleanup"] and tor["checks"]["sectionsDuringSync"]
    assert report("groups-fast")["serverQueueResumed"]
    assert report("dialogs-fast")["retry"]["result"]["retried"]
    mail=report("attachments-anon")
    assert mail["authorStoppedBeforeReader"]
    assert all(mail["trial"]["receive"]["result"][k] for k in ("fourAttachments","noDuplicates","isolated"))
    air=report("cinema-air-disconnect")
    assert air["candidate"] and len(air["recovery"])==2
    web=report("ui")
    assert web["failures"]==[] and len(set(web["screens"]))==11 and web["rounds"]>=12
    info["accepted"]=True
    (out/"load.json").write_text(json.dumps(info,indent=2))
    note("ok")


def main(args):
    if not __debug__:
        raise RuntimeError("Требуются проверки assert")
    root = args.lab.resolve(strict=True)
    package = json.loads((root/"manifest.json").read_text())["package"]
    out = root/args.run
    if not args.run.isascii() or not args.run.replace("-","").isalnum():
        raise ValueError("Укажите новое имя прогона")
    out.mkdir()
    for name in (node,"manifest.json"):
        (out/name).hardlink_to(root/name)
    lab["prepare"](out)
    with ExitStack() as stack:
        clients = [stack.enter_context(closing(lab["ssh"](n))) for n in (1,2,3)]
        stage["check_story_hosts"](lab["run"],(1,2,3),clients,package)
        for c in clients:
            remaining = lab["run"](c,"awk '/^MemAvailable:/{print $2}' /proc/meminfo")
            assert int(remaining)>1024*1024
    if args.pressure:
        run_pressure(out,args.installed,hold=50 if args.sustained else 0)
        return
    mixed(out,args)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("lab",type=Path)
    parser.add_argument("run")
    parser.add_argument("--dist",type=Path)
    parser.add_argument("--pressure",action="store_true")
    parser.add_argument("--sustained",action="store_true",help="Удерживать нехватку ресурсов 50 секунд вместо 9 пиков")
    parser.add_argument("--installed",action="store_true")
    main(parser.parse_args())
