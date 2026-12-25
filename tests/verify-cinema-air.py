"""Изолированная проверка установленного «Эфира» в зале. Только на трёх ВМ стенда.
Сигналы и медиа идут через tun0 между одноразовыми участниками. Координатор
передаёт публичные карточки стенда и моделирует проверенные правила интерфейса.
Физические микрофоны, камеры, динамики и личные учётные записи не используются.
"""
from pathlib import Path
from contextlib import ExitStack, closing
import json
import re
import runpy
import sys
import time
import tempfile

test = runpy.run_path(str(Path(__file__).with_name("verify-network-names.py")))
run = test["run"]
actor = test["intro"] + r"""
import asyncio, math, secrets, struct, traceback, subprocess, io
from PIL import Image
from types import SimpleNamespace
os.environ.update(HOME=os.getcwd(),TMPDIR=os.getcwd(),XDG_DATA_HOME=os.getcwd())
import voice_transport as voice, contact_air as air
clock=time.monotonic
sound={}
ingress={}
captured=[]
packet_received=voice.Meter.packet_received
def received(self):
    ingress.setdefault(self.identity,[]).append(clock())
    packet_received(self)
voice.Meter.packet_received=received
class Tone:
    def __init__(self,playback=True):
        self.deadline=0
    async def read(self):
        self.deadline=max(clock(),self.deadline+.02)
        await asyncio.sleep(max(0,self.deadline-clock()))
        captured.append(clock())
        return wave
    async def play(self,data):
        if max(memoryview(data).cast('h'))>300:
            sound.setdefault(self.who,[]).append(clock())
    def mute(self):self.deadline=0
    def close(self):pass

voice.Pulse=Tone
receive=voice.Session.receive
async def meter(self,reader,codec,level,output,*args,**kwargs):
    output.who=level.identity
    return await receive(self,reader,codec,level,output,*args,**kwargs)
voice.Session.receive=meter
# Keep references only to the writers of this test actor. No host routing changes.
writers=set()
transmit=voice.Room.transmit
async def observe(self,writer,*args,**kwargs):
    writers.add(writer)
    try:return await transmit(self,writer,*args,**kwargs)
    finally:writers.discard(writer)
voice.Room.transmit=observe
air.video_module['Video'].start.__globals__['camera_args']=lambda selected:[
    '/usr/bin/ffmpeg','-nostdin','-v','error','-re','-f','lavfi','-i','testsrc2=size=640x360:rate=15']
async def wait(test,limit=20):
    end=clock()+limit
    while not test():
        assert clock()<end
        await asyncio.sleep(.05)

async def main():
    global wave
    client=air.Lobby(voice)
    client.next_bridge_lease=float('inf')
    policy=None
    def rules(masks):
        return {'key':'c123456789012345:123','host':ids[0],'seats':dict(zip(ids,masks))}
    async def renew():
        while True:
            if policy and client.room:
                await client.command('airPoll',{'cinema':policy})
            await asyncio.sleep(.65)
    pulse=asyncio.create_task(renew())
    async def step(q):
        global wave
        nonlocal policy,ids,peers,idx
        op=q["op"]
        if op=='new':
            idx=q['i']
            wave=struct.pack('<960h',*(int(5900*math.sin(2*math.pi*(400+idx*150)*n/48000)) for n in range(960)))
            client.me=dict(client.address(secrets.token_hex(32)),id=secrets.token_hex(32),name="Hall "+str(idx+1))
            return client.me
        if op=='prepare':
            subprocess.run(['/usr/bin/ffmpeg','-nostdin','-v','error','-f','lavfi','-i','testsrc2=size=1280x720:rate=30',
                '-f','lavfi','-i','sine=sample_rate=48000:frequency=880','-t',str(q['seconds']),'-filter_threads','1',
                '-c:v','libvpx','-threads','2','-deadline','realtime','-cpu-used','8','-b:v','1900k','-c:a','libopus',
                '-map_metadata','-1','test.webm'],check=True,timeout=100)
        elif op=='setup':
            peers=q['group']
            ids=[p['id'] for p in peers]
            client.known={v['id']:air.member(v) for v in peers if v!=client.me}
            client.server=await asyncio.start_server(client.receive,sock=client.bound(None,air.SIGNAL_PORT,True),
                ssl=air.tls(client.pair,True,[d for _,d in client.known.values()]),
                ssl_handshake_timeout=3,limit=air.LIMIT+4,backlog=8)
            policy=rules([3,1,2])
        elif op=='join':
            if not idx:
                # Только запись уведомления офлайн и адресная книга заменены тестовыми данными.
                client.sync=SimpleNamespace(notify=lambda *_:None,copies=None,next_update=lambda:None,
                    missed=lambda:[],network=SimpleNamespace(pending=lambda:[]))
                try:
                    await client.command('airCreate',dict(contacts=ids[1:],cards=['host','one','two'],cinema=policy))
                finally:client.sync=None
            else:
                await wait(lambda:client.pending)
                offer=next(iter(client.pending))
                assert client.pending[offer][5]==policy["key"]
                wrong=dict(room=offer,members=peers)
                try:await client.command('airAccept',wrong)
                except ValueError:pass
                else:raise AssertionError()
                await client.command('airAccept',dict(**wrong,cinema=policy))
            await wait(lambda:len(client.session.state().get('participants',[]))==2)
            assert client.session.muted and not client.video.capture
        elif op=='show':
            if idx!=2:await client.command('airMute',dict(muted=False))
            if idx==2:await client.command('airCameraOn',dict(room=client.room))
            if idx:
                try:
                    if idx==2:await client.command('airMute',dict(muted=False))
                    else:await client.command('airCameraOn',dict(room=client.room))
                except ValueError:pass
                else:raise AssertionError()
        elif op=='ready':
            t0=clock()
            expected=set(q['expect'])-{idx}
            while expected-{ids.index(k) for k in client.video.remote} and clock()-t0<10:
                await asyncio.sleep(.05)
            return dict(camera=bool(client.video.capture),local=bool(client.video.local),received=len(client.video.remote),
                cameraError=bool(client.video.error),startedMs=round((clock()-t0)*1000),writers=len(client.video.writers))
        elif op=='sample':
            movie=await asyncio.create_subprocess_exec('/usr/bin/ffmpeg','-v','error','-nostdin','-threads','2',
                '-protocol_whitelist','file','-re','-f','matroska','-i','test.webm','-t',str(q['seconds']),'-map','0:v','-map','0:a','-vsync','0',
                '-progress','pipe:1','-f','null','-',stdout=asyncio.subprocess.PIPE)
            try:
                sound.clear()
                ingress.clear()
                captured.clear()
                visual={}
                sizes={}
                at=previous=clock()
                loop_gap=0
                while clock()-at<q['seconds']:
                    now=clock()
                    loop_gap=max(loop_gap,now-previous)
                    previous=now
                    if pulse.done():pulse.result()
                    for who,(serial,jpeg,stamp) in client.video.remote.copy().items():
                        seen=visual.setdefault(who,{})
                        if stamp>=at and serial not in seen:
                            seen[serial]=stamp
                            with Image.open(io.BytesIO(jpeg)) as image:
                                size="%dx%d"%image.size
                                if len(seen)%15==1:image.load()
                            dist=sizes.setdefault(who,{})
                            dist[size]=dist.get(size,0)+1
                    await asyncio.sleep(.012)
                loop_gap=max(loop_gap,clock()-previous)
                progress,_=await asyncio.wait_for(movie.communicate(),12)
                elapsed=clock()-at
                assert movie.returncode==0
                movie_frames=int(progress.rsplit(b'frame=',1)[1].splitlines()[0])
                end=at+q['seconds']
                def stats(t):
                    values=[s for s in t if s<=end]
                    times=[at,*values,end]
                    gaps=sorted(b-a for a,b in zip(times,times[1:]))
                    return dict(frames=len(values),fps=round(len(values)/q['seconds'],1),
                        gapMs=round(1000*max(gaps)),p95Ms=round(1000*gaps[int(.95*(len(gaps)-1))]))
                return dict(voice={str(ids.index(k)+1):stats(t) for k,t in sound.items() if t},
                    video={str(ids.index(k)+1):dict(**stats(t.values()),sizes=sizes.get(k,{})) for k,t in visual.items()},
                    packets={str(ids.index(k)+1):stats(t) for k,t in ingress.items() if t},
                    capture=stats(captured),loopGapMs=round(1000*loop_gap),
                    peers=len(client.session.state().get('participants',[])),film=movie_frames,elapsed=round(elapsed,2),
                    local=bool(client.video.local),cameraError=bool(client.video.error),
                    cameraStoppedByDisconnect=client.video.error.startswith("Связь с участником"))
            finally:
                if movie.returncode is None:
                    movie.kill()
                    await movie.wait()
        elif op=='revoke':
            policy=rules([3,0,0])
            await client.command('airPoll',dict(cinema=policy))
            if idx:assert client.session.muted and not client.video.capture
            assert not client.video.remote
        elif op=='grant':
            policy=rules([3,3,3])
            await client.command('airPoll',dict(cinema=policy))
            if idx:assert client.session.muted and not client.video.capture
        elif op=='all':
            await client.command('airMute',dict(muted=False))
            if idx!=1:await client.command('airCameraOn',dict(room=client.room))
        elif op=='disconnect':
            original=client.room
            assert original and len(writers)==2 and len(client.session.room.members)==2
            before=set(writers)
            started=clock()
            if idx==1:
                for writer in before:writer.transport.abort()
            await wait(lambda:not writers.intersection(before) if idx==1 else not before.issubset(writers))
            await wait(lambda:len(client.session.room.members)==2 and len(writers)==2)
            assert client.room==original and not client.session.muted
            # Camera recovery was never requested in this room.
            assert not client.video.capture
            sound.clear()
            await wait(lambda:all(len(sound.get(who,()))>=25 for who in ids if who!=ids[idx]))
            assert not client.video.capture and not client.video.resume_until
            # Measure from the abort on node2 to the first non-silent playout
            # from each peer after both sockets are back. No clock sync needed.
            both=round(1000*(max(sound[who][0] for who in ids if who!=ids[idx])-started))
            return dict(replaced=len(before-writers),roomKept=True,cameraOff=True,voices=2,
                        bothVoicesMs=both if idx==1 else None)
        elif op=='timeout':
            policy=None
            await wait(lambda:not client.seats,10)
            assert client.session.muted and not client.video.capture
            # A stalled teardown must fail the test and leave a useful stack trace.
            leave=asyncio.create_task(client.command('airPoll',{}))
            done,_=await asyncio.wait([leave],timeout=8)
            if leave not in done:
                print(json.dumps(dict(error="leave-timeout",
                    where=sorted({f.f_lineno for job in asyncio.all_tasks() for f in job.get_stack()
                                  if f.f_code.co_filename.endswith(("voice_transport.py","contact_air.py"))}))),flush=True)
                os._exit(2)
            leave.result()
            assert not client.room
        else:raise ValueError()
        return True
    idx=ids=peers=None
    try:
        while line:=await asyncio.to_thread(sys.stdin.readline):
            try:reply=await step(json.loads(line))
            except Exception as e:
                reply=dict(error=type(e).__name__,where=[f.lineno for f in traceback.extract_tb(e.__traceback__)])
            print(json.dumps(reply),flush=True)
    finally:
        pulse.cancel()
        await asyncio.gather(pulse,return_exceptions=True)
        await client.shutdown()
asyncio.run(main())
"""

def main(out, long=False, disconnect=False, candidate=False):
    script = actor
    if candidate:
        import base64, zlib
        native = Path(__file__).resolve().parents[1]/"browser/tor-browser/linux"
        bootstrap = ["import base64,zlib"]
        for filename, module in (("voice_transport.py","voice"),("contact_air.py","air")):
            encoded = base64.b64encode(zlib.compress((native/filename).read_bytes())).decode("ascii")
            bootstrap.append(f"exec(compile(zlib.decompress(base64.b64decode('{encoded}')), "
                             f"'candidate/{filename}', 'exec'), {module}.__dict__)")
        assert script.count("clock=time.monotonic")==1
        script = script.replace("clock=time.monotonic", "\n".join([*bootstrap,"clock=time.monotonic"]))
    length = 30 if long else 10
    manifest = json.loads((out/"manifest.json").read_text())
    report = out/("cinema-air-disconnect.json" if disconnect else "cinema-air-long.json" if long else "cinema-air.json")
    assert __debug__ and not report.exists()
    with tempfile.TemporaryDirectory(dir=out) as d:
        node = "node-v24.13.0-linux-x64.tar.xz"
        (Path(d)/node).hardlink_to(out/node)
        test["lab"]["prepare"](Path(d))
    with ExitStack() as stack:
        agents = []
        for i in (1, 2, 3):
            c = stack.enter_context(closing(test["ssh"](i)))
            assert run(c, "hostname;cat /opt/altnet-browser/BUILD-SHA256").splitlines() == [
                "node"+str(i), manifest["package"]]
            assert not run(c, "ss -6Htnl 'sport >= :17910 and sport <= :17913'")
            home = run(c, "umask 077; mktemp -d /dev/shm/altnet-names.XXXXXXXX")
            assert re.fullmatch('/dev/shm/altnet-names[.][a-zA-Z0-9]{8}', home)
            stack.callback(test["cleanup"], c, home)
            agents.append(test["Agent"](stack, c, home, script))
        def all_nodes(op, **data):
            print(op, flush=True)
            for i, a in enumerate(agents):
                a.send(dict(op=op, i=i, **data))
            replies = [a.read() for a in agents]
            for i, r in enumerate(replies):
                if isinstance(r,dict) and 'error' in r:
                    raise RuntimeError(i+1, r["error"], r["where"])
            return replies
        group = all_nodes("new")
        all_nodes("prepare", seconds=length)
        runpy.run_path(str(Path(__file__).with_name("platform_gate.py")))["ready"]("air")
        all_nodes("setup", group=group)
        all_nodes("join")
        all_nodes("show")
        ready = all_nodes("ready", expect=[2])
        print(ready, flush=True)
        time.sleep(2)
        limited = all_nodes("sample", seconds=6)
        print("Open", limited, flush=True)
        all_nodes("revoke")
        all_nodes("grant")
        all_nodes("all")
        full = all_nodes("ready", expect=[0,2])
        print(full, flush=True)
        time.sleep(3)
        together = all_nodes("sample", seconds=length)
        print("Together", together, flush=True)
        recovery = []
        if disconnect:
            for attempt in range(2):
                checks = all_nodes("disconnect")
                assert [r["replaced"] for r in checks] == [1, 2, 1]
                all_nodes("all")
                all_nodes("ready", expect=[0, 2])
                time.sleep(2)
                sample = all_nodes("sample", seconds=6)
                recovery.append(dict(checks=checks, sample=sample))
        rounds = [(limited,{"1","2"},{"3"}),(together,{"1","2","3"},{"1","3"})]
        rounds.extend((v["sample"],{"1","2","3"},{"1","3"}) for v in recovery)
        # Сохраняем измерения и при провале строгого критерия качества.
        (out/(report.stem+"-measurements.json")).write_text(json.dumps(
            dict(candidate=candidate,limited=limited,together=together,recovery=recovery),indent=2))
        all_nodes("timeout")
        for sample, microphones, cameras in rounds:
            for i, r in enumerate(sample, 1):
                assert r["peers"]==2 and r["film"]==(length*30 if sample is together else 180)
                assert set(r["voice"])==microphones-{str(i)} and set(r["video"])==cameras-{str(i)}
                assert all(x["fps"]>45 and x["gapMs"]<250 for x in r["voice"].values())
                assert all(sum(x["sizes"].values())==x["frames"]>3 for x in r["video"].values())
    report.write_text(json.dumps(dict(package=manifest["package"], candidate=candidate, synthetic=True, network="Yggdrasil",
        film="720p30 vp8/opus, ffmpeg decode",openWarmup=ready,fullWarmup=full,
        defaultMuted=True, deniedCapture=True, revoke=True, grantDoesNotCapture=True, timeout=True,
        limited=limited, together=together, recovery=recovery),indent=2))
    print("Cinema air ok", flush=True)

if __name__=="__main__":
    assert sys.argv[2:] in ([],["--long"],["--disconnect"],["--disconnect","--candidate"])
    main(Path(sys.argv[1]).resolve(),"--long" in sys.argv,"--disconnect" in sys.argv,"--candidate" in sys.argv)
