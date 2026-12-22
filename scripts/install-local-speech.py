"""Установка локальной русской модели из двух проверенных архивов. Без сети."""
import hashlib
import io
import os
from pathlib import Path
import platform
import shutil
import stat
import sys
import tempfile
import zipfile

DEST = Path("/opt/altnet-speech-ru-v1")
LIBRARY = "25e025093c4399d7278f543568ed8cc5460ac3a4bf48c23673ace1e25d26619f"
RUSSIAN = "961d5ff98a17f4aa6de69864d0aa71fa5bac682301d2b5d17a3f24c5c99a46d4"


def archive(path, expected):
    with open(path, "rb") as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ValueError()
        data = source.read(50 * 1024**2)
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("Не совпала контрольная сумма")
    return zipfile.ZipFile(io.BytesIO(data))


def contents(lib, model):
    with archive(lib, LIBRARY) as wheel:
        yield "libvosk.so", wheel.read("vosk/libvosk.so")
    prefix = "vosk-model-small-ru-0.22/"
    with archive(model, RUSSIAN) as files:
        for info in files.infolist():
            if not info.is_dir():
                name = info.filename.removeprefix(prefix)
                if name == info.filename or Path(name).is_absolute() or ".." in Path(name).parts:
                    raise ValueError()
                yield "ru/" + name, files.read(info)


def install(lib, model):
    if os.geteuid() or platform.machine() != "x86_64":
        raise SystemExit("Требуется установка администратором на Ubuntu x86_64.")
    os.umask(0o022)
    stage = Path(tempfile.mkdtemp(dir=DEST.parent, prefix=".altnet-speech-"))
    try:
        for name, data in contents(lib, model):
            target = stage / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as f:
                f.write(data)
        if DEST.is_symlink() or DEST.exists():
            raise SystemExit("Каталог уже существует. Замена отключена.")
        stage.chmod(0o755)
        stage.rename(DEST)
    finally:
        if stage.exists():
            shutil.rmtree(stage)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Укажите колесо Vosk 0.3.45 и ZIP малой модели ru-0.22.")
    install(*sys.argv[1:])
