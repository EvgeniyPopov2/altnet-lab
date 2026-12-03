"""Бюджет повторного захвата: настоящие Tracks/run/worker, сеть и устройство — фикстуры."""
import asyncio
import importlib.util
import io
import json
from pathlib import Path
import struct
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
LINUX = HERE.parent / "browser/tor-browser/linux"
sys.path.insert(0, str(LINUX))
import air_tracks as tracks
import air_capture as capture

spec = importlib.util.spec_from_file_location("resume_fixture", HERE / "air-track-resume.py")
legacy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(legacy)


class ResumeBudget(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.fx = None
        self.clock = patch.object(tracks, "time", SimpleNamespace(monotonic=lambda: self.fx.now if self.fx else 100.))
        self.clock.start()
        self.fx = legacy.Fixture()

    async def asyncTearDown(self):
        await self.fx.close()
        self.clock.stop()

    async def open_low(self, level=3):
        f = self.fx
        opened = await f.open()
        await f.flush()
        self.assertEqual(len(f.starts), 1)
        # Настоящий адаптер снижает ступень при устойчивой перегрузке.
        while f.tracks.quality.level < level:
            f.now += 1.
            for q in f.tracks.targets.values():
                q.pressure_until, q.pressure_reason = f.now + 1., "queue"
            f.tracks.adapt()
            f.now += .4
            f.tracks.adapt()
            await f.poll()
        await f.poll()
        return opened["id"]

    async def resume(self):
        f = self.fx
        f.tracks.disconnected("b")
        await f.flush()
        await f.tick(.3)
        self.assertIsNotNone(f.tracks.local)

    async def test_repeated_resume_preserves_actual_adapted_level_and_new_wire(self):
        f = self.fx
        control = await self.open_low()
        previous = f.tracks.local["id"]
        for expected in (3, 4):
            await self.resume()
            self.assertEqual(f.tracks.quality.level, expected)
            self.assertEqual(f.tracks.control_id(), control)
            self.assertNotEqual(f.tracks.local["id"], previous)
            self.assertEqual(f.tracks.local["format"], "720p30")
            self.assertEqual(f.tracks.resume.maximum, "1080p60")
            self.assertAlmostEqual(f.tracks.quality.last_change, f.now)
            previous = f.tracks.local["id"]
            if expected == 3:
                for q in f.tracks.targets.values():
                    q.pressure_until, q.pressure_reason = f.now + 2., "queue"
                f.tracks.adapt()
                f.now += 1.
                f.tracks.adapt()
                await f.poll()
                self.assertEqual(f.tracks.quality.level, 4)

    async def test_new_explicit_consent_and_screen_start_at_maximum(self):
        f = self.fx
        old = await self.open_low()
        await self.resume()
        await f.command("airTrackStop", dict(room=f.lobby.room, id=old))
        await f.flush()
        fresh = await f.open()
        await f.flush()
        self.assertNotEqual(fresh["id"], old)
        self.assertEqual(f.tracks.quality.level, 0)
        await f.command("airTrackStop", dict(room=f.lobby.room, id=fresh["id"]))
        await f.flush()
        f.tracks.start("screen", "720p30")
        self.assertIsNone(f.tracks.resume)
        self.assertEqual(f.tracks.quality.level, 0)

    async def test_changed_authority_or_expired_consent_cannot_reuse_low_budget(self):
        changes = (
            lambda f: setattr(f.lobby, "device", "other-profile"),
            lambda f: f.lobby.known.__setitem__("b", (f.lobby.known["b"][0], b"new-pin")),
            lambda f: f.physical.__setitem__("video2", ("other-camera", 1, 2, 3)),
            lambda f: setattr(f.lobby, "room", "other-room"),
            lambda f: setattr(f, "now", f.tracks.resume.deadline + .1),
        )
        for index, change in enumerate(changes):
            with self.subTest(case=index):
                if index:
                    await self.fx.close()
                    self.fx = legacy.Fixture()
                f = self.fx
                await self.open_low()
                f.tracks.interrupted()
                await f.flush()
                change(f)
                await f.tick(.3)
                self.assertIsNone(f.tracks.resume)
                self.assertIsNone(f.tracks.local)
                self.assertEqual(len(f.starts), 1)

    async def test_cancel_during_low_budget_wait_does_not_restart(self):
        f = self.fx
        control = await self.open_low()
        f.members.pop("b")
        f.tracks.interrupted()
        await f.command("airTrackStop", dict(room=f.lobby.room, id=control))
        await f.tick(1.)
        self.assertIsNone(f.tracks.resume)
        self.assertIsNone(f.tracks.local)
        self.assertEqual(len(f.starts), 1)

    async def test_outage_and_missing_or_stale_ack_do_not_age_into_an_upshift(self):
        f = self.fx
        await self.open_low()
        member = f.members.pop("b")
        f.tracks.interrupted()
        await f.tick(30.)
        f.members["b"] = member
        await f.tick(.3)
        self.assertEqual(f.tracks.quality.level, 3)
        for _ in range(10):
            f.now += 1.
            await f.poll()
            self.assertEqual(f.tracks.adapt(), 3)
        # Даже после подтверждения согласия просроченные ACK не разрешают рост.
        f.tracks.resume.awaiting.clear()
        for q in f.tracks.targets.values():
            q.acked_until = f.now - .01
        self.assertEqual(f.tracks.adapt(), 3)

    async def test_fresh_delivery_can_restore_all_steps_at_original_six_seconds(self):
        f = self.fx
        await self.open_low()
        await self.resume()
        f.tracks.resume.awaiting.clear()
        f.tracks.resume.deadline = 0.
        for expected in (2, 1, 0):
            start = f.now
            for second in range(1, 7):
                f.now = start + second
                await f.poll()
                for q in f.tracks.targets.values():
                    q.acked_until = f.now + 3.
                actual = f.tracks.adapt()
                self.assertEqual(actual, expected if second == 6 else expected + 1)

    async def test_actual_frame_ack_refreshes_only_current_queue(self):
        f = self.fx
        await self.open_low()
        await self.resume()
        q = f.tracks.targets["b"]
        reader = asyncio.StreamReader()
        writes = []
        class Writer:
            def write(self, data): writes.append(data)
            async def drain(self): pass
            def close(self): pass
        async def route(*_): return reader, Writer()
        f.tracks.media_stream = route
        reader.feed_data(b"A")
        q.put(0, legacy.KEY_FRAME, True)
        async def count(name, value):
            async def waiting():
                while f.tracks.stages[name] < value:
                    await asyncio.sleep(0)
            await asyncio.wait_for(waiting(), 1)
        await count("sent", 1)
        self.assertEqual(getattr(q, "acked_until", 0), 0)
        reader.feed_data(tracks.track_ack(False, 220))
        await count("acked", 1)
        self.assertGreater(q.acked_until, f.now)
        self.assertEqual(f.tracks.targets["c"].acked_until, 0)
        self.assertEqual(f.tracks.resume.awaiting, {"c"})
        self.assertEqual(b"".join(writes), tracks.HEADER.pack(0, len(legacy.KEY_FRAME)) + legacy.KEY_FRAME)


class ChildBudget(unittest.IsolatedAsyncioTestCase):
    async def test_run_passes_level_in_spawn_settings_before_any_child_reply(self):
        desc = {"source": "camera", "codec": "vp8"}
        owner = SimpleNamespace(local=desc, quality=SimpleNamespace(level=3))
        settings = []
        class SpawnObserved(RuntimeError): pass
        async def spawn(*args, **kwargs):
            settings.append(json.loads(args[-1]))
            raise SpawnObserved()
        with patch.object(capture.asyncio, "create_subprocess_exec", spawn):
            with self.assertRaises(SpawnObserved):
                await capture.run(owner, desc, (1280,720,30), lambda _: ["-i", "/dev/fixture"],
                                  "video2", tracks.MAX_FRAME, modes=tracks.spatial_modes("720p30",3,"camera"))
        self.assertEqual(len(settings[0]), 10)
        self.assertEqual(settings[0][-1], 3)


def first_frame(level, real_av=False):
    modes = tracks.spatial_modes("720p30", 3, "camera")
    settings = [[1280,720,30], "video4linux2", "fixture", {}, tracks.MAX_FRAME,
                modes, False, False, False, level]
    output = io.BytesIO()
    encoder_seen = []
    if real_av:
        import av
        frame = av.VideoFrame(1280,720,"yuv420p")
        for plane in frame.planes: plane.update(bytes(plane.buffer_size))
        frame.time_base = capture.Fraction(1,1000)
    else:
        frame = SimpleNamespace()
        class Encoder:
            def open(self):
                encoder_seen.append((self.width,self.height,int(self.framerate),self.bit_rate))
            def encode(self, picture):
                data = b"\x10\x00\x00\x9d\x01\x2a" + struct.pack("<HH",self.width,self.height)
                class Packet:
                    size = len(data)
                    is_keyframe = True
                    def __bytes__(self): return data
                return [Packet()]
        av = SimpleNamespace(CodecContext=SimpleNamespace(create=lambda *_:Encoder()))
    class Capture:
        def __enter__(self): return self
        def __exit__(self,*_): pass
        def decode(self,**_): yield frame
    ticks = iter((1.,1.04,1.04,1.04))
    with patch.dict(sys.modules, {"av":av}), \
            patch.object(capture,"open_capture",return_value=Capture()), \
            patch.object(capture,"render_devices",return_value=iter(())), \
            patch.object(capture.sys,"stdin",SimpleNamespace(fileno=lambda:0)), \
            patch.object(capture.sys,"stdout",SimpleNamespace(buffer=output)), \
            patch.object(capture.select,"select",return_value=([],[],[])), \
            patch.object(capture,"time",SimpleNamespace(monotonic=lambda:next(ticks))):
        if real_av:
            capture.worker(settings)
        else:
            av.open = lambda *a,**kw:None
            graph = SimpleNamespace(push=lambda _:None,pull=lambda:SimpleNamespace())
            with patch.object(capture,"capture_graph",return_value=graph):
                capture.worker(settings)
    raw = output.getvalue()
    size,stamp,flags = capture.RECORD.unpack(raw[:capture.RECORD.size])
    packet = raw[capture.RECORD.size:]
    assert size == len(packet) and size > 0
    return packet,encoder_seen


class FirstWorkerFrame(unittest.TestCase):
    def test_actual_worker_first_encoder_uses_chosen_geometry_rate_and_fps(self):
        for level in (0,2,3,4):
            with self.subTest(level=level):
                packet,seen = first_frame(level)
                expected = tracks.spatial_modes("720p30",3,"camera")[level]
                self.assertEqual(seen,[expected])
                self.assertEqual(struct.unpack_from("<HH",packet,6),expected[:2])

    def test_invalid_initial_level_rejected_before_capture_open(self):
        for level in (-1,5,True,"3"):
            with self.subTest(level=level), patch.dict(sys.modules,{"av":SimpleNamespace()}), \
                 patch.object(capture.sys,"stdin",SimpleNamespace(fileno=lambda:0)), \
                 patch.object(capture,"open_capture") as opened:
                with self.assertRaises(ValueError):
                    capture.worker([[1280,720,30],"video4linux2","fixture",{},tracks.MAX_FRAME,
                                    tracks.spatial_modes("720p30",3,"camera"),False,False,False,level])
                opened.assert_not_called()

    @unittest.skipUnless(importlib.util.find_spec("av"), "Actual PyAV encoder requires native CI dependency")
    def test_real_vp8_first_packet_decodes_at_initial_budget(self):
        import av
        for level in (0,2,4):
            packet,_ = first_frame(level,True)
            decoded, = av.CodecContext.create("vp8","r").decode(av.Packet(packet))
            self.assertEqual((decoded.width,decoded.height),tracks.spatial_modes("720p30",3,"camera")[level][:2])


if __name__ == "__main__":
    if "--require-native" in sys.argv:
        # CI после установки python3-av: отсутствие настоящего кодека — ошибка.
        sys.argv.remove("--require-native")
        import av
    unittest.main()
