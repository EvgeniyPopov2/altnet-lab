"""Собирает автономную службу без профилей, конфигураций и ключей."""
from pathlib import Path
import hashlib
import io
import sys
import tarfile

root=Path(__file__).resolve().parents[1]
files=["browser/tor-browser/linux/keeper_service.py","systemd/altnet-keeper.service","scripts/install-keeper.sh","docs/standalone-keeper-ru.md"]
target=Path(sys.argv[1])
with tarfile.open(target,"x:gz") as archive:
    for name in files:
        p=root/name
        data=p.read_bytes().replace(b"\r\n",b"\n")
        entry=tarfile.TarInfo("altnet-keeper/"+p.name)
        entry.size=len(data)
        entry.mode=0o755 if name.endswith(".sh") else 0o644
        archive.addfile(entry,io.BytesIO(data))
print(hashlib.sha256(target.read_bytes()).hexdigest())
