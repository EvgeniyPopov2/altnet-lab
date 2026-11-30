"""Три установленных клиента. Проверяются фактический звук, одновременные голоса и экран каждого участника."""
import argparse
import array
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from itertools import combinations
import json
import math
from pathlib import Path
import re
import runpy
import shlex
import time
import wave

mesh = runpy.run_path(str(Path(__file__).with_name("verify-identity-mesh.py")))
pair = mesh["voice"]
tones = {"node1":440, "node2":880, "node3":1220}


class Endpoint(pair["Endpoint"]):
    def __init__(self, name, config):
        self.name = name
        self.ssh = mesh["PinnedSSH"]({"authTimeout":45, **config})
        self.started = False
        self.stdin = None

    def close(self):
        try:
            if self.stdin:
                self.stdin.channel.shutdown_write()
                deadline = time.monotonic() + 30
                while not self.stdin.channel.exit_status_ready() and time.monotonic() < deadline:
                    time.sleep(.15)
                if not self.stdin.channel.exit_status_ready():
                    return
            temp = getattr(self, "temp", "")
            if re.fullmatch(r"/tmp/altnet-voice-test\.[A-Za-z0-9]{8}", temp):
                _, out, _ = self.ssh.exec_command("rm -rf -- "+shlex.quote(temp))
                out.channel.recv_exit_status()
        finally:
            self.ssh.close()


def parallel(endpoints, action):
    with ThreadPoolExecutor(len(endpoints)) as pool:
        return dict(zip([e.name for e in endpoints], pool.map(action, endpoints)))


def visible(state, members, talking):
    if state["phase"] != "connected":
        return False
    names = {p["name"].removesuffix(" · Вы"): p["speaking"] for p in state["people"]}
    return set(names) == set(members) and {k for k,v in names.items() if v} == set(talking)


def check_sound(path, expected):
    with wave.open(str(path)) as f:
        assert f.getparams()[:3] == (1,2,16000)
        data = array.array("h", f.readframes(f.getnframes()))
    size = 800
    filters = {n: [complex(math.cos(2*math.pi*hz*i/16000), math.sin(2*math.pi*hz*i/16000))
                   for i in range(size)] for n,hz in tones.items()}
    consecutive = longest = analyzed = 0
    for offset in range(0, len(data)-size+1, size):
        frame = data[offset:offset+size]
        levels = {n:2*abs(sum(x*y for x,y in zip(frame,coeff)))/size for n,coeff in filters.items()}
        # Every intended voice must be present in the SAME window. A node's own marker must be absent.
        good = all(v > 700 if n in expected else v < 500 for n,v in levels.items())
        consecutive = consecutive+1 if good else 0
        longest = max(consecutive,longest)
        analyzed += 1
    assert analyzed >= 30 and longest >= 12, (path.name, sorted(expected), longest)
    return {"received":sorted(expected),"sameWindowSeconds":round(longest*size/16000,2)}


def main(args):
    config = json.loads(args.connections.read_text(encoding="utf-8-sig"))
    args.out.mkdir(parents=True, exist_ok=False)
    report = {"scenarios": {}}
    with ExitStack() as stack:
        nodes = []
        for name in tones:
            e = Endpoint(name, config[name])
            stack.callback(e.close)
            nodes.append(e)
        parallel(nodes, lambda e:e.start(args.browser))
        nodes[0].cmd("join")
        nodes[0].wait(lambda s:s["phase"] == "waiting")
        assert nodes[0].cmd("capture_count") == 0
        parallel(nodes[1:], lambda e:e.cmd("join"))
        parallel(nodes, lambda e:e.wait(lambda s:visible(s, tones, [])))
        report["routes"] = parallel(nodes, lambda e:e.cmd("room_routes"))
        assert all({p["peer"] for p in v}==set(tones)-{n} for n,v in report["routes"].items())
        assert all(v==1 for v in parallel(nodes, lambda e:e.cmd("capture_count")).values())
        print("PASS three members, three pinned links, one microphone per client",flush=True)

        def scenario(active, senders, listeners, roster, prefix=''):
            label = prefix + "-".join(senders)
            actors = [e for e in active if e.name in senders]
            parallel(listeners, lambda e:e.cmd("record"))
            parallel(actors, lambda e:e.cmd("play_room"))
            states = parallel(active, lambda e:e.wait(lambda s:visible(s,roster,senders)))
            if len(senders)==2:
                witness = next(e for e in active if e.name not in senders)
                witness.cmd("screen")
                witness.copy("speaker.png",args.out/(label+"-on-"+witness.name+".png"))
            # Record past initial Pulse buffering and retain a complete repeated sentence.
            time.sleep(8 if len(senders)==1 else 4)
            def received(e):
                e.cmd("measure",label="incoming")
                dest = args.out/(label+"-on-"+e.name+".wav")
                e.copy("incoming.wav",dest)
                return check_sound(dest,set(senders)-{e.name})
            audio = parallel(listeners, received)
            parallel(actors, lambda e:e.cmd("stop"))
            parallel(active,lambda e:e.wait(lambda s:visible(s,roster,[])))
            print("PASS",label,audio,flush=True)
            return {"audio":audio,"ui":{k:v["text"] for k,v in states.items()}}

        for count in (1,2):
            for group in combinations(tones,count):
                report["scenarios"]["+".join(group)] = scenario(nodes,group,nodes,tones)
        # A departing participant must disappear and free its microphone. Others keep their call.
        a,b,c = nodes
        c.cmd("leave")
        pair_nodes = [a,b]
        parallel(pair_nodes,lambda e:e.wait(lambda s:visible(s,["node1","node2"],[])))
        deadline=time.monotonic()+8
        while c.cmd("capture_count") and time.monotonic()<deadline:
            time.sleep(.2)
        assert c.cmd("capture_count")==0
        report["afterLeave"]=scenario(pair_nodes,["node2"],[a],["node1","node2"],"after-leave-")
        c.cmd("join")
        parallel(nodes,lambda e:e.wait(lambda s:visible(s,tones,[])))
        c.cmd("mute")
        c.wait(lambda s:any(p["id"]=="local" and p["muted"] for p in s["people"]))
        assert c.cmd("capture_count")==0
        c.cmd("play_room")
        parallel(pair_nodes, lambda e:e.cmd("record"))
        time.sleep(2)
        for e in pair_nodes:
            assert visible(e.cmd("state"),tones,[])
            e.cmd("measure",label="muted")
            dest=args.out/("muted-node3-on-"+e.name+".wav")
            e.copy("muted.wav",dest)
            with wave.open(str(dest)) as f:
                samples=array.array("h",f.readframes(f.getnframes()))
            assert len(samples)>10000 and max(map(abs,samples))<150
        c.cmd("stop")
        c.cmd("unmute")
        report["afterRejoin"]=scenario(nodes,["node3"],pair_nodes,tones,"after-rejoin-")
        parallel([b,c],lambda e:e.cmd("leave"))
        a.wait(lambda s:s["phase"]=="waiting" and len(s["people"])==1)
        assert a.cmd("capture_count")==0
        a.cmd("leave")
        time.sleep(1)
        assert all(v==0 for v in parallel(nodes,lambda e:e.cmd("capture_count")).values())
        report.update(leftAndRejoined=True,mutedOnBoth=True,microphonesReleased=True)
        (args.out/"result.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        print("PASS leave, retained pair, rejoin, mute and release",flush=True)

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("connections",type=Path)
    p.add_argument("out",type=Path)
    p.add_argument("--browser",default="/opt/altnet-browser/altnet-browser")
    main(p.parse_args())
