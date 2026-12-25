"""Format, congestion feedback and compatibility of the two camera protocols."""
import asyncio
import io
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from PIL import Image

camera=runpy.run_path(str(Path(__file__).resolve().parents[1]/"browser/tor-browser/linux/air_video.py"))
low,normal,high=camera["PROFILES"]


def jpeg(width,height):
    out=io.BytesIO()
    Image.new("RGB",(width,height),(85,55,190)).save(out,"JPEG")
    return out.getvalue()


class Quality(unittest.TestCase):
    @unittest.skipUnless(sys.platform=="linux" and Path("/usr/bin/ffmpeg").is_file(), "native Ubuntu capture")
    def test_video_child_yields_cpu_without_reprioritizing_the_microphone(self):
        import os
        voice=runpy.run_path(str(Path(__file__).resolve().parents[1]/"browser/tor-browser/linux/voice_transport.py"))
        priority=os.getpriority(os.PRIO_PROCESS,0)
        # Both processes have only local synthetic inputs. No Pulse connection.
        for args,expected in ((["/usr/bin/ffmpeg","-v","error","-f","lavfi","-i","color=size=64x64",
                                "-f","rawvideo","pipe:1"],min(19,priority+5)),(["/usr/bin/sleep","5"],priority)):
            child=voice["start_audio"](args,True)
            try:
                self.assertEqual(os.getpriority(os.PRIO_PROCESS,child.pid),expected)
                self.assertEqual(os.getpriority(os.PRIO_PROCESS,0),priority)
            finally:
                voice["stop_process"](child)

    def test_receiver_timing_distinguishes_serialization_from_round_trip(self):
        controller=camera["DistantQuality"](.8,0)
        remote=camera["DISTANT"]
        for i in range(85):
            p=remote[controller.level]
            controller.observe(p,1.5,False,i*.3,3600,.43 if i<28 else .035)
            if i==27: self.assertEqual(controller.level,0)
        self.assertEqual(controller.level,2)

    def test_slow_route_uses_several_frames_and_responds_to_queueing(self):
        controller=camera["DistantQuality"](.65,0)
        remote=camera["DISTANT"]
        for i in range(44):
            controller.observe(remote[1],.70,False,i/6,3500)
        self.assertEqual(controller.level,2)
        for i in range(8):
            controller.observe(remote[2],1.6,True,8+i/2,8500)
        self.assertEqual(controller.level,1)

    def test_long_route_encoder_byte_caps(self):
        from random import Random
        source=Image.frombytes("RGB",(640,360),Random(12345).randbytes(640*360*3))
        out=io.BytesIO()
        source.save(out,"JPEG",quality=55)
        distant=camera["DISTANT"]
        frames=camera["encode_frame"](out.getvalue(),distant)
        for profile in distant:
            self.assertLessEqual(len(frames[profile]),profile.limit)
            self.assertTrue(camera["frame_ok"](frames[profile]))

    def test_hall_cadence_keeps_geometry_and_gives_way_to_audio(self):
        controller=camera["LinkQuality"]()
        self.assertEqual(controller.near_profile(True,5,.004),normal)
        controller.level=2
        for args in [(False,5,.001),(True,4,.001),(True,5,.02)]:
            self.assertEqual(controller.near_profile(*args),high)
        p=controller.near_profile(True,5,.004)
        self.assertEqual(p.fps,camera["CAPTURE_FPS"])
        self.assertEqual(p._replace(fps=high.fps),high)
        controller.observe(.015,.004,True,6,p.fps)
        self.assertEqual(controller.near_profile(True,5,.004),normal)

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

    @unittest.skipUnless(sys.platform=="linux","native Ubuntu audio")
    async def test_leave_retries_interrupted_cancellation_and_drains_workers(self):
        voice=runpy.run_path(str(Path(__file__).resolve().parents[1]/"browser/tor-browser/linux/voice_transport.py"))
        session=voice["Session"]()
        session.dynamic=([({"selfName":"test"},None,None,"test")],b"room")
        entered,closed=asyncio.Event(),asyncio.Event()
        async def stalled(*args):
            try:
                entered.set()
                await asyncio.Future()
            except asyncio.CancelledError:
                # Model a read finishing concurrently with the leave request.
                await asyncio.Future()
            finally:
                closed.set()
        with patch.dict(voice["Room"].run.__globals__,Pulse=Mock()),patch.object(voice["Room"],"link",stalled):
            session.join(False)
            await asyncio.wait_for(entered.wait(),1)
            leaving=asyncio.create_task(session.leave())
            try:
                done,_=await asyncio.wait([leaving],timeout=2)
                self.assertIn(leaving,done)
                leaving.result()
                self.assertTrue(closed.is_set())
                self.assertEqual(session.phase,"idle")
                self.assertTrue(all(task.done() for task in session.room.workers))
            finally:
                for task in session.room.workers:
                    task.cancel()
                await asyncio.gather(leaving,return_exceptions=True)

    @unittest.skipUnless(sys.platform=="linux","native Ubuntu audio")
    async def test_late_audio_flushes_without_another_batch_delay(self):
        voice=runpy.run_path(str(Path(__file__).resolve().parents[1]/"browser/tor-browser/linux/voice_transport.py"))
        send=voice["Room"].transmit
        queue=asyncio.Queue()
        frames=[b"\x00\x01"+bytes([i]) for i in range(7)]
        for frame in frames[:5]:
            queue.put_nowait(frame)
        meter=voice["Meter"]()
        meter.distant_video.add("camera")
        stamp=1.
        batches=[]
        async def drain():
            nonlocal stamp
            if len(batches)==1:
                stamp+=.2
                for frame in frames[5:]:
                    queue.put_nowait(frame)
            else:
                raise EOFError
        async def wait_for(job,timeout):
            if timeout!=5 and queue.empty():
                job.close()
                self.fail("overdue speech is waiting for another frame")
            return await job
        writer=SimpleNamespace(write=batches.append,drain=drain)
        with patch.dict(send.__globals__,time=SimpleNamespace(monotonic=lambda:stamp),
                        asyncio=SimpleNamespace(wait_for=wait_for,TimeoutError=asyncio.TimeoutError)):
            with self.assertRaises(EOFError):
                await send(None,writer,queue,meter)
        self.assertEqual(batches,[b"".join(frames[:5]),b"".join(frames[5:])])

    @unittest.skipUnless(sys.platform=="linux","native Ubuntu audio")
    async def test_long_route_groups_opus_without_changing_packets(self):
        voice=runpy.run_path(str(Path(__file__).resolve().parents[1]/"browser/tor-browser/linux/voice_transport.py"))
        queue=asyncio.Queue()
        frames=[b"\x00\x01a",b"\x00\x02bc",b"\x00\x01d",b"\x00\x01e",b"\x00\x01f"]
        for frame in frames: queue.put_nowait(frame)
        meter=voice["Meter"]()
        meter.distant_video.add(object())
        writer=Mock(drain=AsyncMock())
        tx=asyncio.create_task(voice["Room"].transmit(None,writer,queue,meter))
        try:
            for _ in range(30):
                await asyncio.sleep(.005)
                if writer.write.called:break
            writer.write.assert_called_once_with(b"".join(frames))
            meter.distant_video.clear()
            for frame in frames:queue.put_nowait(frame)
            for _ in range(30):
                await asyncio.sleep(.005)
                if writer.write.call_count==1+len(frames):break
            self.assertEqual([c.args[0] for c in writer.write.call_args_list[1:]],frames)
        finally:
            tx.cancel()
            await asyncio.gather(tx,return_exceptions=True)

    async def test_distant_link_pipelines_with_a_fixed_byte_budget(self):
        member=self.members["peer"]
        member[1].audio_delayed.return_value=False
        reader=asyncio.StreamReader()
        writer=Mock(drain=AsyncMock())
        profile=camera["DISTANT"][1]
        packet=b"x"*profile.limit
        header=len(packet).to_bytes(2,"big")+bytes([48])
        task=asyncio.create_task(self.video.distant("peer",member,"same",reader,writer,.9))
        try:
            for n in range(45):
                self.video.encoded[profile]=(n,packet)
                await asyncio.sleep(.02)
            starts=sum(c.args[0].startswith(header) for c in writer.write.call_args_list)
            self.assertGreater(starts,1)
            self.assertLessEqual(starts*len(packet),camera["DISTANT_BYTES"])
            reader.feed_data(b"V"*starts)
            await asyncio.sleep(.15)
            self.assertGreater(sum(c.args[0].startswith(header) for c in writer.write.call_args_list),starts)
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)

    async def test_medium_latency_sends_one_complete_picture_before_waiting_for_ack(self):
        member=self.members["peer"]
        member[1].audio_delayed.return_value=False
        reader=asyncio.StreamReader()
        writer=Mock(drain=AsyncMock())
        profile=camera["DISTANT"][1]
        jpeg=b"x"*profile.limit
        wire=len(jpeg).to_bytes(2,"big")+bytes([48])+jpeg
        self.video.encoded[profile]=(1,jpeg)
        # The first authenticated hello took longer than the established path.
        task=asyncio.create_task(self.video.distant("peer",member,"same",reader,writer,1.5,version=4))
        try:
            await asyncio.sleep(.36)
            writer.write.assert_called_once_with(b"\x00\x00")
            reader.feed_data(b"P")
            await asyncio.sleep(.1)
            self.video.encoded[profile]=(2,jpeg)
            await asyncio.sleep(.25)
            self.assertEqual([c.args[0] for c in writer.write.call_args_list],[b"\x00\x00",wire])
            reader.feed_data(b"V\x00\x00")
            await asyncio.sleep(.1)
            self.assertEqual(writer.write.call_args_list[-1].args,(wire,))
            self.assertEqual(writer.write.call_count,3)
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)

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
            (SimpleNamespace(read=AsyncMock(return_value=b"")),Mock()),
            (SimpleNamespace(read=AsyncMock(return_value=b"")),Mock()),
            (SimpleNamespace(read=AsyncMock(return_value=b"")),first),
            (SimpleNamespace(read=AsyncMock(return_value=b"")),Mock()),
            (SimpleNamespace(read=AsyncMock(return_value=b"")),Mock()),
            (SimpleNamespace(read=AsyncMock(return_value=b"V"),readexactly=reply),legacy)])
        async def hello(writer,room,version):
            self.assertEqual(room,"same")
            versions.append(version)
        self.lobby.write_video_hello=hello
        await self.video.send("peer",self.members["peer"])
        self.assertEqual(versions,[5,5,4,3,2,1])
        self.assertEqual(self.lobby.signal_stream.await_count,6)
        first.close.assert_called_once()
        legacy.write.assert_called_once_with(len(packet).to_bytes(2,"big")+packet)

    async def test_reconnecting_modern_peer_keeps_its_protocol_on_eof(self):
        self.video.motion_contacts["peer"]=b"pin"
        versions=[]
        member=self.members["peer"]
        async def hello(writer,room,version):
            versions.append(version)
        async def gone(_):
            self.members.clear()
            return b""
        self.lobby.write_video_hello=hello
        self.lobby.signal_stream=AsyncMock(side_effect=[
            (SimpleNamespace(read=AsyncMock(return_value=b"")),Mock()),
            (SimpleNamespace(read=AsyncMock(side_effect=gone)),Mock())])
        await self.video.send("peer",member)
        self.assertEqual(versions,[5,5])

    async def test_slowing_modern_jpeg_link_reopens_as_motion(self):
        quick=Mock(drain=AsyncMock())
        distant=Mock(drain=AsyncMock())
        count=0
        async def echo(_):
            nonlocal count
            count+=1
            if count==2:
                await asyncio.sleep(.12)
            return b"P"
        self.lobby.write_video_hello=AsyncMock()
        reader=SimpleNamespace(read=AsyncMock(return_value=b"A"),readexactly=echo)
        self.lobby.signal_stream=AsyncMock(side_effect=[(reader,quick),(reader,distant)])
        member=self.members["peer"]
        member[1].distant_video=set()
        motion=AsyncMock()
        with patch.dict(camera["motion_codec"],send=motion):
            await asyncio.wait_for(self.video.send("peer",member),5)
        self.assertIn(b"J",[v.args[0] for v in quick.write.call_args_list])
        self.assertIn(b"?M",[v.args[0] for v in distant.write.call_args_list])
        motion.assert_awaited_once()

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
