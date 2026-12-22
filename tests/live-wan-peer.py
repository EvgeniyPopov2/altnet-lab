"""Одноразовый участник стенда. Для показа используются штатные команды клиента."""
import asyncio
import base64
import hashlib
import json
import math
import os
from pathlib import Path
import secrets
import struct
import sys
import time
import traceback
from types import SimpleNamespace

import av
import contact_air as air
import voice_transport as voice

clock=time.monotonic
LIVE="c123456789012345:123"


def transit(edge):
    # Один снимок в секунду, без билетов, идентификаторов и адресов.
    f=edge.flight
    if not f:return []
    rtt,retries,waiting=f.tcp or (-.001,-1,-1)
    now=clock()
    peak=max((delay for _,_,delay in f.arrivals),default=0.)
    oldest=now-f.pending[0][0] if f.pending else 0.
    return [round(1000*edge.rtt),round(1000*peak),round(1000*oldest),
            round(1000*rtt),retries,waiting,len(f.pending),f.bytes,f.paced,round(1000*f.max_drain)]


class Peer:
    def __init__(self,role,device=None):
        assert __debug__ and role in ("Host","Relay","Viewer")
        assert Path.cwd().parent==Path("/dev/shm") and Path(os.environ["HOME"])==Path.cwd()
        self.role=role
        self.client=c=air.Lobby(voice)
        c.next_bridge_lease=float("inf")
        c.me=dict(c.address(device or secrets.token_hex(32)),id=secrets.token_hex(32),name=role)
        self.live=c.live
        self.frames=[]
        self.sound=[]
        self.process=self.poller=None
        self.options=dict(live=LIVE,source="screen",format="720p30",accelerate=True,distributed=True)
        self.promoted=None
        self.promotions=0
        self.max_branches=0
        self.trace=[]
        self.next_trace=0
        tone=struct.pack("<960h",*(int(5900*math.sin(2*math.pi*550*i/48000)) for i in range(960)))
        class TestAudio:
            def __init__(this,playback=True):
                this.deadline=0
            async def read(this):
                this.deadline=max(clock(),this.deadline+.02)
                await asyncio.sleep(max(0,this.deadline-clock()))
                return tone
            async def play(this,data):
                if max(memoryview(data).cast("h"))>300:
                    self.sound.append(clock())
            def mute(this):this.deadline=0
            def close(this):pass
        voice.Pulse=TestAudio

    async def start(self,group):
        c=self.client
        assert group[0]["name"]=="Host" and len({p["id"] for p in group})==len(group)
        c.known={p["id"]:air.member(p) for p in group if p!=c.me}
        if self.role!="Viewer":
            c.server=await asyncio.start_server(c.receive,sock=c.bound(None,air.SIGNAL_PORT,True),
                ssl=air.tls(c.pair,True,[d for _,d in c.known.values()]),ssl_handshake_timeout=3,
                limit=air.LIMIT+4,backlog=12)
        self.allow=[dict(id=v["id"],device=v["device"],epoch=123) for v in group[1:]]
        self.host=group[0]["id"]
        self.order=[p["id"] for p in group]
        self.relays={p["id"] for p in group if p["name"]=="Relay"}
        self.viewers={p["id"] for p in group if p["name"]=="Viewer"}
        self.poller=asyncio.create_task(self.poll())
        if self.role=="Host":
            os.mkfifo("source.y4m")
            self.process=await asyncio.create_subprocess_exec("/usr/bin/ffmpeg","-nostdin","-v","error",
                "-y","-re","-f","lavfi","-i","testsrc2=size=1280x720:rate=30","-f","yuv4mpegpipe","source.y4m")
            async def source():return "yuv4mpegpipe","source.y4m",{}
            self.live.input=source
            import network_store as store
            store.STATE=Path.cwd()/"policy"
            with store.policy_lock(store.STATE):
                store.monthly(store.STATE,c.me["id"],change=dict(mode="normal",limitMiB=128))
            c.sync=SimpleNamespace(copies=SimpleNamespace(window=store.TransferWindow(c.me["id"])))
            try:
                await c.command("airTrackOpen",dict(self.options,action="host",allow=self.allow))
            finally:
                c.sync=None
            await self.wait(lambda:self.frames,15)
            assert self.live.mic is None
            await c.command("airTrackOpen",dict(live=LIVE,action="mic"))
        else:
            self.device=group[0]["device"]
            await self.watch()
        loaded=Path(self.live.network.offer.__code__.co_filename)
        player=Path(self.live.play.__code__.co_filename)
        assert player.parent==loaded.parent
        return [hashlib.sha256(f.read_bytes()).hexdigest() for f in (loaded,player)]

    async def watch(self):
        import network_store as store
        c=self.client
        helper=self.role=="Relay"
        store.STATE=Path.cwd()/"policy"
        window=store.TransferWindow(c.me["id"])
        # У посредника ровно одна выдача. Сначала оба обслуживают зрителя A,
        # затем дополнительное место должно освободиться для зрителя B.
        with store.policy_lock(store.STATE):
            store.monthly(store.STATE,c.me["id"],change=dict(mode="normal",limitMiB=0,
                          sendMiB=31 if helper else 0,receiveMiB=128))
        c.sync=SimpleNamespace(copies=SimpleNamespace(window=window))
        try:
            await c.command("airTrackOpen",dict(self.options,action="watch",host=self.host,
                            device=self.device,slots=2 if helper else 0,only=helper))
        finally:
            c.sync=None
        if helper:
            await self.wait(lambda:self.live.network.rx and self.live.network.allowance.slots==1,20)
            assert not self.live.network.rx.aead and self.live.network.playout is None
        return True

    async def paired(self):
        net=self.live.network
        await self.wait(lambda:len(net.twins)==1 and
                        all(net.members[i].paired==ticket for i,(_,ticket) in net.twins.items()),20)
        who,=net.twins
        def distributed():
            pair=net.splits.get(who)
            return (pair and pair.issued==pair.goal and sum(pair.goal)==255 and
                    all(any(v<255 for v in edge.layer_share.values()) for edge in net.outputs.values()))
        await self.wait(distributed,24)
        assert set(net.outputs)==self.relays=={net.routes[who],net.twins[who][0]}
        assert net.spares[who]==self.host
        self.before_test=net.preventive
        return self.order.index(net.routes[who])

    def distribution(self):
        net=self.live.network
        assert self.role=="Host" and set(net.outputs)==self.relays
        edges=list(net.outputs.values())
        return dict(videoQueued=sum(e.video_sent for e in edges),
                    videoSaved=sum(e.video_skipped for e in edges),
                    skipped=[e.frames_skipped for e in edges],audio=[e.audio_sent for e in edges])

    async def poll(self):
        decoder=av.CodecContext.create("vp8","r")
        decoder.thread_count=2
        while True:
            if self.live.active:
                reply=await self.client.command("airTrackPoll",dict(live=LIVE,allow=self.allow))
                assert not reply["error"]
                route=reply["relay"]
                self.max_branches=max(self.max_branches,route["branches"])
                if clock()>=self.next_trace:
                    self.next_trace=clock()+1
                    net=self.live.network
                    edges=[[e.mask,len(e.frames),int(e.slow>clock()),len(e.tasks)] for e in net.outputs.values()]
                    self.trace.append([net.selected,len(self.frames),len(self.sound),round(net.delivery.lag*1000),
                                       round(net.delivery.rate/1000),edges,
                                       route["prepared"],route["preventive"],route["alarms"],
                                       [transit(e) for e in net.outputs.values()],net.priority_updates,
                                       [[m.fps,m.kbps,int(m.hearing),m.quality.quality.level,
                                         int(bool(m.return_ip)),int(m.quality.pressure>clock())]
                                        for m in net.members.values() if m.view],
                                       [[e.flight.limit,e.flight.capacity,int(bool(e.flight.probe)),
                                         round(1000*(e.flight.base or 0)),int(e.slow>clock())] if e.flight else []
                                        for e in net.outputs.values()],int(net.since>clock()),
                                       [[int(m.distant),m.quality.limit,int(m.quality.cooldown>clock()),
                                         int(m.quality.healthy is not None),
                                         round(1000*(clock()-m.quality.quality.last_pressure)),
                                         int(bool(e and e.credit_wait is not None)),
                                         int(bool(e and e.next_window)),
                                         int(bool(e and e.flight and e.flight.blocked_until>clock()))]
                                        for i,m in net.members.items() if m.view
                                        for e in [net.outputs.get(i)]]])
                    self.trace=self.trace[-70:]
                if route["switched"]>self.promotions:
                    self.promotions=route["switched"]
                    self.promoted=clock()
                for packet in reply["frames"]:
                    for frame in decoder.decode(av.Packet(base64.b64decode(packet["data"]))):
                        self.frames.append((clock(),frame.height))
            await asyncio.sleep(.018)

    async def wait(self,condition,timeout):
        until=clock()+timeout
        while not condition():
            assert self.live.active and not self.poller.done()
            if clock()>until:raise TimeoutError()
            await asyncio.sleep(.04)

    def verify_tree(self,direct):
        net=self.live.network
        if not direct:
            assert set(net.outputs)==self.relays and set(net.spares)==self.viewers
            assert {net.routes[i] for i in self.viewers}==self.relays
            assert net.status()["relay"]["prepared"]==2
        else:
            assert set(net.outputs)==set(net.members)==self.viewers
            assert all(net.routes[i]==self.host for i in self.viewers)
        assert all(set(e.tasks)=={"audio","video"} for e in net.outputs.values())
        # Состояние ведущего на момент сверки, без идентификаторов и билетов.
        return dict(branches=len(net.outputs),maxBranches=self.max_branches,direct=direct,
                    prepared=net.status()["relay"]["prepared"],preventive=net.preventive,alarms=net.alarms)

    async def cut(self,delay):
        assert self.role=="Relay" and 0<delay<=5
        await asyncio.sleep(delay)
        net=self.live.network
        assert len(net.outputs)==1 and net.rx and not net.rx.aead and not self.frames and not self.sound
        assert net.delivery.rate and set(next(iter(net.outputs.values())).tasks)=={"video","audio"}
        mark=time.monotonic_ns()
        await self.client.command("airTrackStop",dict(live=LIVE))
        assert not self.live.active
        return dict(at=mark,blind=True)

    async def close(self):
        if self.poller:
            self.poller.cancel()
            await asyncio.gather(self.poller,return_exceptions=True)
        await self.client.shutdown()
        if self.process and self.process.returncode is None:
            self.process.kill()
            await self.process.wait()


async def actor():
    client=None
    try:
        while line:=await asyncio.to_thread(sys.stdin.readline):
            try:
                q=json.loads(line)
                op=q["op"]
                if op=="init":
                    assert not client
                    client=Peer(q["role"])
                    result=client.client.me
                elif op=="start":result=await client.start(q["group"])
                elif op=="distribution":result=client.distribution()
                elif op=="paired":result=await client.paired()
                elif op=="proactive":
                    net=client.live.network
                    assert client.role=="Host" and client.relays <= net.members.keys()
                    assert len(net.outputs)==1 and not net.twins
                    viewer,=client.viewers & net.members.keys()
                    slow,=client.relays-{net.routes[viewer]}
                    assert (viewer,slow) in net.avoid
                    result=dict(switched=net.preventive-client.before_test,earlier=client.before_test,
                                helpers=len(client.relays),slowNode=client.order.index(slow)+1)
                elif op=="resume":
                    assert client.role=="Relay" and not client.live.active
                    result=await client.watch()
                elif op=="sealed":
                    net=client.live.network
                    assert client.role=="Relay" and len(net.outputs)==1 and net.rx
                    edge,=net.outputs.values()
                    assert not net.rx.aead and not client.frames and not client.sound
                    result=edge.audio_sent>0 and edge.video_sent>0 and set(edge.tasks)=={"audio","video"}
                elif op=="screen":
                    assert client.role=="Viewer" and q["seconds"]==30
                    net=client.live.network
                    present=net.present
                    numbers=[]
                    def capture(record,fields,last,now):
                        present(record,fields,last,now)
                        if fields[1]==5 and clock()<=start+q["seconds"]:numbers.append(fields[2])
                    net.present=capture
                    switches=net.switches
                    start=clock()
                    try:
                        await asyncio.sleep(q["seconds"])
                    finally:
                        net.present=present
                    end=start+q["seconds"]
                    def gap(events):
                        points=[start,*events,end]
                        return round(1000*max(b-a for a,b in zip(points,points[1:])))
                    frames=[(t,h) for t,h in client.frames if start<t<=end]
                    audio=[t for t in client.sound if start<t<=end]
                    assert net.upstream[0] in client.relays and len(net.primed)==2 and not client.poller.done()
                    assert numbers and all(y>x for x,y in zip(numbers,numbers[1:]))
                    ga,gv=gap(audio),gap(t for t,_ in frames)
                    pl=net.playout
                    result=dict(dropped=pl.drops,peakBytes=pl.peak_bytes,peakWaitMs=pl.max_wait,
                                steady=[30,len(frames),sum(h==720 for t,h in frames),frames[-1][1],
                                       len(audio),ga,gv],switches=net.switches-switches,
                                opus=len(numbers),missing=numbers[-1]-numbers[0]+1-len(numbers),gapAudio=ga,gapVideo=gv)
                elif op=="tree":result=client.verify_tree(q["direct"])
                elif op=="trace":result=client.trace
                elif op=="clock":result=time.monotonic_ns()
                elif op=="cut":result=await client.cut((q["at"]-time.monotonic_ns())/1e9)
                else:raise ValueError()
            except Exception as exc:
                result=dict(error=type(exc).__name__,lines=[x.lineno for x in traceback.extract_tb(exc.__traceback__)])
            print(json.dumps(result),flush=True)
    finally:
        if client:await client.close()


if __name__=="__main__":asyncio.run(actor())
