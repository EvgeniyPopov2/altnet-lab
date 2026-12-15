"""Закрепить публичный сертификат собеседника для личного звонка или группового эфира."""
import argparse
import fcntl
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import pwd
import re
import ssl
import subprocess
import tempfile

ETC = Path("/etc/altnet-browser")
VAULT = ETC / "voice"
CERT = VAULT / "local.crt"
KEY = VAULT / "local.key"
PEER = VAULT / "peer.crt"


def fingerprint(pem):
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest()


def write_once(path, data, gid=0, mode=0o644):
    if path.exists():
        if path.read_bytes() != data:
            raise ValueError(f"Отличается существующий файл {path}. Проверьте пару вручную.")
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        name = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fchown(f.fileno(), 0, gid)
            os.fchmod(f.fileno(), mode)
            os.fsync(f.fileno())
            os.link(name, path)
        finally:
            name.unlink(missing_ok=True)


def install_room(args):
    if not args.roster or not re.fullmatch(r"[A-Za-z0-9_.-]{1,15}", args.interface):
        raise ValueError("Задайте список участников и интерфейс Yggdrasil.")
    entries = json.loads(args.roster.read_text(encoding="utf-8"))
    if not isinstance(entries, list) or not 2 <= len(entries) <= 8:
        raise ValueError("Ожидается от двух до восьми участников.")
    members = {}
    pins, addresses = set(), set()
    for entry in entries:
        if set(entry) != {"name", "address", "cert", "sha256"}:
            raise ValueError("Нужны имя, адрес, открытый сертификат и сверенный отпечаток.")
        name, address = entry["name"], str(ipaddress.IPv6Address(entry["address"]))
        if (not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", name)
                or ipaddress.IPv6Address(address) not in ipaddress.IPv6Network("200::/8") or "%" in address):
            raise ValueError("Некорректное имя или адрес Yggdrasil.")
        path = args.roster.parent / entry["cert"]
        if path.stat().st_size > 8192:
            raise ValueError("Слишком большой сертификат.")
        pem = path.read_text(encoding="ascii").strip() + "\n"
        pin = fingerprint(pem)
        if (pem.count("-----BEGIN") != 1 or pin != entry["sha256"] or pin in pins
                or name in members or address in addresses):
            raise ValueError("Проверьте уникальность участников и отпечатки их сертификатов.")
        members[name] = (address, pin, pem)
        pins.add(pin)
        addresses.add(address)
    if args.self not in members or members[args.self][1] != fingerprint(CERT.read_text()):
        raise ValueError("Локальный сертификат отсутствует в списке.")
    source = members[args.self][0]
    links = json.loads(subprocess.check_output(["ip", "-j", "-6", "address", "show", "dev", args.interface]))
    if not any(ipaddress.IPv6Address(a["local"]) == ipaddress.IPv6Address(source)
               for link in links for a in link["addr_info"]):
        raise ValueError("Локальный адрес не принадлежит выбранному интерфейсу.")
    peers = []
    ordered = sorted(members)
    # Each edge has a stable dedicated port, including two incoming links on one host.
    from itertools import combinations
    if not 1024 <= args.room_port <= 65536 - len(ordered) * (len(ordered)-1)//2:
        raise ValueError("Некорректный диапазон портов.")
    for offset, (first, second) in enumerate(combinations(ordered, 2)):
        if args.self not in (first, second):
            continue
        name = second if first == args.self else first
        address, pin, pem = members[name]
        routes = json.loads(subprocess.check_output(["ip", "-j", "-6", "route", "get", address, "from", source]))
        if not routes or routes[0].get("dev") != args.interface:
            raise ValueError("Собеседник недоступен по заданному интерфейсу.")
        peer_cert = VAULT / ("room-" + pin + ".crt")
        write_once(peer_cert, pem.encode("ascii"))
        peers.append(dict(peer=address, port=args.room_port + offset, mode="listen" if first == args.self else "connect",
                          peerName=name, peerCert=str(peer_cert)))
    config = dict(interface=args.interface, source=source, selfName=args.self, cert=str(CERT), key=str(KEY), peers=peers)
    write_once(ETC / "voice-room.json", (json.dumps(config, indent=2) + "\n").encode())
    print("Участников в эфире:", len(ordered))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("operation", choices=("init", "trust", "room"))
    p.add_argument("--user", required=True)
    p.add_argument("--self", required=True)
    p.add_argument("--peer")
    p.add_argument("--mode", choices=("listen", "connect"))
    p.add_argument("--peer-cert", type=Path)
    p.add_argument("--sha256")
    p.add_argument("--port", type=int, default=17886)
    p.add_argument("--roster", type=Path)
    p.add_argument("--interface", default="tun0")
    p.add_argument("--room-port", type=int, default=17887)
    a = p.parse_args()
    account = pwd.getpwnam(a.user)
    if os.geteuid() or not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", a.self):
        p.error("Нужны root и допустимое имя локального узла")
    ETC.mkdir(mode=0o755, exist_ok=True)
    VAULT.mkdir(mode=0o750, exist_ok=True)
    os.chown(VAULT, 0, account.pw_gid)
    os.chmod(VAULT, 0o750)
    with (VAULT / ".pair.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if a.operation == "init":
            if not CERT.exists() and not KEY.exists():
                with tempfile.TemporaryDirectory(dir=VAULT) as stage:
                    key, cert = Path(stage)/"key", Path(stage)/"cert"
                    subprocess.run(["openssl", "req", "-x509", "-newkey", "ed25519", "-nodes",
                        "-days", "365", "-subj", "/CN=" + a.self,
                        "-addext", "basicConstraints=critical,CA:FALSE",
                        "-addext", "keyUsage=critical,digitalSignature",
                        "-addext", "extendedKeyUsage=serverAuth,clientAuth",
                        "-keyout", str(key), "-out", str(cert)], check=True)
                    write_once(KEY, key.read_bytes(), account.pw_gid, 0o640)
                    write_once(CERT, cert.read_bytes())
            # Проверяет и совпадение ключа с сертификатом при повторном запуске.
            ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(CERT, KEY)
            print(fingerprint(CERT.read_text()))
            return
        if a.operation == "room":
            install_room(a)
            return
        if not (a.mode and a.peer_cert and a.sha256 and a.peer and a.peer != a.self
                and re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", a.peer) and 1024 <= a.port <= 65535):
            p.error("Для trust задайте имя собеседника, режим, открытый сертификат и его SHA-256")
        pem = a.peer_cert.read_text(encoding="ascii").strip() + "\n"
        if (len(pem) > 8192 or pem.count("-----BEGIN") != 1 or fingerprint(pem) != a.sha256.lower()
                or fingerprint(CERT.read_text()) == a.sha256.lower()):
            raise ValueError("Не удалось подтвердить закреплённый сертификат участника")
        route = json.loads((ETC / "mesh.json").read_text())
        nodes = ipaddress.ip_network("200::/8")
        if not all(ipaddress.ip_address(route[k]) in nodes for k in ("source", "peer")) or route["source"] == route["peer"]:
            raise ValueError("Нужна пара разных mesh-адресов Yggdrasil")
        config = {k: route[k] for k in ("interface", "source", "peer")}
        config.update(port=a.port, mode=a.mode, selfName=a.self, peerName=a.peer,
                      cert=str(CERT), key=str(KEY), peerCert=str(PEER))
        write_once(PEER, pem.encode("ascii"))
        write_once(ETC / "voice.json", (json.dumps(config, indent=2) + "\n").encode())
        print("Сертификат собеседника закреплён:", a.peer)


if __name__ == "__main__":
    main()
