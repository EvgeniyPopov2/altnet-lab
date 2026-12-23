"""Подготовить локальную подписанную поставку без секретов в каталоге проекта."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import tarfile
import tempfile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

HERE = Path(__file__).resolve().parent
MAGIC = b"ALTSET01"


def keys(folder, create):
    import win32crypt
    if create:
        folder.mkdir(mode=0o700, parents=True, exist_ok=False)
        for name in ("signer1", "signer2"):
            seed = Ed25519PrivateKey.generate().private_bytes_raw()
            with (folder / name).open("xb") as file:
                file.write(win32crypt.CryptProtectData(seed, "AltNet lab", None, None, None, 1))
    return [Ed25519PrivateKey.from_private_bytes(win32crypt.CryptUnprotectData(
        (folder / name).read_bytes(), None, None, None, 1)[1]) for name in ("signer1", "signer2")]


def raw(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode()


def digest(stream, out=None):
    h = hashlib.sha256()
    while data := stream.read(1024 * 1024):
        h.update(data)
        if out is not None:
            out.write(data)
    return h.hexdigest()


def windows_payload(source, dest):
    if {p.name for p in source.iterdir()} != {"Browser"}:
        raise ValueError("Нужен новый каталог assemble-windows-desktop")
    with tarfile.open(dest, "x:gz", compresslevel=2) as archive:
        for path in sorted(source.rglob("*")):
            if path.is_symlink() or path.is_junction():
                raise ValueError("Ссылка в пакете")
            if path.is_file():
                archive.add(path, "altnet-browser/" + path.relative_to(source).as_posix(), recursive=False)


def sign(system, build, source, output, signing):
    public = sorted({key.public_key().public_bytes_raw().hex() for key in signing})
    if len(public) != 2 or build < 1:
        raise ValueError("Нужны два разных ключа и возрастающий номер")
    files = {}
    seen = set()
    with tarfile.open(source, "r|gz") as archive:
        for entry in archive:
            if entry.isdir():
                continue
            name = entry.name.removeprefix("altnet-browser/")
            if (not entry.isfile() or name == entry.name or name.lower() in seen or
                    "\\" in name or ":" in name or set(name.split("/")) & {"", ".", ".."}):
                raise ValueError("Недопустимый ресурс " + name)
            seen.add(name.lower())
            files[name] = dict(size=entry.size, executable=bool(entry.mode & 0o111),
                               sha=digest(archive.extractfile(entry)))
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        runner = Path(temp) / "setup"
        flags = "-s -w -X main.roots=" + ",".join(public)
        if system == "windows":
            flags += " -H windowsgui"
        subprocess.run(["go", "build", "-trimpath", "-buildvcs=false", "-ldflags", flags, "-o", runner, "."],
                       cwd=HERE, env={**os.environ, "GOOS": system, "GOARCH": "amd64", "CGO_ENABLED": "0",
                                      "GOTOOLCHAIN": "local", "GOPROXY": "off"}, check=True)
        stub = runner.read_bytes()
        network = (HERE.parent / "scripts/install-ubuntu-browser.sh").read_text(encoding="utf-8") if system == "linux" else ""
        with output.open("xb") as dest, source.open("rb") as package:
            dest.write(stub)
            payload = digest(package, dest)
            record = raw(dict(product="AltNet-desktop-" + system + "-amd64", build=build,
                              runner=len(stub), runnerSHA=hashlib.sha256(stub).hexdigest(),
                              payload=dest.tell()-len(stub), sha=payload, files=files, network=network))
            signed = raw(dict(record=base64.b64encode(record).decode(),
                              signatures=[key.sign(record).hex() for key in signing]))
            dest.write(signed + struct.pack("<I", len(signed)) + MAGIC)
            dest.flush()
            os.fsync(dest.fileno())
    output.chmod(0o755)
    print(system, build, len(files), "files", output.stat().st_size, "bytes", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--system", choices=["linux", "windows"], required=True)
    parser.add_argument("--build", type=int, required=True)
    parser.add_argument("--keys", type=Path, required=True)
    parser.add_argument("--create-lab-keys", action="store_true")
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.keys.resolve().is_relative_to(HERE.parent) or args.keys.resolve().is_relative_to(args.output.resolve().parent):
        raise ValueError("Ключи должны быть вне каталога поставки и репозитория")
    private = keys(args.keys, args.create_lab_keys)
    if args.system == "windows" and args.source.is_dir():
        with tempfile.TemporaryDirectory(dir=args.output.parent) as temp:
            payload = Path(temp) / "win.tar.gz"
            windows_payload(args.source, payload)
            sign(args.system, args.build, payload, args.output, private)
    else:
        sign(args.system, args.build, args.source, args.output, private)


if __name__ == "__main__":
    main()
