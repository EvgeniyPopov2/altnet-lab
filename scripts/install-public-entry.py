"""Установить отдельный маршрутизатор AltNet для внешних участников (Ubuntu/systemd)."""
import argparse
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import runpy
import subprocess

common = runpy.run_path(str(Path(__file__).with_name("install-transport-entry.py")))
write = common["write"]
UNIT = "altnet-public-entry.service"
PORT = 17907
UNIT_TEXT = """# Managed by AltNet public transport entry
[Unit]
Description=AltNet public Yggdrasil peer
Wants=network-online.target
After=network-online.target

[Service]
DynamicUser=yes
LoadCredential=router.json:/etc/altnet-public-entry/router.json
ExecStart=/usr/sbin/yggdrasil -useconffile ${CREDENTIALS_DIRECTORY}/router.json -loglevel warn
Restart=on-failure
RestartSec=3
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateDevices=yes
PrivateTmp=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK
CapabilityBoundingSet=

[Install]
WantedBy=multi-user.target
"""


def uri(addr):
    host = f"[{addr}]" if addr.version == 6 else str(addr)
    return f"tls://{host}:{PORT}"


def unicast(value):
    addr = ipaddress.ip_address(value)
    if (addr.is_loopback or addr.is_multicast or addr.is_unspecified or addr.is_link_local
            or addr.is_reserved or "%" in str(addr) or getattr(addr, "ipv4_mapped", None)):
        raise ValueError("Нужен одноадресный IP сетевого интерфейса.")
    return addr


def config_for(address, cfg):
    cfg.update(IfName="none", AdminListen="none", Listen=[uri(address)], Peers=[],
               InterfacePeers={}, MulticastInterfaces=[], NodeInfoPrivacy=True, NodeInfo={})
    return cfg


def install(bind, public):
    local = unicast(bind)
    public = common["public_address"](public)
    if os.geteuid() != 0:
        raise ValueError("Установите службу от имени администратора.")
    rows = json.loads(subprocess.check_output(["ip","-j","addr","show","up"],timeout=5))
    if not any(ipaddress.ip_address(a["local"]) == local for row in rows for a in row["addr_info"]):
        raise ValueError("Адрес прослушивания отсутствует на активном сетевом интерфейсе.")
    unit = Path("/etc/systemd/system") / UNIT
    state = Path("/etc/altnet-public-entry")
    with Path("/run/lock/altnet-public-entry.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if unit.is_symlink() or (unit.exists() and unit.read_text() != UNIT_TEXT):
            raise ValueError("Имя службы уже занято другой конфигурацией.")
        state.mkdir(mode=0o700,exist_ok=True)
        if state.is_symlink() or state.stat().st_uid != 0 or state.stat().st_mode & 0o077:
            raise ValueError("Проверьте владельца и права каталога конфигурации.")
        path = state / "router.json"
        if path.is_symlink():
            raise ValueError("Конфигурация должна быть обычным файлом.")
        if path.exists():
            if not path.is_file() or path.stat().st_uid != 0 or path.stat().st_mode & 0o077:
                raise ValueError("Проверьте права существующей конфигурации.")
            cfg = json.loads(path.read_bytes())
            if cfg != config_for(local, cfg.copy()):
                raise ValueError("Установленная служба имеет другую конфигурацию.")
        else:
            cfg = config_for(local, json.loads(subprocess.check_output(["/usr/sbin/yggdrasil","-genconf","-json"],timeout=8)))
            write(path,json.dumps(cfg),0o600)
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        key = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(cfg["PrivateKey"])[:32]).public_key()
        pin = key.public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw).hex()
        if not unit.exists():
            write(unit,UNIT_TEXT,0o644)
        subprocess.run(["systemctl","daemon-reload"],check=True)
        subprocess.run(["systemctl","enable","--now",UNIT],check=True)
        # Some daemon versions keep running after a failed bind. Verify socket ownership.
        import time
        for _ in range(15):
            pid = subprocess.check_output(["systemctl","show","-p","MainPID","--value",UNIT],text=True).strip()
            rows = subprocess.check_output(["ss","-Hlnpt","sport","=",str(PORT)],text=True)
            if pid.isdigit() and int(pid)>0 and any(f"pid={pid}," in row and row.split()[3]==uri(local)[6:] for row in rows.splitlines()):
                return uri(public) + "?key=" + pin
            time.sleep(.3)
        raise RuntimeError("Служба не слушает выбранный адрес. Проверьте её журнал.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bind",help="Адрес интерфейса этого сервера")
    parser.add_argument("--advertise",help="Публичный IP при отображении TCP 17907 через NAT")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--share-with-contacts", dest="contacts", action="store_true",
                       help="Разрешить передачу публичной точки контактам и ещё через два перехода")
    group.add_argument("--stop-sharing", dest="contacts", action="store_false")
    parser.set_defaults(contacts=None)
    args = parser.parse_args()
    entry = install(args.bind,args.advertise or args.bind)
    if args.contacts is not None:
        common["update_invitations"](entry, args.contacts, contacts=True)
    print(entry)

