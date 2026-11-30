"""End-to-end duplex media acceptance using the installed native AltNet client."""
from contextlib import contextmanager, ExitStack, nullcontext
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlparse
from urllib.request import urlopen

HERE=Path(__file__).resolve().parent
guest=runpy.run_path(str(HERE/"external-air-guest.py"))
SWEEP=("free","limited","restored")
PHASES=("video","off","strong","duplex",*SWEEP,"recovery","finished")
DIGEST="e2371d36ab812fa6b85e06c66f2d67d0f31947044d9ef729f81ec8a66eb62c01"


def install(cfg):
    assert not Path(guest["BROWSER"]).exists()
    assert urlparse(cfg["asset"]).scheme=="https" and urlparse(cfg["asset"]).hostname=="release-assets.githubusercontent.com"
    with tempfile.TemporaryDirectory() as tmp:
        archive=Path(tmp)/"altnet.tar.gz"
        digest=hashlib.sha256()
        with urlopen(cfg["asset"],timeout=100) as connection,archive.open("wb") as out:
            while chunk:=connection.read(1024*1024):
                out.write(chunk)
                digest.update(chunk)
        if digest.hexdigest()!=DIGEST:
            repack=runpy.run_path(str(HERE/"repack-air-camera.py"))
            assert digest.hexdigest()==repack["BASE"]
            candidate=Path(tmp)/"candidate.tar.gz"
            assert repack["build"](archive,candidate,HERE.parent/"browser/tor-browser/linux")==DIGEST
            archive=candidate
        subprocess.run(["sudo","-n","sh",str(HERE.parent/"scripts/install-ubuntu-browser.sh"),str(archive),DIGEST],check=True)
    assert Path("/opt/altnet-browser/BUILD-SHA256").read_text().strip()==DIGEST
    for unit in ("tor@default","yggdrasil","altnet-fast-ingress","altnet-entry-control.socket"):
        assert guest["run"]("systemctl","is-active",unit)=="active"


def limits(result):
    off,strong=result["off"],result["strong"]
    verdict={"keyboardReductionDb":round(off["keyboardDb"]-strong["keyboardDb"],2),
             "voiceChangeDb":round(strong["voiceGainDb"]-off["voiceGainDb"],2)}
    result.update(verdict)
    return verdict["keyboardReductionDb"]>=6 and verdict["voiceChangeDb"]>=-6 and strong["correlation"]>=.5


def measure(ui,wait,phase):
    if phase in SWEEP:
        room,pid=ui("air_room"),ui("browser_pid")
        ui("av_new_audio")
        time.sleep(10)
        assert ui("av_start_window")
        time.sleep(12)
        video=wait(lambda:ui("av_window"),bool,"completed camera render window",12)
        marker=ui("av_frame")
        audio=wait(lambda:ui("av_measure"),lambda v:v["phrases"]>=2,"remote speech during bandwidth change",65)
        assert ui("air_room")==room and ui("browser_pid")==pid and ui("airview")["phase"]=="connected"
        assert marker.get("markerOK") and video["frames"]>=2 and audio["correlation"]>=.5
        assert audio["phrases"]>=4 and audio["longestPhraseInterval"]<6
        result={"rendered":video,"audio":audio}
        result["outgoingQualitySamples"]=ui("av_link_stats")
        if phase=="restored":
            train=ui("av_sweep_speech")
            result["continuousSpeakerRecording"]=train
            assert train["phrases"]>=10 and max(train["longestPhraseInterval"],train["unmatchedStartSeconds"],train["unmatchedEndSeconds"])<6
        return result
    if phase in ("video","duplex"):
        if phase=="duplex":
            assert ui("av_measure")["phrases"]>=2
        return wait(lambda:ui("av_frame"),lambda v:v["distinct"]>=3,"three distinct remote camera frames",85)
    if phase=="finished":
        wait(lambda:ui("av_frame"),lambda v:v["distinct"]==0,"remote camera closed",35)
        assert ui("airview")["phase"]=="connected"
        return True
    ui("av_listen")
    return wait(lambda:ui("av_measure"),lambda v:v["phrases"]>=2,"two independently received speech phrases",80)


def begin(ui,phase):
    if phase in (*SWEEP,"recovery"):
        assert ui("av_camera_active")
        if phase=="free":
            assert ui("av_mark_sweep")
    elif phase=="duplex":
        ui("av_reset_frames")
        assert ui("av_camera_active")
    elif phase in ("video","finished"):
        if phase=="video":
            assert ui("av_enable_resume")
        if phase=="finished":
            ui("av_stop")
        if phase=="video" or ui("av_camera_active"):
            ui("av_camera",on=phase=="video")
    else:
        ui("av_begin",preset=phase)


def recovery(ui,wait,*,cut=False):
    room,pid=ui("air_room"),ui("browser_pid")
    def released():
        wait(lambda:ui("av_paused"),bool,"camera released during loss",45)
        ui("av_reset_frames")
    if cut:
        outage=runpy.run_path(str(HERE/"external-air-outage.py"))["disconnected"]
        with outage() as counters:
            released()
            while counters()["seconds"]<22:
                time.sleep(.2)
            fault=counters()
        assert all(n>0 for n in fault["droppedPackets"].values())
        restored=counters.restoration["mono"]
    else:
        released()
        ui("air_screen")
    wait(lambda:ui("av_camera_active"),bool,"opted-in camera restored",90)
    frame=wait(lambda:ui("av_frame"),lambda v:v["distinct"]>=3,"fresh video from the same contact",35)
    result={"video":frame,"cameraReleased":True}
    if cut:
        result.update(blackoutSeconds=counters.restoration["blackoutSeconds"],
                      threeFramesAfterRestoreSeconds=round(time.monotonic()-restored,2))
    ui("av_new_audio")
    result["audio"]=wait(lambda:ui("av_measure"),lambda m:m["phrases"]>=2,"fresh remote speech after recovery",75)
    assert ui("air_room")==room and ui("browser_pid")==pid
    return result


def overlay_interface():
    if str(guest["LINUX"]) not in sys.path:
        sys.path.insert(0,str(guest["LINUX"]))
    from contact_air import mesh_address
    return mesh_address()[0]


def wire_counts():
    root=Path("/sys/class/net")/overlay_interface()/"statistics"
    return [int((root/name).read_text()) for name in ("rx_bytes","tx_bytes")]


@contextmanager
def limited_overlay(rate):
    if os.environ.get("GITHUB_ACTIONS")!="true" or os.environ.get("RUNNER_ENVIRONMENT")!="github-hosted":
        raise RuntimeError("Bandwidth test requires a GitHub-hosted runner")
    assert 100<=rate<=180
    interface=overlay_interface()
    def apply(*args):
        subprocess.run(["sudo","-n",*args],check=True)
    with ExitStack() as clean:
        ifb="airqain"
        apply("ip","link","add",ifb,"type","ifb")
        clean.callback(apply,"ip","link","del",ifb)
        apply("ip","link","set",ifb,"up")
        for dev in (interface,ifb):
            apply("tc","qdisc","add","dev",dev,"root","netem","limit","32","rate",f"{rate}kbit")
            clean.callback(apply,"tc","qdisc","del","dev",dev,"root")
        apply("tc","qdisc","add","dev",interface,"ingress")
        clean.callback(apply,"tc","qdisc","del","dev",interface,"ingress")
        apply("tc","filter","add","dev",interface,"parent","ffff:","protocol","ipv6","matchall","action","mirred","egress","redirect","dev",ifb)
        yield
        for dev in (interface,ifb):
            stats=json.loads(guest["run"]("tc","-j","-s","qdisc","show","dev",dev))
            assert any(q.get("kind")=="netem" and q.get("bytes",0)>4096 for q in stats),dev


def sweep_changed(data):
    def pixels(stage):
        window=data[stage]["rendered"]
        return sum(int(w)**2*n for w,n in window["widths"].items())/window["seconds"]
    free,limited,restored=map(pixels,SWEEP)
    return min(free,restored)>1.2*limited


def runner(ui,cfg):
    wait,exchange=guest["wait"],guest["exchange"]
    wait(lambda:ui("airview"),lambda s:s["phase"]=="connected" and len(s["people"])==2,"connected to node1",280)
    data={}
    limit=None
    for phase in PHASES:
        begin(ui,phase)
        with (limited_overlay(limit) if phase=="limited" else nullcontext()):
            exchange(cfg,"avReady"+phase,True)
            exchange(cfg,"avGo"+phase)
            if phase=="free":
                before,start=wire_counts(),time.monotonic()
            data[phase]=recovery(ui,wait,cut=True) if phase=="recovery" else measure(ui,wait,phase)
            if phase=="free":
                duration=time.monotonic()-start
                rates=[round((end-begin)*8/duration/1000) for end,begin in zip(wire_counts(),before)]
                assert min(rates)>0
                data[phase]["wireKbitPerSecond"]=rates
                limit=max(100,min(180,round(min(rates)*.60)))
            if phase=="limited":
                data[phase]["kbitPerDirection"]=limit
            print("Incoming on Actions",phase,json.dumps(data[phase]),flush=True)
            exchange(cfg,"avDone"+phase,True)
            exchange(cfg,"avAck"+phase)
    passed=limits(data)
    exchange(cfg,"avReceipt",True)
    print("Incoming on Actions",json.dumps(data),flush=True)
    with open(os.environ["GITHUB_STEP_SUMMARY"],"a") as f:
        print("### Received from node1\n\n```json\n"+json.dumps(data,indent=2)+"\n```",file=f)
    assert passed,"Noise or speech threshold missed on Actions"
    assert sweep_changed(data),"Bandwidth response missed on Actions"


def host(e,slot,wait,mark):
    ui=e.cmd
    wait(lambda:slot("avJoined"),bool,"guest acceptance and verified overlay after approval",570)
    mark("External participant confirmed the signed identity and authenticated route")
    wait(lambda:ui("airview"),lambda s:s["phase"]=="invited" and guest["GUEST_CALLSIGN"] in s["text"],"incoming from external participant",280)
    assert not ui("has_capture")
    ui("airclick",selector='[data-air-action="accept"]')
    wait(lambda:ui("airview"),lambda s:s["phase"]=="connected" and len(s["people"])==2,"connected to external participant")
    data={}
    for phase in PHASES:
        begin(ui,phase)
        wait(lambda:slot("avReady"+phase),bool,phase+" remote ready",120)
        slot("avGo"+phase,True)
        data[phase]=recovery(ui,wait) if phase=="recovery" else measure(ui,wait,phase)
        mark("Incoming on node1 "+phase+" "+json.dumps(data[phase]))
        wait(lambda:slot("avDone"+phase),bool,phase+" remote checked",150)
        slot("avAck"+phase,True)
    passed=limits(data)
    wait(lambda:slot("avReceipt"),bool,"delivery of final acknowledgement",65)
    mark("Incoming on node1 "+json.dumps(data))
    assert passed,"Noise or speech threshold missed on node1"
    assert sweep_changed(data),"Bandwidth response missed on node1"
    return {"incomingOnNode1":data}


if __name__=="__main__":
    try:
        cfg=json.loads(os.environ.pop("QA_TRANSFER"))
        if sys.argv[1]=="install":
            install(cfg)
        else:
            with subprocess.Popen(["sh",str(HERE/"external-air-av-camera.sh"),"blue"],
                                  stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True) as cam:
                try:
                    assert cam.stdout.readline().strip()=="ready","V4L2 kernel capture device unavailable"
                    print("Camera input: kernel V4L2 loopback",flush=True)
                    guest["call"](cfg,runner)
                finally:
                    cam.stdin.close()
                    cam.wait(timeout=20)
    except Exception as exc:
        import traceback
        msg=str(exc) if isinstance(exc,(AssertionError,RuntimeError)) and str(exc).startswith(("UI did not complete","Timed out","Noise or speech")) else type(exc).__name__
        print("Acceptance failed:",msg,[(Path(s.filename).name,s.lineno) for s in traceback.extract_tb(exc.__traceback__)],flush=True)
        sys.exit(1)
