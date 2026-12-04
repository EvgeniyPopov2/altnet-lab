#!/usr/bin/env python3
"""Linux regression test. Two isolated processes use real TLS, Opus and synthetic PCM pipes."""
import array
import asyncio
from collections import deque
from contextlib import ExitStack
import json
import math
import os
from pathlib import Path
import select
import signal
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "browser/tor-browser/linux"))
import voice_transport as voice
import runpy

# Отдельный чистый набор также входит в полный Linux-прогон этого файла.
HistoryReserveTests = runpy.run_path(str(Path(__file__).with_name('air-reserve-history.py')))['HistoryReserveTests']
QuietSpeechRecoveryTests = runpy.run_path(str(Path(__file__).with_name('air-pause-recovery.py')))['QuietSpeechRecoveryTests']


def isolated_endpoint(config_file):
    # Only the test harness accepts a local IPv6 loopback and synthetic sound devices.
    config = json.loads(Path(config_file).read_text())
    voice.load_room = lambda: None
    voice.load_route = lambda: config
    voice.pulse_device = lambda kind: "test-output"
    def pipe_device(program, *, recording, sink):
        kind = "microphone" if recording else "speaker"
        args = [sys.executable, "-B", __file__, "--device", kind, config["cert"]]
        return voice.start_audio(args, recording)
    voice.audio_process = pipe_device
    asyncio.run(voice.serve())


def device(kind, cert):
    path = Path(cert).with_suffix("." + kind)
    with path.open("a") as f:
        print(os.getpid(), file=f, flush=True)
    if kind == "microphone":
        # Distinct signals allow each side to check what its speaker actually received.
        frequency = 400 if Path(cert).stem == "alice" else 800
        sample = array.array("h", (int(10000 * math.sin(2 * math.pi * frequency * i / voice.RATE))
                                  for i in range(voice.SAMPLES))).tobytes()
        while True:
            sys.stdout.buffer.write(sample)
            sys.stdout.buffer.flush()
            time.sleep(.020)
    else:
        with path.with_suffix(".decoded").open("wb", buffering=0) as out:
            while frame := sys.stdin.buffer.read(voice.SAMPLES * 2 + 1):
                assert len(frame) == voice.SAMPLES * 2 + 1 and frame[0] <= 3
                out.write(frame[1:])


class Endpoint:
    def __init__(self, config):
        self.config = config
        self.p = subprocess.Popen([sys.executable, "-B", __file__, "--endpoint", str(config)],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.n = 0

    def cmd(self, op, **kwargs):
        self.n += 1
        self.p.stdin.write((json.dumps({"id": self.n, "op": op, **kwargs}) + "\n").encode())
        self.p.stdin.flush()
        if not select.select([self.p.stdout], [], [], 3)[0]:
            raise AssertionError(f"Voice request timed out ({op})")
        line = self.p.stdout.readline()
        if not line:
            raise AssertionError(self.p.stderr.read().decode())
        result = json.loads(line)
        assert result["id"] == self.n and set(result) == {"id", "state"}
        return result["state"]

    def close(self):
        if not self.p.stdin.closed:
            self.p.stdin.close()
        try:
            self.p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.p.kill()
            self.p.wait()
            raise
        finally:
            self.p.stdout.close()
            self.p.stderr.close()


def until(check, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if value := check():
            return value
        time.sleep(.025)
    raise AssertionError("Timed out waiting for " + repr(check))


def not_running(pid):
    proc_stat = Path("/proc") / str(pid) / "stat"
    try:
        return proc_stat.read_text().rsplit(")", 1)[1].strip().split()[0] == "Z"
    except (FileNotFoundError, ProcessLookupError):
        return True


class PlayoutReserveTests(unittest.TestCase):
    def input_wait_trace(self, *, output_block=None, input_block=None, underrun_at=None, seconds=3):
        from air_playout import InputWait, Reserve
        # Производитель, FIFO и доступность выхода имеют независимые часы.
        frames = list(range(seconds * 50))
        pending = deque((input_block[1] if input_block and input_block[0] <= n * 20 < input_block[1]
                         else n * 20, n) for n in frames)
        fifo, consumed, trace = deque(), [], []
        reserve, wait = Reserve(), InputWait()
        underrun_seen, maximum_queue = False, 0
        for tick in range(seconds * 1000 + 1):
            now = tick / 1000
            while pending and pending[0][0] <= tick:
                fifo.append(pending.popleft()[1])
            maximum_queue = max(maximum_queue, len(fifo))
            if output_block and output_block[0] <= tick < output_block[1]:
                wait.output_blocked(now)
                continue
            if not fifo:
                wait.unavailable(now)
                continue
            while fifo:
                elapsed = wait.complete_record(now)
                underrun = underrun_at is not None and tick >= underrun_at and not underrun_seen
                underrun_seen |= underrun
                target = reserve.observe(now, video=True, start=not consumed, underrun=underrun,
                                         input_wait=elapsed)
                trace.append((tick, elapsed, target))
                consumed.append(fifo.popleft())
        self.assertEqual(consumed, frames, "Входные записи нельзя терять или переставлять")
        self.assertLessEqual(maximum_queue, 32)
        return trace

    def test_output_backpressure_is_not_input_starvation(self):
        from air_playout import SHORT
        trace = self.input_wait_trace(output_block=(1000, 1240))
        self.assertEqual(max(target for _, _, target in trace), SHORT)

    def test_output_pause_excluded_but_real_input_wait_kept(self):
        from air_playout import MEDIUM
        trace = self.input_wait_trace(output_block=(1000, 1100), input_block=(1000, 1240))
        _, wait, target = next(row for row in trace if row[0] == 1240)
        self.assertAlmostEqual(wait, .159)
        self.assertEqual(target, MEDIUM)

    def test_input_starvation_and_underrun_still_select_long(self):
        from air_playout import LONG
        for scenario in ({"input_block": (1000, 1240)},
                         {"output_block": (1000, 1240), "underrun_at": 1240}):
            with self.subTest(scenario=scenario):
                trace = self.input_wait_trace(**scenario)
                self.assertEqual(next(row[2] for row in trace if row[0] == 1240), LONG)

    def test_input_wait_recovery_keeps_eight_second_steps(self):
        from air_playout import SHORT, MEDIUM, LONG
        trace = self.input_wait_trace(input_block=(1000, 1240), seconds=20)
        changes = []
        for row in trace:
            if not changes or changes[-1][2] != row[2]:
                changes.append(row)
        self.assertEqual([row[2] for row in changes], [SHORT, LONG, MEDIUM, SHORT])
        self.assertGreaterEqual(changes[2][0] - changes[1][0], 8000)
        self.assertGreaterEqual(changes[3][0] - changes[2][0], 8000)

    def test_partial_record_wait_in_actual_play_loop_without_eagain(self):
        import ctypes as C
        import air_playout as ap
        clock, output, targets = [0.0], [], []
        first, second = b"\x01\x20" * 960, b"\x02\x30" * 960
        chunks = iter((b"\x02" + first, b"\x00", second, b""))
        lib = Mock()
        lib.pa_mainloop_new.return_value = 1
        lib.pa_mainloop_get_api.return_value = SimpleNamespace(contents=Mock(io_new=Mock(return_value=1)))
        lib.pa_context_new.return_value = 1
        lib.pa_context_connect.return_value = 0
        lib.pa_context_get_state.return_value = 4
        lib.pa_stream_new.return_value = 1
        lib.pa_stream_connect_playback.return_value = 0
        lib.pa_stream_get_state.return_value = 2
        lib.pa_stream_get_buffer_attr.return_value = C.pointer(ap.attributes(ap.SHORT))
        lib.pa_stream_get_index.return_value = 0
        lib.pa_stream_writable_size.return_value = ap.FRAME_BYTES

        def write(_stream, data, count, *_args):
            output.append(data[:count])
            if len(output) == 1:
                clock[0] = .02
            return 0

        def iterate(*_args):
            # Первый read сразу дал заголовок; EAGAIN вообще не было.
            # Обычный блокирующий mainloop ждёт оставшиеся PCM 240 мс.
            self.assertEqual(clock[0], .02)
            clock[0] = .26
            return 0

        def resize(_stream, attr, *_args):
            targets.append(C.cast(attr, C.POINTER(ap.BufferAttr)).contents.tlength // 96)
            return 1

        lib.pa_stream_write.side_effect = write
        lib.pa_mainloop_iterate.side_effect = iterate
        lib.pa_stream_set_buffer_attr.side_effect = resize
        with patch.object(ap, "library", return_value=lib), patch.object(ap, "report"), \
             patch.object(ap.time, "monotonic", side_effect=lambda: clock[0]), \
             patch.object(ap.os, "set_blocking"), patch.object(ap.os, "read", side_effect=lambda *_: next(chunks)):
            ap.play("test-output")
        self.assertEqual(output, [first, second])
        self.assertEqual(targets, [ap.LONG], "Ожидание хвоста записи нельзя пропускать без EAGAIN")
        lib.pa_mainloop_iterate.assert_called_once()
        lib.pa_mainloop_free.assert_called_once_with(1)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Проверяется очередь Linux pipe")
    def test_paced_silence_never_spends_the_device_reserve(self):
        from air_playout import PauseRecovery
        quiet = bytes(voice.SAMPLES * 2)
        recovery = PauseRecovery()
        with ExitStack() as stack:
            rd, wr = os.pipe()
            stack.callback(os.close, rd)
            stack.callback(os.close, wr)
            output = []
            for _ in range(500):
                os.write(wr, b"\1" + quiet)
                record = os.read(rd, len(quiet) + 1)
                output.append(recovery.recover(record[1:], rd, lead_ms=140, target_ms=140))
            self.assertEqual(b"".join(output), quiet * 500)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Проверяется очередь Linux pipe")
    def test_recovery_requires_complete_queued_frames_and_preserves_words(self):
        from air_playout import PauseRecovery, queued_frames
        quiet = bytes(voice.SAMPLES * 2)
        record = b"\1" + quiet
        recovery = PauseRecovery()
        with ExitStack() as stack:
            rd, wr = os.pipe()
            stack.callback(os.close, rd)
            stack.callback(os.close, wr)
            os.write(wr, record[:-1])
            self.assertEqual(queued_frames(rd), 0)
            for _ in range(10):
                self.assertEqual(recovery.recover(quiet, rd, lead_ms=160, target_ms=140), quiet)
            os.write(wr, record[-1:])
            self.assertEqual(queued_frames(rd), 1)
            # Тишина уже длится 200 мс. Закрытый прежде бюджет не сбрасывает
            # её счётчик; неполная запись не должна считаться будущим кадром.
            self.assertEqual(len(recovery.recover(quiet, rd, lead_ms=160, target_ms=140)), len(quiet) - 480)
            word = array.array("h", [0] * 480 + [14000] + [10] * 479).tobytes()
            self.assertEqual(recovery.recover(word, rd, lead_ms=700, target_ms=140), word)
            self.assertEqual(os.read(rd, len(record)), record)
            self.assertEqual(recovery.recover(quiet, rd, lead_ms=700, target_ms=140), quiet)

    def test_unavailable_queue_measurement_preserves_audio(self):
        from air_playout import PauseRecovery, queued_frames
        quiet = bytes(voice.SAMPLES * 2)
        self.assertEqual(queued_frames(-1), 0)
        recovery = PauseRecovery()
        for _ in range(10):
            self.assertEqual(recovery.recover(quiet, -1, lead_ms=700, target_ms=140), quiet)

    def test_unknown_or_invalid_device_budget_preserves_audio(self):
        from air_playout import PauseRecovery
        quiet = bytes(voice.SAMPLES * 2)
        for lead, target in ((None, 140), (700, None), (-1, 140), (700, -1),
                             (math.nan, 140), (math.inf, 140), (700, math.nan), (700, math.inf)):
            with self.subTest(lead=lead, target=target), patch("air_playout.queued_frames", return_value=3):
                recovery = PauseRecovery()
                output = [recovery.recover(quiet, -1, lead_ms=lead, target_ms=target) for _ in range(10)]
                self.assertEqual(b"".join(output), quiet * 10)

    def test_regular_20_40_100ms_bursts_never_consume_the_playing_reserve(self):
        from air_playout import PauseRecovery
        quiet = bytes(voice.SAMPLES * 2)
        word = array.array("h", [0] * 480 + [14000] + [10] * 479).tobytes()
        # Отдельная модель устройства: реальные 48 кГц / s16 / mono,
        # часы проигрывания двигаются на полный интервал между пачками,
        # а очередь содержит только ещё не обработанные записи этой пачки.
        # Сокращение любой тихой паузы здесь уменьшило бы начальный запас.
        for batch_size in (1, 2, 5):
            with self.subTest(batch_ms=batch_size * 20):
                recovery, lead_ms, output = PauseRecovery(), 140., []
                incoming = ([quiet] * 49 + [word]) * 10
                for start in range(0, len(incoming), batch_size):
                    batch = incoming[start:start + batch_size]
                    lead_ms -= len(batch) * 20
                    self.assertGreaterEqual(lead_ms, 0)
                    for index, frame in enumerate(batch):
                        queued = len(batch) - index - 1
                        with patch("air_playout.queued_frames", return_value=queued):
                            played = recovery.recover(frame, -1, lead_ms=lead_ms, target_ms=140)
                        output.append(played)
                        lead_ms += len(played) / 96
                    self.assertEqual(lead_ms, 140)
                self.assertEqual(b"".join(output), b"".join(incoming))

    @unittest.skipUnless(sys.platform.startswith("linux"), "Проверяется ёмкость Linux pipe")
    def test_small_pipe_releases_a_real_backlog_and_preserves_final_speech(self):
        import fcntl
        from air_playout import PauseRecovery, queued_frames
        quiet = bytes(voice.SAMPLES * 2)
        word = array.array("h", [0] * 480 + [14000] + [10] * 479).tobytes()
        incoming = [quiet] * 50 + [word]
        recovery = PauseRecovery()
        with ExitStack() as stack:
            rd, wr = os.pipe()
            stack.callback(os.close, rd)
            stack.callback(os.close, wr)
            fcntl.fcntl(wr, fcntl.F_SETPIPE_SZ, 8192)
            capacity = fcntl.fcntl(rd, fcntl.F_GETPIPE_SZ)
            if capacity != 8192:
                self.skipTest(f"Ядро округлило pipe до {capacity} байт")
            self.assertEqual(capacity, 8192)
            os.set_blocking(wr, False)
            os.set_blocking(rd, False)
            sent, output, future_frames = 0, [], []
            # Писатель всегда имеет готовую очередь. Каждое чтение забирает
            # одну запись; затем писатель пополняет только реальную ёмкость
            # pipe. EAGAIN сохраняем: свободные хвосты страниц не считаем
            # местом для очередной атомарной записи размером 1921 байт.
            while len(output) < len(incoming):
                while sent < len(incoming):
                    packet = b"\1" + incoming[sent]
                    try:
                        size = os.write(wr, packet)
                    except BlockingIOError:
                        break
                    self.assertEqual(size, len(packet))
                    sent += 1
                packet = os.read(rd, len(quiet) + 1)
                self.assertEqual(len(packet), len(quiet) + 1)
                future_frames.append(queued_frames(rd))
                output.append(recovery.recover(packet[1:], rd, lead_ms=140, target_ms=140))
            self.assertEqual(sent, len(incoming))
            self.assertEqual(output[-1], word)
            self.assertEqual(queued_frames(rd), 0)
            self.assertTrue(all(len(quiet) - 480 <= len(frame) <= len(quiet) for frame in output[:-1]))
            self.assertTrue(all(set(frame) <= {0} for frame in output[:-1]))
            self.assertLess(sum(map(len, output)), sum(map(len, incoming)),
                            f"Настоящая очередь не сокращается; ёмкость={capacity}, будущие кадры={future_frames}")

    def test_catchup_preserves_words_and_requires_a_sustained_pause(self):
        from air_playout import PauseRecovery
        recovery = PauseRecovery()
        quiet = bytes(voice.SAMPLES * 2)
        for _ in range(4):
            self.assertEqual(recovery.shorten(quiet), quiet)
        self.assertEqual(len(recovery.shorten(quiet)), len(quiet) - 480)
        word = array.array("h", [0] * 480 + [14000] + [10] * 479).tobytes()
        self.assertEqual(recovery.shorten(word), word)
        self.assertEqual(recovery.shorten(quiet), quiet)

    def test_device_reserve_releases_in_stages_and_resets_on_new_speech(self):
        from air_playout import Reserve, SHORT, MEDIUM, LONG
        reserve = Reserve()
        def tick(t, video=True, start=False, underrun=False):
            return reserve.observe(t, video=video, start=start, underrun=underrun)
        self.assertEqual(tick(0, start=True), SHORT)
        self.assertEqual(tick(.12), MEDIUM)
        self.assertEqual(tick(.32), LONG)
        self.assertEqual(tick(.33, underrun=True), LONG)
        for i in range(1, 405):
            tick(.33 + i * .02)
        self.assertEqual(reserve.target, MEDIUM)
        self.assertEqual(tick(8.60), MEDIUM)
        for i in range(1, 410):
            tick(8.60 + i * .02)
        self.assertEqual(reserve.target, SHORT)
        self.assertEqual(tick(17.5, underrun=True), LONG)
        self.assertEqual(tick(20, start=True), SHORT)
        self.assertEqual(tick(20.3), LONG)
        self.assertEqual(tick(22, video=False), LONG)
        self.assertEqual(tick(22.02, video=False, start=True), SHORT)
        self.assertFalse(reserve.recovering)

    def test_video_toggle_does_not_hide_device_underrun(self):
        from air_playout import Reserve, SHORT, LONG
        for video in (False, True):
            with self.subTest(initial_video=video):
                reserve = Reserve()
                self.assertEqual(reserve.observe(0, video=video, start=True, underrun=False), SHORT)
                self.assertEqual(reserve.observe(.02, video=not video, start=False, underrun=True), LONG)
                self.assertEqual(reserve.observe(.04, video=video, start=False, underrun=False), LONG)

    def test_video_toggles_preserve_audio_reserve_and_recovery(self):
        from air_playout import Reserve, SHORT, MEDIUM, LONG
        reserve = Reserve()
        reserve.observe(0, video=False, start=True, underrun=False)
        self.assertEqual(reserve.observe(.2, video=False, start=False, underrun=True), LONG)
        # Восемь секунд непрерывной речи: камера включается и выключается,
        # но выход звука остаётся тем же и запас снижается в обычный срок.
        for i in range(1, 406):
            now = .2 + i * .02
            reserve.observe(now, video=bool((i // 100) % 2), start=False, underrun=False)
        self.assertEqual(reserve.target, MEDIUM)
        self.assertTrue(reserve.recovering)
        self.assertEqual(reserve.observe(now + .02, video=True, start=False, underrun=False), MEDIUM)
        self.assertTrue(reserve.recovering)
        self.assertEqual(reserve.observe(now + .04, video=True, start=True, underrun=False), SHORT)
        self.assertFalse(reserve.recovering)

    def test_speaking_ring_follows_buffered_speech_and_mute(self):
        meter = voice.Meter()
        speech = array.array("h", [8000] * voice.SAMPLES).tobytes()
        with patch.object(voice.time, "monotonic", return_value=10.) as clock:
            meter.feed(speech, 10.30)
            meter.mute_at(10.32)
            self.assertEqual(meter.snapshot(), (0., False))
            clock.return_value = 10.31
            self.assertTrue(meter.snapshot()[1])
            clock.return_value = 10.33
            self.assertEqual(meter.snapshot(), (0., False))
            self.assertFalse(meter.pending_levels)

    def test_gap_between_video_reports_survives_refill_but_not_mute(self):
        reserve = voice.PlayoutReserve()
        reserve.queued(b"a")
        reserve.taking(b"a")
        reserve.submitted(1.)
        reserve.arriving(1.04)
        self.assertEqual(reserve.gap_until, 0.)
        reserve.arriving(1.20)
        for _ in range(12):
            reserve.queued(b"b")
        self.assertEqual(reserve.milliseconds(1.3),240)
        self.assertEqual(reserve.feedback_ms(1.3),0)
        self.assertEqual(reserve.feedback_ms(3.21),240)
        for _ in range(12):
            reserve.taking(b"b")
        reserve.queued(b"")
        reserve.taking(b"")
        self.assertIsNone(reserve.feedback_ms(3.3))
        self.assertEqual(reserve.gap_until,0.)

    def test_full_decoder_queue_does_not_hide_delayed_audio_output(self):
        reserve = voice.PlayoutReserve()
        for _ in range(20):
            reserve.queued(b"frame")
        reserve.taking(b"frame")
        reserve.submitted(1.)
        reserve.taking(b"frame")
        reserve.submitted(1.25)
        self.assertGreater(reserve.milliseconds(1.25), 300)
        self.assertEqual(reserve.feedback_ms(1.25), 0)
        self.assertGreater(reserve.feedback_ms(3.26), 300)

    def test_burst_writes_do_not_inflate_device_tail(self):
        reserve = voice.PlayoutReserve()
        for _ in range(20):
            reserve.queued(b"frame")
            reserve.taking(b"frame")
            reserve.submitted(1.0)
        self.assertEqual(reserve.milliseconds(1.0), 120)
        self.assertEqual(reserve.milliseconds(1.2), 0)
        for frame in (b"", b"", b"next"):
            reserve.queued(frame)
        for _ in range(2):
            reserve.taking(b"")
            self.assertIsNone(reserve.milliseconds(1.2))
        reserve.taking(b"next")
        reserve.submitted(1.2)
        self.assertEqual(reserve.milliseconds(1.2), 20)

    def test_decoded_frames_mute_boundary_and_output_clock(self):
        r=voice.PlayoutReserve()
        for pcm in (b"a",b"b",b"",b"c",b"d"):r.queued(pcm)
        self.assertIsNone(r.milliseconds(1))
        r.taking(b"a");r.submitted(1)
        self.assertEqual(r.milliseconds(1),40)
        self.assertEqual(r.milliseconds(2),20)
        r.taking(b"b");r.submitted(2)
        r.taking(b"")
        self.assertIsNone(r.milliseconds(2))
        r.taking(b"c");r.submitted(3)
        self.assertEqual(r.milliseconds(3),40)
        r.taking(b"d");r.submitted(3.01)
        self.assertEqual(r.milliseconds(4),0)


class PlaybackBudgetTests(unittest.TestCase):
    @staticmethod
    def library(*, latency=230000, negative=0, status=0, tlength=62400,
                configured=50000, sink=17000, playing=1, write_corrupt=0,
                read_corrupt=0, missing_attr=False, missing_timing=False):
        import ctypes as C
        from air_playout import BufferAttr, TimingInfo
        attr = BufferAttr(0xFFFFFFFF, tlength, 0xFFFFFFFF, 1920, 0xFFFFFFFF)
        timing = TimingInfo()
        timing.playing, timing.write_index_corrupt, timing.read_index_corrupt = playing, write_corrupt, read_corrupt
        timing.sink_usec, timing.configured_sink_usec = sink, configured
        def get_latency(_stream, value, is_negative):
            C.cast(value, C.POINTER(C.c_uint64)).contents.value = latency
            C.cast(is_negative, C.POINTER(C.c_int)).contents.value = negative
            return status
        return SimpleNamespace(pa_stream_get_latency=get_latency,
                               pa_stream_get_buffer_attr=lambda _stream: None if missing_attr else C.pointer(attr),
                               pa_stream_get_timing_info=lambda _stream: None if missing_timing else C.pointer(timing))

    def test_device_floor_includes_configured_hardware_latency(self):
        from air_playout import playback_budget
        lib = self.library()
        # Сервер хранит 650 мс, устройство требует 50 мс. Текущие 17 мс
        # заполнения sink не заменяют его согласованный минимум.
        self.assertEqual(playback_budget(lib, None, 420), (230, 700))
        self.assertEqual(playback_budget(lib, None, 900), (230, 900))
        self.assertEqual(playback_budget(self.library(tlength=8640, latency=0), None, 140), (0, 140))

    def test_unknown_or_corrupt_timing_never_grants_a_recovery_budget(self):
        from air_playout import playback_budget
        for failure in ({"status": -1}, {"negative": 1}, {"missing_attr": True},
                        {"missing_timing": True}, {"tlength": 0xFFFFFFFF},
                        {"playing": 0}, {"write_corrupt": 1}, {"read_corrupt": 1}):
            with self.subTest(failure=failure):
                self.assertEqual(playback_budget(self.library(**failure), None, 140), (None, None))

    @unittest.skipUnless(sys.platform.startswith("linux") and sys.maxsize > 2**32,
                         "Публичный ABI PulseAudio LP64")
    def test_public_timing_info_prefix_reads_distinct_abi_values(self):
        import ctypes as C
        from air_playout import TimingInfo, playback_budget
        # Независимая последовательность байт публичного LP64 pa_timing_info.
        # Дополнительную проверку offsetof по установленному C header выполняет
        # native QA; здесь важны смещения до configured_sink_usec включительно.
        raw = struct.pack("=qqi4xQQQiiqi4xqQ", 1, 2, 1, 17000, 23000,
                          31000, 1, 0, 120000, 0, 96000, 50000)
        self.assertEqual(C.sizeof(TimingInfo), len(raw))
        timing = TimingInfo.from_buffer_copy(raw)
        self.assertEqual((timing.sink_usec, timing.source_usec, timing.transport_usec,
                          timing.write_index, timing.read_index, timing.configured_sink_usec),
                         (17000, 23000, 31000, 120000, 96000, 50000))
        lib = self.library()
        lib.pa_stream_get_timing_info = lambda _stream: C.pointer(timing)
        self.assertEqual(playback_budget(lib, None, 140), (230, 700))


class ReceiveVideoTransitionTests(unittest.IsolatedAsyncioTestCase):
    """Включение камеры не разрывает уже идущую речь; новый разговор набирает запас."""

    class Codec:
        def decode(self, packet):
            value, = struct.unpack("!H", packet)
            return struct.pack("<h", value) * voice.SAMPLES

    class Output:
        def __init__(self):
            self.frames = []
            self.changed = asyncio.Event()
            self.on_frame = lambda count: None

        async def play(self, pcm, *, video, start):
            value, = struct.unpack("<h", pcm[:2])
            self.frames.append((time.monotonic(), value, video, start))
            self.on_frame(len(self.frames))
            self.changed.set()

        async def count(self, expected, timeout):
            deadline = time.monotonic() + timeout
            while len(self.frames) < expected:
                self.changed.clear()
                await asyncio.wait_for(self.changed.wait(), deadline - time.monotonic())

    async def asyncSetUp(self):
        self.session = voice.Session()
        self.reader = asyncio.StreamReader()
        self.output = self.Output()
        self.receiver = asyncio.create_task(self.session.receive(self.reader, self.Codec(), output=self.output))

    async def asyncTearDown(self):
        # В Python 3.10 отмена может совпасть с завершением внутреннего wait_for.
        await asyncio.sleep(.01)
        for _ in range(3):
            self.receiver.cancel()
            done, _ = await asyncio.wait((self.receiver,), timeout=.2)
            if done:
                await asyncio.gather(self.receiver, return_exceptions=True)
                break
        self.assertTrue(self.receiver.done(), "Приёмник не завершился после отмены")

    def feed(self, values):
        for value in values:
            packet = struct.pack("!H", value)
            self.reader.feed_data(struct.pack("!H", len(packet)) + packet)

    async def test_video_transition_preserves_running_speech_without_refill_pause(self):
        # Пакеты уже доступны: никакой сетевой причины ждать ещё 420 мс нет.
        def toggle(count):
            if count in (2, 9):
                self.session.remote.distant_video.add("camera")
            elif count == 6:
                self.session.remote.distant_video.clear()
        self.output.on_frame = toggle
        self.feed(range(1, 13))
        try:
            await self.output.count(12, .15)
        except asyncio.TimeoutError:
            self.fail("Включение камеры прервало уже идущую речь")
        self.assertEqual([frame[1] for frame in self.output.frames], list(range(1, 13)))
        self.assertLess(max(b[0]-a[0] for a,b in zip(self.output.frames, self.output.frames[1:])), .10)
        self.assertEqual([frame[2] for frame in self.output.frames], [False]*2 + [True]*4 + [False]*3 + [True]*3)
        self.assertEqual([frame[3] for frame in self.output.frames], [True] + [False]*11)

    async def test_first_video_speech_keeps_initial_reserve(self):
        self.session.remote.distant_video.add("camera")
        before = time.monotonic()
        self.feed((1, 2))
        await self.output.count(2, 1.)
        self.assertGreaterEqual(self.output.frames[0][0]-before, voice.VIDEO_PLAYOUT_RESERVE-.04)
        self.assertEqual([frame[1:] for frame in self.output.frames], [(1, True, True), (2, True, False)])

    async def test_unmute_starts_a_new_video_reserve_without_losing_frames(self):
        self.session.remote.distant_video.add("camera")
        self.feed((1, 2))
        await self.output.count(2, 1.)
        self.reader.feed_data(b"\0\0")
        deadline = time.monotonic() + .2
        while self.session.remote.playout.started and time.monotonic() < deadline:
            await asyncio.sleep(.001)
        self.assertFalse(self.session.remote.playout.started)
        before = time.monotonic()
        self.feed((3, 4))
        await self.output.count(4, 1.)
        self.assertGreaterEqual(self.output.frames[2][0]-before, voice.VIDEO_PLAYOUT_RESERVE-.04)
        self.assertEqual([frame[1] for frame in self.output.frames], [1, 2, 3, 4])
        self.assertEqual([frame[3] for frame in self.output.frames], [True, False, True, False])


class RoomVoiceQueueTests(unittest.IsolatedAsyncioTestCase):
    async def stop_jobs(self, jobs):
        # В Python 3.10 отмена может совпасть с завершением wait_for(drain).
        # Даём готовой записи завершиться и ограниченно повторяем отмену,
        # проверяя фактическое завершение каждой задачи.
        await asyncio.sleep(.01)
        pending = set(jobs)
        for _ in range(3):
            for task in pending:
                task.cancel()
            done, pending = await asyncio.wait(pending, timeout=.2)
            await asyncio.gather(*done, return_exceptions=True)
            if not pending:
                break
        self.assertFalse(pending, "Голосовые задачи не завершились после отмены")

    class Codec:
        def __init__(self, **kwargs): pass
        def encode(self, pcm): return pcm[:8]
        def close(self): pass

    class Writer:
        def __init__(self, expected, blocked=False):
            self.expected = expected
            self.records = []
            self.batch_sizes = []
            self.complete = asyncio.Event()
            self.release = asyncio.Event()
            if not blocked:
                self.release.set()

        def write(self, data):
            count = 0
            while data:
                size = int.from_bytes(data[:2], "big")
                if len(data) < size + 2:
                    raise AssertionError("Неполный голосовой пакет")
                self.records.append(data[2:size + 2])
                data = data[size + 2:]
                count += 1
            self.batch_sizes.append(count)
            if len(self.records) >= self.expected:
                self.complete.set()

        async def drain(self):
            await self.release.wait()

    async def burst(self, *, distant, capture_pause=False, blocked_peer=False):
        frames = [bytes([i]) * (voice.SAMPLES * 2) for i in range(100)]
        source_done = asyncio.Event()
        class Device:
            index = 0
            async def read(self):
                if self.index == len(frames):
                    source_done.set()
                    await asyncio.Event().wait()
                if capture_pause and self.index in (25, 50, 75):
                    await asyncio.sleep(.01)
                frame = frames[self.index]
                self.index += 1
                return frame
        # Actual ordinary Session supplies the optional-pipeline lifecycle;
        # only capture/filter internals are fake for this queue regression.
        with patch.object(voice, "MicrophoneFilter", return_value=SimpleNamespace(process=lambda pcm: pcm)), \
                patch.object(voice, "_optional_strong_factory", return_value=None):
            session = voice.Session()
        session.devices = Device()
        session.local = SimpleNamespace(feed=lambda pcm: None)
        room = voice.Room(session, ([({"selfName":"test"}, None, None, "test")], b"test"))
        session.room = room
        meter = voice.Meter()
        if distant:
            meter.distant_video.add(object())
        queue = asyncio.Queue(maxsize=28)
        room.members["fast"] = ("fast", meter, queue)
        fast = self.Writer(len(frames))
        jobs = []
        if blocked_peer:
            blocked_queue = asyncio.Queue(maxsize=28)
            slow = self.Writer(len(frames), blocked=True)
            room.members["slow"] = ("slow", meter, blocked_queue)
            jobs.append(asyncio.create_task(room.transmit(slow, blocked_queue, meter)))
        room.ready.set()
        wait_for = asyncio.wait_for
        async def scheduled_wait(awaitable, timeout):
            # Python 3.10 создаёт отдельную задачу даже для уже готового drain.
            # Сохраняем это планирование и на новых версиях Python в CI.
            return await wait_for(asyncio.ensure_future(awaitable), timeout)
        with patch.object(voice, "Opus", self.Codec), patch.object(asyncio, "wait_for", scheduled_wait):
            jobs += [asyncio.create_task(room.broadcast()),
                     asyncio.create_task(room.transmit(fast, queue, meter))]
            try:
                await wait_for(source_done.wait(), 2)
                # После окончания источника ждём все кадры или тихую очередь.
                # Старый передатчик терял пакеты, поэтому не ждём только счётчик.
                for _ in range(100):
                    if fast.complete.is_set(): break
                    await asyncio.sleep(.005)
                self.assertEqual(fast.records, [pcm[:8] for pcm in frames])
                self.assertTrue(all(1 <= count <= 5 for count in fast.batch_sizes))
                if blocked_peer:
                    self.assertLessEqual(blocked_queue.qsize(), 28)
                    self.assertLessEqual(len(slow.records), 5)
                    self.assertFalse(slow.release.is_set())
            finally:
                await self.stop_jobs(jobs)

    async def test_microphone_burst_keeps_every_frame_on_fast_and_distant_routes(self):
        for distant in (False, True):
            with self.subTest(distant=distant):
                await self.burst(distant=distant)

    async def test_capture_pauses_preserve_frame_order(self):
        for distant in (False, True):
            with self.subTest(distant=distant):
                await self.burst(distant=distant, capture_pause=True)

    async def test_stalled_peer_stays_bounded_without_losing_fast_peer_speech(self):
        await self.burst(distant=False, blocked_peer=True)

    async def immediate_frames(self, video_modes, *, mute_indices=()):
        # Первый кадр, voice-only, mute и возобновление после mute не вправе
        # ждать будущий кадр. Он недоступен до фактической записи текущего.
        # Продолжающееся видео имеет отдельный ограниченный контракт ниже.
        changed = asyncio.Event()
        outer = self
        class Writer(self.Writer):
            def write(self, data):
                super().write(data)
                changed.set()
        writer = Writer(len(video_modes))
        class SourceQueue(asyncio.Queue):
            expected_written = 0
            async def get(self):
                if self.empty() and len(writer.records) < self.expected_written:
                    raise AssertionError("Готовый голосовой кадр ждёт ещё не захваченного кадра")
                return await super().get()
        queue = SourceQueue(maxsize=28)
        meter = SimpleNamespace(distant_video=set())
        task = asyncio.create_task(voice.Room.transmit(None, writer, queue, meter))
        try:
            for number, video in enumerate(video_modes, 1):
                meter.distant_video = {1} if video else set()
                changed.clear()
                queue.expected_written = number
                packet = b"" if number in mute_indices else bytes([number]) * 8
                queue.put_nowait(len(packet).to_bytes(2, "big") + packet)
                ready = asyncio.create_task(changed.wait())
                try:
                    done, _ = await asyncio.wait((task, ready), timeout=1, return_when=asyncio.FIRST_COMPLETED)
                    if task in done:
                        task.result()
                    outer.assertIn(ready, done, "Готовый кадр не был отправлен")
                finally:
                    ready.cancel()
                    await asyncio.gather(ready, return_exceptions=True)
                self.assertEqual(writer.records[-1], packet)
                self.assertEqual(len(writer.records), number)
            self.assertEqual(writer.batch_sizes, [1] * len(video_modes))
        finally:
            await self.stop_jobs([task])

    async def test_ready_distant_voice_does_not_wait_for_future_microphone_frame(self):
        await self.immediate_frames([True])

    async def test_voice_only_ready_frames_never_wait_for_future(self):
        await self.immediate_frames([False] * 6)

    async def test_camera_mute_and_resumed_speech_remain_immediate(self):
        await self.immediate_frames([True] * 5, mute_indices=(2, 4))

    async def test_camera_mode_changes_allow_only_one_25ms_future_wait(self):
        # Будущий кадр намеренно появляется только после записи текущего.
        # Продолжающееся видео должно пройти один deadline=.025, а затем
        # отправить готовую запись. Остальные режимы не ждут будущих кадров.
        # Логические часы определяют eligibility; реальный asyncio.wait
        # проверяет истечение deadline и завершение собственного waiter.
        modes = [False, True, False, True, True, False]
        changed = asyncio.Event()
        waits, future_reads, pending = [], [], []
        position, now = [0], [10.]
        outer = self

        class Writer(self.Writer):
            def write(self, data):
                super().write(data)
                changed.set()

        writer = Writer(len(modes))

        class SourceQueue(asyncio.Queue):
            async def get(self):
                if self.empty() and len(writer.records) < position[0]:
                    outer.assertTrue(modes[position[0] - 1], "Voice-only ждёт будущий кадр")
                    future_reads.append(position[0])
                return await super().get()

        async def bounded_wait(tasks, *, timeout):
            outer.assertEqual(timeout, .025, "Срок ожидания будущего кадра изменился")
            outer.assertEqual(len(tasks), 1)
            waits.append((position[0], timeout))
            pending.extend(tasks)
            return await asyncio.wait(tasks, timeout=timeout)

        queue = SourceQueue(maxsize=28)
        meter = SimpleNamespace(distant_video=set())
        proxy = SimpleNamespace(create_task=asyncio.create_task, wait=bounded_wait,
                                gather=asyncio.gather, wait_for=asyncio.wait_for)
        clock = SimpleNamespace(monotonic=lambda: now[0])
        with patch.object(voice, "asyncio", proxy), patch.object(voice, "time", clock):
            task = asyncio.create_task(voice.Room.transmit(None, writer, queue, meter))
            try:
                for number, video in enumerate(modes, 1):
                    position[0] = number
                    now[0] = 10. + number * .02
                    meter.distant_video = {1} if video else set()
                    changed.clear()
                    packet = bytes([number]) * 8
                    queue.put_nowait(len(packet).to_bytes(2, "big") + packet)
                    ready = asyncio.create_task(changed.wait())
                    try:
                        done, _ = await asyncio.wait((task, ready), timeout=1,
                                                     return_when=asyncio.FIRST_COMPLETED)
                        if task in done:
                            task.result()
                        self.assertIn(ready, done, "Кадр не отправлен после deadline")
                    finally:
                        ready.cancel()
                        await asyncio.gather(ready, return_exceptions=True)
                    self.assertEqual(writer.records[-1], packet)
                    self.assertEqual(len(writer.records), number)
                    self.assertTrue(all(child.done() for child in pending))
                self.assertEqual(writer.batch_sizes, [1] * len(modes))
                self.assertEqual(waits, [(2, .025), (4, .025), (5, .025)])
                self.assertEqual(future_reads, [2, 4, 5])
                self.assertTrue(all(child.cancelled() for child in pending))
            finally:
                await self.stop_jobs([task])

    async def test_already_queued_audio_keeps_bounded_catchup_batches(self):
        packets = [bytes([number]) * 8 for number in range(12)]
        queue = asyncio.Queue(maxsize=28)
        for packet in packets:
            queue.put_nowait(len(packet).to_bytes(2, "big") + packet)
        meter = SimpleNamespace(distant_video={1})
        writer = self.Writer(len(packets))
        task = asyncio.create_task(voice.Room.transmit(None, writer, queue, meter))
        try:
            await asyncio.wait_for(writer.complete.wait(), 1)
            self.assertEqual(writer.records, packets)
            self.assertEqual(writer.batch_sizes, [5, 5, 2])
        finally:
            await self.stop_jobs([task])

    async def test_grouping_preserves_silence_markers(self):
        for distant in (False, True):
            with self.subTest(distant=distant):
                records = [b"voice-before", b"", b"voice-after"]
                queue = asyncio.Queue(maxsize=28)
                for packet in records:
                    queue.put_nowait(len(packet).to_bytes(2, "big") + packet)
                meter = SimpleNamespace(distant_video={1} if distant else set())
                writer = self.Writer(len(records))
                task = asyncio.create_task(voice.Room.transmit(None, writer, queue, meter))
                try:
                    await asyncio.wait_for(writer.complete.wait(), 1)
                    self.assertEqual(writer.records, records)
                    self.assertTrue(all(1 <= count <= 5 for count in writer.batch_sizes))
                finally:
                    await self.stop_jobs([task])


class CaptureSelectionTests(unittest.TestCase):
    devices = ("Source #0\n\tName: auto_null.monitor\n\tMonitor of Sink: auto_null\n"
               "Source #1\n\tName: mic.monitor\n\tMonitor of Sink: mic\n"
               "Source #2\n\tName: alsa_input.usb\n\tMonitor of Sink: n/a\n"
               "Source #3\n\tName: renamed_output_tap\n\tMonitor of Sink: speakers\n")

    def test_missing_microphone_and_monitor_alias_never_start_recorder(self):
        for requested in ("", "@DEFAULT_MONITOR@", "unknown", "renamed_output_tap", "speakers.monitor"):
            with self.subTest(requested=requested), patch.dict(os.environ, {"PULSE_SOURCE": requested}, clear=True), \
                    patch.object(voice, "pactl", side_effect=lambda *args: "auto_null.monitor" if len(args)==1 else self.devices), \
                    patch.object(voice, "start_audio") as start:
                with self.assertRaisesRegex(voice.VoiceError, "(?i)микрофон"):
                    voice.audio_process("/usr/bin/parec", recording=True, sink="speakers")
                start.assert_not_called()

    def test_physical_source_and_output_are_pinned_by_name(self):
        def responses(*args):
            return {("get-default-source",): "alsa_input.usb", ("get-default-sink",): "speakers",
                    ("list", "sources"): self.devices}[args]
        with patch.dict(os.environ, {}, clear=True), patch.object(voice, "pactl", side_effect=responses), \
                patch.object(voice, "start_audio") as start:
            devices = voice.Pulse()
            self.assertEqual(start.call_args.args, ([sys.executable, "-IB", str(Path(voice.__file__).with_name("air_playout.py")), "speakers"], False))
            voice.audio_process("/usr/bin/parec", recording=True, sink=devices.sink)
            self.assertIn("--device=alsa_input.usb", start.call_args.args[0])

    def test_explicit_private_source_must_be_separate_from_playback(self):
        # Linux tmpfs supports AF_UNIX even when the project's TMPDIR is a Windows shared drive.
        with tempfile.TemporaryDirectory(dir="/dev/shm") as root, socket.socket(socket.AF_UNIX) as sock:
            path = Path(root) / "pa"
            sock.bind(str(path))
            with patch.dict(os.environ, {"PULSE_SOURCE": "mic.monitor", "PULSE_SINK": "speakers",
                                        "PULSE_SERVER": "unix:" + str(path)}, clear=True), \
                    patch.object(voice, "pactl", return_value=self.devices):
                self.assertEqual(voice.microphone_for("speakers"), "mic.monitor")
                with self.assertRaises(voice.VoiceError):
                    voice.microphone_for("mic")
                os.environ["PULSE_SERVER"] = "tcp:localhost"
                with self.assertRaises(voice.VoiceError):
                    voice.microphone_for("speakers")


class VoiceTests(unittest.TestCase):
    def setUp(self):
        self.scope = ExitStack()
        self.addCleanup(self.scope.close)
        self.dir = Path(self.scope.enter_context(tempfile.TemporaryDirectory()))
        for who in ("alice", "bob", "third"):
            subprocess.run(["openssl", "req", "-x509", "-newkey", "ed25519", "-nodes", "-days", "1",
                            "-subj", "/CN=" + who, "-addext", "basicConstraints=critical,CA:FALSE",
                            "-addext", "keyUsage=critical,digitalSignature", "-addext", "extendedKeyUsage=serverAuth,clientAuth",
                            "-keyout", str(self.dir / (who + ".key")), "-out", str(self.dir / (who + ".crt"))],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with socket.socket(socket.AF_INET6) as probe:
            probe.bind(("::1", 0))
            self.port = probe.getsockname()[1]

    def fields(self, who):
        peer = "bob" if who == "alice" else "alice"
        return {"interface": "lo", "source": "::1", "peer": "::1", "port": self.port,
                "mode": "listen" if who == "alice" else "connect", "selfName": who, "peerName": peer,
                "cert": str(self.dir / (who + ".crt")), "key": str(self.dir / (who + ".key")),
                "peerCert": str(self.dir / (peer + ".crt"))}

    def start(self, who, **updates):
        config = self.dir / (who + ".json")
        config.write_text(json.dumps({**self.fields(who), **updates}))
        endpoint = Endpoint(config)
        self.scope.callback(endpoint.close)
        return endpoint

    def children(self, who, kind):
        p = self.dir / (who + "." + kind)
        return [int(v) for v in p.read_text().splitlines()] if p.exists() else []

    def pair(self):
        a, b = self.start("alice"), self.start("bob")
        self.assertEqual(a.cmd("join")["phase"], "waiting")
        self.assertEqual(b.cmd("join")["phase"], "waiting")
        for side in (a, b):
            until(lambda: side.cmd("status")["remoteSpeaking"])
        return a, b

    def test_reverse_tcp_preserves_tls_roles_pins_and_one_room_commit(self):
        async def check(protocol):
            room=b"accepted reverse room"
            async def blocked():
                await asyncio.Future()
            channels=[]
            for who in ("bob","alice"):
                route=self.fields(who)
                ctx,pin=voice.credentials(route)
                ctx.set_alpn_protocols([protocol])
                server=route["mode"]=="listen"
                def reverse(route=route,ctx=ctx,pin=pin,server=server):
                    return voice.routed_stream(route,ctx,pin,room,defer_preface=not server,reverse_tcp=True)
                ch=voice.RoomChannels(blocked,server,reconnect=None if server else blocked,preface=room,reverse=reverse)
                ch.ever_connected=ch.reverse_negotiated=True
                channels.append(ch)
            jobs=[asyncio.create_task(ch.acquire()) for ch in channels]
            await asyncio.sleep(.02)
            self.assertFalse(any(job.done() for job in jobs))
            channels[1].mesh_hint.set()
            pairs=await asyncio.wait_for(asyncio.gather(*jobs),3)
            try:
                (rx,client),(remote,server)=pairs
                self.assertEqual(client.get_extra_info("sockname")[1],self.port)
                self.assertEqual(server.get_extra_info("peername")[1],self.port)
                for writer,reader in ((client,remote),(server,rx)):
                    writer.write(b"media")
                    self.assertEqual(await reader.readexactly(5),b"media")
            finally:
                for _,writer in pairs:
                    writer.transport.abort()
        for protocol in voice.RoomChannels.reverse_protocols:
            with self.subTest(protocol=protocol):
                asyncio.run(check(protocol))

    def test_return_observer_selects_channel_only_by_mutual_negotiation(self):
        channels=voice.RoomChannels
        for listener in (False,True):
            for caller in (False,True):
                offered=channels.protocols(False,caller)
                selected=next(protocol for protocol in channels.protocols(True,listener) if protocol in offered)
                self.assertEqual(selected==channels.dual_protocol,listener and not caller)
                previous=[protocol for protocol in offered if protocol!=channels.dual_protocol]
                fallback=next(protocol for protocol in channels.protocols(True,listener) if protocol in previous)
                self.assertEqual(fallback==channels.wake_protocol,listener and not caller)

    def test_resume_rejects_wrong_room_before_confirming_fresh_channel(self):
        async def check():
            tasks=[]
            for who,room in (("alice",b"first room"),("bob",b"other room")):
                route=self.fields(who)
                ctx,pin=voice.credentials(route)
                ctx.set_alpn_protocols([voice.RoomChannels.resume_protocol])
                tasks.append(asyncio.create_task(voice.routed_stream(route,ctx,pin,room,defer_preface=True)))
            server,caller=await asyncio.wait_for(asyncio.gather(*tasks,return_exceptions=True),3)
            self.assertIsInstance(server,voice.VoiceError)
            self.assertIsInstance(caller,(asyncio.IncompleteReadError,ConnectionError))
        asyncio.run(check())

    def test_room_listener_accepts_while_earlier_tls_or_commit_is_stalled(self):
        async def check(stall_before_tls):
            alice, bob = self.fields("alice"), self.fields("bob")
            server, server_pin = voice.credentials(alice)
            client, client_pin = voice.credentials(bob)
            for context in (server, client):
                context.set_alpn_protocols([voice.RoomChannels.protocol])
            room = b"accepted room test"
            serving = asyncio.create_task(voice.accept_committed_stream(alice, server, server_pin, room))
            writers = []
            try:
                await asyncio.sleep(0)
                if stall_before_tls:
                    _, stalled = await asyncio.open_connection("::1", self.port)
                else:
                    _, stalled = await voice.routed_stream(bob, client, client_pin, room)
                writers.append(stalled)
                async def connect():
                    receive, selected = await voice.routed_stream(bob, client, client_pin, room)
                    writers.append(selected)
                    selected.write(b"C")
                    await selected.drain()
                    _, peer = await serving
                    writers.append(peer)
                    peer.write(b"A")
                    await peer.drain()
                    self.assertEqual(await receive.readexactly(1), b"A")
                await asyncio.wait_for(connect(), 2)
            finally:
                serving.cancel()
                await asyncio.gather(serving, return_exceptions=True)
                for writer in writers:
                    writer.transport.abort()
        for before_tls in (True, False):
            with self.subTest(stall_before_tls=before_tls):
                asyncio.run(check(before_tls))

    def test_room_requires_distinct_peers_and_binds_handshake_to_membership(self):
        pair = self.fields("alice")
        data = {k:pair[k] for k in ("interface", "source", "selfName", "cert", "key")}
        data["source"] = "201::1"
        bob = dict(peer="201::2", port=17887, mode="listen", peerName="bob", peerCert=str(self.dir/"bob.crt"))
        third = dict(peer="201::3", port=17888, mode="listen", peerName="third", peerCert=str(self.dir/"third.crt"))
        def roster(peers):
            (self.dir/"voice-room.json").write_text(json.dumps({**data, "peers":peers}))
            return voice.load_room()
        with patch.object(voice, "CONFIG", self.dir/"voice.json"), patch.object(voice, "trusted_file"):
            self.assertIsNone(voice.load_room())
            edges, preface = roster([bob, third])
            self.assertEqual(len(edges), 2)
            self.assertEqual(preface, roster([third, bob])[1])
            self.assertNotEqual(preface, roster([bob])[1])
            self.assertNotEqual(preface, voice.PREFACE)
            for changes in ({"peer":bob["peer"]}, {"peerCert":bob["peerCert"]}, {"port":bob["port"]},
                            {"peerName":"alice"}, {"peer":"::1"}, {"key":pair["key"]}):
                with self.subTest(changes=changes), self.assertRaises(voice.VoiceError):
                    roster([bob, {**third, **changes}])

    def test_frame_codec_and_meter(self):
        silence = bytes(voice.SAMPLES * 2)
        self.assertEqual(voice.RATE, 48000)
        self.assertEqual(voice.SAMPLES * 1000 // voice.RATE, 20)
        codec, meter = voice.Opus(), voice.Meter()
        self.addCleanup(codec.close)
        signal_pcm = array.array("h", (int(14000 * math.sin(i * .12)) for i in range(voice.SAMPLES))).tobytes()
        for _ in range(5):
            opus = codec.encode(signal_pcm)
            self.assertLess(len(opus), len(signal_pcm))
            decoded = codec.decode(opus)
            self.assertEqual(len(decoded), len(signal_pcm))
            meter.feed(decoded)
        self.assertTrue(meter.snapshot()[1])
        meter.reset()
        meter.feed(silence)
        self.assertEqual(meter.snapshot(), (0, False))
        with self.assertRaises(voice.VoiceError):
            codec.decode(b"x" * 1276)

    def test_account_handshake_waits_for_proofs_and_explicit_consent(self):
        caller, callee = self.start("alice"), self.start("bob")
        caller.cmd("dial", **voice.voice_identity(self.fields("alice")))
        callee.cmd("listen", **voice.voice_identity(self.fields("bob")))
        def phase(endpoint, expected):
            return until(lambda: (s if (s := endpoint.cmd("status"))["phase"] == expected else None))
        first, second = phase(caller, "proving"), phase(callee, "proving")
        self.assertNotEqual(first["nonce"], first["peerNonce"])
        self.assertEqual(first["nonce"], second["peerNonce"])
        self.assertEqual(second["nonce"], first["peerNonce"])
        self.assertIn("error", callee.cmd("accept"))
        # The client verifies the actual Ed25519 signatures. This layer treats each JWS as opaque.
        caller.cmd("prove", proof="a.caller.z")
        callee.cmd("prove", proof="a.callee.z")
        self.assertEqual(phase(caller, "checking")["peerProof"], "a.callee.z")
        self.assertEqual(phase(callee, "checking")["peerProof"], "a.caller.z")
        caller.cmd("verified")
        callee.cmd("verified")
        phase(caller, "ringing")
        phase(callee, "incoming")
        for who in ("alice", "bob"):
            for kind in ("microphone", "speaker"):
                self.assertEqual(self.children(who, kind), [])
        callee.cmd("accept")
        for side in (caller, callee):
            until(lambda: side.cmd("status")["remoteSpeaking"])

    def test_legacy_and_account_connections_cannot_mix(self):
        caller, callee = self.start("alice"), self.start("bob")
        caller.cmd("dial", **voice.voice_identity(self.fields("alice")))
        callee.cmd("join")
        for side in (caller, callee):
            until(lambda: side.cmd("status")["phase"] == "error")
        for who in ("alice", "bob"):
            self.assertEqual(self.children(who, "microphone"), [])

    def test_duplex_mute_resume_and_leave(self):
        a, b = self.pair()
        for who, expected in (("alice", 800), ("bob", 400)):
            out = self.dir / (who + ".decoded")
            until(lambda: out.exists() and out.stat().st_size >= voice.SAMPLES * 12)
            pcm = array.array("h", out.read_bytes()[-voice.SAMPLES * 2:])
            crossings = sum(left <= 0 < right for left, right in zip(pcm, pcm[1:]))
            self.assertLess(abs(crossings * voice.RATE / len(pcm) - expected), 110)
        mic = self.children("alice", "microphone")[-1]
        self.assertTrue(a.cmd("mute", muted=True)["muted"])
        until(lambda: not_running(mic))
        until(lambda: b.cmd("status")["remoteLevel"] == 0 and not b.cmd("status")["remoteSpeaking"])
        self.assertEqual(a.cmd("status")["localLevel"], 0)
        self.assertTrue(a.cmd("status")["remoteSpeaking"])
        a.cmd("mute", muted=False)
        until(lambda: b.cmd("status")["remoteSpeaking"])
        self.assertNotEqual(self.children("alice", "microphone")[-1], mic)
        self.assertEqual(a.cmd("leave")["phase"], "idle")
        until(lambda: b.cmd("status")["phase"] == "error")
        for who in ("alice", "bob"):
            for kind in ("microphone", "speaker"):
                self.assertTrue(all(not_running(pid) for pid in self.children(who, kind)))
        self.assertEqual(a.cmd("leave")["phase"], "idle")

    def test_certificate_mismatch_never_starts_capture(self):
        a = self.start("alice", peerCert=str(self.dir / "third.crt"))
        b = self.start("bob")
        a.cmd("join")
        b.cmd("join")
        for side in (a, b):
            until(lambda: side.cmd("status")["phase"] == "error")
        for who in ("alice", "bob"):
            self.assertFalse(self.children(who, "microphone"))
            self.assertFalse(self.children(who, "speaker"))

    def test_signed_leaf_is_rejected_if_exact_peer_pin_differs(self):
        # A chain-only verifier would accept Bob as an ordinary leaf of the approved CA.
        ca = self.dir / "ca.crt"
        quiet = {"check": True, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ed25519", "-nodes", "-days", "1",
                        "-subj", "/CN=CA", "-addext", "basicConstraints=critical,CA:TRUE",
                        "-keyout", str(self.dir / "ca.key"), "-out", str(ca)], **quiet)
        subprocess.run(["openssl", "req", "-new", "-key", str(self.dir / "bob.key"), "-subj", "/CN=bob",
                        "-out", str(self.dir / "bob.csr")], **quiet)
        subprocess.run(["openssl", "x509", "-req", "-in", str(self.dir / "bob.csr"), "-CA", str(ca),
                        "-CAkey", str(self.dir / "ca.key"), "-set_serial", "1234", "-days", "1",
                        "-out", str(self.dir / "bob.crt")], **quiet)
        subprocess.run(["openssl", "verify", "-purpose", "sslclient", "-CAfile", str(ca), str(self.dir / "bob.crt")], **quiet)
        a, b = self.start("alice", peerCert=str(ca)), self.start("bob")
        a.cmd("join")
        b.cmd("join")
        until(lambda: a.cmd("status").get("error") == "Сертификат собеседника не совпадает.")
        until(lambda: b.cmd("status")["phase"] == "error")
        for who in ("alice", "bob"):
            self.assertFalse(self.children(who, "microphone") or self.children(who, "speaker"))

    def test_trusted_config_rejects_browser_routes_and_bad_key_permissions(self):
        path = self.dir / "voice.json"
        fields = {**self.fields("alice"), "interface": "tun0", "source": "201::1", "peer": "201::2"}
        # A regular unprivileged test runner cannot chown test fixtures to root.
        with patch.object(voice, "CONFIG", path), patch.object(voice, "trusted_file"):
            path.write_text(json.dumps(fields))
            self.assertEqual(voice.load_route()["source"], "201::1")
            for key, value in (("peer", "::1"), ("source", "1.1.1.1"), ("peer", "201::1"),
                               ("peer", "201::2%lo"), ("interface", "a/b"), ("port", True), ("mode", "relay"),
                               ("selfName", "\nA"), ("cert", "relative"), ("device", "custom")):
                path.write_text(json.dumps({**fields, key: value}))
                with self.subTest(key=key, value=value), self.assertRaises((ValueError, voice.VoiceError)):
                    voice.load_route()
        path.chmod(0o666)
        with self.assertRaises(voice.VoiceError):
            voice.trusted_file(path, private=True)
        ctx, pin = voice.credentials(fields)
        self.assertEqual(ctx.minimum_version, ssl.TLSVersion.TLSv1_3)
        self.assertEqual(ctx.maximum_version, ssl.TLSVersion.TLSv1_3)
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        self.assertEqual(len(ctx.get_ca_certs(binary_form=True)), 0)  # The explicitly trusted non-CA leaf is pinned below.
        self.assertEqual(pin, ssl.PEM_cert_to_DER_cert(Path(fields["peerCert"]).read_text()))

    def test_no_microphone_while_waiting_and_stdin_eof(self):
        b = self.start("bob")
        self.assertIn("error", b.cmd("join", peer="::1"))
        self.assertEqual(b.cmd("status")["phase"], "idle")
        self.assertEqual(b.cmd("join", muted=True)["phase"], "waiting")
        time.sleep(.2)
        self.assertFalse(self.children("bob", "microphone"))
        b.p.stdin.close()
        self.assertEqual(b.p.wait(timeout=2), 0)

    def test_eof_closes_audio_during_call(self):
        a, b = self.pair()
        a.p.stdin.close()
        self.assertEqual(a.p.wait(timeout=2), 0)
        until(lambda: b.cmd("status")["phase"] == "error")
        self.assertTrue(all(not_running(pid) for pid in self.children("alice", "speaker") + self.children("alice", "microphone")))

    def test_parent_signals_stop_connected_audio(self):
        for sig in (signal.SIGTERM, signal.SIGKILL):
            with self.subTest(signal=sig):
                a, b = self.pair()
                ids = self.children("alice", "microphone") + self.children("alice", "speaker")
                a.p.send_signal(sig)
                a.p.wait(timeout=2)
                until(lambda: all(not_running(pid) for pid in ids))
                until(lambda: b.cmd("status")["phase"] == "error")
                b.cmd("leave")

    def test_termination_while_waiting(self):
        for who in ("alice", "bob"):
            side = self.start(who)
            side.cmd("join")
            time.sleep(.10)
            side.p.terminate()
            self.assertEqual(side.p.wait(timeout=2), 0)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--endpoint"]:
        isolated_endpoint(sys.argv[2])
    elif sys.argv[1:2] == ["--device"]:
        device(*sys.argv[2:])
    else:
        unittest.main()

