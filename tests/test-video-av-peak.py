"""Ubuntu integration check. Run explicitly with --installed, inside a disposable test machine."""
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import threading
import time


def scanners(pid):
    parent=Path("/proc")/str(pid)
    try:
        children=(parent/"task"/str(pid)/"children").read_text().split()
        status=(parent/"status").read_text().splitlines()
    except (OSError,ValueError):
        return []
    sizes=[]
    if status and status[0].split()[-1]=="clamscan":
        sizes=[int(line.split()[1]) for line in status if line.startswith("VmRSS:")]
    for child in children:
        sizes.extend(scanners(child))
    return sizes


def exercise(path):
    with tempfile.TemporaryDirectory(dir="/dev/shm") as home:
        env=dict(os.environ,HOME=home,TMPDIR=home)
        source=Path(home)/"sample.webm"
        subprocess.run(["ffmpeg","-v","error","-nostdin","-f","lavfi","-i","color=c=red:s=320x180:r=12:d=8",
                        "-f","lavfi","-i","sine=frequency=470:duration=8","-threads","2","-c:v","libvpx-vp9",
                        "-deadline","realtime","-c:a","libopus","-metadata","title=HIDDEN_TITLE",str(source)],
                       cwd=home,env=env,check=True,timeout=40)
        data=source.read_bytes()
        assert b"HIDDEN_TITLE" in data
        peaks=dict(maxConcurrent=0,singleKiB=0,totalKiB=0)
        stop=threading.Event()
        phase="singleKiB"
        def watch():
            while not stop.wait(.04):
                sizes=scanners(os.getpid())
                peaks["maxConcurrent"]=max(peaks["maxConcurrent"],len(sizes))
                peaks[phase]=max(peaks[phase],sum(sizes))
                peaks["totalKiB"]=max(peaks["totalKiB"],sum(sizes))
        thread=threading.Thread(target=watch,daemon=True)
        thread.start()
        with subprocess.Popen([sys.executable,"-IBu",str(path),"--stream"],env=env,cwd=home,
                              stdin=subprocess.PIPE,stdout=subprocess.PIPE) as p:
            def call(obj,payload=b""):
                p.stdin.write(json.dumps(obj).encode()+b"\n"+payload)
                p.stdin.flush()
                binary,n=struct.unpack(">BI",p.stdout.read(5))
                assert 0<n<=8*196608
                reply=p.stdout.read(n)
                assert len(reply)==n
                return reply if binary else json.loads(reply)
            def clip():
                assert call({"n":len(data)},data)=={"ok":True}
                size=call({"phase":"poll"})["size"]
                clean=call({"phase":"read"})
                assert len(clean)==size and clean.startswith(b"\x1aE\xdf\xa3") and b"HIDDEN_TITLE" not in clean
            try:
                assert call(dict(kind="clip",receive=False,size=1))=={"ok":True}
                clip()
                assert peaks["singleKiB"]>0
                phase="totalKiB"
                # A second AltNet process requests a scan while playback is still open.
                check='import runpy,sys;runpy.run_path(sys.argv[1])["scan"](b"AltNet document payload")'
                start=time.monotonic()
                subprocess.run([sys.executable,"-IBu","-c",check,str(path)],check=True,env=env,cwd=home,timeout=145)
                peaks["documentSeconds"]=round(time.monotonic()-start,3)
                clip()
                peaks["resumed"]=True
            finally:
                stop.set()
                thread.join()
                p.stdin.close()
                try:p.wait(timeout=6)
                except subprocess.TimeoutExpired:p.kill()
        return peaks


if __name__=="__main__" and sys.argv[1:]==["--installed"]:
    result=exercise(Path("/opt/altnet-browser/Browser/altnet-linux/document_cdr.py"))
    print(json.dumps(result))
    assert result["maxConcurrent"]==1
