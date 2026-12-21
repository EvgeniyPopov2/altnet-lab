"""Policy, backpressure and fallback checks. No devices, profiles or network needed."""
import asyncio
from itertools import combinations
from pathlib import Path
import runpy
import struct
import unittest
from types import SimpleNamespace
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]/"browser/tor-browser/linux"
media = runpy.run_path(str(root/"air_live.py"))
tracks = runpy.run_path(str(root/"air_tracks.py"))
Viewer = media["Viewer"]


class Adaptive(unittest.TestCase):
    def test_shared_encoders_never_exceed_requested_ceilings(self):
        for size in range(1, 6):
            for caps in combinations(range(5), size):
                result = media["layers"](caps)
                self.assertLessEqual(len(set(result.values())), 3)
                self.assertEqual(result[min(caps)], min(caps))
                self.assertTrue(all(result[n] >= n for n in caps))

    def test_stable_route_recovers_faster_only_until_a_failed_probe(self):
        a, b = Viewer(tracks, 0), Viewer(tracks, 0)
        start = a.quality.last_change + 1
        for offset in range(21):
            t = start+offset*.1
            a.pressure = t+.5
            a.choose(t, 0)
            self.assertEqual(b.choose(t, 0), 0)
        self.assertGreater(a.quality.level, 1)
        level = a.quality.level
        a.acknowledge(start+3, True)
        self.assertEqual(a.choose(start+5.1, 0), level-1)
        a.pressure = start+7
        a.choose(start+5.2, 0)
        self.assertEqual(a.choose(start+6.2, 0), level)
        a.acknowledge(start+7, True)
        self.assertEqual(a.choose(start+9.2, 0), level)
        self.assertEqual(a.choose(start+13.2, 0), level-1)

    def test_switch_discards_previous_reference_chain(self):
        p = Viewer(tracks, 0)
        p.put(0, 0, b"key", True)
        p.put(1, 100, b"delta", False)
        self.assertFalse(p.queue.ready.is_set())
        p.put(1, 200, b"key", True)
        self.assertEqual(p.queue.pop(), (200, b"key"))
        for t in range(30):
            p.put(1, 201+t, bytes(90000), False)
        self.assertTrue(p.queue.dropped and p.queue.need_key)

    def test_gpu_failure_resumes_in_software_on_the_same_frame(self):
        layer = media["Layer"].__new__(media["Layer"])
        layer.mode = (1280,720,30,1500000)
        frame = SimpleNamespace()
        layer.graph = SimpleNamespace(push=lambda _: None, pull=lambda: frame)
        layer.hardware, layer.gpu, layer.encoder = ["test"], None, None
        layer.force_key = True
        cpu = SimpleNamespace(open=lambda: None, encode=lambda x:[b"encoded"])
        av = SimpleNamespace(CodecContext=SimpleNamespace(create=lambda *_:cpu))
        with patch.dict("sys.modules", {"av":av}), patch.dict(layer.encode.__globals__,
                {"Vaapi":lambda *_: (_ for _ in ()).throw(OSError())}):
            self.assertEqual(layer.encode(frame, 123), b"encoded")
            self.assertEqual(frame.pict_type, "I")
            self.assertFalse(layer.hardware)
            self.assertEqual(layer.encode(frame, 156), b"encoded")
            self.assertEqual(frame.pict_type, "NONE")


class Access(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        lobby = SimpleNamespace(pending={}, known={"guest":({"device":"phone"},None)},route_current=lambda:True)
        self.live = media["Live"](lobby, tracks, {}, {}, None)
        self.key = "c123456789012345:123"
        self.member = dict(id="guest", device="phone", epoch=1)
        self.open = dict(live=self.key, action="host", format="720p30", source="screen",allow=[self.member])

        async def hold(*_):
            await asyncio.Future()
        self.live.produce = self.live.connect = hold

    async def asyncTearDown(self):
        self.live.close()
        await asyncio.sleep(0)

    async def test_old_grant_cannot_be_restored_by_poll(self):
        await self.live.command("airTrackOpen", self.open)
        self.assertTrue(self.live.allowed)
        await self.live.command("airTrackPoll", dict(live=self.key, allow=[dict(self.member,epoch=2)]))
        await self.live.command("airTrackPoll", self.open)
        self.assertFalse(self.live.allowed)
        self.assertFalse(self.live.mic)
        with self.assertRaises(ValueError):
            await self.live.serve(self.member,dict(live=self.key,part="audio",source="screen",
                                  format="720p30",limit=0),None,None)

    async def test_pin_session_and_explicit_start(self):
        for args in [dict(self.open,allow=[dict(self.member,device="other")]),
                     dict(self.open,source="file"),dict(self.open,live="wrong")]:
            with self.assertRaises(ValueError):
                await self.live.command("airTrackOpen", args)
        await self.live.command("airTrackOpen", self.open)
        with self.assertRaises(ValueError):
            await self.live.command("airTrackStop", {"live":self.key+"1"})
        self.assertEqual(self.live.active,self.key)

    async def test_viewer_cannot_capture_and_rejects_malformed_video_before_decode(self):
        await self.live.command("airTrackOpen",dict(self.open,action="watch",host="guest",device="phone"))
        with self.assertRaises(ValueError):
            await self.live.command("airTrackOpen",dict(live=self.key,action="mic"))
        for blob in (media["VIDEO"].pack(1000000,1,0),
                     media["VIDEO"].pack(10,1,0)+b"\x10\x00\x00\x9d\x01\x2a"+struct.pack("<HH",640,360),
                     media["VIDEO"].pack(4,1,1)+b"\x11\x00\x00\x00"):
            reader=asyncio.StreamReader()
            reader.feed_data(blob)
            with self.assertRaises(ValueError):
                await self.live.read_video(reader,None)


if __name__ == "__main__":
    unittest.main()
