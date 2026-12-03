"""Native regression: reducing a real Pulse reserve must not drain a paced voice stream.

Uses a private DBus session, private Pulse server and packaged spoken sample. The
only behavior seeded by QA is initial Reserve=LONG and the initial Pulse buffer;
Reserve.observe and PauseRecovery remain the selected production implementation.
API: --subject selects an unmodified production module; --pipe-bytes 8192 tests
a small real pipe; --burst-frames 5 sends five records every 100 ms. --artifacts
must be a new/empty private directory (use a subdirectory of RUNNER_TEMP).
Exit codes: 0 passed, 1 regression/fixture failure, 2 independently observed
scheduling interference, 77 unsupported/missing dependencies. The test stays
strict when real scheduling gaps prevent eight stable seconds: missing native
LONG -> MEDIUM -> SHORT (currently 700 -> 420 -> 220) transitions are not
converted into success. Requested and
negotiated buffer sizes are reported separately.

All traces and PCM are retained in --artifacts, including on failure. No system
Pulse/DBus configuration, hardware audio, routes or production files are changed.
"""
import argparse
from contextlib import ExitStack
import ctypes as C
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import runpy
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SUBJECT = ROOT / 'browser/tor-browser/linux/air_playout.py'
RATE, FRAME = 48000, 1920


def load_subject(path):
    spec = importlib.util.spec_from_file_location('recovery_subject', path)
    subject = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(subject)
    return subject


def player(subject_path, root):
    import resource
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    ap = load_subject(subject_path)
    events, writes, reads, refs, latencies = [], [], [], [], []
    original_reserve, original_library, original_report = ap.Reserve, ap.library, ap.report
    original_read = os.read
    ready = False

    class InitiallyLong(original_reserve):
        def __init__(self):
            super().__init__()
            self.target = ap.LONG
            self.stable_since = time.monotonic()
            events.append({'kind':'seed-policy', 'targetMs':self.target, 'ns':time.monotonic_ns()})

    class ObserveLibrary:
        def __init__(self):
            self.real = original_library()
            # QA-only native observation: describe its ABI even when production
            # no longer calls this API. Default ctypes int arguments truncate pointers.
            self.real.pa_stream_get_latency.restype = C.c_int
            self.real.pa_stream_get_latency.argtypes = [C.c_void_p, C.POINTER(C.c_uint64), C.POINTER(C.c_int)]

        def __getattr__(self, name):
            return getattr(self.real, name)

        def pa_stream_connect_playback(self, stream, sink, attr, flags, volume, sync):
            initial = ap.attributes(ap.LONG)
            events.append({'kind':'seed-stream', 'targetMs':ap.LONG, 'ns':time.monotonic_ns()})
            return self.real.pa_stream_connect_playback(stream, sink, C.byref(initial), flags, volume, sync)

        def pa_stream_set_underflow_callback(self, stream, callback, user):
            @ap.Notify
            def observed(s, u):
                events.append({'kind':'underflow', 'ns':time.monotonic_ns()})
                callback(s, u)
            refs.append(observed)
            return self.real.pa_stream_set_underflow_callback(stream, observed, user)

        def pa_stream_write(self, stream, data, count, free, offset, seek):
            stamp = time.monotonic_ns()
            code = self.real.pa_stream_write(stream, data, count, free, offset, seek)
            if code == 0:
                writes.append((stamp, C.string_at(data, count)))
                latency, negative = C.c_uint64(), C.c_int()
                if self.real.pa_stream_get_latency(stream, C.byref(latency), C.byref(negative)) == 0:
                    latencies.append((stamp,latency.value,negative.value))
            return code

    def observed_report(index, target, actual):
        nonlocal ready
        events.append({'kind':'buffer', 'stream':index, 'targetMs':target, 'effectiveRequestedMs':ap.LONG if not ready else target, 'seededInitial':not ready, 'actualMs':actual, 'ns':time.monotonic_ns()})
        original_report(index, target, actual)
        if not ready:
            ready = True
            print(json.dumps({'ready':True, 'actualMs':actual, 'ns':time.monotonic_ns()}), flush=True)

    def observed_read(fd, count):
        data = original_read(fd, count)
        if fd == 0 and data:
            import array, fcntl, termios
            queued = array.array('i',[0])
            fcntl.ioctl(fd,termios.FIONREAD,queued,True)
            reads.append((time.monotonic_ns(), len(data), queued[0]))
        return data

    try:
        with patch.object(ap, 'Reserve', InitiallyLong), patch.object(ap, 'library', ObserveLibrary), patch.object(ap, 'report', observed_report), patch.object(os, 'read', observed_read):
            ap.play('speakers')
    finally:
        (root/'player-events.json').write_text(json.dumps(events))
        (root/'player-reads.json').write_text(json.dumps(reads))
        (root/'player-latencies.json').write_text(json.dumps(latencies))
        with (root/'player-write.bin').open('wb') as out:
            for stamp, data in writes:
                out.write(struct.pack('!QH', stamp, len(data)) + data)
        (root/'written.pcm').write_bytes(b''.join(data for _, data in writes))


def timer(seconds):
    begin = previous = time.monotonic_ns()
    stamps = [previous]
    print(json.dumps({'ready':True, 'ns':begin, 'utcNs':time.time_ns()}), flush=True)
    while previous < begin + int(seconds*1e9):
        time.sleep(.020)
        previous = time.monotonic_ns()
        stamps.append(previous)
    print(json.dumps({'startNs':begin, 'endNs':previous, 'stamps':stamps}), flush=True)


def speech_source(sample, seconds):
    import numpy as np
    decoded = subprocess.check_output(['ffmpeg','-nostdin','-v','error','-threads','1','-i',str(sample),'-ar',str(RATE),'-ac','1','-f','s16le','-'])
    word = np.frombuffer(decoded, '<i2').astype(float)
    active = np.flatnonzero(np.abs(word) > max(100, np.max(np.abs(word))*.025))
    if not len(active):
        raise ValueError('Spoken sample is silent')
    word = word[max(0, int(active[0])-240):min(len(word), int(active[-1])+241)]
    if not .25 <= len(word)/RATE <= 1.8:
        raise ValueError('Spoken sample must contain one short complete phrase, 0.25 to 1.8 seconds')
    word = np.clip(word * (24000/max(abs(word))), -32760, 32760).astype('<i2')
    source = np.zeros(seconds*RATE, dtype='<i2')
    positions = list(range(1, seconds-1, 4))
    for pos in positions:
        source[pos*RATE:pos*RATE+len(word)] = word
    return source.tobytes(), word.astype(float), positions


def speech_checks(raw, word, positions, first_sample):
    import numpy as np
    step = 6
    reference = word[::step]
    output = raw[::step]
    energy = np.cumsum(reference*reference)
    length = min(RATE//(8*step), len(reference)//3)
    offsets = [min(len(reference)-length, max(0, int(np.searchsorted(energy, energy[-1]*q))-length//2)) for q in (.15,.5,.85)]
    checks = []
    for position in positions:
        scores, inferred_starts = [], []
        for offset in offsets:
            piece = reference[offset:offset+length]
            # Shrinking an actual 700 ms reserve may move later speech earlier by
            # up to 560 ms. The search stays shorter than the four-second repeat.
            start = max(0, int((first_sample + (position-1)*RATE)/step) + offset)
            stop = min(len(output), int((first_sample + (position+1.6)*RATE)/step) + offset + length)
            region = output[start:stop]
            if len(region) < length:
                break
            power = np.r_[0., np.cumsum(region*region)]
            denominator = np.sqrt(np.maximum(1., power[length:]-power[:-length])*np.dot(piece,piece))
            correlation = np.correlate(region,piece,'valid')/denominator
            best = int(np.argmax(correlation))
            scores.append(float(correlation[best]))
            inferred_starts.append((start+best-offset)*step/RATE-first_sample/RATE)
        whole = len(scores)==3 and min(scores)>=.78 and max(inferred_starts)-min(inferred_starts)<=.06
        checks.append({'sourceSeconds':position,'whole':whole,'partScores':scores,'heardSeconds':sum(inferred_starts)/len(inferred_starts) if inferred_starts else None,'partSpreadMs':1000*(max(inferred_starts)-min(inferred_starts)) if inferred_starts else None})
    return checks


def measure(root, subject, sample, seconds, pipe_bytes=0, burst_frames=1):
    import numpy as np
    selected = load_subject(subject)
    expected_levels = [selected.LONG, selected.MEDIUM, selected.SHORT]
    room = runpy.run_path(str(Path(__file__).with_name('ubuntu-voice-room.py')))
    pcm, word, positions = speech_source(sample, seconds)
    (root/'source.pcm').write_bytes(pcm)
    sends = []
    output = monitor = timing = None
    result = {'status':'failed','artifacts':str(root),'subject':str(subject),'subjectSha256':hashlib.sha256(subject.read_bytes()).hexdigest(),'seconds':seconds,'fixture':'spoken phrase every four seconds, otherwise exact silence; continuously paced 20 ms PCM','initialReserveMs':700,'requestedPipeBytes':pipe_bytes,'burstFrames':burst_frames}
    try:
        with ExitStack() as stack:
            stack.enter_context(room['sound'](root))
            monitor_file = stack.enter_context((root/'monitor.pcm').open('wb'))
            monitor_log = stack.enter_context((root/'monitor.log').open('wb'))
            monitor = room['child'](stack,['parec','--device=speakers.monitor','--raw','--rate=48000','--channels=1','--format=s16le','--latency-msec=20'],stdout=monitor_file,stderr=monitor_log)
            log = stack.enter_context((root/'player.log').open('wb'))
            child_env = dict(os.environ, ALTNET_AIR_DIAGNOSTICS=str(root))
            output = room['child'](stack,[sys.executable,'-IB',__file__,'--_player',str(subject),str(root)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=log,env=child_env,bufsize=0)
            import fcntl
            if pipe_bytes:
                fcntl.fcntl(output.stdin.fileno(),fcntl.F_SETPIPE_SZ,pipe_bytes)
            result['pipeCapacityBytes'] = fcntl.fcntl(output.stdin.fileno(),fcntl.F_GETPIPE_SZ)
            ready = json.loads(output.stdout.readline())
            if not ready.get('ready'):
                raise RuntimeError('Native player did not become ready')
            limit = time.monotonic()+6
            while monitor_file.tell() < RATE//2:
                if time.monotonic()>limit:
                    raise TimeoutError('Private Pulse monitor did not become clocked')
                time.sleep(.02)
            timing = room['child'](stack,[sys.executable,'-IB',__file__,'--_timer',str(seconds+1)],stdout=subprocess.PIPE,stderr=log)
            timer_ready = json.loads(timing.stdout.readline())
            first_sample = monitor_file.tell()//2
            epoch = time.monotonic_ns()
            for index in range(len(pcm)//FRAME):
                time.sleep(max(0,(epoch+(index//burst_frames)*burst_frames*20_000_000-time.monotonic_ns())/1e9))
                before = time.monotonic_ns()
                record = b'\x01'+pcm[index*FRAME:(index+1)*FRAME]
                offset = 0
                while offset<len(record):
                    offset += os.write(output.stdin.fileno(),record[offset:])
                sends.append({'ns':before,'endNs':time.monotonic_ns(),'frame':index})
            output.stdin.close()
            output.wait(timeout=4)
            if output.returncode:
                raise RuntimeError('Native player exited '+str(output.returncode))
            time.sleep(.8)
            monitor.terminate();monitor.wait(timeout=3)
            timer_result = json.loads(timing.stdout.read())
            timing.wait(timeout=3)
            result.update(epochNs=epoch,firstMonitorSample=first_sample,playerReady=ready,timerReady=timer_ready)
        (root/'sender.json').write_text(json.dumps(sends))
        (root/'timer.json').write_text(json.dumps(timer_result))
        raw = np.fromfile(root/'monitor.pcm','<i2').astype(float)
        events = json.loads((root/'player-events.json').read_text())
        buffers = [e for e in events if e['kind']=='buffer']
        actual_levels, requested_levels = [], []
        for event in buffers:
            if not actual_levels or actual_levels[-1] != event['actualMs']:
                actual_levels.append(event['actualMs'])
            if not requested_levels or requested_levels[-1] != event['effectiveRequestedMs']:
                requested_levels.append(event['effectiveRequestedMs'])
        acceptance_start = epoch+1_000_000_000
        acceptance_end = sends[-1]['endNs']+20_000_000
        underflows = [e for e in events if e['kind']=='underflow']
        startup = [e for e in underflows if e['ns']<acceptance_start]
        interior = [e for e in underflows if acceptance_start<=e['ns']<=acceptance_end]
        timer_gaps = [(b-a)/1e6 for a,b in zip(timer_result['stamps'],timer_result['stamps'][1:]) if b>=epoch and a<=acceptance_end]
        sender_gaps = [(b['ns']-a['ns'])/1e6 for a,b in zip(sends,sends[1:])]
        send_blocks = [(s['endNs']-s['ns'])/1e6 for s in sends]
        words = speech_checks(raw,word,positions,first_sample)
        late = [check for check in words if check['sourceSeconds']>=9]
        differences = [b['heardSeconds']-a['heardSeconds'] for a,b in zip(words,words[1:]) if a['whole'] and b['whole']]
        native_writes = []
        payload = (root/'player-write.bin').read_bytes();at=0
        while at<len(payload):
            stamp,size = struct.unpack_from('!QH',payload,at);at+=10
            native_writes.append((stamp,size));at+=size
        assert at==len(payload)
        rate_windows = []
        for second in range(1,seconds):
            lo,hi=epoch+second*1_000_000_000,epoch+(second+1)*1_000_000_000
            selected=[(t,size) for t,size in native_writes if lo<=t<hi]
            rate_windows.append({'second':second,'inputAudioMs':sum(20 for s in sends if lo<=s['endNs']<hi),'writtenAudioMs':sum(size for _,size in selected)/96,'maxWriteGapMs':max(((b[0]-a[0])/1e6 for a,b in zip(selected,selected[1:])),default=0)})
        environment_stall = max(timer_gaps,default=0)>180
        early_delays=[x['heardSeconds']-x['sourceSeconds'] for x in words if x['whole'] and x['sourceSeconds']<=5]
        late_delays=[x['heardSeconds']-x['sourceSeconds'] for x in words if x['whole'] and x['sourceSeconds']>=21]
        latency_reduction = (float(np.median(early_delays))-float(np.median(late_delays))) if len(early_delays)>=2 and len(late_delays)>=1 else None
        reads=json.loads((root/'player-reads.json').read_text())
        latency_samples=json.loads((root/'player-latencies.json').read_text())
        native_latency_windows=[]
        for lo,hi in ((4,7),(12,15),(22,26)):
            values=[us/1000 for ns,us,neg in latency_samples if not neg and epoch+lo*1e9<=ns<epoch+hi*1e9]
            native_latency_windows.append({'fromSeconds':lo,'toSeconds':hi,'medianMs':float(np.median(values)) if values else None})
        reasons=[]
        if requested_levels != expected_levels:reasons.append('Actual Reserve policy did not request ' + ' -> '.join(map(str, expected_levels)))
        if len(actual_levels)!=3 or not (actual_levels[0]>=500 and actual_levels[-1]<=250 and actual_levels[0]>actual_levels[1]>actual_levels[2]):reasons.append('Negotiated Pulse buffer did not shrink through three real levels')
        if latency_reduction is None or latency_reduction<.25:reasons.append('Late spoken end-to-end delay did not decrease by at least 250 ms')
        if len({event['stream'] for event in buffers})!=1:reasons.append('Native output stream was replaced')
        if interior:reasons.append('Native output underflowed after the initial prebuffer window')
        if len(late)<4 or not all(check['whole'] for check in late):reasons.append('Late spoken phrase was incomplete or missing')
        if differences and max(differences)>4.25:reasons.append('Spoken phrase timing acquired an extra gap')
        if environment_stall:reasons.append('Independent timer stalled; do not attribute this run solely to recovery')
        result.update(status='inconclusive-environment' if environment_stall else 'failed' if reasons else 'passed',reasons=reasons,requestedReserveLevelsMs=requested_levels,negotiatedReserveLevelsMs=actual_levels,spokenDelayReductionMs=None if latency_reduction is None else latency_reduction*1000,earlySpokenDelaysSeconds=early_delays,lateSpokenDelaysSeconds=late_delays,nativeLatencyWindows=native_latency_windows,maxQueuedBytesAfterRead=max((x[2] for x in reads),default=0),maxQueuedWholeFramesAfterRead=max((x[2]//(FRAME+1) for x in reads),default=0),bufferEvents=buffers,initialPrebufferExcludedBeforeSeconds=1,startupUnderflows=startup,interiorUnderflows=interior,allUnderflows=underflows,timerMaxGapMs=max(timer_gaps,default=0),senderMaxGapMs=max(sender_gaps,default=0),senderMaxWriteBlockMs=max(send_blocks,default=0),spokenPhrases=words,lateComplete=sum(x['whole'] for x in late),lateExpected=len(late),phraseIntervalsSeconds=differences,rateWindows=rate_windows)
    except Exception as exc:
        result.update(status='failed',error=type(exc).__name__+': '+str(exc))
    finally:
        result['nativePlayerExit'] = output.returncode if output is not None else None
        result['privateMonitorExit'] = monitor.returncode if monitor is not None else None
        result['timerExit'] = timing.returncode if timing is not None else None
        if sends and not (root/'sender.json').exists():
            (root/'sender.json').write_text(json.dumps(sends))
        (root/'result.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result),flush=True)
    return 0 if result['status']=='passed' else 2 if result['status']=='inconclusive-environment' else 1


def main():
    if sys.argv[1:2]==['--_player']:
        player(Path(sys.argv[2]),Path(sys.argv[3]));return 0
    if sys.argv[1:2]==['--_timer']:
        timer(float(sys.argv[2]));return 0
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--subject',type=Path,default=DEFAULT_SUBJECT)
    parser.add_argument('--sample',type=Path,default=Path('/usr/share/sounds/alsa/Rear_Right.wav'))
    parser.add_argument('--artifacts',type=Path)
    parser.add_argument('--seconds',type=int,default=27,choices=range(24,29))
    parser.add_argument('--pipe-bytes',type=int,choices=(0,8192,65536),default=0)
    parser.add_argument('--burst-frames',type=int,choices=(1,5),default=1)
    parser.add_argument('--_private-dbus-child',action='store_true')
    args=parser.parse_args()
    if not sys.platform.startswith('linux'):
        print(json.dumps({'status':'unsupported','reason':'This regression requires native Linux PulseAudio'}));return 77
    missing=[name for name in ('dbus-run-session','pulseaudio','pactl','parec','ffmpeg') if shutil.which(name) is None]
    if importlib.util.find_spec('numpy') is None:
        missing.append('python3-numpy')
    if missing:
        print(json.dumps({'status':'unsupported','missing':missing}));return 77
    if not args.subject.is_file() or not args.sample.is_file():
        print(json.dumps({'status':'unsupported','reason':'Selected production module or spoken sample is missing','subjectExists':args.subject.is_file(),'sampleExists':args.sample.is_file()}));return 77
    subject=args.subject.resolve(strict=True);sample=args.sample.resolve(strict=True)
    if args.artifacts is not None and args.artifacts.is_symlink():
        parser.error('--artifacts must not be a symbolic link')
    root=args.artifacts.resolve() if args.artifacts else Path(tempfile.mkdtemp(prefix='air-native-recovery-'))
    if args._private_dbus_child:
        return measure(root,subject,sample,args.seconds,args.pipe_bytes,args.burst_frames)
    if root.exists() and (not root.is_dir() or root.stat().st_uid!=os.geteuid()):
        parser.error('--artifacts must be an owned directory')
    if root.exists() and any(root.iterdir()):
        parser.error('--artifacts must be a new or empty private directory')
    root.mkdir(mode=0o700,parents=True,exist_ok=True);root.chmod(0o700)
    private={}
    for key,name in (('HOME','home'),('XDG_CONFIG_HOME','config'),('XDG_CACHE_HOME','cache'),('XDG_DATA_HOME','data'),('XDG_RUNTIME_DIR','runtime')):
        p=root/name;p.mkdir(mode=0o700);private[key]=str(p)
    cookie=root/'pulse-cookie';cookie.write_bytes(os.urandom(256));cookie.chmod(0o600)
    client=root/'client.conf';client.write_text('autospawn=no\nenable-shm=no\n')
    env=dict(os.environ,**private,PULSE_COOKIE=str(cookie),PULSE_CLIENTCONFIG=str(client),PYTHONDONTWRITEBYTECODE='1',DBUS_SYSTEM_BUS_ADDRESS='unix:path='+str(root/'no-system-bus'))
    process=subprocess.Popen(['dbus-run-session','--',sys.executable,'-IB',__file__,'--_private-dbus-child','--subject',str(subject),'--sample',str(sample),'--artifacts',str(root),'--seconds',str(args.seconds),'--pipe-bytes',str(args.pipe_bytes),'--burst-frames',str(args.burst_frames)],env=env,start_new_session=True)
    try:
        return process.wait(timeout=seconds_timeout(args.seconds))
    except BaseException as exc:
        # Only the private process group created above is terminated. A timed-out
        # DBus supervisor must not leave the native player or Pulse daemon alive.
        try:
            os.killpg(process.pid,signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            pass
        try:
            os.killpg(process.pid,signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=3)
        if not isinstance(exc,subprocess.TimeoutExpired):
            raise
        report={'status':'failed','reason':'Private DBus/Pulse session timed out','artifacts':str(root),'supervisorExit':process.returncode}
        if not (root/'result.json').exists():
            (root/'result.json').write_text(json.dumps(report,indent=2))
        print(json.dumps(report),flush=True)
        return 1


def seconds_timeout(seconds):
    return seconds+35


if __name__=='__main__':
    raise SystemExit(main())
