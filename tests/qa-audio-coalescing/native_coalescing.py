"""Private Linux TLS/Pulse A/B. No public network, hardware or product profile.

Run under a private dbus-run-session. Four twenty-four-second cases preserve Opus
records and decode them into the unchanged native player. The usual Session
420 ms video start queue is deliberately omitted, exposing the actual SHORT220
Pulse reserve. TCP_INFO counts this loopback TCP stream, not Tor wire traffic.
Only --execute runs native code. --player is an owned child entry point.
"""
import argparse
import asyncio
from contextlib import ExitStack
import ctypes
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import socket
import ssl
import stat
import struct
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
BASE_SHA = '65fbbf004f35e44127647c77e4453056b957a0e37721c2976f0576891828f1f8'
PLAYER_SHA = 'a1b83efe5cc996322b2b85129a36b96f200182792606880ed296f3c99ab2b370'
CANDIDATE_SHA = '5f53d2df37ad9a1dd3462f227c623a0a23965aa50c6c4468aaa9590e08b8eb37'
RATE = 48000
POSITIONS = (1., 5., 9., 13., 17., 21.)
SECONDS = 24


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def private(path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError('Expected owned private directory')
    if path.resolve() != path:
        raise ValueError('Symlink directory refused')


def stop(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(3)


def child(stack, argv, **kwargs):
    proc = subprocess.Popen(argv, **kwargs)
    stack.callback(stop, proc)
    return proc


def player(sink, report_path):
    import resource
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    private(report_path.parent)
    if sha(HERE / 'air_playout.py') != PLAYER_SHA:
        raise ValueError('Player source differs')
    module = load(HERE / 'air_playout.py', 'coalescing_player')
    original = module.library
    report = {'underflowNs': [], 'callbackErrors': [], 'dropped': 0, 'writtenBytes': 0}
    written = hashlib.sha256()
    refs = []

    class Observed:
        def __init__(self):
            self.real = original()

        def __getattr__(self, name):
            return getattr(self.real, name)

        def pa_stream_set_underflow_callback(self, stream, callback, user):
            @module.Notify
            def observed(s, u):
                try:
                    if len(report['underflowNs']) < 64:
                        report['underflowNs'].append(time.monotonic_ns())
                    else:
                        report['dropped'] += 1
                except BaseException as error:
                    report['callbackErrors'].append(type(error).__name__)
                finally:
                    callback(s, u)
            refs.append(observed)
            return self.real.pa_stream_set_underflow_callback(stream, observed, user)

        def pa_stream_write(self, stream, data, count, *args):
            code = self.real.pa_stream_write(stream, data, count, *args)
            if code == 0:
                written.update(data[:count])
                report['writtenBytes'] += count
            return code

    try:
        with patch.object(module, 'library', Observed):
            module.play(sink)
    finally:
        report['writtenSha256'] = written.hexdigest()
        with report_path.open('x') as stream:
            json.dump(report, stream, indent=2)


def tcp_info(sock):
    # Linux UAPI tcp_info, through bytes_retrans. Unsupported sizes fail closed.
    # https://raw.githubusercontent.com/torvalds/linux/v6.8/include/uapi/linux/tcp.h
    raw = sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_INFO, 256)
    if len(raw) < 216:
        raise RuntimeError('TCP_INFO does not expose required Linux counters')
    return {'segmentsOut': struct.unpack_from('=I', raw, 136)[0],
            'dataSegmentsOut': struct.unpack_from('=I', raw, 156)[0],
            'bytesSent': struct.unpack_from('=Q', raw, 200)[0],
            'bytesRetransmitted': struct.unpack_from('=Q', raw, 208)[0]}


def contexts(folder):
    cert, key = folder / 'cert.pem', folder / 'key.pem'
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
                    '-keyout', str(key), '-out', str(cert), '-days', '1',
                    '-subj', '/CN=localhost', '-addext', 'subjectAltName=DNS:localhost'],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
    key.chmod(0o600)
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(cert, key)
    client = ssl.create_default_context(cafile=str(cert))
    for context in (server, client):
        context.minimum_version = context.maximum_version = ssl.TLSVersion.TLSv1_3
    return server, client


async def exercise(voice, output, frames, expected_pcm, tls, jitter):
    connections = asyncio.Queue()
    server = await asyncio.start_server(lambda r, w: connections.put_nowait((r, w)),
                                        host='::1', port=0, family=socket.AF_INET6,
                                        ssl=tls[0], ssl_handshake_timeout=4)
    writer = incoming_writer = None
    tasks = []
    received, supplied, writes, holds, pipe_costs = [], [], [], [], []
    encoded = hashlib.sha256()
    decoded = hashlib.sha256()
    codec = voice.Opus(speech_budget=True)
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(
            host='::1', port=server.sockets[0].getsockname()[1], family=socket.AF_INET6,
            ssl=tls[1], server_hostname='localhost', ssl_handshake_timeout=4), 6)
        reader, incoming_writer = await asyncio.wait_for(connections.get(), 4)
        for item in (writer, incoming_writer):
            sock = item.get_extra_info('socket')
            if sock.getpeername()[0] != '::1':
                raise RuntimeError('Not a loopback connection')
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            if sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY) != 1:
                raise RuntimeError('TCP_NODELAY failed')
        baseline = tcp_info(writer.get_extra_info('socket'))
        queue = asyncio.Queue(maxsize=28)
        consumed = 0
        origin = time.monotonic_ns()

        class ObservedWriter:
            def write(self, data):
                nonlocal consumed
                now = time.monotonic_ns()
                at = count = 0
                while at < len(data):
                    length = struct.unpack_from('!H', data, at)[0]
                    item = data[at:at + length + 2]
                    if item != frames[consumed]:
                        raise AssertionError('Changed/reordered frame')
                    holds.append((now - supplied[consumed]['actualNs']) / 1e6)
                    consumed += 1
                    count += 1
                    at += length + 2
                if at != len(data):
                    raise AssertionError('Partial frame write')
                writes.append({'ns': now, 'frames': count, 'bytes': len(data)})
                writer.write(data)

            async def drain(self):
                await writer.drain()

        async def producer():
            for index, frame in enumerate(frames):
                offset = (0., .001, .002, .001)[index % 4] if jitter else 0.
                due = origin + round((index * .02 + offset) * 1e9)
                await asyncio.sleep(max(0., (due - time.monotonic_ns()) / 1e9))
                actual = time.monotonic_ns()
                supplied.append({'frame': index, 'dueNs': due, 'actualNs': actual})
                queue.put_nowait(frame)  # A full queue is a fixture failure, never a drop.

        async def consumer():
            for index in range(len(frames)):
                size = await reader.readexactly(2)
                packet = await reader.readexactly(struct.unpack('!H', size)[0])
                if size + packet != frames[index]:
                    raise AssertionError('TLS stream framing changed')
                encoded.update(size + packet)
                received.append(time.monotonic_ns())
                pcm = codec.decode(packet)
                decoded.update(pcm)
                before = time.monotonic_ns()
                await output.play(pcm, video=False, start=index == 0)
                pipe_costs.append((time.monotonic_ns() - before) / 1e6)

        sending = asyncio.create_task(voice.Room.transmit(
            None, ObservedWriter(), queue, SimpleNamespace(distant_video={'camera'})))
        producing = asyncio.create_task(producer())
        consuming = asyncio.create_task(consumer())
        tasks += [sending, producing, consuming]
        await asyncio.wait_for(asyncio.gather(producing, consuming), SECONDS + 8)
        if sending.done():
            sending.result()
        # All supplied records are now received; cancelling the waiting sender
        # must not add another write or leave a pending queue consumer.
        sending.cancel()
        await asyncio.gather(sending, return_exceptions=True)
        after = tcp_info(writer.get_extra_info('socket'))
        await asyncio.sleep(.8)
        output.playback.stdin.close()
        await asyncio.to_thread(output.playback.wait, 4)
        if output.playback.returncode:
            raise RuntimeError('Native player failed')
        lateness = [(x['actualNs'] - x['dueNs']) / 1e6 for x in supplied]
        return {'originNs': origin, 'lastReceiveNs': received[-1],
                'frames': len(received), 'expectedFrames': len(frames),
                'framedBytesIdentical': encoded.hexdigest() == hashlib.sha256(b''.join(frames)).hexdigest(),
                'decodedPcmIdentical': decoded.hexdigest() == hashlib.sha256(expected_pcm).hexdigest(),
                'decodedPcmSha256': decoded.hexdigest(), 'maxProducerLatenessMs': max(lateness),
                'controlledInputValid': max(lateness) < 20,
                'applicationWrites': len(writes), 'writeGroups': [x['frames'] for x in writes],
                'maxApplicationHoldMs': max(holds), 'meanApplicationHoldMs': sum(holds) / len(holds),
                'firstFrameHoldMs': holds[0], 'maxReceiveGapMs': max((b-a)/1e6 for a,b in zip(received, received[1:])),
                'maxPulsePipeWriteMs': max(pipe_costs),
                'tcp': {key: after[key] - baseline[key] for key in baseline},
                'tlsVersion': writer.get_extra_info('ssl_object').version(),
                'tcpScope': 'Linux loopback TCP_INFO, data segments and TCP payload bytes; excludes IP headers and Tor.',
                'supplied': supplied, 'writes': writes}
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        codec.close()
        extra_writers = []
        while not connections.empty():
            extra_writers.append(connections.get_nowait()[1])
        for item in (writer, incoming_writer, *extra_writers):
            if item is not None:
                item.close()
                try:
                    await asyncio.wait_for(item.wait_closed(), 2)
                except (OSError, asyncio.TimeoutError):
                    pass
        server.close()
        await server.wait_closed()


def speech(raw, reference, start_sample):
    import numpy as np
    period, step = 75, 6
    recording = (raw[period:] - raw[:-period])[::step]
    word = (reference[period:] - reference[:-period])[::step]
    energy = np.cumsum(word * word)
    fragment = RATE // (8 * step)
    offsets = [min(len(word)-fragment, max(0, int(np.searchsorted(energy, energy[-1]*q))-fragment//2))
               for q in (.15, .5, .85)]
    result = []
    for position in POSITIONS:
        stamps, scores = [], []
        for offset in offsets:
            piece = word[offset:offset+fragment]
            first = (round(position*RATE)+start_sample)//step + offset
            region = recording[first:first+RATE//step+fragment]
            if len(region) < fragment:
                break
            power = np.r_[0., np.cumsum(region*region)]
            denom = np.sqrt(np.maximum(1., power[fragment:]-power[:-fragment])*np.dot(piece,piece))
            corr = np.abs(np.correlate(region,piece,'valid'))/denom
            best = int(np.argmax(corr))
            stamps.append(best*step/RATE)
            scores.append(float(corr[best]))
        spread = 1000*(max(stamps)-min(stamps)) if stamps else None
        result.append({'positionSeconds': position, 'scores': scores, 'spreadMs': spread,
                       'delayMs': 1000*float(np.median(stamps)) if stamps else None,
                       'whole': len(scores)==3 and min(scores)>=.7 and spread<=120})
    return {'expected': len(POSITIONS), 'whole': sum(p['whole'] for p in result), 'phrases': result}


def measure(root, source, tls, frames, expected_pcm, reference, jitter):
    import numpy as np
    voice = load(source, 'coalescing_' + root.name)
    with ExitStack() as stack:
        pulse = root / 'pa'
        pulse.mkdir(mode=0o700)
        sock = pulse / 'socket'
        conf = pulse / 'server.pa'
        conf.write_text(f'load-module module-native-protocol-unix socket={sock} auth-anonymous=1\n'
                        'load-module module-null-sink sink_name=speakers rate=48000 channels=1 norewinds=1\n'
                        'set-default-sink speakers\n')
        stack.enter_context(patch.dict(os.environ, PULSE_RUNTIME_PATH=str(pulse), PULSE_SERVER='unix:'+str(sock),
                                      PULSE_SINK='speakers', ALTNET_AIR_DIAGNOSTICS=str(root), ALTNET_AIR_TRACE=''))
        log = stack.enter_context((root/'pulse.log').open('xb'))
        child(stack, ['pulseaudio','-n','-F',str(conf),'--daemonize=no','--use-pid-file=no',
                      '--exit-idle-time=-1','--log-target=stderr'], stdout=log, stderr=log)
        deadline = time.monotonic()+6
        while not sock.exists() or subprocess.run(['pactl','info'],capture_output=True,timeout=2).returncode:
            if time.monotonic()>deadline:
                raise TimeoutError('Private Pulse startup')
            time.sleep(.04)
        stream = stack.enter_context((root/'monitor.pcm').open('xb'))
        monitor = child(stack, ['parec','--device=speakers.monitor','--raw','--rate=48000','--channels=1',
                                '--format=s16le','--latency-msec=20'],stdout=stream,stderr=log)
        player_log = stack.enter_context((root/'player.log').open('xb'))
        start_audio = voice.start_audio

        def start_private(options, recording):
            if recording:
                raise RuntimeError('This fixture has no microphone access')
            popen = subprocess.Popen
            def logged(*args, **kwargs):
                kwargs['stderr'] = player_log
                return popen(*args, **kwargs)
            # Retain production nonblocking pipe and PR_SET_PDEATHSIG handling.
            with patch.object(voice.subprocess, 'Popen', logged):
                return start_audio([sys.executable,'-IB',str(Path(__file__).resolve()),'--player',options[-1],
                                    str(root/'player.json')], False)

        with patch.object(voice,'start_audio',start_private):
            output = voice.Pulse()
        # Native audio_process normally configures its pipe nonblocking.
        stack.callback(output.close)
        deadline=time.monotonic()+6
        while stream.tell()<RATE//2:
            if time.monotonic()>deadline:
                raise TimeoutError('Monitor did not start')
            time.sleep(.04)
        start_sample=stream.tell()//2
        report=asyncio.run(exercise(voice,output,frames,expected_pcm,tls,jitter))
        time.sleep(.4)
        stop(monitor)
    raw=np.fromfile(root/'monitor.pcm','<i2').astype(float)
    blocks=raw[:len(raw)//480*480].reshape(-1,480)
    audible=np.sqrt(np.mean(blocks**2,axis=1))>250
    hits=np.flatnonzero(audible)
    if not len(hits):
        raise AssertionError('No audible output')
    edges=np.flatnonzero(np.diff(np.r_[False,~audible[hits[0]:hits[-1]+1],False]))
    gaps=((edges[1::2]-edges[::2])*10).tolist()
    observed=json.loads((root/'player.json').read_text())
    events=sorted((tuple(map(int,p.name.split('-')[1:])) for p in root.glob('playout-*')),key=lambda e:e[-1])
    report.update(speech=speech(raw,reference,start_sample),maxOutputGapMs=max(gaps,default=0),
                  audibleMs=int(len(hits)*10),targetsMs=[e[2] for e in events],
                  negotiatedMs=[e[3] for e in events],player=observed,
                  inputUnderflowsNs=[n for n in observed['underflowNs']
                     if report['originNs']+1e9<n<report['lastReceiveNs']],
                  startupUnderflowsNs=[n for n in observed['underflowNs'] if n<=report['originNs']+1e9])
    delays=[p['delayMs'] for p in report['speech']['phrases'] if p['whole']]
    report['phraseDelaySpreadMs']=max(delays)-min(delays) if delays else None
    report['tcpCountersValid'] = bool(report['tcp']['segmentsOut'] >= report['tcp']['dataSegmentsOut'] > 0
        and report['tcp']['bytesSent'] >= sum(len(f) for f in frames)
        and report['tcp']['bytesRetransmitted'] >= 0 and report['tlsVersion'] == 'TLSv1.3')
    report['passed']=bool(report['controlledInputValid'] and report['framedBytesIdentical']
        and report['decodedPcmIdentical'] and report['frames']==SECONDS*50 and report['speech']['whole']==len(POSITIONS)
        and report['maxOutputGapMs']<=40 and report['audibleMs']>=SECONDS*1000-300
        and not report['inputUnderflowsNs'] and not observed['dropped'] and not observed['callbackErrors']
        and report['phraseDelaySpreadMs']<=100 and report['maxApplicationHoldMs']<=35
        and report['firstFrameHoldMs']<=10 and report['tcpCountersValid'])
    with (root/'result.json').open('x') as stream:
        json.dump(report,stream,indent=2,allow_nan=False)
    return report


def execute(output, sample):
    import numpy as np
    private(output.parent)
    output.mkdir(mode=0o700)
    private(output)
    if (sha(HERE/'voice_transport.baseline.py')!=BASE_SHA or sha(HERE/'air_playout.py')!=PLAYER_SHA
            or sha(HERE/'voice_transport.candidate.py')!=CANDIDATE_SHA):
        raise ValueError('Baseline/player/candidate SHA differs')
    voice=load(HERE/'voice_transport.baseline.py','baseline_codec')
    reference=np.frombuffer(subprocess.check_output(['ffmpeg','-nostdin','-v','error','-i',str(sample),
        '-ar',str(RATE),'-ac','1','-f','s16le','-'],timeout=15),'<i2').astype(float)
    if not RATE//4<len(reference)<=RATE*1.6:
        raise ValueError('Expected a 0.25-1.6 second spoken sample')
    audio=2400*np.sin(2*np.pi*640*np.arange(SECONDS*RATE)/RATE)
    for at in POSITIONS:
        begin=round(at*RATE);audio[begin:begin+len(reference)]+=.5*reference
    pcm=audio.astype('<i2').tobytes()
    codec=voice.Opus(speech_budget=True);decoder=voice.Opus(speech_budget=True)
    try:
        packets=[codec.encode(pcm[i:i+1920]) for i in range(0,len(pcm),1920)]
        frames=[struct.pack('!H',len(p))+p for p in packets]
        expected_pcm=b''.join(decoder.decode(p) for p in packets)
    finally:
        codec.close();decoder.close()
    (output/'source.pcm').write_bytes(pcm)
    result={'schema':'altnet-tls-coalescing-native-v1','sourceCommit':'addd6f0e2c48a2958d5a8a9d67788a1d527b68d1',
            'sourceHashes':{n:sha(HERE/n) for n in ('voice_transport.baseline.py','voice_transport.candidate.py','air_playout.py')},
            'scope':'Private TLS loopback + native SHORT220 Pulse, no WAN or Session video-start-reserve claim',
            'cases':{},'completed':False,'passed':False}
    try:
        with tempfile.TemporaryDirectory(prefix='tls-',dir=output) as temp:
            tls=contexts(Path(temp))
            for jitter in (False,True):
                for variant in ('baseline','candidate'):
                    label=variant+('-jitter' if jitter else '-steady')
                    root=output/label;root.mkdir(mode=0o700)
                    result['cases'][label]=measure(root,HERE/f'voice_transport.{variant}.py',tls,
                                                   frames,expected_pcm,reference,jitter)
        result['comparisons']={}
        for mode in ('steady','jitter'):
            old,new=(result['cases'][v+'-'+mode] for v in ('baseline','candidate'))
            baseline_delays=[p['delayMs'] for p in old['speech']['phrases']]
            candidate_delays=[p['delayMs'] for p in new['speech']['phrases']]
            added=max(b-a for a,b in zip(baseline_delays,candidate_delays))
            reduction=1-new['tcp']['dataSegmentsOut']/max(1,old['tcp']['dataSegmentsOut'])
            result['comparisons'][mode]={'tcpDataSegmentReduction':reduction,
                'applicationWriteReduction':1-new['applicationWrites']/old['applicationWrites'],
                'maxAddedPhraseDelayMs':added,
                'passed':bool(old['passed'] and new['passed'] and reduction>=.30
                              and new['applicationWrites']<=.70*old['applicationWrites'] and added<=100)}
        result['completed']=True
        result['passed']=all(x['passed'] for x in result['comparisons'].values())
    finally:
        with (output/'summary.json').open('x') as stream:
            json.dump(result,stream,indent=2,allow_nan=False)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute',action='store_true')
    parser.add_argument('--artifacts',type=Path)
    parser.add_argument('--speech',type=Path,default=Path('/usr/share/sounds/alsa/Rear_Right.wav'))
    parser.add_argument('--player',nargs=2,metavar=('SINK','REPORT'))
    args=parser.parse_args()
    if args.player:
        player(args.player[0],Path(args.player[1]));return
    if not args.execute:
        print(json.dumps({'nativeExecuted':False,'expectedSeconds':110,'cases':4,
                          'dependencies':['python3-numpy','pulseaudio','pulseaudio-utils','ffmpeg','openssl','alsa-utils','libopus0']}))
        return
    if sys.platform!='linux' or not args.artifacts or not args.artifacts.is_absolute():
        raise SystemExit('Native execution requires Linux and absolute fresh artifacts path')
    os.umask(0o077)
    result=execute(args.artifacts,args.speech)
    print(json.dumps({'completed':result['completed'],'passed':result['passed'],
                      'comparisons':result.get('comparisons',{})}),flush=True)
    raise SystemExit(0 if result['passed'] else 1)


if __name__=='__main__':
    main()
