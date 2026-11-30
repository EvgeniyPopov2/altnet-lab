"""End-to-end duplex media acceptance using the installed native AltNet client."""
from contextlib import contextmanager, ExitStack, nullcontext
import hashlib
import json
import os
from pathlib import Path
import runpy
import secrets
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
DIGEST="9f58edbf3c65f6e3bd45106f89a5c33bb61ee071e1753c9a4e3781326e68bdc6"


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
        seconds=30
        assert ui("av_mark_window_speech")
        assert ui("av_start_window",seconds=seconds)
        time.sleep(seconds)
        video=wait(lambda:ui("av_window"),bool,"completed camera render window",12)
        audio=ui("av_measure")
        assert ui("air_room")==room and ui("browser_pid")==pid and ui("airview")["phase"]=="connected"
        result={"rendered":video,"audio":audio}
        result["speakerDuringVideo"]=ui("av_window_speech")
        result["outgoingQualitySamples"]=ui("av_link_stats")
        if phase=="restored":
            train=ui("av_sweep_speech")
            result["continuousSpeakerRecording"]=train
        return result
    if phase in ("video","duplex"):
        if phase=="duplex":
            assert ui("av_measure")["phrases"]>=2
            ready=set()
            def moving(v):
                if v.get("markerOK"):
                    ready.add(v["distinct"])
                else:
                    ready.clear()
                return len(ready)>=3
            # Measure available cadence on the actual screen in the free phase.
            # A valid moving 160px stream can already deliver the required 10 fps.
            return wait(lambda:ui("av_frame"),moving,"three distinct remote pictures before the bandwidth sweep",85)
        return wait(lambda:ui("av_frame"),lambda v:v["distinct"]>=3,"three distinct remote camera frames",85)
    if phase=="finished":
        wait(lambda:ui("av_frame"),lambda v:v["distinct"]==0,"remote camera closed",35)
        assert ui("airview")["phase"]=="connected"
        return True
    ui("av_listen")
    return wait(lambda:ui("av_noise_measure"),lambda v:v["phrases"]>=5,"five copies of the same speech and typing sample",105)


def begin(ui,phase,wait):
    if phase in (*SWEEP,"recovery"):
        assert ui("av_camera_active")
        if phase=="free":
            assert ui("av_mark_sweep")
    elif phase=="duplex":
        room,pid=ui("air_room"),ui("browser_pid")
        wait(lambda:ui("av_camera_active"),bool,"opted-in camera ready before the bandwidth sweep",45)
        assert ui("air_room")==room and ui("browser_pid")==pid
        ui("av_reset_frames")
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
    result["audio"]=wait(lambda:ui("av_recovery_measure"),lambda m:min(m["phrases"],m.get("inputPhrases",0))>=2,
                         "live microphone and fresh remote speech after recovery",75)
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
def voice_octets():
    assert os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted"
    interface=overlay_interface()
    table="air_voice_"+secrets.token_hex(5)
    nft=["sudo","-n","nft"]
    rules=[f"create table inet {table}"]
    for hook,dev in (("input","iifname"),("output","oifname")):
        rules.append(f"add chain inet {table} {hook} {{ type filter hook {hook} priority -10; policy accept; }}")
        for port in ("sport","dport"):
            rules.append(f'add rule inet {table} {hook} {dev} "{interface}" tcp {port} 17911 counter')
    subprocess.run([*nft,"-f","-"],input="\n".join(rules)+"\n",text=True,check=True)
    try:
        def counts():
            rows=json.loads(guest["run"](*nft,"-j","list","table","inet",table))["nftables"]
            return [sum(e["counter"]["bytes"] for row in rows if "rule" in row and row["rule"]["chain"]==hook
                        for e in row["rule"]["expr"] if "counter" in e) for hook in ("input","output")]
        yield counts
    finally:
        subprocess.run([*nft,"delete","table","inet",table],check=True)


@contextmanager
def bandwidth_control():
    if os.environ.get("GITHUB_ACTIONS")!="true" or os.environ.get("RUNNER_ENVIRONMENT")!="github-hosted":
        raise RuntimeError("Bandwidth test requires a GitHub-hosted runner")
    interface=overlay_interface()
    def apply(*args):
        subprocess.run(["sudo","-n",*args],check=True)
    with ExitStack() as clean:
        ifb="airqain"
        apply("ip","link","add",ifb,"type","ifb")
        clean.callback(apply,"ip","link","del",ifb)
        apply("ip","link","set",ifb,"up")
        for dev in (interface,ifb):
            apply("tc","qdisc","add","dev",dev,"root","handle","1:","netem","limit","32","rate","1gbit")
            clean.callback(apply,"tc","qdisc","del","dev",dev,"root")
        apply("tc","qdisc","add","dev",interface,"ingress")
        clean.callback(apply,"tc","qdisc","del","dev",interface,"ingress")
        apply("tc","filter","add","dev",interface,"parent","ffff:","protocol","ipv6","matchall","action","mirred","egress","redirect","dev",ifb)
        def octets(dev):
            stats=json.loads(guest["run"]("tc","-j","-s","qdisc","show","dev",dev))
            return next(q["bytes"] for q in stats if q["kind"]=="netem" and q["handle"]=="1:")
        @contextmanager
        def limit(rates):
            assert len(rates)==2 and all(60<=rate<=500 for rate in rates)
            before=[octets(d) for d in (ifb,interface)]
            try:
                for dev,rate in zip((ifb,interface),rates):
                    apply("tc","qdisc","change","dev",dev,"root","handle","1:","netem","limit","32","rate",f"{rate}kbit")
                yield
                assert all(octets(d)-b>4096 for d,b in zip((ifb,interface),before))
            finally:
                # Keep queued packets in place. Deleting a busy netem here would
                # turn recovery of bandwidth into an additional packet-loss test.
                for dev in (ifb,interface):
                    apply("tc","qdisc","change","dev",dev,"root","handle","1:","netem","limit","32","rate","1gbit")
        yield limit


def uninterrupted(heard):
    return (heard.get("phrases",0)>=6 and heard["sequenceBreaks"]==0
            and heard["longestPhraseInterval"]<6
            and max(heard["unmatchedStartSeconds"],heard["unmatchedEndSeconds"])<5.5)


def priority_and_return(data):
    low=data["limited"]
    restored=data["restored"]["rendered"]
    return (low["rendered"]["markerOK"] and uninterrupted(low["speakerDuringVideo"])
            and restored["markerOK"] and restored["frames"]>=10*restored["seconds"]
            and data["restored"]["audio"].get("phrases",0)>=2)


def smooth_duplex_video(data):
    return all(data[p]["rendered"].get("markerOK") and
               data[p]["rendered"]["frames"] >= 10*data[p]["rendered"]["seconds"]
               and uninterrupted(data[p]["speakerDuringVideo"]) for p in ("free","restored"))


def sweep_changed(data):
    def pixels(stage):
        window=data[stage]["rendered"]
        return sum(int(w)**2*n for w,n in window["widths"].items())/window["seconds"]
    free,limited,restored=map(pixels,SWEEP)
    valid=all(data[s]["rendered"].get("markerOK") and data[s]["rendered"]["frames"]>=2
              and data[s]["audio"].get("phrases",0)>=2 and data[s]["audio"].get("longestPhraseInterval",99)<8
              and data[s]["audio"].get("correlation",0)>=.5 for s in SWEEP)
    train=data["restored"]["continuousSpeakerRecording"]
    voice=(train.get("phrases",0)>=max(10,int((train.get("seconds",0)-4)//4)) and train["sequenceBreaks"]==0
           and train["longestPhraseInterval"]<8 and max(train["unmatchedStartSeconds"],train["unmatchedEndSeconds"])<6)
    adapted=min(free,restored)>1.2*limited or data["limited"]["rendered"]["fps"]>=10
    return valid and voice and uninterrupted(data["limited"]["speakerDuringVideo"]) and smooth_duplex_video(data) and adapted


def runner(ui,cfg):
    guest["wait"](lambda:ui("airview"),lambda s:s["phase"]=="connected" and len(s["people"])==2,"connected to node1",280)
    with bandwidth_control() as limit_overlay:
        runner_phases(ui,cfg,limit_overlay)


def runner_phases(ui,cfg,limit_overlay):
    wait,exchange=guest["wait"],guest["exchange"]
    data={}
    limit=[95,95]
    room,pid=ui("air_room"),ui("browser_pid")
    for phase in PHASES:
        assert ui("air_room")==room and ui("browser_pid")==pid
        begin(ui,phase,wait)
        with (limit_overlay(limit) if phase=="limited" else nullcontext()):
            exchange(cfg,"avReady"+phase,True)
            exchange(cfg,"avGo"+phase)
            with (voice_octets() if phase in SWEEP else nullcontext()) as voice_bytes:
                if phase in SWEEP:
                    before,start=wire_counts(),time.monotonic()
                data[phase]=recovery(ui,wait,cut=True) if phase=="recovery" else measure(ui,wait,phase)
                if phase in SWEEP:
                    duration=time.monotonic()-start
                    rates=[round((end-begin)*8/duration/1000) for end,begin in zip(wire_counts(),before)]
                    speech=[round(n*8/duration/1000) for n in voice_bytes()]
                    assert min(rates)>0 and min(speech)>0
                    data[phase].update(wireKbitPerSecond=rates,voiceWireKbitPerSecond=speech)
                    print("Measured total and voice (RX, TX kbit/s):",phase,rates,speech,flush=True)
            if phase=="limited":
                data[phase]["kbitPerDirection"]=limit
            print("Incoming on Actions",phase,json.dumps(data[phase]),flush=True)
            exchange(cfg,"avDone"+phase,True)
            peer_result=exchange(cfg,"avAck"+phase)
    passed=limits(data)
    data["motionAndSpeechPassed"]=smooth_duplex_video(data)
    exchange(cfg,"avReceipt",True)
    print("Incoming on Actions",json.dumps(data),flush=True)
    with open(os.environ["GITHUB_STEP_SUMMARY"],"a") as f:
        print("### Received from node1\n\n```json\n"+json.dumps(data,indent=2)+"\n```",file=f)
    with open(os.environ["GITHUB_OUTPUT"],"a") as f:
        print("noise_ok="+str(passed and peer_result["noisePassed"] is True).lower(),file=f)
        print("sweep_ok="+str(sweep_changed(data) and peer_result["bandwidthPassed"] is True).lower(),file=f)
    assert data["limited"]["kbitPerDirection"]==[95,95] and priority_and_return(data)
    assert peer_result["priorityPassed"] is True,"Voice priority or video recovery missed on node1"


def host(e,slot,wait,mark):
    ui=e.cmd
    wait(lambda:slot("avJoined"),bool,"guest acceptance and verified overlay after approval",570)
    mark("External participant confirmed the signed identity and authenticated route")
    wait(lambda:ui("airview"),lambda s:s["phase"]=="invited" and guest["GUEST_CALLSIGN"] in s["text"],"incoming from external participant",280)
    assert not ui("has_capture")
    ui("airclick",selector='[data-air-action="accept"]')
    wait(lambda:ui("airview"),lambda s:s["phase"]=="connected" and len(s["people"])==2,"connected to external participant")
    data={}
    room,pid=ui("air_room"),ui("browser_pid")
    for phase in PHASES:
        assert ui("air_room")==room and ui("browser_pid")==pid
        begin(ui,phase,wait)
        wait(lambda:slot("avReady"+phase),bool,phase+" remote ready",120)
        slot("avGo"+phase,True)
        data[phase]=recovery(ui,wait) if phase=="recovery" else measure(ui,wait,phase)
        mark("Incoming on node1 "+phase+" "+json.dumps(data[phase]))
        wait(lambda:slot("avDone"+phase),bool,phase+" remote checked",150)
        if phase=="finished":
            slot("avAck"+phase,{"noisePassed":bool(limits(data)),"bandwidthPassed":bool(sweep_changed(data)),
                               "priorityPassed":bool(priority_and_return(data))})
        else:
            slot("avAck"+phase,True)
    data["motionAndSpeechPassed"]=smooth_duplex_video(data)
    wait(lambda:slot("avReceipt"),bool,"delivery of final acknowledgement",65)
    mark("Incoming on node1 "+json.dumps(data))
    assert priority_and_return(data),"Voice priority or video recovery missed on node1"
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
