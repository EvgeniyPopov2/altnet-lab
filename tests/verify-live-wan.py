"""Два ретранслятора в лаборатории и два внешних зрителя. Нужен проверенный SSH стенда."""
from contextlib import ExitStack, closing
import hashlib
import json
from pathlib import Path
import re
import runpy
import time

HERE=Path(__file__).resolve().parent
lab=runpy.run_path(str(HERE/"verify-network-names.py"))
run=lab["run"]
Gate=runpy.run_path(str(HERE/"verify-keeper-wan.py"))["Gate"]
viewer=runpy.run_path(str(HERE/"live-wan-ubuntu.py"))
source=lab["intro"]+'''
os.environ.update(HOME=os.getcwd(),TMPDIR=os.getcwd(),XDG_DATA_HOME=os.getcwd())
'''+(HERE/"live-wan-peer.py").read_text(encoding="utf-8")


def check_reply(reply):
    if isinstance(reply,dict) and "error" in reply:
        raise RuntimeError("agent",reply["error"],reply["lines"])
    return reply


def calibrate(agent):
    readings=[]
    for _ in range(8):
        start=time.perf_counter_ns()
        other=check_reply(agent.call("clock"))
        end=time.perf_counter_ns()
        readings.append((end-start,other-(start+end)//2))
    return min(readings)


def measure(agents):
    clocks=[calibrate(a) for a in agents]
    assert max(rtt for rtt,offset in clocks)<80_000_000
    deadline=time.perf_counter_ns()+2_000_000_000
    for a,(_,offset) in zip(agents,clocks):
        a.send(dict(op="cut",at=deadline+offset))
    replies=[check_reply(a.read()) for a in agents]
    assert all(r["blind"] for r in replies)
    times=[r["at"]-offset for r,(_,offset) in zip(replies,clocks)]
    return dict(skewMs=round((max(times)-min(times))/1e6,2),
                uncertaintyMs=round(sum(rtt for rtt,offset in clocks)/2e6,2))


def verify(folder,manifest,ssh,delivery,*,candidate=False,anticipate=False,standby=False,balanced=False):
    standby = standby or balanced
    assert not (anticipate and standby)
    assert __debug__ and not (folder/"wan.json").exists()
    entries=dict(manifest["entries"])
    if candidate:
        # Все модули, которые загружаются относительно __file__, живут в каталоге
        # одноразового клиента. Установка проверяется отдельно.
        for file in ("air_relay.py","air_live.py"):
            entries["Browser/altnet-linux/"+file]=hashlib.sha256(
                (viewer["LINUX"]/file).read_bytes()).hexdigest()
    code=viewer["digest"](entries)
    for name in viewer["MODULES"]:
        file=viewer["LINUX"]/(name+".py")
        assert hashlib.sha256(file.read_bytes()).hexdigest()==entries["Browser/altnet-linux/"+file.name]
    data=dict(package=manifest["package"],candidate=candidate,modules=code,synthetic=True,overlay="Yggdrasil",entry="Tor",viewers=2)
    def event(key,value):
        data[key]=value
        (folder/"progress.json").write_text(json.dumps(data,indent=2))
        print(key,value,flush=True)
    with ExitStack() as stack:
        clients=[]
        agents=[]
        for i in (1,2,3):
            c=stack.enter_context(closing(ssh(i)))
            assert run(c,"hostname;cat /opt/altnet-browser/BUILD-SHA256").splitlines()==["node"+str(i),manifest["package"]]
            assert not run(c,"ss -6Htnl 'sport >= :17910 and sport <= :17913'")
            home=run(c,"umask 077; mktemp -d /dev/shm/altnet-names.XXXXXXXX")
            assert re.fullmatch('/dev/shm/altnet-names[.][a-zA-Z0-9]{8}',home)
            stack.callback(lab["cleanup"],c,home)
            clients.append(c)
            script=source
            if candidate:
                with c.open_sftp() as files:
                    for module in viewer["MODULES"]:
                        name=module+".py"
                        files.put(str(viewer["LINUX"]/name),home+"/"+name)
                for module in viewer["MODULES"]:
                    name=module+".py"
                    assert run(c,"sha256sum "+home+"/"+name).split()[0]==entries["Browser/altnet-linux/"+name]
                script=script.replace("import contact_air as air","sys.path.insert(0,os.getcwd());import contact_air as air")
            agents.append(lab["Agent"](stack,c,home,script))
        local=[check_reply(a.call("init",role=r)) for a,r in zip(agents,("Host","Relay","Relay"))]
        gates={i:[Gate(stack,clients[k],i,code,live=True) for k in (i-3,0)] for i in (4,5)}
        invites={}
        def offer(name,value):
            for pair in gates.values():
                for g in pair:g.exchange(name,value=value)
        for i,(first,other) in gates.items():
            assert first.invite["key"]!=other.invite["key"]
            invites[i]=dict(first.invite,backup=other.invite)
        offer("config",dict(purpose="live-balance-v1" if balanced else "live-standby-v1" if standby else "live-trend-v1" if anticipate else "live-wan-v1"))
        status=stack.enter_context(delivery(invites))
        def wait(name,timeout,subset=None):
            selected=subset or gates
            deadline=time.monotonic()+timeout
            next_check=0
            rows={}
            while time.monotonic()<deadline:
                for i,(first,other) in gates.items():
                    if i not in selected or i in rows:continue
                    record=first.exchange(name) or other.exchange(name)
                    if record:
                        rows[i]=record
                        print("received",i,name,flush=True)
                if len(rows)==len(selected):return [rows[i] for i in selected]
                if time.monotonic()>=next_check:
                    status()
                    next_check=time.monotonic()+12
                time.sleep(.6)
            raise TimeoutError(name)
        group=local+wait("livePeer",620)
        for k in ("id","address","device","certificate"):
            assert len({v[k] for v in group})==5
        event("distinctEndpoints",5)
        for agent in agents:
            loaded=check_reply(agent.call("start",group=group))
            assert loaded==[entries["Browser/altnet-linux/"+f] for f in ("air_relay.py","air_live.py")]
        event("verifiedActiveCode",True)
        def diagnostics():
            for i,a in enumerate(agents,1):
                try:
                    rows=check_reply(a.call('trace'))
                    (folder/f'node{i}.json').write_text(json.dumps(rows))
                except Exception:pass
        stack.callback(diagnostics)
        offer("link",local)
        assert all(wait("connected",285))
        event("verifiedControlPaths",True)
        if standby:event("simultaneous",True)
        for g in gates[4]:g.exchange("go",value=True)
        if not standby:
            assert all(wait("probe",150,[4]))
            main=check_reply(agents[0].call("paired"))
            assert main in (1,2)
            baseline=check_reply(agents[0].call("distribution"))
            for g in gates[4]:g.exchange("sample",value=True)
            assert all(wait("paired",75,[4]))
            finish=check_reply(agents[0].call("distribution"))
            delta={k:(v-baseline[k] if isinstance(v,int) else [x-y for x,y in zip(v,baseline[k])])
                   for k,v in finish.items()}
            event("distribution",delta)
            assert min(delta["skipped"])>0 and delta["audio"][0]==delta["audio"][1]>0
            assert delta["videoSaved"]>0 and delta["videoQueued"]>0
            if anticipate:
                assert all(wait("survived",60,[4]))
                forecast=check_reply(agents[0].call("proactive"))
                assert forecast["earlier"]>=0 and forecast["switched"]==1
                assert forecast["helpers"]==2 and forecast["slowNode"]==main+1
                event("preemption",forecast)
            else:
                event("singleCut",dict(node=main+1,**measure([agents[main]])))
                assert all(wait("survived",60,[4]))
                assert check_reply(agents[main].call("resume")) is True
                event("resumed",True)
        for g in gates[5]:g.exchange("go",value=True)
        offer("together",True)
        assert all(wait("ready",210))
        event("before",check_reply(agents[0].call("tree",direct=False)))
        if balanced:
            offer("sample",True)
            reports=wait("balance",160)
            event("reports",reports)
            event("after",check_reply(agents[0].call("tree",direct=False)))
            event("stableHD",all(viewer["stable_hd"](r) for r in reports))
        else:
            event("cut",measure(agents[1:]))
            offer("cutComplete",True)
            reports=wait("liveReport",210)
            event("reports",reports)
            event("after",check_reply(agents[0].call("tree",direct=True)))
        offer("finish",True)
        assert all(wait("closed",120))
        event("viewersClosed",True)
        if balanced:
            assert all(r["rx"]>65536 and r["tx"]>0 and r["steady"][0]==30 for r in reports)
            assert all(r["steady"][1]>=90 and r["steady"][4]>=1200 for r in reports)
        else:
            assert data["cut"]["skewMs"]+data["cut"]["uncertaintyMs"]<100
            assert data["before"]["branches"]==data["after"]["branches"]==2
            for i,report in enumerate(reports):
                viewer["check_media"](report)
                assert bool(report["parallel"])==(i==0 and not standby)
    data["verified"]=True
    (folder/"wan.json").write_text(json.dumps(data,indent=2))
