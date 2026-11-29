"""End-to-end duplex media acceptance using the installed native AltNet client."""
from contextlib import contextmanager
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
DIGEST="9ac81bc77cba65d864e887a0dcdcbe2fa3f13c71bfd194c2e4ea0c2ae8af997c"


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
        assert digest.hexdigest()==DIGEST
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
    if phase=="video":
        return wait(lambda:ui("av_frame"),lambda v:v["distinct"]>=3,"three distinct remote camera frames",85)
    if phase=="finished":
        wait(lambda:ui("av_frame"),lambda v:v["distinct"]==0,"remote camera closed",35)
        assert ui("airview")["phase"]=="connected"
        return True
    return wait(lambda:ui("av_measure"),lambda v:v["phrases"]>=2,"two independently received speech phrases",80)


def begin(ui,phase):
    if phase in ("video","finished"):
        if phase=="finished":
            ui("av_stop")
        ui("av_camera",on=phase=="video")
    else:
        ui("av_begin",preset=phase)


def runner(ui,cfg):
    wait,exchange=guest["wait"],guest["exchange"]
    wait(lambda:ui("airview"),lambda s:s["phase"]=="connected" and len(s["people"])==2,"connected to node1",280)
    data={}
    for phase in ("video","off","strong","finished"):
        begin(ui,phase)
        exchange(cfg,"avReady"+phase,True)
        exchange(cfg,"avGo"+phase)
        data[phase]=measure(ui,wait,phase)
        print("Incoming on Actions",phase,json.dumps(data[phase]),flush=True)
        exchange(cfg,"avDone"+phase,True)
        exchange(cfg,"avAck"+phase)
    passed=limits(data)
    print("Incoming on Actions",json.dumps(data),flush=True)
    with open(os.environ["GITHUB_STEP_SUMMARY"],"a") as f:
        print("### Received from node1\n\n```json\n"+json.dumps(data,indent=2)+"\n```",file=f)
    assert passed,"Noise or speech threshold missed on Actions"


def host(e,slot,wait,mark):
    ui=e.cmd
    wait(lambda:ui("airview"),lambda s:s["phase"]=="invited" and "Эфир Стриж" in s["text"],"incoming from external participant",280)
    assert not ui("has_capture")
    ui("airclick",selector='[data-air-action="accept"]')
    wait(lambda:ui("airview"),lambda s:s["phase"]=="connected" and len(s["people"])==2,"connected to external participant")
    data={}
    for phase in ("video","off","strong","finished"):
        begin(ui,phase)
        wait(lambda:slot("avReady"+phase),bool,phase+" remote ready",120)
        slot("avGo"+phase,True)
        data[phase]=measure(ui,wait,phase)
        mark("Incoming on node1 "+phase+" "+json.dumps(data[phase]))
        wait(lambda:slot("avDone"+phase),bool,phase+" remote checked",150)
        slot("avAck"+phase,True)
    passed=limits(data)
    mark("Incoming on node1 "+json.dumps(data))
    assert passed,"Noise or speech threshold missed on node1"
    return {"incomingOnNode1":data}


if __name__=="__main__":
    try:
        cfg=json.loads(os.environ.pop("QA_TRANSFER"))
        if sys.argv[1]=="install":
            install(cfg)
        elif sys.argv[1]=="input-ready":
            guest["call"](cfg,runner)
        else:
            with subprocess.Popen(["sh",str(HERE/"external-air-av-camera.sh"),"blue"],
                                  stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True) as cam:
                try:
                    if cam.stdout.readline().strip()=="ready":
                        print("Camera input: kernel V4L2 loopback",flush=True)
                        guest["call"](cfg,runner)
                    else:
                        cam.wait(timeout=12)
                        print("Camera input: controlled frames at FFmpeg capture input in a private mount namespace",flush=True)
                        env={**os.environ,"QA_TRANSFER":json.dumps(cfg)}
                        subprocess.run(["sudo","-n","--preserve-env=QA_TRANSFER,GITHUB_STEP_SUMMARY","unshare","--mount","--propagation","private","/usr/bin/python3","-IBu",str(HERE/"external-air-av-input.py")],check=True,env=env)
                finally:
                    cam.stdin.close()
                    cam.wait(timeout=20)
    except Exception as exc:
        import traceback
        msg=str(exc) if isinstance(exc,(AssertionError,RuntimeError)) and str(exc).startswith(("UI did not complete","Timed out","Noise or speech")) else type(exc).__name__
        print("Acceptance failed:",msg,[(Path(s.filename).name,s.lineno) for s in traceback.extract_tb(exc.__traceback__)],flush=True)
        sys.exit(1)
