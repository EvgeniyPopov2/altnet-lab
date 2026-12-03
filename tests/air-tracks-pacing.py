"""Проверка фактической отправки при изменении очереди во время паузы."""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
import struct
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "browser/tor-browser/linux"))
import air_tracks as tracks


class SenderPacing(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def sending(self, screen=False):
        clock = SimpleNamespace(now=100.)
        pause, resume = asyncio.Event(), asyncio.Event()
        real_sleep = asyncio.sleep
        replies = asyncio.StreamReader()
        writes = []
        sleep_calls = []
        route = ("b", SimpleNamespace(distant_video=set(), audio_delayed=lambda **_: False), asyncio.Queue())
        lobby = SimpleNamespace(room="r", known={"b": ({"id": "b"}, b"pin")},
                                video=SimpleNamespace(connection=lambda who: route),
                                voice=SimpleNamespace(media_diagnostic=lambda **_: None))

        class Writer:
            def write(self, data):
                writes.append(data)

            async def drain(self):
                pass

            def close(self):
                pass

        async def offer(*_):
            pass

        async def stream(*_):
            return replies, Writer()

        async def sleep(delay):
            # Пауза воспроизводится в настоящем publish, без подмены его тела.
            self.assertGreater(delay, 0.)
            self.assertLessEqual(delay, .17)
            if not sleep_calls:
                self.assertGreater(delay, .04)
            sleep_calls.append(delay)
            pause.set()
            await resume.wait()
            clock.now += delay
            await real_sleep(0)

        sender = tracks.Tracks(lobby, offer)
        desc = {"v": 3, "id": "a" * 32, "source": "screen" if screen else "camera",
                "format": "720p30", "codec": "vp8"}
        sender.local, sender.room = desc, "r"
        queue = tracks.Pictures(screen=screen)
        sender.targets["b"] = queue
        sender.media_stream = stream

        async def count(field, value):
            async def wait():
                while sender.stages[field] < value:
                    if job.done():
                        job.result()
                        self.fail("Отправитель завершился до ожидаемого события")
                    await real_sleep(0)
            await asyncio.wait_for(wait(), 1)

        key = b"\x10\x00\x00\x9d\x01\x2a" + struct.pack("<HH", 1280, 720)
        delta = b"\x11\x00\x00\x00"
        queue.put(0, key, True)
        with patch.object(tracks, "time", SimpleNamespace(monotonic=lambda: clock.now)), \
             patch.object(tracks.asyncio, "sleep", sleep):
            job = asyncio.create_task(sender.send({"id": "b"}, route, desc, queue, playout_events=screen))
            try:
                replies.feed_data(b"A")
                await count("sent", 1)
                clock.now += .5
                replies.feed_data(tracks.track_ack(False, 600))
                await count("acked", 1)
                # Уже отправленные дельты заполняют окно, но не байтовый бюджет.
                for stamp in range(1, 21):
                    clock.now += .01
                    queue.put(stamp, delta, False)
                    await count("sent", stamp + 1)
                queue.put(120, delta, False)
                await asyncio.wait_for(pause.wait(), 1)
                self.assertEqual(sender.stages["sent"], 21)
                yield SimpleNamespace(sender=sender, queue=queue, replies=replies,
                                      resume=resume, count=count, real_sleep=real_sleep,
                                      writes=writes, key=key, delta=delta, sleeps=sleep_calls)
            finally:
                job.cancel()
                await asyncio.gather(job, return_exceptions=True)

    async def test_low_voice_credit_during_pacing_is_obeyed(self):
        for screen in (False, True):
            with self.subTest(screen=screen):
                async with self.sending(screen) as s:
                    s.replies.feed_data(tracks.track_ack(False, 40))
                    await s.count("acked", 2)
                    s.resume.set()
                    await s.real_sleep(.02)
                    self.assertEqual(s.sender.stages["sent"], 21,
                                     "Кадр обошёл актуальный голосовой лимит после паузы")
                    self.assertTrue(s.queue.waiting_for_credit)
                    # Отдаём реальный credit: остаётся один кадр из окна в два.
                    s.replies.feed_data(tracks.track_ack(False, 40) * 18)
                    await s.count("sent", 22)
                    self.assertEqual(len(s.sleeps), 1)
                    stamp, size = tracks.HEADER.unpack_from(s.writes[-1])
                    self.assertEqual((stamp, size, s.writes[-1][tracks.HEADER.size:]),
                                     (120, len(s.delta), s.delta))

    async def test_replaced_chain_does_not_send_the_removed_delta(self):
        for screen in (False, True):
            with self.subTest(screen=screen):
                async with self.sending(screen) as s:
                    s.queue.clear()
                    s.queue.put(200, s.key, True)
                    s.queue.put(201, s.delta, False)
                    s.resume.set()
                    await s.count("sent", 23)
                    packets = [tracks.HEADER.unpack_from(p)[0] for p in s.writes]
                    self.assertEqual(packets[-2:], [200, 201],
                                     "Удалённая дельта ушла перед новой опорой")
                    self.assertNotIn(120, packets)
                    self.assertEqual(s.writes[-2][tracks.HEADER.size:], s.key)

    async def test_empty_queue_after_pause_waits_without_spinning(self):
        for screen in (False, True):
            with self.subTest(screen=screen):
                async with self.sending(screen) as s:
                    s.queue.clear()
                    s.resume.set()
                    await s.real_sleep(.02)
                    self.assertEqual(s.sender.stages["sent"], 21,
                                     "Очищенная очередь продолжила передачу")
                    self.assertEqual(len(s.sleeps), 1)
                    self.assertFalse(s.queue.ready.is_set())
                    s.queue.put(200, s.key, True)
                    await s.count("sent", 22)
                    self.assertEqual(tracks.HEADER.unpack_from(s.writes[-1])[0], 200)


if __name__ == "__main__":
    unittest.main()
