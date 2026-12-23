"""Read-only acceptance after the default install on a dedicated clean Ubuntu VM.

Run as root, before importing any peer or changing operator settings.
No keys, routes, machine identifiers or actual host addresses are printed.
"""
import json
from pathlib import Path
import subprocess
import sys
import time


def run(*args):
    return subprocess.check_output(args, timeout=90, text=True).strip()


def require(condition, reason):
    if not condition:
        raise SystemExit(reason)


def check():
    require(sys.platform == "linux", "Ubuntu required")
    run("/opt/altnet-browser/altnet-setup", "check")
    units = ("tor@default", "yggdrasil", "altnet-fast-ingress", "altnet-air-tor.socket",
             "altnet-entry-control.socket")
    for unit in units:
        require(run("systemctl", "is-active", unit) == "active", "Inactive " + unit)
    for unit in ("tor", *units[1:]):
        require(run("systemctl", "is-enabled", unit) == "enabled", "Disabled " + unit)
    path = Path("/run/yggdrasil/altnet-effective.json")
    require(path.stat().st_mode & 0o077 == 0, "Exposed runtime configuration")
    require(Path("/etc/yggdrasil/yggdrasil.conf").stat().st_mode & 0o007 == 0,
            "Exposed persistent configuration")
    config = json.loads(path.read_bytes())
    require(config.get("NodeInfoPrivacy") is True and not config.get("NodeInfo"), "Node metadata")
    require(config.get("MulticastInterfaces") == [] and not config.get("InterfacePeers")
            and not config.get("Peers"), "Unexpected automatic or static peers")
    require(config.get("Listen") == ["tls://127.0.0.1:17910"], "Unexpected peer listener")
    table = run("nft", "list", "table", "ip6", "altnet_fast_ingress")
    require("chain from_mesh" in table and "drop" in table, "Missing overlay firewall")
    until = time.monotonic() + 8
    while True:
        endpoints = {line.split()[3] for line in run("ss", "-H", "-tlpn").splitlines()
                     if '"yggdrasil"' in line or '"tor"' in line}
        if endpoints == {"127.0.0.1:9050", "127.0.0.1:17910"}:
            break
        require(time.monotonic() < until, "Unexpected TCP listeners")
        time.sleep(0.5)
    print("Default network verified: active, enabled, filtered, loopback only")


if __name__ == "__main__":
    check()
