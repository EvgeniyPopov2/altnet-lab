"""Prepare public, SHA-pinned media and Python wheels before offline measurement."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import time


TESTS = Path(__file__).resolve().parent


def main(work):
    work.mkdir(mode=0o700)
    pin = TESTS/"fixtures/air-noise-dpdfnet-upstream.json"
    assert hashlib.sha256(pin.read_bytes()).hexdigest()=="19bcdf86a90d8b7aa1f1c4c279ff88dd7ad18b4115c4d358075d45b9818f733e"
    m=json.loads(pin.read_bytes())
    deadline=time.monotonic()+240
    get=runpy.run_path(str(TESTS/"air-noise-dpdfnet-runner.py"))["download"]
    get(m["model"],work/"dpdfnet2_48khz_hr.onnx",deadline)
    wheels=[]
    for row in m["wheels"]:
        dst=work/row["name"]
        get(row,dst,deadline)
        wheels.append(str(dst))
    subprocess.run([sys.executable,"-m","venv","--system-site-packages",str(work/"venv")],check=True)
    subprocess.run([str(work/"venv/bin/python"),"-m","pip","install","--no-deps","--no-index",
                    "--disable-pip-version-check",*wheels],check=True)
    meta=json.loads((TESTS/"fixtures/air-noise-manifest.json").read_bytes())
    keydir=work/"keyboards"
    keydir.mkdir()
    keyboard_bytes={"Typing_1.wav":6792768,"Typing_2.wav":6725000}
    assert {row["name"] for row in meta["recordedKeyboards"]}==set(keyboard_bytes)
    for row in meta["recordedKeyboards"]:
        get({**row,"bytes":keyboard_bytes[row["name"]]},keydir/row["name"],deadline)
    for name,digest in meta["speech"].items():
        assert hashlib.sha256((Path("/usr/share/sounds/alsa")/name).read_bytes()).hexdigest()==digest
    (work/"original-namespace").write_text(os.readlink("/proc/self/ns/net"),encoding="ascii")


if __name__=="__main__":
    main(Path(sys.argv[1]).resolve())
