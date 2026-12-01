"""Measure a moving screen and three simultaneous speakers with one constrained Yggdrasil receiver."""
import argparse
from contextlib import contextmanager, ExitStack
from ipaddress import IPv6Address, IPv6Network
import json
from pathlib import Path
import runpy
import secrets
import shlex
import tempfile
import time
import wave

room = runpy.run_path(str(Path(__file__).with_name("verify-contact-air.py")))
mesh = room["mesh"]
parallel = room["parallel"]


def command(client, *argv):
    _, stdout, stderr = client.ssh.exec_command(shlex.join(argv))
    output = stdout.read().decode()
    if stdout.channel.recv_exit_status():
        raise RuntimeError(stderr.read().decode()[-300:])
    return output


def overlay(client):
    links = json.loads(command(client, "ip", "-j", "-6", "address", "show"))
    return next((link["ifname"], a["local"]) for link in links for a in link["addr_info"]
                if IPv6Address(a["local"]) in IPv6Network("200::/7") and a["prefixlen"] == 7)


@contextmanager
def constrain(receiver, peers, rate):
    interface, _ = overlay(receiver)
    device = "airqa" + secrets.token_hex(4)
    def sudo(*args):
        return command(receiver, "sudo", "-n", *args)
    with ExitStack() as cleanup:
        # Adding exclusive objects fails safely when another test owns the ingress hook.
        sudo("ip", "link", "add", device, "type", "ifb")
        cleanup.callback(sudo, "ip", "link", "del", device)
        sudo("ip", "link", "set", device, "up")
        sudo("tc", "qdisc", "add", "dev", device, "root", "handle", "1:", "netem",
             "limit", "16", "rate", str(rate) + "kbit")
        sudo("tc", "qdisc", "add", "dev", interface, "ingress")
        cleanup.callback(sudo, "tc", "qdisc", "del", "dev", interface, "ingress")
        for i, peer in enumerate(peers):
            _, address = overlay(peer)
            sudo("tc", "filter", "add", "dev", interface, "ingress", "protocol", "ipv6",
                 "pref", str(100+i), "flower", "src_ip", address+"/128", "ip_proto", "tcp",
                 "action", "mirred", "egress", "redirect", "dev", device)
        def byte_count():
            stats = json.loads(sudo("tc", "-s", "-j", "qdisc", "show", "dev", device))
            return next(s["bytes"] for s in stats if s["kind"] == "netem")
        yield byte_count


def phase(nodes, seconds):
    parallel(nodes, lambda n:n.cmd("record"))
    parallel(nodes, lambda n:n.cmd("play_duplex"))
    def video(n):
        assert n.cmd("hd_count_frames", seconds=seconds)
        heights = set()
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            view = n.cmd("hd_view")
            heights.add(view["height"])
            time.sleep(.5)
        view = n.cmd("hd_view")
        return {"visibleFps":round(view["painted"]/seconds, 2), "heights":sorted(heights),
                "distinctDecoded":view["distinct"]}
    views = parallel(nodes[1:], video)
    with tempfile.TemporaryDirectory() as scratch:
        def audio(n):
            n.cmd("measure")
            raw = Path(scratch)/(n.name+".raw")
            n.copy("received.raw", raw)
            wav = raw.with_suffix(".wav")
            with wave.open(str(wav), "wb") as stream:
                stream.setparams((1,2,16000,0,"NONE","not compressed"))
                stream.writeframes(raw.read_bytes())
            try:
                return room["room"]["check_sound"](wav,set(room["names"])-{n.name})
            except AssertionError as error:
                return {"failure":str(error)}
        heard = parallel(nodes, audio)
    parallel(nodes, lambda n:n.cmd("stop"))
    connections = parallel(nodes, lambda n:len(n.cmd("air_routes")))
    return {"video":views, "audio":heard, "connections":connections}


def verify(args):
    config = json.loads(args.connections.read_text(encoding="utf-8-sig"))
    report = {"rateKbit":args.rate, "seconds":args.seconds, "phases":{}}
    def record(label, result):
        report["phases"][label] = result
        args.result.write_text(json.dumps(report,indent=2),encoding="utf-8")
        print(label, json.dumps(result), flush=True)
    with ExitStack() as stack:
        nodes = []
        for name in room["names"]:
            n = mesh["Endpoint"](name, {**config[name],"authTimeout":45})
            stack.callback(n.close)
            nodes.append(n)
        parallel(nodes, lambda n:n.start("/opt/altnet-browser/altnet-browser", contact_air=True))
        ids = parallel(nodes, lambda n:mesh["provision"](n, room["names"][n.name], secrets.token_urlsafe(24)))
        cards = parallel(nodes, lambda n:n.cmd("export"))
        def trust(n):
            for peer in nodes:
                if n is not peer:
                    assert n.cmd("trust", token=cards[peer.name], expected=ids[peer.name], wrong=ids[n.name])
        parallel(nodes, trust)
        host = nodes[0]
        host.cmd("air_server")
        room["wait"](host,lambda s:s["phase"]=="choose")
        for guest in nodes[1:]:
            room["click"](host,'[data-air-contact="'+ids[guest.name]+'"]')
        room["action"](host,"create")
        parallel(nodes[1:],lambda n:room["wait"](n,lambda s:s["phase"]=="invited"))
        parallel(nodes[1:],lambda n:room["action"](n,"accept"))
        parallel(nodes,lambda n:room["wait"](n,lambda s:s["phase"]=="connected" and len(s["people"])==3))
        parallel(nodes,lambda n:n.cmd("air_test_tones"))
        parallel(nodes,lambda n:n.cmd("hd_limit", send=n is host, format="720p30"))
        host.cmd("hd_screen",start=True)
        host.cmd("hd_motion")
        print("Three participants connected, screen shared",flush=True)
        time.sleep(6)
        record("before", phase(nodes,args.seconds))
        with constrain(nodes[2],nodes[:2],args.rate) as count:
            start = count()
            result = phase(nodes,args.seconds)
            result["shapedBytes"] = count()-start
            record("limited",result)
        record("restored",phase(nodes,args.seconds))
        host.cmd("hd_screen",start=False)
        room["action"](host,"leave")
    for result in report["phases"].values():
        assert all(v["distinctDecoded"]>1 for v in result["video"].values()), "Missing remote moving screen"
        assert all("received" in v for v in result["audio"].values()), "Missing simultaneous voices"
        assert set(result["connections"].values())=={2}, "Missing authenticated route"
    assert report["phases"]["limited"]["shapedBytes"]>4096, "Traffic did not cross the test shaper"


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("connections",type=Path)
    cli.add_argument("result",type=Path)
    cli.add_argument("--seconds",type=int,choices=range(8,41),default=16)
    cli.add_argument("--rate",type=int,choices=range(95,2001),default=180)
    verify(cli.parse_args())
