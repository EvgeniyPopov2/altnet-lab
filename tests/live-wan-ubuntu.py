"""Зритель GitHub Actions. В журналах только обезличенные данные измерений."""
import asyncio
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import runpy
import secrets
import sys
import tempfile
import time
import traceback

HERE=Path(__file__).resolve().parent
LINUX=HERE.parent/"browser/tor-browser/linux"
MODULES="air_relay air_live contact_air entry_control air_motion air_video air_capture air_tracks voice_transport".split()
clock=time.monotonic


def digest(entries):
    h=hashlib.sha256()
    for name in MODULES:
        h.update(bytes.fromhex(entries["Browser/altnet-linux/"+name+".py"]))
    return h.hexdigest()


def stage(text):
    print("AltNet WAN",text,flush=True)


def gap(times):
    return round(max(b-a for a,b in zip(times,times[1:]))*1000)


def continuity(audio,frames,begin,end):
    # Не пропускаем середину проверки между двумя 12-секундными срезами.
    def maximum(times):
        return gap([begin]+[t for t in times if begin<t<end]+[end])
    voice=maximum(audio)
    video=maximum(t for t,_ in frames)
    return voice,video


def check_media(report):
    stats=report["playout"]
    assert len(stats) in (9,12) and all(type(v) is int and v>=0 for v in stats)
    pushed,avg_a,avg_v,max_a,max_v,lost_a,lost_v,raw_a,raw_v=stats[:9]
    ceiling=600
    if len(stats)==12:
        target,audio_bytes,video_bytes=stats[9:]
        assert 0<target<=1500 and 0<audio_bytes<=16384 and 0<video_bytes<=256*1024
        ceiling=1800
    assert pushed==1 and 0<=avg_a<=max_a<=ceiling and 0<=avg_v<=max_v<=ceiling
    assert report["switches"]==1 and report["rx"]>65536 and report["tx"]>0
    if report["parallel"]:
        main,extra_path,unique,key_bytes,repeat,one,two,voices,frames,audio_count,ordered,expired=report["videoSplit"]
        assert main>0 and extra_path>0 and unique>0 and main+extra_path==unique+key_bytes+repeat
        assert main+extra_path<2*unique and one>0 and two>0 and voices>=300
        assert frames>=36 and audio_count>=480
        extra,late,charged,blocks,pictures,ga,gv,span,handovers,media=report["parallel"]
        assert extra>0 and late>0 and extra<=charged and blocks>=240 and pictures>=18
        assert ga>0 and gv>0 and span>0 and handovers==1 and media>=extra
    for key in ("before","after"):
        sec,frames,hd,last,audio,gap_audio,gap_video=report[key]
        assert sec==12 and frames>=sec*3 and audio>=sec*40
        assert hd<=frames and last in (144,180,360,540,720)
        assert 0<gap_audio<=sec*1000 and 0<gap_video<=sec*1000


def sample(peer,end,seconds=12):
    frames=[(t,h) for t,h in peer.frames if end-seconds<t<=end]
    audio=[t for t in peer.sound if end-seconds<t<=end]
    assert len(frames)>1 and len(audio)>1
    return [seconds,len(frames),sum(h==720 for t,h in frames),frames[-1][1],len(audio),
            gap([end-seconds]+audio+[end]),gap([end-seconds]+[t for t,h in frames]+[end])]


def measured_lane(lane,paths):
    # Счётчики разных маршрутов могут иметь одинаковые значения.
    if lane is not None:
        for i,path in enumerate(paths):
            if lane is path:
                return 1 << i
    return 0


async def measure_split(peer,slot):
    net=peer.live.network
    assert await slot("probe",True)
    assert await slot("sample",timeout=60)
    # Считаем только проверенные пакеты в 12-секундном окне. Не сохраняем
    # содержимое, билеты, номера кадров или адреса в отчёте.
    assert net.pair_ready() and net.upstream, 'pair changed before sampling'
    rx=net.rx
    old=rx.verify
    tickets=(net.upstream[1],net.second[1])
    lanes=[net.lanes[token] for token in tickets]
    seen={}
    invalid=False
    ordered,expired=net.merge.reordered,net.merge.expired
    def audit(packet,fields,lane=None,**options):
        nonlocal invalid
        accepted=old(packet,fields,lane,**options)
        epoch,track,no,_,key,_=fields
        if epoch==rx.epoch and no>rx.floor[track]:
            paths=lanes
            if track==5 and net.supports_mirror and net.extra.maximum:
                paths=[net.voice_lanes.get(t) for t in tickets]
            mask=measured_lane(lane,paths)
            # Ошибка измерения не должна сама разрывать рабочее соединение.
            if not mask or len(seen)>=7000:
                invalid=True
                return accepted
            row=seen.setdefault((epoch,track,no),[len(packet),key,0])
            row[2]|=mask
        return accepted
    rx.verify=audit
    try:
        await asyncio.sleep(12)
    finally:
        rx.verify=old
    # Различаем ошибку счётчика и потерю пути до намеренного отключения.
    # В журнал попадают только флаги, счётчики и интервалы, без билетов.
    same_pair=bool(net.upstream and net.second and tickets==(net.upstream[1],net.second[1]))
    stage("pair sample flags "+str([int(v) for v in
          (not invalid, net.rx is rx, net.pair_ready(), same_pair, net.switches, net.handoffs)]))
    end=clock()
    stage("pair interval ms "+str(continuity(peer.sound,peer.frames,end-12,end)))
    assert not invalid
    assert net.rx is rx
    assert net.pair_ready()
    assert same_pair
    media=sample(peer,end)
    voice=sum(mask==3 for (_,t,_),(_,_,mask) in seen.items() if t==5)
    video=[v for (_,t,_),v in seen.items() if t!=5]
    result=[sum(n for n,_,m in video if m&bit) for bit in (1,2)]
    result+=[sum(n for n,_,_ in video),sum(n for n,k,m in video if m==3 and k),
             sum(n for n,k,m in video if m==3 and not k)]
    result+=[sum(m==bit for _,_,m in video) for bit in (1,2)]
    result+=[voice,media[1],media[4],net.merge.reordered-ordered,net.merge.expired-expired]
    stage("video split "+str(result))
    return result


async def single_loss(peer,slot,ramp):
    net=peer.live.network
    def paired():
        return (net.pair_ready() and net.upstream and net.upstream[0] in peer.relays
                and net.second[0] in peer.relays and len(net.online)==4
                and len(net.primed)==2 and not net.failed_spare and net.backup[0]==peer.host
                and net.parallel_bytes and net.late_bytes and len(peer.sound)>180 and len(peer.frames)>15)
    # Только в сравнительном тесте A регистрирует ранние предупреждения
    # с момента подключения, но до начала опыта не отправляет их ведущему.
    # Обычный аварийный переход, проверка пакетов и квоты действуют всегда.
    prior_signals=0
    if ramp is not None:
        detect=net.risk
        def observe_only(now):
            nonlocal prior_signals
            if detect(now):
                prior_signals+=1
                if prior_signals==1:stage("early warning during reference")
            return []
        net.risk=observe_only
    started=clock()
    # Ведущий и зритель сверяют готовность через сеть. Краткое совпадение
    # четырёх соединений ещё не означает, что эти же пути переживут сверку.
    gate=StableStandby()
    def stable_pair():
        identity=None
        if paired():
            identity=(*(net.online[lane[1],p] for lane in (net.upstream,net.second)
                        for p in ("audio","video")),net.primed["audio"][0],net.primed["video"][0])
        return gate.observe(identity,clock(),5)
    try:
        await peer.wait(stable_pair,115)
    finally:
        stage("pair reference resets "+str(gate.restarts))
    stage("pair with reserve ms "+str(round((clock()-started)*1000)))
    # Считаем только события после подтверждения мест и обеих ветвей.
    # До этого у подключения могут быть собственные аварийные переходы.
    offset=(net.switches,net.fast_switches,net.handoffs)
    stage("prior switches, pushed, handoffs "+str(offset))
    split=await measure_split(peer,slot)
    assert paired() and (net.switches,net.fast_switches,net.handoffs)==offset
    second=net.second
    tasks={part:net.online[second[1],part] for part in ("audio","video")}
    mark=clock()
    a,v=peer.sound[-1],peer.frames[-1][0]
    assert await slot("paired",True)
    if ramp is not None:
        assert net.predict and not ramp and paired()
        stage("warnings observed before measurement "+str(prior_signals))
        net.trends.clear()
        del net.risk
        assert net.risk==detect
        ramp.update(token=net.upstream[1],steps=0,deadline=clock()+8)
        mark=clock()
    await peer.wait(lambda:net.handoffs==offset[2]+1 and net.upstream==second and not net.second,40)
    start=clock()
    if ramp is not None:
        assert start<ramp['deadline'] and ramp['steps']>=30
        stage("proactive ms "+str(round((start-mark)*1000))+" paced blocks "+str(ramp['steps']))
    await asyncio.sleep(6)
    stage("same route, extra switches, handoffs "+str((net.upstream==second,net.switches-offset[0],net.handoffs-offset[2])))
    assert net.upstream==second and not net.second
    assert (net.switches,net.fast_switches,net.handoffs)==(*offset[:2],offset[2]+1)
    assert all(net.online[second[1],p] is task for p,task in tasks.items())
    end=clock()
    audio=[t for t in peer.sound if t>=a]
    video=[t for t,h in peer.frames if t>=v]
    row=[net.parallel_bytes,net.late_bytes,net.extra.window.resources.budget["received"],
         sum(t>start for t in audio),sum(t>start for t in video),gap(audio+[end]),gap(video+[end]),
         round((end-mark)*1000),net.handoffs-offset[2],net.paired_bytes]
    stage("parallel "+str(row)+" second path first "+str(net.parallel_wins))
    assert await slot("survived",True)
    assert await slot("together",timeout=75)
    return row,split,offset


class StableStandby:
    """Ровно та же пара соединений и резерв на всём исходном окне."""
    def __init__(self):
        self.identity=None
        self.since=None
        self.restarts=0

    def observe(self,identity,now,minimum=13):
        if identity!=self.identity:
            self.restarts+=int(self.identity is not None)
            self.identity=identity
            self.since=now if identity is not None else None
        return self.since is not None and now-self.since>=minimum


class FrameTiming:
    """Разделяем приём тела и обработку до отправки ACK. Только в стенде."""
    def __init__(self):
        self.rows=[[0]*7 for _ in range(2)]

    def measure(self,reader,writer,phase,installed):
        timing=self
        class Track:
            header=True
            last=None
            async def readexactly(self,n):
                data=await reader.readexactly(n)
                now=clock()
                if self.header:
                    self.epoch=int.from_bytes(data[:4],"big")
                    self.begin=now
                    self.row=timing.rows[int(phase())]
                    if self.last is not None:
                        self.row[1]=max(self.row[1],round((now-self.last)*1000))
                    self.last=now
                else:
                    self.received=now
                    self.ahead=self.epoch>installed()
                self.header=not self.header
                return data
            def write(self,data):
                assert data==b"A" and self.header
                now=clock()
                self.row[0]+=1
                self.row[2]=max(self.row[2],round((self.received-self.begin)*1000))
                delay=round((now-self.received)*1000)
                self.row[3]=max(self.row[3],delay)
                if self.ahead:
                    self.row[5]+=1
                    self.row[6]=max(self.row[6],delay)
                writer.write(data)
            async def drain(self):
                start=clock()
                await writer.drain()
                self.row[4]=max(self.row[4],round((clock()-start)*1000))
        return Track()


def stable_hd(report):
    # Полное окно на обоих декодерах. Отдельно проверяем звук за весь
    # интервал, включая набор качества. Один кадр HD не означает успех.
    sec,frames,hd,last,audio,ga,gv=report["steady"]
    return (sec==30 and frames==hd and last==720 and 27*sec<=frames<=32*sec
            and 48*sec<=audio<=52*sec and 0<ga<=report["gapAudio"]<=120
            and 0<gv<=150 and not report["switches"] and not report["missing"])


async def observe(peer,slot,count,first_viewer,anticipate,paths,balanced=False):
    def ready():
        assert peer.live.network is net and peer.live.active
        return (net.upstream and net.upstream[0] in peer.relays and len(net.primed)==2
                and not net.failed_spare and net.backup[0]==peer.host
                and len(peer.sound)>80 and len(peer.frames)>10)
    net=peer.live.network
    playout=net.playout
    original=playout.put
    arrivals={"audio":[],"video":[]}
    def timed(part,data,*args):
        if data:
            arrivals[part].append((playout.path,clock()))
        original(part,data,*args)
    playout.put=timed
    receive=peer.live.network.receive
    present=net.present
    sequences=[]
    def record_sequence(record,fields,last,now):
        present(record,fields,last,now)
        if fields[1]==5:
            sequences.append((clock(),fields[2]))
    net.present=record_sequence
    ramp={} if anticipate and first_viewer else None
    peer.frame_timing=FrameTiming()
    media_sources={}
    async def monitored(part,reader,writer):
        media_sources[asyncio.current_task()]=writer.get_extra_info("sockname")[0]
        if part=="video":
            reader=writer=peer.frame_timing.measure(reader,writer,
                lambda:bool(net.upstream and net.upstream[0]==peer.host),lambda:getattr(net.rx,"epoch",0))
        if ramp is not None and part=="audio":
            ticket=next(k for (k,p),t in net.readers.items() if t is asyncio.current_task())
            original_reader=reader
            class Paced:
                header=True
                next_at=0.
                async def readexactly(self,n):
                    data=await original_reader.readexactly(n)
                    if self.header and ramp.get("token")==ticket:
                        # Моделируем нарастание очереди на одной ветви. Вторая
                        # ветвь и сетевые службы не затронуты. Обрыва нет.
                        now=clock()
                        self.next_at=max(self.next_at,now-.024)+.024
                        if self.next_at>now:
                            await asyncio.sleep(self.next_at-now)
                        ramp["steps"]+=1
                    self.header=not self.header
                    return data
            reader=Paced()
        try:return await receive(part,reader,writer)
        except Exception as e:
            frames=traceback.extract_tb(e.__traceback__)
            stage("interruption "+part+" "+type(e).__name__+" "+",".join(str(f.lineno) for f in frames[-3:]))
            raise
    peer.live.network.receive=monitored
    paired,split,offset=await single_loss(peer,slot,ramp) if first_viewer else ([],[],(0,0,0))
    # При входе маршруты могут смениться сами. В пределах прежних 120+13 с
    # требуем непрерывное исходное окно. После ready ничего не сбрасываем.
    waiting=clock()
    gate=StableStandby()
    def stable():
        identity=None
        if (ready() and net.control_link and net.control_link.dual()
                and peer.promotions==net.switches and not net.broken
                and net.early=={"audio","video"} and not net.second
                and all((net.upstream[1],p) in net.online for p in ("audio","video"))):
            identity=(net.switches,net.fast_switches,net.handoffs,net.control_link,
                      *(net.online[net.upstream[1],p] for p in ("audio","video")),
                      *(net.primed[p][0] for p in ("audio","video")))
        return gate.observe(identity,clock())
    try:
        await peer.wait(stable,133)
    finally:
        stage("reference resets, prior switches "+str((gate.restarts,net.switches-offset[0])))
        # Что именно мешало начать контрольное отключение. Только флаги,
        # без сертификатов, адресов, имён участников и билетов.
        stage("standby state "+str(list(map(int,[
            bool(net.upstream and net.upstream[0] in peer.relays),
            bool(net.backup and net.backup[0]==peer.host),len(net.primed),
            bool(net.failed_spare),bool(net.control_link and net.control_link.dual()),
            peer.promotions==net.switches,bool(net.broken),len(net.early),bool(net.second),
            len(net.online)]))))
    assert gate.since-waiting<=120
    offset=(net.switches,net.fast_switches,net.handoffs)
    stage("warm standby ms "+str(round((gate.since-waiting)*1000)))
    stage("verified relay and reserve, decoding VP8 and Opus")
    main,other=peer.client.me["address"],paths["ip"]
    def source(w):return w.get_extra_info("sockname")[0]
    assert all(media_sources[net.readers[net.upstream[1],part]]==main for part in arrivals)
    assert all(source(w)==other for r,w in net.primed.values())
    assert source(net.control_link.writers[False])==main and source(net.control_link.writers[True])==other
    stage("distinct source paths verified")
    previous=playout.path
    mark=clock()
    stage("additional audio bytes, first copies "+str((net.mirror_bytes,net.mirror_wins)))
    before=sample(peer,mark)
    stage("baseline "+str(before))
    assert await slot("ready",True)
    if balanced:
        # Общий старт только после готовности обеих ветвей и резерва.
        assert await slot("sample",timeout=170)
        start=clock()
        await asyncio.sleep(45)
        end=clock()
        assert peer.live.network is net and not peer.poller.done()
        assert ready() and net.control_link.dual() and paths["primary"].poll() is None
        assert paths["backup"].poll() is None and not net.broken
        voice,video=continuity(peer.sound,peer.frames,start,end)
        series=[n for t,n in sequences if start<=t<=end]
        assert len(series)>1 and all(b>a for a,b in zip(series,series[1:]))
        result=dict(before=before,steady=sample(peer,end,30),rx=count("rx"),tx=count("tx"),
                    opus=len(series),missing=series[-1]-series[0]+1-len(series),
                    switches=net.switches-offset[0],gapAudio=voice,gapVideo=video)
        stage("relay window "+json.dumps(result))
        if not stable_hd(result):
            print("::warning::Relay window below HD or audio continuity target",flush=True)
        return result
    # Не отключаем Tor при самопроизвольной смене до контрольного отказа.
    assert await slot("cutComplete",timeout=170)
    await peer.wait(lambda:peer.promotions>offset[0] and peer.promoted>=mark and peer.live.network.upstream
                    and peer.live.network.upstream[0]==peer.host,150)
    def new_tracks():
        return (playout.path>previous and all(playout.first.get(p,(None,))[0]==playout.path
                for p in arrivals) and peer.frames[-1][0]>playout.first["video"][1]
                and peer.sound[-1]>playout.first["audio"][1])
    await peer.wait(new_tracks,35)
    first={p:playout.first[p][1] for p in arrivals}
    current=playout.path
    stage("promoted, additional audio bytes, first copies "+str((net.mirror_bytes,net.mirror_wins)))
    assert not net.mirror
    # Внутри тех же 26 с после перехода отключаем только первое
    # управление. Успех требует тех же сокетов обеих дорожек и того же
    # приёмника. Переподключение к ведущему не считается восстановлением.
    link=net.control_link
    lanes=net.online.copy()
    rx=net.rx
    stage("handover paths "+str([int(bool(link and False in link.writers)),
          int(bool(link and True in link.writers)),len(lanes)]))
    assert link and link.dual() and len(lanes)==2
    await asyncio.sleep(4)
    assert link.dual() and net.control_link is link
    failed_at=clock()
    received=link.received
    assert all(media_sources[net.readers[net.upstream[1],part]]==other for part in arrivals)
    assert paths["primary"].poll() is None
    paths["primary"].terminate()
    link.writers[False].transport.abort()
    await asyncio.sleep(22)
    assert paths["primary"].poll() is not None
    stage("first tor stopped, interval ms "+str(continuity(peer.sound,peer.frames,failed_at-1,clock())))
    # Не теряем исходный замер. Отводим время на поэтапный подъём
    # качества и отличаем целое окно HD от одного опорного кадра.
    stage("initial recovery "+str(sample(peer,clock())))
    await asyncio.sleep(25)
    assert paths["backup"].poll() is None and paths["overlay"].poll() is None
    end=clock()
    stage("control loss interval ms "+str(continuity(peer.sound,peer.frames,failed_at-1,end)))
    stage("control continuity "+str([int(net.control_link is link),int(net.rx is rx),
          int(net.online==lanes),int(set(link.writers)=={True}),link.received-received]))
    voice_gap,frame_gap=continuity(peer.sound,peer.frames,mark-12,end)
    raw=continuity([t for _,t in arrivals["audio"]],[(t,0) for _,t in arrivals["video"]],mark-12,end)
    stage("whole incoming ms "+str(raw))
    stage("whole interval ms "+str((voice_gap,frame_gap)))
    if voice_gap>120 or frame_gap>500:
        print(f"::warning::Playback gap detected. Audio {voice_gap} ms, video {frame_gap} ms.",flush=True)
    assert not peer.poller.done() and net.upstream and net.upstream[0]==peer.host
    after=sample(peer,end)
    stage("recovery hd "+str(after))
    series=[n for t,n in sequences if mark-12<=t<=end]
    assert len(series)>1 and all(b>a for a,b in zip(series,series[1:]))
    missing=series[-1]-series[0]+1-len(series)
    stage("Opus received and missing "+str([len(series),missing]))
    if missing:
        times=[t for t,n in sequences if mark-12<=t<=end]
        lost=[(round((t-peer.promoted)*1000),b-a-1)
              for t,a,b in zip(times[1:],series,series[1:]) if b>a+1]
        stage("Opus loss ms relative to promotion and blocks "+str(lost[:12]))
        print(f"::warning::Missing {missing} Opus packets before playout.",flush=True)
    if after[2]!=after[1] or not after[1]:
        print("::warning::Final sample did not sustain 720p.",flush=True)
    windows=[sample(peer,end-seconds) for seconds in (24,12,0)]
    stage("recovery windows "+str(windows))
    assert new_tracks() and playout.path==current
    assert net.control_link is link and set(link.writers)=={True} and link.received>received
    assert net.rx is rx and net.online==lanes
    # Общий максимум включает ожидание второго зрителя. Отдельно
    # измеряем интервал между выходами декодера вокруг первой подачи
    # с нового пути. Это локальная оценка, синхронизация часов не нужна.
    def boundary(times,threshold):
        cut=next(i for i,t in enumerate(times) if t>=threshold)
        assert cut>0
        return round((times[cut]-times[cut-1])*1000)
    stage("decoder boundary ms "+str([boundary(peer.sound,first["audio"]),
        boundary([t for t,h in peer.frames],first["video"])]))
    def across(times,threshold):
        cut=next(i for i,t in enumerate(times) if t>=threshold)
        start=max(i for i,t in enumerate(times) if t<=mark)
        return gap(times[start:cut+1])
    def incoming(part):
        events=arrivals[part]
        at=next(t for path,t in events if path==current)
        return across([t for path,t in events],at)
    def average(part):
        return round(playout.wait_total[part]*1000/playout.count[part])
    metrics=[net.fast_switches-offset[1],average("audio"),average("video"),
             playout.max_wait["audio"],playout.max_wait["video"],
             playout.drops["audio"],playout.drops["video"],incoming("audio"),incoming("video")]
    if playout.used_extended:
        metrics.extend([round(playout.peak_target*1000),playout.peak_bytes["audio"],playout.peak_bytes["video"]])
    hd=next((round((t-peer.promoted)*1000) for t,h in peer.frames if t>=max(first["video"],peer.promoted) and h==720),None)
    result=dict(parallel=paired,videoSplit=split,before=before,after=after,switches=peer.live.network.switches-offset[0],
                playout=metrics,gapAudio=across(peer.sound,first["audio"]),
                gapVideo=across([t for t,h in peer.frames],first["video"]),
                rx=count("rx"),tx=count("tx"),backHD=hd if hd is not None else 0xffffffff)
    assert result["rx"]>65536 and result["tx"]>0 and result["switches"]>0
    stage("aggregate "+json.dumps(result))
    return result


async def run(cfg,root,stack):
    assert cfg["code"]==digest({"Browser/altnet-linux/"+name+".py":
        hashlib.sha256((LINUX/(name+".py")).read_bytes()).hexdigest() for name in MODULES})
    assert cfg["n"] in (4,5)
    anticipate=standby=balanced=False
    def check(job):
        nonlocal anticipate,standby,balanced
        assert job in ({"purpose":"live-wan-v1"},{"purpose":"live-trend-v1"},{"purpose":"live-standby-v1"},{"purpose":"live-balance-v1"})
        balanced=job["purpose"]=="live-balance-v1"
        standby=balanced or job["purpose"]=="live-standby-v1"
        anticipate=job["purpose"]=="live-trend-v1"
        return False
    mesh=runpy.run_path(str(HERE/"wan-mesh.py"))
    paths={}
    _,slot,ip,count,rx,tx,proc,stop=await mesh["connect"](cfg,root,stack,check,stage,independent=paths)
    sys.path.insert(0,str(LINUX))
    sys.path.insert(1,str(HERE.parent/"scripts"))
    os.environ["ALTNET_AIR_RESERVE_DEVICE"]=device=secrets.token_hex(32)
    peer=runpy.run_path(str(HERE/"live-wan-peer.py"))["Peer"]("Viewer",device)
    try:
        assert peer.client.air_reserve==("altair0",paths["ip"])
        assert peer.client.me["address"]==ip and peer.client.interface=="tun0"
        assert await slot("livePeer",peer.client.me)
        group=await slot("link",timeout=420)
        assert [p["name"] for p in group]==["Host","Relay","Relay"]
        # Дождаться обоих проверенных входов до запуска медиа. Иначе первый
        # зритель мог ждать холодную сеть второго несколько минут в эфире.
        import contact_air as air
        # Резерв принимает только уже проверенных участников. Основной
        # запуск повторно загружает тот же состав при входе в зал.
        peer.client.known={p["id"]:air.member(p) for p in group}
        assert len(peer.client.known)==3
        async def handshake(contact,reserve=None):
            deadline=clock()+205
            while clock()<deadline:
                try:
                    _,writer=await peer.client.signal_stream(*air.member(contact),reserve=reserve)
                    assert writer.get_extra_info("sockname")[0]==(reserve[1] if reserve else ip)
                    writer.close()
                    stage("TLS ready "+("secondary" if reserve else contact["name"]))
                    return
                except (OSError,asyncio.TimeoutError):
                    await asyncio.sleep(2)
            raise TimeoutError()
        await asyncio.gather(handshake(group[0],peer.client.air_reserve),*(handshake(p) for p in group))
        assert await slot("connected",True)
        stage("three pinned TLS endpoints verified")
        assert await slot("go",timeout=275)
        loaded=await peer.start(group)
        assert loaded==[hashlib.sha256((LINUX/f).read_bytes()).hexdigest() for f in ("air_relay.py","air_live.py")]
        stage("viewer joined through pinned Yggdrasil peers")
        result=await observe(peer,slot,lambda k:count(k)-(rx if k=="rx" else tx),cfg["n"]==4 and not standby,anticipate,paths,balanced)
        assert proc.poll() is None
        assert await slot("balance" if balanced else "liveReport",result)
        # Второй зритель должен закончить замеры до выхода первого.
        assert await slot("finish",timeout=150)
        if balanced:
            assert result["rx"]>65536 and result["tx"]>0
            assert result["steady"][1]>=90 and result["steady"][4]>=1200
        else:
            check_media(result)
    except Exception:
        # Не выводим текст исключения, адреса или значения билетов.
        poller=peer.poller
        if poller and poller.done() and not poller.cancelled() and poller.exception():
            error=poller.exception()
            lines=traceback.extract_tb(error.__traceback__)
            stage("poll stopped "+type(error).__name__+" "+",".join(str(f.lineno) for f in lines[-3:]))
        stage("session active, local error, poll age ms "+str((bool(peer.live.active),
              bool(getattr(peer.live,"error",None)),round((clock()-peer.live.seen)*1000)
              if getattr(peer.live,"seen",None) else None)))
        raise
    finally:
        net=peer.live.network
        if net:
            stage("control starts, losses, guards "+str([net.control_starts,net.control_losses,net.guard_count]))
        if hasattr(peer,"frame_timing"):
            stage("video timing ms "+json.dumps(peer.frame_timing.rows))
        stage("last seconds "+json.dumps([r[:3] for r in peer.trace[-35:]]))
        await peer.close()
    stop()
    assert not any(Path("/sys/class/net",i).exists() for i in ("tun0","altair0"))
    assert await slot("closed",True)
    stage("viewer closed, temporary mesh stopped")


def main():
    assert __debug__ and os.environ.get("GITHUB_ACTIONS")=="true" and os.getuid()!=0
    os.umask(0o077)
    cfg=json.loads(os.environ.pop("LIVE_INVITE"))
    with ExitStack() as stack:
        root=Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="altnet-live.",dir="/dev/shm")))
        os.chdir(root)
        os.environ.update(HOME=str(root),TMPDIR=str(root),XDG_DATA_HOME=str(root))
        asyncio.run(run(cfg,root,stack))


if __name__=="__main__":
    try:main()
    except Exception as exc:
        frames=" ".join(f"{Path(f.filename).name}:{f.lineno}" for f in traceback.extract_tb(exc.__traceback__)[-8:])
        sys.exit("QA failed "+type(exc).__name__+" "+frames)
