"""Ограничить вход из публичного Yggdrasil службами AltNet. Остальные интерфейсы сохраняют свою политику."""
import argparse
import fcntl
import ipaddress
import json
from pathlib import Path
import subprocess

TABLE = "altnet_fast_ingress"
MARK = "AltNet fast ingress v1"
PEERS = Path("/etc/altnet-transport/trusted-service-peers.json")


def rules(trusted):
    if not isinstance(trusted,list) or len(trusted)>256:
        raise ValueError("Ожидается список адресов доверенных узлов.")
    peers = []
    for entry in trusted:
        addr=ipaddress.IPv6Address(entry)
        if not isinstance(entry,str) or "%" in entry or addr not in ipaddress.ip_network("200::/8"):
            raise ValueError("Нужен индивидуальный адрес узла Yggdrasil.")
        peers.append(str(addr))
    services = ""
    if peers:
        sources = ", ".join(sorted(set(peers)))
        services = f"ip6 saddr {{ {sources} }} tcp dport {{ 4001, 4005 }} accept"
    return f"""table ip6 {TABLE} {{
    comment "{MARK}"
    chain owned_by_altnet_v1 {{ }}
    chain incoming {{
        type filter hook input priority -5; policy accept;
        iifname != "lo" ip6 saddr 200::/7 jump from_mesh
    }}
    chain from_mesh {{
        ct state invalid drop
        ct state established,related accept
        icmpv6 type {{ destination-unreachable, packet-too-big, time-exceeded, parameter-problem, echo-request, echo-reply }} accept
        tcp dport {{ 17885-17889, 17908-17938, 17940-17941 }} accept
        {services}
        counter drop
    }}
    chain routed {{
        type filter hook forward priority -5; policy accept;
        ip6 saddr 200::/7 counter drop
    }}
}}
"""


def update(remove=False):
    with Path("/run/lock/altnet-fast-ingress.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        items=json.loads(subprocess.check_output(["nft","-j","list","tables"]))["nftables"]
        exists=any(row.get("table",{}).get("family")=="ip6" and row["table"].get("name")==TABLE for row in items)
        if exists:
            current=json.loads(subprocess.check_output(["nft","-j","list","table","ip6",TABLE]))["nftables"]
            if not any(row.get("chain",{}).get("name")=="owned_by_altnet_v1" for row in current):
                raise ValueError("Таблица правил принадлежит другой конфигурации.")
        commands=f"delete table ip6 {TABLE}\n" if exists else ""
        if not remove:
            trusted=json.loads(PEERS.read_bytes()) if PEERS.exists() else []
            commands+=rules(trusted)
        if commands:
            subprocess.run(["nft","--check","-f","-"],input=commands,text=True,check=True)
            subprocess.run(["nft","-f","-"],input=commands,text=True,check=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--remove",action="store_true",help="Удалить только правила AltNet")
    update(parser.parse_args().remove)

