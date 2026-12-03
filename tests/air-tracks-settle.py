"""Actual sender with virtual time/ACK delivery; no sockets, codec or VM."""
import asyncio
from contextlib import asynccontextmanager
import heapq
from pathlib import Path
import struct
import sys
from types import ModuleType, SimpleNamespace
import unittest

HERE = Path(__file__).resolve().parents[1]
SUBJECT = None
if '--subject' in sys.argv:
    index = sys.argv.index('--subject')
    SUBJECT = Path(sys.argv[index+1]).resolve()
    del sys.argv[index:index+2]


def load():
    candidate = HERE / 'browser/tor-browser/linux/air_tracks.py'
    source = SUBJECT if SUBJECT is not None else candidate
    module = ModuleType('subject')
    module.__file__ = str(candidate)  # неизменный соседний air_prism.
    exec(compile(source.read_bytes(), str(source), 'exec'), module.__dict__)
    return module


class Route:
    def __init__(self):
        self.tracks = load()
        self.now = 100.
        self.pending = []
        self.serial = 0
        self.waits, self.sent = [], []
        self.closed = False
        self.reader = asyncio.StreamReader()
        self.real_sleep = asyncio.sleep
        self.voice = SimpleNamespace(distant_video=set(), audio_delayed=lambda **_: False)
        self.member = ('b', self.voice, asyncio.Queue())
        self.lobby = SimpleNamespace(room='r', known={'b': ({'id': 'b'}, b'pin')},
            video=SimpleNamespace(connection=lambda _: self.member),
            voice=SimpleNamespace(media_diagnostic=lambda **_: None))
        self.tracks.time = SimpleNamespace(monotonic=lambda: self.now)
        self.tracks.asyncio = SimpleNamespace(**{name: getattr(asyncio, name)
            for name in dir(asyncio) if not name.startswith('__')})
        self.tracks.asyncio.sleep = self.sleep
        self.tracks.asyncio.wait_for = self.wait_for
        self.buffer = bytearray()

        class Writer:
            def write(_, payload):
                if self.closed:
                    raise AssertionError('Write after close')
                self.buffer.extend(payload)
                while len(self.buffer) >= 8:
                    stamp, size = self.tracks.HEADER.unpack_from(self.buffer)
                    if len(self.buffer) < 8+size:
                        break
                    data = bytes(self.buffer[8:8+size])
                    del self.buffer[:8+size]
                    self.sent.append((self.now, stamp, data))
            async def drain(_):
                pass
            def close(_):
                self.closed = True

        async def offer(*_):
            pass
        async def stream(*_):
            return self.reader, Writer()
        self.sender = self.tracks.Tracks(self.lobby, offer)
        self.sender.media_stream = stream
        self.desc = {'v': 3, 'id': 'a'*32, 'source': 'camera', 'format': '720p30', 'codec': 'vp8'}
        self.sender.local, self.sender.room = self.desc, 'r'
        self.queue = self.tracks.Pictures()
        self.sender.targets['b'] = self.queue
        self.stamp = -1

    def timer(self, delay):
        future = asyncio.get_running_loop().create_future()
        self.serial += 1
        heapq.heappush(self.pending, (self.now+delay, self.serial, future))
        return future

    async def sleep(self, delay):
        if delay <= 0:
            return await self.real_sleep(0)
        await self.timer(delay)

    async def wait_for(self, work, timeout):
        name = getattr(work, '__qualname__', type(work).__name__)
        self.waits.append((self.now, name, timeout))
        task, timer = asyncio.ensure_future(work), self.timer(timeout)
        try:
            done, _ = await asyncio.wait((task, timer), return_when=asyncio.FIRST_COMPLETED)
            if task in done:
                return task.result()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            raise asyncio.TimeoutError
        finally:
            timer.cancel()
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def pump(self, cycles=40):
        for _ in range(cycles):
            await self.real_sleep(0)

    async def advance(self, now):
        assert now >= self.now
        self.now = now
        while self.pending and self.pending[0][0] <= now+1e-10:
            _, _, future = heapq.heappop(self.pending)
            if not future.done():
                future.set_result(None)
        await self.pump()

    async def count(self, field, target):
        for _ in range(150):
            await self.pump(10)
            if self.sender.stages[field] >= target:
                return
            if self.task.done():
                self.task.result()
                raise AssertionError('Sender ended before expected event')
            await self.advance(self.now+.001)
        raise AssertionError('Sender did not reach expected event')

    def frame(self, *, key=False, size=100):
        self.stamp += 1
        prefix = (b'\x10\0\0\x9d\x01\x2a'+struct.pack('<HH', 1280, 720)
                  if key else b'\x11\0\0\0')
        data = prefix+bytes(size-len(prefix))
        self.sender.put(self.stamp, data)
        return self.stamp, data

    async def ack(self, count, reserve):
        target = self.sender.stages['acked']+count
        self.reader.feed_data(self.tracks.track_ack(False, reserve)*count)
        await self.count('acked', target)

    async def fill_six_and_wait(self):
        # Шесть уже разрешённых кадров в полёте; седьмой ждёт именно audio settle.
        target = self.sender.stages['acked']+6
        while self.sender.stages['sent'] < target:
            if not self.queue.frames:
                self.frame()
            await self.count('sent', self.sender.stages['sent']+1)
        self.waiting_frame = self.frame()
        await self.pump()
        assert len(self.queue.frames) == 1
        assert self.waits[-1][1] == 'Event.wait'

    async def prepare(self):
        self.frame(key=True)
        self.task = asyncio.create_task(self.sender.send({'id': 'b'}, self.member, self.desc, self.queue))
        self.sender.jobs.add(self.task)
        await self.pump()
        await self.advance(self.now+.8)
        self.reader.feed_data(b'A')
        await self.count('sent', 1)
        await self.advance(self.now+.8)
        await self.ack(1, 40)
        for target in (2, 3):
            self.frame()
            await self.count('sent', target)
        self.frame()
        await self.pump()
        assert self.queue.waiting_for_credit
        await self.advance(self.now+.8)
        self.recovered_at = self.now
        await self.ack(1, 600)
        await self.fill_six_and_wait()
        # RTT800мс: следующие два полных окна ACK не продлевают settle_until.
        for offset in (.8, 1.6):
            await self.advance(self.recovered_at+offset)
            await self.ack(6, 600)
            await self.fill_six_and_wait()
        self.before = len(self.sent)
        self.acked = self.sender.stages['acked']
        self.expires = self.recovered_at+2

    async def close(self):
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
        await self.pump()


class SettleExpiry(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def route(self):
        route = Route()
        try:
            await route.prepare()
            yield route
        finally:
            if hasattr(route, 'task'):
                await route.close()

    async def test_camera_sends_at_existing_settle_deadline_without_another_ack(self):
        async with self.route() as r:
            await r.advance(r.expires-.01)
            self.assertEqual(len(r.sent), r.before)
            await r.advance(r.expires+.01)
            self.assertEqual(len(r.sent), r.before+1, 'Camera held ready frame past its settled audio window')
            self.assertEqual(r.sender.stages['acked'], r.acked)
            self.assertEqual(r.sent[-1][1:], r.waiting_frame)
            self.assertLessEqual(len(r.sent)-r.acked, 36)
            self.assertLess(sum(len(item[2]) for item in r.sent[r.acked:]), 16000)
            self.assertLessEqual(sum(name == 'Event.wait' for _, name, _ in r.waits), 10)

    async def test_new_low_reserve_before_expiry_prevents_timer_admission(self):
        async with self.route() as r:
            await r.advance(r.expires-.2)
            await r.ack(1, 40)
            await r.advance(r.expires+.2)
            self.assertEqual(len(r.sent), r.before)
            # После настоящего освобождения двухкадрового окна поток жив.
            await r.ack(4, 40)
            await r.count('sent', r.before+1)

    async def test_delayed_timer_does_not_use_expired_remote_reserve(self):
        async with self.route() as r:
            await r.advance(r.recovered_at+4.7)  # последний ACK был +1.6; until=+4.6.
            self.assertEqual(len(r.sent), r.before)
            self.assertEqual(r.waits[-1][1], 'Event.wait')
            await r.ack(1, 600)
            await r.count('sent', r.before+1)

    async def test_new_track_does_not_inherit_timer_permission(self):
        async with self.route() as r:
            r.sender.local = {**r.desc, 'id': 'b'*32}
            await r.advance(r.expires+.02)
            self.assertEqual(len(r.sent), r.before)

    async def test_stop_cancels_wait_without_any_late_write(self):
        async with self.route() as r:
            r.sender.stop()
            await r.pump()
            await r.advance(r.expires+.02)
            self.assertEqual(len(r.sent), r.before)
            self.assertTrue(r.task.done())
            self.assertTrue(r.closed)

    async def test_timer_rechecks_changed_queue_and_preserves_byte_budget(self):
        async with self.route() as r:
            r.queue.clear()
            key = r.frame(key=True, size=30000)
            await r.advance(r.expires+.01)
            self.assertEqual(len(r.sent), r.before)
            await r.ack(6, 600)
            await r.count('sent', r.before+1)
            self.assertEqual(r.sent[-1][1:], key)


if __name__ == '__main__':
    unittest.main()
