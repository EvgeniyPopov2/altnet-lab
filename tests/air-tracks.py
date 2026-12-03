"""Track protocol regression tests. Loopback sockets replace only the authenticated dialer."""
import asyncio
import base64
import json
import struct
import time
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"browser/tor-browser/linux"))
from air_tracks import picture_window, PeerPlayout, track_ack, read_ack, spatial_modes, Quality, flight_limit, pacing_rate, ALL_FORMATS, FORMAT_BITS, common_format, FORMATS, MAX_QUEUE, Pictures, Tracks, description, keyframe


async def offer(writer, value):
    writer.write(json.dumps(value).encode() + b"\n")
    await writer.drain()


def endpoint(me, peers):
    routes = {who: (who, SimpleNamespace(distant_video=set(), audio_delayed=lambda linger=True:False,reserve_ms=lambda:220), asyncio.Queue()) for who in peers if who != me}
    roster = [{"id": who} for who in peers]
    lobby = SimpleNamespace(room="room", session=SimpleNamespace(phase="connected"), me={"id": me},
                            roster=roster, known={p["id"]: (p, b"pin") for p in roster},
                            voice=SimpleNamespace(media_diagnostic=lambda **_:None),
                            video=SimpleNamespace(connection=routes.get, capture=False, resume=False))
    return Tracks(lobby, offer)


def picture(fmt, key=True):
    if not key:
        return b"\x11\x00\x00\x00"
    return b"\x10\x00\x00\x9d\x01\x2a" + struct.pack("<HH", *FORMATS[fmt][:2])


def packet(ms, data):
    return {"ms": ms, "data": base64.b64encode(data).decode()}


class Protocol(unittest.IsolatedAsyncioTestCase):
    def test_screen_replaces_only_an_unsent_chain_at_a_new_keyframe(self):
        slow = Pictures(screen=True)
        fast = Pictures(screen=True)
        camera = Pictures()
        for queue in (slow, fast, camera):
            queue.accepted = True
            queue.report_playout(220, time.monotonic())
        for stamp in (0, 100, 200, 300):
            for queue in (slow, fast, camera):
                self.assertEqual(queue.put(stamp, b"data", stamp == 0), 0)
            fast.pop()
        self.assertTrue(slow.need_key)
        self.assertFalse(camera.need_key)
        self.assertFalse(fast.need_key)
        self.assertEqual(slow.pop(), (0, b"data"))
        self.assertEqual(slow.put(450, b"delta", False), 0)
        self.assertEqual(slow.put(500, b"new key", True), 4)
        self.assertEqual(slow.pop(), (500, b"new key"))
        self.assertEqual(slow.bytes, 0)
        self.assertFalse(slow.need_key)
        self.assertEqual(camera.put(500, b"new key", True), 0)
        self.assertEqual(len(camera.frames), 5)
        for stamp in (600, 700, 800, 900):
            slow.put(stamp, b"data", False)
        self.assertFalse(slow.need_key)
        slow.put(1500, b"later", False)
        self.assertTrue(slow.need_key)
        slow.report_playout(20, time.monotonic())
        self.assertFalse(slow.need_key)
        slow.put(2600, b"later", False)
        self.assertFalse(slow.need_key)
        slow.clear()
        self.assertEqual(slow.put(2700, b"delta", False), 0)
        self.assertFalse(slow.frames)

    def test_live_camera_replaces_stale_unsent_chain_only_at_independent_frame(self):
        slow, fast, pending = (Pictures(live_camera=True) for _ in range(3))
        slow.accepted = fast.accepted = True
        for queue in (slow, fast, pending):
            queue.put(0, b"key", True)
            queue.put(100, b"delta", False)
        fast.pop()
        fast.pop()
        self.assertEqual(slow.put(249, b"key2", True), 0)
        self.assertEqual(slow.put(250, b"delta2", False), 0)
        self.assertFalse(slow.need_key)
        self.assertEqual(slow.put(251, b"key3", True), 4)
        self.assertEqual(slow.bytes, len(b"key3"))
        self.assertFalse(slow.dropped)
        self.assertEqual(slow.pop(), (251, b"key3"))
        self.assertEqual(slow.put(260, b"delta3", False), 0)
        self.assertEqual(slow.pop(), (260, b"delta3"))
        self.assertEqual(fast.put(251, b"key3", True), 0)
        self.assertEqual(pending.put(251, b"key3", True), 0)
        self.assertEqual(len(pending.frames), 3)

    def test_formats_and_queue(self):
        for fmt in FORMATS:
            self.assertTrue(keyframe(picture(fmt), fmt))
            self.assertFalse(keyframe(picture(fmt, False), fmt))
        with self.assertRaises(ValueError):
            keyframe(picture("720p60"), "1080p60")
        with self.assertRaises(ValueError):
            description({"v":2})
        for width,height,*_ in spatial_modes("720p30")[1:]:
            data=picture("720p30")[:6]+struct.pack("<HH",width,height)
            self.assertTrue(keyframe(data,"720p30",2))
            with self.assertRaises(ValueError):
                keyframe(data,"720p30",1)
        with self.assertRaises(ValueError):
            keyframe(picture("1080p60"),"720p30",2)
        q = Pictures()
        for i in range(19):
            q.put(i, b"x", i == 0)
        self.assertTrue(q.need_key)
        self.assertTrue(q.dropped)
        self.assertFalse(q.frames)
        q.put(21, b"x", True)
        self.assertEqual(q.pop(), (21,b"x"))
        for i in range(3):
            q.put(i, bytes(MAX_QUEUE//2), i == 0)
        self.assertTrue(q.need_key)

    def test_transient_and_sustained_pressure(self):
        # Целые интервалы восстановления не должны зависеть от округления
        # случайного uptime при переходе границы точности float.
        with patch("air_tracks.time.monotonic", return_value=0.0):
            q = Quality()
        start = q.last_change
        self.assertEqual(q.observe(True,start+1),0)
        self.assertEqual(q.observe(False,start+1.1),0)
        for i in range(50):
            q.observe(True,start+2+i*.1)
        self.assertEqual(q.level,4)
        self.assertEqual(q.observe(False,start+9),4)
        for t in (13,19,25,31):
            q.observe(False,start+t)
        self.assertEqual(q.level,0)

    def test_one_slow_keyframe_keeps_full_budget(self):
        track = endpoint("a","ab")
        seen = []
        track.lobby.voice = SimpleNamespace(media_diagnostic=lambda **args:seen.append(args["event"]))
        start = track.quality.last_change + 1
        with patch("air_tracks.time.monotonic", side_effect=[start,start+.3,start+.6,start+1.4]):
            for busy in [True,False,False,False]:
                self.assertEqual(track.adapt(busy),0)
        self.assertFalse(seen)
        with patch("air_tracks.time.monotonic", side_effect=[start+3,start+3.1,start+3.3,start+3.5,start+3.7,start+10]):
            for busy in [True,True,True,True,True]:
                track.adapt(busy)
            self.assertEqual(track.quality.level,1)
            self.assertEqual(track.adapt(False),0)
        self.assertEqual(seen,["trackQ.1.device","trackQ.0.recover"])

    def test_sparse_device_stalls_keep_camera_quality(self):
        for fps in (30, 60):
            with self.subTest(fps=fps):
                track = endpoint("a", "ab")
                start = track.quality.last_change + 1
                for frame in range(3 * fps):
                    # Два длинных кадра за секунду, остальные успевают вовремя.
                    busy = frame in (0, round(.8 * fps), round(1.6 * fps))
                    with patch("air_tracks.time.monotonic", return_value=start + frame / fps):
                        self.assertEqual(track.adapt(busy), 0)

    def test_sustained_device_pressure_reduces_and_recovers(self):
        for fps in (1, 2, 4, 30, 60):
            with self.subTest(fps=fps):
                track = endpoint("a", "ab")
                start = track.quality.last_change + 1
                for frame in range(6 * fps):
                    with patch("air_tracks.time.monotonic", return_value=start + frame / fps):
                        track.adapt(True)
                self.assertGreaterEqual(track.quality.level, 2)
                for frame in range(30 * fps):
                    with patch("air_tracks.time.monotonic", return_value=start + 6 + frame / fps):
                        track.adapt(False)
                self.assertEqual(track.quality.level, 0)

    def test_device_pressure_expires_after_capture_pause(self):
        track = endpoint("a", "ab")
        start = track.quality.last_change + 1
        for stamp in (start, start + .1):
            with patch("air_tracks.time.monotonic", return_value=stamp):
                track.adapt(True)
        for frame in range(60):
            with patch("air_tracks.time.monotonic", return_value=start + 10 + frame / 30):
                self.assertEqual(track.adapt(frame == 0), 0)

    async def test_device_pressure_does_not_cross_track_restart(self):
        track = endpoint("a", "ab")
        start = track.quality.last_change + 1
        for frame in range(30):
            with patch("air_tracks.time.monotonic", return_value=start + frame / 30):
                track.adapt(True)
        self.assertGreater(track.quality.level, 0)
        track.stop()
        self.assertFalse(track.device_samples)
        self.assertEqual(track.device_until, 0)
        def discard_job(work):
            work.close()
        with patch.object(track, "job", side_effect=discard_job):
            track.start("camera", "720p60", version=3)
        with patch("air_tracks.time.monotonic", return_value=start + 1):
            self.assertEqual(track.adapt(False), 0)
        track.stop()

    def test_queue_pressure_still_reduces_with_a_fast_device(self):
        track = endpoint("a", "ab")
        queue = Pictures()
        queue.accepted = True
        queue.waiting_for_credit = True
        track.targets["b"] = queue
        start = track.quality.last_change + 1
        for frame in range(60):
            with patch("air_tracks.time.monotonic", return_value=start + frame / 60):
                track.adapt(False)
        self.assertGreaterEqual(track.quality.level, 1)

    def test_pacing_needs_queue_and_rising_delay(self):
        self.assertEqual(pacing_rate(40000,2,1,2.1,2,12,24000),0)
        self.assertEqual(pacing_rate(40000,2,1,3.8,1,1,24000),0)
        self.assertEqual(pacing_rate(40000,2,1,3.8,1,8,24000),16000)
        self.assertEqual(pacing_rate(1000,2,1,3.8,1,8,24000),6000)
        self.assertEqual(pacing_rate(40000,2,2,3.8,1,8,24000),0)
        self.assertEqual(pacing_rate(40000,2,1,3.8,1,8,4000),0)

    def test_long_route_flight_window(self):
        self.assertEqual(flight_limit(16000, 1, 1, 40000, 2), 32000)
        self.assertEqual(flight_limit(64000, 4, .8, 32000, 2), 15200)
        self.assertEqual(flight_limit(16000, 5, .8, 1000, 2), 12000)
        self.assertEqual(flight_limit(MAX_QUEUE, .02, .02, 80000, 2), MAX_QUEUE)

    def test_bounded_keyframe_credit_on_long_route(self):
        def window(version=3, size=3600, pending=16000, rtt=4, fps=12, healthy=True, late=False):
            return picture_window(version, size, pending, 12000, rtt, fps, healthy, late)
        self.assertEqual(window(), (36, 24000, True))
        self.assertEqual(window(rtt=12)[0], 36)
        for change in (dict(version=2),dict(healthy=False),dict(late=True),dict(size=9000),
                       dict(pending=21000),dict(fps=30),dict(rtt=.1)):
            self.assertEqual(window(**change), (18, 12000, False))
        self.assertEqual(window(version=2,size=400,healthy=False), (36, 18000, True))
        self.assertEqual(window(size=400,late=True), (36, 12000, True))

    def test_small_camera_frames_follow_ack_delay_inside_the_same_byte_limit(self):
        def window(rtt=4, fps=15, reserve=400, healthy=True, late=False, version=3, pending=16000):
            return picture_window(version, 400, pending, 12000, rtt, fps, healthy, late, reserve)
        self.assertEqual(window(), (62, 24000, True))
        self.assertEqual(window(rtt=20, fps=20), (64, 24000, True))
        for change in (dict(rtt=.02), dict(fps=30), dict(reserve=300), dict(healthy=False),
                       dict(late=True), dict(version=2), dict(pending=23950)):
            self.assertEqual(window(**change)[0], 36)

    def test_remote_reserve_is_directional_and_expires(self):
        peer=PeerPlayout()
        reverse=SimpleNamespace(audio_delayed=lambda linger:True)
        peer.update(220,0)
        self.assertFalse(peer.pressure(reverse,1))
        peer.update(40,1)
        peer.update(100,2)
        self.assertTrue(peer.pressure(reverse,3))
        peer.update(180,3)
        self.assertFalse(peer.pressure(reverse,3))
        self.assertTrue(peer.pressure(reverse,7))
        for key in (False,True):
            for reserve in (None,0,20,840,1000):
                self.assertEqual(read_ack(track_ack(key,reserve),3),(key,reserve))
        with self.assertRaises(ValueError):read_ack(track_ack(False,200),2)
        with self.assertRaises(ValueError):read_ack(bytes([191]),3)

    def test_only_listener_with_low_voice_reserve_limits_video_flight(self):
        slow=PeerPlayout()
        other=PeerPlayout()
        self.assertEqual(slow.video_window(36,24000,1.),(36,24000))
        slow.update(20,1.)
        self.assertEqual(slow.video_window(36,24000,1.1),(2,4000))
        self.assertEqual(other.video_window(36,24000,1.1),(36,24000))
        slow.update(120,1.5)
        self.assertEqual(slow.video_window(1,2000,2.),(1,2000))
        self.assertEqual(slow.video_window(36,24000,5.),(6,8000))
        slow.update(160,6.)
        self.assertEqual(slow.video_window(36,24000,6.1),(6,8000))
        slow.update(300,7.)
        self.assertEqual(slow.video_window(36,24000,8.),(36,24000))
        slow.update(0,9.)
        slow.update(None,9.1)
        self.assertEqual(slow.video_window(36,24000,9.2),(36,24000))

    def test_screen_credit_tracks_ack_time_and_fresh_audio_headroom(self):
        audio = PeerPlayout(early_feedback=True)
        def window(now, size=600, pending=20000, rtt=3.0):
            return audio.screen_window(36, 24000, size, pending, rtt, 15, now)
        normal = (36, 24000)
        audio.update(600, 1, 700)
        self.assertEqual(window(1.2), normal)
        audio.update(600, 1.5, 700)
        frames, size = window(1.6)
        self.assertEqual(frames,52)
        self.assertTrue(24000 < size <= 48000)
        self.assertEqual(window(1.6, pending=48000), normal)
        self.assertEqual(window(1.6, size=13000), normal)
        self.assertEqual(window(1.6, rtt=.1), normal)
        audio.update(320,2,700)
        self.assertEqual(window(2.1), normal)
        frames, size = window(2.6)
        self.assertEqual(frames,48)
        self.assertLessEqual(size,32000)
        self.assertEqual(window(5.1), normal)
        audio.update(600,6,700)
        self.assertEqual(window(6.1), normal)
        audio.update(40,6.2)
        self.assertEqual(window(6.9), normal)
        self.assertEqual(audio.video_window(*normal,6.9),(2,4000))
        audio.update(160,7)
        self.assertEqual(window(7.5), normal)
        audio.update(None,8)
        self.assertEqual(window(8.5), normal)
        legacy=PeerPlayout()
        legacy.update(600,1,700)
        self.assertEqual(legacy.screen_window(36,24000,600,20000,3.,15,2),normal)

    def test_quality_probe_requires_all_receivers_and_expires(self):
        track=endpoint("a","abc")
        track.local={"v":2}
        track.quality.level=4
        start=track.quality.last_change
        b,c=Pictures(),Pictures()
        track.targets={"b":b,"c":c}
        for q in (b,c):
            q.pressure_reason="credit"
            q.pressure_until=start+30
        for t in (8,10):
            b.delivery_window(start+t,True)
        with patch("air_tracks.time.monotonic",return_value=start+12):
            self.assertEqual(track.adapt(),4)
            for t in (8,10):
                c.delivery_window(start+t,True)
            self.assertEqual(track.adapt(),3)
            self.assertEqual(track.adapt(),3)
        self.assertFalse(b.ready_to_probe(start+14))
        c.delivery_window(start+12,False)
        self.assertFalse(c.ready_to_probe(start+12))

    def test_screen_has_cadence_headroom_inside_existing_bitrate(self):
        for fmt in FORMATS:
            camera = spatial_modes(fmt, 3, "camera")
            screen = spatial_modes(fmt, 3, "screen")
            self.assertEqual([m[:2] for m in screen], [m[:2] for m in camera])
            self.assertEqual([m[2] for m in camera], [FORMATS[fmt][2], 24, 20, 20, 15])
            self.assertEqual([m[3] for m in screen], [m[3] for m in camera])
            self.assertEqual([m[2] for m in screen[-2:]], [15, 15])
            self.assertEqual(spatial_modes(fmt, 2, "camera")[-1][2], 10)
            self.assertEqual(spatial_modes(fmt, 2, "screen"), spatial_modes(fmt, 2))

    def test_economical_detail_and_legacy_geometry(self):
        previous = spatial_modes("720p30",2)
        current = spatial_modes("720p30",3)
        self.assertEqual(current[3], (640,360,12,62000))
        self.assertEqual(previous[3], (320,180,12,62000))
        self.assertEqual(previous[4], current[4])
        for width,height,*_ in previous + current:
            data = picture("720p30")[:6]+struct.pack("<HH",width,height)
            self.assertTrue(keyframe(data,"720p30",3))

    def test_drained_queue_does_not_lower_detail(self):
        tracks = endpoint("a","ab")
        tracks.local = {"v":3}
        tracks.quality.level = 2
        queue = Pictures()
        queue.accepted = True
        tracks.targets = {"b":queue}
        start = tracks.quality.last_change + 2
        def observe(seconds):
            with patch("air_tracks.time.monotonic", return_value=start+seconds):
                return tracks.adapt()
        for stamp in range(5):
            queue.put(stamp,b"x",True)
        self.assertEqual(observe(0),2)
        while queue.frames:
            queue.pop()
        self.assertEqual(observe(.4),2)
        queue.waiting_for_credit = True
        self.assertEqual(observe(.7),2)
        queue.waiting_for_credit = False
        self.assertEqual(observe(1.1),2)
        for stamp in range(5):
            queue.put(stamp,b"x",True)
        self.assertEqual(observe(1.2),2)
        self.assertEqual(observe(1.6),3)
        self.assertFalse(queue.frames)
        self.assertEqual(observe(1.7),3)
        queue.dropped = True
        self.assertEqual(observe(3),3)
        self.assertEqual(observe(3.4),4)

    def test_select_common_mode(self):
        both = FORMAT_BITS["720p60"] | FORMAT_BITS["1080p30"]
        self.assertEqual(common_format("camera", "1080p60", [both, ALL_FORMATS]), "720p60")
        self.assertEqual(common_format("screen", "1080p60", [both]), "1080p30")
        self.assertEqual(common_format("camera", "1080p30", [both]), "1080p30")
        for masks in ([0], [1, 2], [16], [True]):
            with self.assertRaises(ValueError):
                common_format("screen", "1080p60", masks)

    async def test_pending_open_can_be_stopped_while_guest_is_slow(self):
        track=endpoint("a","ab")
        pending=asyncio.Event()
        async def prepare(desc):
            await pending.wait()
            track.start("camera","720p30",desc)
        issued=track.begin("camera","1080p60",prepare)
        self.assertTrue(track.status(issued["id"])["pending"])
        self.assertIsNone(track.local)
        self.assertEqual(track.snapshot(["720p30"])["local"]["id"],issued["id"])
        track.disconnected("b")
        pending.set()
        await asyncio.sleep(0)
        self.assertIsNone(track.local)
        self.assertIn("error",track.status(issued["id"]))
        renewed=track.begin("camera","1080p60",prepare)
        await asyncio.sleep(0)
        self.assertEqual(track.status(renewed["id"]),{"format":"720p30","pending":False})
        track.close()

    async def test_capability_scope_and_old_peer(self):
        receiver = endpoint("b", "ab")
        receiver.snapshot(["720p30"])
        self.assertEqual(receiver.format_mask("a", "room"), 1)
        self.assertEqual(receiver.format_mask("c", "room"), 0)
        self.assertEqual(receiver.format_mask("a", "other"), 0)
        receiver.last_poll -= 5
        self.assertEqual(receiver.format_mask("a", "room"), 0)

        sender = endpoint("a", "ab")
        responses = [b"", b"\x01SRPZTM", b"\x01SRPZT", b"\x01SRPZ", b"\x01SRP", b"\x01SRPZT", b"\x01SRP", b"\x01SRP", b"\x01SR", b"\x01S", b"\x01", bytes([0]), bytes([1]), bytes([15]), bytes([8])]
        async def handler(reader, writer):
            query = json.loads(await reader.readline())
            self.assertEqual(query, {"room": "room", "trackFormats": 1})
            if len(responses) == 1:
                sender.lobby.roster = []
            writer.write(responses.pop(0))
            await writer.drain()
            writer.close()
            await writer.wait_closed()
        server = await asyncio.start_server(handler, "127.0.0.1", 0)
        async with server:
            async def dial(peer, pin):
                self.assertEqual(pin, b"pin")
                return await asyncio.open_connection("127.0.0.1", server.sockets[0].getsockname()[1])
            attempts = 0
            async def cold_dial(peer, pin):
                nonlocal attempts
                attempts += 1
                if attempts == 1:raise asyncio.TimeoutError()
                return await dial(peer, pin)
            sender.lobby.signal_stream = cold_dial
            self.assertEqual(await sender.agreed_format("camera", "1080p60"), "1080p60")
            self.assertEqual(attempts,2)
            for expected in (7,6,5,4):
                self.assertEqual(await sender.agreed_mode("screen","720p30",None,True,True,True),("720p30",expected))
            self.assertEqual(await sender.agreed_mode("screen","720p30",None,True,True,False),("720p30",4))
            self.assertEqual(await sender.agreed_mode("screen","720p30",None,True,True),("720p30",4))
            self.assertEqual(await sender.agreed_mode("camera","720p30",None,True,True),("720p30",3))
            self.assertEqual(await sender.agreed_mode("screen","720p30",None,True,True),("720p30",3))
            self.assertEqual(await sender.agreed_mode("screen","720p30",None,True),("720p30",2))
            self.assertEqual(await sender.agreed_mode("screen","720p30",None,True),("720p30",1))
            with self.assertRaises(ValueError):
                await sender.agreed_format("screen", "1080p60")
            self.assertEqual(await sender.agreed_format("screen", "1080p60"), "720p30")
            self.assertEqual(await sender.agreed_format("camera", "1080p60", ["1080p30"]), "1080p30")
            with self.assertRaises(ValueError):
                await sender.agreed_format("screen", "1080p60")
            self.assertIsNone(sender.local)

    async def test_closed_room_and_consent(self):
        a = endpoint("a", "ab")
        a.lobby.video.capture = True
        with self.assertRaises(ValueError):
            a.start("screen", "1080p60")
        a.lobby.video.capture = False
        a.lobby.room = None
        with self.assertRaises(ValueError):
            a.start("screen", "720p30")
        b = endpoint("b", "ab")
        b.snapshot(["720p30"])
        desc = {"v":1,"id":"a"*32,"source":"camera","format":"720p30","codec":"vp8"}
        await b.receive("a","room",{**desc,"v":2},None,None)
        self.assertFalse(b.incoming)
        for who, room, fmt in [("unknown","room","720p30"),("a","else","720p30"),("a","room","1080p60")]:
            await b.receive(who,room,{**desc,"format":fmt},None,None)
            self.assertFalse(b.incoming)

    async def test_spatial_receiver_leaves_time_for_late_voice(self):
        peer=endpoint("b","ab")
        peer.snapshot(["720p30"],spatial=True)
        voice=peer.member("a")[1]
        voice.audio_delayed=lambda linger=True:True
        data=picture("720p30")[:6]+struct.pack("<HH",256,144)
        reader=asyncio.StreamReader()
        reader.feed_data(struct.pack("!II",0,len(data))+data)
        reader.feed_eof()
        class Writer:
            def __init__(self):self.replies=[]
            def write(self,data):self.replies.append((asyncio.get_running_loop().time(),data))
            async def drain(self):pass
        writer=Writer()
        desc={"v":2,"id":"a"*32,"source":"camera","format":"720p30","codec":"vp8"}
        with self.assertRaises(asyncio.IncompleteReadError):
            await peer.receive("a","room",desc,reader,writer)
        self.assertEqual([ack for _,ack in writer.replies],[b"A",b"A"])
        self.assertGreaterEqual(writer.replies[1][0]-writer.replies[0][0],.15)
        self.assertFalse(peer.incoming)
        self.assertFalse(voice.distant_video)

    async def test_explicit_audio_reserve_is_returned_for_each_frame_without_a_serial_hold(self):
        for busy in (False, True):
            with self.subTest(busy=busy):
                peer = endpoint("b", "ab")
                peer.snapshot(["720p30"], spatial=True, reserve_feedback=True)
                peer.member("a")[1].reserve_ms = lambda: 40
                if busy:
                    peer.receiver_busy.add("a")
                reader = asyncio.StreamReader()
                data = picture("720p30")[:6] + struct.pack("<HH", 256, 144)
                for stamp in (10, 110, 210):
                    reader.feed_data(struct.pack("!II", stamp, len(data)) + data)
                reader.feed_eof()
                replies = []
                class Writer:
                    def write(self, data): replies.append(data)
                    async def drain(self): pass

                desc = {"v":3, "id":"a"*32, "source":"camera", "format":"720p30", "codec":"vp8"}
                with patch("air_tracks.asyncio.sleep", new_callable=unittest.mock.AsyncMock) as hold:
                    with self.assertRaises(asyncio.IncompleteReadError):
                        await peer.receive("a", "room", desc, reader, Writer())
                self.assertEqual(replies, [b"A"] + [track_ack(False,40)]*3)
                hold.assert_not_awaited()
                self.assertEqual(peer.stages["panelWaits"], 3 if busy else 0)
                self.assertEqual(peer.stages["panelEarlyAcks"], 0)
                self.assertEqual(peer.stages["lowReserveFrames"], 3)
                self.assertEqual(peer.stages["receiveVoiceHoldMs"], 0)

    async def test_panel_grants_credit_only_when_its_decoder_is_ready(self):
        peer = endpoint("b", "ab")
        def poll(busy):
            return peer.snapshot(["720p30"], busy=busy, spatial=True, reserve_feedback=True)
        poll([])
        desc = {"v":3,"id":"a"*32,"source":"camera","format":"720p30","codec":"vp8"}
        reader = asyncio.StreamReader()
        replies = asyncio.Queue()
        class Writer:
            def write(self, data): replies.put_nowait(data)
            async def drain(self): pass
        task = asyncio.create_task(peer.receive("a","room",desc,reader,Writer()))
        try:
            self.assertEqual(await asyncio.wait_for(replies.get(),1),b"A")
            poll(["a"])
            data = picture("720p30")[:6] + struct.pack("<HH",256,144)
            reader.feed_data(struct.pack("!II",10,len(data))+data)
            queue = peer.incoming["a"][1]
            async def pending():
                while queue.panel_drained is None:
                    await asyncio.sleep(0)
            await asyncio.wait_for(pending(),1)
            blocked = queue.panel_drained
            self.assertEqual(len(poll(["a"])["tracks"]["a"]["frames"]), 1)
            self.assertFalse(blocked.done())
            poll([])
            self.assertTrue(blocked.done())
            self.assertEqual(await asyncio.wait_for(replies.get(),1),track_ack(False,220))
            self.assertEqual(peer.stages["panelEarlyAcks"],1)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_playout_changes_while_receiver_has_no_video_frames(self):
        peer = endpoint("b", "ab")
        peer.snapshot(["720p30"], spatial=True, reserve_feedback=True)
        reserve = [40]
        peer.member("a")[1].reserve_ms = lambda: reserve[0]
        events = asyncio.Queue()
        class Writer:
            def write(self, data): events.put_nowait(data)
            async def drain(self): pass
            def close(self): pass
        desc = {"v":3, "id":"a"*32, "source":"screen", "codec":"vp8", "format":"720p30"}
        reader = asyncio.StreamReader()
        task = asyncio.create_task(peer.receive("a","room",desc,reader,Writer(),playout_events=True))
        try:
            self.assertEqual(await asyncio.wait_for(events.get(),1), b"A")
            self.assertEqual(await asyncio.wait_for(events.get(),1), b"L")
            reserve[0] = 220
            self.assertEqual(await asyncio.wait_for(events.get(),1), b"H")
            await asyncio.sleep(.2)
            self.assertTrue(events.empty())
            self.assertEqual(peer.stages["received"], 0)
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
        self.assertFalse(peer.incoming)

    async def test_notice_releases_video_without_acknowledging_a_frame(self):
        sender = endpoint("a","ab")
        sender.snapshot(["720p30"])
        desc = {"v":3, "id":"a"*32, "source":"screen", "codec":"vp8", "format":"720p30"}
        sender.local = desc
        queue = Pictures(screen=True)
        replies = asyncio.StreamReader()
        class Writer:
            def write(self, data): pass
            async def drain(self): pass
            def close(self): pass
        async def stream(*args): return replies, Writer()
        sender.media_stream = stream
        async def reach(field, count):
            async def wait():
                while sender.stages[field] < count: await asyncio.sleep(.005)
            await asyncio.wait_for(wait(),2)
        queue.put(0, picture("720p30"), True)
        task = asyncio.create_task(sender.send({"id":"b"},sender.member("b"),desc,queue,playout_events=True))
        try:
            replies.feed_data(b"AL")
            await reach("noticeLow",1)
            for i in range(1,16):
                queue.put(i,picture("720p30",False),False)
            await reach("sent",2)
            await asyncio.sleep(.03)
            self.assertEqual(sender.stages["sent"],2)
            replies.feed_data(b"H")
            await reach("sent",16)
            self.assertEqual(sender.stages["acked"],0)
            self.assertEqual(sender.stages["resumeFrameSamples"],1)
            self.assertEqual(sender.stages["resumeByNotice"],1)
            replies.feed_data(track_ack(False,220))
            await reach("acked",1)
            self.assertEqual(sender.stages["noticeLeadSamples"],1)
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)

    async def test_screen_sends_past_original_byte_credit_until_audio_runs_low(self):
        sender = endpoint("a","ab")
        sender.snapshot(["720p30"])
        desc = {"v":3, "id":"a"*32, "source":"screen", "codec":"vp8", "format":"720p30"}
        sender.local = desc
        sender.quality.level = 4
        queue = Pictures(screen=True)
        replies = asyncio.StreamReader()
        offered = asyncio.Event()
        class Writer:
            def write(self, data): offered.set()
            async def drain(self): pass
            def close(self): pass
        async def stream(*args): return replies, Writer()
        sender.media_stream = stream
        async def reach(field, count):
            async def wait():
                while sender.stages[field] < count: await asyncio.sleep(.002)
            await asyncio.wait_for(wait(),2)
        delta=picture("720p30",False)+bytes(3000)
        queue.put(0,picture("720p30")+bytes(3000),True)
        task=asyncio.create_task(sender.send({"id":"b"},sender.member("b"),desc,queue,playout_events=True))
        try:
            await asyncio.wait_for(offered.wait(),1)
            await asyncio.sleep(.5)
            replies.feed_data(b"A")
            await reach("sent",1)
            replies.feed_data(track_ack(False,600))
            await reach("acked",1)
            queue.put(1,delta,False)
            await reach("sent",2)
            await asyncio.sleep(.55)
            replies.feed_data(track_ack(False,600))
            await reach("acked",2)
            for i in range(2,12):
                queue.put(i,delta,False)
            await reach("sent",12)
            self.assertEqual(sender.stages["acked"],2)
            self.assertGreater(sender.stages["wideByBytes"],0)
            self.assertGreater(sender.stages["wideOver24k"],0)
            replies.feed_data(b"L")
            await reach("noticeLow",1)
            queue.put(12,delta,False)
            await asyncio.sleep(.04)
            self.assertEqual(sender.stages["sent"],12)
            replies.feed_data(track_ack(False,40)*10)
            await reach("sent",13)
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)

    async def test_keyframe_behind_twenty_small_frames(self):
        sender = endpoint("a", "ab")
        sender.snapshot(["720p30"])
        desc = {"v":3, "id":"a"*32, "source":"camera", "codec":"vp8", "format":"720p30"}
        sender.local = desc
        sender.quality.level = 4
        queue = Pictures()
        replies = asyncio.StreamReader()
        class Writer:
            def write(self, data): pass
            async def drain(self): pass
            def close(self): pass
        async def stream(*args): return replies, Writer()
        sender.media_stream = stream
        async def wait_count(field, count):
            async def wait():
                while sender.stages[field] < count:
                    await asyncio.sleep(.002)
            await asyncio.wait_for(wait(), 1)
        queue.put(0, picture("720p30"), True)
        task = asyncio.create_task(sender.send({"id":"b"}, sender.member("b"), desc, queue))
        try:
            replies.feed_data(b"A")
            await wait_count("sent", 1)
            await asyncio.sleep(.50)
            replies.feed_data(track_ack(False, 220))
            await wait_count("acked", 1)
            for i in range(1,21):
                queue.put(i, picture("720p30",False), False)
                await wait_count("sent", i+1)
            key = picture("720p30") + bytes(3500)
            queue.put(21, key, True)
            await wait_count("sent", 22)
            # Адресат израсходовал запас речи. Та же картина теперь ждёт ACK.
            replies.feed_data(track_ack(False, 0))
            await wait_count("acked", 2)
            queue.put(22, key, True)
            await asyncio.sleep(.04)
            self.assertEqual(sender.stages["sent"], 22)
            replies.feed_data(track_ack(False, 0)*4)
            await wait_count("acked", 6)
            # Дать отправителю снова войти в ожидание уже под голосовым лимитом.
            await asyncio.sleep(.04)
            self.assertEqual(sender.stages["sent"], 22)
            replies.feed_data(track_ack(False, 0)*16)
            await wait_count("sent", 23)
            self.assertGreater(sender.stages["voiceWindowMs"], 0)
            self.assertGreater(sender.stages["byteWaitMs"], 0)
            self.assertEqual(sender.stages["frameWaitMs"]+sender.stages["byteWaitMs"], sender.stages["creditMs"])
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_camera_pacing_recovers_after_a_single_long_ack(self):
        sender = endpoint("a", "ab")
        sender.snapshot(["720p30"])
        desc = {"v":3, "id":"a"*32, "source":"camera", "codec":"vp8", "format":"720p30"}
        sender.local = desc
        queue = Pictures()
        replies = asyncio.StreamReader()
        class Writer:
            def write(self, data): pass
            async def drain(self): pass
            def close(self): pass
        async def stream(*args): return replies, Writer()
        sender.media_stream = stream
        async def reach(field, count):
            async def wait():
                while sender.stages[field] < count:
                    await asyncio.sleep(.002)
            await asyncio.wait_for(wait(), 2)
        queue.put(0, picture("720p30"), True)
        task = asyncio.create_task(sender.send({"id":"b"}, sender.member("b"), desc, queue))
        try:
            replies.feed_data(b"A")
            await reach("sent", 1)
            # Один медленный ACK включает дальний режим этой дорожки.
            await asyncio.sleep(.5)
            replies.feed_data(track_ack(False, 600))
            await reach("acked", 1)
            self.assertTrue(sender.member("b")[1].distant_video)
            for i in (1, 2):
                queue.put(i * 100, picture("720p30", False), False)
            await reach("sent", 3)
            self.assertGreater(sender.stages["picturePaceMs"], 40)
            # Следующие ACK приходят быстро в том же потоке, без повторного вызова.
            replies.feed_data(track_ack(False, 600) * 2)
            await reach("acked", 3)
            previous_pacing = sender.stages["picturePaceMs"]
            for i in (3, 4):
                queue.put(i * 100, picture("720p30", False), False)
            await reach("sent", 5)
            self.assertEqual(sender.stages["picturePaceMs"], previous_pacing)
            self.assertTrue(sender.member("b")[1].distant_video)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_group_voice_priority_and_revocation(self):
        sender = endpoint("a", "abc")
        receivers = {who:endpoint(who, "abc") for who in "bc"}
        servers, ports, finished = [], {}, []
        fmt = "1080p60"
        for who, peer in receivers.items():
            peer.snapshot([fmt])
            end = asyncio.Event()
            finished.append(end)
            async def accept(reader, writer, peer=peer, end=end):
                try:
                    hello=json.loads(await reader.readline())
                    if hello.get("trackFormats") == 1:
                        writer.write(bytes([peer.format_mask("a", hello["room"])]))
                        await writer.drain()
                        return
                    await peer.receive("a",hello["room"],hello["track"],reader,writer)
                except asyncio.IncompleteReadError:
                    pass
                finally:
                    writer.close()
                    await writer.wait_closed()
                    end.set()
            server=await asyncio.start_server(accept,"127.0.0.1",0)
            servers.append(server)
            ports[who]=server.sockets[0].getsockname()[1]
        async def dial(peer, pin):
            self.assertEqual(pin,b"pin")
            return await asyncio.open_connection("127.0.0.1",ports[peer["id"]])
        sender.lobby.signal_stream=dial
        async def until(condition):
            for _ in range(200):
                if condition(): return
                await asyncio.sleep(.01)
            self.fail("timed out waiting for peer")
        try:
            receivers["b"].snapshot([fmt, "720p30"])
            receivers["c"].snapshot(["720p30"])
            self.assertEqual(await sender.agreed_format("screen", fmt), "720p30")
            for peer in receivers.values():
                peer.snapshot([fmt])
            for signal in finished:
                signal.clear()
            # Независимый владелец маркера (например, обратная камера).
            other = object()
            sender.member("b")[1].distant_video.add(other)
            distant = patch("air_tracks.DISTANT_RTT", 0)
            distant.start()
            self.addCleanup(distant.stop)
            track_id=sender.start("screen",fmt)
            await asyncio.sleep(.02)
            self.assertFalse(any(peer.incoming for peer in receivers.values()))
            busy=sender.member("b")[2]
            for _ in range(3): busy.put_nowait(b"voice")
            batch=[packet(17,picture(fmt)),packet(34,picture(fmt,False))]
            sender.push({"id":track_id,"frames":batch})
            await until(lambda:"a" in receivers["c"].incoming and len(receivers["c"].incoming["a"][1].frames)==2)
            self.assertEqual(receivers["c"].snapshot([fmt])["tracks"]["a"]["frames"],batch)
            self.assertEqual(receivers["b"].snapshot([fmt])["tracks"]["a"]["frames"],[])
            busy.get_nowait()
            await until(lambda:len(receivers["b"].incoming["a"][1].frames)==2)
            self.assertEqual(receivers["b"].snapshot([fmt])["tracks"]["a"]["frames"],batch)
            with self.assertRaises(ValueError): sender.push({"id":track_id,"frames":batch})
            await until(lambda:sender.stages["acked"]==4)
            self.assertEqual(sender.stages["encoded"],2)
            self.assertEqual(sender.stages["sent"],4)
            for receiver in receivers.values():
                self.assertEqual(receiver.stages["received"],2)
                self.assertEqual(receiver.stages["panel"],2)
            self.assertEqual(len(sender.member("b")[1].distant_video),2)
            self.assertEqual(len(receivers["b"].member("a")[1].distant_video),1)
            sender.disconnected("b")
            self.assertIsNone(sender.local)
            await asyncio.wait_for(asyncio.gather(*(e.wait() for e in finished)),2)
            self.assertEqual(sender.member("b")[1].distant_video,{other})
            self.assertFalse(receivers["b"].member("a")[1].distant_video)
            with self.assertRaises(ValueError): sender.push({"id":track_id,"frames":batch})
        finally:
            sender.close()
            for peer in receivers.values():
                peer.close()
                self.assertFalse(any(peer.stages.values()))
            for server in servers:
                server.close()
                await server.wait_closed()


class CameraSpeechNotices(unittest.IsolatedAsyncioTestCase):
    class Writer:
        def __init__(self):
            self.writes = asyncio.Queue()
        def write(self, data):
            self.writes.put_nowait(data)
        async def drain(self):
            pass
        def close(self):
            pass

    async def test_only_agree_camera_notices_if_every_peer_offers_them(self):
        tx = endpoint("a","abc")
        async def negotiate(source, suffixes):
            async def dial(peer, *args):
                reader, writer = asyncio.StreamReader(), self.Writer()
                reader.feed_data(bytes([ALL_FORMATS]) + suffixes[peer["id"]])
                reader.feed_eof()
                return reader, writer
            tx.media_stream = dial
            return await tx.agreed_mode(source,"720p30",None,True,True,source == "screen")
        for suffix in (b"SRPC",b"SRPZC",b"SRPZTMC"):
            self.assertEqual(await negotiate("camera",{"b":suffix,"c":suffix}),("720p30",4))
        for suffix in (b"SRP",b"SRPZTM",b"SRPZTC",b"SRX",b"SRC"):
            self.assertEqual(await negotiate("camera",{"b":b"SRPC","c":suffix}),("720p30",3))
        self.assertEqual(await negotiate("screen",dict.fromkeys("bc",b"SRPZTMC")),("720p30",7))

    async def test_camera_reports_changes_before_any_frame_only_with_negotiation(self):
        for capable in (False,True):
            receiver = endpoint("b","ab")
            receiver.snapshot(["720p30"], spatial=True, reserve_feedback=True)
            reserve = [40]
            receiver.member("a")[1].reserve_ms = lambda: reserve[0]
            writer = self.Writer()
            desc = {"v":3,"id":"a"*32,"source":"camera","codec":"vp8","format":"720p30"}
            task = asyncio.create_task(receiver.receive("a","room",desc,asyncio.StreamReader(),writer,playout_events=capable))
            try:
                self.assertEqual(await asyncio.wait_for(writer.writes.get(),1),b"A")
                if capable:
                    self.assertEqual(await asyncio.wait_for(writer.writes.get(),1),b"L")
                    reserve[0] = 220
                    self.assertEqual(await asyncio.wait_for(writer.writes.get(),1),b"H")
                await asyncio.sleep(.2)
                self.assertTrue(writer.writes.empty())
                self.assertEqual(receiver.stages["received"],0)
            finally:
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)
            self.assertFalse(receiver.incoming)

    async def test_negotiated_camera_starts_existing_vp8_track_and_keeps_each_peer(self):
        tx = endpoint("a","abc")
        observed = []
        async def send(peer, member, desc, queue, playout_events=False):
            observed.append((peer["id"],desc["v"],desc["codec"],playout_events,queue.live_camera,queue.screen))
        tx.send = send
        tx.start("camera","720p30",version=4)
        await asyncio.sleep(0)
        self.assertEqual(sorted(observed),[(who,3,"vp8",True,True,False) for who in "bc"])
        tx.close()

    async def test_stale_panel_stops_camera_notices_until_new_agreement(self):
        rx = endpoint("b","ab")
        rx.snapshot(["720p30"],spatial=True,reserve_feedback=True)
        writer=self.Writer()
        rx.member("a")[1].reserve_ms=lambda:0
        desc={"v":3,"id":"b"*32,"source":"camera","codec":"vp8","format":"720p30"}
        task=asyncio.create_task(rx.receive("a","room",desc,asyncio.StreamReader(),writer,playout_events=True))
        try:
            self.assertEqual(await asyncio.wait_for(writer.writes.get(),1),b"A")
            rx.last_poll-=5
            await asyncio.sleep(.2)
            self.assertTrue(writer.writes.empty())
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)

    async def test_camera_low_and_high_do_not_acknowledge_frames_or_apply_screen_credit(self):
        tx = endpoint("a","ab")
        tx.snapshot(["720p30"], spatial=True, reserve_feedback=True)
        desc = {"v":3,"id":"b"*32,"source":"camera","codec":"vp8","format":"720p30"}
        tx.local = desc
        queue = Pictures(live_camera=True)
        queue.put(0,picture("720p30"),True)
        replies, writer = asyncio.StreamReader(), self.Writer()
        async def stream(*args):
            return replies, writer
        tx.media_stream = stream
        async def wait_count(field, count):
            while tx.stages[field] < count:
                await asyncio.sleep(.005)
        task = asyncio.create_task(tx.send({"id":"b"},tx.member("b"),desc,queue,playout_events=True))
        try:
            replies.feed_data(b"AL")
            await asyncio.wait_for(wait_count("noticeLow",1),1)
            for i in range(1,16):
                queue.put(i,picture("720p30",False),False)
            await asyncio.wait_for(wait_count("sent",2),1)
            await asyncio.sleep(.05)
            self.assertEqual(tx.stages["sent"],2)
            replies.feed_data(b"H")
            await asyncio.wait_for(wait_count("sent",6),1)
            await asyncio.sleep(.05)
            self.assertEqual(tx.stages["sent"],6)
            self.assertEqual(tx.stages["acked"],0)
            self.assertEqual(tx.stages["wideScreenFrames"],0)
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)


if __name__=="__main__":
    unittest.main()

