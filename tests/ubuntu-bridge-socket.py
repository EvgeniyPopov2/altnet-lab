"""Run on an Ubuntu test VM with sudo: python3 tests/ubuntu-bridge-socket.py /path/to/altnet-browser"""
import base64
import hashlib
import os
from pathlib import Path
import runpy
import socket
import subprocess
import sys
import tempfile
import threading


def observe(peer, target, seen):
    with peer, peer.makefile("rb") as stream:
        peer.settimeout(6)
        try:
            version, count = stream.read(2)
            methods = stream.read(count)
            if version != 5:
                return
            method = 2 if 2 in methods else 0
            peer.sendall(bytes([5, method]))
            if method == 2:
                _, count = stream.read(2)
                stream.read(count)
                stream.read(stream.read(1)[0])
                peer.sendall(bytes([1, 0]))
            version, command, _, family = stream.read(4)
            if (version, command, family) == (5, 1, 3):
                if stream.read(stream.read(1)[0]).decode("ascii") == target:
                    seen.set()
            peer.sendall(bytes([5, 4, 0, 1])+bytes(6))
        except (ValueError, OSError, IndexError):
            return


def probe(root, executable):
    marker = Path.home()/".local/share/altnet/bridge-client/enabled"
    marker.parent.mkdir(parents=True)
    marker.write_text("true")
    ipc = Path("/run/user")/str(os.getuid())/"altnet-bridges/socks"
    ipc.parent.mkdir(mode=0o700)
    public = bytes(32)
    version = bytes([3])
    check = hashlib.sha3_256(b".onion checksum"+public+version).digest()[:2]
    target = base64.b32encode(public+check+version).decode().lower()+".onion"
    seen = threading.Event()
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(str(ipc))
        listener.listen(8)
        def accept():
            while not seen.is_set():
                peer, _ = listener.accept()
                threading.Thread(target=observe, args=(peer,target,seen), daemon=True).start()
        threading.Thread(target=accept, daemon=True).start()
        session = runpy.run_path(str(Path(__file__).with_name("ubuntu-workspace.py")))["session"]
        with session(root, executable=executable, require_tor_status=False, expected_socket=ipc) as browser:
            browser.script("""const w=Services.wm.getMostRecentWindow('navigator:browser');
                w.gBrowser.selectedTab=w.gBrowser.addTab(arguments[0],{
                  triggeringPrincipal:Services.scriptSecurityManager.getSystemPrincipal()
                });return true;""", "http://"+target+"/")
            if not seen.wait(20):
                raise RuntimeError("Gecko did not deliver the onion hostname to the selected socket")
    print("PASS managed Unix SOCKS, onion name and remote DNS inside an offline network namespace")


if __name__ == "__main__":
    if len(sys.argv)==4 and sys.argv[1]=="--inside":
        probe(Path(sys.argv[2]),Path(sys.argv[3]))
    elif len(sys.argv)==2 and os.getuid()!=0:
        executable = Path(sys.argv[1]).resolve(strict=True)
        with tempfile.TemporaryDirectory(prefix="altnet-gecko-") as temp:
            root = Path(temp)
            for name in ("home","runtime"):
                (root/name).mkdir(mode=0o700)
            script = """set -eu
mount --bind "$1/runtime" "/run/user/$2"
ip link set lo up
exec runuser -u "$3" -- env HOME="$1/home" XDG_RUNTIME_DIR="/run/user/$2" dbus-run-session -- /usr/bin/python3 -B "$4" --inside "$1" "$5"
"""
            import pwd
            subprocess.run(["sudo","-n","unshare","--mount","--net","--propagation","private",
                            "sh","-c",script,"qa",temp,str(os.getuid()),pwd.getpwuid(os.getuid()).pw_name,
                            str(Path(__file__).resolve()),str(executable)],check=True)
    else:
        raise SystemExit(__doc__)

