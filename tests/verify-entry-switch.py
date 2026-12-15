"""Проверить выключение, замену адреса и ссылки в нативной панели тестовой Ubuntu."""
import argparse
import json
from pathlib import Path
import runpy
import secrets
import shlex
import subprocess

here = Path(__file__).resolve().parent
mesh = runpy.run_path(str(here / "verify-identity-mesh.py"))
decode = runpy.run_path(str(here.parent / "browser/tor-browser/linux/join_link.py"))["decode"]


def verify(connections, name, output):
    cfg = json.loads(connections.read_text(encoding="utf-8-sig"))
    out = output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    endpoint = mesh["Endpoint"](name, {"authTimeout":45, **cfg[name]})

    def system(*args):
        _, stdout, _ = endpoint.ssh.exec_command(shlex.join(args), timeout=15)
        value = stdout.read().decode().strip()
        if stdout.channel.recv_exit_status():
            raise RuntimeError("Ubuntu не смогла проверить состояние службы.")
        return value

    def active():
        return system("systemctl", "show", "-p", "ActiveState", "--value", "altnet-onion-entry")

    owned = False
    try:
        if active() != "inactive":
            raise RuntimeError("Для теста нужен узел с изначально выключенной точкой входа.")
        endpoint.start("/opt/altnet-browser/altnet-browser", contact_air=True, meeting_network=True)
        mesh["provision"](endpoint, "Маяк", secrets.token_urlsafe(24))
        entries = []
        for turn in range(2):
            owned = True
            assert endpoint.cmd("entry_on") == "ready" and active() == "active"
            assert endpoint.cmd("entry_view") == dict(state="ready", link=False)
            if turn == 0:
                endpoint.copy("entry.png", out / "ready.png")
            if turn == 0:
                link = endpoint.cmd("issue_link", qr=False)
            else:
                png = endpoint.cmd("issue_link", qr=True)
                assert png.startswith("data:image/png;base64,")
                read_qr = """const img = require('pngjs').PNG.sync.read(Buffer.from(require('fs').readFileSync(0,'utf8'),'base64'));
                    const result = require('jsqr')(new Uint8ClampedArray(img.data),img.width,img.height);
                    if (!result) process.exit(1);
                    process.stdout.write(result.data);"""
                link = subprocess.check_output(["node","-e",read_qr],input=png.split(",",1)[1],text=True,
                                               cwd=here.parent/"ui/altnet-ui")
            assert link.startswith("alt://join/v3/")
            peer, = decode(link)[-1]
            entries.append(peer)
            assert endpoint.cmd("entry_off") == "off" and active() == "inactive"
            assert endpoint.cmd("entry_view") == dict(state="off", link=False)
            assert system("test", "!", "-e", "/run/altnet-onion-entry/peer") == ""
            owned = False
        assert entries[0].split("?")[0] != entries[1].split("?")[0]
        endpoint.copy("entry.png", out / "off.png")
        (out / "result.json").write_text(json.dumps(dict(uiCycles=2, observedInSystemd=True,
                  addressRotated=True, expiredRouteHidden=True, signedQrDecoded=True), indent=2), encoding="utf8")
    finally:
        try:
            if owned:
                system("sudo", "-n", "systemctl", "stop", "altnet-onion-entry")
        finally:
            endpoint.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("connections", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--node", default="node1", choices=("node1","node2","node3"))
    options = parser.parse_args()
    verify(options.connections, options.node, options.output)
