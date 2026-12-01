"""Изменение качества во время одного звонка с записью обоих выходов PulseAudio."""
from contextlib import nullcontext
import copy
import gzip
import io
import tarfile
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import statistics
import sys
import tempfile
import time
from urllib.parse import urlparse
from urllib.request import urlopen

HERE=Path(__file__).resolve().parent
av=runpy.run_path(str(HERE/"external-air-av.py"))
guest=av["guest"]
PHASES={"free":42,"limited":38,"restored":42}


def with_media_modules(base,output,native):
    # Сборка для обоих концов одинакова, включая байты неизменённых файлов.
    prefix="altnet-browser/Browser/altnet-linux/"
    updates={prefix+n:(native/n).read_bytes().replace(b"\r\n",b"\n") for n in ("air_tracks.py","contact_air.py","air_capture.py")}
    with tarfile.open(base,"r|gz") as old,output.open("xb") as file:
        with gzip.GzipFile(filename="",fileobj=file,mode="wb",mtime=0,compresslevel=1) as archive, tarfile.open(fileobj=archive,mode="w|") as new:
            for entry in old:
                stream=old.extractfile(entry) if entry.isfile() else None
                if entry.name in updates:
                    assert entry.isfile()
                    entry=copy.copy(entry)
                    stream=io.BytesIO(updates.pop(entry.name))
                    entry.size=len(stream.getvalue())
                new.addfile(entry,stream)
    assert not updates


def install(cfg):
    digest=cfg["digest"]
    url=urlparse(cfg["asset"])
    assert url.scheme=="https" and url.hostname=="release-assets.githubusercontent.com"
    assert len(digest)==64 and all(c in "0123456789abcdef" for c in digest)
    with tempfile.TemporaryDirectory() as tmp:
        archive=Path(tmp)/"release.tar.gz"
        check=hashlib.sha256()
        with urlopen(cfg["asset"],timeout=90) as response,archive.open("xb") as writer:
            while block:=response.read(1<<20):
                check.update(block)
                writer.write(block)
        assert check.hexdigest()==cfg["baseDigest"]
        candidate=Path(tmp)/"candidate.tar.gz"
        if digest==cfg["baseDigest"]:
            candidate=archive
        else:
            with_media_modules(archive,candidate,HERE.parent/"browser/tor-browser/linux")
        assert guest["run"]("sha256sum",str(candidate)).split()[0]==digest
        archive=candidate
        subprocess.run(["sudo","-n","sh",str(HERE.parent/"scripts/install-ubuntu-browser.sh"),str(archive),digest],check=True)
    for name in ("air_capture.py","air_tracks.py","contact_air.py"):
        assert (guest["LINUX"]/name).read_bytes()==(HERE.parent/"browser/tor-browser/linux"/name).read_bytes()


def prepare(ui,source):
    guest["wait"](lambda:ui("airview"),lambda s:s["phase"]=="connected","connected voice room",125)
    ui("air_test_tones")
    assert ui("hd_limit",send=True,format="720p30")=="720p30"
    print("Capture controls ready",source,ui("hd_view"),flush=True)


def start(ui,source):
    for attempt in range(2):
        try:
            ui("hd_"+source,start=True)
            def active_or_error(state):
                if state["level"] is not None:return True
                if state.get("error"):raise RuntimeError("HD source could not open")
                return False
            guest["wait"](lambda:ui("hd_view"),active_or_error,source+" encoder ready",75)
            break
        except RuntimeError:
            state=ui("hd_view")
            error=state.get("error","")[:240]
            print("Capture failed",source,"panel alert",error,flush=True)
            if attempt or "Не удалось согласовать" not in error:
                raise
            time.sleep(2)
    if source=="screen":
        ui("hd_motion")


def sample(ui,phase,remote):
    stamps=[]
    pictures=set()
    levels=[]
    ui("record")
    try:
        assert ui("hd_count_frames",seconds=PHASES[phase])
        began=time.monotonic()
        until=began+PHASES[phase]
        while time.monotonic()<until:
            s=ui("hd_view")
            if s["level"] is not None:
                levels.append(int(s["level"]))
            if s["width"]==1280 and s["height"]==720:
                pictures.add(s["hash"])
            if len(stamps)==0 or time.monotonic()-stamps[-1][0]>2:
                stamps.append((time.monotonic(),ui("marker",hz=remote)))
            time.sleep(.45)
        frames=ui("hd_view")["painted"]
    finally:
        audio=ui("measure")
    assert levels and len(pictures)>=2,(phase,len(pictures),levels[-5:],s["error"][:160],ui("hd_changes")[-5:])
    assert audio["Hz"+str(remote)]>700 and sum(v>700 for _,v in stamps)>=.7*len(stamps),(phase,audio)
    return dict(levels=levels,pictures=len(pictures),paintedFrames=frames,visibleFps=round(frames/PHASES[phase],2),speakerChecks=sum(v>700 for _,v in stamps),
                speakerSamples=len(stamps),remoteMarker=audio["Hz"+str(remote)],changes=ui("hd_changes"))


def verdict(rows):
    # Игнорируем переходное начало каждого окна и краткий единичный пробный подъём.
    def steady(phase):
        levels=rows[phase]["levels"]
        return statistics.mean(levels[len(levels)//3:])
    lower_budget = steady("limited") - max(steady("free"),steady("restored")) >= .35
    free = rows["free"]["visibleFps"]
    restored = rows["restored"]["visibleFps"]
    limited = rows["limited"]["visibleFps"]
    return lower_budget and limited > 0 and min(free,restored) >= 1.25*limited


def runner(ui,cfg):
    prepare(ui,"screen")
    guest["exchange"](cfg,"avReadyvideo",True)
    guest["exchange"](cfg,"avGovideo")
    start(ui,"screen")
    guest["exchange"](cfg,"avDonevideo",True)
    guest["exchange"](cfg,"avAckvideo")
    result={}
    room=ui("air_room")
    with av["bandwidth_control"]() as limit:
        for phase in PHASES:
            with limit([180,180]) if phase=="limited" else nullcontext():
                ui("play_duplex")
                try:
                    guest["exchange"](cfg,"avReady"+phase,True)
                    guest["exchange"](cfg,"avGo"+phase)
                    result[phase]=sample(ui,phase,440)
                    assert ui("air_room")==room
                    guest["exchange"](cfg,"avDone"+phase,True)
                    guest["exchange"](cfg,"avAck"+phase)
                finally:
                    ui("stop")
            print("Received on Ubuntu",phase,json.dumps(result[phase]),flush=True)
    ui("hd_screen",start=False)
    assert ui("airview")["phase"]=="connected"
    guest["exchange"](cfg,"avReceipt",True)
    with open(os.environ["GITHUB_STEP_SUMMARY"],"a") as out:
        print("Ubuntu · screen to node1, camera from node1",json.dumps(result),file=out)
    camera_ok=guest["exchange"](cfg,"avAckfinished")
    guest["exchange"](cfg,"avDonefinished",True)
    assert camera_ok is True,"Camera did not lower and regain quality"
    assert verdict(result),"Screen did not lower and regain quality"


def host(e,slot,wait,mark):
    ui=e.cmd
    wait(lambda:slot("avJoined"),bool,"external participant admitted",570)
    wait(lambda:ui("airview"),lambda s:s["phase"]=="invited","incoming call",240)
    ui("airclick",selector='[data-air-action="accept"]')
    prepare(ui,"camera")
    wait(lambda:slot("avReadyvideo"),bool,"external controls ready",150)
    slot("avGovideo",True)
    start(ui,"camera")
    wait(lambda:slot("avDonevideo"),bool,"remote screen consent",200)
    slot("avAckvideo",True)
    mark("Both sources approved in the connected voice room")
    result={}
    room=ui("air_room")
    for phase in PHASES:
        wait(lambda:slot("avReady"+phase),bool,"remote ready: "+phase,150)
        ui("play_duplex")
        try:
            slot("avGo"+phase,True)
            result[phase]=sample(ui,phase,880)
            assert room==ui("air_room")
            mark("Received on node1 "+phase+" "+json.dumps(result[phase]))
            wait(lambda:slot("avDone"+phase),bool,"remote sampled: "+phase,100)
            slot("avAck"+phase,True)
        finally:
            ui("stop")
    wait(lambda:slot("avReceipt"),bool,"remote stopped screen",80)
    ui("hd_camera",start=False)
    assert ui("airview")["phase"]=="connected"
    slot("avAckfinished",verdict(result))
    wait(lambda:slot("avDonefinished"),bool,"receipt for both endpoints",100)
    assert verdict(result),"Camera did not lower and regain quality"
    return {"node1":result}


if __name__=="__main__":
    cfg=json.loads(os.environ.pop("QA_TRANSFER"))
    if sys.argv[1]=="install":
        install(cfg)
    else:
        guest["call"](cfg,runner)
