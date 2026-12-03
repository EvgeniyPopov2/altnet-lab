import ast
import hashlib
import json
from pathlib import Path
import subprocess
import sys


root=Path(sys.argv[1])
here=Path(__file__).resolve().parent
plan=json.loads((here/"inputs.json").read_bytes())
def git(*args):
    return subprocess.check_output(["git","-C",str(root),*args])

base=plan["sourceCommit"]
paths=set(plan["qaFiles"])|{"tests/air-quiet-room/inputs.json"}
assert set(git("diff","--name-only",base,"HEAD").decode().splitlines())==paths
for p,d in {**plan["qaFiles"],**plan["sourceFiles"]}.items():
    assert hashlib.sha256((root/p).read_bytes()).hexdigest()==d
for p in plan["sourceFiles"]:
    assert git("show",base+":"+p)==(root/p).read_bytes()
def unchanged(path):
    tree=ast.parse(path.read_bytes())
    tree.body[:]=[n for n in tree.body if getattr(n,"name","")!="QuietRoomRecord"]
    room=next(n for n in tree.body if getattr(n,"name","")=="Room")
    room.body[:]=[n for n in room.body if getattr(n,"name","") not in ("broadcast","transmit")]
    return ast.dump(tree)
assert unchanged(root/"browser/tor-browser/linux/voice_transport.py")==unchanged(here/"voice_subject.py")
proof=dict(plan,qaCommit=git("rev-parse","HEAD").decode().strip(),outsideRoomUnchanged=True)
Path(sys.argv[2]).write_text(json.dumps(proof),encoding="utf-8")
