"""Живая проверка первого подключения установленного клиента Ubuntu с пустым профилем."""
import argparse
import asyncio
import json
import multiprocessing
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch
from urllib.parse import urlsplit


def runtime(installation, root):
    sys.path.insert(0, str(installation / "Browser/altnet-linux"))
    import bridge_runtime
    bridge_runtime.STATE = root / "profile"
    bridge_runtime.ENABLE = bridge_runtime.STATE / "enabled"
    bridge_runtime.RUNTIME = root / "runtime"
    return bridge_runtime


def serve(installation, root):
    os.umask(0o077)
    service = runtime(installation, root)
    import bridge_sources

    def unavailable(url, *args):
        with (root / "outage").open("a", encoding="ascii") as log:
            print(urlsplit(url).hostname, file=log)
        raise ConnectionError("Испытание с недоступными сайтами каталога")

    with patch.object(bridge_sources, "fetch", unavailable):
        asyncio.run(service.serve())


def probe(installation, root, timeout):
    service = runtime(installation, root)
    from bridge_sources import ARCHIVE, DIST, INDEX
    expected = {urlsplit(url).hostname for url in (INDEX, DIST, ARCHIVE)}
    child = multiprocessing.get_context("spawn").Process(target=serve, args=(installation, root))
    started = time.monotonic()
    child.start()
    status = {}
    try:
        while time.monotonic() - started < timeout:
            if not child.is_alive():
                raise RuntimeError(f"Служба остановилась с кодом {child.exitcode}")
            if (service.RUNTIME / "control").is_socket():
                status = service.rpc("status")
                if status["manualCount"] or status["peers"] or status["exchange"] != "off":
                    raise RuntimeError("В испытании появился дополнительный источник мостов")
                log = root / "outage"
                attempted = set(log.read_text(encoding="ascii").splitlines()) if log.exists() else set()
                if (status["phase"] == "ready" and status["connected"] and status["progress"] == 100
                        and status["publicCount"] > 0 and status["internet"] == "verified"
                        and status["source"] == "unavailable" and attempted == expected):
                    return {"transport": status["transport"], "publicBridges": status["publicCount"],
                            "privateBridges": 0, "contacts": 0, "unavailableOrigins": sorted(attempted),
                            "internet": "verified", "seconds": round(time.monotonic() - started, 1)}
            time.sleep(1)
        raise TimeoutError(f"Нет подтверждения за {timeout} с: " + json.dumps(
            {key: status.get(key) for key in ("phase", "progress", "source", "internet")}))
    finally:
        if child.is_alive():
            child.terminate()
        child.join(25)
        if child.is_alive():
            child.kill()
            child.join()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("installation", type=Path, help="Каталог установленного AltNet Browser")
    parser.add_argument("--timeout", type=int, default=420, help="Время ожидания подключения, с")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="altnet-first-start-") as temp:
        print(json.dumps(probe(args.installation.resolve(), Path(temp), args.timeout), ensure_ascii=False))
