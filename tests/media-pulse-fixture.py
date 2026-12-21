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
tools=Path("/opt/altnet-browser/Browser/altnet-linux") if "--installed" in sys.argv else root
worker=str(tools/"document_cdr.py")
sys.path.insert(0,str(tools))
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
        def process(raw,text=False):
            for i in range(0,len(raw),size):
                part=raw[i:i+size]
                assert send(dict(n=len(part)),part)["ok"]
            until=time.monotonic()+210
            while time.monotonic()<until:
                result=send({"phase":"poll",**({"text":True} if text else {})})
                if not result.get("working"):break
                time.sleep(.5)
            assert "size" in result,result
            out=bytearray()
            while len(out)<result["size"]:out.extend(send(dict(phase="read")))
            assert len(out)==result["size"]
            return bytes(out)
        try:yield send,process
        finally:p.terminate()


import movie_encoder
import math
report={}
def generate(kind):
    movie=kind in ("mkv","avi")
    cmd=["ffmpeg","-v","error","-nostdin","-y"]
    if movie:
        res="3840x2160" if kind=="mkv" else "1920x1080"
        cmd+=["-f","lavfi","-i",f"color=c=0x143032:s={res}:r=3:d=4,drawbox=x=180:y=190:w=300:h=120:c=0xc4fa86:t=fill"]
    cmd+=["-f","lavfi","-i","sine=frequency=440:duration="+("4" if movie else "18")]
    if kind=="mkv":
        Path("cue.srt").write_text("1\n00:00:00,280 --> 00:00:03,850\n<i>Эфир AltNet</i>\n")
        cmd+=["-f","lavfi","-i","sine=frequency=880:duration=4","-i","cue.srt","-map","0:v","-map","1:a","-map","2:a","-map","3:s","-c:s","srt"]
    if movie:cmd+=["-c:v","mpeg4","-c:a","pcm_s16le"]
    cmd+=["-threads","2","-metadata","title=HIDDEN_TEMP_NAME","source."+kind]
    subprocess.run(cmd,check=True,timeout=60)
    return Path("source."+kind).read_bytes()

def probe(data):
    Path("probe.webm").write_bytes(data)
    streams=json.loads(subprocess.check_output(["ffprobe","-v","error","-count_frames","-show_entries",
        "stream=codec_type,width,height,nb_read_frames","-of","json","probe.webm"],timeout=60))["streams"]
    assert streams and all(int(t["nb_read_frames"])>0 for t in streams)
    return streams

def publish(kind,raw):
    encoder=movie_encoder.Encoder(dict(size=len(raw),budget=1024**3,container=kind,ceiling=2160))
    try:
        for i in range(0,len(raw),2*1024**2):encoder.push(raw[i:i+2*1024**2])
        for _ in range(900):
            v=encoder.poll()
            if v.get("sizes"):break
            time.sleep(.25)
        assert v["sizes"]
        sizes=v["sizes"]
        for n,length in enumerate(sizes):
            blob=bytearray()
            while len(blob)<length:blob.extend(encoder.read())
            assert b"HIDDEN_TEMP_NAME" not in blob
            streams=probe(blob)
            assert streams[0].get("height",0)==v["levels"][n]
            Path("public-"+kind+"-"+str(v["levels"][n])+".webm").write_bytes(blob)
        return v["levels"]
    finally:encoder.close()

def check(kind):
    raw=generate(kind)
    if kind not in ("mp3","mkv","avi"):
        return dict(public=publish(kind,raw))
    with flow() as (open_worker,process):
        assert open_worker(dict(kind=kind,size=len(raw),receive=False,vod=True))["ok"]
        film=process(raw)
    assert film.startswith(b"ALTVOD2\n") and b"HIDDEN_TEMP_NAME" not in film
    offset=12+int.from_bytes(film[8:12],"big")
    spec=json.loads(film[12:offset])
    assert spec["audio"]==(2 if kind=="mkv" else 1)
    assert len(spec["subs"])==(1 if kind=="mkv" else 0)
    levels=[r["height"] for r in spec["levels"]]
    assert levels[-1]=={"mp3":0,"mkv":2160,"avi":1080}[kind]
    with flow() as (open_worker,process):
        assert open_worker(dict(kind="clip",size=1,receive=False))["ok"]
        for row in spec["levels"]:
            for n in row["sizes"]:
                clip=film[offset:offset+n]
                offset+=n
                data=process(clip)
                streams=probe(data)
                assert streams[0].get("height",0)==row["height"]
                assert sum(t["codec_type"]=="audio" for t in streams)==spec["audio"]
                Path(hashlib.sha256(clip).hexdigest()+".webm").write_bytes(data)
        for n in spec["subs"]:
            text=film[offset:offset+n]
            offset+=n
            data=process(text,True)
            assert "Эфир AltNet" in data.decode() and b"<i>" not in data
            Path(hashlib.sha256(text).hexdigest()+".webm").write_bytes(data)
    original=probe(film[offset:])
    assert original[0].get("height",0)==levels[-1]
    Path(kind+".film").write_bytes(film)
    return dict(levels=levels,tracks=spec["audio"],captions=len(spec["subs"]),public=publish(kind,raw))

for k in sys.argv[1:]:
    if not k.startswith("--"):
        report[k]=check(k)
        print(k,report[k],file=sys.stderr,flush=True)
print(json.dumps(report))
