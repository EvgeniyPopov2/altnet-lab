"""Приглашение и звонок на установленной Ubuntu с системными Tor и Yggdrasil."""
import argparse
from contextlib import ExitStack
import ipaddress
import json
from pathlib import Path
import re
import runpy
import secrets

here = Path(__file__).resolve().parent
suite = runpy.run_path(str(here / "verify-contact-meeting.py"))
mesh, command, wait = (suite[k] for k in ("mesh", "command", "wait"))
decode = runpy.run_path(str(here.parent / "browser/tor-browser/linux/join_link.py"))["decode"]
browser = "/opt/altnet-browser/altnet-browser"

# Сверяем подключение в самом Tor получателя и в живом пире его быстрого профиля.
route_probe = (here / "external-air-route.py").read_bytes()


def main(cfg, out):
    out.mkdir(parents=True, exist_ok=False)
    with ExitStack() as stack:
        def endpoint(name):
            e = mesh["Endpoint"](name, {"authTimeout":45, **cfg[name]})
            stack.callback(e.close)
            return e
        host, guest = endpoint("node1"), endpoint("node2")
        def unit(name):
            return command(host.ssh, ["systemctl","show","-p","ActiveState","--value",name]).strip()
        if unit("altnet-onion-entry") != "inactive":
            raise RuntimeError("Для проверки требуется выключенная точка входа на node1.")
        for kind in ("tor","yggdrasil"):
            command(guest.ssh, ["sudo","-n","python3","-IB","/opt/altnet-browser/Browser/altnet-linux/check_transport.py",kind])
        build = command(guest.ssh, ["cat","/opt/altnet-browser/BUILD-SHA256"]).strip()
        assert re.fullmatch("[0-9a-f]{64}", build)
        guest.start(browser)
        initial_peers = json.loads(command(guest.ssh, ["sudo","-n","yggdrasilctl","-json","getpeers"]))
        assert not initial_peers["peers"], "Для проверки первого входа требуется получатель без подключённых пиров."
        host.start(browser, contact_air=True, meeting_network=True)
        ids = {host.name:mesh["provision"](host, "Маяк", secrets.token_urlsafe(24))}
        wait(lambda:host.cmd("catalog_version"), bool, "каталог издателя", 90)
        stack.callback(lambda:command(host.ssh, ["sudo","-n","systemctl","stop","altnet-onion-entry"]))
        assert host.cmd("entry_on") == "ready"
        link = host.cmd("issue_link", qr=False)
        assert link.startswith("alt://join/v3/")
        host_address, _, _, _, _, peers = decode(link)
        assert peers and all(entry.startswith("onion://") for entry in peers)
        peer = json.dumps(peers)
        assert guest.cmd("network_storage") == dict(issuers=[],localMemberships=0,adminConfiguration=False)
        assert guest.cmd("before_register", link=link, desktop=True)
        ids[guest.name] = mesh["provision"](guest, "Стриж", secrets.token_urlsafe(24))
        guest.cmd("open_join", pending=True)
        print("Приглашение открыто до регистрации. Ожидаем соединения через Tor.",flush=True)
        claim = wait(lambda:host.cmd("link_state"),lambda v:v.get("state")=="request","запрос участника",420)
        assert claim["code"] == guest.cmd("link_state")["code"]
        suite["air"]["click"](host,"[data-link-approve]")
        wait(lambda:guest.cmd("link_state"),lambda v:v.get("joined"),"вход в сеть",180)
        assert guest.cmd("network_storage")["localMemberships"]==1
        route = wait(lambda:json.loads(command(guest.ssh, ["sudo","-n","python3","-IB","-",peer],route_probe)),
                     lambda evidence:all(evidence.values()), "фактический маршрут получателя", 240)
        print("Получатель вошёл, адрес onion и ключ активного пира совпали.",flush=True)
        # При снимке входящего вызова фон не должен содержать ранее выданную ссылку.
        host.cmd("contact_home")
        rows = json.loads(command(guest.ssh, ["ip","-j","-6","addr","show","up"]))
        guest_address, = [a["local"] for row in rows for a in row["addr_info"]
                          if a["scope"]=="global" and ipaddress.ip_address(a["local"]) in ipaddress.ip_network("200::/8")]
        def sockets(e, mode):
            assert mode == "media"
            raw = command(e.ssh, ["ss","-Htn6","state","established"])
            pairs = [re.findall(r"\[([\da-fA-F:]+)(?:%[\w.-]+)?\](?:%[\w.-]+)?:(\d+)",line) for line in raw.splitlines()]
            return [[a for a,_ in row] for row in pairs if len(row)==2 and any(p=="17911" for _,p in row)]
        call = suite["verify_call"](guest, host, sockets, {"node1":host_address,"node2":guest_address},
                                    ids, {"node1":"Эфир Маяк","node2":"Эфир Стриж"}, out, from_join=True)
        assert host.cmd("entry_off") == "off" and unit("altnet-onion-entry") == "inactive"
        report = dict(guestBuild=build, initialPeerCount=0, desktopLinkOpened=True, admitted=True, systemTransport=route, audio=call["audio"],
                      remoteSpeakerIndicators=True, captureReleased=True, temporaryEntryClosed=True)
        (out / "result.json").write_text(json.dumps(report, indent=2),encoding="utf8")
        print("Звонок и звук в обе стороны проверены. Временная точка выключена.",flush=True)


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("connections",type=Path,help="Закреплённые SSH-подключения node1 (издатель) и node2 (получатель)")
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    main(json.loads(args.connections.read_text(encoding="utf-8-sig")),args.output)
