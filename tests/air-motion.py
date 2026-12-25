"""Передача разных кадров, изменение профиля и отклонение повреждённого заголовка VP8."""
import asyncio
from contextlib import asynccontextmanager
import io
import os
import time
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from PIL import Image, ImageDraw

sys.path.insert(0,os.environ.get("ALTNET_TEST_LINUX",str(Path(__file__).resolve().parents[1]/"browser/tor-browser/linux")))
import air_motion as motion


class Motion(unittest.IsolatedAsyncioTestCase):
    def test_speech_and_load_gate_hd(self):
        self.assertTrue(motion.allow_hd(14,.6,.5,0,10))
        for args in [(14,.6,.5,1,10),(14,1.3,.5,0,10),(10,.6,.5,0,10),(14,.6,.5,0,42)]:
            self.assertFalse(motion.allow_hd(*args))
        self.assertTrue(motion.voice_warning(SimpleNamespace(reserve_ms=lambda:0)))
        self.assertFalse(motion.voice_warning(SimpleNamespace(reserve_ms=lambda:310)))

    async def test_720p_needs_negotiation_and_preserves_wire_limits(self):
        with Image.new("RGB",(1280,720),"blue") as im:
            src=io.BytesIO()
            im.save(src,"JPEG")
        async with motion.codec_worker("encode") as enc,motion.codec_worker("decode") as dec:
            for mode in (1,motion.HD_START,4,4,1,4):
                data=await enc(mode,src.getvalue())
                self.assertLessEqual(len(data),motion.WIRE_LIMIT)
                jpeg=await dec(motion.WIRE_MODE[mode],data)
                with Image.open(io.BytesIO(jpeg)) as image:
                    self.assertEqual(image.size,motion.MODES[mode][:2])
        reader=asyncio.StreamReader()
        reader.feed_data(bytes([motion.HD_START,0,64]))
        with self.assertRaises(ValueError):
            await motion.receive(reader,Mock(),lambda:True,Mock(),Mock(),hd=True)
        reader=asyncio.StreamReader()
        reader.feed_data(bytes([4,0,64]))
        with self.assertRaises(ValueError):
            await motion.receive(reader,Mock(),lambda:True,Mock(),Mock())

    async def test_real_hd_drops_on_speech_warning_and_returns_without_second_audio_prefill(self):
        import voice_transport as voice
        video, feedback, sound = (asyncio.StreamReader() for _ in range(3))
        meter = voice.Meter()
        meter.distant_video.add("camera")
        played, modes = [], []
        done = asyncio.Event()
        codec = voice.Opus(speech_budget=True)
        async def drain():
            await asyncio.sleep(0)
        def sink(reader):
            return SimpleNamespace(write=reader.feed_data, drain=drain)
        async def play(pcm):
            self.assertEqual(len(pcm), 2*voice.SAMPLES)
            played.append(time.monotonic())
        async def mic():
            stamp=time.monotonic()
            while True:
                data=codec.encode(b"\x10\x02"*voice.SAMPLES)
                sound.feed_data(len(data).to_bytes(2,"big")+data)
                stamp+=.02
                await asyncio.sleep(max(0,stamp-time.monotonic()))
        def display(jpeg):
            with Image.open(io.BytesIO(jpeg)) as image:
                size=image.size
            if not modes or size!=modes[-1]:
                modes.append(size)
            if modes[-3:]==[(1280,720),(320,180),(1280,720)]:
                done.set()
        warned = False
        def remaining():
            nonlocal warned
            if not warned and (1280,720) in modes:
                warned=True
                return 40
            return meter.reserve_ms()
        samples=[]
        for color in ("navy","blue"):
            with Image.new("RGB",(1280,720),color) as im:
                jpeg=io.BytesIO()
                im.save(jpeg,"JPEG")
                samples.append(jpeg.getvalue())
        def capture():
            index=int(time.monotonic()*15)
            return index,samples[index%2]
        tasks = [asyncio.create_task(job) for job in (
            mic(),voice.Session.receive(SimpleNamespace(),sound,codec,meter,SimpleNamespace(play=play)),
            motion.send(feedback,sink(video),lambda:True,capture,.05,lambda *_:None,hd=True),
            motion.receive(video,sink(feedback),lambda:True,display,
                           SimpleNamespace(reserve_ms=remaining,audio_delayed=meter.audio_delayed),hd=True),
            done.wait())]
        try:
            finished,_=await asyncio.wait(tasks,timeout=36,return_when=asyncio.FIRST_COMPLETED)
            for task in finished:task.result()
            self.assertTrue(done.is_set(),modes)
            self.assertTrue(warned)
            self.assertGreater(len(played),400)
            self.assertLess(max(b-a for a,b in zip(played,played[1:])),.08)
        finally:
            for task in tasks:task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
            codec.close()

    def test_budgeted_opus_keeps_every_twenty_millisecond_block(self):
        import voice_transport as voice
        codec=voice.Opus(speech_budget=True)
        try:
            for _ in range(40):
                frame=codec.encode(os.urandom(2*voice.SAMPLES))
                self.assertLessEqual(len(frame),64)
                self.assertEqual(len(codec.decode(frame)),2*voice.SAMPLES)
        finally:
            codec.close()

    async def test_voice_queue_preempts_an_already_encoded_keyframe(self):
        wire=[]
        blocked=True
        emitted=asyncio.Event()
        def write(data):
            nonlocal blocked
            wire.append(data)
            blocked=True
            emitted.set()
        @asynccontextmanager
        async def worker(direction):
            yield AsyncMock(return_value=b"k"*1500)
        with patch.object(motion,"codec_worker",worker):
            task=asyncio.create_task(motion.send(asyncio.StreamReader(),
                SimpleNamespace(write=write,drain=AsyncMock()),lambda:True,lambda:(1,b"source"),
                .5,lambda *_:None,voice_waiting=lambda:blocked))
            try:
                await asyncio.sleep(.17)
                self.assertEqual(wire,[])
                blocked=False
                await asyncio.wait_for(emitted.wait(),1)
                emitted.clear()
                await asyncio.sleep(.20)
                self.assertEqual(list(map(len,wire)),[motion.RECORD_BYTES])
                blocked=False
                await asyncio.wait_for(emitted.wait(),1)
                self.assertEqual(b"".join(wire),bytes([1])+int(1500).to_bytes(2,"big")+b"k"*1500)
            finally:
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)

    async def test_real_encoder_decoder_and_profile_changes(self):
        async with motion.codec_worker("encode") as encode, motion.codec_worker("decode") as decode:
            previous = None
            inter = 0
            for n, mode in enumerate([1]*12 + [0]*5 + [3]*6 + [0]*4 + [2]*4 + [1]*4):
                image = Image.new("RGB",(640,360),"red")
                ImageDraw.Draw(image).rectangle((n*12,80,n*12+100,190),fill="blue")
                source = io.BytesIO()
                image.save(source,"JPEG")
                packet = await encode(mode,source.getvalue())
                self.assertTrue(motion.valid_packet(packet,mode,mode!=previous))
                if packet[0] & 1:
                    inter += 1
                    self.assertFalse(motion.valid_packet(packet,mode,True))
                else:
                    self.assertFalse(motion.valid_packet(packet[:6]+b"\xff\xff"+packet[8:],mode,False))
                wire_mode = motion.WIRE_MODE[mode]
                if mode==3:
                    self.assertEqual(wire_mode,0)
                    self.assertEqual(motion.MODES[mode][:3],motion.MODES[wire_mode][:3])
                    self.assertLess(motion.MODES[mode][3],motion.MODES[0][3])
                jpeg = await decode(wire_mode,packet)
                with Image.open(io.BytesIO(jpeg)) as picture:
                    self.assertEqual(picture.size,motion.MODES[mode][:2])
                    r,g,b=picture.getpixel((int((n*12+50)*picture.width/640),picture.height//3))
                    self.assertGreater(b,max(r,g)+100)
                previous = mode
            self.assertGreater(inter,12)

    async def test_reject_invalid_mode_and_length(self):
        self.assertFalse(motion.valid_packet(bytes(20),len(motion.MODES),True))
        self.assertFalse(motion.valid_packet(bytes(motion.WIRE_LIMIT+1),0,True))

    async def test_delayed_tcp_burst_preserves_stream_and_decoder_budget(self):
        reader = asyncio.StreamReader()
        header = lambda data: bytes([1])+len(data).to_bytes(2,"big")+data
        key = b"\x10\x00\x00\x9d\x01\x2a\x40\x01\xb4\x00"
        reader.feed_data(header(key)+header(b"\x11\x00\x00\x00")*43)
        times = []
        finished = asyncio.Event()
        @asynccontextmanager
        async def worker(direction):
            async def decode(mode,data):
                times.append(time.monotonic())
                if len(times)==44:
                    finished.set()
                return b"picture"
            yield decode
        writer = SimpleNamespace(write=Mock(),drain=AsyncMock())
        meter = SimpleNamespace(audio_delayed=lambda **kwargs:False)
        with patch.object(motion,"codec_worker",worker):
            session = asyncio.create_task(motion.receive(reader,writer,lambda:True,Mock(),meter))
            try:
                await asyncio.wait_for(finished.wait(),3)
                self.assertEqual(writer.write.call_count,11)
                self.assertGreaterEqual(times[-1]-times[0],.40)
            finally:
                session.cancel()
                await asyncio.gather(session,return_exceptions=True)

    async def test_cinema_prebuffers_but_checks_permission_again_before_playout(self):
        import voice_transport as voice
        for cinema, revoke in ((False,False),(True,False),(True,True)):
            meter = voice.Meter()
            meter.identity = "guest"
            reader = asyncio.StreamReader()
            decoded = asyncio.Event()
            played = asyncio.Event()
            allowed = True
            session = SimpleNamespace(cinema_playout=cinema,may_hear=lambda who: allowed and who=="guest")
            def decode(data):
                decoded.set()
                return data * voice.SAMPLES*2
            async def play(pcm):
                played.set()
            reader.feed_data(b"\x00\x01m")
            task = asyncio.create_task(voice.Session.receive(session,reader,SimpleNamespace(decode=decode),
                                                            meter,SimpleNamespace(play=play)))
            try:
                await asyncio.wait_for(decoded.wait(),1)
                if cinema:
                    await asyncio.sleep(.035)
                    self.assertFalse(played.is_set())
                if revoke:
                    allowed=False
                    await asyncio.sleep(.25)
                    self.assertFalse(played.is_set())
                    self.assertFalse(task.done())
                else:
                    await asyncio.wait_for(played.wait(),1)
            finally:
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)

    async def test_enabling_distant_video_during_playback_keeps_speech_running(self):
        import voice_transport as voice
        reader = asyncio.StreamReader()
        meter = voice.Meter()
        played = []
        complete = asyncio.Event()
        async def play(pcm):
            played.append((pcm[0],time.monotonic()))
            if len(played)==5:
                meter.distant_video.add("new camera")
            if len(played)==18:
                complete.set()
        reader.feed_data(b"".join(b"\x00\x01"+bytes([n]) for n in range(1,19)))
        codec = Mock(decode=lambda data: data * voice.SAMPLES*2)
        task = asyncio.create_task(voice.Session.receive(SimpleNamespace(),reader,codec,meter,SimpleNamespace(play=play)))
        try:
            await asyncio.wait_for(complete.wait(),2)
            self.assertEqual([n for n,_ in played],list(range(1,19)))
            self.assertLess(played[5][1]-played[4][1],.08)
            self.assertGreater(played[-1][1]-played[5][1],.20)
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)

    async def test_recovered_camera_does_not_stop_playing_speech_for_another_prefill(self):
        import voice_transport as voice
        reader = asyncio.StreamReader()
        meter = voice.Meter()
        self.assertFalse(meter.video_playout())
        meter.video_until=time.monotonic()+12
        played = []
        complete = asyncio.Event()
        async def play(data):
            played.append(time.monotonic())
            if len(played)==10:
                meter.distant_video.add("camera")
            if len(played)==14:
                meter.distant_video.clear()
            if len(played)==18:
                meter.distant_video.add("camera")
            if len(played)==25:
                complete.set()
        reader.feed_data(b"\x00\x01m"*25)
        codec = Mock(decode=lambda data: data * voice.SAMPLES*2)
        task = asyncio.create_task(voice.Session.receive(SimpleNamespace(), reader, codec, meter, SimpleNamespace(play=play)))
        try:
            await asyncio.wait_for(complete.wait(), 2)
            self.assertLess(max(b-a for a,b in zip(played,played[1:])), .08)
            self.assertGreater(played[-1]-played[0], .30)
            meter.distant_video.clear()
            meter.video_until=time.monotonic()-1
            self.assertFalse(meter.video_playout())
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)

    async def test_audio_arriving_in_bursts_plays_in_order_without_the_network_gap(self):
        import voice_transport as voice
        reader = asyncio.StreamReader()
        meter = voice.Meter()
        meter.distant_video.add(object())
        played = []
        async def play(data):
            played.append((data, time.monotonic()))
        output = SimpleNamespace(play=play)
        codec = Mock(decode=lambda data: data * voice.SAMPLES*2)
        task = asyncio.create_task(voice.Session.receive(SimpleNamespace(),reader,codec,meter,output))
        try:
            for first in (1, 9, 17):
                reader.feed_data(b"".join(b"\x00\x01"+bytes([n]) for n in range(first, first+8)))
                await asyncio.sleep(.16)
            async def finished():
                while len(played)<24:
                    await asyncio.sleep(.01)
            await asyncio.wait_for(finished(),2)
            self.assertEqual([data[0] for data,_ in played],list(range(1,25)))
            self.assertLess(max(b[1]-a[1] for a,b in zip(played,played[1:])),.08)
            # Первые 120 мс передаются в буфер устройства одним блоком.
            self.assertGreater(played[-1][1]-played[0][1],.30)
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)


if __name__ == "__main__":
    unittest.main()
