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


def serve(installation, root, use_seed):
    os.umask(0o077)
    service = runtime(installation, root)
    import bridge_sources

    def unavailable(url, *args):
        with (root / "outage").open("a", encoding="ascii") as log:
            print(urlsplit(url).hostname, file=log)
        raise ConnectionError("Испытание с недоступными сайтами каталога")

    bootstrap = bridge_sources.Sources.bootstrap
    with patch.object(bridge_sources, "fetch", unavailable), patch.object(
            bridge_sources.Sources, "bootstrap", lambda sources, seed: bootstrap(sources, seed if use_seed else None)):
        asyncio.run(service.serve())


def probe(installation, root, timeout, webtunnel=None, archive=None, restart=False):
    service = runtime(installation, root)
    from bridge_sources import ARCHIVE, DIST, INDEX
    expected = {urlsplit(url).hostname for url in (INDEX, DIST, ARCHIVE)}
    use_seed = not webtunnel and not archive
    child = multiprocessing.get_context("spawn").Process(target=serve, args=(installation, root, use_seed))
    started = time.monotonic()
    child.start()
    status = {}
    submitted = use_seed or restart
    try:
        while time.monotonic() - started < timeout:
            if not child.is_alive():
                raise RuntimeError(f"Служба остановилась с кодом {child.exitcode}")
            if (service.RUNTIME / "control").is_socket():
                try:
                    status = service.rpc("status")
                except (FileNotFoundError, ConnectionRefusedError):
                    time.sleep(.25)
                    continue
                if status["peers"] or status["exchange"] != "off":
                    raise RuntimeError("В испытании появился дополнительный источник мостов")
                if not submitted:
                    if status["manualCount"] or status["publicCount"]:
                        raise RuntimeError("Начальный профиль должен быть пуст")
                    if webtunnel:
                        line = webtunnel.read_text().strip()
                        if len(line.splitlines()) != 1 or not line.removeprefix("Bridge ").startswith("webtunnel "):
                            raise ValueError("Нужен файл с одной строкой WebTunnel")
                        service.rpc("manual", line)
                    else:
                        name = str(archive.resolve())
                        service.rpc("import", [name, name + ".asc"])
                    submitted = True
                log = root / "outage"
                attempted = set(log.read_text(encoding="ascii").splitlines()) if log.exists() else set()
                if (status["phase"] == "ready" and status["connected"] and status["progress"] == 100
                        and status["internet"] == "verified"
                        and status["source"] == "unavailable" and attempted == expected):
                    if webtunnel:
                        if status["manualCount"] != 1 or status["publicCount"] or status["transport"] != "webtunnel":
                            raise RuntimeError("Не подтверждено использование личного WebTunnel")
                    elif status["manualCount"] or not status["publicCount"]:
                        raise RuntimeError("Не подтверждено использование публичной поставки")
                    return {"transport": status["transport"], "publicBridges": status["publicCount"],
                            "privateBridges": status["manualCount"], "contacts": 0, "unavailableOrigins": sorted(attempted),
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
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--catalog", type=Path, help="Архив Expert Bundle с файлом .asc рядом")
    source.add_argument("--webtunnel", type=Path, help="Файл с одной личной строкой WebTunnel")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="altnet-first-start-") as temp:
        inputs = (args.installation.resolve(), Path(temp), args.timeout, args.webtunnel, args.catalog)
        print(json.dumps(probe(*inputs), ensure_ascii=False), flush=True)
        if args.webtunnel or args.catalog:
            print(json.dumps({"restart": probe(*inputs, restart=True)}, ensure_ascii=False), flush=True)
