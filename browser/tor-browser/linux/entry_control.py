"""Управление одной временной точкой входа Ubuntu через локальный сокет."""
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys


SOCKET = Path("/run/altnet-entry-control.sock")
UNIT = "altnet-onion-entry.service"
SYSTEMCTL = "/usr/bin/systemctl"
COMMANDS = {b"start\n": "start", b"stop\n": "stop"}


def serve(reader, writer):
    action = COMMANDS.get(reader.readline(16))
    ok = False
    if action:
        try:
            result = subprocess.run(
                [SYSTEMCTL, "--no-ask-password", "--no-block", action, UNIT],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=3, check=False)
            ok = result.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            pass
    writer.write(b"OK\n" if ok else b"ERR\n")
    writer.flush()


def status(transport):
    view = {"state": "unavailable", "canControl": False, "generation": None}
    try:
        result = subprocess.run(
            [SYSTEMCTL, "show", "--property=LoadState,ActiveState", UNIT],
            capture_output=True, text=True, timeout=2, check=False)
        props = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
        if result.returncode or props.get("LoadState") != "loaded":
            return view
        active = props.get("ActiveState")
        view["state"] = {"inactive": "off", "activating": "starting", "active": "starting",
                         "deactivating": "stopping", "failed": "failed"}.get(active, "unavailable")
        if active == "active":
            uri = transport["local_entry"]()
            if uri:
                view.update(state="ready", generation=transport["entry_generation"](uri))
        view["canControl"] = stat.S_ISSOCK(SOCKET.stat().st_mode) and os.access(SOCKET, os.W_OK)
    except (OSError, subprocess.TimeoutExpired):
        pass
    return view


def change(action):
    packet = {"start": b"start\n", "stop": b"stop\n"}[action]
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(4)
            client.connect(str(SOCKET))
            client.sendall(packet)
            with client.makefile("rb") as reply:
                if reply.readline(8) == b"OK\n":
                    return
    except OSError:
        pass
    raise ValueError("Ubuntu не приняла команду. Проверьте право управления точкой входа.")


if __name__ == "__main__" and sys.argv[1:] == ["--serve"]:
    serve(sys.stdin.buffer, sys.stdout.buffer)
