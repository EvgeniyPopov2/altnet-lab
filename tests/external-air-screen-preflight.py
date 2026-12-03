"""Частный native preflight: реальный выбор окна и декодирование его кадров.

Проверяет только установленный picker/capture. Комната, сетевое согласование и
доверенное действие в браузере здесь НЕ проверяются; их проверяет screen WAN.
Импорт не открывает окно, процессы, устройства или соединения.
"""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import runpy
import stat
import subprocess
import sys
import time

CAPTURE = Path('/opt/altnet-browser/Browser/altnet-linux/air_capture.py')
CAPTURE_SHA = '6508c6f0b270a98842578dd0c9709631dc84bfc9360ff76f8fdb514d45bf2856'
MAX_FRAME = 262144
FRAME_COUNT = 12


def require(value, message):
    if not value:raise RuntimeError(message)


def no_workers(helpers):
    rows, complete = helpers['processes']()
    require(complete, 'Native worker inspection incomplete')
    return not rows


def lowering_preflight(panel, helpers):
    helpers['private_scope']()
    info = helpers['own_window'](panel)
    old = subprocess.run(['xdotool', 'windowlower', str(info['window'])], capture_output=True,
        timeout=5, env={**os.environ, 'LANG':'C', 'LC_ALL':'C'})
    message = old.stdout + old.stderr
    require(len(message) <= 8192 and old.returncode != 0 and
        b'Unknown command: windowlower' in message, 'Legacy lowering failure not confirmed')
    proof = helpers['lower_owned_window'](panel, prove=True)
    require(proof.get('ownedWindowVerified') is True and proof.get('lowerRequested') is True and
        proof.get('stackOrderChanged') is True and proof.get('privateDisplayVerified') is True,
        'Owned window lowering not verified')
    return {'legacyCommandUnsupported': True, **proof}


def settings_from_selection(args, info, display):
    expected = ['-f','x11grab','-draw_mouse','1','-framerate','30',
                '-window_id',str(info['window']),'-i',display]
    require(type(info['window']) is int and info['window'] > 0
            and info['window'] != info['rootWindow'] and args == expected,
            'Picker did not select the owned window')
    # Только native X11/VP8 component. Сетевой выбор Prism/VP8 здесь не имитируется.
    return [[1280,720,30],'x11grab',display,
            {'draw_mouse':'1','framerate':'30','window_id':str(info['window'])},
            MAX_FRAME,[],False,False,False]


async def poll(get, timeout, message, task=None):
    deadline = time.monotonic()+timeout
    while True:
        value = get()
        if value:return value
        if task is not None and task.done():
            await task
            raise RuntimeError('Picker ended before the expected UI state')
        require(time.monotonic() < deadline, message)
        await asyncio.sleep(.05)


async def select_source(panel, helpers, capture, *, cancel):
    # Сам production screen_input запускает zenity/xwininfo и владеет их cleanup.
    require(no_workers(helpers), 'A native capture or picker already exists')
    info = helpers['own_window'](panel)
    task = asyncio.create_task(capture['screen_input'](30))
    try:
        dialog = await poll(helpers['picker_window'],10,'Native picker did not open',task)
        helpers['command']('xdotool','windowfocus','--sync',dialog,'key','--clearmodifiers',
                           *(['Escape'] if cancel else ['Home','Return']))
        if cancel:
            try:await asyncio.wait_for(task,5)
            except ValueError:
                require(no_workers(helpers), 'Cancelled picker remained active')
                return {'cancelled':True,'captureInactive':True}
            raise RuntimeError('Cancelled picker returned a capture source')
        def selector():
            rows, complete = helpers['processes']()
            require(complete, 'Selector inspection incomplete')
            found = [row for row in rows if row['executable']=='xwininfo']
            require(len(found)<=1, 'Multiple window selectors')
            return bool(found and b'-int' in found[0]['argv']
                        and os.environ['DISPLAY'].encode() in found[0]['argv'])
        await poll(selector,5,'Window selector did not open',task)
        info = helpers['own_window'](panel)
        helpers['command']('xdotool','windowraise',str(info['window']),'mousemove','--window',
                           str(info['window']),'640','360','click','1')
        args = await asyncio.wait_for(task,5)
        require(no_workers(helpers), 'Completed picker remained active')
        return settings_from_selection(args,info,os.environ['DISPLAY'])
    finally:
        if not task.done():task.cancel()
        await asyncio.gather(task,return_exceptions=True)


def inspect_packet(header, payload, record, decoder, previous):
    require(len(header)==record.size, 'Incomplete native header')
    size,stamp,flags = record.unpack(header)
    require(0<size<=MAX_FRAME and len(payload)==size and stamp>previous,
            'Invalid or stale native frame')
    frames = decoder(payload)
    require(len(frames)==1 and (frames[0].width,frames[0].height)==(1280,720),
            'Native frame did not decode at the requested size')
    # Хэш только синтетического декодированного окна, исходные pixels не сохраняются.
    digest = hashlib.sha256(frames[0].to_ndarray(format='rgb24').tobytes()).hexdigest()
    return stamp,digest


async def stop_capture(proc):
    clean = True
    if proc.stdin:proc.stdin.close()
    async def drain():
        count=0
        while chunk:=await proc.stdout.read(65536):
            count+=len(chunk)
            require(count<=4*1024*1024, 'Capture cleanup output exceeded its bound')
        await proc.wait()
    try:await asyncio.wait_for(drain(),5)
    except (Exception,asyncio.CancelledError):
        clean=False
        if proc.returncode is None:
            proc.terminate()
            try:await asyncio.wait_for(proc.wait(),3)
            except asyncio.TimeoutError:
                proc.kill();await asyncio.wait_for(proc.wait(),3)
    return {'passed':clean and proc.returncode==0,'processStopped':proc.returncode is not None}


async def exercise(panel, helpers, capture):
    import av
    result={'cancelled':False,'selectedWindowVerified':False,'desktopCapture':False,
            'captureCleanup':{'passed':False}}
    result.update(await select_source(panel,helpers,capture,cancel=True))
    settings=await select_source(panel,helpers,capture,cancel=False)
    result['selectedWindowVerified']=True
    proc=await asyncio.create_subprocess_exec(sys.executable,'-IB',str(CAPTURE),json.dumps(settings),
                stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
    try:
        decoder=av.CodecContext.create('vp8','r')
        decode=lambda raw:decoder.decode(av.Packet(raw))
        previous=-1;stamps=[];hashes=set();began=time.monotonic()
        for _ in range(FRAME_COUNT):
            require(time.monotonic()-began<12,'Native capture deadline exceeded')
            header=await asyncio.wait_for(proc.stdout.readexactly(capture['RECORD'].size),5)
            size,_,_=capture['RECORD'].unpack(header)
            require(0<size<=MAX_FRAME,'Native frame size is invalid')
            payload=await asyncio.wait_for(proc.stdout.readexactly(size),3)
            previous,digest=inspect_packet(header,payload,capture['RECORD'],decode,previous)
            stamps.append(previous);hashes.add(digest)
        # Независимое подтверждение фактического worker argv, а не лишь selected args.
        proof=helpers['capture_proof'](panel)
        require(proof and proof['selectedWindowVerified'] and proof['desktopCapture'] is False,
                'Running worker source differs')
        require(len(hashes)>=3,'Decoded synthetic window did not change')
        result.update(decodedFrames=len(stamps),distinctDecodedFrames=len(hashes),
            width=1280,height=720,codec='vp8',observedFrameSpanMs=stamps[-1]-stamps[0],
            workerSourceVerified=True)
    finally:
        result['captureCleanup']=await stop_capture(proc)
    require(result['captureCleanup']['passed'] and no_workers(helpers),'Capture did not stop cleanly')
    return result


def run(panel, helpers):
    report={'schema':'altnet-screen-component-preflight-v1','componentOnly':True,
        'uiRoomConsentNotTested':True,'networkNegotiationNotTested':True,
        'sourceSha256':CAPTURE_SHA,'passed':False,'fixtureCleanup':{'passed':False}}
    helpers['private_scope']()
    st=CAPTURE.lstat()
    require(stat.S_ISREG(st.st_mode) and not CAPTURE.is_symlink()
            and hashlib.sha256(CAPTURE.read_bytes()).hexdigest()==CAPTURE_SHA,
            'Installed capture source differs')
    require(not hasattr(panel,'_screen_fixture') and no_workers(helpers),'Existing screen fixture or worker')
    capture=runpy.run_path(str(CAPTURE))
    try:
        require(helpers['fixture_start'](panel).get('ownedWindowReady') is True,'Fixture not ready')
        report['windowLowering'] = lowering_preflight(panel, helpers)
        report.update(asyncio.run(exercise(panel,helpers,capture)))
        report['passed']=True
    except Exception as exc:
        report['failureClass']=type(exc).__name__
    finally:
        try:
            report['fixtureCleanup']=helpers['fixture_stop'](panel)
            report['nativeWorkersStopped']=no_workers(helpers)
        except Exception as exc:
            report['cleanupFailureClass']=type(exc).__name__
            report['nativeWorkersStopped']=False
        report['passed']=bool(report['passed'] and report['fixtureCleanup'].get('passed') is True
                              and report.get('nativeWorkersStopped') is True)
    return report
