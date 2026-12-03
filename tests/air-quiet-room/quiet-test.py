"""Verify that the first voiced record flushes already encoded silent records."""
import asyncio
import os
from contextlib import nullcontext
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest
from unittest.mock import patch


here=Path(__file__).resolve().parent
with patch("ctypes.CDLL") if os.name=="nt" else nullcontext():
    ns=runpy.run_path(str(here/"voice_subject.py"))
quiet=ns["QuietRoomRecord"]
transmit=ns["Room"].transmit


class Flush(unittest.IsolatedAsyncioTestCase):
    async def test_only_exact_digital_quiet_on_distant_camera_gets_marker(self):
        source,distant,near=asyncio.Queue(),asyncio.Queue(),asyncio.Queue()
        zero=bytes(1920)
        barely_audible=b"\x01"+bytes(1919)
        class Encoder:
            def __init__(self,**kwargs): pass
            def encode(self,pcm): return pcm[:1]
            def close(self): pass
        s=SimpleNamespace(muted=False,devices=SimpleNamespace(read=source.get),
                          noise=SimpleNamespace(process=lambda data:data),local=SimpleNamespace(feed=lambda data:None))
        room=SimpleNamespace(session=s,ready=asyncio.Event(),members={"far":(None,SimpleNamespace(distant_video={1}),distant),
                                                                      "near":(None,SimpleNamespace(distant_video=set()),near)})
        room.ready.set()
        with patch.dict(ns["Room"].broadcast.__globals__,Opus=Encoder):
            job=asyncio.create_task(ns["Room"].broadcast(room))
            try:
                for pcm,marked in [(zero,False)]*4+[(zero,True),(barely_audible,False),(zero,False)]:
                    source.put_nowait(pcm)
                    for queue,expected in ((distant,marked),(near,False)):
                        row=await asyncio.wait_for(queue.get(),1)
                        self.assertEqual(isinstance(row,quiet),expected)
                        self.assertEqual(row,b"\x00\x01"+pcm[:1])
            finally:
                job.cancel()
                await asyncio.gather(job,return_exceptions=True)

    async def test_quiet_batch_has_fixed_bound_and_nonquiet_wakes_it(self):
        source,wire=asyncio.Queue(),asyncio.Queue()
        class Writer:
            write=staticmethod(wire.put_nowait)
            async def drain(self):
                pass
        job=asyncio.create_task(transmit(None,Writer(),source,SimpleNamespace(distant_video={1})))
        try:
            source.put_nowait(b"onset")
            self.assertEqual(await asyncio.wait_for(wire.get(),1),b"onset")
            source.put_nowait(quiet(b"q"))
            await asyncio.sleep(.003)
            source.put_nowait(b"quiet voiced content")
            self.assertEqual(await asyncio.wait_for(wire.get(),.045),b"qquiet voiced content")
            for name in (b"a",b"b",b"c",b"d"):
                source.put_nowait(quiet(name))
                await asyncio.sleep(.002)
            self.assertEqual(await asyncio.wait_for(wire.get(),.045),b"abcd")
            source.put_nowait(quiet(b"tail"))
            self.assertEqual(await asyncio.wait_for(wire.get(),.2),b"tail")
        finally:
            await asyncio.sleep(.005)
            job.cancel()
            await asyncio.gather(job,return_exceptions=True)

    async def test_revoke_releases_held_quiet_without_extra_write(self):
        source,wire=asyncio.Queue(),asyncio.Queue()
        class Writer:
            write=staticmethod(wire.put_nowait)
            async def drain(self):
                pass
        job=asyncio.create_task(transmit(None,Writer(),source,SimpleNamespace(distant_video={1})))
        try:
            source.put_nowait(b"word")
            await asyncio.wait_for(wire.get(),1)
            source.put_nowait(quiet(b"pending"))
            await asyncio.sleep(.008)
            self.assertTrue(source.empty() and wire.empty())
        finally:
            job.cancel()
            await asyncio.gather(job,return_exceptions=True)
        self.assertTrue(wire.empty())


if __name__=="__main__":
    unittest.main()
