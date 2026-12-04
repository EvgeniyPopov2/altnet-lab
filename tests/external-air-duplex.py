"""Две камеры через настоящий WAN: неизменная сборка, PCM и кадры на экране.

Отчёт публичный: только измерения, перечисления и контрольные суммы.
Ключи, адреса, данные профиля, текст исключений и PCM в JSON не попадают.
"""
from contextlib import contextmanager, nullcontext
import hashlib
import json
import math
import os
from pathlib import Path
import runpy
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlparse
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
DIGEST = 'f77a1b5e29522cbcb05a811ecbd5f39cf2f4cec0c0861f2c3907ee297b897438'
SOURCE = 'df5cecc51f85d1f4ef664c9023c590e3e0dc655e'
PHASES = {"free": 45, "limited": 45, "restored": 60}
FORMAT = "720p30"
LIMIT_KBIT = 95
TRACE_DIAGNOSTICS = True
# Только уже существующие суммарные счётчики; новые события или PCM не собираются.
STAGE_COUNTERS = ('encoded', 'sent', 'acked', 'received', 'panel', 'sentBytes', 'roundTripMs', 'receivePayloadMs', 'reserveSamples', 'reserveTotalMs', 'reserveLow', 'reserveHealthy', 'creditMs', 'voiceWindowMs', 'frameWaitMs', 'byteWaitMs', 'picturePaceMs', 'voiceWaitMs', 'pacedMs', 'receiveVoiceHoldMs', 'receivePanelHoldMs', 'receiveRateHoldMs', 'panelWaits', 'panelEarlyAcks', 'lowReserveFrames', 'staleCameraFrames', 'noticeLow', 'noticeHigh', 'resumeByNotice', 'resumeByAck', 'noticeLeadSamples', 'noticeLeadMs', 'resumeFrameSamples', 'resumeFrameMs')
OUTAGE_SECONDS = 22
RECOVERY_WINDOW = 120
CRITICAL = {'Browser/altnet-linux/air_capture.py': '1341f5706f73e4ce9ca027ab60362d3d65e761d8c5162c46f17f6d7756b94e36', 'Browser/altnet-linux/air_tracks.py': 'c1eaa42fa8aad1fa089fc25aa440166cd310907985b2c0cb05763ae77809b8d3', 'Browser/altnet-linux/air_playout.py': '4a1af36d811b8414e6d77ef9698cef867b63a5f4755c4316e4e21e5a471fd8b6', 'Browser/altnet-linux/voice_transport.py': '190ecad2237d4cedbc4d3949c3aa62042b72393c73a5eac8b55b44963a4a3dec', 'Browser/altnet-linux/contact_air.py': '73e951764106252260b90de4e7de89cc0be372637601c8c44c4e584cee1408c3', 'Browser/altnet-linux/air_prism.py': '7ad8d3d846bd872298c1e32f4b2ed888a7a986c17f4b1d31e8e5c8d7760e1ef3', 'Browser/altnet-linux/air_tor.py': '5f42e5f16aa3ecc161155ea1b0fb5586c6c888e20cbdc103cc33820e56fa489b', 'Browser/altnet-linux/join_link.py': '8d355a59a173ad203ec52f197765cc3c795e38febbee6ac707ea3d01dd24b20e', 'Browser/omni.ja': '518b4a9994cc853caf30001aef555fbd5a111fc0ab4ae765598c19b7e25d8b99', 'Browser/browser/omni.ja': '866527a34dc91613e4163ea30a5b3a1a3924726f684b2b862ff13b8e2cedf4ba', 'Browser/altnet-linux/air_audio_trace.py': 'a7ab20c19246206f893855a201cbe89875a5da87c3ee8da6971ca4688be91e6e'}
PRESENTED_COUNTER = r"""
// Browser.panel body. QA only: args[0] is the measurement duration in seconds.
let stage = win.document.querySelector('.air-track-stage');
const seconds = args[0];
if (!stage || !Number.isFinite(seconds) || seconds <= 0 || seconds > 600)
  throw new Error('Invalid presented-frame measurement');
if (typeof ChromeUtils.now !== 'function' || typeof win.VideoFrame !== 'function')
  throw new Error('Privileged clock or VideoFrame unavailable');
const clock = () => ChromeUtils.now();
let resolution = Infinity, priorClock = clock();
for (let i=0; i<1000; i++) {
  const next = clock();
  if (next < priorClock) throw new Error('Non-monotonic QA clock');
  if (next > priorClock) resolution = Math.min(resolution, next-priorClock);
  priorClock = next;
}
if (!Number.isFinite(resolution) || resolution >= 1)
  throw new Error('QA clock resolution not verified');
const start = clock(), end = start+seconds*1000;
const legacyStart = win.performance.now(), legacyEnd = legacyStart+seconds*1000;
const counterVersion = 'presented-videoframe-per-raf-wan-v2';
const allowMissing=!!args[1];
let restoreOK=true;
const token = String(Number(stage.dataset.qaRound || 0)+1);
let active = true, watched = null, context = null, original = null, wrapper = null;
let epoch = 0, serial = 0, consumed = 0, lastSource = null, latest = null;
let lastPresented = start, lastLegacy = legacyStart, lastPresentedId = null;
let frames = 0, detailFrames = 0, draws = 0, distinct = 0, coalesced = 0, duplicateDraws = 0;
let maxGap = 0, legacyMaxGap = 0, over100 = 0, over250 = 0, legacyOver250 = 0;
let totalProbeMs = 0, maxProbeMs = 0, totalFingerprintMs = 0, maxFingerprintMs = 0;
let maxOriginalDrawMs = 0, lastSampleStart = -Infinity, previousMotion = null;
let motionDistinct = 0, animation = 0, lastFullPublish = -Infinity;
const worst = [], motionSamples = [];
const tile = win.document.createElement('canvas'); tile.width=32; tile.height=18;
const tileContext = tile.getContext('2d', {willReadFrequently:true});
if (!tileContext) throw new Error('QA sample canvas unavailable');
stage.dataset.qaRound = stage.dataset.qaDrawing = token;
stage.dataset.qaClock = 'ChromeUtils.now-v1';
stage.dataset.qaClockResolution = String(resolution);
stage.dataset.qaCounterVersion = counterVersion;
stage.dataset.qaCounterError = '';
stage.dataset.qaCounterComplete = stage.dataset.qaCounterRestored = stage.dataset.qaMotionVerified = 'false';

function cost(value) { totalProbeMs += value; maxProbeMs = Math.max(maxProbeMs, value); }
function publish(force=false) {
  stage.dataset.qaFrames=String(frames);
  stage.dataset.qaDetailFrames=String(detailFrames);
  stage.dataset.qaIntervals=String(frames);
  const now=clock();
  // Keep the five-second frame counter live, but do not serialize diagnostics every frame.
  if(!force && now-lastFullPublish<250)return;
  lastFullPublish=now;
  Object.assign(stage.dataset, {
    qaDraws:String(draws), qaDistinct:String(distinct), qaCoalesced:String(coalesced),
    qaDuplicateDraws:String(duplicateDraws), qaMaxFrameGap:String(maxGap),
    qaGapsOver100:String(over100), qaGapsOver250:String(over250),
    qaLegacyMaxFrameGap:String(legacyMaxGap), qaLegacyGapsOver250:String(legacyOver250),
    qaProbeTotalMs:String(totalProbeMs), qaProbeMaxMs:String(maxProbeMs),
    qaFingerprintTotalMs:String(totalFingerprintMs), qaFingerprintMaxMs:String(maxFingerprintMs),
    qaOriginalDrawMaxMs:String(maxOriginalDrawMs), qaMotionDistinct:String(motionDistinct),
    qaMotionSamples:JSON.stringify(motionSamples), qaWorstGaps:JSON.stringify(worst),
    qaLastSourceTimestampUs:latest ? String(latest.timestamp) : '',
    qaCanvasEpochs:String(epoch), qaMeasuredMs:String(Math.min(clock(),end)-start)
  });
}
function gap(now, legacy, frame, tail=false) {
  const elapsed = now-lastPresented, oldElapsed = legacy-lastLegacy;
  maxGap=Math.max(maxGap,elapsed); legacyMaxGap=Math.max(legacyMaxGap,oldElapsed);
  if(elapsed>100)over100++; if(elapsed>250)over250++; if(oldElapsed>250)legacyOver250++;
  worst.push({gapMs:elapsed, fromMs:lastPresented-start, toMs:now-start,
              previousFrame:lastPresentedId, nextFrame:frame, tail});
  worst.sort((a,b)=>b.gapMs-a.gapMs); if(worst.length>10)worst.length=10;
}
function unwatch() {
  if(context) {
    const same=(a,b)=>Cu.unwaiveXrays(a)===Cu.unwaiveXrays(b);
    if(same(context.drawImage,wrapper)) {context.drawImage=original;restoreOK=restoreOK&&same(context.drawImage,original);}
    else restoreOK=false;
  }
  if (watched) delete watched.dataset.qaPresentedObserving;
  context=original=wrapper=null;
}
function finish(error='') {
  if(!active)return;
  active=false;
  if(animation)win.cancelAnimationFrame(animation);
  gap(Math.min(clock(),end),Math.min(win.performance.now(),legacyEnd),null,true);
  stage.dataset.qaCounterError=error;
  stage.dataset.qaMotionVerified=String(motionSamples.length>=2 && motionDistinct>0);
  stage.dataset.qaCounterComplete=String(!error && clock()>=end);
  unwatch(); stage.dataset.qaCounterRestored=String(restoreOK); delete stage.dataset.qaDrawing; publish(true);
}
function fail(message) { finish(message); throw new Error(message); }
function watch(canvas) {
  if(canvas===watched)return;
  if(canvas.dataset.qaObserving==='1')
    fail('Legacy fingerprint observer is already installed; use a fresh QA canvas for A/B');
  if(canvas.dataset.qaPresentedObserving)
    fail('A presented-frame observer is already installed');
  unwatch(); watched=canvas; context=canvas.getContext('2d');
  if(!context)fail('Production canvas context unavailable');
  original=context.drawImage; epoch++; lastSource=null; latest=null; consumed=serial;
  const ownContext=context, ownOriginal=original, ownEpoch=epoch;
  wrapper=Cu.exportFunction(function(...params) {
    if(!active || watched!==canvas)return Reflect.apply(ownOriginal,ownContext,params);
    const entered=clock();
    if(entered>=end) {finish();return Reflect.apply(ownOriginal,ownContext,params);}
    const source=params[0];
    if(!(source instanceof win.VideoFrame))fail('drawImage source is not a VideoFrame');
    const timestamp=source.timestamp;
    if(!Number.isSafeInteger(timestamp) || timestamp<0 || source.codedWidth<=0 || source.codedHeight<=0)
      fail('Invalid or closed VideoFrame metadata');
    if(lastSource!==null && timestamp<lastSource){if(!allowMissing)fail('VideoFrame timestamp regressed');lastSource=null;epoch++;}
    const beforeDraw=clock();
    let result;
    try {result=Reflect.apply(ownOriginal,ownContext,params);}
    catch(error) {finish('Production drawImage failed');throw error;}
    const afterDraw=clock(); maxOriginalDrawMs=Math.max(maxOriginalDrawMs,afterDraw-beforeDraw);
    draws++;
    if(timestamp!==lastSource) {
      serial++; distinct++; lastSource=timestamp;
      latest={timestamp, epoch:ownEpoch, drawMs:afterDraw-start, width:canvas.width, height:canvas.height};
    } else duplicateDraws++;
    cost((beforeDraw-entered)+(clock()-afterDraw));
    return result;
  },win);
  context.drawImage=wrapper;
  if(Cu.unwaiveXrays(context.drawImage)!==Cu.unwaiveXrays(wrapper))fail('Hook readback mismatch');
  canvas.dataset.qaPresentedObserving=token;
}
function fingerprint(canvas, frame) {
  const began=clock(); lastSampleStart=began;
  tileContext.drawImage(canvas,0,0,32,18);
  const pixels=tileContext.getImageData(0,0,32,18).data;
  let hash=0;
  for(let i=0;i<pixels.length;i+=4)
    hash=(Math.imul(hash,31)+((pixels[i]>>4)<<8)+((pixels[i+1]>>4)<<4)+(pixels[i+2]>>4))>>>0;
  const elapsed=clock()-began;
  totalFingerprintMs+=elapsed; maxFingerprintMs=Math.max(maxFingerprintMs,elapsed);
  if(previousMotion && previousMotion.epoch===frame.epoch && previousMotion.hash!==hash)motionDistinct++;
  previousMotion={epoch:frame.epoch,hash};
  motionSamples.push({atMs:clock()-start,frameTimestampUs:frame.timestamp,epoch:frame.epoch,
                      hash,width:canvas.width,height:canvas.height,costMs:elapsed});
}
function scan() {
  animation=0;
  if(!active)return;
  const began=clock();
  if(began>=end)return finish();
  if(stage.dataset.qaDrawing!==token)return finish('Measurement replaced');
  if(!stage.isConnected && allowMissing){
    const next=win.document.querySelector('.air-track-stage');
    if(!next){animation=win.requestAnimationFrame(scan);return;}
    unwatch();
    for(const [key,value] of Object.entries(stage.dataset))if(key.startsWith('qa'))next.dataset[key]=value;
    stage=next;
  }
  if(!stage.isConnected || win.document.hidden)return finish('Video stage disconnected or document hidden');
  if(began>=end)return finish();
  const picture=stage.querySelector('canvas');
  if(!picture){if(!allowMissing)return finish('No production video canvas');animation=win.requestAnimationFrame(scan);return;}
  watch(picture);
  const now=clock(), legacy=win.performance.now();
  if(now>=end)return finish();
  if(latest && serial!==consumed) {
    // At most the latest newly decoded frame can be credited in one RAF.
    const frame={epoch:latest.epoch,timestampUs:latest.timestamp,drawAtMs:latest.drawMs};
    gap(now,legacy,frame); frames++; if(latest.height>=360)detailFrames++;
    coalesced+=Math.max(0,serial-consumed-1);
    consumed=serial; lastPresented=now; lastLegacy=legacy; lastPresentedId=frame;
    // Never read pixels in drawImage. This independent motion audit is <=1Hz.
    if(now-lastSampleStart>=1000)fingerprint(picture,latest);
    publish();
  }
  cost(clock()-began);
  if(clock()>=end)return finish();
  animation=win.requestAnimationFrame(scan);
}
const first=stage.querySelector('canvas');
if(!first && !allowMissing)fail('No production video canvas');
if(first)watch(first); publish();
animation=win.requestAnimationFrame(scan);
return true;
"""


def require(value, message):
    if not value:
        raise RuntimeError(message)


def dependencies():
    quality = runpy.run_path(str(HERE / "external-air-quality.py"))
    return quality, quality["av"], quality["guest"]


def verify_install(runtime=False):
    root = Path("/opt/altnet-browser")
    require((root / "BUILD-SHA256").read_text(encoding="utf-8").strip() == DIGEST,
            "Unexpected installed build")
    verified = {}
    expected_files = dict(CRITICAL)
    if runtime:
        require(os.environ.get("ALTNET_STARTUP_OVERLAY") == "1", "Private diagnostic namespace absent")
        expected_files.update({'Browser/altnet-linux/air_tracks.py': 'd38116b9d3a14d92cb59627c2778e98e375de6f72aa13bb5804918cf269e5694', 'Browser/altnet-linux/contact_air.py': 'd7c4f71c8d9fae632cafda1ea882871d7f606dfbb083580662d1e49481b9bd36', 'Browser/altnet-linux/air_audio_trace.py': '42f91e9204e213941e2f295b26a0c20f768a51c4a5be78c80fc626055d334734'})
    for name, expected in expected_files.items():
        path = root / name
        require(path.is_file() and not path.is_symlink(), "Missing installed module")
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        require(actual == expected, "Installed module differs from pinned release")
        verified[name] = actual
    return {"archiveSha256": DIGEST, "sourceCommit": SOURCE, "criticalFiles": verified,
        "diagnosticOverlay": runtime, "originalCriticalFiles": CRITICAL}


def install(cfg):
    require(os.environ.get("GITHUB_ACTIONS") == "true" and
            os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted", "Fresh runner required")
    require(not Path("/opt/altnet-browser").exists(), "Refusing an existing installation")
    require(cfg.get("digest") == DIGEST and cfg.get("baseDigest", DIGEST) == DIGEST,
            "Release digest is not the accepted build")
    url = urlparse(cfg["asset"])
    require(url.scheme == "https" and url.hostname == "release-assets.githubusercontent.com" and
            not url.username and not url.password, "Unexpected release source")
    with tempfile.TemporaryDirectory(prefix="air-duplex-install-") as temp:
        archive = Path(temp) / "release.tar.gz"
        digest = hashlib.sha256()
        with urlopen(cfg["asset"], timeout=90) as response, archive.open("xb") as output:
            require(urlparse(response.url).hostname == "release-assets.githubusercontent.com",
                    "Unexpected download redirect")
            size = 0
            while block := response.read(1 << 20):
                size += len(block)
                require(size <= 512 * 1024 * 1024, "Release exceeds expected archive bound")
                digest.update(block)
                output.write(block)
        require(digest.hexdigest() == DIGEST, "Release integrity failure")
        subprocess.run(["sudo", "-n", "sh", str(HERE.parent / "scripts/install-ubuntu-browser.sh"),
                        str(archive), DIGEST], check=True)
    proof = verify_install()
    for unit in ("tor@default", "yggdrasil", "altnet-fast-ingress", "altnet-entry-control.socket"):
        require(subprocess.check_output(["systemctl", "is-active", unit], text=True).strip() == "active",
                "A required transport service is inactive")
    print(json.dumps({"installed": proof}), flush=True)


def instrument_identity(source):
    """Только копия QA-драйвера: продукт и Browser/omni.ja не меняются."""
    require("_duplex_qa" not in source, "Driver already instrumented")
    hook = '    def handle(self, op, data):\n'
    require(source.count(hook) == 1, "Identity command hook changed")
    source = source.replace(hook, hook +
        '        if op.startswith("duplex_"):\n'
        '            if not hasattr(self, "_duplex_qa"):\n'
        '                self._duplex_qa = runpy.run_path(str(Path(__file__).with_name("external-air-duplex.py")))\n'
        '            return self._duplex_qa["panel_command"](self, op, data, tap)\n')
    probe = '                    av_probe = probe(args.name,root,stack,ui,media)'
    require(source.count(probe) == 1, "PCM probe hook changed")
    source = source.replace(probe,
        '                    probe = runpy.run_path(str(Path(__file__).with_name("external-air-duplex.py")))["extend_probe"](probe)\n' + probe)
    if TRACE_DIAGNOSTICS:
        marker = '    os.environ["ALTNET_AIR_DIAGNOSTICS"] = str(diag)'
        require(source.count(marker) == 1, "Private diagnostics hook changed")
        source = source.replace(marker, marker + '\n    os.environ["ALTNET_AIR_TRACE"] = "1"\n    os.environ["ALTNET_AIR_CAMERA_TRACE"] = "1"\n    os.environ["ALTNET_AIR_STARTUP_TRACE"] = "1"')
    owner = '        return Panel(profile.enter_context(native["session"](root,executable=args.browser,headless=False,require_tor_status=False)))'
    require(source.count(owner) == 1, "Network observer profile owner changed")
    source = source.replace(owner, owner.replace('return Panel(', 'panel = Panel(') +
        '\n        panel._qa_profile_stack = profile\n        return panel')
    return source


def panel_command(panel, op, data, trusted_tap=None):
    if op in ("duplex_network_start", "duplex_network_finish"):
        if not hasattr(panel, "_owned_network_api"):
            panel._owned_network_api = runpy.run_path(str(HERE / "air-owned-network-adapter.py"))
        return panel._owned_network_api["command"](panel, op)
    if op == "duplex_startup_state":
        return panel.b.panel(runpy.run_path(str(HERE / "external-air-startup.py"))["STARTUP_DOM"])
    if op == "duplex_trace":
        require(TRACE_DIAGNOSTICS and data.get("tag") in (*PHASES, "final"), "Unknown trace checkpoint")
        diag = Path(os.environ["ALTNET_AIR_DIAGNOSTICS"])
        target = diag.parent / ("audio-trace-" + data["tag"])
        collector = runpy.run_path(str(HERE / "air-camera-startup-collect.py"))
        result = collector["collect"](diag, target)
        # This private path is consumed only by the local runner, never persisted.
        return {"summary": result, "privateDirectory": str(target)}
    if op == "duplex_consent_probe":
        # Выполняется до включения камер, вне настоящего события нажатия.
        # Ошибка нативной команды сама по себе не доказывает проверку жеста:
        # ожидается отклонение Promise защищённым мостом Gecko.
        return panel.b.panel("""const room=(await win.altNetVoice.air('airPoll','{}')).room;
          let gestureRejected=false;
          try {await win.altNetVoice.air('airTrackOpen',JSON.stringify({room,source:'camera',
            format:'720p30',native:true,resume:true,negotiate:true,asyncOpen:true,
            spatial:true,reserveFeedback:true,encoders:['720p30']}));}
          catch {gestureRejected=true;}
          const before=await win.altNetVoice.air('airTrackPoll',JSON.stringify({room,formats:[]}));
          const inactive=!before.airError && !before.local && !before.pending && !before.reconnecting;
          if(!gestureRejected || !inactive)
            await win.altNetVoice.air('airTrackStop',JSON.stringify({room,cancelPending:true}));
          return {gestureRejected,nativeInactive:inactive};""")
    if op == "duplex_counter_start":
        return panel.b.panel(PRESENTED_COUNTER, data["seconds"], bool(data.get("allowMissing")))
    if op == "duplex_camera_cancel_recovery":
        # Re-read immediately before the existing trusted physical click. Never
        # substitute a broad native stop if the UI owner/state has changed.
        state = panel.b.panel("""const buttons=[...win.document.querySelectorAll('button')];
          const count=t=>buttons.filter(b=>b.textContent.trim()===t).length;
          return {stages:win.document.querySelectorAll('.air-track-stage').length,
            cancel:count('Отменить восстановление HD-камеры'),
            stop:count('Выключить HD-камеру'),screen:count('Остановить показ экрана')};""")
        require(state == {"stages": 1, "cancel": 1, "stop": 0, "screen": 0}
                and callable(trusted_tap), "Recovery control owner changed")
        trusted_tap(panel.b, "button", "Отменить восстановление HD-камеры")
        return True
    if op == "duplex_camera_state":
        state = panel.b.panel("""const stage=win.document.querySelector('.air-track-stage');
          const buttons=[...win.document.querySelectorAll('button')];
          const named=t=>buttons.filter(b=>b.textContent.trim()===t);
          return {stagePresent:!!stage, hasLocalLevel:!!stage?.hasAttribute('data-air-level'),
            startButtons:named('HD-камера').length, stopButtons:named('Выключить HD-камеру').length,
            cancelRecoveryButtons:named('Отменить восстановление HD-камеры').length,
            screenStopButtons:named('Остановить показ экрана').length};""")
        # Подтверждение относится только к захвату текущего частного Pulse-сеанса.
        tag = b"PULSE_SERVER=" + os.environ["PULSE_SERVER"].encode()
        captures, inspected = 0, True
        for process in Path("/proc").glob("[0-9]*"):
            try:
                argv = (process / "cmdline").read_bytes().split(b"\0")
                if b"/opt/altnet-browser/Browser/altnet-linux/air_capture.py" not in argv:
                    continue
                if tag in (process / "environ").read_bytes().split(b"\0"):
                    captures += 1
            except FileNotFoundError:
                continue
            except PermissionError:
                inspected = False
        state.update(nativeCaptureWorkers=captures, nativeInspectionComplete=inspected)
        state["inactiveVerified"] = bool(inspected and captures == 0 and state["stagePresent"] and
            not state["hasLocalLevel"] and state["startButtons"] == 1 and
            state["stopButtons"] == 0 and state["cancelRecoveryButtons"] == 0 and state["screenStopButtons"] == 0)
        if data.get("verifyNative"):
            # Cleanup only, after the explicit UI stop/cancel. An empty formats
            # list would itself revoke consent and hide a failed handler.
            native = panel.b.panel("""try {
              const call=await win.altNetVoice.air('airPoll','{}');
              if (!call.room || call.airError) return {nativeReadbackComplete:false};
              const s=await win.altNetVoice.air('airTrackPoll',JSON.stringify({room:call.room,
                formats:['720p30'],spatial:true,reserveFeedback:true}));
              if (!s || s.airError || !Object.hasOwn(s,'controlId') ||
                  !Object.hasOwn(s,'local') || typeof s.pending!=='boolean' ||
                  !Object.hasOwn(s,'reconnecting')) return {nativeReadbackComplete:false};
              return {nativeReadbackComplete:true,nativeControlPresent:!!s.controlId,
                nativeLocalActive:!!s.local,nativePending:s.pending,nativeReconnecting:!!s.reconnecting};
            } catch {return {nativeReadbackComplete:false};}""")
            state.update(native)
            state["inactiveVerified"] = bool(state["inactiveVerified"] and
                native.get("nativeReadbackComplete") is True and
                all(native.get(k) is False for k in ("nativeControlPresent", "nativeLocalActive",
                                                     "nativePending", "nativeReconnecting")))
        return state
    if op == "duplex_view":
        # Без чтения пикселей на каждом опросе; независимый аудит движения <=1 Гц.
        return panel.b.panel("""const s=win.document.querySelector('.air-track-stage'), c=s?.querySelector('canvas');
          const d=s?.dataset??{}, n=k=>Number(d[k]??0);
          return {width:c?.width??0,height:c?.height??0,level:d.airLevel===undefined?null:Number(d.airLevel),
            frames:n('qaFrames'),draws:n('qaDraws'),distinct:n('qaDistinct'),coalesced:n('qaCoalesced'),
            maxFrameGapMs:n('qaMaxFrameGap'),gapsOver100ms:n('qaGapsOver100'),gapsOver250ms:n('qaGapsOver250'),
            complete:d.qaCounterComplete==='true',error:!!d.qaCounterError,restored:d.qaCounterRestored==='true',
            motionVerified:d.qaMotionVerified==='true',motionDistinct:n('qaMotionDistinct'),
            counter:d.qaCounterVersion??'',clock:d.qaClock??'',clockResolutionMs:n('qaClockResolution'),
            probeTotalMs:n('qaProbeTotalMs'),probeMaxMs:n('qaProbeMaxMs'),
            fingerprintTotalMs:n('qaFingerprintTotalMs'),originalDrawMaxMs:n('qaOriginalDrawMaxMs'),
            motionSamples:JSON.parse(d.qaMotionSamples??'[]'),worstFrameGaps:JSON.parse(d.qaWorstGaps??'[]')};""")
    raise ValueError("Unknown duplex QA command")


def extend_probe(base):
    """Срезы непрерывной записи задаются до анализа, включая переходы и обрыв."""
    class DuplexProbe(base):
        def do(self, op, cmd):
            if op == "av_duplex_pcm_files":
                require(not self.processes, "PCM writers must be stopped before export")
                return {"files": {"output": str(self.output), "microphone": str(self.input_monitor)},
                        "marks": getattr(self, "duplex_marks", {})}
            if op == "av_duplex_mark":
                name = cmd["name"]
                require(name in {"all-start", "all-end", "outage-start", "outage-end", "restore", "recovery-tail-start", "recovery-tail-end"} |
                        {p + suffix for p in PHASES for suffix in ("-start", "-end")}, "Unknown PCM mark")
                if not hasattr(self, "duplex_marks"):
                    self.duplex_marks = {}
                require(name not in self.duplex_marks, "PCM mark already exists")
                self.duplex_marks[name] = {"output": self.output.stat().st_size // 2 * 2,
                    "microphone": self.input_monitor.stat().st_size // 2 * 2,
                    "mono": time.monotonic(), "epoch": time.time()}
                return {k: v for k, v in self.duplex_marks[name].items() if k in ("mono", "epoch")}
            if op == "av_duplex_speech":
                start, end = (self.duplex_marks[cmd[k]] for k in ("start", "end"))
                scope = base.do.__globals__
                result = {}
                for name, path, words in (("output", self.output, self.reference),
                                          ("microphone", self.input_monitor, self.local_reference)):
                    count = (end[name] - start[name]) // 2
                    require(count > 0 and count <= 16000 * 600, "Invalid bounded PCM window")
                    raw = scope["np"].memmap(path, dtype="<i2", mode="r", offset=start[name], shape=(count,))
                    result[name] = scope["speech_train"](raw, words, True)
                    result[name]["pcmBytes"] = count * 2
                    result[name]["pcmOffset"] = start[name]
                    result[name]["pcmSha256"] = hashlib.sha256(raw.tobytes()).hexdigest()
                    if cmd.get("energy"):
                        # Только RMS-события: PCM не покидает частную папку стенда.
                        blocks = raw[:count // 320 * 320].astype(float).reshape(-1, 320)
                        rms = scope["np"].sqrt(scope["np"].mean(blocks * blocks, axis=1))
                        result[name]["voiced20ms"] = [int(i) for i in scope["np"].flatnonzero(rms > 250)]
                    del raw
                result.update(startEpoch=start["epoch"], endEpoch=end["epoch"],
                              observedSeconds=end["mono"] - start["mono"])
                return result
            return super().do(op, cmd)
    return DuplexProbe


def identity(ui):
    # Значения сравниваются только в памяти, не попадают в публичный отчёт.
    return ui("air_room"), ui("browser_pid"), tuple(ui("air_workers"))


def prepare(ui):
    quality, _, guest = dependencies()
    quality["prepare"](ui, "camera")
    consent = ui("duplex_consent_probe")
    require(consent == {"gestureRejected": True, "nativeInactive": True},
            "Native camera consent boundary did not hold")
    require(ui("hd_limit", send=False, format=FORMAT) == FORMAT, "Receive preset did not apply")
    require(ui("av_enable_resume") is True, "Automatic media recovery did not enable")
    ui("av_begin", preset="off", speechOnly=True)
    ui("av_listen")
    return consent


def begin_camera(ui, report):
    _, _, guest = dependencies()
    began=time.monotonic()
    startup = runpy.run_path(str(HERE / "external-air-startup.py"))
    try:
        report["startup"] = startup["start"](ui)
    except startup["StartupFailure"] as exc:
        report["startup"] = exc.report
        raise
    guest["wait"](lambda: ui("duplex_view"), lambda s: s["width"] > 0 and s["height"] > 0,
                  "decoded remote camera", max(1, 200-(time.monotonic()-began)))
    report["startup"]["remoteDecodedSeconds"]=round(time.monotonic()-began,6)
    report["startup"]["sharedStartupLimitSeconds"]=200


def speech_verdict(speech, minimum_seconds=20):
    errors = []
    for name in ("output", "microphone"):
        side = speech.get(name, {})
        seconds = side.get("seconds", 0)
        if seconds < minimum_seconds: errors.append(name + ":duration")
        if side.get("phrases", 0) < max(3, int(seconds // 4) - 1): errors.append(name + ":count")
        if side.get("interiorPhrases", 0) < 3 or side.get("completeInterior", -1) != side.get("interiorPhrases"):
            errors.append(name + ":partial-word")
        if side.get("threePartMatches", 0) < side.get("phrases", 0) - 1: errors.append(name + ":parts")
        if side.get("sequenceBreaks", -1) != 0: errors.append(name + ":order")
        stamps = side.get("phraseSeconds", [])
        if len(stamps) < 3 or any(not 3.9 <= b - a <= 4.1 for a, b in zip(stamps, stamps[1:])):
            errors.append(name + ":cadence")
        if max(side.get("unmatchedStartSeconds", 99), side.get("unmatchedEndSeconds", 99)) > 4.3:
            errors.append(name + ":edge")
    return {"passed": not errors, "failures": errors}


def safe_changes(ui):
    # Только известные числовые уровни/причины; произвольные имена файлов исключены.
    import re
    return [v for v in ui("hd_changes") if isinstance(v, str) and
            re.fullmatch(r"trackQ\.[0-9]\.(?:device|queue|delivery|recover|network|start|probe|credit|voice)", v)]


def stage_deltas(before, after):
    # Не подставляем нули вместо отсутствующего/сброшенного счётчика. Не переносим
    # произвольные ключи или строки из IPC; значения должны быть точными JSON-целыми.
    return {key: after[key] - before[key] for key in STAGE_COUNTERS
            if type(before.get(key)) is int and type(after.get(key)) is int
            and 0 <= before[key] <= after[key] <= 2**53 - 1}


def await_counter_finish(ui, timeout=2):
    # Python deadline может опередить ближайшую RAF. Конец JS-окна не продлевается.
    began = time.monotonic()
    while True:
        view = ui("duplex_view")
        if view["complete"] or view["error"] or time.monotonic() - began >= timeout:
            return view, time.monotonic() - began
        time.sleep(.025)


def capture_window(ui, seconds, *, allow_missing=False, interrupt=None, tail_marks=False):
    before = ui("hd_stages")
    epoch_before = time.time()
    require(ui("duplex_counter_start", seconds=seconds, allowMissing=allow_missing), "Frame counter did not arm")
    epoch_after = time.time()
    began = time.monotonic()
    samples = []
    disruption = interrupt() if interrupt is not None else None
    tail_started = False
    next_sample = began + 1
    while time.monotonic() < began + seconds:
        time.sleep(max(0, min(began + seconds, next_sample) - time.monotonic()))
        if tail_marks and not tail_started and time.monotonic() >= began + seconds - 30:
            ui("av_duplex_mark", name="recovery-tail-start")
            tail_started = True
        state = ui("duplex_view")
        samples.append({"seconds": time.monotonic() - began, "epoch": time.time(),
                        "frames": state["frames"], "width": state["width"],
                        "height": state["height"], "level": state["level"]})
        next_sample = time.monotonic() + 1
    if tail_marks:
        require(tail_started, "Recovery window did not leave an observable steady tail")
        ui("av_duplex_mark", name="recovery-tail-end")
    view, finish_wait = await_counter_finish(ui)
    after = ui("hd_stages")
    stages = stage_deltas(before, after)
    complete = view["complete"] and not view["error"] and view["restored"]
    return {"seconds": seconds, "counterStartEpoch": (epoch_before + epoch_after) / 2,
            "counterStartUncertaintySeconds": (epoch_after - epoch_before) / 2,
            "video": view, "samples": samples, "visibleFps": view["frames"] / seconds,
            "stageCounts": stages, "qualityChanges": safe_changes(ui), "observationComplete": complete,
            "disruption": disruption, "counterFinishWaitSeconds": finish_wait}


def phase_sample(ui, phase, original):
    ui("av_duplex_mark", name=phase + "-start")
    row = capture_window(ui, PHASES[phase], allow_missing=True)
    ui("av_duplex_mark", name=phase + "-end")
    current = identity(ui)
    row["sameSession"] = current[:2] == original[:2]
    row["sameInternalWorkers"] = current[2:] == original[2:]
    row["speech"] = ui("av_duplex_speech", start=phase + "-start", end=phase + "-end")
    row["speechVerdict"] = speech_verdict(row["speech"], PHASES[phase] - 2)
    return row



def outage_sample(ui, original, *, cut=False):
    ui("av_duplex_mark", name="outage-start")
    def interrupt():
        disconnected = runpy.run_path(str(HERE / "external-air-outage.py"))["disconnected"]
        with disconnected() as evidence:
            time.sleep(OUTAGE_SECONDS)
            result = evidence()
        require(result["seconds"] >= OUTAGE_SECONDS and all(result["droppedPackets"].get(k, 0) > 0
                for k in ("input", "output")), "Full outage was not demonstrated")
        result["restoration"] = evidence.restoration
        ui("av_duplex_mark", name="restore")
        result["framesAtRestore"] = ui("duplex_view")["frames"]
        return result
    row = capture_window(ui, RECOVERY_WINDOW, allow_missing=True,
                         interrupt=interrupt if cut else None, tail_marks=True)
    ui("av_duplex_mark", name="outage-end")
    current = identity(ui)
    row["sameSession"] = current[:2] == original[:2]
    row["sameInternalWorkers"] = current[2:] == original[2:]
    row["speech"] = ui("av_duplex_speech", start="outage-start", end="outage-end", energy=True)
    row["tailSpeech"] = ui("av_duplex_speech", start="recovery-tail-start", end="recovery-tail-end")
    row["tailSpeechVerdict"] = speech_verdict(row["tailSpeech"], 20)
    if cut:
        row["afterRestoreSpeech"] = ui("av_duplex_speech", start="restore", end="outage-end", energy=True)
        restoration = row["disruption"]["restoration"]
        base = row["disruption"]["framesAtRestore"]
        frames = [v for v in row["samples"] if v["frames"] >= base + 3]
        row["threeFramesAfterRestoreSeconds"] = frames[0]["epoch"] - restoration["epoch"] if frames else None
        voiced = row["afterRestoreSpeech"]["output"].get("voiced20ms", [])
        row["firstVoicedMonitorAfterRestoreSeconds"] = voiced[0] * .02 if voiced else None
        row["voiceTimingNote"] = "monitor RMS >250; continuous PCM, not a new recording or proof of speech latency"
    tail = [v for v in row["samples"] if v["seconds"] >= RECOVERY_WINDOW - 30]
    tail_fps = ((tail[-1]["frames"] - tail[0]["frames"]) / (tail[-1]["seconds"] - tail[0]["seconds"])) if len(tail) >= 10 else 0
    application_passed = row["sameSession"] and row["tailSpeechVerdict"]["passed"] and tail_fps >= 10
    row["recoveryVerdict"] = {"passed": application_passed and row["observationComplete"],
        "measurementValid": row["observationComplete"], "tailFps": tail_fps,
        "applicationOutcome": ("passed" if application_passed else "failed") if row["observationComplete"] else "unconfirmed",
        "newInvitationOrRestart": False, "returnTimeLimitNotAssumed": True}
    return row


def verdict(report):
    failures = []
    if report.get("consentPreflight") != {"gestureRejected": True, "nativeInactive": True}:
        failures.append("consent:unverified")
    rows = report.get("phases", {})
    for phase in PHASES:
        row = rows.get(phase, {})
        if not row.get("observationComplete"): failures.append(phase + ":observer")
        if not row.get("sameSession"): failures.append(phase + ":session")
        if not row.get("speechVerdict", {}).get("passed"): failures.append(phase + ":speech")
        view = row.get("video", {})
        if not view.get("motionVerified"): failures.append(phase + ":motion")
        if view.get("clock") != "ChromeUtils.now-v1" or not 0 < view.get("clockResolutionMs", 99) < 1:
            failures.append(phase + ":clock")
        if phase != "limited" and (row.get("visibleFps", 0) < 10 or view.get("maxFrameGapMs", math.inf) > 250):
            failures.append(phase + ":smoothness")
        if phase == "limited" and row.get("visibleFps", 0) <= 0: failures.append(phase + ":no-video")
        if any(row.get("stageCounts", {}).get(k, 0) <= 0 for k in ("sent", "acked", "received", "panel")):
            failures.append(phase + ":transport")
    def steady_height(phase):
        values = [v["height"] for v in rows.get(phase, {}).get("samples", [])]
        return statistics.median(values[len(values)//2:]) if values else 0
    free, limited, restored = (steady_height(p) for p in PHASES)
    if not 0 < limited < free: failures.append("adaptation:no-reduction")
    if restored < free or not restored: failures.append("adaptation:not-restored")
    if not report.get("continuousVerdict", {}).get("passed"): failures.append("continuous:speech")
    return {"passed": not failures, "failures": failures,
            "steadyHeights": dict(zip(PHASES, (free, limited, restored))),
            "minimumFpsIsAcceptanceFloorNotEncoderCap": True}


def cross_sequence(received, transmitted):
    a, b = received.get("phraseSequence", []), transmitted.get("phraseSequence", [])
    # Начало окон разных концов может попасть между фразами. Разрешены только края.
    best = 0
    for shift in range(-2, 3):
        aa, bb = a[max(0, shift):], b[max(0, -shift):]
        size = min(len(aa), len(bb))
        if size and aa[:size] == bb[:size]: best = max(best, size)
    return {"passed": len(a) >= 3 and len(b) >= 3 and best >= min(len(a), len(b)) - 1 and
            abs(len(a) - len(b)) <= 2, "matched": best,
            "received": len(a), "microphone": len(b), "boundaryTolerancePhrases": 2}


def endpoint_completed(report):
    return (report.get("passed") is True and report.get("completed") is True and
            report.get("mediaCleanup", {}).get("passed") is True and
            report.get("cameraFixtureCleanup", True) is not False)


def compare_endpoints(host, runner):
    checks = {}
    for phase in (*PHASES, "continuous"):
        h = host.get("continuous", {}) if phase == "continuous" else host.get("phases", {}).get(phase, {}).get("speech", {})
        r = runner.get("continuous", {}) if phase == "continuous" else runner.get("phases", {}).get(phase, {}).get("speech", {})
        checks[phase] = {"node1ToRunner": cross_sequence(r.get("output", {}), h.get("microphone", {})),
                         "runnerToNode1": cross_sequence(h.get("output", {}), r.get("microphone", {}))}
    return {"passed": endpoint_completed(host) and endpoint_completed(runner) and
            runner.get("cameraFixtureCleanup") is True and
            host.get("sweepVerdict", {}).get("passed") is True and
            runner.get("sweepVerdict", {}).get("passed") is True and
            all(c["passed"] for row in checks.values() for c in row.values()) and
            host.get("outage", {}).get("recoveryVerdict", {}).get("passed") is True and
            runner.get("outage", {}).get("recoveryVerdict", {}).get("passed") is True,
            "directions": checks, "outageAcceptanceSeparate": True}


def new_report(role):
    return {"schema": "altnet-wan-duplex-v1", "role": role, "sourceCommit": SOURCE,
            "audioTraceEnabled": TRACE_DIAGNOSTICS,
            "uninstrumentedReleaseAcceptance": False, "productAccepted": False,
            "diagnosticCompleted": False, "outageExecuted": False, "cameraTimelineEnabled": True,
            "archiveSha256": DIGEST, "requestedFormat": FORMAT, "phaseSeconds": PHASES,
            "limitKbitPerDirection": [LIMIT_KBIT, LIMIT_KBIT], "phases": {}, "completed": False,
            "criteria": {"steadyMinimumFps": 10, "steadyMaxFrameGapMs": 250,
                         "phrasePeriodSeconds": 4, "phrasePeriodToleranceSeconds": .1}}


def persist(report):
    path = Path(os.environ.get("ALTNET_QA_RESULT", "duplex-results.json"))
    temporary = path.with_name(path.name + ".writing")
    temporary.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def shutdown_media(ui, report):
    try:
        report["startupFinalState"] = runpy.run_path(str(HERE / "external-air-startup.py"))["checked_state"](ui("duplex_startup_state"))
    except Exception as exc:
        report["startupFinalState"] = {"observationFailure": type(exc).__name__}
    errors = []
    state = None
    try:
        state = ui("duplex_camera_state")
        if not state["inactiveVerified"]:
            ordinary = state["stopButtons"] == 1 and state.get("cancelRecoveryButtons", 0) == 0
            recovering = state["stopButtons"] == 0 and state.get("cancelRecoveryButtons", 0) == 1
            require(ordinary or recovering, "Camera state cannot be safely stopped")
            if recovering:
                ui("duplex_camera_cancel_recovery")
            else:
                ui("hd_camera", start=False)
        deadline = time.monotonic() + 3
        while True:
            state = ui("duplex_camera_state", verifyNative=True)
            if state["inactiveVerified"] and state.get("nativeReadbackComplete") is True and all(
                    state.get(k) is False for k in ("nativeControlPresent", "nativeLocalActive",
                                                   "nativePending", "nativeReconnecting")):
                break
            require(time.monotonic() < deadline, "Camera remained active after stop")
            time.sleep(.1)
    except Exception:
        errors.append("hd_camera")
    try:
        ui("av_stop")
    except Exception:
        errors.append("av_stop")
    report["mediaCleanup"] = {"passed": not errors, "failedCommands": errors,
                              "cameraState": state}
    report["passed"] = (report.get("completed") is True and not errors and
        report.get("sweepVerdict", {}).get("passed") is True and
        report.get("outage", {}).get("recoveryVerdict", {}).get("passed") is True)


class ObservedBandwidth:
    def __init__(self, manager, report):
        self.manager = manager
        self.timeline = report.setdefault("bandwidthTimeline", {
            "schema": "altnet-bandwidth-context-clock-v1", "events": [], "dropped": 0,
            "maximumEvents": 8, "tcImplementationUnchanged": True})

    def mark(self, stage, outcome=0, body_raised=False):
        events = self.timeline["events"]
        if len(events) >= 8:
            self.timeline["dropped"] += 1
            return
        began = time.monotonic_ns()
        epoch = time.time_ns()
        sampled = time.monotonic_ns()
        row = [stage, began, epoch, sampled, outcome, int(body_raised), 0]
        events.append(row)
        row[6] = time.monotonic_ns()-began

    def __enter__(self):
        self.mark(1)
        returned = False
        try:
            value = self.manager.__enter__()
            returned = True
            return value
        finally:
            self.mark(2, 1 if returned else -1)

    def __exit__(self, kind, value, traceback):
        self.mark(3, body_raised=kind is not None)
        returned = False
        try:
            result = self.manager.__exit__(kind, value, traceback)
            returned = True
            return result
        finally:
            self.mark(4, 1 if returned else -1, kind is not None)


def diagnostic_complete(report):
    rows = report.get("audioTrace", [])
    final = [r for r in rows if r.get("tag") == "final" and "summary" in r]
    trace = final[0]["summary"] if len(final) == 1 else {}
    return (report.get("completed") is True and not report.get("failureType")
        and report.get("consentPreflight") == {"gestureRejected": True, "nativeInactive": True}
        and set(report.get("phases", {})) == set(PHASES)
        and all(row.get("observationComplete") is True for row in report["phases"].values())
        and isinstance(report.get("continuous"), dict) and bool(report["continuous"])
        and isinstance(report.get("sweepVerdict", {}).get("passed"), bool)
        and report.get("mediaCleanup", {}).get("passed") is True
        and report.get("cameraFixtureCleanup", True) is not False
        and report.get("startup", {}).get("outcome") == "encoder-ready"
        and trace.get("startupComplete") is True
        and len(rows) == 1 and all(trace.get(k) is True for k in
            ("complete", "cameraRolesComplete", "cameraCoverageComplete")))


def runner(ui, cfg):
    _, av, guest = dependencies()
    report = cfg["duplex_report"]
    exchange = lambda slot, value=None: guest["exchange"](cfg, slot, value)
    report["consentPreflight"] = prepare(ui)
    original = identity(ui)
    try:
        exchange("avReadyvideo", True)
        exchange("avGovideo")
        begin_camera(ui, report)
        exchange("avDonevideo", True)
        exchange("avAckvideo")
        network_checkpoint(ui, report, "start")
        ui("av_duplex_mark", name="all-start")
        with av["bandwidth_control"]() as limit:
            for phase in PHASES:
                with ObservedBandwidth(limit([LIMIT_KBIT] * 2), report) if phase == "limited" else nullcontext():
                    exchange("avReady" + phase, True)
                    exchange("avGo" + phase)
                    with av["voice_octets"]() as voice_bytes:
                        before, began = av["wire_counts"](), time.monotonic()
                        report["phases"][phase] = phase_sample(ui, phase, original)
                        elapsed = time.monotonic() - began
                        row = report["phases"][phase]
                        row["wireKbitPerSecond"] = [(a-b)*8/elapsed/1000 for a,b in zip(av["wire_counts"](), before)]
                        row["voiceWireKbitPerSecond"] = [n*8/elapsed/1000 for n in voice_bytes()]
                    persist(report)
                    exchange("avDone" + phase, True)
                    exchange("avAck" + phase)
        ui("av_duplex_mark", name="all-end")
        report["continuous"] = ui("av_duplex_speech", start="all-start", end="all-end")
        report["continuousVerdict"] = speech_verdict(report["continuous"], sum(PHASES.values()) - 2)
        report["sweepVerdict"] = verdict(report)
        report["completed"] = True
    finally:
        try:
            network_checkpoint(ui, report, "finish")
            trace_checkpoint(ui, report, "final", export=True)
        finally:
            shutdown_media(ui, report)
            export_runner_pcm(ui, report)
            report["diagnosticCompleted"] = diagnostic_complete(report)
            persist(report)
    require(report["diagnosticCompleted"], "Runner diagnostic evidence or media cleanup incomplete")
    exchange("avReceipt", True)
    report["peerDiagnosticCompleted"] = exchange("avAckfinished") is True
    exchange("avDonefinished", True)
    require(report["peerDiagnosticCompleted"], "Host diagnostic evidence incomplete")


def host(e, slot, wait, mark):
    report = new_report("node1")
    e.duplex_report = report
    ui = e.cmd
    try:
        wait(lambda: slot("avJoined"), bool, "external participant admitted", 570)
        wait(lambda: ui("airview"), lambda s: s["phase"] == "invited", "incoming call", 240)
        ui("airclick", selector='[data-air-action="accept"]')
        report["consentPreflight"] = prepare(ui)
        original = identity(ui)
        wait(lambda: slot("avReadyvideo"), bool, "external camera controls ready", 150)
        slot("avGovideo", True)
        begin_camera(ui, report)
        wait(lambda: slot("avDonevideo"), bool, "remote camera started", 200)
        slot("avAckvideo", True)
        network_checkpoint(ui, report, "start")
        ui("av_duplex_mark", name="all-start")
        for phase in PHASES:
            wait(lambda: slot("avReady" + phase), bool, "external phase ready", 180)
            slot("avGo" + phase, True)
            report["phases"][phase] = phase_sample(ui, phase, original)
            wait(lambda: slot("avDone" + phase), bool, "external phase complete", 180)
            slot("avAck" + phase, True)
            mark("Measured diagnostic phase " + phase)
        ui("av_duplex_mark", name="all-end")
        report["continuous"] = ui("av_duplex_speech", start="all-start", end="all-end")
        report["continuousVerdict"] = speech_verdict(report["continuous"], sum(PHASES.values()) - 2)
        report["sweepVerdict"] = verdict(report)
        report["completed"] = True
    except Exception as exc:
        report["failureType"] = type(exc).__name__
    finally:
        try:
            network_checkpoint(ui, report, "finish")
            trace_checkpoint(ui, report, "final")
        finally:
            shutdown_media(ui, report)
            report["diagnosticCompleted"] = diagnostic_complete(report)
    if report["diagnosticCompleted"]:
        try:
            wait(lambda: slot("avReceipt"), bool, "external diagnostic and cleanup complete", 150)
            slot("avAckfinished", True)
            wait(lambda: slot("avDonefinished"), bool, "external diagnostic receipt", 100)
            report["peerDiagnosticCompleted"] = True
        except Exception as exc:
            report["failureType"] = type(exc).__name__
            report["diagnosticCompleted"] = False
    return report


def copy_pcm(source, target):
    import stat
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        before = os.fstat(fd)
        require(stat.S_ISREG(before.st_mode) and before.st_uid == os.geteuid()
                and before.st_nlink == 1 and stat.S_IMODE(before.st_mode) == 0o600
                and 0 < before.st_size <= 16 << 20 and before.st_size % 2 == 0, "Unsafe bounded PCM")
        with os.fdopen(fd, "rb", closefd=False) as stream: raw = stream.read((16 << 20) + 1)
        after = os.fstat(fd)
        require((before.st_ino, before.st_size, before.st_mtime_ns) ==
                (after.st_ino, after.st_size, after.st_mtime_ns) and len(raw) == before.st_size,
                "PCM changed after writer shutdown")
        output = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(output, "wb") as stream: stream.write(raw); stream.flush(); os.fsync(stream.fileno())
        return {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(), "rate": 16000, "channels": 1, "format": "s16le"}
    finally: os.close(fd)


def export_runner_pcm(ui, report):
    try:
        data = ui("av_duplex_pcm_files")
        root = Path(os.environ.get("ALTNET_QA_RESULT", "duplex-results.json")).resolve().parent
        files = {}
        for role, name in (("output", "duplex-received.pcm"), ("microphone", "duplex-microphone.pcm")):
            files[name] = copy_pcm(data["files"][role], root / name)
        report["pcmExport"] = {"complete": True, "files": files, "marks": data["marks"],
                               "fixtureOnly": True, "physicalDevicesRecorded": False}
    except Exception as exc:
        report["pcmExport"] = {"complete": False, "failureClass": type(exc).__name__}


def network_checkpoint(ui, report, stage):
    # Optional numerical evidence; failure never changes existing quality gates.
    try:
        result = ui("duplex_network_" + stage)
    except Exception:
        result = {"complete": False, "failureCode": 6, "productAccepted": False}
    report["ownedNetworkStart" if stage == "start" else "ownedNetwork"] = result


def trace_checkpoint(ui, report, tag, export=False):
    if not TRACE_DIAGNOSTICS:
        return
    rows = report.setdefault("audioTrace", [])
    try:
        result = ui("duplex_trace", tag=tag)
        rows.append({"tag": tag, "summary": result["summary"]})
        if export:
            import shutil
            import stat
            import re
            source = Path(result["privateDirectory"])
            root = Path(os.environ.get("ALTNET_QA_RESULT", "duplex-results.json")).resolve().parent
            target = root / "duplex-audio-trace"
            require(not target.exists(), "Trace export already exists")
            info = source.lstat()
            require(source.is_absolute() and not source.is_symlink() and stat.S_ISDIR(info.st_mode)
                    and info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o700,
                    "Trace export ownership differs")
            target.mkdir(mode=0o700)
            total = 0
            paths = list(source.iterdir())
            require(len(paths) <= 257, "Too many trace exports")
            for path in paths:
                require(re.fullmatch(r"(?:audio-trace-(?:transport|player|capture)-[0-9]+\.(?:ready|checkpoints|[0-9]{4})|collection)\.json", path.name),
                        "Unexpected trace export name")
                info = path.lstat()
                require(not path.is_symlink() and stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                        and stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 1
                        and info.st_size <= 16*1024*1024, "Trace export entry differs")
                total += info.st_size
                require(total <= 96*1024*1024, "Trace export too large")
                shutil.copyfile(path, target/path.name)
                os.chmod(target/path.name, 0o600)
            report["numericTraceExport"] = {"files": len(paths), "bytes": total, "content": "sanitized numeric events only"}
    except Exception as exc:
        rows.append({"tag": tag, "failureType": type(exc).__name__, "complete": False})


@contextmanager
def guest_driver_tree(guest):
    # Все исходники прежние, кроме двух QA-хуков в одноразовой копии драйвера.
    scope = guest["call"].__globals__
    original = scope["HERE"]
    with tempfile.TemporaryDirectory(prefix="air-duplex-driver-") as folder:
        target = Path(folder)
        for path in HERE.iterdir():
            if path.is_file():
                (target / path.name).symlink_to(path)
        driver = target / "ubuntu-identity-guest.py"
        driver.unlink()
        driver.write_text(instrument_identity((HERE / driver.name).read_text(encoding="utf-8")), encoding="utf-8")
        scope["HERE"] = target
        try: yield
        finally: scope["HERE"] = original


def close_camera(camera):
    clean = True
    try:
        camera.stdin.close()
    except (OSError, ValueError):
        clean = False
    try:
        return camera.wait(timeout=20) == 0 and clean
    except subprocess.TimeoutExpired:
        # Только собственный дочерний fixture; принудительное завершение не PASS.
        try:
            camera.terminate()
            try: camera.wait(timeout=10)
            except subprocess.TimeoutExpired:
                camera.kill()
                camera.wait(timeout=5)
        except (OSError, subprocess.SubprocessError):
            pass
        return False
    except (OSError, subprocess.SubprocessError):
        return False


def main():
    report = new_report("github-ubuntu")
    camera = None
    mode = sys.argv[1] if len(sys.argv) > 1 else "call"
    try:
        require(type(SOURCE) is str and len(SOURCE) == 40 and set(SOURCE) <= set("0123456789abcdef")
            and type(DIGEST) is str and len(DIGEST) == 64 and set(DIGEST) <= set("0123456789abcdef"),
            "Exact new installed diagnostic release is not bound")
        cfg = json.loads(os.environ.pop("QA_TRANSFER"))
        if mode == "install":
            install(cfg)
            return
        report["installation"] = verify_install(runtime=True)
        cfg["duplex_report"] = report
        camera = subprocess.Popen(["sh", str(HERE / "external-air-av-camera.sh"), "blue", FORMAT],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        require(camera.stdout.readline().strip() == "ready", "Camera fixture did not become ready")
        _, _, guest = dependencies()
        with guest_driver_tree(guest):
            guest["call"](cfg, runner)
    except Exception as exc:
        report["failureType"] = type(exc).__name__
        report["passed"] = False
        raise SystemExit(1) from None
    finally:
        if camera is not None:
            report["cameraFixtureCleanup"] = close_camera(camera)
        if mode == "call":
            report["passed"] = False
            report["diagnosticCompleted"] = (diagnostic_complete(report)
                and report.get("peerDiagnosticCompleted") is True
                and report.get("cameraFixtureCleanup") is True)
        persist(report)
        if mode == "call" and report.get("diagnosticCompleted") is not True:
            raise SystemExit(1) from None


if __name__ == "__main__":
    main()
