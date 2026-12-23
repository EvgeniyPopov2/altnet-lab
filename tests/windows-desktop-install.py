"""Проверка поставки на Windows. Только временный профиль, без запуска сайтов."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile


def inventory(profile):
    return {p.relative_to(profile).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in profile.rglob("*") if p.is_file()}


def test(earlier, current, work, compact=False):
    assert os.name == "nt" and earlier != current
    with tempfile.TemporaryDirectory(dir=work) as folder:
        root = Path(folder)
        local, roaming, temp = [root / n for n in ("Local", "Roaming", "Temp")]
        for path in (local, roaming, temp):
            path.mkdir()
        env = dict(os.environ, USERPROFILE=str(root), LOCALAPPDATA=str(local), APPDATA=str(roaming),
                   TMP=str(temp), TEMP=str(temp))
        base = local / "AltNet/Desktop"
        launcher = base / "AltNet.exe"

        def run(*cmd, reject=False):
            outcome = subprocess.run(cmd, env=env, timeout=180, capture_output=True)
            if (outcome.returncode == 0) == reject:
                raise RuntimeError(f"Ошибка проверки {cmd[1]} ({outcome.returncode}) " +
                                   outcome.stderr.decode(errors="replace")[-240:])

        def prepare_space():
            if compact:
                # Только тестовое дерево, без изменения сжатия на системном диске.
                subprocess.run([str(Path(os.environ["SystemRoot"]) / "System32/compact.exe"),
                                "/C", "/Q", "/S:" + str(base / "app")], check=True, stdout=subprocess.DEVNULL)

        run(earlier, "verify")
        run(earlier, "install")
        run(launcher, "check")
        assert (roaming / "Microsoft/Windows/Start Menu/Programs/AltNet.lnk").is_file()
        profile = base / "data/profile"
        (profile / "qa.dat").write_bytes(secrets.token_bytes(128))
        prepare_space()
        expected = inventory(base / "data")
        run(launcher, "update", current)
        run(launcher, "check")
        assert expected == inventory(base / "data")
        run(launcher, "update", earlier, reject=True)
        run(launcher, "check")
        prepare_space()
        damaged = base / "app/Browser/omni.ja"
        damaged.write_bytes(b"damaged")
        run(launcher, "check", reject=True)
        run(launcher, "repair", current)
        run(launcher, "check")
        assert expected == inventory(base / "data")
        print(json.dumps({"upgrade": True, "repair": True, "rejectDowngrade": True, "unchanged": len(expected)}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("earlier", "current", "work"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--compact", action="store_true")
    test(**vars(parser.parse_args()))
