"""Pure lifecycle/protocol regressions; no model, devices, network or real child."""
import ast
import asyncio
import io
import hashlib
import math
import os
from pathlib import Path
import runpy
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

LINUX = Path(__file__).resolve().parent/'fixtures/noise-worker-candidate'
BASELINE = Path(__file__).resolve().parent/'fixtures/noise-worker-baseline/voice_transport.py'
API = runpy.run_path(str(LINUX/'air_noise_worker.py'))
Worker, HEADER, READY = (API[k] for k in ('NoiseWorker', 'HEADER', 'READY'))
FRAME = struct.pack('<960h', *range(-480, 480))


class Child:
    def __init__(self, *, delay=2400, reply=True, bad=None, ready=True):
        self.returncode = None
        self.stdout = asyncio.StreamReader()
        self.writes, self.kills = [], 0
        self.pending = asyncio.Event()
        self.release_reap = None
        self.reply, self.bad, self.delay = reply, bad, delay
        self.dry, self.generation = bytes(delay*2), None
        self.stdin = SimpleNamespace(write=self.write, drain=AsyncMock(), close=Mock())
        if ready:
            self.stdout.feed_data(READY.pack(b'ANR1', delay))

    def write(self, data):
        self.writes.append(data)
        self.pending.set()
        if not self.reply:
            return
        magic, generation, sequence, size = HEADER.unpack(data[:HEADER.size])
        assert magic == b'ANI1' and size == 960 and len(data) == HEADER.size+1920
        if self.generation != generation:
            self.dry = bytes(self.delay*2)
            self.generation = generation
        joined = self.dry+data[HEADER.size:]
        output, self.dry = joined[:1920], joined[1920:]
        values = [x/32768 for x in struct.unpack('<960h', output)]
        if self.bad == 'nan': values[400] = math.nan
        if self.bad == 'clip': values[400] = 1.
        if self.bad == 'sequence': sequence += 1
        self.stdout.feed_data(HEADER.pack(b'ANO1', generation, sequence, size)
            + struct.pack('<960f', *values))

    def kill(self):
        self.kills += 1
        self.returncode = -9
        self.stdout.feed_eof()

    async def wait(self):
        if self.release_reap is not None:
            await self.release_reap.wait()
        return self.returncode


class WorkerTests(unittest.IsolatedAsyncioTestCase):
    async def create(self, **kw):
        child = Child(**kw)
        spawn = AsyncMock(return_value=child)
        worker = Worker(['reviewed-local-entry'], delay_samples=child.delay, spawn=spawn)
        self.addAsyncCleanup(worker.close)
        self.assertTrue(await worker.preload())
        return worker, child, spawn

    async def test_preload_singleflight_and_one_process_not_per_frame(self):
        worker, child, spawn = await self.create()
        await asyncio.gather(*(worker.preload() for _ in range(10)))
        for _ in range(8): await worker.process(FRAME)
        self.assertEqual(spawn.await_count, 1)
        self.assertEqual(len(child.writes), 8)
        self.assertEqual(spawn.call_args.args[-1], str(os.getpid()))

    async def test_50ms_alignment_survives_timeout_without_duplicate_or_lost_samples(self):
        worker, child, _ = await self.create()
        input_records = [struct.pack('<960h', *[(i*960+j)%30000 for j in range(960)]) for i in range(8)]
        actual = []
        for i, record in enumerate(input_records):
            if i == 4: child.reply = False
            actual.append(await worker.process(record))
        expected = bytes(2400*2)+b''.join(input_records)
        self.assertEqual(b''.join(actual), expected[:len(actual)*1920])
        self.assertTrue(worker.failed)
        self.assertEqual(child.kills, 1)
        self.assertEqual(len(child.writes), 5)
        await worker.close()
        self.assertIsNone(worker.process_handle)

    async def test_nonfinite_saturation_and_wrong_generation_reply_fail_to_aligned_dry(self):
        for bad in ('nan', 'clip', 'sequence'):
            worker, child, _ = await self.create(delay=0, bad=bad)
            self.assertEqual(await worker.process(FRAME), FRAME)
            self.assertTrue(worker.failed)
            await worker.close()
            self.assertEqual(child.kills, 1)

    async def test_no_second_inflight_or_unbounded_waiting_queue(self):
        worker, child, _ = await self.create(reply=False)
        first = asyncio.create_task(worker.process(FRAME))
        await child.pending.wait()
        with self.assertRaises(RuntimeError): await worker.process(FRAME)
        await first
        self.assertEqual(len(child.writes), 1)

    async def test_reset_during_record_revokes_late_result(self):
        worker, child, _ = await self.create(reply=False)
        first = asyncio.create_task(worker.process(FRAME))
        await child.pending.wait()
        worker.reset()
        self.assertIsNone(await first)
        self.assertEqual(await worker.process(FRAME), bytes(1920))

    async def test_cancelled_record_retires_owned_child_and_never_flushes(self):
        worker, child, _ = await self.create(reply=False)
        task = asyncio.create_task(worker.process(FRAME))
        await child.pending.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError): await task
        await worker.close()
        self.assertEqual(child.kills, 1)
        self.assertEqual(len(child.writes), 1)
        self.assertIsNone(worker.process_handle)

    async def test_close_owns_late_spawn_and_cancelled_close_waiter(self):
        gate, entered, reap = asyncio.Event(), asyncio.Event(), asyncio.Event()
        child = Child(); child.release_reap = reap
        async def spawn(*args, **kwargs):
            entered.set(); await gate.wait(); return child
        worker = Worker(['local'], delay_samples=2400, spawn=spawn)
        loading = asyncio.create_task(worker.preload())
        await entered.wait()
        closing = asyncio.create_task(worker.close())
        await asyncio.sleep(0); closing.cancel()
        with self.assertRaises(asyncio.CancelledError): await closing
        gate.set(); await loading
        self.assertTrue(worker.closed)
        self.assertIs(worker.process_handle, child)
        self.assertEqual(child.kills, 1)
        reap.set(); await worker.close()
        self.assertIsNone(worker.process_handle)

    async def test_wrong_declared_delay_never_becomes_ready(self):
        child = Child(delay=0)
        worker = Worker(['local'], delay_samples=2400, spawn=AsyncMock(return_value=child))
        self.assertFalse(await worker.preload())
        self.assertTrue(worker.failed)
        await worker.close()

    async def test_late_completed_reply_is_not_accepted_when_timer_callback_was_delayed(self):
        worker, child, _ = await self.create(delay=0)
        clock = [0.]
        original = child.write
        def delayed(data):
            original(data); clock[0] = .021
        child.stdin.write = delayed
        with patch.dict(Worker.process.__globals__, time=SimpleNamespace(monotonic=lambda: clock[0])):
            self.assertEqual(await worker.process(FRAME), FRAME)
        self.assertTrue(worker.failed)

    async def test_event_loop_remains_available_during_model_preload(self):
        child = Child(ready=False)
        worker = Worker(['local'], delay_samples=2400, spawn=AsyncMock(return_value=child))
        loading = asyncio.create_task(worker.preload())
        heartbeats = 0
        for _ in range(12):
            await asyncio.sleep(0); heartbeats += 1
        self.assertEqual(heartbeats, 12); self.assertFalse(loading.done())
        child.stdout.feed_data(READY.pack(b'ANR1', 2400))
        self.assertTrue(await loading); await worker.close()

    async def test_spawn_deadline_keeps_late_pid_owned_until_reaped(self):
        gate = asyncio.Event(); child = Child()
        async def spawn(*args, **kwargs): await gate.wait(); return child
        worker = Worker(['local'], delay_samples=2400, startup_timeout=.001, spawn=spawn)
        self.assertFalse(await worker.preload())
        self.assertTrue(worker.status()['ownedProcessPending'])
        self.assertFalse(worker.spawn_task.cancelled())
        self.assertEqual(await worker.process(FRAME), bytes(1920))
        gate.set(); await worker.close()
        self.assertEqual(child.kills, 1)
        self.assertFalse(worker.status()['ownedProcessPending'])

    async def test_model_load_deadline_kills_and_reaps_without_ready(self):
        child = Child(ready=False)
        worker = Worker(['local'], delay_samples=2400, startup_timeout=.001,
            spawn=AsyncMock(return_value=child))
        self.assertFalse(await worker.preload())
        await worker.close()
        self.assertEqual(child.kills, 1)
        self.assertIsNone(worker.process_handle)


def classes(path=None):
    tree = ast.parse((path or LINUX/'voice_transport.py').read_bytes())
    scope = {'asyncio': asyncio, 'struct': struct, '_AUDIO_TRACE': None,
        'VoiceError': ValueError, 'SAMPLES': 960,
        'Meter': lambda: SimpleNamespace(reset=Mock(), feed=Mock()),
        'load_route': Mock(side_effect=ValueError('no network')), 'load_room': lambda: None,
        'ssl': SimpleNamespace(SSLError=type('SSL', (Exception,), {}))}
    wanted = {'MicrophoneFilter', 'Session', 'Room'}
    exec(compile(ast.Module(body=[n for n in tree.body if isinstance(n, ast.ClassDef)
        and n.name in wanted], type_ignores=[]), '<actual-voice>', 'exec'), scope)
    return scope


class SessionTests(unittest.IsolatedAsyncioTestCase):
    def fixture(self):
        api = classes(); session = api['Session']()
        reads = 0
        async def read():
            nonlocal reads
            reads += 1
            if reads == 1: return FRAME
            await asyncio.Event().wait()
        session.devices = SimpleNamespace(read=AsyncMock(side_effect=read), mute=Mock())
        session.phase = 'connected'; session.noise.mode = 'balanced'
        gate, entered = asyncio.Event(), asyncio.Event()
        async def process(pcm): entered.set(); await gate.wait(); return pcm
        session.noise_worker = SimpleNamespace(process=AsyncMock(side_effect=process), reset=Mock(),
            close=AsyncMock(), preload=AsyncMock())
        return api, session, gate, entered

    async def test_default_and_off_music_have_exact_bytes_and_no_worker_io(self):
        api = classes(); session = api['Session'](); device = object(); session.devices = device
        for mode in ('off', 'music'):
            session.noise.configure(mode)
            self.assertIs(await session.filter_microphone(FRAME, device), FRAME)
            session.noise_worker = SimpleNamespace(reset=Mock(), process=AsyncMock())
            self.assertIs(await session.filter_microphone(FRAME, device), FRAME)
            session.noise_worker.process.assert_not_awaited()
            session.noise_worker = None

    async def test_every_revocation_is_rechecked_after_worker_await(self):
        for mutate in (lambda s: s.mute(True), lambda s: s.noise.reset(),
                lambda s: setattr(s.noise, 'mode', 'off'), lambda s: setattr(s, 'devices', object()),
                lambda s: setattr(s, 'room', object()), lambda s: setattr(s, 'phase', 'waiting')):
            api, session, gate, entered = self.fixture()
            task = asyncio.create_task(session.filter_microphone(FRAME, session.devices))
            await entered.wait(); mutate(session); gate.set()
            self.assertIsNone(await task)

    async def test_actual_send_mute_while_processing_never_encodes_old_frame(self):
        api, session, gate, entered = self.fixture()
        draining = asyncio.Event()
        async def blocked_drain():
            draining.set()
            await asyncio.Event().wait()
        writer = SimpleNamespace(write=Mock(), drain=AsyncMock(side_effect=blocked_drain))
        codec = SimpleNamespace(encode=Mock(return_value=b'encoded'))
        task = asyncio.create_task(session.send(writer, codec))
        await entered.wait(); session.mute(True); gate.set()
        # Cancel a genuinely pending write, not wait_for's already-completed
        # drain race (CPython3.10 bpo-42130). The muted path is now observed.
        await asyncio.wait_for(draining.wait(), .25)
        task.cancel(); await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), .25)
        codec.encode.assert_not_called()
        self.assertTrue(all(call.args[0] == b'\0\0' for call in writer.write.call_args_list))

    async def test_actual_room_broadcast_revokes_changed_member_before_queue(self):
        api, session, gate, entered = self.fixture()
        room = api['Room'](session, ([({'selfName':'synthetic'},)], b''))
        session.room = room
        queue = asyncio.Queue(maxsize=28)
        room.members['one'] = ('synthetic', SimpleNamespace(distant_video=False), queue)
        room.ready.set()
        task = asyncio.create_task(room.broadcast())
        await entered.wait()
        room.members['one'] = ('synthetic', SimpleNamespace(distant_video=False), asyncio.Queue(maxsize=28))
        gate.set(); await asyncio.sleep(0)
        task.cancel(); await asyncio.gather(task, return_exceptions=True)
        self.assertTrue(queue.empty())

    async def test_each_call_reaps_before_new_factory_instance(self):
        api = classes(); workers = []
        def factory():
            if workers: workers[-1].close.assert_awaited_once()
            worker = SimpleNamespace(preload=AsyncMock(), close=AsyncMock(), reset=Mock())
            workers.append(worker); return worker
        session = api['Session'](noise_worker_factory=factory)
        await session.run(); await session.run()
        self.assertEqual(len(workers), 2)
        for worker in workers:
            worker.preload.assert_awaited_once(); worker.close.assert_awaited_once()

    async def test_new_device_or_member_resets_delayed_history_even_at_same_mode(self):
        api, session, gate, entered = self.fixture()
        gate.set()
        room = SimpleNamespace(members={'one':('one',object(),object())})
        session.room = room
        await session.filter_microphone(FRAME, session.devices, room)
        await session.filter_microphone(FRAME, session.devices, room)
        self.assertEqual(session.noise_worker.reset.call_count, 1)
        room.members['one'] = tuple(list(room.members['one']))
        await session.filter_microphone(FRAME, session.devices, room)
        self.assertEqual(session.noise_worker.reset.call_count, 2)
        session.devices = SimpleNamespace(read=AsyncMock(), mute=Mock())
        await session.filter_microphone(FRAME, session.devices, room)
        self.assertEqual(session.noise_worker.reset.call_count, 3)

    async def test_actual_default_send_matches_original_off_and_music_bytes(self):
        old = BASELINE
        for mode in ('off', 'music'):
            observed = []
            for path in (old, LINUX/'voice_transport.py'):
                session = classes(path)['Session'](); session.noise.configure(mode)
                done = asyncio.Event(); reads = 0
                async def read():
                    nonlocal reads
                    reads += 1
                    if reads == 1: return FRAME
                    await asyncio.Event().wait()
                writer = SimpleNamespace(write=Mock(), drain=AsyncMock(side_effect=done.set))
                codec = SimpleNamespace(encode=Mock(side_effect=lambda pcm: pcm))
                session.devices = SimpleNamespace(read=read)
                task = asyncio.create_task(session.send(writer, codec))
                await asyncio.wait_for(done.wait(), .25)
                task.cancel(); await asyncio.gather(task, return_exceptions=True)
                observed.append((codec.encode.call_args_list, writer.write.call_args_list))
            self.assertEqual(observed[0], observed[1])
            self.assertEqual(observed[1][1][0].args[0], struct.pack('!H', 1920)+FRAME)

    async def test_room_fanout_uses_one_local_worker_record_for_all_peers(self):
        api, session, gate, entered = self.fixture()
        api['Opus'] = lambda **kwargs: SimpleNamespace(encode=lambda pcm:pcm, close=lambda:None)
        room = api['Room'](session, ([({'selfName':'synthetic'},)], b'')); session.room = room
        queues = [asyncio.Queue(maxsize=28) for _ in range(3)]
        for i, queue in enumerate(queues):
            room.members[str(i)] = ('synthetic', SimpleNamespace(distant_video=bool(i)), queue)
        room.ready.set(); gate.set()
        task = asyncio.create_task(room.broadcast())
        packets = await asyncio.wait_for(asyncio.gather(*(q.get() for q in queues)), .25)
        task.cancel(); await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(packets, [struct.pack('!H', 1920)+FRAME]*3)
        self.assertEqual(session.noise_worker.process.await_count, 1)


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        # Pure protocol test must not alter the test runner's Linux PDEATHSIG.
        context = patch.dict(API['serve'].__globals__, parent_lifetime=lambda _: None)
        context.start(); self.addCleanup(context.stop)

    def test_child_fixed_records_reset_and_eof_close(self):
        class Backend:
            delay_samples = 0
            def __init__(self): self.resets = 0; self.closed = False
            def reset(self): self.resets += 1
            def process(self, pcm): return [x/32768 for x in struct.unpack('<960h', pcm)]
            def close(self): self.closed = True
        backend = Backend(); outgoing = io.BytesIO()
        incoming = io.BytesIO(b''.join(HEADER.pack(b'ANI1', g, i+1, 960)+FRAME for i,g in enumerate((1,1,2))))
        API['serve'](lambda: backend, os.getppid(), incoming, outgoing)
        self.assertEqual(backend.resets, 2); self.assertTrue(backend.closed)
        raw = outgoing.getvalue(); self.assertEqual(len(raw), READY.size+3*(HEADER.size+3840))

    def test_child_nonfinite_output_fails_without_emitting_audio(self):
        backend = SimpleNamespace(delay_samples=0, reset=Mock(), close=Mock(), process=lambda pcm:[math.nan]*960)
        outgoing = io.BytesIO()
        with self.assertRaises(ValueError):
            API['serve'](lambda: backend, os.getppid(), io.BytesIO(HEADER.pack(b'ANI1',1,1,960)+FRAME), outgoing)
        self.assertEqual(len(outgoing.getvalue()), READY.size)
        backend.close.assert_called_once()


def preserved(tree):
    allowed = {'MicrophoneFilter': {'__init__', 'reset'}, 'Room': {'broadcast'},
        'Session': {'__init__', 'same_noise_scope', 'filter_microphone', 'run', 'send', 'leave'}}
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name in allowed:
            node.body = [n for n in node.body if not (isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                and n.name in allowed[node.name])]
    return ast.dump(tree, include_attributes=False)


class SourceScope(unittest.TestCase):
    def test_all_other_native_audio_codec_pacing_and_receive_code_remains_exact(self):
        root = Path(__file__).resolve().parents[2]
        baseline = BASELINE.read_bytes()
        self.assertEqual(hashlib.sha256(baseline).hexdigest(),
            '5f53d2df37ad9a1dd3462f227c623a0a23965aa50c6c4468aaa9590e08b8eb37')
        actual = (LINUX/'voice_transport.py').read_bytes()
        self.assertEqual(preserved(ast.parse(actual)), preserved(ast.parse(baseline)))
        for old,new in ((b'timeout=.025',b'timeout=.05'), (b'asyncio.Queue(maxsize=42)',b'asyncio.Queue(maxsize=43)')):
            self.assertIn(old, actual)
            self.assertNotEqual(preserved(ast.parse(actual.replace(old,new))), preserved(ast.parse(baseline)))


if __name__ == '__main__': unittest.main()
