"""Проверка локальных служб при установке, до получения первого приглашения."""
from pathlib import Path
import re
import runpy
import socket
import subprocess
import sys
import time


def tor():
    command = runpy.run_path(str(Path(__file__).with_name("bridge_tor.py")))["command"]
    cookie = Path("/run/tor/control.authcookie").read_bytes()
    if len(cookie) != 32:
        raise ValueError("Недоступна авторизация системного Tor.")
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(2)
        client.connect("/run/tor/control")
        with client.makefile("rwb", buffering=0) as control:
            command(control, b"AUTHENTICATE " + cookie.hex().encode("ascii"))
            listeners = command(control, b"GETINFO net/listeners/socks").splitlines()[0]
            if b'"127.0.0.1:9050"' not in listeners.partition(b"=")[2].split():
                raise ValueError("Системный Tor должен слушать 127.0.0.1:9050.")
    with socket.create_connection(("127.0.0.1",9050),2) as sock, sock.makefile("rb") as stream:
        sock.sendall(b"\x05\x01\x02")
        if stream.read(2) != b"\x05\x02":
            raise ValueError("SOCKS системного Tor не принимает изолированные подключения.")


def yggdrasil():
    uri = Path("/run/yggdrasil/altnet-loopback.uri").read_text(encoding="ascii").strip()
    if not re.fullmatch(r"tls://127\.0\.0\.1:17910\?key=[a-f0-9]{64}", uri):
        raise ValueError("Отсутствует локальный адрес пира с закреплённым ключом.")
    with socket.create_connection(("127.0.0.1",17910),2):
        pass
    # Проверяем тот же интерфейс и адрес, которые будет использовать Эфир.
    runpy.run_path(str(Path(__file__).with_name("contact_air.py")))["mesh_address"]()


def main(name):
    check = {"tor":tor, "yggdrasil":yggdrasil}[name]
    deadline = time.monotonic() + 25
    while True:
        try:
            check()
            return
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as cause:
            if time.monotonic() >= deadline:
                raise SystemExit(f"Не удалось подготовить {name}: {cause}") from None
            time.sleep(1)


if __name__ == "__main__":
    main(sys.argv[1])
