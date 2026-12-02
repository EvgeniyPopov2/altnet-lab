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
    updates={prefix+n:(native/n).read_bytes().replace(b"\r\n",b"\n") for n in ("air_prism.py","air_tracks.py","contact_air.py","air_capture.py","voice_transport.py","air_playout.py")}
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
            for filename in ("air_prism.py", "air_playout.py"):
                if prefix + filename not in updates:
                    continue
                payload = updates.pop(prefix + filename)
                info = tarfile.TarInfo(prefix + filename)
                info.mode,info.size=0o644,len(payload)
                new.addfile(info,io.BytesIO(payload))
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
    for name in ("air_prism.py","air_capture.py","air_tracks.py","contact_air.py","voice_transport.py","air_playout.py"):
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


def sample(ui,phase):
    pictures=set()
    heights=[]
    levels=[]
    assert ui("av_mark_sweep")
    before=ui("hd_stages")
    video_observed=bool(ui("hd_count_frames",seconds=PHASES[phase]))
    began=time.monotonic()
    progress=[]
    next_sample=0
    while time.monotonic()-began<PHASES[phase]:
        view=ui("hd_view")
        elapsed=time.monotonic()-began
        if elapsed>=next_sample:
            progress.append(dict(seconds=round(elapsed,2),**ui("av_audio_progress")))
            next_sample=elapsed+1.5
        if view["level"] is not None:
            levels.append(int(view["level"]))
        if (view["width"],view["height"]) in ((1280,720),(960,540),(640,360),(320,180),(256,144)):
            heights.append(view["height"])
            pictures.add(view["hash"])
        time.sleep(.45)
    view=ui("hd_view")
    frames=view["painted"]
    detail_frames=view["detailFrames"]
    assert 0<=detail_frames<=frames
    drawn=view["drawn"]
    distinct,coalesced=view["distinct"],view["coalesced"]
    after=ui("hd_stages")
    elapsed=time.monotonic()-began
    # Срез записи заканчивается до вычисления корреляции для обоих направлений.
    audio=ui("av_sweep_speech",checkParts=True,traceEdges=True)
    assert 0<=coalesced<=drawn and 0<=distinct<=drawn,(phase,drawn,distinct,coalesced)
    keys=("encoded","sent","sentBytes","acked","roundTripMs","creditMs","frameWaitMs","byteWaitMs","picturePaceMs","voiceWaitMs","pacedMs","received","panel","reserveSamples","reserveTotalMs","reserveLow","reserveHealthy")
    for optional in ("prismZstdSent", "prismZstdReceived", "prismExactSent", "prismMotionSent", "prismExactReceived", "prismMotionReceived",
                     "wideScreenFrames", "wideByCount", "wideByBytes", "wideDepthSum",
                     "wideBytesSum", "wideOver36", "wideOver24k",
                     "voiceWindowMs", "staleScreenFrames", "screenSourceSkips",
                     "noticeLow", "noticeHigh", "resumeByNotice", "resumeByAck",
                     "noticeLeadSamples", "noticeLeadMs", "resumeFrameSamples", "resumeFrameMs"):
        if optional in before and optional in after:
            keys += (optional,)
    monotone=all(key in before and key in after and after[key]>=before[key] for key in keys)
    counts={key:after[key]-before[key] if monotone else 0 for key in keys}
    for key in ("tileSent","tileReceived","tileBytesSent","tileDenseBytes","receivePayloadMs","receivePrismMs","receiveVoiceHoldMs","receivePanelHoldMs","panelWaits","panelEarlyAcks","receiveRateHoldMs","lowReserveFrames"):
        if key in before and key in after and after[key]>=before[key]:
            counts[key]=after[key]-before[key]
    video_observed=video_observed and monotone
    samples=counts["reserveSamples"]
    # При пропаже видео сохраняем проверку речи до конца звонка.
    assert 0<=samples<=counts["acked"] and counts["reserveLow"]+counts["reserveHealthy"]<=samples, (phase,"missing or inconsistent receiver feedback")
    assert counts["reserveTotalMs"]<=1000*samples, (phase,"invalid playout reserve")
    rates={k:round(counts[k]/elapsed,2) for k in ("encoded","sent","received","panel")}
    return dict(videoObserved=video_observed,progress=progress,levels=levels,heights=heights,pictures=len(pictures),paintedFrames=frames,detailFrames=detail_frames,visibleFps=round(frames/PHASES[phase],2),
                stageFps=rates,stageCounts=counts,decoderDraws=drawn,distinctDecoded=distinct,coalescedDraws=coalesced,decoderDrawFps=round(drawn/PHASES[phase],2),seconds=round(elapsed,2),speech=audio,changes=ui("hd_changes"))


def speech_passed(rows):
    for row in rows.values():
        for side in (row["speech"],row["speech"]["localMicrophone"]):
            if not av["uninterrupted"](side) or side.get("threePartMatches",0)<max(6,int(side["seconds"]//4)-1):
                return False
            if side["interiorPhrases"]!=side["completeInterior"]:
                return False
    return True


def verdict(rows):
    # Игнорируем переходное начало каждого окна и краткий единичный пробный подъём.
    def steady_height(phase):
        heights=rows[phase]["heights"]
        return statistics.mean(heights[len(heights)//3:])
    for row in rows.values():
        if (not row.get("videoObserved",True) or not row["levels"] or not row["heights"] or row["pictures"]<2 or not row["decoderDraws"]
                or not all(row["stageCounts"][k]>0 for k in ("sent","acked","received","panel","reserveSamples"))):
            return False
    reduced = steady_height("limited") < min(steady_height("free"),steady_height("restored"))
    free = rows["free"]["visibleFps"]
    restored = rows["restored"]["visibleFps"]
    limited = rows["limited"]["visibleFps"]
    # Пространственная адаптация может сохранить ту же плавность при меньшем кадре.
    return reduced and limited>0 and min(free,restored)>=10


def runner(ui,cfg):
    prepare(ui,"screen")
    guest["exchange"](cfg,"avReadyvideo",True)
    guest["exchange"](cfg,"avGovideo")
    start(ui,"screen")
    guest["exchange"](cfg,"avDonevideo",True)
    guest["exchange"](cfg,"avAckvideo")
    ui("av_begin",preset="off",speechOnly=True)
    ui("av_listen")
    result={}
    room=ui("air_room")
    with av["bandwidth_control"]() as limit:
        for phase in PHASES:
            with limit([180,180]) if phase=="limited" else nullcontext():
                guest["exchange"](cfg,"avReady"+phase,True)
                guest["exchange"](cfg,"avGo"+phase)
                result[phase]=sample(ui,phase)
                assert ui("air_room")==room
                guest["exchange"](cfg,"avDone"+phase,True)
                guest["exchange"](cfg,"avAck"+phase)
            print("Received on Ubuntu",phase,json.dumps(result[phase]),flush=True)
    # Оба участника остаются в комнате, пока хозяин проверяет выключение камеры.
    guest["exchange"](cfg,"avReceipt",True)
    with open(os.environ["GITHUB_STEP_SUMMARY"],"a") as out:
        print("Ubuntu · screen to node1, camera from node1",json.dumps(result),file=out)
    camera_ok=guest["exchange"](cfg,"avAckfinished")
    try:
        ui("hd_screen",start=False)
        guest["wait"](lambda:ui("hd_view"),lambda s:s["level"] is None,"screen stopped",12)
        ui("av_stop")
        assert ui("airview")["phase"]=="connected"
    finally:
        guest["exchange"](cfg,"avDonefinished",True)
    assert camera_ok is True,"Node1 did not pass the video and speech checks"
    assert speech_passed(result),"Remote speech on Ubuntu or its microphone missed phrase checks"
    assert verdict(result),"Screen did not lower and regain quality"


def host(e,slot,wait,mark):
    with e.ssh.open_sftp() as files:
        files.put(str(HERE/"external-air-av-probe.py"),e.temp+"/external-air-av-probe.py")
    ui=e.cmd
    wait(lambda:slot("avJoined"),bool,"external participant admitted",570)
    wait(lambda:ui("airview"),lambda s:s["phase"]=="invited","incoming call",240)
    ui("airclick",selector='[data-air-action="accept"]')
    prepare(ui,"camera")
    wait(lambda:slot("avReadyvideo"),bool,"external controls ready",150)
    slot("avGovideo",True)
    start(ui,"camera")
    wait(lambda:slot("avDonevideo"),bool,"remote screen consent",200)
    ui("av_begin",preset="off",speechOnly=True)
    ui("av_listen")
    slot("avAckvideo",True)
    mark("Both sources approved in the connected voice room")
    result={}
    room=ui("air_room")
    for phase in PHASES:
        wait(lambda:slot("avReady"+phase),bool,"remote ready: "+phase,150)
        slot("avGo"+phase,True)
        result[phase]=sample(ui,phase)
        assert room==ui("air_room")
        mark("Received on node1 "+phase+" "+json.dumps(result[phase]))
        wait(lambda:slot("avDone"+phase),bool,"remote sampled: "+phase,100)
        slot("avAck"+phase,True)
    wait(lambda:slot("avReceipt"),bool,"remote recorded all phases",80)
    stopped=False
    try:
        ui("hd_camera",start=False)
        wait(lambda:ui("hd_view"),lambda s:s["level"] is None,"camera stopped",12)
        ui("av_stop")
        stopped=ui("airview")["phase"]=="connected"
    finally:
        slot("avAckfinished",stopped and verdict(result) and speech_passed(result))
    assert stopped,"Camera did not stop in the connected room"
    wait(lambda:slot("avDonefinished"),bool,"receipt for both endpoints",100)
    assert speech_passed(result),"Remote speech on node1 or its microphone missed phrase checks"
    assert verdict(result),"Camera did not lower and regain quality"
    return {"node1":result}


if __name__=="__main__":
    cfg=json.loads(os.environ.pop("QA_TRANSFER"))
    if sys.argv[1]=="install":
        install(cfg)
    else:
        guest["call"](cfg,runner)
