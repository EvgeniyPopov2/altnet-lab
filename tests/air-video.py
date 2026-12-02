"""Две конечные точки Эфира, настоящие TLS, Opus и видеокодек в отдельном netns Ubuntu."""
import argparse
import array
import asyncio
import base64
from collections import defaultdict, deque
import contextvars
from contextlib import contextmanager, ExitStack
import ctypes
import io
import json
import os
import time
from pathlib import Path
import runpy
import secrets
import ssl
import subprocess
import sys
import tempfile
import wave
from unittest.mock import patch

from PIL import Image

LINUX = Path(os.environ.get("ALTNET_TEST_LINUX",Path(__file__).resolve().parents[1]/"browser/tor-browser/linux"))
sys.path.insert(0,str(LINUX))
import voice_transport as voice
from contact_air import Lobby, SIGNAL_PORT, tls, write_packet

speaker = contextvars.ContextVar("speaker")
heard = {0:0,1:0}
playback = [[], []]
microphone = [[], []]
sent_packets=[defaultdict(deque),defaultdict(deque)]
sequence=[0,0]
deliveries=[[],[]]
quality_observations=[[],[]]


def observe_opus(stack):
    diagnostic=voice.media_diagnostic
    def record_quality(writer=None, *, event=None):
        if event and event.startswith("videoQ."):
            quality_observations[speaker.get()].append((time.monotonic(),event))
        return diagnostic(writer,event=event)
    stack.enter_context(patch.object(voice,"media_diagnostic",record_quality))
    encode,decode=voice.Opus.encode,voice.Opus.decode
    def sent(codec,pcm):
        packet=encode(codec,pcm)
        side=speaker.get()
        sequence[side]+=1
        sent_packets[side][packet].append((sequence[side],time.monotonic()))
        return packet
    def received(codec,packet):
        pcm=decode(codec,packet)
        side=speaker.get()
        pending=sent_packets[1-side]
        number,when=pending[packet].popleft()
        if not pending[packet]:
            del pending[packet]
        deliveries[side].append((time.monotonic(),when,number))
        return pcm
    stack.enter_context(patch.object(voice.Opus,"encode",sent))
    stack.enter_context(patch.object(voice.Opus,"decode",received))

class TestPulse:
    def __init__(self, playback=True):
        self.side = speaker.get()
        with wave.open("/usr/share/sounds/alsa/Front_Center.wav") as f:
            self.input = f.readframes(f.getnframes())
        self.pos = self.side * 9600

    async def read(self):
        await asyncio.sleep(.02)
        microphone[self.side].append(time.monotonic())
        if self.pos+1920 > len(self.input): self.pos=0
        pcm = self.input[self.pos:self.pos+1920]
        self.pos += 1920
        return pcm

    async def play(self, pcm, **_):
        playback[self.side].append(time.monotonic())
        if max(array.array("h",pcm))>100: heard[self.side] += 1

    def mute(self): pass
    def close(self): pass


async def until(check, seconds=8):
    async def poll():
        while not check(): await asyncio.sleep(.04)
    await asyncio.wait_for(poll(), seconds)


async def one(lobby, side, directory, address, interface):
    pair = directory/str(side)
    pair.mkdir()
    subprocess.run(["openssl","req","-x509","-newkey","ed25519","-nodes","-days","1",
                    "-subj","/CN=AirTest","-addext","basicConstraints=critical,CA:FALSE",
                    "-addext","keyUsage=critical,digitalSignature","-addext","extendedKeyUsage=serverAuth,clientAuth",
                    "-keyout",str(pair/"key"),"-out",str(pair/"cert")],check=True,capture_output=True)
    der = ssl.PEM_cert_to_DER_cert((pair/"cert").read_text())
    own = dict(id=secrets.token_hex(32),device=secrets.token_hex(32),name=f"Узел {side+1}",
               address=address,certificate=base64.b64encode(der).decode())
    lobby.me, lobby.pair, lobby.interface, lobby.endpoint = own, pair, interface, own
    lobby.session.noise.configure("balanced")
    return own, der


async def video_window(calls, peers, room, seconds):
    start=time.monotonic()
    streams=[[],[]]
    previous=[None,None]
    while time.monotonic()-start < seconds:
        for i,c in enumerate(calls):
            assert c.room==room and c.session.phase=="connected"
            sample=c.video.remote.get(peers[1-i][0]["id"])
            if sample and sample[0]!=previous[i] and sample[2]>=start:
                previous[i]=sample[0]
                with Image.open(io.BytesIO(sample[1])) as frame:
                    red,_,blue=frame.convert("RGB").getpixel((18,18))
                    assert blue>red+90 if i==0 else red>blue+90
                    streams[i].append((sample[2],frame.width))
        await asyncio.sleep(.012)
    result=[]
    for frames in streams:
        widths=[w for _,w in frames]
        times=[start,*(t for t,_ in frames),time.monotonic()]
        result.append({"widths":{str(w):widths.count(w) for w in sorted(set(widths))},
                       "maxFrameGapMs":round(1000*max(b-a for a,b in zip(times,times[1:]))),
                       "fps":round((len(frames)-1)/(frames[-1][0]-frames[0][0]),1) if len(frames)>1 else 0})
    return result


async def bandwidth_sweep(calls,peers,room,shape,delay,baseline,round_trip):
    from contextlib import nullcontext
    membership=[c.video.connection(peers[1-i][0]["id"]) for i,c in enumerate(calls)]
    checks=[]
    rendered=[{},{}]
    for stage,rate in (("free",None),("limited",95 if delay else 360),("restored",None)):
        with (shape(rate) if rate else nullcontext()):
            start=time.monotonic()
            before=heard.copy()
            await asyncio.sleep(12)
            results=await video_window(calls,peers,room,5)
            end=time.monotonic()
            for i,result in enumerate(results):
                times=[start,*(t for t in playback[i] if start<=t<=end),end]
                inputs=[start,*(t for t in microphone[1-i] if start<=t<=end),end]
                frames=[f for f in deliveries[i] if start<=f[0]<=end]
                assert len(frames)>1
                missed=sum(b[2]-a[2]-1 for a,b in zip(frames,frames[1:]))
                added=max((b[0]-a[0])-(b[1]-a[1]) for a,b in zip(frames,frames[1:]))
                result.update(pcmFps=round((len(times)-2)/(end-start),1),
                              missingOpusBlocks=missed,maxAddedGapMs=round(1000*added),
                              longestMicGapMs=round(1000*max(b-a for a,b in zip(inputs,inputs[1:]))),
                              gapAtSeconds=round(max(zip(times,times[1:]),key=lambda v:v[1]-v[0])[0]-start,2),
                              longestAudioGapMs=round(1000*max(b-a for a,b in zip(times,times[1:]))),
                              speechBlocks=heard[i]-before[i])
                if delay:
                    result["outgoingQualitySamples"]=[event for t,event in quality_observations[i] if start<=t<=end][-5:]
            print("Adaptive",stage,json.dumps(results),flush=True)
            for i,v in enumerate(results):
                assert calls[i].video.connection(peers[1-i][0]["id"]) is membership[i]
                # Report absolute gaps as well. On a delayed path allow one additional
                # round trip to react to the bandwidth step, relative to voice alone.
                budget=max(300,baseline[i]+round_trip) if delay else 300
                gap=v["maxAddedGapMs"] if delay else v["longestAudioGapMs"]
                checks.append((stage,i,"voice",v["missingOpusBlocks"]==0 and v["pcmFps"]>=43 and gap<=budget and v["speechBlocks"]>80))
                if delay:
                    rendered[i][stage]=sum(int(w)**2*n for w,n in v["widths"].items())
                    # The lowest camera cadence is one picture per second. A five-second
                    # receiver window may start or finish between pictures. Require
                    # distinct decoded pictures throughout it, including both edges.
                    checks.append((stage,i,"moving video",sum(v["widths"].values())>=4 and v["maxFrameGapMs"]<2500))
                elif rate:
                    checks.append((stage,i,"video",v["widths"].get("160",0)+v["widths"].get("320",0)>0 and v["fps"]<8))
                else:
                    checks.append((stage,i,"video",v["widths"].get("640",0)>=30 and v["fps"]>=8))
    if delay:
        for i,r in enumerate(rendered):
            checks.append(("sweep",i,"rendered pixels",min(r["free"],r["restored"])>1.2*r["limited"]))
    assert all(ok for _,_,_,ok in checks),[v[:3] for v in checks if not v[-1]]


async def scenario(ffmpeg, output, addresses, interface, cut=None, shape=None, delay=0):
    with tempfile.TemporaryDirectory() as path, patch.object(voice,"Pulse",TestPulse), ExitStack() as devices:
        observe_opus(devices)
        calls = [Lobby(voice),Lobby(voice)]
        peers = [await one(c,i,Path(path),addresses[i],interface) for i,c in enumerate(calls)]
        room = secrets.token_hex(32)
        captured = []
        try:
            for i, call in enumerate(calls):
                peer, der = peers[1-i]
                call.known = {peer["id"]:(peer,der)}
                call.server = await asyncio.start_server(call.receive, sock=call.bound(None,SIGNAL_PORT,True),
                                                          ssl=tls(call.pair,True,[der]))
                speaker.set(i)
                call.start(room,[v for v,_ in peers],peers[0][0]["id"])
            await until(lambda: all(c.session.phase=="connected" for c in calls),25)
            await until(lambda: min(heard.values())>8)
            baseline=[0,0]
            if delay:
                start=time.monotonic()
                await asyncio.sleep(8)
                for i,times in enumerate(playback):
                    samples=[t for t in times if t>=start]
                    baseline[i]=round(1000*max(b-a for a,b in zip(samples,samples[1:])))
                print("Voice-only maximum arrival gaps (ms):",baseline,flush=True)
            assert all(c.video.capture is None for c in calls)
            left,right = calls
            # Даже проверенный контакт не может показать видео в чужой комнате.
            r,w = await left.signal_stream(*peers[1])
            try:
                sent=time.monotonic()
                await write_packet(w,{"video":1,"room":secrets.token_hex(32)})
                assert await asyncio.wait_for(r.read(1),2)==b""
                round_trip=round(1000*(time.monotonic()-sent))
            finally: w.close()
            def source(device):
                color = {"video0":"red", "video1":"blue"}[device]
                return [ffmpeg,"-nostdin","-loglevel","error","-re","-f","lavfi","-i",
                          f"testsrc2=size=640x360:rate=15,drawbox=x=0:y=0:w=140:h=140:color={color}:t=fill"]
            devices.enter_context(patch.dict(left.video.start.__globals__, camera_args=source, camera_identity=lambda device:device))
            for i,call in enumerate(calls):
                speaker.set(i)
                await call.command("airCameraOn",{"room":room,"device":f"video{i}","resume":True})
                if i==0:
                    await until(lambda:bool(right.video.remote))
                    assert right.video.process is None
            before = heard.copy()
            for i,call in enumerate(calls):
                who = peers[1-i][0]["id"]
                await until(lambda: who in call.video.remote)
                serial,data,_ = call.video.remote[who]
                await until(lambda:call.video.remote.get(who,(0,))[0] != serial)
                shot = await call.command("airVideoFrames",{"room":room})
                jpeg = base64.b64decode(shot["frames"][who]["jpeg"], validate=True)
                rgb = Image.open(io.BytesIO(jpeg)).convert("RGB")
                assert rgb.size in ((160,90),(320,180),(640,360)) and jpeg != data
                red,_,blue = rgb.getpixel((20,20))
                assert (blue>red+120 if i==0 else red>blue+120)
                captured.append(len(jpeg))
                if output:
                    output.mkdir(parents=True,exist_ok=True)
                    (output/f"video-at-{i+1}.jpg").write_bytes(jpeg)
            await until(lambda:all(heard[i]-before[i]>=12 for i in heard))
            if shape:
                print("Authenticated signalling round trip (ms):",round_trip,flush=True)
                await bandwidth_sweep(calls,peers,room,shape,delay,baseline,round_trip)
            if cut:
                for cancel_right in (False,True):
                    with cut():
                        await until(lambda:all(c.session.phase=="waiting" for c in calls),25)
                        assert all(c.video.process is None and c.video.local is None for c in calls)
                        for c in calls:
                            status=await c.command("airVideoFrames",{"room":room})
                            assert status["reconnecting"] and not status["active"] and not status["frames"]
                        if cancel_right:
                            status=await right.command("airCameraOff",{"room":room})
                            assert not status["reconnecting"]
                    await until(lambda:all(c.session.phase=="connected" and c.room==room for c in calls),80)
                    before=heard.copy()
                    for c in calls:
                        await c.command("airVideoFrames",{"room":room})
                    await until(lambda:bool(right.video.remote) and (cancel_right or bool(left.video.remote)),20)
                    await until(lambda:all(heard[i]-before[i]>=15 for i in heard))
                    for i,c in enumerate(calls):
                        if i==0 and cancel_right:
                            assert not c.video.remote and right.video.process is None
                            continue
                        n,jpeg,_=c.video.remote[peers[1-i][0]["id"]]
                        red,_,blue=Image.open(io.BytesIO(jpeg)).convert("RGB").getpixel((20,20))
                        assert blue>red+120 if i==0 else red>blue+120
                        await until(lambda:c.video.remote.get(peers[1-i][0]["id"],(0,))[0]>n)
                    print("Media after partition: duplex audio, video", "one way after manual cancellation" if cancel_right else "both ways",flush=True)
                await right.command("airCameraOn",{"room":room,"device":"video1"})
            await right.command("airCameraOff",{"room":room})
            await until(lambda:not left.video.remote)
            assert left.video.process and right.video.process is None and right.video.remote
            await right.end()
            await until(lambda:left.video.process is None and not left.video.remote)
            assert left.video.local is None
            print("Distinct moving JPEGs decoded in both directions (bytes):",captured,
                  "; non-silent Opus frames at both speakers:",heard,
                  "; camera off and peer disconnect released devices.")
        finally:
            for c in calls:
                await c.shutdown()

@contextmanager
def yggdrasil_pair(delay=0):
    # Оба клиента в одном тестовом цикле событий. Каждый созданный TCP-сокет
    # остаётся в собственном namespace вместе со своим независимым Yggdrasil.
    with ExitStack() as stack:
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        def spawn(args, log=subprocess.DEVNULL):
            proc = subprocess.Popen(args, stdout=log, stderr=log)
            def reap():
                if proc.poll() is None: proc.terminate()
                try: proc.wait(timeout=3)
                except subprocess.TimeoutExpired: proc.kill(); proc.wait()
            stack.callback(reap)
            return proc
        nodes=[spawn(["unshare","-n","sleep","300"]) for _ in range(2)]
        def ns(i,*cmd):
            return ["nsenter","-t",str(nodes[i].pid),"-n","--",*cmd]
        nsfiles=[Path(f"/proc/{n.pid}/ns/net") for n in nodes]
        for _ in range(100):
            if len({os.readlink(p) for p in [*nsfiles,Path("/proc/self/ns/net")]})==3: break
            time.sleep(.02)
        else: raise RuntimeError("Не удалось разделить тестовые сети")
        subprocess.run(["ip","link","add","av0","type","veth","peer","name","av1"],check=True)
        addresses=[]
        configs=[]
        for i in range(2):
            dev=f"av{i}"
            subprocess.run(["ip","link","set",dev,"netns",str(nodes[i].pid)],check=True)
            for args in (["link","set","lo","up"],["addr","add",f"192.0.2.{i+1}/30","dev",dev],["link","set",dev,"up"]):
                subprocess.run(ns(i,"ip",*args),check=True)
            if delay:
                subprocess.run(ns(i,"tc","qdisc","add","dev",dev,"root","netem","delay",f"{delay}ms"),check=True)
            cfg=json.loads(subprocess.check_output(["yggdrasil","-genconf","-json"]))
            cfg.update(IfName="airtest0",AdminListen="unix://"+str(root/f"admin{i}.sock"),MulticastInterfaces=[],
                       Listen=["tcp://192.0.2.1:43811"] if i==0 else [],Peers=[] if i==0 else ["tcp://192.0.2.1:43811"])
            path=root/f"{i}.json"
            path.write_text(json.dumps(cfg))
            configs.append(path)
            addresses.append(subprocess.check_output(["yggdrasil","-useconffile",str(path),"-address"],text=True).strip())
        servers=[]
        def start_node(i):
            log=stack.enter_context((root/f"node{i}.log").open("wb"))
            servers.append(spawn(ns(i,"yggdrasil","-useconffile",str(configs[i])),log))
        def startup_error(message):
            for i,proc in enumerate(servers):
                tail=(root/f"node{i}.log").read_text(errors="replace").splitlines()[-12:]
                print(f"Test Yggdrasil {i} exit={proc.poll()}", *tail, sep="\n", flush=True)
            raise RuntimeError(message)
        start_node(0)
        for _ in range(100):
            if servers[0].poll() is not None:
                startup_error("Test Yggdrasil listener exited")
            sockets=subprocess.check_output(ns(0,"ss","-H","-ltn","sport","=",":43811"),text=True)
            if "192.0.2.1:43811" in sockets:
                break
            time.sleep(.1)
        else: startup_error("Test Yggdrasil listener did not open")
        start_node(1)
        def tunnel_stats(i):
            stats=json.loads(subprocess.check_output(ns(i,"ip","-s","-j","link","show","airtest0"),stderr=subprocess.DEVNULL))[0]
            stats=stats.get("stats64") or stats["stats"]
            return [stats[k]["bytes"] for k in ("rx","tx")]
        for _ in range(200):
            if any(proc.poll() is not None for proc in servers):
                startup_error("Test Yggdrasil exited before peering")
            try:
                if all(json.loads(subprocess.check_output(ns(i,"yggdrasilctl","-endpoint","unix://"+str(root/f"admin{i}.sock"),"-json","getpeers"),stderr=subprocess.DEVNULL))["peers"] for i in range(2)):
                    before=[tunnel_stats(i) for i in range(2)]
                    break
            except (OSError,ValueError,KeyError,subprocess.CalledProcessError): pass
            time.sleep(.15)
        else: startup_error("Тестовые Yggdrasil не соединились")
        home=stack.enter_context(open("/proc/self/ns/net","rb",buffering=0))
        handles=[stack.enter_context(open(p,"rb",buffering=0)) for p in nsfiles]
        libc=ctypes.CDLL(None,use_errno=True)
        original=voice.bound_socket
        def switch(fd):
            if libc.setns(fd,0): raise OSError(ctypes.get_errno(),"setns")
        def bound(route,listening):
            index=addresses.index(route["source"])
            switch(handles[index].fileno())
            try: return original(route,listening)
            finally: switch(home.fileno())
        @contextmanager
        def cut():
            # Только трафик TUN внутри первого одноразового пространства имён.
            with ExitStack() as rules:
                for chain,direction in (("INPUT","-i"),("OUTPUT","-o")):
                    rule=[chain,direction,"airtest0","-j","DROP"]
                    subprocess.run(ns(0,"ip6tables","-I",*rule),check=True)
                    rules.callback(subprocess.run,ns(0,"ip6tables","-D",*rule),check=True)
                yield
        with patch.object(voice,"bound_socket",bound):
            @contextmanager
            def shape(rate):
                with ExitStack() as rules:
                    for i in range(2):
                        dev=f"av{i}"
                        if delay:
                            queue=ns(i,"tc","qdisc","change","dev",dev,"root","netem","delay",f"{delay}ms")
                            subprocess.run([*queue,"rate",f"{rate}kbit","limit","48"],check=True)
                            rules.callback(subprocess.run,[*queue,"rate","10gbit","limit","1000"],check=True)
                        else:
                            subprocess.run(ns(i,"tc","qdisc","add","dev",dev,"root","tbf","rate",f"{rate}kbit",
                                              "burst","3000","latency","100ms"),check=True)
                            rules.callback(subprocess.run,ns(i,"tc","qdisc","del","dev",dev,"root"),check=True)
                    yield
            yield addresses,"airtest0",cut,shape
        after=[tunnel_stats(i) for i in range(2)]
        delta=[[a-b for a,b in zip(end,start)] for end,start in zip(after,before)]
        assert min(min(pair) for pair in delta)>10000,delta
        print("Independent Yggdrasil TUN RX/TX byte increments:",delta)


if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ffmpeg",default="/usr/bin/ffmpeg")
    ap.add_argument("--write-images",type=Path)
    ap.add_argument("--mesh",action="store_true",help="Два настоящих узла Yggdrasil с отдельными TUN")
    ap.add_argument("--delay-ms",type=int,choices=range(0,1001),metavar="0..1000",default=0,help="Дополнительная задержка в каждом направлении")
    ap.add_argument("--sweep-only",action="store_true",help="Проверить изменение полосы без полного обрыва")
    args=ap.parse_args()
    # Меняем только новый namespace, никогда не трогаем маршруты хоста.
    if os.readlink("/proc/self/ns/net")==os.readlink("/proc/1/ns/net"):
        sys.exit("Запустите тест через unshare -n.")
    if args.mesh:
        with yggdrasil_pair(args.delay_ms) as (addresses, interface, cut, shape):
            asyncio.run(scenario(args.ffmpeg,args.write_images,addresses,interface,None if args.sweep_only else cut,shape,args.delay_ms))
    else:
        subprocess.run(["ip","link","set","lo","up"],check=True)
        addresses=["201:db8::1","201:db8::2"]
        for address in addresses:
            subprocess.run(["ip","-6","addr","add",address+"/128","dev","lo","nodad"],check=True)
        asyncio.run(scenario(args.ffmpeg,args.write_images,addresses,"lo"))
