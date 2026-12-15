"""Build a runtime Yggdrasil config from the operator's pinned entry peers and the OS identity."""
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


def peers(path):
    raw=Path(path).read_bytes()
    if len(raw)>4096:
        raise ValueError("Transport peer list is too large")
    values=json.loads(raw)
    if not isinstance(values,list) or not 1<=len(values)<=4:
        raise ValueError("Expected one to four pinned transport peers")
    result=[]
    for uri in values:
        m=re.fullmatch(r"tls://(\[[0-9a-fA-F:]+\]|[0-9.]+):([1-9][0-9]{0,4})\?key=([a-f0-9]{64})",uri if isinstance(uri,str) else "")
        if not m or int(m[2])>65535:
            raise ValueError("Expected a TLS address with a pinned Yggdrasil key")
        addr=ipaddress.ip_address(m[1].strip("[]"))
        if addr.is_unspecified or addr.is_multicast or addr.is_loopback or addr.is_link_local:
            raise ValueError("Transport entry must have a routable unicast address")
        literal=f"[{addr}]" if addr.version==6 else str(addr)
        result.append(f"tls://{literal}:{int(m[2])}?key={m[3]}")
    return list(dict.fromkeys(result))


def render(entries, original, target, loopback=None):
    # Let the installed Yggdrasil version parse the original HJSON and retain all existing keys and settings.
    raw=subprocess.check_output(["/usr/sbin/yggdrasil","-useconffile",str(original),"-normaliseconf","-json"],stderr=subprocess.DEVNULL,timeout=5)
    cfg=json.loads(raw)
    if not cfg.get("PrivateKey") and not cfg.get("PrivateKeyPath"):
        raise ValueError("Transport identity missing from the OS configuration")
    if entries is not None:
        cfg["Peers"]=list(dict.fromkeys([*cfg.get("Peers",[]),*peers(entries)]))
    if loopback is not None:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        if cfg.get("PrivateKey"):
            key = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(cfg["PrivateKey"])[:32])
        else:
            key = serialization.load_pem_private_key(Path(cfg["PrivateKeyPath"]).read_bytes(), password=None)
        if not isinstance(key, Ed25519PrivateKey):
            raise ValueError("Unsupported local Yggdrasil identity")
        public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
        local = "tls://127.0.0.1:17910"
        cfg["Listen"] = list(dict.fromkeys([*cfg.get("Listen", []), local]))
        with tempfile.NamedTemporaryFile(dir=loopback.parent, delete=False) as out:
            name = Path(out.name)
            try:
                out.write(f"{local}?key={public}\n".encode("ascii"))
                out.flush()
                os.fchmod(out.fileno(), 0o644)
                os.replace(name, loopback)
            finally:
                name.unlink(missing_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent,delete=False) as out:
        staging=Path(out.name)
        try:
            out.write(json.dumps(cfg).encode("utf-8"))
            out.flush()
            os.fsync(out.fileno())
            os.replace(staging,target)
        finally:
            staging.unlink(missing_ok=True)


if __name__=="__main__":
    if len(sys.argv)==2:
        peers(sys.argv[1])
    elif len(sys.argv) in (4, 5):
        entries = Path(sys.argv[1])
        render(entries if len(sys.argv)==4 or entries.exists() else None, Path(sys.argv[2]), Path(sys.argv[3]),
               Path(sys.argv[4]) if len(sys.argv)==5 else None)
    else:
        raise SystemExit(2)
