"""Кинозал на выделенных ВМ. Запуск после media-pulse-library.mjs.
Вместо поиска пиров тест использует известные адреса tun0. Команды идут через
закреплённый SSH, ленты и публичный фильм передаются между узлами по Yggdrasil.
"""
from contextlib import ExitStack, closing
from pathlib import Path
import ipaddress
import json
import re
import runpy
import sys
import tempfile

prior = runpy.run_path(str(Path(__file__).with_name("verify-network-recovery.py")))
test = prior["test"]
run = test["run"]


class Agent(test["Agent"]):
    def __init__(self, stack, c, home):
        self.stdin, self.stdout, self.stderr = c.exec_command(
            "cd "+home+" && HOME=$PWD TMPDIR=$PWD ./node codec.cjs", timeout=150)
        stack.callback(self.close)

    def read(self):
        reply = super().read()
        if isinstance(reply, dict) and "error" in reply:
            raise RuntimeError(reply["error"], reply["location"])
        return reply


def rendezvous(stack, connections, homes, port):
    # Отдельный временный сервис с обязательной авторизацией для каждого зрителя.
    hosts = []
    for i in (1, 2):
        def control(n, ports):
            script = "ports="+repr(ports)+"\n"+test["control"]
            return test["Agent"](stack, connections[n], homes[n], script, True)
        sender, guest = control(0, [port]), control(i, [])
        sender.read()
        key = guest.read()
        sender.send(key)
        guest.send(key)
        host = sender.read()
        assert len(host) == 1 and not guest.read()
        guest.send(host)
        sender.send([])
        assert guest.read() and sender.read()
        hosts.append(host[0])
    return hosts


def main(out, anon=False):
    manifest = json.loads((out/"manifest.json").read_text())
    report = out/("cinema-tor.json" if anon else "cinema-ygg.json")
    assert __debug__ and not report.exists()
    pack = json.loads((out/"screening.json").read_text())
    assert len(pack["files"]) == 2 and len(json.dumps(pack)) < 1024*1024
    with tempfile.TemporaryDirectory(dir=out) as d:
        path = Path(d)
        node = "node-v24.13.0-linux-x64.tar.xz"
        (path/node).hardlink_to(out/node)
        test["lab"]["prepare"](path)
    with ExitStack() as stack:
        connections = [stack.enter_context(closing(test["ssh"](i))) for i in (1, 2, 3)]
        homes, ips = [], []
        for i, c in enumerate(connections):
            assert run(c, "hostname;cat /opt/altnet-browser/BUILD-SHA256").splitlines() == [
                "node"+str(i+1), manifest["package"]]
            assert not run(c, "ss -Htnl 'sport = :17938'")
            home = run(c, "umask 077; mktemp -d /dev/shm/altnet-names.XXXXXXXX")
            assert re.fullmatch('/dev/shm/altnet-names[.][a-zA-Z0-9]{8}', home)
            homes.append(home)
            stack.callback(test["cleanup"], c, home)
            addr = run(c, "ip -6 -o address show dev tun0 scope global | awk '{print $4}'|cut -d/ -f1")
            assert ipaddress.ip_address(addr) in ipaddress.ip_network("200::/7")
            ips.append(addr)
        assert len(set(ips)) == 3
        prior["prepare_clients"](out, connections, homes, "cinema-codec.mjs")
        agents = [Agent(stack, c, h) for c, h in zip(connections, homes)]
        host, *guests = agents
        for i, a in enumerate(agents):
            a.send(dict(op="new", i=i, ips=ips, profile="anon" if anon else "fast"))
        group = [a.read() for a in agents]
        port = host.call("setup", group=group, pack=pack)
        hosts = rendezvous(stack, connections, homes, port) if anon else [None]*2
        for a, onion in zip(guests, hosts):
            a.send(dict(op="setup", group=group, port=port, onion=onion))
        assert all([a.read() for a in guests])

        def both(op):
            for a in guests:
                a.send(dict(op=op))
            return [a.read() for a in guests]

        print("Three isolated clients ready", flush=True)
        decoded = host.call("start")
        assert all(not x["playing"] and x["ms"] == 0 for x in both("read"))
        assert both("join") == [decoded, decoded]
        print("Verified film and decoded audio and video on all three nodes", flush=True)
        assert both("respond") == [True, True]
        assert host.call("tally")
        assert all(x["count"] == 3 and x["votes"] == 2 for x in both("read"))
        samples = []
        for ms, running, rate in [(200, True, 1), (1350, False, 1), (2100, False, 1), (760, True, 1.25)]:
            assert host.call("clock", clock=dict(ms=ms, running=running, rate=rate))
            values = both("read")
            for x in values:
                assert (x["ms"], x["running"], x["rate"], x["playing"]) == (ms, running, rate, True)
                expected = min(decoded["duration"]-.05, (ms+max(0, x["delay"])*rate)/1000) if running else ms/1000
                assert abs(x["at"]-expected) < .02
            samples.append(values)
        assert both("replay") == [True, True]
        assert host.call("stop")
        assert both("read") == [{"ended": True}]*2
        assert both("replay") == [True, True]
        assert host.call("closed")
        first, second = both("read")
        assert first["closed"] and second == {"ended": True}
        assert host.call("stop")
        assert both("read") == [{"ended": True}]*2
    result = dict(audience=3, votes=2, separatePermissions=True, excludedUninvited=True, reactions=2,
                  package=manifest["package"], transport="Tor / temporary authorized onions" if anon else "Yggdrasil / test sockets", nodes=3,
                  video=decoded, samples=samples, rejectedTamper=True, rejectedReplay=True,
                  rejectedWrongProfile=True, stopped=True)
    report.write_text(json.dumps(result, indent=2))
    print("Cinema ok", decoded["height"], decoded["frames"], decoded["audioFrames"], flush=True)


if __name__ == "__main__":
    assert sys.argv[2:] in ([], ["--tor"])
    main(Path(sys.argv[1]).resolve(), bool(sys.argv[2:]))
