"""Install one distribution entry on an existing AltNet meeting host. Outputs its public pinned URI."""
import argparse
import fcntl
import grp
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import tempfile

unit_dir=Path("/etc/systemd/system")
state=Path("/var/lib/altnet-transport-entry")
label="altnet-transport-entry"
marker="# Managed by AltNet transport entry\n"


def run(*args):
    return subprocess.check_output(args,text=True,timeout=45)


def write(path,data,mode,group=0):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        temp=Path(f.name)
        try:
            f.write(data.encode())
            f.flush()
            os.fchown(f.fileno(),0,group)
            os.fchmod(f.fileno(),mode)
            os.fsync(f.fileno())
            os.replace(temp,path)
        finally:
            temp.unlink(missing_ok=True)


def public_address(value):
    addr = ipaddress.ip_address(value)
    if (not addr.is_global or addr.is_multicast or addr.is_reserved or
            "%" in str(addr) or getattr(addr, "ipv4_mapped", None)):
        raise ValueError("Для входа из интернета нужен публичный одноадресный IP.")
    return addr


def update_invitations(uri, share, folder=Path("/etc/altnet-transport"), *, contacts=False):
    folder.mkdir(mode=0o755, exist_ok=True)
    if folder.is_symlink() or folder.stat().st_uid != 0 or folder.stat().st_mode & 0o022:
        raise ValueError("Проверьте права каталога точек входа.")
    path = folder/("contact-peers.json" if contacts else "invite-peers.json")
    with (folder/".invite-peers.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if path.is_symlink():
            raise ValueError("Список точек входа должен быть обычным файлом.")
        entries = json.loads(path.read_bytes()) if path.exists() else []
        if not isinstance(entries, list) or not all(isinstance(item, str) for item in entries):
            raise ValueError("Проверьте формат сохранённого списка точек входа.")
        pin = uri[uri.index("?key="):]
        result = [item for item in entries if not item.endswith(pin)]
        if share:
            result.insert(0, uri)
        if len(result) > 4:
            raise ValueError("В списке уже четыре точки входа.")
        if result != entries:
            write(path, json.dumps(result)+"\n", 0o644)


def main(address, advertise=None, share=None, contacts=None):
    addr=ipaddress.IPv4Address(address)
    if (share or contacts) and not advertise:
        raise ValueError("Для передачи адреса участникам укажите --advertise.")
    external = public_address(advertise) if advertise is not None else addr
    if external.version != addr.version:
        raise ValueError("Этот слушатель поддерживает проброс IPv4.")
    rows=json.loads(run("ip","-j","-4","address","show","up"))
    local={a["local"] for r in rows for a in r["addr_info"] if a["scope"]=="global"}
    if str(addr) not in local or addr.is_loopback or addr.is_multicast:
        raise ValueError("Choose the local IPv4 address reachable by new participants")
    if not Path("/run/netns/altnet-meeting").exists():
        raise ValueError("This host needs a configured AltNet meeting router")
    proxy=next(p for p in ("/lib/systemd/systemd-socket-proxyd","/usr/lib/systemd/systemd-socket-proxyd") if Path(p).is_file())
    group=grp.getgrnam("yggdrasil").gr_gid
    state.mkdir(mode=0o750,exist_ok=True)
    if state.is_symlink() or state.stat().st_uid!=0 or state.stat().st_mode & 0o022:
        raise ValueError("Unsafe entry state directory")
    os.chown(state,0,group)
    path=state/"router.json"
    if not path.exists():
        cfg=json.loads(run("/usr/sbin/yggdrasil","-genconf","-json"))
        cfg.update(IfName="none",AdminListen="none",Listen=["tls://127.0.0.1:17907"],
                   Peers=["tcp://127.0.0.1:18001"],MulticastInterfaces=[],NodeInfoPrivacy=True)
        write(path,json.dumps(cfg),0o640,group)
    cfg=json.loads(path.read_bytes())
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    pub=Ed25519PrivateKey.from_private_bytes(bytes.fromhex(cfg["PrivateKey"])[:32]).public_key()
    pin=pub.public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw).hex()
    hardening="""NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
CapabilityBoundingSet=
"""
    router=f"""[Unit]
Description=AltNet pinned transport entry
Requires=altnet-meeting-router.service
After=altnet-meeting-router.service
[Service]
User=yggdrasil
NetworkNamespacePath=/run/netns/altnet-meeting
ExecStart=/usr/sbin/yggdrasil -useconffile {path} -loglevel warn
Restart=on-failure
{hardening}"""
    listener=f"""[Unit]
Description=AltNet transport entry listener
[Socket]
FreeBind=yes
ListenStream={addr}:17907
[Install]
WantedBy=sockets.target
"""
    relay=f"""[Unit]
Description=Forward peering traffic into the AltNet entry namespace
Requires={label}-router.service
After={label}-router.service
[Service]
DynamicUser=yes
NetworkNamespacePath=/run/netns/altnet-meeting
ExecStart={proxy} 127.0.0.1:17907
{hardening}"""
    units={label+"-router.service":router,label+".service":relay,label+".socket":listener}
    previous_listener=listener.replace("[Socket]\nFreeBind=yes\n",
        f"Requires={label}-router.service\nAfter={label}-router.service network-online.target\nWants=network-online.target\n[Socket]\n")
    for name,body in units.items():
        path=unit_dir/name
        allowed={marker+body}
        if name==label+".socket":allowed.add(marker+previous_listener)
        if path.exists() and path.read_text() not in allowed:
            raise ValueError("Existing systemd unit differs: "+name)
    for name,body in units.items():
        path=unit_dir/name
        if not path.exists() or path.read_text()!=marker+body:write(path,marker+body,0o644)
    run("systemctl","daemon-reload")
    run("systemctl","start",label+"-router.service")
    run("systemctl","enable","--now",label+".socket")
    run("systemctl","is-active","--quiet",label+"-router.service",label+".socket")
    uri = f"tls://{external}:17907?key={pin}"
    if share is not None:
        update_invitations(uri, share)
    if contacts is not None or share is False:
        update_invitations(uri, contacts is True, contacts=True)
    print(uri)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("local_ipv4")
    p.add_argument("--advertise", help="Внешний IPv4 роутера при пробросе TCP 17907")
    group=p.add_mutually_exclusive_group()
    group.add_argument("--share-in-invitations", dest="share", action="store_true", help="Включать этот внешний адрес в новые приглашения")
    p.add_argument("--share-with-contacts", dest="contacts", action="store_true", default=None,
                   help="Разрешить передачу публичной точки контактам и ещё через два перехода")
    group.add_argument("--stop-sharing", dest="share", action="store_false", help="Прекратить передачу точки в приглашениях и контактам")
    p.set_defaults(share=None)
    args = p.parse_args()
    if args.contacts and args.share is False:
        p.error("Выберите либо публикацию, либо отзыв точки.")
    main(args.local_ipv4, args.advertise, args.share, args.contacts)
