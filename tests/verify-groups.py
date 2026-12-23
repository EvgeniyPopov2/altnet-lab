"""Временные экземпляры группового чата на трёх ВМ. Запускать по очереди."""
from contextlib import ExitStack, closing
from pathlib import Path
import ipaddress
import json
import re
import runpy
import sys
import tempfile

lab = runpy.run_path(str(Path(__file__).with_name("verify-cinema.py")))
check_hosts = runpy.run_path(str(Path(__file__).with_name("story-lab-hosts.py")))["check_story_hosts"]
test, run = lab["test"], lab["run"]


def main(out, profile):
    assert __debug__ and profile in ("fast", "anon")
    version = json.loads((out / "manifest.json").read_text())["package"]
    report = out / f"groups-{profile}.json"
    assert not report.exists()
    with tempfile.TemporaryDirectory(dir=out) as d:
        path = Path(d)
        node = "node-v24.13.0-linux-x64.tar.xz"
        (path/node).hardlink_to(out/node)
        test["lab"]["prepare"](path)
    nodes = (1, 2, 3)
    with ExitStack() as stack:
        connections = [stack.enter_context(closing(test["ssh"](i))) for i in nodes]
        check_hosts(run, nodes, connections, version)
        homes, ips = [], []
        for c in connections:
            assert not run(c, "ss -Htnl 'sport = :17938'")
            home = run(c, "umask 077; mktemp -d /dev/shm/altnet-names.XXXXXXXX")
            assert re.fullmatch('/dev/shm/altnet-names[.][a-zA-Z0-9]{8}', home)
            homes.append(home)
            stack.callback(test["cleanup"], c, home)
            addr = run(c, "ip -6 -o address show dev tun0 scope global | awk '{print $4}'|cut -d/ -f1")
            assert ipaddress.ip_address(addr) in ipaddress.ip_network("200::/7")
            ips.append(addr)
        assert len(set(ips)) == 3
        lab["prior"]["prepare_clients"](out, connections, homes, "groups-codec.mjs")
        hashes = [run(c, "cd "+h+" && sha256sum codec.cjs").split()[0] for c, h in zip(connections, homes)]
        assert len(set(hashes)) == 1
        agents = [lab["Agent"](stack, c, h) for c, h in zip(connections, homes)]
        host, *guests = agents
        for i, a in enumerate(agents):
            a.send(dict(op="new", index=i, ips=ips, profile=profile))
        people = [a.read() for a in agents]
        port = host.call("setup", peers=people)
        endpoints = lab["rendezvous"](stack, connections, homes, port) if profile == "anon" else [None]*2
        for a, onion in zip(guests, endpoints):
            a.send(dict(op="setup", peers=people, port=port, onion=onion))
        assert [a.read() for a in guests] == [True, True]
        print(profile, "готовы три клиента", flush=True)
        for n in range(1, 5):
            for a in guests:
                a.send(dict(op="round", round=n))
            assert [a.read() for a in guests] == [True, True]
            if n < 3:
                assert host.call("collect", round=n)
            elif n == 3:
                assert host.call("quit")
            print(profile, "проверен этап", n, flush=True)
    with report.open("x") as f:
        json.dump(dict(vmByParticipant=nodes, synthetic=True, profile=profile, testBundle=hashes[0],
                       basePackage=version, transport="Tor authorized onions" if profile == "anon" else "Yggdrasil test sockets",
                       independentRoles=True, filteredChannels=True, pinnedTopic=True, messages=2, moderatedRemoval=True,
                       pollCounts=[[1, 1], [0, 1]], tasksCompleted=2, protectedPreferences=True, lockTopic=True,
                       replayIgnored=True, tamperRejected=True, otherProfileRejected=True, leaveAndDemotion=True), f, indent=2)


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(strict=True), sys.argv[2])
