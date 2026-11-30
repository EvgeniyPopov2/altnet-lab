"""Format, congestion feedback and compatibility of the two camera protocols."""
import asyncio
import io
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

from PIL import Image

camera=runpy.run_path(str(Path(__file__).resolve().parents[1]/"browser/tor-browser/linux/air_video.py"))
low,normal,high=camera["PROFILES"]


def jpeg(width,height):
    out=io.BytesIO()
    Image.new("RGB",(width,height),(85,55,190)).save(out,"JPEG")
    return out.getvalue()


class Quality(unittest.TestCase):
    def test_hysteresis_and_independent_receivers(self):
        quality=camera["LinkQuality"]()
        other=camera["LinkQuality"]()
        for t in (0,1,2,3,3.9):
            quality.observe(.19,.18,False,t)
            self.assertEqual(quality.level,1)
        quality.observe(.19,.18,False,4.1)
        self.assertEqual(quality.level,2)
        quality.observe(.24,.18,False,5)
        self.assertEqual(quality.level,2)
        quality.observe(.24,.18,False,6)
        self.assertEqual(quality.level,1)
        quality.observe(.18,.18,True,7)
        self.assertEqual(quality.level,0)
        self.assertEqual(other.level,1)

    def test_encoder_limits_and_version_one_geometry(self):
        source=jpeg(640,360)
        frames=camera["encode_frame"](source,(low,normal,high))
        for p in (low,normal,high):
            self.assertTrue(camera["frame_ok"](frames[p]))
            self.assertLessEqual(len(frames[p]),p.limit)
            self.assertEqual(camera["frame_ok"](frames[p],(normal,)),p==normal)
        self.assertFalse(camera["frame_ok"](jpeg(480,270)))
        self.assertFalse(camera["frame_ok"](source[:-2]))
        self.assertFalse(camera["frame_ok"](source[:2]+b"\xff\xe1\x00\x04xx"+source[2:]))
        self.assertEqual(frames[high],source)


class Legacy(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.contact={"id":"peer"}
        self.members={"peer":("peer",Mock(),None)}
        self.lobby=SimpleNamespace(known={"peer":(self.contact,b"pin")},roster=[self.contact],room="same",
            session=SimpleNamespace(phase="connected",room=SimpleNamespace(members=self.members)))
        self.video=camera["Video"](self.lobby)

    async def test_fallback_uses_new_authenticated_stream_and_legacy_frames(self):
        versions=[]
        packet=jpeg(320,180)
        self.video.encoded[normal]=(1,packet)
        legacy=Mock(drain=AsyncMock())
        first=Mock()
        async def reply(n):
            self.members.clear()
            return b"V"
        self.lobby.signal_stream=AsyncMock(side_effect=[
            (SimpleNamespace(read=AsyncMock(return_value=b"")),first),
            (SimpleNamespace(read=AsyncMock(return_value=b"")),Mock()),
            (SimpleNamespace(read=AsyncMock(return_value=b"V"),readexactly=reply),legacy)])
        async def hello(writer,room,version):
            self.assertEqual(room,"same")
            versions.append(version)
        self.lobby.write_video_hello=hello
        await self.video.send("peer",self.members["peer"])
        self.assertEqual(versions,[3,2,1])
        self.assertEqual(self.lobby.signal_stream.await_count,3)
        first.close.assert_called_once()
        legacy.write.assert_called_once_with(len(packet).to_bytes(2,"big")+packet)

    async def test_version_one_receiver(self):
        packet=jpeg(320,180)
        reader=asyncio.StreamReader()
        reader.feed_data(len(packet).to_bytes(2,"big")+packet)
        writer=Mock(drain=AsyncMock())
        task=asyncio.create_task(self.video.receive("peer","same",reader,writer,1))
        try:
            for _ in range(20):
                await asyncio.sleep(.01)
                if self.video.remote: break
            self.assertEqual(self.video.remote["peer"][1],packet)
            self.assertEqual([c.args[0] for c in writer.write.call_args_list],[b"V",b"V"])
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)


if __name__=="__main__":
    unittest.main()
