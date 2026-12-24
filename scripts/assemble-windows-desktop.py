"""Собрать только заводские ресурсы. Профили и настройки компьютера сборщика не входят."""
import argparse
import hashlib
import os
from pathlib import Path
import runpy
import subprocess
import zipfile

shared = runpy.run_path(str(Path(__file__).with_name("prepare-native-workspace-test.py")))
NS = "{73a6fe31-595d-460b-a920-fcc0f8843232}.xpi"


def build(archive, dist, output, mail_tor, seed):
    if not (dist / "index.html").is_file() or output.exists():
        raise ValueError("Нужны готовый интерфейс и новый каталог")
    assets = []
    for path in sorted(dist.rglob("*")):
        if path.is_symlink() or path.is_junction():
            raise ValueError("Ссылка в ресурсах клиента")
        if path.is_file():
            name = path.relative_to(dist).as_posix()
            bridge = shared["bridge_native"]
            if not bridge._ASSET.fullmatch(name) or path.stat().st_size > bridge.ASSET_LIMIT:
                raise ValueError("Недопустимый ресурс")
            assets.append((path, shared["PREFIX"] + name))
    output.mkdir()
    # Передать распаковщику только те байты, хэш которых сверили.
    data = archive.read_bytes()
    if hashlib.sha256(data).hexdigest() != shared["ARCHIVE_SHA256"]:
        raise ValueError("Неизвестный исходный пакет Windows")
    seven = Path(os.environ["ProgramFiles"]) / "7-Zip/7z.exe"
    src = output / "base.nsis"
    with src.open("xb") as f:
        f.write(data)
    subprocess.run([seven, "x", src, "-o" + str(output), "Browser/*", "-y", "-bso0", "-bsp0"], check=True)
    src.unlink()
    target = output / "Browser"
    data = target / "TorBrowser/Data"
    if {p.relative_to(data).as_posix() for p in data.rglob("*") if p.is_file()} != {
            "Browser/profiles.ini", "Browser/profile.default/extensions/" + NS}:
        raise ValueError("Неизвестные данные профиля")
    if not (target / "firefox.exe").is_file():
        raise ValueError("Нет исполняемого файла")
    shared["add_workspace"](target, output, assets, {}, mail_tor, seed)
    devices = Path(__file__).resolve().parents[1] / "desktop/devices/build.py"
    runpy.run_path(str(devices))["build"](target / "AltNetDevices.exe")
    with zipfile.ZipFile(target / "omni.ja") as z:
        if z.testzip() is not None or "altnet-native/installed.json" in z.namelist():
            raise ValueError("Проверка окна не пройдена")
    print("Windows", len(assets), "UI assets")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("archive", "dist", "output", "mail-tor", "seed"):
        parser.add_argument("--" + name, type=Path, required=True)
    build(**vars(parser.parse_args()))
