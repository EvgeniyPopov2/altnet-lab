"""Изолированная проверка установленного прямого эфира с двумя зрителями. Только на трёх ВМ стенда.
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
import asyncio, math, secrets, struct, traceback, subprocess, hashlib
import av, base64
os.environ.update(HOME=os.getcwd(),TMPDIR=os.getcwd(),XDG_DATA_HOME=os.getcwd())
from types import SimpleNamespace
from pathlib import Path
import voice_transport as voice, contact_air as air
import network_store as store
store.STATE=Path(os.getcwd())/'test-policy'
clock=time.monotonic
sound={}
packets=[]
frozen=False
class Meter(voice.Opus):
    def encode(self,pcm):
        packet=super().encode(pcm)
        packets.append(packet)
        return packet
    def decode(self,packet):
        pcm=super().decode(packet)
        packets.append(packet)
        return pcm
voice.Opus=Meter
class Tone:
    def __init__(self,playback=True):
        self.deadline=0
    async def read(self):
        self.deadline=max(clock(),self.deadline+.02)
        await asyncio.sleep(max(0,self.deadline-clock()))
        if frozen:await asyncio.Future()
        return wave
    async def play(self,data):
        if max(memoryview(data).cast('h'))>300:
            sound.setdefault('opus',[]).append(clock())
    def mute(self):self.deadline=0
    def close(self):pass

voice.Pulse=Tone
async def wait(test,limit=20):
    end=clock()+limit
    while not test():
        assert clock()<end
        await asyncio.sleep(.05)

async def main():
    global wave
    relay=RELAY_TEST
    buffer_test=BUFFER_TEST
    control_test=CONTROL_TEST
    controls=[]
    client=air.Lobby(voice)
    client.next_bridge_lease=float('inf')
    key='c123456789012345:123'
    common=dict(live=key,source='screen',format='720p30',accelerate=True,distributed=relay)
    allow=[]
    samples=[]
    last={}
    busy=False
    paused=False
    delayed=False
    holds={}
    ramp={}
    arrivals={"audio":[],"video":[]}
    process=None
    async def renew():
        decoder=av.CodecContext.create('vp8','r')
        decoder.thread_count=2
        while True:
            if client.live.active and not paused:
                report=await client.command('airTrackPoll',dict(live=key,allow=allow,busy=busy,limit=3 if buffer_test and idx==2 else 0))
                for f in report.pop('frames'):
                    for frame in decoder.decode(av.Packet(base64.b64decode(f['data']))):
                        samples.append((clock(),frame.height))
                last.update(report)
            await asyncio.sleep(.018)
    pulse=asyncio.create_task(renew())
    window=None
    async def open_guest(payload):
        # Тот же TransferWindow, что и при обычном входе с синхронизацией.
        previous=client.sync
        client.sync=SimpleNamespace(copies=SimpleNamespace(window=window))
        try:await client.command('airTrackOpen',payload)
        finally:client.sync=previous
    async def step(q):
        nonlocal window
        global wave,frozen
        nonlocal ids,peers,idx,allow,busy,paused,process,delayed
        op=q["op"]
        if op=='new':
            idx=q['i']
            wave=struct.pack('<960h',*(int(5900*math.sin(2*math.pi*(400+idx*150)*n/48000)) for n in range(960)))
            client.me=dict(client.address(secrets.token_hex(32)),id=secrets.token_hex(32),name="Hall "+str(idx+1))
            if relay:
                window=store.TransferWindow(client.me['id'])
                if q.get("mirror") and idx in (0,2):
                    with store.policy_lock(store.STATE):
                        store.monthly(store.STATE,client.me['id'],change=dict(mode="normal",limitMiB=128))
            return client.me
        elif op=='setup':
            peers=q['group']
            ids=[p['id'] for p in peers]
            client.known={v['id']:air.member(v) for v in peers if v!=client.me}
            client.server=await asyncio.start_server(client.receive,sock=client.bound(None,air.SIGNAL_PORT,True),
                ssl=air.tls(client.pair,True,[d for _,d in client.known.values()]),
                ssl_handshake_timeout=3,limit=air.LIMIT+4,backlog=8)
            allow=[dict(id=v['id'],device=v['device'],epoch=123) for v in peers[1:]]
            if idx==2 and not relay:
                # Model a congested video return path only, leaving the independent
                # audio connection and the rest of the machine's traffic untouched.
                read_video=client.live.read_video
                async def constrained(reader,writer):
                    class DelayedAck:
                        def write(self,data):self.data=data
                        async def drain(self):
                            if delayed:await asyncio.sleep(.105)
                            writer.write(self.data)
                            await writer.drain()
                    return await read_video(reader,DelayedAck())
                client.live.read_video=constrained
        elif op=='host':
            if not idx:
                os.mkfifo('source.y4m')
                process=await asyncio.create_subprocess_exec('/usr/bin/ffmpeg','-nostdin','-v','error',
                    '-y','-re','-f','lavfi','-i','testsrc2=size=1280x720:rate=30','-f','yuv4mpegpipe','source.y4m')
                async def source():
                    return 'yuv4mpegpipe','source.y4m',{}
                client.live.input=source
                await open_guest(dict(common,action='host',allow=allow))
                assert client.live.mic is None
                await wait(lambda:samples or client.live.error)
                assert samples,client.live.error
                await client.command('airTrackOpen',dict(live=key,action='mic'))
        elif op=='join':
            if idx:
                bad=dict(common,host=ids[0],device=peers[1]['device'],action='watch',slots=4 if relay and idx==1 else 0)
                try:
                    await client.command('airTrackOpen',bad)
                    assert False
                except ValueError:pass
                if idx==2 and control_test:
                    original=client.live.send
                    async def watch_control(writer,packet):
                        if packet.get("part")=="control":controls.append(writer)
                        await original(writer,packet)
                    client.live.send=watch_control
                await open_guest(dict(bad,device=peers[0]['device']))
                if relay and idx==2:
                    receive=client.live.network.receive
                    play=client.live.network.playout
                    put=play.put
                    def observe(part,data,*args):
                        if data:arrivals[part].append(clock())
                        put(part,data,*args)
                    play.put=observe
                    async def constrained_branch(part,reader,writer):
                        # Однократно задерживаем чтение очередного фрагмента,
                        # не меняя проверку пакетов или системный маршрут.
                        net=client.live.network
                        ticket=next(k for (k,p),t in net.readers.items() if t is asyncio.current_task())
                        class Input:
                            header=True
                            next_at=None
                            async def readexactly(self,n):
                                data=await reader.readexactly(n)
                                # Замедляем только текущий тестовый путь до 108% исходного
                                # интервала. Звук и видео по-прежнему приходят по сети.
                                if self.header and ramp.get("token")==ticket:
                                    t=clock()
                                    if t<ramp["limit"]:
                                        step=.020 if part=="audio" else 1/30
                                        self.next_at=max(t,(self.next_at or t)+step*1.08)
                                        await asyncio.sleep(min(.09,self.next_at-t))
                                    elif t<ramp["limit"]+.85:
                                        # Завершаем нарастающую задержку короткой остановкой чтения.
                                        await asyncio.sleep(ramp["limit"]+.85-t)
                                self.header=not self.header
                                delay=holds.pop(part,0)
                                if delay:await asyncio.sleep(delay)
                                return data
                        if part=="audio":
                            return await receive(part,Input(),writer)
                        class Ack:
                            def write(self,data):self.data=data
                            async def drain(self):
                                if delayed:await asyncio.sleep(.105)
                                writer.write(self.data)
                                await writer.drain()
                        return await receive(part,Input(),Ack())
                    client.live.network.receive=constrained_branch
                try:
                    await client.command('airTrackOpen',dict(live=key,action='mic'))
                    assert False
                except ValueError:pass
                await wait(lambda:len(samples)>4 and len(sound.get('opus',[]))>10)
        elif op=='silence':
            if not idx:
                await client.command('airTrackStop',dict(live=key,action='mute'))
            await asyncio.sleep(.8)
            assert not client.live.mic and not last.get('audio')
            packets.clear()
            sound.clear()
        elif op=='speak':
            if not idx:
                assert len(client.live.network.members if relay else client.live.sound)==2
                await client.command('airTrackOpen',dict(live=key,action='mic'))
        elif op=='ramp':
            net=client.live.network
            if idx!=2:
                await asyncio.sleep(7.5)
                assert client.live.active and not pulse.done()
                if idx==0:
                    assert ids[1] in net.members and ids[2] in net.members
                    return dict(preventive=net.preventive,via=net.routes.get(ids[2])==ids[1],
                                blocked=bool(net.avoid.get((ids[2],ids[1]))))
                return dict(helperOnline=True,serving=ids[2] in net.outputs)
            assert net.predict and not net.broken and net.upstream[0]==ids[1] and net.switches==0
            assert net.backup[0]==ids[0] and len(net.primed)==2 and not net.failed_spare
            # Контрольный опыт выключает только отправку предупреждения зрителем.
            if q['reference']:net.predict=False
            start=clock()
            token=net.backup[1]
            ramp.update(start=start,limit=start+6,token=net.upstream[1])
            before=net.playout.path
            await asyncio.sleep(7.5)
            assert not pulse.done() and client.live.active and not net.broken
            def gap(ts):
                data=[max(t for t in ts if t<=start)]+[t for t in ts if t>start]+[clock()]
                return round(1000*max(t-s for s,t in zip(data,data[1:])))
            pl=net.playout
            row=dict(audioGapMs=gap(sound['opus']),videoGapMs=gap([t for t,h in samples]),
                     frames=sum(t>start for t,h in samples),blocks=sum(t>start for t in sound['opus']),
                     warm=net.upstream[1]==token and net.fast_switches==1,
                     switches=net.switches,via=net.upstream[0]==ids[1],
                     bothBeforeDeadline=False)
            if pl.path!=before:
                assert all(pl.first[p][0]==pl.path for p in ('audio','video'))
                row['bothWithinMs']=round(1000*(max(pl.first[p][1] for p in ('audio','video'))-start))
                row['bothBeforeDeadline']=0<row['bothWithinMs']<6000
            return row
        elif op=='loseControl':
            if idx!=2:return True
            net=client.live.network
            await asyncio.sleep(1)
            assert net.upstream[0]==ids[0] and net.fast_switches==1 and len(controls)==1
            if not q["reference"]:
                await wait(lambda:net.control_link and net.control_link.dual())
            before=net.playout.path
            epoch=net.rx.epoch
            lanes=net.online.copy()
            assert len(lanes)==2
            start=clock()
            # Закрываем только прежнее управление. Обе дорожки оставляем в покое.
            controls[0].transport.abort()
            await asyncio.sleep(7)
            assert not pulse.done() and net.rx and net.upstream[0]==ids[0]
            def gap(ts):
                times=[max(t for t in ts if t<=start)]+[t for t in ts if t>start]+[clock()]
                return round(1000*max(t-s for s,t in zip(times,times[1:])))
            return dict(samePath=before==net.playout.path,sameStreams=lanes==net.online,
                        sameEpoch=epoch==net.rx.epoch,controlStarts=len(controls),
                        audioGap=gap(sound['opus']),videoGap=gap([t for t,h in samples]),
                        audio=sum(t>start for t in sound['opus']),video=sum(t>start for t,h in samples),
                        height=samples[-1][1])
        elif op=='buffer':
            if idx!=2:return True
            net=client.live.network
            pl=net.playout
            rows=[]
            for ms,warm in ((350,0),(520,1),(650,16),(650,6)):
                await asyncio.sleep(warm)
                assert net.upstream[0]==ids[1] and not holds and not net.switches
                start=clock()
                queued=[len(pl.pending[k]) for k in ("audio","video")]
                holds.update(audio=ms/1000,video=ms/1000)
                await asyncio.sleep(2.4)
                end=clock()
                assert not holds and not pulse.done() and not net.switches
                def gap(series):
                    times=[start]+[x for x in series if start<x<end]+[end]
                    assert len(times)>12
                    return round(1000*max(b-a for a,b in zip(times,times[1:])))
                row=dict(holdMs=ms,queued=queued,targetMs=round(pl.clock.target*1000),
                         rawAudio=gap(arrivals["audio"]),rawVideo=gap(arrivals["video"]),
                         audioGap=gap(sound['opus']),videoGap=gap([t for t,h in samples]))
                assert row['rawAudio']>=ms-2 and row['rawVideo']>=ms-2
                rows.append(row)
            return dict(rows=rows,peakBytes=getattr(pl,"peak_bytes",None),drops=pl.drops,
                        maxWait=pl.max_wait,switched=net.switches)
        elif op=='jitter':
            if idx!=2:return True
            results=[]
            for ms in (80,120,160):
                assert client.live.network.upstream[0]==ids[1] and not holds
                start=clock()
                holds.update(audio=ms/1000,video=ms/1000)
                await asyncio.sleep(.8)
                assert not holds and client.live.network.upstream[0]==ids[1]
                def gap(series):
                    times=[t for t in series if start-.18<t]
                    assert len(times)>=10
                    return round(1000*max(b-a for a,b in zip(times,times[1:])))
                row=dict(holdMs=ms,rawAudio=gap(arrivals["audio"]),rawVideo=gap(arrivals["video"]),
                         audioGap=gap(sound['opus']),videoGap=gap([t for t,h in samples]))
                assert row['rawAudio']>=ms-2 and row['rawVideo']>=ms-2
                results.append(row)
            assert sum(r['audioGap'] for r in results)<sum(r['rawAudio'] for r in results)
            assert sum(r['videoGap'] for r in results)<sum(r['rawVideo'] for r in results)
            return results
        elif op=='freeze':
            frozen=True
            await asyncio.sleep(1)
            if idx:assert len(sound['opus'])==len(packets)
            digest=hashlib.sha256()
            for data in packets:
                digest.update(len(data).to_bytes(2,'big')+data)
            return [len(packets),digest.hexdigest()]
        elif op=='resume':
            if not idx:
                await client.command('airTrackStop',dict(live=key,action='mute'))
                frozen=False
                await client.command('airTrackOpen',dict(live=key,action='mic'))
        elif op=='sample':
            assert not pulse.done()
            busy=q.get('busy',False) and idx==2
            delayed=q.get('delay',False) and idx==2
            start=clock()
            await asyncio.sleep(q['seconds'])
            elapsed=clock()-start
            assert (client.live.active or (relay and idx==1 and q.get('offline'))) and not pulse.done()
            frames=[(t,h) for t,h in samples if t>=start]
            audio=[t for t in sound.get('opus',[]) if t>=start]
            def gap(ts):
                return round(1000*max(t-s for s,t in zip([start]+ts,ts+[start+elapsed])))
            sizes={}
            for t,h in frames:sizes[h]=sizes.get(h,0)+1
            route=last.get("relay",{})
            return dict(branches=route.get("branches"),via=route.get("indirect"),returnHD=next((round(t-start,2) for t,h in frames if h==720),None),fps=round(len(frames)/elapsed,1),heights=sizes,videoGap=gap([t for t,h in frames]),
                lastHeight=frames[-1][1] if frames else 0,gpu=last.get('gpu'),viewers=len(last.get('viewers',[])),
                audioFps=round(len(audio)/elapsed,1),audioGap=gap(audio) if idx else None)
        elif op=='prepared':
            net=client.live.network
            if idx==1:
                await wait(lambda:net.delivery.rate and window.resources.budget['sent']>0)
                assert net.allowance.slots>0
            elif idx==2:
                await wait(lambda:len(net.primed)==2 and net.backup and net.backup[0]==ids[0])
                assert not any(bytes(r._buffer) not in (b"",b"K") or r.at_eof() for r,w in net.primed.values())
            else:
                await wait(lambda:net.status()['relay']['prepared']==1)
        elif op in ('lowBattery','restorePower','traffic','restoreTraffic'):
            net=client.live.network
            resume=op.startswith('restore')
            if idx==1:
                if op in ('lowBattery','restorePower'):
                    store.battery_state=lambda:(80,False) if resume else (18,True)
                else:
                    with store.policy_lock(store.STATE):
                        row=store.monthly(store.STATE,ids[1],change=dict(mode="normal",limitMiB=0,sendMiB=0 if resume else 1))
                        assert row['sent']>=1048576
                window.resources.next_sample=net.allowance.poll=0
                await wait(lambda:bool(net.allowance.slots)==resume and bool(net.outputs)==resume)
                if not resume:
                    assert net.allowance.reason==('traffic' if op=='traffic' else 'battery')
                    sent=store.window_budget(store.STATE,ids[1])['sent']
                    await asyncio.sleep(.8)
                    assert sent==store.window_budget(store.STATE,ids[1])['sent']
                assert not net.rx.aead
                return dict(slots=net.allowance.slots,reason=net.allowance.reason)
            if idx==2:
                await wait(lambda:last.get('relay',{}).get('assigned') and last['relay']['indirect']==resume)
                routed=clock()
                await wait(lambda:samples[-1][0]>routed and sound['opus'][-1]>routed)
                if not resume:assert net.switches >= (2 if op=='lowBattery' else 3)
                return dict(via=resume,switches=net.switches,audioVideo=True)
            await wait(lambda:net.routes.get(ids[2])==ids[1 if resume else 0])
        elif op=='relayOnly':
            if idx==1:
                before=(len(samples),len(packets))
                await open_guest(dict(common,action='watch',host=ids[0],
                    device=peers[0]['device'],slots=4,only=True))
                net=client.live.network
                await wait(lambda:net.rx and net.outputs and len(client.live.connected)==2)
                await asyncio.sleep(2)
                assert not net.rx.aead and before==(len(samples),len(packets))
        elif op=='breakLink':
            # У посредника работает управляющий канал. Теряем только
            # обслуживаемую им ветвь. На остальные соединения ВМ не влияем.
            net=client.live.network
            if idx==1:
                edge=net.outputs[ids[2]]
                assert set(edge.tasks)=={'audio','video'}
                accept=net.serve
                async def refused(sender,info,reader,writer):
                    if sender['id']==ids[2]:raise ConnectionError()
                    return await accept(sender,info,reader,writer)
                net.serve=refused
                try:
                    for job in list(edge.tasks.values()):job.cancel()
                    await wait(lambda:ids[2] not in net.outputs)
                    assert bool(net.rx.aead)==bool(q.get("watching"))
                finally:net.serve=accept
            elif idx==2:
                start=clock()
                before=net.switches
                mirror=net.mirror
                await wait(lambda:net.switches>before and net.upstream and net.upstream[0]==ids[0])
                routed=clock()
                await wait(lambda:net.fast_switches and all(net.playout.first.get(p,(None,))[0]==net.playout.path
                    for p in ("audio","video")) and samples[-1][0]>max(routed,net.playout.first["video"][1])
                    and sound["opus"][-1]>max(routed,net.playout.first["audio"][1]))
                return dict(usedWarm=True,early=True,mirror=bool(mirror),mirrorBytes=net.mirror_bytes,mirrorWins=net.mirror_wins,bothWithinMs=round((clock()-start)*1000),
                    videoGapMs=round(max((b-a for (a,_),(b,_) in zip(samples,samples[1:]) if b>=start),default=0)*1000),
                    audioGapMs=round(max((b-a for a,b in zip(sound['opus'],sound['opus'][1:]) if b>=start),default=0)*1000))
            else:
                await wait(lambda:net.routes.get(ids[2])==ids[0])
                assert ids[1] in net.members
                assert set(net.outputs)==({ids[1],ids[2]} if q.get("watching") else {ids[2]})
                if q.get("alarms"):
                    assert net.alarms==q["alarms"]
                    return dict(alarms=net.alarms)
        elif op=='disconnect':
            if relay:
                if idx==1:
                    await client.command('airTrackStop',dict(live=key))
                if idx==2:
                    start=clock()
                    await wait(lambda:last.get('relay',{}).get('assigned') and not last['relay']['indirect'])
                    routed=clock()
                    net=client.live.network
                    pl=net.playout
                    await wait(lambda:all(pl.first.get(p,(None,))[0]==pl.path for p in ("audio","video"))
                        and samples[-1][0]>pl.first["video"][1] and sound["opus"][-1]>pl.first["audio"][1])
                    assert net.switches>=1 and net.fast_switches>=1
                    frame=next(t for t,h in samples if t>pl.first["video"][1])
                    tone=next(t for t in sound['opus'] if t>pl.first["audio"][1])
                    return dict(usedWarm=True,early=True,bufferDrops=pl.drops,
                                meanWait={p:round(pl.wait_total[p]*1000/pl.count[p]) for p in pl.count},
                                bothWithinMs=round((max(frame,tone)-start)*1000),
                                firstFrameMs=round((frame-start)*1000),firstAudioMs=round((tone-start)*1000),
                                videoGapMs=round(max((b-a for (a,_),(b,_) in zip(samples,samples[1:]) if b>=start),default=0)*1000),
                                audioGapMs=round(max((b-a for a,b in zip(sound['opus'],sound['opus'][1:]) if b>=start),default=0)*1000))
            elif not idx:
                for (who,_),task in list(client.live.connections.items()):
                    if who==ids[2]:task.cancel()
        elif op=='revoke':
            if not idx:allow=allow[:1]
            await asyncio.sleep(2)
            if idx==2:
                assert not client.live.connected
                before=len(samples),len(sound['opus'])
                await asyncio.sleep(2)
                assert before==(len(samples),len(sound['opus']))
            elif not idx:
                if relay:
                    assert set(client.live.network.members)==(set() if control_test else {ids[1]})
                    # В короткой проверке второй узел остаётся зрителем, в длинной он только ретранслятор.
                    assert set(client.live.network.outputs)==({ids[1]} if q.get("watching") else set())
                else:assert set(client.live.peers)==set(client.live.sound)=={ids[1]}
        elif op=='expired':
            paused=True
            await wait(lambda:not client.live.active)
            assert not client.live.connections and not client.live.mic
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
        if process and process.returncode is None:
            process.kill()
            await process.wait()
asyncio.run(main())
"""

def main(out, long=False, relay=False, ramp=False, reference=False, cuts=False, mirror=False, buffer=False, control=False):
    assert not mirror or cuts
    assert not cuts or (relay and not long and not ramp)
    assert (not ramp or relay) and (not reference or ramp or buffer or control)
    assert not control or (relay and not any((long,ramp,cuts,buffer)))
    assert not buffer or (relay and not long and not ramp and not cuts)
    script=actor.replace("RELAY_TEST",str(relay)).replace("BUFFER_TEST",str(buffer)).replace("CONTROL_TEST",str(control))
    length = 30 if long else 10
    manifest = json.loads((out/"manifest.json").read_text())
    report = out/(("relay" if relay else "live")+("-long" if long else "")+".json")
    if cuts:report=out/("cuts-mirror.json" if mirror else "cuts.json")
    if ramp:report=out/("ramp-reference.json" if reference else "ramp.json")
    if control:report=out/("control-reference.json" if reference else "control.json")
    if buffer:report=out/("buffer-reference.json" if reference else "buffer.json")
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
        group = all_nodes("new",mirror=mirror or control)
        all_nodes("setup",group=group)
        all_nodes("host")
        all_nodes("join")
        policies={}
        if relay:
            time.sleep(7)
            all_nodes("prepared")
        all_nodes("silence")
        all_nodes("speak")
        time.sleep(2)
        if control:
            transition=all_nodes("disconnect")[2]
            result=all_nodes("loseControl",reference=reference)[2]
            print("control",transition,result,flush=True)
            all_nodes("revoke")
            all_nodes("expired")
            if not reference:
                assert result["samePath"] and result["sameStreams"] and result["sameEpoch"]
                assert result["controlStarts"]==1 and result["height"]==720
                assert result["audioGap"]<=120 and result["videoGap"]<=500
                assert result["audio"]>=320 and result["video"]>=154
            report.write_text(json.dumps(dict(package=manifest["package"],synthetic=True,network="Yggdrasil",
                transition=transition,viewer=result,revoke=True,lease=True),indent=2))
            return
        if buffer:
            result=all_nodes("buffer")[2]
            print("viewer buffer",result,flush=True)
            all_nodes("revoke",watching=True)
            all_nodes("expired")
            if not reference:
                assert result["peakBytes"]["audio"]<=16384 and result["peakBytes"]["video"]<=256*1024
                assert max(result["maxWait"].values())<=1800 and not result["switched"]
                assert all(r["audioGap"]<=120 and r["videoGap"]<=500 for r in result["rows"][-2:])
            report.write_text(json.dumps(dict(package=manifest["package"],synthetic=True,network="Yggdrasil",
                reference=reference,viewer=result,revoke=True,lease=True),indent=2))
            return
        if cuts:
            cuts_data=[]
            for n in range(1,4):
                all_nodes('prepared')
                time.sleep(2)
                baseline=all_nodes('sample',seconds=3)
                assert baseline[2]['via'] and baseline[2]['audioFps']>=46 and baseline[2]['fps']>=22
                rows=all_nodes('breakLink',alarms=n,watching=True)
                print("cut",n,rows,flush=True)
                assert rows[0]["alarms"]==n and rows[2]["usedWarm"]
                if mirror:
                    prev=cuts_data[-1]["mirrorBytes"] if cuts_data else 0
                    assert rows[2]["mirror"] and rows[2]["mirrorBytes"]>prev
                cuts_data.append(rows[2])
            all_nodes("revoke",watching=True)
            all_nodes("expired")
            report.write_text(json.dumps(dict(package=manifest["package"],synthetic=True,network="Yggdrasil",
                cuts=cuts_data,alarms=3,revoke=True,lease=True),indent=2))
            return
        if ramp:
            baseline=all_nodes('sample',seconds=4)
            assert baseline[2]['via'] and baseline[2]['audioFps']>=46 and baseline[2]['fps']>=22
            rows=all_nodes('ramp',reference=reference)
            host,helper,viewer=rows
            print("ramp",rows,flush=True)
            assert host["preventive"]==viewer["switches"]==int(not reference)
            assert host["via"]==viewer["via"]==helper["serving"]==reference
            assert host["blocked"]==viewer["warm"]==viewer["bothBeforeDeadline"]==(not reference)
            assert helper["helperOnline"] and viewer["blocks"]>285 and viewer["frames"]>35
            if reference:
                assert viewer['audioGapMs']>500 and viewer['videoGapMs']>500
            else:
                assert viewer["audioGapMs"]<250 and viewer["videoGapMs"]<500
            all_nodes("revoke",watching=True)
            all_nodes("expired")
            report.write_text(json.dumps(dict(package=manifest["package"],synthetic=True,reference=reference,
                network="Yggdrasil",driftPercent=8,stallMs=850,windowSeconds=7.5,baseline=baseline,rows=rows,
                revoke=True,lease=True),indent=2))
            return
        results={}
        phases=[('normal',length),('pressure',4),('recovery',28)]
        if not relay or long:phases.extend([('congested',5),('clear',29)])
        for phase,seconds in phases+[('steady',length)]:
            data=all_nodes('sample',seconds=seconds,busy=phase=='pressure',delay=phase=='congested')
            print(phase,data,flush=True)
            results[phase]=data
        if relay:
            policies["jitter"]=all_nodes("jitter")[2]
            print("playout",policies["jitter"],flush=True)
        counted=all_nodes('freeze')
        print('Opus blocks sent / decoded:',[r[0] for r in counted],flush=True)
        assert counted[0][0]>(2350 if relay else 3500) and counted[0]==counted[1]==counted[2]
        all_nodes('resume')
        if relay:time.sleep(2)
        transition_times=all_nodes('disconnect')
        time.sleep(4)
        results['rejoin']=all_nodes('sample',seconds=5,offline=relay)
        print('rejoin',results['rejoin'],flush=True)
        if relay:
            all_nodes("relayOnly")
            time.sleep(3)
            results['blind']=all_nodes('sample',seconds=6)
            print('blind',results['blind'],flush=True)
            for op in ('lowBattery','restorePower','traffic','restoreTraffic'):
                if not op.startswith('restore'):all_nodes("prepared")
                policies[op]=all_nodes(op)
                print(op,policies[op],flush=True)
            all_nodes("prepared")
            policies['breakLink']=all_nodes('breakLink')
            print("breakLink",policies['breakLink'],flush=True)
        all_nodes('revoke')
        all_nodes('expired')
    for phase,data in results.items():
        transition=relay and phase in ("rejoin","blind")
        if relay:
            assert data[0]["branches"]==1 and data[2]["via"]==(phase!="rejoin")
            if phase!="rejoin":assert data[1]["branches"]==1
            if transition:assert data[1]['audioFps']==data[1]['fps']==0
        assert data[0]["viewers"]==(1 if transition else 2)
        viewers=data[2:] if transition else data[1:]
        for viewer in viewers:
            assert viewer["audioFps"]>=46 and viewer["audioGap"]<250 and viewer["fps"]>3
        if not transition:assert set(data[1]["heights"])=={"720"}
        if phase in ('pressure','congested'):assert data[2]["lastHeight"]<720
        if phase in ('clear','recovery'):assert data[2]['lastHeight']==720
        if phase in ('normal','steady','rejoin','blind'):
            assert all(v["lastHeight"]==720 and v["fps"]>=22 for v in viewers)
    report.write_text(json.dumps(dict(package=manifest["package"],synthetic=True,relay=relay,network="Yggdrasil",
        source="720p30 moving test pattern, Opus sine",defaultMuted=True,denyViewerMic=True,
        opusBlocks=counted[0][0],opusIdentical=True,pinCheck=True,reconnect=True,policies=policies,transition=transition_times[2],revoke=True,lease=True,results=results),indent=2))
    print("Live ok", flush=True)

if __name__=="__main__":
    assert set(sys.argv[2:]) <= {"--long","--relay","--ramp","--reference","--cuts","--mirror","--buffer","--control-loss"}
    main(Path(sys.argv[1]).resolve(),"--long" in sys.argv,"--relay" in sys.argv,"--ramp" in sys.argv,"--reference" in sys.argv,"--cuts" in sys.argv,"--mirror" in sys.argv,"--buffer" in sys.argv,"--control-loss" in sys.argv)
