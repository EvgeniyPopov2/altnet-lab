"""Obtain a signed public bridge pool for this installation. Only vendor archives are mirrored."""
import importlib
import http.client
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import threading
import time
from urllib.parse import urlsplit
from bridge_route import through_tor
from bridge_exchange import download, transfer_deadline

catalog = importlib.import_module("tor-bridge-catalog")
INDEX = "https://download.torproject.org/tor/"
DIST = "https://dist.torproject.org/torbrowser/"
ARCHIVE = "https://archive.torproject.org/tor-package-archive/torbrowser/"
VERSION = r"[0-9]{1,3}(?:\.[0-9]{1,3}){1,3}"
BUNDLE = re.compile(re.escape(DIST) + rf"({VERSION})/tor-expert-bundle-linux-x86_64-\1\.tar\.gz")
RELEASE_DIRECTORY = re.compile(rf"({VERSION})/")
MAX_BUNDLE = 96 << 20
SOURCE_ERRORS = (OSError, ValueError, http.client.HTTPException, tarfile.TarError,
                 subprocess.SubprocessError, KeyError, TypeError)


class ReleaseIndex(HTMLParser):
    def __init__(self, index):
        super().__init__()
        self.pattern = BUNDLE if index == INDEX else RELEASE_DIRECTORY
        self.latest = None
        self.highest = ()

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        match = self.pattern.fullmatch(dict(attrs).get("href") or "")
        if match:
            order = tuple(int(part) for part in match[1].split("."))
            if order > self.highest:
                self.latest, self.highest = match[1], order


def release_version(index, folder, cancelled, port):
    listing = folder / "index"
    fetch(index, listing, 2 << 20, cancelled, port)
    parser = ReleaseIndex(index)
    parser.feed(listing.read_text(encoding="utf-8"))
    parser.close()
    if not parser.latest:
        raise ValueError("В официальном указателе нет стабильной поставки")
    return parser.latest


def atomic_json(path, value):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            json.dump(value, f)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def fetch(url, dest, limit, cancelled, socks_port):
    address = urlsplit(url)
    if (address.scheme != "https" or address.hostname not in ("download.torproject.org", "dist.torproject.org", "archive.torproject.org")
            or address.port not in (None, 443) or address.username is not None or address.password is not None
            or address.query or address.fragment):
        raise ValueError("Недопустимый источник каталога")
    if not socks_port:
        raise ConnectionError("Нет подтверждённого маршрута Tor")
    started = time.monotonic()
    if cancelled():
        raise InterruptedError()
    connection = http.client.HTTPSConnection(address.hostname, timeout=6)
    connection._create_connection = lambda *args, **kwargs: through_tor(socks_port, address.hostname)
    try:
        connection.request("GET", address.path or "/")
        response = connection.getresponse()
        if response.status != 200:
            raise OSError("Источник каталога недоступен")
        lengths = response.headers.get_all("Content-Length", [])
        if lengths and (len(lengths)!=1 or not re.fullmatch(r"[0-9]{1,9}",lengths[0]) or int(lengths[0])>limit):
            raise ValueError("Недопустимый размер ответа")
        with dest.open("wb") as out:
            total = 0
            while True:
                if cancelled() or time.monotonic() >= transfer_deadline(started,total):
                    raise InterruptedError()
                data = response.read1(65536)
                if not data:
                    if lengths and total!=int(lengths[0]):raise OSError("Передача каталога прервана")
                    return
                total += len(data)
                if total > limit:
                    raise ValueError("Слишком большой ответ источника")
                out.write(data)
    finally:
        connection.close()


def peer_address(url):
    address = urlsplit(url)
    if (address.scheme not in ("http", "https") or not address.hostname or address.username is not None
            or address.password is not None or address.query or address.fragment or address.path not in ("", "/")):
        raise ValueError("Укажите адрес службы обмена соседа")
    return url.rstrip("/")


class Sources:
    def __init__(self, root, keyring, verifier, peers=(), official=True, lan=False, route=None, mesh_routes=()):
        self.root, self.keyring, self.verifier = root, keyring, verifier
        self.peers = [peer_address(p) for p in peers]
        self.official = official
        self.lan = lan
        self.route = route or (lambda: 0)
        self.routes = mesh_routes if callable(mesh_routes) else lambda: tuple(mesh_routes)
        self.peer_cursor=0
        if not callable(mesh_routes) and len(self.routes())>4:
            raise ValueError("Допускается до четырёх доверенных источников")
        root.mkdir(exist_ok=True)
        self.index = root / "current.json"
        self.install_lock = threading.Lock()
        self.current = None
        self.status = "unchecked"

    def accept(self, bundle, sig, *, install=True, expected=None, cancelled=lambda: False):
        if install:
            if bundle.stat().st_size>MAX_BUNDLE or sig.stat().st_size>65536:
                raise ValueError("Превышен размер поставки")
            with tempfile.TemporaryDirectory(dir=self.root) as directory:
                snapshot=Path(directory)
                for source, name in ((bundle,"bundle"),(sig,"signature")):
                    shutil.copyfile(source,snapshot/name)
                with self.install_lock:
                    return self._verify(snapshot/"bundle",snapshot/"signature",True,expected,cancelled)
        return self._verify(bundle,sig,False,expected,cancelled)

    def import_files(self, paths, cancelled):
        if not isinstance(paths, list) or len(paths) != 2 or not all(isinstance(p, str) and Path(p).is_absolute() for p in paths):
            raise ValueError("Выберите архив и его подпись")
        bundle, signature = sorted(map(Path, paths), key=lambda p: p.name.endswith(".asc"))
        if not bundle.name.endswith(".tar.gz") or signature.name != bundle.name + ".asc":
            raise ValueError("Имена архива и подписи не совпадают")
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            snapshot = Path(tmp)
            for source, name, limit in ((bundle, "bundle", MAX_BUNDLE), (signature, "signature", 65536)):
                fd = os.open(source, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
                with os.fdopen(fd, "rb") as src, (snapshot / name).open("wb") as dst:
                    info = os.fstat(src.fileno())
                    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
                        raise ValueError("Недопустимый файл или размер")
                    total = 0
                    while chunk := src.read(min(1 << 20, limit + 1 - total)):
                        if cancelled():
                            raise InterruptedError()
                        total += len(chunk)
                        if total > limit:
                            raise ValueError("Превышен размер файла")
                        dst.write(chunk)
            with self.install_lock:
                return self._verify(snapshot/"bundle", snapshot/"signature", True, None, cancelled)

    def _verify(self,bundle,sig,install,expected,cancelled):
        verified = catalog.load_catalog(bundle, sig, self.keyring, self.verifier)
        if cancelled():
            raise InterruptedError()
        if expected and verified["sha256"] != expected:
            raise ValueError("Некорректный ответ соседа")
        if install:
            if self.current and (verified["signed_at"] < self.current["signed_at"] or
                    (verified["signed_at"] == self.current["signed_at"] and verified["sha256"] != self.current["sha256"])):
                raise ValueError("Отклонена устаревшая или противоречивая версия каталога")
            folder = self.root / verified["sha256"]
            folder.mkdir(exist_ok=True)
            # Both files are immutable for this digest. Replace any damaged copy atomically.
            for source, name in ((bundle, "bundle"), (sig, "signature")):
                if source.resolve() != (folder / name).resolve():
                    shutil.copyfile(source, folder / (name + ".tmp"))
                    os.replace(folder / (name + ".tmp"), folder / name)
            if cancelled():raise InterruptedError()
            catalog.publish(verified, self.index)
            keep = {verified["sha256"], (self.current or {}).get("sha256")}
            for archived in self.root.iterdir():
                if archived.name in keep or not re.fullmatch("[0-9a-f]{64}", archived.name) or archived.is_symlink():
                    continue
                # Удаляем только собственные файлы версий, оставляя посторонние данные.
                if archived.is_dir() and {p.name for p in archived.iterdir()} <= {"bundle","signature"}:
                    try:
                        (archived/"bundle").unlink(missing_ok=True)
                        (archived/"signature").unlink(missing_ok=True)
                        archived.rmdir()
                    except OSError:
                        pass
        self.current = verified
        return verified

    def bootstrap(self, seed):
        if self.index.exists():
            try:
                digest = json.loads(self.index.read_text())["sha256"]
                if not re.fullmatch("[0-9a-f]{64}", digest):
                    raise ValueError()
                folder = self.root / digest
                # Reverify signature and compare signed data rather than trusting cached bridge strings.
                verified = self.accept(folder / "bundle", folder / "signature", install=False)
                if verified["sha256"] != digest:
                    raise ValueError()
                self.status = "cache"
                return
            except Exception:
                self.current = None
        if seed:
            for bundle in sorted(seed.glob("tor-expert-bundle-linux-x86_64-*.tar.gz"), reverse=True):
                try:
                    self.accept(bundle, Path(str(bundle) + ".asc"))
                    self.status = "seed"
                    return
                except (ValueError, OSError):
                    continue

    def refresh_official(self, cancelled, seek_newer):
        def stopped():
            return cancelled() or not self.route()

        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            folder = Path(tmp)
            self.status = "checking_official"
            try:
                version = release_version(INDEX, folder, stopped, self.route())
            except SOURCE_ERRORS:
                version = None
            for origin, status in ((DIST, "official"), (ARCHIVE, "official_archive")):
                if stopped():
                    return False
                self.status = "checking_" + status
                try:
                    if version is None:
                        version = release_version(origin, folder, stopped, self.route())
                    url = f"{origin}{version}/tor-expert-bundle-linux-x86_64-{version}.tar.gz"
                    sig, bundle = folder / "signature", folder / "bundle"
                    fetch(url + ".asc", sig, 65536, stopped, self.route())
                    if stopped():
                        return False
                    if self.current:
                        cached = self.root / self.current["sha256"]
                        if ((cached / "bundle").is_file() and (cached / "signature").is_file()
                                and (cached / "signature").read_bytes() == sig.read_bytes()):
                            self.status = status
                            return not (seek_newer and self.routes())
                    fetch(url, bundle, MAX_BUNDLE, stopped, self.route())
                    self.accept(bundle, sig, cancelled=stopped)
                    self.status = status
                    return True
                except SOURCE_ERRORS:
                    continue
        return False

    def refresh(self, cancelled, seek_newer=False):
        if self.official and self.route() and not cancelled() and self.refresh_official(cancelled, seek_newer):
            return True
        if cancelled():
            return False
        routes=self.routes()
        start=self.peer_cursor%len(routes) if routes else 0
        batch=(routes[start:]+routes[:start])[:4]
        self.peer_cursor=start+len(batch)
        for route in batch:
            if cancelled():
                return False
            if route not in self.routes():
                continue
            self.status = "checking_peer"
            def revoked():
                return cancelled() or route not in self.routes()
            try:
                with tempfile.TemporaryDirectory(dir=self.root) as tmp:
                    folder = Path(tmp)
                    download(route, "/v1/catalog", folder/"digest", 64, revoked)
                    digest = (folder/"digest").read_text(encoding="ascii")
                    if not re.fullmatch("[0-9a-f]{64}",digest):
                        raise ValueError("Некорректный хеш")
                    if self.current and self.current["sha256"] == digest:
                        if seek_newer:
                            continue
                    else:
                        prefix = "/v1/"+digest+"/"
                        download(route,prefix+"signature",folder/"signature",65536,revoked)
                        download(route,prefix+"bundle",folder/"bundle",MAX_BUNDLE,revoked)
                        self.accept(folder/"bundle",folder/"signature",expected=digest,cancelled=revoked)
                    if revoked():return False
                    self.status = "peer"
                    return True
            except (OSError, ValueError, http.client.HTTPException):
                if cancelled():
                    return False
        self.status = "waiting_tor" if not self.route() and not self.routes() else "unavailable"
        return False

    def mirror_file(self, path):
        current = self.current
        if not current:
            return None
        if path == "/v1/catalog":
            return current["sha256"].encode()
        for name in ("bundle", "signature"):
            if path == f"/v1/{current['sha256']}/{name}":
                return self.root / current["sha256"] / name
        return None

