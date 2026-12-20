"""Generate only synthetic material for linked-video-ui. Run in an empty private VM test directory."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import time

root=Path.cwd()
assert root==Path.home() and root.parent==Path("/dev/shm") and root.name.startswith("altnet-stream.")
worker="/opt/altnet-browser/Browser/altnet-linux/document_cdr.py"
size=8*196608

@contextmanager
def flow():
    with subprocess.Popen([sys.executable,"-IBu",worker,"--stream"],stdin=subprocess.PIPE,stdout=subprocess.PIPE) as p:
        def send(req,data=b""):
            p.stdin.write(json.dumps(req).encode()+b"\n"+data)
            p.stdin.flush()
            binary,length=struct.unpack(">BI",p.stdout.read(5))
            assert 0<length<=size
            value=p.stdout.read(length)
            assert len(value)==length
            return value if binary else json.loads(value)
        def process(raw):
            for i in range(0,len(raw),size):
                part=raw[i:i+size]
                assert send(dict(n=len(part)),part)["ok"]
            until=time.monotonic()+210
            while time.monotonic()<until:
                result=send(dict(phase="poll"))
                if not result.get("working"):break
                time.sleep(.5)
            out=bytearray()
            while len(out)<result["size"]:out.extend(send(dict(phase="read")))
            assert len(out)==result["size"]
            return bytes(out)
        try:yield send,process
        finally:p.terminate()

subprocess.run(["ffmpeg","-v","error","-nostdin","-f","lavfi","-i","testsrc2=s=480x270:r=12:d=18",
                "-f","lavfi","-i","sine=frequency=470:duration=18","-threads","2","-c:v","mpeg4","-c:a","aac",
                "-metadata","title=SYNTHETIC_TITLE","source.mp4"],timeout=60,check=True)
raw=Path("source.mp4").read_bytes()
with flow() as (open_worker,process):
    assert open_worker(dict(kind="mp4",size=len(raw),receive=False,vod=True))["ok"]
    film=process(raw)
assert film.startswith(b"ALTVOD1\n") and b"SYNTHETIC_TITLE" not in film
offset=12+int.from_bytes(film[8:12],"big")
levels=json.loads(film[12:offset])["levels"]
assert 2<=len(levels)<=3
with flow() as (open_worker,process):
    assert open_worker(dict(kind="clip",size=1,receive=False))["ok"]
    for row in levels:
        assert len(row["sizes"])==3
        for n in row["sizes"]:
            clip=film[offset:offset+n]
            offset+=n
            data=process(clip)
            assert data.startswith(b"\x1aE\xdf\xa3")
            Path(hashlib.sha256(clip).hexdigest()+".webm").write_bytes(data)
Path("test.film").write_bytes(film)
print(len(film),[row["height"] for row in levels])
