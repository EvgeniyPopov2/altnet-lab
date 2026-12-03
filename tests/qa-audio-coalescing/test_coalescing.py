"""Exercise the actual candidate method, including cancellation ownership."""
import ast
import asyncio
import hashlib
from pathlib import Path
from types import SimpleNamespace
import unittest

HERE = Path(__file__).resolve().parent
BASE_SHA = '65fbbf004f35e44127647c77e4453056b957a0e37721c2976f0576891828f1f8'


def method(path, *, clock, waits=None):
    tree = ast.parse(path.read_bytes())
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'Room')
    node = next(n for n in cls.body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'transmit')
    entered = asyncio.Event()
    pending = []

    async def wait(tasks, *, timeout):
        if waits is not None:
            waits.append(timeout)
        pending.extend(tasks)
        entered.set()
        return await asyncio.wait(tasks, timeout=timeout)

    proxy = SimpleNamespace(create_task=asyncio.create_task, wait=wait,
                            gather=asyncio.gather, wait_for=asyncio.wait_for)
    scope = {'asyncio': proxy, 'time': SimpleNamespace(monotonic=clock), '_AUDIO_TRACE': None}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), 'exec'), scope)
    return scope['transmit'], entered, pending


def frame(n):
    return b'\x00\x01' + bytes([n])


class Writer:
    def __init__(self):
        self.writes = []
        self.arrivals = asyncio.Queue()

    def write(self, data):
        self.writes.append(data)
        self.arrivals.put_nowait(data)

    async def drain(self):
        return None


class Coalescing(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.now = 10.
        self.waits = []
        self.method, self.entered, self.pending = method(
            HERE / 'voice_transport.candidate.py', clock=lambda: self.now, waits=self.waits)
        self.queue = asyncio.Queue(maxsize=28)
        self.writer = Writer()
        self.meter = SimpleNamespace(distant_video={'camera'})
        self.task = asyncio.create_task(self.method(None, self.writer, self.queue, self.meter))

    async def asyncTearDown(self):
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
        self.assertTrue(all(t.done() for t in self.pending), 'orphan queue.get')

    async def written(self):
        return await asyncio.wait_for(self.writer.arrivals.get(), .5)

    async def first(self):
        self.queue.put_nowait(frame(1))
        self.assertEqual(await self.written(), frame(1))
        self.assertEqual(self.waits, [])

    async def holding(self):
        await self.first()
        self.now += .02
        self.queue.put_nowait(frame(2))
        await asyncio.wait_for(self.entered.wait(), .5)
        self.assertEqual(self.writer.writes, [frame(1)])
        self.assertEqual(self.waits, [.025])

    async def test_first_frame_does_not_wait_for_future(self):
        await self.first()

    async def test_second_and_third_share_one_write_in_order(self):
        await self.holding()
        self.now += .02
        self.queue.put_nowait(frame(3))
        self.assertEqual(await self.written(), frame(2) + frame(3))
        self.assertTrue(self.queue.empty())

    async def test_deadline_is_one_fixed_25ms_not_repeated_batch_wait(self):
        await self.holding()
        self.assertEqual(await self.written(), frame(2))
        self.assertEqual(self.waits, [.025])
        self.assertTrue(self.pending[0].cancelled())
        self.queue.put_nowait(frame(3))
        self.assertEqual(await self.written(), frame(3))

    async def test_voice_only_never_waits(self):
        self.meter.distant_video.clear()
        await self.first()
        self.now += .02
        self.queue.put_nowait(frame(2))
        self.assertEqual(await self.written(), frame(2))
        self.assertEqual(self.waits, [])

    async def test_idle_resume_is_immediate(self):
        await self.first()
        self.now += .12
        self.queue.put_nowait(frame(2))
        self.assertEqual(await self.written(), frame(2))
        self.assertEqual(self.waits, [])

    async def test_mute_and_resumed_speech_are_immediate(self):
        await self.first()
        self.queue.put_nowait(b'\x00\x00')
        self.assertEqual(await self.written(), b'\x00\x00')
        self.queue.put_nowait(frame(2))
        self.assertEqual(await self.written(), frame(2))
        self.assertEqual(self.waits, [])

    async def test_mute_during_wait_flushes_live_preceding_record_without_extra_wait(self):
        await self.holding()
        self.queue.put_nowait(b'\x00\x00')
        self.assertEqual(await self.written(), frame(2) + b'\x00\x00')
        self.queue.put_nowait(frame(3))
        self.assertEqual(await self.written(), frame(3))
        self.assertEqual(len(self.waits), 1)

    async def test_backlog_keeps_original_max_five_and_all_bytes(self):
        for n in range(1, 13):
            self.queue.put_nowait(frame(n))
        received = [await self.written() for _ in range(3)]
        self.assertEqual([len(x) // 3 for x in received], [5, 5, 2])
        self.assertEqual(b''.join(received), b''.join(frame(n) for n in range(1, 13)))
        self.assertEqual(self.waits, [])

    async def test_cancel_pending_wait_never_writes_held_or_consumes_future(self):
        await self.holding()
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
        self.assertEqual(self.writer.writes, [frame(1)])
        self.assertTrue(all(t.done() for t in self.pending))
        self.queue.put_nowait(frame(3))
        await asyncio.sleep(0)
        self.assertEqual(self.queue.get_nowait(), frame(3))

    async def test_cancel_after_second_is_ready_still_does_not_write(self):
        await self.holding()
        self.queue.put_nowait(frame(3))
        await self.pending[0]  # Ready result, outer coroutine has not resumed yet.
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
        self.assertEqual(self.writer.writes, [frame(1)])

    def test_only_transmit_changes_and_source_is_pinned(self):
        baseline = (HERE / 'voice_transport.baseline.py').read_bytes()
        self.assertEqual(hashlib.sha256(baseline).hexdigest(), BASE_SHA)
        trees = [ast.parse(baseline), ast.parse((HERE / 'voice_transport.candidate.py').read_bytes())]
        for tree in trees:
            cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'Room')
            cls.body = [n for n in cls.body if getattr(n, 'name', None) != 'transmit']
        self.assertEqual(ast.dump(trees[0]), ast.dump(trees[1]))


if __name__ == '__main__':
    unittest.main()
