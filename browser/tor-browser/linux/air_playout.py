"""Проигрыватель одного участника. Один поток PulseAudio на весь звонок."""

from array import array
import ctypes as C
import math
import os
from pathlib import Path
import stat
import struct
import sys
import time

FRAME_BYTES = 1920
# ADJUST_LATENCY включает задержку устройства: при 50 мс на устройстве
# запрос 140 мс оставлял лишь ~70 мс предбуфера. Разрыв доставки на 110 мс
# опустошал его и запускал повторное накопление LONG. Начальный запас 220 мс
# выдерживает такой джиттер, сохраняя прежнюю адаптацию к длинным разрывам.
SHORT, MEDIUM, LONG = 220, 420, 700
STABLE_SECONDS = 8.0
DEFAULT = 0xFFFFFFFF
ADJUST_LATENCY = 0x2000
AUTO_TIMING_UPDATE = 0x0008
INTERPOLATE_TIMING = 0x0002
RATE = 48000
PLAYOUT_FEEDBACK = struct.Struct("!4sIQQQQQQ")
PLAYOUT_FEEDBACK_MAX_AGE_NS = 200_000_000


def queued_frames(fd):
    # Считаем только уже полученные полные записи: байт флагов + 20 мс PCM.
    # Оценка по часам включает запас звукового устройства и может принять
    # его за лишнюю задержку, постепенно опустошив исправно играющий поток.
    try:
        import fcntl
        import termios
        size = array("i", [0])
        fcntl.ioctl(fd, termios.FIONREAD, size, True)
        return max(0, size[0] // (FRAME_BYTES + 1))
    except (ImportError, OSError, ValueError):
        return 0


class InputWait:
    """Ожидание полной входящей записи, исключая занятый выход PulseAudio."""

    def __init__(self):
        self.started = None
        self.elapsed = 0.0

    def unavailable(self, now):
        if self.started is None:
            self.started = now

    def output_blocked(self, now):
        if self.started is not None:
            self.elapsed += now - self.started
            self.started = None

    def complete_record(self, now):
        if self.started is not None:
            self.elapsed += now - self.started
        elapsed = self.elapsed
        self.started = None
        self.elapsed = 0.0
        return elapsed


class Reserve:
    MAX_STABLE_SECONDS = 4 * STABLE_SECONDS

    def __init__(self):
        self.target = SHORT
        self.last = None
        self.stable_since = None
        self.video = False
        self.ignore_gap_until = 0.0
        self.recovering = False
        self.decay_wait = STABLE_SECONDS
        self.last_decay = None
        self.short_since = None

    def observe(self, now, *, video, start, underrun, input_wait=None):
        # Native-путь передаёт только наблюдаемое ожидание входа при свободном
        # выходе. Это локальная доступность PCM, не измеритель сетевого RTT.
        gap = (0.0 if self.last is None else now - self.last) if input_wait is None else input_wait
        self.last = now
        self.video = video
        # Камера не начинает речь заново: сохраняем уже выбранный запас
        # и не скрываем опустошение выхода при смене видеорежима.
        if start:
            self.stable_since = now
            self.target = SHORT
            self.recovering = False
            self.ignore_gap_until = now
            self.decay_wait = STABLE_SECONDS
            self.last_decay = self.short_since = None
        elif (gap >= 0.18 and now >= self.ignore_gap_until) or underrun:
            # Если вскоре после уменьшения запаса вход снова опустел,
            # следующую попытку откладываем: 8 → 16 → 32 с. Сам первый
            # разрыв не меняет привычное время возврата короткой задержки.
            if self.last_decay is not None and 0 <= now-self.last_decay <= STABLE_SECONDS:
                self.decay_wait = min(self.MAX_STABLE_SECONDS, 2 * self.decay_wait)
            # Один underrun и ожидание того же PCM — один эпизод. Пока
            # нового уменьшения не было, повторный callback не удваивает срок.
            self.last_decay = self.short_since = None
            # При большом пропуске запас нужен уже для следующего слова.
            self.target = LONG
            self.recovering = False
            self.stable_since = now
        elif gap >= 0.11 and now >= self.ignore_gap_until:
            self.target = max(self.target, MEDIUM)
            self.stable_since = now
            self.short_since = None
        elif self.stable_since is not None and now - self.stable_since >= self.decay_wait:
            if self.target != SHORT:
                # После уменьшения буфера сервер временно перестаёт запрашивать кадры.
                self.ignore_gap_until = now + 0.65
                self.recovering = True
                self.target = MEDIUM if self.target == LONG else SHORT
                self.last_decay = now
                self.short_since = now if self.target == SHORT else None
            self.stable_since = now
        # История локальна одному потоку и конечна по времени. Стабильный
        # короткий режим возвращает исходные 8 с без вечного штрафа задержки.
        if (self.target == SHORT and self.short_since is not None
                and now-self.short_since >= self.MAX_STABLE_SECONDS):
            self.decay_wait = STABLE_SECONDS
            self.last_decay = self.short_since = None
        return self.target


class PauseRecovery:
    """Убирает до 5 мс из середины тихой паузы, сохраняя речь и частоту звука."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.background_frames = 0

    def recover(self, frame, fd, *, lead_ms=None, target_ms=None):
        # Непрерывность тишины не зависит от того, удалось ли уже сократить её.
        # Текущий PCM уже прочитан из pipe, но ещё не записан в устройство.
        # Считаем его фактическую длину после сокращения, сохраняя запас 20 мс.
        # Обычный приход нескольких кадров пачкой не является лишней задержкой.
        shortened = self.shorten(frame)
        queued = queued_frames(fd)
        if (queued and lead_ms is not None and target_ms is not None
                and math.isfinite(lead_ms) and math.isfinite(target_ms)
                and lead_ms >= 0 and target_ms >= 0
                and lead_ms + queued * 20 + len(shortened) * 1000 / (RATE * 2) > target_ms + 20):
            return shortened
        return frame

    @staticmethod
    def removable(samples):
        peak = max(max(samples), -min(samples))
        if peak > 4096:
            return 0
        # Маленькая амплитуда не означает тишину: тихая речь тоже важна.
        # Нулевой либо неизменный постоянный уровень не содержит переходов.
        if all(sample == samples[0] for sample in samples):
            return RATE // 200
        # Для слабого периодического фона сшиваем только одинаковую фазу.
        # Проверяем совпадение по всему кадру, чтобы защитить начала согласных.
        middle = len(samples) // 2
        crossings = [i for i in range(middle - RATE // 200, middle + 1) if samples[i - 1] <= 0 < samples[i]]
        if len(crossings) < 2:
            return 0
        lag = crossings[-1] - crossings[0]
        if lag < 48:
            return 0
        # Даже слабая непериодическая составляющая может быть речью поверх
        # гула. Допуск по энергии и проверка каждого четвёртого отсчёта её
        # пропускали; теперь требуется точное совпадение всего периода.
        for shift in (0, -1, 1, -2, 2):
            distance = lag + shift
            if distance > RATE // 200:
                continue
            if all(samples[i] == samples[i - distance] for i in range(distance, len(samples))):
                return distance
        return 0

    def shorten(self, frame):
        samples = array("h", frame)
        count = self.removable(samples)
        self.background_frames = self.background_frames + 1 if count else 0
        if self.background_frames < 5:
            return frame
        middle = len(samples) // 2 - count // 2
        fade = 48
        for i in range(fade):
            samples[middle + i] = (samples[middle + i] * (fade - i) + samples[middle + count + i] * i) // fade
        del samples[middle + fade : middle + fade + count]
        return samples.tobytes()


class SampleSpec(C.Structure):
    _fields_ = [("format", C.c_int), ("rate", C.c_uint32), ("channels", C.c_uint8)]


class BufferAttr(C.Structure):
    _fields_ = [(name, C.c_uint32) for name in ("maxlength", "tlength", "prebuf", "minreq", "fragsize")]


class Timeval(C.Structure):
    _fields_ = [("seconds", C.c_long), ("microseconds", C.c_long)]


class TimingInfo(C.Structure):
    # Начало публичной pa_timing_info из def.h. Дальнейшие поля не читаем.
    _fields_ = [
        ("timestamp", Timeval), ("synchronized_clocks", C.c_int),
        ("sink_usec", C.c_uint64), ("source_usec", C.c_uint64),
        ("transport_usec", C.c_uint64), ("playing", C.c_int),
        ("write_index_corrupt", C.c_int), ("write_index", C.c_int64),
        ("read_index_corrupt", C.c_int), ("read_index", C.c_int64),
        ("configured_sink_usec", C.c_uint64),
    ]


def attributes(ms, *, refill=False):
    # Keep the long steady-state capacity. After starvation Pulse can restart
    # as soon as the medium reserve is present, even while the target is long.
    prebuffer = 96 * MEDIUM if refill and ms == LONG else DEFAULT
    return BufferAttr(DEFAULT, 96 * ms, prebuffer, FRAME_BYTES, DEFAULT)


P = C.c_void_p
Notify = C.CFUNCTYPE(None, P, P)
Request = C.CFUNCTYPE(None, P, C.c_size_t, P)
Success = C.CFUNCTYPE(None, P, C.c_int, P)
IoCallback = C.CFUNCTYPE(None, P, P, C.c_int, C.c_int, P)


class LoopApi(C.Structure):
    # Начало публичной структуры pa_mainloop_api из mainloop-api.h.
    _fields_ = [
        ("userdata", P),
        ("io_new", C.CFUNCTYPE(P, P, C.c_int, C.c_int, IoCallback, P)),
        ("io_enable", C.CFUNCTYPE(None, P, C.c_int)),
        ("io_free", C.CFUNCTYPE(None, P)),
    ]


def library():
    lib = C.CDLL("libpulse.so.0")
    attr = C.POINTER(BufferAttr)
    spec = C.POINTER(SampleSpec)
    api = C.POINTER(LoopApi)
    signatures = {
        "mainloop_new": (P, []),
        "mainloop_get_api": (api, [P]),
        "mainloop_iterate": (C.c_int, [P, C.c_int, P]),
        "mainloop_free": (None, [P]),
        "context_new": (P, [api, C.c_char_p]),
        "context_connect": (C.c_int, [P, C.c_char_p, C.c_int, P]),
        "context_get_state": (C.c_int, [P]),
        "context_disconnect": (None, [P]),
        "context_unref": (None, [P]),
        "stream_new": (P, [P, C.c_char_p, spec, P]),
        "stream_get_state": (C.c_int, [P]),
        "stream_connect_playback": (C.c_int, [P, C.c_char_p, attr, C.c_int, P, P]),
        "stream_writable_size": (C.c_size_t, [P]),
        "stream_write": (C.c_int, [P, P, C.c_size_t, P, C.c_int64, C.c_int]),
        "stream_set_write_callback": (None, [P, Request, P]),
        "stream_set_underflow_callback": (None, [P, Notify, P]),
        "stream_set_buffer_attr": (P, [P, attr, Success, P]),
        "stream_get_buffer_attr": (attr, [P]),
        "stream_get_latency": (C.c_int, [P, C.POINTER(C.c_uint64), C.POINTER(C.c_int)]),
        "stream_get_timing_info": (C.POINTER(TimingInfo), [P]),
        "stream_update_timing_info": (P, [P, Success, P]),
        "stream_get_index": (C.c_uint32, [P]),
        "operation_unref": (None, [P]),
        "operation_cancel": (None, [P]),
        "stream_disconnect": (C.c_int, [P]),
        "stream_unref": (None, [P]),
    }
    for name, (result, args) in signatures.items():
        fn = getattr(lib, "pa_" + name)
        fn.restype, fn.argtypes = result, args
    return lib


def playback_budget(lib, stream, requested):
    latency, negative = C.c_uint64(), C.c_int()
    if lib.pa_stream_get_latency(stream, C.byref(latency), C.byref(negative)) != 0 or negative.value:
        return None, None
    attr = lib.pa_stream_get_buffer_attr(stream)
    timing = lib.pa_stream_get_timing_info(stream)
    if not attr or not timing or attr.contents.tlength == DEFAULT:
        return None, None
    info = timing.contents
    if not info.playing or info.write_index_corrupt or info.read_index_corrupt:
        return None, None
    # ADJUST_LATENCY включает устройство в запрос, но get_buffer_attr возвращает
    # только серверный буфер. Сохраняем также фактический минимум устройства.
    target = max(requested, attr.contents.tlength / 96 + info.configured_sink_usec / 1000)
    return latency.value / 1000, target


def report(index, target, actual):
    # Только числовые изменения уровня в уже разрешённой локальной диагностике.
    directory = os.environ.get("ALTNET_AIR_DIAGNOSTICS")
    if directory:
        try:
            path = Path(directory)
            info = path.lstat()
            if stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid() and not info.st_mode & 0o077:
                event = f"playout-{os.getpid()}-{index}-{target}-{actual}-{time.monotonic_ns()}"
                (path / event).touch(mode=0o600, exist_ok=False)
        except OSError:
            pass


class PulseFeedback:
    """Optional nonblocking numerical stdout; never waits in the PCM path."""
    def __init__(self, lib, stream, fd=1):
        if (not stat.S_ISFIFO(os.fstat(fd).st_mode)
                or os.fpathconf(fd, "PC_PIPE_BUF") < PLAYOUT_FEEDBACK.size):
            raise ValueError("Feedback requires an owned pipe")
        os.set_blocking(fd, False)
        self.lib, self.stream, self.fd = lib, stream, fd
        self.operation = None
        self.closed = self.broken = False
        self.next_request = self.requested = self.sequence = 0
        self.underflow_at = self.underflows = 0
        self.callback = Success(self.completed)

    def underflow(self):
        self.underflow_at = time.monotonic_ns()
        self.underflows += 1

    def emit(self, valid, ready_us, now, timing_age):
        if self.closed or self.broken:
            return
        self.sequence += 1
        data = PLAYOUT_FEEDBACK.pack(b"APF1", int(valid), self.sequence, now,
            ready_us if valid else 0, self.underflow_at, self.underflows, max(0, timing_age))
        try:
            if os.write(self.fd, data) != len(data):
                self.broken = True
        except BlockingIOError:
            pass  # An older sample expires; never hold audio for diagnostics.
        except OSError:
            self.broken = True

    def completed(self, _stream, success, _user):
        if self.closed:
            return
        operation, self.operation = self.operation, None
        now = time.monotonic_ns()
        self.next_request = max(self.next_request, now+40_000_000)
        elapsed = now-self.requested
        valid, ready = False, 0
        try:
            if success and 0 <= elapsed <= PLAYOUT_FEEDBACK_MAX_AGE_NS:
                timing = self.lib.pa_stream_get_timing_info(self.stream)
                latency, negative = C.c_uint64(), C.c_int()
                result = self.lib.pa_stream_get_latency(self.stream, C.byref(latency), C.byref(negative))
                if (self.lib.pa_stream_get_state(self.stream) == 2 and result == 0 and not negative.value
                        and timing and timing.contents.playing
                        and not timing.contents.write_index_corrupt and not timing.contents.read_index_corrupt
                        and timing.contents.write_index >= timing.contents.read_index):
                    valid = True
                    # Indices are PCM bytes (48 kHz, mono s16le). Exclude device
                    # latency and cap the smooth interpolator by actual server
                    # fill, then deduct the entire local timing request interval.
                    server_us = ((timing.contents.write_index-timing.contents.read_index)
                                 * 1_000_000 // (RATE*2))
                    ready = max(0, min(4_000_000, latency.value, server_us)-(elapsed+999)//1000)
            self.emit(valid, ready, now, elapsed)
        except Exception:
            self.emit(False, 0, now, max(0, elapsed))
        finally:
            if operation is not None:
                self.lib.pa_operation_unref(operation)

    def poll(self):
        now = time.monotonic_ns()
        if self.closed or self.broken or self.operation is not None or now < self.next_request:
            return
        self.requested = now
        self.next_request = now+40_000_000
        self.operation = self.lib.pa_stream_update_timing_info(self.stream, self.callback, None)
        if not self.operation:
            self.operation = None
            self.emit(False, 0, now, 0)

    def close(self):
        self.closed = True
        if self.operation is not None:
            self.lib.pa_operation_cancel(self.operation)
            self.lib.pa_operation_unref(self.operation)
            self.operation = None


def play(sink, *, feedback=False):
    trace = None
    if os.environ.get("ALTNET_AIR_TRACE") == "1":
        import runpy
        trace = runpy.run_path(str(Path(__file__).with_name("air_audio_trace.py")))["get_trace"]("player")
    lib = library()
    loop = lib.pa_mainloop_new()
    if not loop:
        raise RuntimeError("PulseAudio mainloop")
    ctx = stream = event = None

    def iterate():
        if lib.pa_mainloop_iterate(loop, 1, None) < 0:
            raise OSError("PulseAudio mainloop")

    def ready(state, target):
        while state() < target:
            iterate()
        if state() != target:
            raise OSError("PulseAudio connection")

    policy = Reserve()
    input_wait = InputWait()
    applied = SHORT
    pending = None
    retry_at = 0.0
    underrun = False
    had_underflow = applied_refill = pending_refill = False
    feedback_state = None

    pauses = PauseRecovery()
    trace_blocked = None
    trace_blocked_ns = 0

    def trace_state(stage):
        if trace is None:
            return
        try:
            attr = lib.pa_stream_get_buffer_attr(stream)
            timing = lib.pa_stream_get_timing_info(stream)
            latency, negative = C.c_uint64(), C.c_int()
            result = lib.pa_stream_get_latency(stream, C.byref(latency), C.byref(negative))
            info = timing.contents if timing else None
            trace.point(stage, values=(applied, pending or 0,
                attr.contents.tlength if attr else -1, attr.contents.prebuf if attr else -1,
                attr.contents.minreq if attr else -1, result, latency.value, negative.value,
                info.playing if info else -1, info.write_index if info else -1,
                info.read_index if info else -1, info.configured_sink_usec if info else -1,
                info.write_index_corrupt if info else -1, info.read_index_corrupt if info else -1), force=True)
        except Exception:
            trace.errors += 1

    @Notify
    def underflow(_stream, _user):
        nonlocal underrun
        underrun = True
        if feedback_state is not None:
            feedback_state.underflow()
        if trace is not None:
            trace_state("underflow")

    @Success
    def changed(_stream, success, _user):
        nonlocal applied, applied_refill, pending, retry_at
        if success:
            applied, applied_refill = pending, pending_refill
            attr = lib.pa_stream_get_buffer_attr(stream)
            if attr:
                report(lib.pa_stream_get_index(stream), applied, round(attr.contents.tlength / 96))
        else:
            retry_at = time.monotonic() + 2.0
        pending = None
        if trace is not None:
            trace_state("attributes")

    # pa_mainloop_iterate возвращается после события. Сами записи выполняются в одном месте.
    writable = Request(lambda *_: None)
    readable = IoCallback(lambda *_: None)
    try:
        api = lib.pa_mainloop_get_api(loop)
        ctx = lib.pa_context_new(api, b"AltNet Air")
        if not ctx or lib.pa_context_connect(ctx, None, 0, None) < 0:
            raise OSError("PulseAudio context")
        ready(lambda: lib.pa_context_get_state(ctx), 4)
        stream = lib.pa_stream_new(ctx, "Эфир".encode(), C.byref(SampleSpec(3, 48000, 1)), None)
        if not stream:
            raise OSError("PulseAudio stream")
        lib.pa_stream_set_write_callback(stream, writable, None)
        lib.pa_stream_set_underflow_callback(stream, underflow, None)
        if trace is not None:
            lib.pa_stream_set_started_callback.restype = None
            lib.pa_stream_set_started_callback.argtypes = [P, Notify, P]
            started = Notify(lambda *_: trace_state("started"))
            lib.pa_stream_set_started_callback(stream, started, None)
        if (
            lib.pa_stream_connect_playback(
                stream,
                os.fsencode(sink),
                C.byref(attributes(SHORT)),
                ADJUST_LATENCY | AUTO_TIMING_UPDATE | INTERPOLATE_TIMING,
                None,
                None,
            )
            < 0
        ):
            raise OSError("PulseAudio playback")
        ready(lambda: lib.pa_stream_get_state(stream), 2)
        if feedback:
            feedback_state = PulseFeedback(lib, stream)
        report(
            lib.pa_stream_get_index(stream),
            SHORT,
            round(lib.pa_stream_get_buffer_attr(stream).contents.tlength / 96),
        )
        if trace is not None:
            trace_state("attributes")
        os.set_blocking(0, False)
        event = api.contents.io_new(api, 0, 1, readable, None)
        if not event:
            raise OSError("PulseAudio input")
        record = bytearray()
        audio = b""
        while lib.pa_stream_get_state(stream) == 2:
            if feedback_state is not None:
                feedback_state.poll()
            if trace is not None:
                trace.poll()
            capacity = lib.pa_stream_writable_size(stream)
            if capacity == C.c_size_t(-1).value:
                raise OSError("PulseAudio size")
            if trace is not None:
                trace_now = time.monotonic_ns()
                if capacity < 2 or audio:
                    if trace_blocked is None:
                        trace_blocked = trace_now
                elif trace_blocked is not None:
                    trace_blocked_ns += trace_now - trace_blocked
                    trace_blocked = None
            if (capacity < 2 or audio) and input_wait.started is not None:
                input_wait.output_blocked(time.monotonic())
            if capacity >= 2 and not audio:
                try:
                    chunk = os.read(0, FRAME_BYTES + 1 - len(record))
                except BlockingIOError:
                    input_wait.unavailable(time.monotonic())
                    chunk = None
                if chunk == b"":
                    if record:
                        raise ValueError("Неполный аудиокадр")
                    return
                if chunk:
                    record.extend(chunk)
                    if len(record) < FRAME_BYTES + 1:
                        input_wait.unavailable(time.monotonic())
                if len(record) == FRAME_BYTES + 1:
                    flags = record[0]
                    if flags > 3:
                        raise ValueError("Неизвестный тип аудиокадра")
                    now = time.monotonic()
                    waited = input_wait.complete_record(now)
                    target = policy.observe(
                        now, video=bool(flags & 1), start=bool(flags & 2), underrun=underrun,
                        input_wait=waited
                    )
                    if trace is not None:
                        trace.point("record", values=(flags, round(waited * 1e9), trace_blocked_ns,
                            capacity, queued_frames(0), target, applied, int(underrun)))
                        trace_blocked_ns = 0
                    had_underflow = not (flags & 2) and (had_underflow or underrun)
                    underrun = False
                    refill = had_underflow and target == LONG
                    if (target, refill) != (applied, applied_refill) and pending is None and now >= retry_at:
                        pending, pending_refill = target, refill
                        if trace is not None:
                            trace_state("resize")
                        op = lib.pa_stream_set_buffer_attr(stream, C.byref(attributes(target, refill=refill)), changed, None)
                        if op:
                            lib.pa_operation_unref(op)
                        else:
                            pending = None
                            retry_at = now + 2.0
                    audio = bytes(record[1:])
                    if flags & 2 or not policy.recovering:
                        pauses.reset()
                    else:
                        lead_ms, target_ms = playback_budget(lib, stream, applied)
                        audio = pauses.recover(audio, 0, lead_ms=lead_ms, target_ms=target_ms)
                        if trace is not None and len(audio) != FRAME_BYTES:
                            trace.point("shorten", values=(FRAME_BYTES, len(audio)), force=True)
                    record.clear()
            if capacity >= 2 and audio:
                count = min(capacity & ~1, len(audio))
                if trace is not None:
                    trace_begin = time.monotonic_ns()
                if lib.pa_stream_write(stream, audio, count, None, 0, 0) < 0:
                    raise OSError("PulseAudio write")
                if trace is not None:
                    trace.point("write", begin=trace_begin, values=(count, capacity))
                audio = audio[count:]
                continue
            api.contents.io_enable(event, 1 if capacity >= 2 and not audio else 0)
            if trace is not None:
                trace_begin = time.monotonic_ns()
            iterate()
            if trace is not None:
                trace.point("iterate", begin=trace_begin, values=(capacity, len(audio), len(record)))
        raise OSError("PulseAudio stream ended")
    finally:
        if feedback_state is not None:
            feedback_state.close()
        if event:
            api.contents.io_free(event)
        if stream:
            lib.pa_stream_disconnect(stream)
            lib.pa_stream_unref(stream)
        if ctx:
            lib.pa_context_disconnect(ctx)
            lib.pa_context_unref(ctx)
        lib.pa_mainloop_free(loop)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--feedback":
        play(sys.argv[2], feedback=True)
    elif len(sys.argv) == 2:
        play(sys.argv[1])
    else:
        raise ValueError("Invalid player arguments")
