#!/usr/bin/env python3
"""Числовая opt-in диагностика: приватность, квоты и неизменность аудиопути.

Проверки каталогов исполняются на Linux; остальные также работают без Pulse.
Сравнение AST закрепляет алгоритмы published cecd2861 до вставки наблюдений;
отдельная небольшая фикстура закрепляет принятый Room.transmit с coalescing.
Это не проверка задержки WAN и не доказательство отсутствия native underrun.
"""
import ast
import asyncio
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import runpy
import signal
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock

ROOT = Path(__file__).resolve().parents[1] / "browser/tor-browser/linux"
BASELINE = Path(__file__).resolve().parent / "fixtures/audio-trace-baseline"
BASELINE_SHA = {
    "voice_transport.py": "45575063905b939e251206f17405625fc3ad4a573b1b2fa362e4d3f852e36a01",
    "air_playout.py": "bb8931a232f05cc875c28f02fd936570954c40aec53b50ec1fe464bc8fcd591d",
}
TRANSMIT_FIXTURE_SHA = "c80849d304943eba6bb7ec567d352ca07f0a04efc3d4a29723f1e37f71b8e76c"
strip_feedback = runpy.run_path(str(Path(__file__).with_name('air-playout-feedback-scope.py')))['strip_feedback']
sys.path.insert(0, str(ROOT))
import air_audio_trace as diag
import air_playout
spec = importlib.util.spec_from_file_location("voice_trace_test", ROOT / "voice_transport.py")
voice = importlib.util.module_from_spec(spec)
if sys.platform == "win32":
    # Эти unit cases не вызывают libc/prctl, PulseAudio или нативный codec.
    with patch("ctypes.CDLL", return_value=Mock()):
        spec.loader.exec_module(voice)
else:
    spec.loader.exec_module(voice)


class StripTrace(ast.NodeTransformer):
    def visit_If(self, node):
        text = ast.unparse(node.test)
        if "_AUDIO_TRACE" in text or "ALTNET_AIR_TRACE" in text or "trace is not None" in text:
            return None
        return self.generic_visit(node)

    def visit_Global(self, node):
        return None if node.names == ["_AUDIO_TRACE"] else node

    def visit_Assign(self, node):
        names = [n.id for target in node.targets for n in ast.walk(target) if isinstance(n, ast.Name)]
        if any(n == "_AUDIO_TRACE" or n.startswith("trace") or n == "waited" for n in names):
            return None
        return self.generic_visit(node)

    def visit_FunctionDef(self, node):
        return None if node.name == "trace_state" else self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node):
        node = self.generic_visit(node)
        if node.name == "read_audio_packet":
            assignment, result = node.body[-2:]
            assert isinstance(assignment, ast.Assign) and isinstance(result, ast.Return)
            result.value = assignment.value
            node.body.pop(-2)
        return node

    def visit_keyword(self, node):
        if node.arg == "input_wait" and isinstance(node.value, ast.Name) and node.value.id == "waited":
            node.value = ast.parse("input_wait.complete_record(now)", mode="eval").body
        return self.generic_visit(node)


def baseline_tree(name):
    original = (BASELINE / name).read_bytes()
    if hashlib.sha256(original).hexdigest() != BASELINE_SHA[name]:
        raise ValueError("Published audio baseline differs")
    if name == "air_playout.py":
        scope = Path(__file__).with_name("fixtures") / "air-prebuffer-scope.py"
        if hashlib.sha256(scope.read_bytes()).hexdigest() != "80a49da4d92546122584febdcecdced96bd13f27db4fcddbe5f61f7acad97c21":
            raise ValueError("Approved native refill scope changed")
        return ast.parse(runpy.run_path(str(scope))["with_refill"](original.decode("utf-8")))
    return ast.parse(original.decode("utf-8"))


def observation_algorithm(tree, name):
    tree = strip_feedback(tree, name)
    if name == "voice_transport.py":
        tree = runpy.run_path(str(Path(__file__).with_name("air-strong-scope.py")))["strip_strong"](tree)
    # Reserve and PauseRecovery now have intentional history/speech-preservation
    # revisions, tested separately and in the real Pulse replay. Keep the original,
    # SHA-pinned player fixture as the pre-fix replay reference; all remaining
    # scheduling, PCM, Pulse and codec code still has to match after trace removal.
    if name == "air_playout.py":
        tree.body = [node for node in tree.body
                     if not (isinstance(node, ast.ClassDef) and node.name in ("Reserve", "PauseRecovery"))]
    elif name == "voice_transport.py":
        # Исключаем только отдельно закреплённый transmit, не весь Room.
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and node.name == "Room":
                node.body = [method for method in node.body if not (
                    isinstance(method, ast.AsyncFunctionDef) and method.name == "transmit")]
    return ast.dump(tree, include_attributes=False)


def transmit_fixture():
    data = (BASELINE / "room-transmit-coalescing.py").read_bytes()
    if hashlib.sha256(data).hexdigest() != TRANSMIT_FIXTURE_SHA:
        raise ValueError("Reviewed Room.transmit fixture differs")
    return ast.parse(data.decode("utf-8")).body[0]


def memory_trace():
    t = diag.AudioTrace.__new__(diag.AudioTrace)
    t.origin = 100_000_000
    t.wall = 1
    t.pid, t.role, t.basename = 1, "transport", "audio-trace-transport-1"
    t.events, t.counts, t.last, t.saved, t.flows = [], {}, {}, {}, {}
    t.dropped = t.flow_overflow = t.errors = t.serial = 0
    t.requested = t.expired = False
    t.window_start, t.previous_counts = t.origin, {}
    t.previous_flow_overflow = 0
    t.checkpoint_quota = False
    t.checkpoints, t.loop = [], None
    t.camera = None
    return t


class Semantics(unittest.TestCase):
    def test_isolated_player_loads_its_sibling_without_pythonpath(self):
        script = """import os,runpy,sys
os.environ['ALTNET_AIR_TRACE']='1'
os.environ['ALTNET_AIR_DIAGNOSTICS']=''
scope=runpy.run_path(sys.argv[1])
def marker():raise RuntimeError('reached-library')
scope['play'].__globals__['library']=marker
try:scope['play']('unused')
except RuntimeError as error:
    if str(error)!='reached-library':raise
else:raise AssertionError('missing marker')
"""
        result=subprocess.run([sys.executable,"-IB","-c",script,str(ROOT/"air_playout.py")],
            capture_output=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr.decode(errors="replace"))

    def test_exact_published_algorithms_without_observation(self):
        for name in BASELINE_SHA:
            with self.subTest(name=name):
                tree = StripTrace().visit(ast.parse((ROOT / name).read_text(encoding="utf-8")))
                # AST fields vary across Python3.10/3.14; parse both exact
                # source versions in this interpreter rather than pinning a dump.
                self.assertEqual(observation_algorithm(tree, name),
                    observation_algorithm(baseline_tree(name), name))

    def test_observation_guard_still_detects_changed_pulse_budget(self):
        original = baseline_tree("air_playout.py")
        changed = baseline_tree("air_playout.py")
        budget = next(node for node in changed.body if isinstance(node, ast.FunctionDef)
                      and node.name == "attributes")
        budget.body = ast.parse("return None").body
        self.assertNotEqual(observation_algorithm(original, "air_playout.py"),
                            observation_algorithm(changed, "air_playout.py"))

    def test_exact_reviewed_room_transmit_without_observation(self):
        tree = ast.parse((ROOT / "voice_transport.py").read_bytes())
        room = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Room")
        method = next(n for n in room.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "transmit")
        self.assertEqual(ast.dump(StripTrace().visit(method), include_attributes=False),
                         ast.dump(transmit_fixture(), include_attributes=False))

    def test_transmit_fixture_byte_change_is_rejected(self):
        with patch.object(Path, "read_bytes", return_value=b"async def transmit(): pass\n"):
            with self.assertRaises(ValueError):
                transmit_fixture()

    def test_observation_guard_detects_changes_outside_room_transmit(self):
        for class_name, method_name in (("Room", "broadcast"), ("Pulse", "play")):
            with self.subTest(class_name=class_name, method_name=method_name):
                original = baseline_tree("voice_transport.py")
                changed = baseline_tree("voice_transport.py")
                owner = next(n for n in changed.body if isinstance(n, ast.ClassDef) and n.name == class_name)
                method = next(n for n in owner.body if isinstance(n, ast.AsyncFunctionDef) and n.name == method_name)
                method.body = ast.parse("return None").body
                self.assertNotEqual(observation_algorithm(original, "voice_transport.py"),
                                    observation_algorithm(changed, "voice_transport.py"))

    def test_reviewed_transmit_guard_detects_changed_deadline(self):
        original = transmit_fixture()
        changed = copy.deepcopy(original)
        timeout = next(n for n in ast.walk(changed) if isinstance(n, ast.keyword)
                       and n.arg == "timeout")
        timeout.value = ast.Constant(.1)
        self.assertNotEqual(ast.dump(original, include_attributes=False),
                            ast.dump(changed, include_attributes=False))

    def test_baseline_byte_change_is_rejected(self):
        with patch.object(Path,"read_bytes",return_value=b"pass\n"):
            with self.assertRaises(ValueError):baseline_tree("air_playout.py")

    def test_disabled_has_no_constructor_io_or_clock(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(diag, "AudioTrace") as constructor, \
                patch.object(diag.time, "monotonic_ns", side_effect=AssertionError("clock")):
            self.assertIsNone(diag.get_trace("transport"))
            constructor.assert_not_called()

    def test_native_policy_and_frame_thresholds_unchanged(self):
        self.assertEqual((air_playout.SHORT, air_playout.MEDIUM, air_playout.LONG), (220, 420, 700))
        a = air_playout.attributes(700)
        self.assertEqual((a.tlength, a.prebuf, a.minreq), (67200, air_playout.DEFAULT, 1920))
        for target in (air_playout.SHORT, air_playout.MEDIUM, air_playout.LONG):
            requested = air_playout.attributes(target, refill=True)
            self.assertEqual(requested.tlength, 96 * target)
            self.assertEqual(requested.minreq, air_playout.FRAME_BYTES)
            self.assertEqual(requested.prebuf, 40320 if target == 700 else air_playout.DEFAULT)
        policy = air_playout.Reserve()
        self.assertEqual(policy.observe(0, video=False, start=True, underrun=False, input_wait=0), 220)
        self.assertEqual(policy.observe(1, video=False, start=False, underrun=True, input_wait=.03), 700)


class NumericTrace(unittest.TestCase):
    def test_periodic_and_long_gap_events(self):
        t = memory_trace()
        with patch.object(diag.time, "monotonic_ns", side_effect=[100_000_000,120_000_000,140_000_000,160_000_000,240_000_000]):
            for _ in range(5): t.point("capture", 1, values=(1920,))
        self.assertEqual(len(t.events), 4)
        self.assertEqual(t.events[-1][3:5], [5,80_000_000])

    def test_slow_operation_is_measured_independently_of_interarrival(self):
        t = memory_trace()
        with patch.object(diag.time, "monotonic_ns", return_value=200_000_000):
            for _ in range(4):t.point("decode", 1, begin=140_000_000)
        self.assertEqual(t.events[-1][5], 60_000_000)
        self.assertEqual(len(t.events),4)

    def test_rejects_strings_bytes_and_nonfinite_without_leaking(self):
        t = memory_trace()
        with patch.object(diag.time, "monotonic_ns", return_value=t.origin):
            for value in ("private-address", b"PCM", float("nan"), float("inf")):
                t.point("receive", values=(value,), force=True)
        self.assertEqual(t.events, [])
        self.assertEqual(t.errors,4)

    def test_events_and_object_references_bounded(self):
        t = memory_trace()
        with patch.object(diag.time, "monotonic_ns", return_value=t.origin):
            for _ in range(diag.LIMIT+7):t.point("underflow", force=True)
        self.assertEqual(len(t.events),diag.LIMIT)
        self.assertEqual(t.dropped,7)
        owners=[object() for _ in range(diag.FLOW_LIMIT+2)]
        self.assertEqual(t.flow(owners[0]),t.flow(owners[0]))
        for item in owners:t.flow(item)
        self.assertEqual(len(t.flows),diag.FLOW_LIMIT)
        self.assertEqual(t.flow_overflow,2)

    def test_runtime_limit_exposes_incomplete_coverage(self):
        t = memory_trace()
        with patch.object(diag.time,"monotonic_ns",return_value=t.origin+diag.DURATION_NS+1):
            t.point("write",force=True)
        self.assertTrue(t.expired)
        self.assertEqual(t.events,[])

    def test_signal_defers_async_and_sync_writes(self):
        t=memory_trace()
        with patch.object(t,"_write") as write:
            t._signal()
            self.assertTrue(t.requested)
            write.assert_not_called()
            t.requested=False
            t.loop=Mock()
            t._signal()
            t.loop.call_soon.assert_called_once_with(t.poll)
            write.assert_not_called()

    def test_checkpoint_exports_only_numeric_rows_and_records_its_cost(self):
        t=memory_trace()
        with patch.object(diag.time,"monotonic_ns",return_value=200_000_000):
            t.point("capture",1,values=(1920,))
            t.requested=True
            with patch.object(t,"_write") as write:t.poll()
        result=write.call_args_list[0].args[1]
        encoded=json.dumps(result,allow_nan=False)
        self.assertNotIn("PCM",encoded)
        self.assertEqual(result["serial"],1)
        self.assertEqual(len(t.checkpoints),1)
        self.assertFalse(t.requested)

    def test_checkpoint_failure_never_escapes_into_audio(self):
        t=memory_trace();t.requested=True
        with patch.object(diag.time,"monotonic_ns",return_value=200_000_000), \
                patch.object(t,"_write",side_effect=OSError("denied")):
            t.poll()
        self.assertEqual(t.errors,2)

    def test_repeated_checkpoints_preserve_every_window_and_cumulative_counts(self):
        t=memory_trace();saved={}
        def remember(name,value):saved[name]=copy.deepcopy(value)
        with patch.object(t,"_write",side_effect=remember), \
                patch.object(diag.time,"monotonic_ns",return_value=200_000_000):
            for _ in range(3):
                t.point("receive",1,values=(64,),force=True)
                t.requested=True;t.poll()
        windows=[saved[t.basename+f".{i:04d}.json"] for i in range(1,4)]
        received=[row for window in windows for row in window["events"] if row[1]==diag.STAGES["receive"]]
        self.assertEqual([row[3] for row in received],[1,2,3])
        self.assertIn([diag.STAGES["receive"],1,2],windows[-1]["previousCounts"])
        self.assertEqual(len([r for r in t.events if r[1]==diag.STAGES["receive"]]),0)
        self.assertEqual(len(t.checkpoints),3)

    def test_failed_data_write_retains_all_events_and_window_start(self):
        t=memory_trace();saved=[]
        def fail_data(name,value):
            if name.endswith('.0001.json'):raise OSError('disk')
            saved.append(copy.deepcopy(value))
        with patch.object(diag.time,"monotonic_ns",return_value=200_000_000):
            t.point("receive",1,values=(64,),force=True)
            t.dropped=7;t.requested=True
            with patch.object(t,"_write",side_effect=fail_data):t.poll()
        self.assertEqual(t.window_start,t.origin)
        self.assertEqual(t.events[0][1],diag.STAGES["receive"])
        self.assertEqual(t.dropped,7)
        self.assertEqual(t.errors,1)

    def test_checkpoint_quota_prevents_unbounded_files(self):
        t=memory_trace()
        with patch.object(diag.time,"monotonic_ns",return_value=200_000_000),patch.object(t,"_write") as write:
            for _ in range(diag.CHECKPOINT_LIMIT+3):t.requested=True;t.poll()
        self.assertEqual(t.serial,diag.CHECKPOINT_LIMIT)
        self.assertTrue(t.checkpoint_quota)
        self.assertEqual(write.call_count,diag.CHECKPOINT_LIMIT*2)


class TransportHooks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.old=voice._AUDIO_TRACE
        voice._AUDIO_TRACE=None

    def tearDown(self):voice._AUDIO_TRACE=self.old

    async def test_disabled_capture_and_pipe_do_not_sample_clock(self):
        pulse=voice.Pulse.__new__(voice.Pulse)
        pulse.feedback_expected=False;pulse.feedback=None
        pulse.capture=SimpleNamespace(stdout=SimpleNamespace(fileno=lambda:42))
        pulse.playback=SimpleNamespace(poll=lambda:None,stdin=SimpleNamespace(fileno=lambda:43))
        frame=b"\x05\x00"*960
        with patch.object(voice.os,"read",return_value=frame), \
                patch.object(voice.os,"write",return_value=1921) as write, \
                patch.object(voice.time,"monotonic_ns",side_effect=AssertionError("disabled clock")):
            self.assertEqual(await pulse.read(),frame)
            await pulse.play(frame,video=True,start=False)
            self.assertEqual(write.call_args.args,(43,b"\x01"+frame))

    async def test_enabled_capture_and_pipe_preserve_pcm_and_emit_only_counts(self):
        t=memory_trace();voice._AUDIO_TRACE=t
        pulse=voice.Pulse.__new__(voice.Pulse)
        pulse.feedback_expected=False;pulse.feedback=None
        pulse.capture=SimpleNamespace(stdout=SimpleNamespace(fileno=lambda:42))
        pulse.playback=SimpleNamespace(pid=123,poll=lambda:None,stdin=SimpleNamespace(fileno=lambda:43))
        frame=b"\x05\x00"*960
        with patch.object(voice.os,"read",return_value=frame), \
                patch.object(voice.os,"write",return_value=1921) as write, \
                patch.object(voice.time,"monotonic_ns",return_value=200_000_000):
            self.assertEqual(await pulse.read(),frame)
            await pulse.play(frame,video=False,start=True)
        self.assertEqual(write.call_args.args,(43,b"\x02"+frame))
        self.assertEqual([x[1] for x in t.events],[diag.STAGES["capture"],diag.STAGES["pipe"]])
        self.assertEqual(t.events[-1][6:],[123,0,1])

    async def test_real_packet_reader_preserves_headers_payload_and_errors(self):
        t=memory_trace();voice._AUDIO_TRACE=t
        reader=asyncio.StreamReader();reader.feed_data(b"\x00\x03ABC");reader.feed_eof()
        with patch.object(voice.time,"monotonic_ns",return_value=200_000_000):
            self.assertEqual(await voice.read_audio_packet(reader),b"ABC")
            with self.assertRaises(asyncio.IncompleteReadError):await voice.read_audio_packet(reader)
        self.assertEqual([x[1] for x in t.events],[diag.STAGES["header"],diag.STAGES["payload"]])
        self.assertNotIn("ABC",json.dumps(t.events))

    async def test_room_transmit_flushes_first_without_waiting_for_future(self):
        t=memory_trace();voice._AUDIO_TRACE=t
        queue=asyncio.Queue();queue.put_nowait(b"\x00\x01A")
        sent=[];ready=asyncio.Event();blocked=asyncio.Event()
        class Writer:
            def write(self,data):sent.append(data);ready.set()
            async def drain(self):await blocked.wait()
        room=voice.Room.__new__(voice.Room)
        task=asyncio.create_task(room.transmit(Writer(),queue,SimpleNamespace(distant_video=set())))
        try:
            await asyncio.wait_for(ready.wait(),1)
            self.assertEqual(sent,[b"\x00\x01A"])
            self.assertTrue(queue.empty())
        finally:
            task.cancel();await asyncio.gather(task,return_exceptions=True)

    async def test_transmit_trace_enabled_and_disabled_preserve_framing_waits_and_cancel(self):
        async def run(enabled):
            trace = memory_trace() if enabled else None
            voice._AUDIO_TRACE = trace
            now = [10.]
            queue = asyncio.Queue()
            arrivals = asyncio.Queue()
            writes, waits, pending, drain_deadlines = [], [], [], []
            entered = asyncio.Event()

            class Writer:
                def write(self, data):
                    writes.append(data)
                    arrivals.put_nowait(data)
                async def drain(self):
                    return None

            async def observed_wait(tasks, *, timeout):
                waits.append(timeout)
                pending.extend(tasks)
                entered.set()
                # Передаём тот же deadline настоящему asyncio.wait. Продюсер
                # освобождается событием входа, не догадкой о числе loop ticks.
                return await asyncio.wait(tasks, timeout=timeout)

            async def observed_drain(awaitable, timeout):
                drain_deadlines.append(timeout)
                return await asyncio.wait_for(awaitable, timeout)

            def trace_clock():
                if not enabled:
                    raise AssertionError("disabled trace sampled clock")
                return 200_000_000

            proxy = SimpleNamespace(create_task=asyncio.create_task, wait=observed_wait,
                                    gather=asyncio.gather, wait_for=observed_drain)
            clock = SimpleNamespace(monotonic=lambda: now[0], monotonic_ns=trace_clock)
            room = voice.Room.__new__(voice.Room)
            meter = SimpleNamespace(distant_video={"camera"})
            frame = lambda number: b"\x00\x01" + bytes([number])
            with patch.object(voice, "asyncio", proxy), patch.object(voice, "time", clock), \
                    patch.object(diag.time, "monotonic_ns", return_value=200_000_000):
                task = asyncio.create_task(room.transmit(Writer(), queue, meter))
                try:
                    queue.put_nowait(frame(1))
                    self.assertEqual(await asyncio.wait_for(arrivals.get(), 1), frame(1))
                    self.assertEqual(waits, [])
                    now[0] += .02
                    queue.put_nowait(frame(2))
                    await asyncio.wait_for(entered.wait(), 1)
                    self.assertEqual(writes, [frame(1)])
                    queue.put_nowait(frame(3))
                    self.assertEqual(await asyncio.wait_for(arrivals.get(), 1), frame(2) + frame(3))
                    now[0] += .12
                    for number in range(4, 9):
                        queue.put_nowait(frame(number))
                    self.assertEqual(await asyncio.wait_for(arrivals.get(), 1),
                                     b"".join(frame(number) for number in range(4, 9)))
                    queue.put_nowait(b"\x00\x00")
                    self.assertEqual(await asyncio.wait_for(arrivals.get(), 1), b"\x00\x00")
                    queue.put_nowait(frame(9))
                    self.assertEqual(await asyncio.wait_for(arrivals.get(), 1), frame(9))
                    entered.clear()
                    now[0] += .02
                    queue.put_nowait(frame(10))
                    await asyncio.wait_for(entered.wait(), 1)
                    task.cancel()
                    result = await asyncio.gather(task, return_exceptions=True)
                    self.assertIsInstance(result[0], asyncio.CancelledError)
                    self.assertEqual(len(writes), 5, "cancel must not flush held audio")
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
            self.assertTrue(all(child.done() for child in pending))
            self.assertEqual(waits, [.025, .025])
            self.assertEqual(drain_deadlines, [5] * 5)
            if enabled:
                self.assertEqual(trace.counts[(diag.STAGES["send"], 1)], 5)
                self.assertEqual(trace.errors, 0)
                self.assertNotIn("PCM", json.dumps(trace.events))
            return writes, waits, drain_deadlines

        self.assertEqual(await run(False), await run(True))


@unittest.skipUnless(sys.platform.startswith("linux"),"Linux ownership/dirfd checks")
class PrivateFiles(unittest.TestCase):
    def test_private_export_and_refuse_public_directory_or_symlink(self):
        with tempfile.TemporaryDirectory(prefix="air-trace-unit-") as temporary:
            root=Path(temporary);root.chmod(0o700)
            def make(path):
                with patch.object(signal,"getsignal",return_value=signal.SIG_DFL), \
                        patch.object(signal,"signal",return_value=signal.SIG_DFL):
                    return diag.AudioTrace("player",str(path))
            trace=make(root)
            try:
                self.assertEqual(stat.S_IMODE((root/(trace.basename+".ready.json")).stat().st_mode),0o600)
                target=root/"untouched";target.write_text("private")
                (root/(trace.basename+".0001.json")).symlink_to(target)
                trace.requested=True;trace.poll()
                self.assertEqual(target.read_text(),"private")
                self.assertEqual(trace.errors,1)
            finally:os.close(trace.fd)
            public=root/"public";public.mkdir(mode=0o755)
            with self.assertRaises(ValueError):make(public)
            link=root/"link";link.symlink_to(public,target_is_directory=True)
            with self.assertRaises(OSError):make(link)

    def test_refuses_foreign_signal_without_changing_handler(self):
        with tempfile.TemporaryDirectory(prefix="air-trace-unit-") as temporary:
            Path(temporary).chmod(0o700)
            with patch.object(signal,"getsignal",return_value=lambda *_:None), patch.object(signal,"signal") as install:
                with self.assertRaises(ValueError):diag.AudioTrace("player",temporary)
                install.assert_not_called()

    def test_existing_regular_destination_and_hardlink_are_not_replaced(self):
        with tempfile.TemporaryDirectory(prefix="air-trace-unit-") as temporary:
            root=Path(temporary);root.chmod(0o700)
            with patch.object(signal,"getsignal",return_value=signal.SIG_DFL), \
                    patch.object(signal,"signal",return_value=signal.SIG_DFL):
                trace=diag.AudioTrace("player",temporary)
            try:
                name=trace.basename+".0001.json"
                target=root/name;target.write_text("keep");target.chmod(0o600)
                trace.requested=True;trace.poll()
                self.assertEqual(target.read_text(),"keep")
                target.unlink()
                trace.requested=True;trace.poll()
                name=trace.basename+".0002.json"
                target=root/name
                result=json.loads(target.read_text())
                self.assertEqual(result["schema"],"altnet-audio-trace-v1")
                self.assertEqual(stat.S_IMODE(target.stat().st_mode),0o600)
                snapshot=target.read_bytes()
                os.link(target,root/"hardlink")
                with self.assertRaises(ValueError):trace._write(name,{"changed":True})
                self.assertEqual(target.read_bytes(),snapshot)
                self.assertEqual(trace.errors,0)
            finally:os.close(trace.fd)

    def test_failed_initialization_preserves_foreign_ready_file(self):
        with tempfile.TemporaryDirectory(prefix="air-trace-unit-") as temporary:
            root=Path(temporary);root.chmod(0o700)
            target=root/f"audio-trace-player-{os.getpid()}.ready.json"
            target.write_text("keep");target.chmod(0o600)
            with patch.object(signal,"getsignal",return_value=signal.SIG_DFL), patch.object(signal,"signal") as install:
                with self.assertRaises(ValueError):diag.AudioTrace("player",temporary)
                self.assertEqual(target.read_text(),"keep")
                install.assert_not_called()


if __name__ == "__main__":
    unittest.main()
