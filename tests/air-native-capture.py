"""Run under xvfb-run. Capture only the disposable test display, using the native VP8 encoder."""
import asyncio
import errno
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import time
import tempfile
import unittest
from unittest.mock import Mock, call, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"browser/tor-browser/linux"))
import air_capture
from air_tracks import FORMATS, MAX_FRAME, Pictures, keyframe, spatial_modes, Quality


def priority_capture(inherited):
    import builtins
    capture_path = Path(air_capture.__file__)
    from fractions import Fraction
    import select
    from types import SimpleNamespace
    if os.nice(0) < inherited:
        os.nice(inherited-os.nice(0))
    initial = os.nice(0)
    observed = {}
    original_import = builtins.__import__
    original_stdout = sys.stdout
    class Finished(Exception): pass
    class Output:
        data = bytearray()
        def write(self, data):
            self.data.extend(data)
        def flush(self):
            observed['threadNice'] = [os.getpriority(os.PRIO_PROCESS,int(t.name)) for t in Path('/proc/self/task').iterdir()]
            observed['childNice'] = os.nice(0)
            raise Finished
    output = Output()
    def importing(name, *args, **kwargs):
        if name != 'av':
            return original_import(name,*args,**kwargs)
        observed['niceBeforeAvImport'] = os.nice(0)
        builtins.__import__ = original_import
        av = original_import(name,*args,**kwargs)
        frame = av.VideoFrame(256,144,'yuv420p')
        for plane in frame.planes: plane.update(bytes(plane.buffer_size))
        frame.time_base = Fraction(1,1000)
        class Capture:
            def __enter__(self):return self
            def __exit__(self,*_):pass
            def decode(self,**_):yield frame
        av.open = lambda *a,**kw:Capture()
        # Устройства и входные команды синтетические; граф и кодек настоящие.
        sys._getframe(1).f_globals['render_devices'] = lambda:iter(())
        select.select = lambda *a:([],[],[])
        observed['budget720p30'] = sys._getframe(1).f_globals['budget']((1280,720,30),0)
        observed['budget720p60'] = sys._getframe(1).f_globals['budget']((1280,720,60),0)
        return av
    sys.argv = [str(capture_path),json.dumps([[256,144,30],'video4linux2','fixture',{},1_000_000])]
    sys.stdout = SimpleNamespace(buffer=output)
    builtins.__import__ = importing
    try:
        runpy.run_path(str(capture_path),run_name='__main__')
        raise AssertionError('The real encoder did not emit a packet')
    except Finished:
        pass
    finally:
        builtins.__import__ = original_import
        sys.stdout = original_stdout
    observed['inheritedNice'] = initial
    observed['encodedBytes'] = len(output.data)
    return observed


def capture_task_ids():
    return frozenset(int(t.name) for t in Path('/proc/self/task').iterdir())


def wait_capture_tasks(initial, *, snapshot=capture_task_ids, clock=time.monotonic, sleep=time.sleep):
    """Observe release after the existing gc; never perform additional cleanup."""
    initial=frozenset(initial)
    if not initial or any(type(t) is not int or t<=0 for t in initial):
        raise ValueError('Expected original native task identities')
    start=clock();deadline=start+.250;created=set();samples=0;completed=False
    while True:
        current=frozenset(snapshot());now=clock();samples+=1;created.update(current-initial)
        if not initial<=current:
            reason='initial-task-missing';break
        if now>deadline:
            reason='deadline';break
        if current==initial:
            completed=True;reason='original-task-set-restored';break
        if now>=deadline:
            reason='deadline';break
        sleep(min(.010,deadline-now))
    return {'completed':completed,'reason':reason,'deadlineMs':250,'waitMs':(now-start)*1000,
        'samples':samples,'initialTaskIds':sorted(initial),'finalTaskIds':sorted(current),
        'createdTaskIdsObserved':sorted(created),'extraTaskIdsRemaining':sorted(current-initial),
        'additionalCleanupPerformed':False}


class CaptureCleanupDeadline(unittest.TestCase):
    def observe(self, snapshot, initial=(1,)):
        now=[0.0]
        def clock():return now[0]
        def sleep(seconds):now[0]+=seconds
        return wait_capture_tasks(initial,snapshot=lambda:snapshot(now),clock=clock,sleep=sleep)

    def test_already_released_needs_no_wait(self):
        result=self.observe(lambda now:{1})
        self.assertTrue(result['completed']);self.assertEqual(result['waitMs'],0)
        self.assertFalse(result['additionalCleanupPerformed'])

    def test_transient_release_preserves_separate_immediate_failure(self):
        immediate={'initialThreads':1,'finalThreads':2}
        result=self.observe(lambda now:{1,2} if now[0]<.020 else {1})
        self.assertTrue(result['completed']);self.assertAlmostEqual(result['waitMs'],20)
        self.assertEqual(result['createdTaskIdsObserved'],[2])
        self.assertNotEqual(immediate['finalThreads'],immediate['initialThreads'])

    def test_persistent_extra_task_fails_at_deadline(self):
        result=self.observe(lambda now:{1,2})
        self.assertFalse(result['completed']);self.assertEqual(result['reason'],'deadline')
        self.assertAlmostEqual(result['waitMs'],250);self.assertEqual(result['extraTaskIdsRemaining'],[2])

    def test_same_count_different_original_task_fails(self):
        result=self.observe(lambda now:{2})
        self.assertFalse(result['completed']);self.assertEqual(result['reason'],'initial-task-missing')

    def test_original_task_disappearance_while_extra_remains_fails(self):
        result=self.observe(lambda now:{1,2} if now[0]<.010 else {2,3})
        self.assertFalse(result['completed']);self.assertEqual(result['reason'],'initial-task-missing')

    def test_snapshot_that_returns_after_deadline_cannot_pass(self):
        def slow(now):now[0]+=.251;return {1}
        result=self.observe(slow)
        self.assertFalse(result['completed']);self.assertEqual(result['reason'],'deadline')

    def test_empty_or_invalid_original_identity_rejected(self):
        for value in ((),(0,),(True,)):
            with self.assertRaises(ValueError):self.observe(lambda now:{1},value)


def graph_lifetime_capture():
    import gc
    import av
    from av.filter import Graph
    from fractions import Fraction
    from io import BytesIO
    from types import SimpleNamespace
    snapshots = []
    class Output(BytesIO):
        def flush(self):
            snapshots.append({"graphs": sum(isinstance(o, Graph) for o in gc.get_objects()),
                              "threads": len(list(Path("/proc/self/task").iterdir()))})
    output = Output()
    rd, wr = os.pipe()
    modes = [(256, 144, 30, 120000), (128, 72, 30, 40000)]
    class Capture:
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def decode(self, *, video):
            for i in range(12):
                os.write(wr, bytes([i % 2]))
                time.sleep(.04)
                frame = av.VideoFrame(256, 144, "yuv420p")
                for plane, value in zip(frame.planes, (40+i*10, 128, 128)):
                    plane.update(bytes([value])*plane.buffer_size)
                frame.time_base, frame.pts = Fraction(1, 30), i
                yield frame
    gc.collect()
    initial_task_ids = capture_task_ids()
    initial_threads = len(initial_task_ids)
    with os.fdopen(rd,"rb") as control, os.fdopen(wr,"wb"), patch.object(air_capture.sys,"stdin",control), \
            patch.object(air_capture.sys,"stdout",SimpleNamespace(buffer=output)), \
            patch.object(air_capture,"render_devices",return_value=iter(())), \
            patch.object(av,"open",return_value=Capture()):
        air_capture.worker([[256,144,30], "video4linux2", "fixture", {}, MAX_FRAME, modes])
    gc.collect()
    final_threads = len(list(Path("/proc/self/task").iterdir()))
    # Keep the immediate count. A native TID may remain briefly visible after
    # worker/gc return; only observe its disappearance before creating a decoder.
    cleanup = wait_capture_tasks(initial_task_ids)
    output.seek(0)
    decoder = av.CodecContext.create("vp8", "r")
    sizes = []
    while header := output.read(air_capture.RECORD.size):
        size, _, _ = air_capture.RECORD.unpack(header)
        picture, = decoder.decode(av.Packet(output.read(size)))
        sizes.append([picture.width, picture.height])
    return {"snapshots": snapshots, "sizes": sizes, "initialThreads": initial_threads, "finalThreads": final_threads,
            "immediateThreadEquality": final_threads == initial_threads, "cleanup": cleanup}


@unittest.skipUnless(sys.platform.startswith("linux"), "Проверка native pools Linux")
class CaptureGraphLifetime(unittest.TestCase):
    def test_spatial_changes_release_old_graph_pools_and_keep_valid_frames(self):
        result = json.loads(subprocess.check_output(
            [sys.executable, "-IB", __file__, "--graph-probe"], text=True, timeout=20))
        print("Native capture graph lifetime:", json.dumps(result, sort_keys=True), flush=True)
        self.assertEqual(result["sizes"], [[256, 144], [128, 72]] * 6)
        self.assertEqual(len(result["snapshots"]), 12)
        self.assertTrue(all(row["graphs"] == 1 for row in result["snapshots"]), result)
        # Масштабирование может иметь дополнительный пул по сравнению
        # с кадром исходного размера. Проверяем отсутствие накопления
        # при возврате к той же геометрии, а не равенство разных пулов.
        pools = {}
        for size, row in zip(result["sizes"], result["snapshots"]):
            initial = pools.setdefault(tuple(size), row["threads"])
            self.assertLessEqual(row["threads"], initial + 1, result)
        self.assertTrue(result["cleanup"]["completed"], result)
        self.assertEqual(result["cleanup"]["finalTaskIds"], result["cleanup"]["initialTaskIds"])


@unittest.skipUnless(sys.platform.startswith("linux"), "Проверка приоритета Linux")
class CapturePriority(unittest.TestCase):
    def test_video_child_and_codec_threads_yield_to_audio_without_changing_parent(self):
        initial = os.nice(0)
        def sibling():
            return int(subprocess.check_output([sys.executable, "-IB", "-c", "import os;print(os.nice(0))"], text=True))
        self.assertEqual(sibling(), initial)
        for inherited in (initial, max(initial, 10)):
            with self.subTest(inherited=inherited):
                report = json.loads(subprocess.check_output(
                    [sys.executable, "-IB", __file__, "--priority-probe", str(inherited)], text=True, timeout=20))
                expected = max(inherited, 5)
                self.assertEqual(report["niceBeforeAvImport"], expected)
                self.assertEqual(report["childNice"], expected)
                self.assertTrue(report["threadNice"])
                self.assertTrue(all(n == expected for n in report["threadNice"]), report)
                self.assertGreater(report["encodedBytes"], air_capture.RECORD.size)
                self.assertEqual(report["budget720p30"], [30, 1382400])
                self.assertEqual(report["budget720p60"], [60, 2764800])
                self.assertEqual(os.nice(0), initial)
        # Соседние процессы, включая голосовой helper, не наследуют nice видеопотомка.
        self.assertEqual(sibling(), initial)


class HardwareCameraTests(unittest.TestCase):
    def test_preferred_camera_rate_and_driver_fallback(self):
        opener = Mock(side_effect=[OSError(errno.EINVAL, "unsupported rate"), "capture"])
        self.assertEqual(air_capture.open_capture(opener, "video4linux2", "camera", {}, 60), "capture")
        self.assertEqual(opener.call_args_list, [
            call("camera", format="video4linux2", options={"framerate": "60"}),
            call("camera", format="video4linux2", options={})])
        opener = Mock(side_effect=PermissionError(errno.EACCES, "camera permission denied"))
        with self.assertRaises(PermissionError):
            air_capture.open_capture(opener, "video4linux2", "camera", {}, 30)
        opener.assert_called_once()

    def test_ivf_pipe_emits_decodable_frames_without_batching(self):
        import av
        import numpy as np
        popen = subprocess.Popen
        def software_pipe(options, **kwargs):
            # Exercise the real pipe and IVF reader on machines without a VAAPI device.
            i = options.index("-vaapi_device")
            del options[i:i + 2]
            i = options.index("-vf")
            del options[i:i + 2]
            i = options.index("vp8_vaapi")
            options[i:i + 3] = ["libvpx", "-deadline", "realtime", "-lag-in-frames", "0"]
            return popen(options, **kwargs)
        with patch.object(air_capture.subprocess, "Popen", side_effect=software_pipe):
            encoder = air_capture.HardwareVP8(Path("/dev/dri/renderD128"),256,144,30,145000)
        try:
            decoder = av.CodecContext.create("vp8","r")
            pictures = []
            for luminance in (30, 200, 80):
                frame = av.VideoFrame.from_ndarray(np.full((144,256,3), luminance, dtype=np.uint8), format="rgb24")
                payload = encoder.encode(frame, MAX_FRAME)
                if not pictures: self.assertFalse(payload[0] & 1)
                decoded, = decoder.decode(av.Packet(payload))
                pictures.append(round(decoded.to_ndarray(format="gray").mean()))
            self.assertGreater(pictures[1]-pictures[0],100)
            self.assertGreater(pictures[1]-pictures[2],80)
        finally:
            encoder.close()

    def test_device_refusal_falls_back_on_the_same_capture(self):
        import av
        from fractions import Fraction
        from io import BytesIO
        from types import SimpleNamespace
        import numpy as np
        class Capture:
            def __enter__(self): return self
            def __exit__(self, *_): pass
            def decode(self, *, video):
                for i in range(3):
                    time.sleep(.04)
                    frame = av.VideoFrame.from_ndarray(np.full((144,256,3), 30 + 70*i, dtype=np.uint8), format="rgb24")
                    frame.time_base, frame.pts = Fraction(1,30), i
                    yield frame
        output = BytesIO()
        rd, wr = os.pipe()
        with os.fdopen(rd,"rb") as control, os.fdopen(wr,"wb"), patch.object(air_capture.sys,"stdin",control), \
                patch.object(air_capture.sys,"stdout",SimpleNamespace(buffer=output)), \
                patch.object(air_capture,"render_devices",return_value=iter([Path("/dev/null")])), \
                patch.object(av,"open",return_value=Capture()) as opened:
            air_capture.worker([[256,144,30], "video4linux2", "fixture", {}, MAX_FRAME])
        opened.assert_called_once()
        decoder = av.CodecContext.create("vp8","r")
        output.seek(0)
        pictures, flags = [], []
        while header := output.read(air_capture.RECORD.size):
            size, _, flag = air_capture.RECORD.unpack(header)
            packet = output.read(size)
            if not pictures: self.assertFalse(packet[0] & 1)
            decoded, = decoder.decode(av.Packet(packet))
            pictures.append(round(decoded.to_ndarray(format="gray").mean()))
            flags.append(flag)
        self.assertEqual(len(pictures), 3)
        self.assertEqual(sum(bool(flag & air_capture.HARDWARE_FALLBACK) for flag in flags),1)
        self.assertFalse(any(flag & air_capture.HARDWARE_FRAME for flag in flags))
        self.assertGreater(pictures[-1]-pictures[0],100)


class ScreenDependencies(unittest.TestCase):
    def test_source_can_defer_only_when_all_recipients_are_behind(self):
        slow, fast = Pictures(screen=True), Pictures(screen=True)
        slow.accepted = fast.accepted = True
        slow.put(0, b"key", True)
        slow.put(100, b"delta", False)
        self.assertFalse(air_capture.screen_backlogged({"slow": slow}))
        slow.waiting_for_credit = True
        self.assertTrue(air_capture.screen_backlogged({"slow": slow}))
        self.assertFalse(air_capture.screen_backlogged({"slow": slow, "fast": fast}))
        slow.waiting_for_credit = False
        slow.put(200, b"delta", False)
        self.assertTrue(air_capture.screen_backlogged({"slow": slow}))
        slow.pop()
        self.assertFalse(air_capture.screen_backlogged({"slow": slow}))

    def test_decoded_pixels_after_skipping_to_a_fresh_keyframe(self):
        from fractions import Fraction
        import av
        import numpy as np

        encoder = av.CodecContext.create("libvpx", "w")
        encoder.width, encoder.height = 256, 144
        encoder.pix_fmt = "yuv420p"
        encoder.time_base = Fraction(1, 10)
        encoder.gop_size = 100
        encoder.options = {"deadline": "realtime", "lag-in-frames": "0"}
        encoder.open()
        queue = Pictures(screen=True)
        queue.accepted = True
        queue.report_playout(220, time.monotonic())
        reference = av.CodecContext.create("vp8", "r")
        receiver = av.CodecContext.create("vp8", "r")
        expected = {}
        delivered = []

        def consume():
            stamp, payload = queue.pop()
            frame, = receiver.decode(av.Packet(payload))
            np.testing.assert_array_equal(frame.to_ndarray(format="gray"), expected[stamp])
            delivered.append(stamp)

        dropped = 0
        for index in range(10):
            # Смещающийся рисунок делает устаревшие пиксели видимыми в сравнении.
            pixels = np.zeros((144, 256, 3), dtype=np.uint8)
            offset = 12 * index
            pixels[:, offset:offset+36] = (230, 160, 90)
            frame = av.VideoFrame.from_ndarray(pixels, format="rgb24")
            frame.pts = index
            if index == 0 or queue.need_key:
                frame.pict_type = av.video.frame.PictureType.I
            packet, = encoder.encode(frame)
            payload = bytes(packet)
            stamp = 100 * index
            decoded, = reference.decode(av.Packet(payload))
            expected[stamp] = decoded.to_ndarray(format="gray")
            dropped += queue.put(stamp, payload, keyframe(payload, "720p30", 3))
            if index == 0 or index >= 6:
                while queue.frames:
                    consume()
        self.assertGreater(dropped, 0)
        self.assertEqual(delivered[0], 0)
        self.assertEqual(delivered[-1], 900)
        self.assertEqual(len(delivered) + dropped, len(expected))


class CaptureCadence(unittest.TestCase):
    def test_fractional_source_rates_and_jitter(self):
        for source in (24, 25, 30, 59.94):
            for target in (1, 4, 10, 20, 30, 60):
                with self.subTest(source=source, target=target):
                    pacer = air_capture.FramePacer()
                    times = [(i / source) + (.001 if i % 2 else 0)
                             for i in range(round(12 * source))]
                    accepted = [t for t in times if pacer.accept(t, target)]
                    self.assertLessEqual(abs(len(accepted) - 12 * min(source, target)), 1)

    def test_pause_and_quality_change(self):
        pacer = air_capture.FramePacer()
        self.assertTrue(pacer.accept(0, 20))
        self.assertTrue(pacer.accept(8, 20))
        self.assertFalse(pacer.accept(8.02, 20))
        self.assertTrue(pacer.accept(8.05, 20))
        self.assertFalse(pacer.accept(8.11, 1))
        self.assertTrue(pacer.accept(9.05, 1))
        self.assertTrue(pacer.accept(9.10, 20))
        self.assertFalse(pacer.accept(9.11, 20))


class NativeCapture(unittest.IsolatedAsyncioTestCase):
    async def test_screen_resumes_encoding_after_recipient_catches_up(self):
        import av
        desc = {"source":"screen", "format":"720p30", "v":3}
        pending = Pictures(screen=True)
        pending.accepted = pending.waiting_for_credit = True
        pending.put(0, b"key", True)
        pending.put(100, b"delta", False)

        class Viewer:
            quality = Quality()
            local = desc
            targets = {"peer":pending}
            stages = {"screenSourceSkips":0}
            last_poll = time.monotonic()
            error = ""
            resumed = 0

            def __init__(self):
                self.decoder = av.CodecContext.create("vp8", "r")

            def put(self, stamp, data):
                frame, = self.decoder.decode(av.Packet(data))
                if self.stages["screenSourceSkips"] >= 3:
                    self.resumed += 1
                    if self.resumed == 3:
                        self.stop()

            def adapt(self, busy):
                self.last_poll = time.monotonic()
                if self.stages["screenSourceSkips"] >= 3:
                    while pending.frames:
                        pending.pop()
                    pending.waiting_for_credit = False
                return 4

            def stop(self):
                self.local = None

        view = Viewer()
        args = ["-f","x11grab","-framerate","30","-video_size","1280x720","-i",air_capture.display_name()]
        await asyncio.wait_for(air_capture.run(view,desc,FORMATS["720p30"],None,"",MAX_FRAME,
            approved_screen=args,modes=spatial_modes("720p30",3,"screen")),12)
        self.assertFalse(view.error, view.error)
        self.assertGreaterEqual(view.stages["screenSourceSkips"], 3)
        self.assertEqual(view.resumed, 3)

    async def test_source_picker(self):
        with patch.dict(os.environ, {"DISPLAY":"localhost:10","XDG_SESSION_TYPE":"x11"}):
            self.assertIsNone(air_capture.display_name())
        with patch.dict(os.environ, {"DISPLAY":":17","XDG_SESSION_TYPE":"wayland"}):
            self.assertIsNone(air_capture.display_name())
        with patch.object(air_capture,"capabilities",return_value={"screen":True}):
            async def denied(args):
                raise ValueError("cancelled")
            with patch.object(air_capture,"selection",denied):
                with self.assertRaisesRegex(ValueError,"cancelled"): await air_capture.screen_input(30)

    @patch.dict(os.environ, {"GDK_BACKEND": "x11", "GSK_RENDERER": "cairo"})
    async def test_real_picker_accepts_russian_labels(self):
        choice = asyncio.create_task(air_capture.screen_input(30))
        try:
            deadline = time.monotonic() + 35
            while time.monotonic() < deadline:
                await asyncio.sleep(.1)
                if choice.done():
                    await choice
                    self.fail("screen selected without user action")
                found = subprocess.run(
                    ["xdotool", "search", "--onlyvisible", "--name", "^Что показать участникам Эфира[?]$"],
                    capture_output=True, env={**os.environ, "LC_ALL": "C.UTF-8"})
                if found.returncode == 0:
                    window = found.stdout.splitlines()[-1].decode()
                    subprocess.run(["xdotool","windowfocus","--sync",window,"key","--clearmodifiers","End","Return"],check=True)
                    break
            else:
                self.fail("source picker did not become visible")
            args = await asyncio.wait_for(choice, 5)
            self.assertEqual(args[-2:], ["-i", air_capture.display_name()])
            self.assertNotIn("-window_id", args)
        finally:
            choice.cancel()
            await asyncio.gather(choice, return_exceptions=True)

    async def test_encoder_changes_budget_without_reopening_screen(self):
        desc={"source":"screen","format":"720p30"}
        class Viewer:
            quality = Quality()
            local=desc
            last_poll=time.monotonic()
            targets={}
            error=""
            def __init__(self):
                self.stamps=[]
            def stop(self):
                self.local=None
            def put(self,stamp,data):
                self.last_poll=time.monotonic()
                self.stamps.append(stamp)
                if stamp>=7000:
                    self.stop()
            def adapt(self,busy):
                return 3 if 1500<=self.stamps[-1]<4500 else 1
        view=Viewer()
        with patch.object(air_capture,"screen_input",return_value=["-f","x11grab","-framerate","30","-i",air_capture.display_name()]) as picker:
            await asyncio.wait_for(air_capture.run(view,desc,FORMATS["720p30"],None,"",MAX_FRAME),18)
        self.assertFalse(view.error,view.error)
        picker.assert_awaited_once()
        low=sum(2200<=ms<4200 for ms in view.stamps)
        recovered=sum(4900<=ms<6900 for ms in view.stamps)
        self.assertGreaterEqual(low,3)
        self.assertLessEqual(low,9)
        self.assertGreater(recovered,2*low)
        self.assertLessEqual(recovered,42)
        self.assertTrue(all(b>a for a,b in zip(view.stamps,view.stamps[1:])))

    async def test_real_detail_at_equal_low_bitrate(self):
        import av
        import numpy as np
        desc = {"source":"screen","format":"720p30"}
        class Viewer:
            quality = Quality()
            local = desc
            targets = {}
            last_poll = time.monotonic()
            error = ""
            def __init__(self,width):
                self.decoder = av.CodecContext.create("vp8","r")
                self.width = width
                self.contrasts = []
                self.edges = []
            def stop(self):
                self.local = None
            def put(self,stamp,data):
                self.last_poll = time.monotonic()
                for frame in self.decoder.decode(av.Packet(data)):
                    if frame.width == self.width and stamp > 500:
                        row = frame.to_ndarray(format="gray")[frame.height//2,8:-8].astype(float)
                        self.contrasts.append(float(np.percentile(row,90)-np.percentile(row,10)))
                        light = row > 128
                        self.edges.append(int(np.count_nonzero(light[1:] != light[:-1])))
                if stamp >= 2000:
                    self.stop()
            def adapt(self,busy): return 3
        with tempfile.TemporaryDirectory() as directory:
            bitmap = Path(directory)/"lines.xbm"
            bitmap.write_text("#define lines_width 8\n#define lines_height 1\n"
                              "static unsigned char lines_bits[] = {\n   0x33 };\n",encoding="ascii")
            subprocess.run(["xsetroot","-bitmap",str(bitmap),"-fg","white","-bg","black"],check=True)
            try:
                results = []
                args = ["-f","x11grab","-framerate","30","-draw_mouse","0","-video_size","1280x720","-i",air_capture.display_name()]
                for version in (2,3):
                    modes = spatial_modes("720p30",version)
                    view = Viewer(modes[3][0])
                    await asyncio.wait_for(air_capture.run(view,desc,FORMATS["720p30"],None,"",MAX_FRAME,
                                                          approved_screen=args,modes=modes),12)
                    self.assertFalse(view.error,view.error)
                    self.assertGreater(len(view.edges),5)
                    results.append((int(np.median(view.edges)),round(float(np.median(view.contrasts)),1)))
            finally:
                subprocess.run(["xsetroot","-solid","black"],check=True)
        print("Decoded VP8 at 62000 bit/s and 12 fps (edges, contrast):",results,flush=True)
        self.assertGreater(results[1][0], 500)
        self.assertGreater(results[1][1], results[0][1]+30)

    async def test_spatial_keyframes_on_the_same_capture(self):
        desc={"source":"screen","format":"720p30"}
        class Viewer:
            quality = Quality()
            local=desc
            targets={}
            last_poll=time.monotonic()
            error=""
            def __init__(self):
                self.stamp=0
                self.sizes=[]
            def stop(self):
                self.local=None
            def put(self,stamp,data):
                self.last_poll=time.monotonic()
                self.stamp=stamp
                if keyframe(data,"720p30",2):
                    size=(int.from_bytes(data[6:8],"little"),int.from_bytes(data[8:10],"little"))
                    if not self.sizes or self.sizes[-1]!=size:
                        self.sizes.append(size)
                if stamp>=5000:self.stop()
            def adapt(self,busy):
                return 4 if 1200<=self.stamp<3400 else 0
        view=Viewer()
        with patch.object(air_capture,"screen_input",return_value=["-f","x11grab","-framerate","30","-i",air_capture.display_name()]) as picker:
            await asyncio.wait_for(air_capture.run(view,desc,FORMATS["720p30"],None,"",MAX_FRAME,modes=spatial_modes("720p30")),18)
        picker.assert_awaited_once()
        self.assertFalse(view.error,view.error)
        self.assertEqual(view.sizes,[(1280,720),(256,144),(1280,720)])

    async def test_prism_captures_rgb_from_approved_display(self):
        import numpy as np
        prism = runpy.run_path(str(Path(air_capture.__file__).with_name("air_prism.py")))
        desc={"source":"screen","format":"720p30","codec":"altnet-prism-1","v":3}
        subprocess.run(["xsetroot","-solid","#205080"],check=True)
        class Viewer:
            quality = Quality()
            local, last_poll, error = desc, time.monotonic(), ""
            last = None
            previous = None
            targets = {}
            stages = {"screenSourceSkips": 0}
            zstd_count = 0
            count = 0
            def adapt(self, busy): return 0
            def stop(self): self.local=None
            def put(self, stamp, data):
                self.last_poll=time.monotonic()
                if data[3] & 128: self.zstd_count += 1
                self.previous=prism["restore"](data,stamp,{(1280,720)},self.previous,self.last)
                self.last=stamp
                self.count+=1
                if self.count>=3:self.stop()
        modes = (False, True) if prism["_zstd"]() else (False,)
        for negotiated_zstd in modes:
            with self.subTest(zstd=negotiated_zstd):
                view=Viewer()
                view.prism_zstd=negotiated_zstd
                await asyncio.wait_for(air_capture.run(view,desc,FORMATS["720p30"],None,"",MAX_FRAME,
                    approved_screen=["-f","x11grab","-framerate","30","-i",air_capture.display_name()],
                    modes=spatial_modes("720p30",3,"screen")),15)
                self.assertFalse(view.error,view.error)
                self.assertGreaterEqual(view.count,3)
                self.assertTrue(np.all(view.previous[40,40]==(32,80,128)),view.previous[40,40])
                self.assertEqual(view.zstd_count > 0, negotiated_zstd)

    async def test_native_window_shares_only_the_selected_pixels_at_low_rate(self):
        import numpy as np
        import ctypes as c
        from ctypes.util import find_library

        x11 = c.CDLL(find_library("X11"))
        ptr, xid, uint = c.c_void_p, c.c_ulong, c.c_uint
        def bind(name, result, *params):
            fn = getattr(x11, name)
            fn.argtypes, fn.restype = params, result
            return fn
        display = bind("XOpenDisplay", ptr, c.c_char_p)(None)
        self.assertTrue(display)
        close = bind("XCloseDisplay", c.c_int, ptr)
        try:
            root = bind("XDefaultRootWindow", xid, ptr)(display)
            make = bind("XCreateSimpleWindow", xid, ptr, xid, c.c_int, c.c_int, uint, uint, uint, xid, xid)
            target = make(display, root, 40, 30, 480, 270, 0, 0, 0x215385)
            lower = make(display, target, 0, 135, 480, 135, 0, 0, 0xb53f68)
            show = bind("XMapWindow", c.c_int, ptr, xid)
            show(display, target)
            show(display, lower)
            bind("XSync", c.c_int, ptr, c.c_int)(display, 0)
            prism = runpy.run_path(str(Path(air_capture.__file__).with_name("air_prism.py")))
            desc = {"source":"screen","format":"1080p60","codec":"altnet-prism-1","v":3}
            class Viewer:
                quality = Quality()
                local, last_poll, error = desc, time.monotonic(), ""
                targets = {}
                stages = {"screenSourceSkips": 0}
                prism_zstd = bool(prism["_zstd"]())
                restored = None
                stamp = None
                def adapt(self, busy): return 4
                def stop(self): self.local = None
                def put(self, stamp, data):
                    self.last_poll = time.monotonic()
                    if (data[3] & 127) not in prism["EXACT"]:
                        return
                    width,height = prism["REGION"].unpack_from(data, 4)[:2]
                    if (width,height) == (256,144):
                        self.restored = prism["restore"](data, stamp, {(width,height)}, self.restored, self.stamp)
                        self.stamp = stamp
                        self.stop()
            async def select_window(args):
                return b"window\n" if args[0].endswith("zenity") else f"xwininfo: Window id: {target} known\n".encode()
            view=Viewer()
            with patch.object(air_capture,"selection",select_window):
                await asyncio.wait_for(air_capture.run(view,desc,FORMATS["1080p60"],None,"",MAX_FRAME,
                    modes=spatial_modes("1080p60",3,"screen")),12)
            self.assertFalse(view.error,view.error)
            self.assertIsNotNone(view.restored)
            self.assertTrue(np.all(view.restored[36,128] == (33,83,133)),view.restored[36,128])
            self.assertTrue(np.all(view.restored[98,128] == (181,63,104)),view.restored[98,128])
        finally:
            close(display)

    async def test_x11(self):
        self.assertTrue(air_capture.display_name(),"Run with xvfb-run and XDG_SESSION_TYPE=x11")
        for fmt,geometry in FORMATS.items():
            desc={"source":"screen","format":fmt}
            class Viewer:
                quality = Quality()
                local=desc
                last_poll=time.monotonic()
                last_stamp=-1
                error=""
                count=0
                started=None
                targets={}
                def adapt(self, busy): return 0
                def stop(self): self.local=None
                def put(self,stamp,data):
                    if self.count==0:
                        assert keyframe(data,fmt)
                        self.started=time.monotonic()
                    assert stamp>self.last_stamp
                    self.last_stamp=stamp
                    self.last_poll=time.monotonic()
                    self.count+=1
                    if self.last_poll-self.started>=1.5: self.stop()
            async def approve(args):
                self.assertEqual(args[0],"/usr/bin/zenity")
                return b"desktop\n"
            view=Viewer()
            with patch.object(air_capture,"selection",approve), patch.object(air_capture,"capabilities",return_value={"screen":True}):
                await asyncio.wait_for(air_capture.run(view,desc,geometry,None,"",MAX_FRAME),18)
            self.assertFalse(view.error,view.error)
            self.assertGreaterEqual(view.count,5)
            print(fmt,"native captured",view.count,"frames in",round(view.last_poll-view.started,2),"seconds",flush=True)


if __name__=="__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--priority-probe":
        print(json.dumps(priority_capture(int(sys.argv[2]))), flush=True)
    elif len(sys.argv) == 2 and sys.argv[1] == "--graph-probe":
        print(json.dumps(graph_lifetime_capture()), flush=True)
    else:
        unittest.main()
