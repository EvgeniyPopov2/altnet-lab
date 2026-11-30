"""Стенд Ubuntu. Оборвать обе внешние цепочки Tor хозяина, оставив SSH и loopback рабочими."""
import argparse
import ipaddress
import json
from pathlib import Path
import pwd
import re
import subprocess


def run(*args, **kwargs):
    return subprocess.run(args, check=True, capture_output=True, text=True, **kwargs).stdout


def endpoint(raw):
    address, port = raw.rsplit(":", 1)
    return ipaddress.ip_address(address.strip("[]").split("%")[0]), int(port)


def tor_connections():
    found = []
    for line in run("ss", "-Htnp", "state", "established").splitlines():
        process = re.search(r'"(?:tor|obfs4proxy)",pid=(\d+)', line)
        if not process:
            continue
        try:
            group = Path("/proc", process[1], "cgroup").read_text()
        except FileNotFoundError:
            continue
        if "tor@default.service" in group:
            owner = "main"
        elif "altnet-air-tor@" in group:
            owner = "reserve"
        else:
            continue
        local, peer = map(endpoint, line.split()[2:4])
        address = getattr(peer[0], "ipv4_mapped", None) or peer[0]
        if not address.is_loopback and not address.is_link_local:
            found.append((owner, local, peer))
    return found


def ss_address(addr):
    return f"[{addr}]" if addr.version == 6 else str(addr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status", "cut", "restore"))
    parser.add_argument("table", help="Уникальное имя для текущего испытания")
    args = parser.parse_args()
    table = args.table
    if not re.fullmatch(r"altnet_qa_[a-z0-9_]{1,32}", table):
        parser.error("Нужно имя таблицы стенда altnet_qa_…")
    if args.action == "restore":
        run("nft", "delete", "table", "inet", table)
        return
    rows = tor_connections()
    counts = {key: sum(owner == key for owner, _, _ in rows) for key in ("main", "reserve")}
    print(json.dumps(counts), flush=True)
    if args.action == "status":
        return
    if not all(counts.values()):
        raise RuntimeError("Перед обрывом требуется внешнее соединение у обоих процессов Tor")
    uid = pwd.getpwnam("debian-tor").pw_uid
    # create исключает изменение чужой таблицы. Ядро снимает блокировку через
    # 150 секунд, даже если SSH или управляющий процесс стенда завершится.
    rules = (f"create table inet {table}\n"
             f"add set inet {table} blocked {{ type uid; flags timeout; }}\n"
             f"add element inet {table} blocked {{ {uid} timeout 150s }}\n"
             f"add chain inet {table} output {{ type filter hook output priority -20; policy accept; }}\n"
             f'add rule inet {table} output oifname != "lo" meta skuid @blocked counter drop\n')
    run("nft", "-f", "-", input=rules)
    try:
        for _, local, peer in rows:
            run("ss", "-K", "state", "established", "src", ss_address(local[0]), "sport", "=", f":{local[1]}",
                "dst", ss_address(peer[0]), "dport", "=", f":{peer[1]}")
        if tor_connections():
            raise RuntimeError("Не все исходные TCP-соединения были закрыты")
    except BaseException:
        run("nft", "delete", "table", "inet", table)
        raise
    print("old-external-sockets=0")


if __name__ == "__main__":
    main()
