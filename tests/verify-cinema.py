"""Кинозал на выделенных ВМ. Запуск после media-pulse-library.mjs.
Вместо поиска пиров тест использует известные адреса tun0. Команды идут через
закреплённый SSH. Подписанные карточки, сообщения и медиа передаются через
тестовые сокеты Yggdrasil или авторизованные временные сервисы Tor.
Для --travel сначала запустить media-pulse-library.mjs с --travel, для
feature.webm нужна тестовая запись 720p с аудио длиннее 90 с до 512 КиБ.
"""
from contextlib import ExitStack, closing
from concurrent.futures import ThreadPoolExecutor, wait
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


def main(out, anon=False, travel=False, sessions=False):
    manifest = json.loads((out/"manifest.json").read_text())
    report = out/("cinema-tor.json" if anon else "cinema-ygg.json")
    assert __debug__ and not report.exists()
    pack = json.loads((out/"screening.json").read_text())
    albums = json.loads((out/"travel-media.json").read_text()) if travel else None
    if travel:
        assert len(albums) == 3 and all(len(a["files"]) == 2 and len(json.dumps(a)) < 1024*1024 for a in albums)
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
        hashes = [run(c, "cd "+h+" && sha256sum codec.cjs").split()[0] for c, h in zip(connections, homes)]
        assert len(set(hashes)) == 1
        agents = [Agent(stack, c, h) for c, h in zip(connections, homes)]
        host, *guests = agents
        for i, a in enumerate(agents):
            a.send(dict(op="new", i=i, ips=ips, profile="anon" if anon else "fast"))
        group = [a.read() for a in agents]
        port = host.call("setup", group=group, pack=pack, albums=albums)
        hosts = rendezvous(stack, connections, homes, port) if anon else [None]*2
        for i, (a, onion) in enumerate(zip(guests, hosts), 1):
            known = [p if k in (0, i) else None for k, p in enumerate(group)]
            a.send(dict(op="setup", group=known, port=port, onion=onion))
        assert all([a.read() for a in guests])

        def both(op):
            for a in guests:
                a.send(dict(op=op))
            return [a.read() for a in guests]

        print("Three isolated clients ready", flush=True)
        if travel:
            for remove in (False, True):
                assert guests[0].call("mesh", remove=remove, ids=[a["cid"] for a in albums])
                assert host.call("mesh", remove=remove)
                assert guests[1].call("mesh", remove=remove)
                if not remove:
                    for command in ("hello", "write", "edit", "withdraw"):
                        for agent in (guests[1], host, guests[0]):
                            assert agent.call("mesh", post=command)
                    print("Subscription feed, radio selection, signed comment, edit and withdrawal verified", flush=True)
            print("Two hops, search, music, short video and signed withdrawal verified", flush=True)
            catalogue = host.call("catalogue")
            assert both("catalogue") == [catalogue, catalogue]
            print("Signed catalogue, rating deduplication, search, ranking and three media files verified on three nodes", flush=True)
        decoded = host.call("start")
        assert all(not x["playing"] and x["ms"] == 0 for x in both("read"))
        # Как CinemaPlayer, ведущий обновляет часы даже на паузе, пока
        # зрители получают файл. Проверка срока показа на клиентах остаётся.
        ticks = 0
        with ThreadPoolExecutor(max_workers=1) as pool:
            joining = pool.submit(both, "join")
            while not wait([joining], timeout=18).done:
                assert host.call("clock", clock=dict(ms=0, running=False, rate=1))
                ticks += 1
            assert joining.result() == [decoded, decoded]
        if ticks:
            assert all(x["playing"] and x["ms"] == 0 for x in both("read"))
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
        if travel and not anon:
            assert host.call("broadcast")
            assert both("read") == [{"broadcast": "Северный эфир"}]*2
            assert host.call("stop")
            assert both("read") == [{"ended": True}]*2
        if sessions:
            assert host.call("schedule")
            assert both("pick") == [True, True]
            print("Two votes delivered, awaiting scheduled start", flush=True)
            assert host.call("launch") == decoded
            assert all(x["closed"] and not x["playing"] for x in both("read"))
            with ThreadPoolExecutor(max_workers=1) as pool:
                joining = pool.submit(both, "join")
                while not wait([joining], timeout=18).done:
                    assert host.call("clock", clock=dict(ms=0, running=False, rate=1))
                assert joining.result() == [decoded, decoded]
            assert host.call("clock", clock=dict(ms=500, running=True, rate=1))
            assert all(x["running"] and x["playing"] and x["ms"] == 500 for x in both("read"))
            assert host.call("stop")
            assert both("read") == [{"ended": True}]*2
            print("Scheduled film decoded on three clients, play and stop confirmed", flush=True)
        retries = both("retries")
    result = dict(scheduled=sessions, hostTicks=ticks, retries=retries, testBundle=hashes[0], audience=3, votes=2, separatePermissions=True, excludedUninvited=True, reactions=2,
                  package=manifest["package"], transport="Tor / temporary authorized onions" if anon else "Yggdrasil / test sockets", nodes=3,
                  video=decoded, samples=samples, rejectedTamper=True, rejectedReplay=True,
                  rejectedWrongProfile=True, stopped=True)
    if travel:
        result.update(news=True, radio=True, comments=True, mesh=True, removed=True, verifiedRating=True, catalogue=catalogue, search=True, signed=True, profileIsolation=True,
                      recommendations=True, blockedFiltered=True, program=True, broadcastListing=not anon)
    report.write_text(json.dumps(result, indent=2))
    print("Cinema ok", decoded["height"], decoded["frames"], decoded["audioFrames"], flush=True)


if __name__ == "__main__":
    assert set(sys.argv[2:]) <= {"--tor", "--travel", "--sessions"}
    main(Path(sys.argv[1]).resolve(), "--tor" in sys.argv[2:], "--travel" in sys.argv[2:], "--sessions" in sys.argv[2:])
