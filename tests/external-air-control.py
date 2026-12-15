"""Separate, ephemeral Tor for QA coordination on the GitHub runner."""
from pathlib import Path
import os
import re
import runpy
import select
import subprocess
import sys
import tempfile
import time


def main():
    api=runpy.run_path("/opt/altnet-browser/Browser/altnet-linux/air_tor.py")
    with api["controller"](api["SYSTEM"]) as (master,stream), tempfile.TemporaryDirectory(prefix="air-qa-") as tmp:
        api["command"](stream,b"SETEVENTS CONF_CHANGED")
        # The hosted fixture is installed on a clean runner. Keep its ordinary
        # Tor completely separate from the product, before the invitation exists.
        config=api["command"](stream,b"GETINFO config-text").decode().splitlines()
        for line in config:
            if line in ("config-text=","OK","","UseBridges 0"):
                continue
            if line.partition(" ")[0] not in ("RunAsDaemon","HiddenServiceDir","HiddenServicePort","HiddenServiceVersion"):
                raise ValueError("The QA coordinator requires the clean Ubuntu Tor configuration")
        options=["ClientUseIPv6 0"]
        root=Path(tmp)
        api["prepare"](root,options)
        path=root/"torrc"
        config=path.read_text().replace(f"SocksPort unix:{root}/socks ","SocksPort auto ")
        path.write_text(config)
        child=subprocess.Popen(["/usr/bin/tor","--defaults-torrc","/dev/null","-f",str(path)],
                               stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            deadline=time.monotonic()+150
            while child.poll() is None and time.monotonic()<deadline:
                try:
                    with api["controller"](root) as (_,ctl):
                        answer=api["command"](ctl,b"GETINFO net/listeners/socks")
                        match=re.search(rb'"127\.0\.0\.1:(\d+)"',answer)
                        bootstrap=api["command"](ctl,b"GETINFO status/bootstrap-phase")
                        if match and re.search(rb"\bPROGRESS=100\b",bootstrap):
                            print(int(match[1]),flush=True)
                            break
                except (OSError,RuntimeError):
                    pass
                time.sleep(.5)
            else:
                raise RuntimeError
            last_reset=0.
            while child.poll() is None:
                watched=[sys.stdin.buffer] if master is None else [master,sys.stdin.buffer]
                ready,_,_=select.select(watched,[],[],2)
                if master is not None and master in ready:
                    # An actual config change still revokes this test-only channel.
                    # The restart test deliberately shuts down the clean system Tor.
                    if master.recv(1):
                        return
                    state=subprocess.run(["systemctl","show","-p","ActiveState","--value","tor@default"],
                                         capture_output=True,text=True,timeout=5,check=True).stdout.strip()
                    if state not in ("deactivating","inactive","failed"):
                        return
                    master=None
                if sys.stdin.buffer in ready:
                    if os.read(0,1)!=b"R":
                        return
                    if time.monotonic()-last_reset>=35:
                        # A slow QA onion stream is not evidence of a lost guard.
                        # Resetting a live OR here also cancels its pending rendezvous.
                        if not api["guard_repair"](root,False):
                            api["guard_repair"](root,True)
                        last_reset=time.monotonic()
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(4)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


if __name__=="__main__":
    try:
        main()
    except (OSError,RuntimeError,ValueError):
        sys.exit(1)
