"""Барьер действует только в процессах, запущенных verify-platform-load.py."""
import os
from pathlib import Path
import time


def ready(name):
    folder=os.environ.get("ALTNET_QA_BARRIER")
    if folder is None:
        return
    root=Path(folder).resolve(strict=True)
    if name not in ("tor","air","groups","dialogs","mail") or not (root/"manifest.json").is_file():
        raise ValueError("Неверная группа нагрузки")
    (root/(name+".ready")).touch(exist_ok=False)
    deadline=time.monotonic()+120
    while not (root/"release").exists():
        if (root/"cancel").exists() or time.monotonic()>=deadline:
            raise TimeoutError("Нет готовности всех участников")
        time.sleep(.1)
    (root/(name+".started")).write_text(str(time.monotonic()))
