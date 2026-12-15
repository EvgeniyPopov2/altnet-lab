"""Two rotations of both authenticated endpoints with an unavailable mutual contact."""
import json
from pathlib import Path
import re
import runpy
import socket
import subprocess
import time

fast = runpy.run_path(str(Path(__file__).with_name("verify-fast-sync.py")))
mesh, air, parallel, wait = fast["mesh"], fast["air"], fast["parallel"], fast["wait_for"]


def vm(args, *cmd):
    return subprocess.run([args.vboxmanage,*cmd], capture_output=True, text=True, check=True, timeout=160).stdout


def state(args):
    info = vm(args,"showvminfo",args.save_node3,"--machinereadable")
    return re.search(r'^VMState="(\w+)"',info,re.M)[1], info


def verify(args,report,nodes,net,admins,stack,ids,passwords,cfg,call):
    a,b,c = nodes
    assert not args.initial_browser and not args.keep_clients_open
    peer = {a.name:b.name,b.name:a.name}
    last = {n:v["address"] for n,v in report["networks"].items()}
    used = set(last.values())
    assert c.cmd("lock_account") and c.cmd("is_locked")
    wait(lambda:net(a,"probe",last[c.name]),lambda ok:not ok,"locked contact listeners closed")
    net(a,"directory-wire")
    if args.save_node3:
        assert re.fullmatch(r"[a-fA-F0-9-]{36}",args.save_node3)
        initial, info = state(args)
        assert initial=="running" and '"ssh,tcp,127.0.0.1,'+str(cfg[c.name]["port"])+',,22"' in info
    saved = False

    def resume():
        nonlocal saved
        if not saved:
            return
        if state(args)[0] == "saved":
            vm(args,"startvm",args.save_node3,"--type","headless")
        assert state(args)[0]=="running"
        def reconnect():
            try:
                ssh=mesh["PinnedSSH"]({"authTimeout":35,**cfg[c.name]})
                _,o,_=ssh.exec_command("hostname -s && systemctl is-active yggdrasil altnet-window")
                if o.read().decode().splitlines()==["node3","active","active"]:
                    admins[c.name]=ssh
                    # The outer ExitStack closes the current admin connection after namespace cleanup.
                    return True
                ssh.close()
            except (OSError,EOFError,mesh["paramiko"].SSHException):
                pass
            return False
        wait(reconnect,bool,"node3 resumed with original services",150)
        saved=False
        report["thirdVmRestored"]=True

    try:
        for phase in ("locked","offline"):
            out=args.out/phase
            out.mkdir()
            if phase=="offline":
                c.close()
                c.stdin=None
                if args.save_node3:
                    admins[c.name].close()
                    saved=True
                    vm(args,"controlvm",args.save_node3,"savestate")
                    assert state(args)[0]=="saved"
                    def ssh_unavailable():
                        try:
                            with socket.create_connection((cfg[c.name]["host"],cfg[c.name]["port"]),2) as probe:
                                probe.settimeout(2)
                                return not probe.recv(64).startswith(b"SSH-")
                        except OSError:return True
                    assert ssh_unavailable()
                parallel([a,b],lambda e:e.cmd("offline"))
            services=parallel([a,b],lambda e:net(e,"only-directory","0" if phase=="locked" else "1"))
            assert services[a.name]==services[b.name]
            directory=services[a.name]
            new={e.name:net(e,"rotate") for e in (b,a)}
            assert len(set(new.values()))==2 and not used.intersection(new.values())
            used.update(new.values())
            wait(lambda:net(a,"ping",new[b.name]),bool,"new QA routers connected",130)
            parallel([a,b],lambda e:wait(lambda:net(e,"ping",directory["available"]),bool,"remaining independent directory",135))
            assert not any(parallel([a,b],lambda e:net(e,"ping",directory["excluded"])).values())
            if phase=="offline":
                def open_again(e):
                    e.cmd("online")
                    assert e.cmd("unlock",password=passwords[e.name])==ids[e.name]
                parallel([a,b],open_again)
            parallel([a,b],lambda e:wait(lambda:net(e,"probe",new[peer[e.name]]),bool,"new sync listener",100))
            assert not any(parallel([a,b],lambda e:net(e,"probe",last[peer[e.name]])).values())
            assert not net(a,"probe",last[c.name])
            signs={a.name:"Маяк "+phase,b.name:"Стриж "+phase}
            parallel([a,b],lambda e:e.cmd("rename_fast",name=air["names"][e.name],callsign=signs[e.name]))
            parallel([a,b],lambda e:wait(lambda:e.cmd("contact_labels"),lambda labels:signs[peer[e.name]] in labels.get(ids[peer[e.name]],""),"fresh signed profile on "+e.name,170))
            print("PASS",phase,"both new signed contacts arrived after simultaneous rotation",flush=True)
            result=call(a,b,net,new,ids,signs,out)
            if phase=="locked":
                assert c.cmd("is_locked")
            elif args.save_node3:
                assert state(args)[0]=="saved"
            report[phase]=dict(result,old={n:last[n] for n in new},new=new,thirdProfile=phase,vmSaved=bool(saved),directory=directory)
            (out/"result.json").write_text(json.dumps(report[phase],ensure_ascii=False,indent=2),encoding="utf-8")
            last.update(new)
            print("PASS",phase,"direct call, both audio directions and speaking indicators",flush=True)
    finally:
        resume()
    report["initialTrustOnly"]=True
    (args.out/"result.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
