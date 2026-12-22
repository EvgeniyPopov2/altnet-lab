"""Измерение на выходе декодеров. Только одноразовые профили стенда."""
import asyncio
import base64
import hashlib
import io
import math
import os
from pathlib import Path
import struct
import time

clock = time.monotonic
TONES = ((450, 700), (950, 1200))
COLORS = (((225, 15, 15), (10, 220, 10)), ((15, 15, 220), (230, 220, 15)))
WINDOW = 8


def tone(freq):
    return struct.pack("<960h", *(int(7200*math.sin(2*math.pi*freq*i/48000)) for i in range(960)))


def frequency(data, allowed):
    # Проверяем энергию в нужной полосе независимо от сдвига фазы Opus.
    samples = memoryview(data).cast("h")
    assert len(samples) == 960
    energy = sum(x*x for x in samples)
    if energy < 960*200**2:
        return None
    for stage, freq in enumerate(allowed):
        coef = 2*math.cos(2*math.pi*freq/48000)
        a = b = 0.
        for x in samples:
            a, b = coef*a-b+x, a
        if 2*(a*a+b*b-coef*a*b) > .35*960*energy:
            return stage
    return None


def summary(events, cut, end, audio):
    # Максимальная пауза до конца замера, включая накопленную очередь
    # старого маршрута. Интервал от последнего кадра до первого нового
    # отдельно не подходит, если очередь ещё выдаёт прежние данные.
    prior = [t for t, stage in events if cut-WINDOW <= t < cut and not stage]
    fresh = [t for t, stage in events if cut <= t <= end and stage]
    assert prior and fresh
    clean = [t for t in fresh if t > end-WINDOW]
    assert len(clean) >= (60 if audio else 4)
    def gap(times):
        delta = max((b-a for a,b in zip(times,times[1:])), default=0)
        return max(0, round(delta*1000)-(20 if audio else 0))
    around = [prior[-1]]+[t for t,_ in events if cut <= t <= end]
    return [gap(around), round(1000*(fresh[0]-cut)), len(prior), len(clean),
            gap(prior), gap(clean)]


STAGES = ("standbyWake","meshEcho","mediaTcp","mediaTls","roomVerified","earlyMedia",
          "parkedMedia","forwardMedia","reverseMedia","mediaReady","firstDecoded","videoStandby",
          "videoOutAtCut","videoInAtCut")


def stage_times(stamps, cut):
    return [max(1,round((stamps[key]-cut)*1000)) if key in stamps else 0 for key in STAGES]


def hd_detail(rgb):
    # Полосы по два пикселя различимы только в настоящем источнике HD.
    if rgb.size!=(1280,720):return False
    return sum(rgb.getpixel((x,96))[0]-rgb.getpixel((x+2,96))[0] for x in range(1088,1216,4))>32*90


def hd_stats(hd,audio,cut,now):
    before=sum(cut-WINDOW<=t<cut and not mark for t,mark in hd)
    fresh=[t for t,mark in hd if t>=cut and mark]
    tones=[t for t,mark in audio if t>=cut and mark]
    if not fresh or not tones:return None
    segments=list(zip(tones,tones[1:]+[now]))
    gap,at=max((b-a,a) for a,b in segments)
    # Отдельная метрика для перехода к HD. Учитываем интервалы,
    # пересекающие границу окна, а также хвост до конца измерения.
    rise=max((b-a for a,b in segments if b>=fresh[0]-2),default=0.)
    return [before,round((fresh[0]-cut)*1000),sum(t>now-WINDOW for t in fresh),
            max(0,round(gap*1000)-20),round((now-tones[0])*1000),len(tones),
            round((at-cut)*1000),max(0,round(rise*1000)-20)]


class CallProbe:
    def __init__(self, lobby, side, cards):
        assert __debug__ and os.geteuid() and Path("/dev/shm") in Path.cwd().parents
        assert Path.cwd() == Path.home() and side in (0, 1)
        self.client, self.side, self.cards = lobby, side, cards
        self.peer, = lobby.known
        self.room = self.cut = self.active = self.last = None
        self.audio, self.video, self.hd = [], [], []
        self.stamps = {}
        # Только локальные имена событий из закрытого списка. Никаких
        # адресов, идентификаторов комнаты, кадров или диагностических файлов.
        def observe(writer=None, *, event=None):
            if self.cut is not None and event in STAGES:
                self.stamps.setdefault(event,clock())
        lobby.voice.media_diagnostic = observe
        self.after = self.started = self.paused = False
        self.known = {}
        self.source = Path.cwd()/"camera.ppm"
        self.last_tick = -1
        self.frame_size = (0,0)
        self.install_devices()
        self.job = asyncio.create_task(self.run())

    def install_devices(self):
        # Подменяем только источники стенда и устройство вывода. Переговоры,
        # шифрование, сжатие, буфер и восстановление остаются штатными.
        probe = self
        tones = [tone(f) for f in TONES[self.side]]
        class Audio:
            def __init__(self, playback=True):
                self.deadline = 0.
            def mute(self):
                self.deadline = 0.
            def close(self):
                pass
            async def read(self):
                self.deadline = max(clock(), self.deadline+.02)
                await asyncio.sleep(max(0,self.deadline-clock()))
                return tones[int(probe.after)]
            async def play(self, frame):
                stage = frequency(frame, TONES[1-probe.side])
                if stage is not None:
                    probe.audio.append((clock(),stage))
        self.client.voice.Pulse = Audio
        def camera(device):
            assert device == "fixture"
            return ["/usr/bin/ffmpeg","-nostdin","-loglevel","error","-re","-f","image2",
                    "-probesize","32","-analyzeduration","1","-framerate","15","-loop","1","-pattern_type","none","-i",str(self.source)]
        env = self.client.video.start.__globals__
        env.update(camera_args=camera, camera_devices=lambda:{"fixture":"QA"},
                   camera_identity=lambda name:(name,probe.side,probe.source))

    def paint(self):
        from PIL import Image, ImageDraw
        tick = int(clock()*15)
        if tick == self.last_tick:
            return
        self.last_tick = tick
        frame = Image.new("RGB",(1280,720),(28,40,59))
        draw = ImageDraw.Draw(frame)
        draw.rectangle((0,0,360,240), COLORS[self.side][int(self.after)])
        for x in range(1088,1216,4):
            draw.rectangle((x,64,x+1,128), (250,250,250))
        for i in range(12):
            x = ((tick*(i%3+2)+i*93)%555)
            y = 131+i*18
            draw.rectangle((2*x,2*y,2*x+144,2*y+24), (40+i*15,180,220-i*10))
        draw.ellipse((460+tick*12%440,40,620+tick*12%440,200), (240,210,120))
        tmp = self.source.with_suffix(".tmp")
        frame.save(tmp,format="PPM")
        tmp.replace(self.source)

    def decode(self, packet):
        from PIL import Image
        data = base64.b64decode(packet["jpeg"],validate=True)
        with Image.open(io.BytesIO(data)) as im:
            assert im.format=="JPEG" and im.size in ((160,90),(320,180),(640,360),(1280,720))
            rgb = im.convert("RGB")
            pixel = rgb.getpixel((im.width//8,im.height//6))
            mark = next((i for i,c in enumerate(COLORS[1-self.side])
                         if max(abs(x-y) for x,y in zip(c,pixel))<65), None)
            assert mark is not None
            signature = hashlib.sha256(rgb.tobytes()).digest()
            if signature != self.last:
                now=clock()
                self.video.append((now,mark))
                if hd_detail(rgb):
                    self.hd.append((now,mark))
                self.frame_size = rgb.size
                self.last = signature

    async def run(self):
        c = self.client
        if self.side:
            await c.command("airCreate",dict(contacts=[self.peer],cards=self.cards))
            self.room = c.room
            assert self.room
        while True:
            status = await c.command("airPoll",{})
            assert not c.links.transport.current.onion and not c.links.transport.reserve
            if not self.room:
                invite = status["invite"]
                if invite:
                    assert not self.side and invite["sender"]==self.peer and invite["cards"]==self.cards
                    await c.command("airAccept",dict(room=invite["room"],members=[c.known[self.peer][0],c.me]))
                    self.room = c.room
                    assert self.room==invite["group"]
            if self.room:
                assert c.room==self.room and {p["id"] for p in c.roster}=={self.peer,c.me["id"]}
                assert c.session.phase in ("waiting","connected")
                if not self.started and c.session.phase=="connected":
                    self.paint()
                    await c.command("airCameraOn",dict(room=self.room,device="fixture",resume=True))
                    self.started=True
                if self.started:
                    self.paint()
                    info = await c.command("airVideoFrames",dict(room=self.room,known=self.known))
                    if info["error"]:
                        # Only local failure classes may leave the isolated test.
                        if info["error"].startswith("Камера не передаёт"):
                            raise BrokenPipeError("capture")
                        if info["error"].startswith("Не удалось вернуть"):
                            raise OSError("device")
                        raise AssertionError("consent")
                    self.paused |= info["reconnecting"]
                    frame = info["frames"].get(self.peer)
                    if frame and "jpeg" in frame:
                        self.decode(frame)
                    self.known = {k:v["serial"] for k,v in info["frames"].items()}
            await asyncio.sleep(.035)

    def health(self):
        if self.job.done():
            self.job.result()
            raise RuntimeError("Stopped")
        return [int(bool(self.room)),int(self.started),len(self.audio),len(self.video),
                sum(mark for _,mark in self.audio),sum(mark for _,mark in self.video),self.frame_size[0],len(self.hd),sum(mark for _,mark in self.hd)]

    def ready(self):
        self.health()
        return all(items and items[0][0] <= clock()-WINDOW and
                   sum(t >= clock()-WINDOW for t,_ in items)>=n and clock()-items[-1][0]<limit
                   for items,n,limit in ((self.audio,100,1.),(self.video,6,2.)))

    def ready_hd(self):
        return (self.ready() and self.hd and clock()-self.hd[-1][0]<.8
                and sum(t>clock()-WINDOW for t,_ in self.hd)>=35)

    def changed(self, at=None):
        assert not self.after and self.started
        self.cut = clock() if at is None else at
        video = self.client.video
        if video.reserve_out:
            self.stamps["videoOutAtCut"]=self.cut
        if self.peer in video.reserve_in:
            self.stamps["videoInAtCut"]=self.cut
        self.after = True

    def result(self):
        self.health()
        now = clock()
        if not self.after or not self.ready() or self.client.session.phase!="connected":
            return None
        for items in (self.audio,self.video):
            if not any(self.cut<=t<=now-WINDOW and mark for t,mark in items):
                return None
        hd=hd_stats(self.hd,self.audio,self.cut,now)
        if not hd or hd[2]<80 or self.frame_size!=(1280,720) or now-self.hd[-1][0]>.55:
            return None
        return dict(hd=hd,audio=summary(self.audio,self.cut,now,True),
                    video=summary(self.video,self.cut,now,False),
                    stages=stage_times(self.stamps,self.cut),
                    width=self.frame_size[0],height=self.frame_size[1],paused=int(self.paused))

    async def close(self):
        self.job.cancel()
        await asyncio.gather(self.job,return_exceptions=True)
        if self.client.room:
            await self.client.command("airLeave",{})
        self.source.unlink(missing_ok=True)
        self.source.with_suffix(".tmp").unlink(missing_ok=True)
