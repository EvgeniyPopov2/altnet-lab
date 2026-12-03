"""Явно включаемая локальная диагностика времени звука, без содержимого речи.

ALTNET_AIR_TRACE=1 + ALTNET_AIR_DIAGNOSTICS (owned 0700) разрешают запись.
SIGUSR2 просит checkpoint между измерительными окнами. Во время обычных
аудиоопераций хранится только ограниченный числовой журнал в памяти.
Времена monotonic сравнимы только внутри одного ядра, не между узлами WAN.
"""
import asyncio
import json
import math
import os
import signal
import stat
import time

LIMIT, FLOW_LIMIT, CHECKPOINT_LIMIT, DURATION_NS = 8192, 64, 16, 900_000_000_000
STAGES = {
    "capture": 1, "encode": 2, "send": 3, "drain": 4,
    "receive": 5, "decode": 6, "queued": 7, "dequeued": 8,
    "pipe": 9, "drop": 10, "link": 11, "pacing": 12,
    "loop": 13, "header": 14, "payload": 15, "unlink": 16, "record": 20, "write": 21, "underflow": 22,
    "started": 23, "attributes": 24, "resize": 25,
    "shorten": 26, "iterate": 27, "checkpoint": 30,
}
_instances = {}


class AudioTrace:
    """Одна роль/процесс; отказ диагностики не должен останавливать звук."""

    def __init__(self, role, directory):
        if role not in ("transport", "player") or not os.path.isabs(directory):
            raise ValueError("Invalid audio trace scope")
        self.fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(self.fd)
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise ValueError("Audio trace requires a private directory")
            if signal.getsignal(signal.SIGUSR2) not in (signal.SIG_DFL, signal.SIG_IGN):
                raise ValueError("Audio trace signal is already owned")
            self.role, self.pid = role, os.getpid()
            self.origin = time.monotonic_ns()
            self.wall = time.time_ns()
            self.events, self.counts, self.last, self.saved = [], {}, {}, {}
            self.flows = {}
            self.dropped = self.flow_overflow = self.errors = 0
            self.expired = self.requested = False
            self.checkpoints = []
            self.serial = 0
            self.window_start = self.origin
            self.previous_counts = {}
            self.previous_flow_overflow = 0
            self.checkpoint_quota = False
            self.owned_outputs = {}
            try:
                self.loop = asyncio.get_running_loop()
            except RuntimeError:
                self.loop = None
            self.basename = f"audio-trace-{role}-{self.pid}"
            self._write(self.basename + ".ready.json", {
                "schema": "altnet-audio-trace-ready-v1", "pid": self.pid,
                "role": role, "originNs": self.origin, "epochNs": self.wall,
            })
            self.old_signal = signal.signal(signal.SIGUSR2, self._signal)
            self.timer = self.loop.call_later(.02, self._heartbeat, time.monotonic_ns()) if self.loop else None
        except BaseException:
            if hasattr(self, "old_signal") and signal.getsignal(signal.SIGUSR2) == self._signal:
                signal.signal(signal.SIGUSR2, self.old_signal)
            os.close(self.fd)
            raise

    def _write(self, name, value):
        # dirfd закрепляет проверенный inode; ни symlink назначения, ни подмена
        # имени каталога не перенаправляют запись в пользовательские файлы.
        temporary = "." + self.basename + ".tmp"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        fd = os.open(temporary, flags, 0o600, dir_fd=self.fd)
        try:
            created = os.fstat(fd)
            with os.fdopen(fd, "w", encoding="utf-8") as output:
                json.dump(value, output, separators=(",", ":"), allow_nan=False)
                output.flush()
                os.fsync(output.fileno())
            try:
                destination = os.stat(name, dir_fd=self.fd, follow_symlinks=False)
            except FileNotFoundError:
                destination = None
            if destination is not None and (not stat.S_ISREG(destination.st_mode)
                    or destination.st_uid != os.geteuid() or destination.st_nlink != 1
                    or destination.st_mode & 0o077
                    or self.owned_outputs.get(name) != (destination.st_dev, destination.st_ino)):
                raise ValueError("Unexpected audio trace destination")
            if destination is None and name in self.owned_outputs:
                raise ValueError("Audio trace destination was removed")
            os.replace(temporary, name, src_dir_fd=self.fd, dst_dir_fd=self.fd)
            self.owned_outputs[name] = (created.st_dev, created.st_ino)
            os.fsync(self.fd)
        finally:
            try:
                os.unlink(temporary, dir_fd=self.fd)
            except FileNotFoundError:
                pass

    def flow(self, owner):
        found = self.flows.get(id(owner))
        if found is not None:
            return found[1]
        if len(self.flows) >= FLOW_LIMIT:
            self.flow_overflow += 1
            return 0
        number = len(self.flows) + 1
        self.flows[id(owner)] = (owner, number)  # Не допускаем повторное использование id.
        return number

    def point(self, stage, flow=0, *, begin=0, values=(), force=False):
        try:
            now = time.monotonic_ns()
            if now - self.origin > DURATION_NS:
                self.expired = True
                return
            code = STAGES[stage]
            if (type(flow) is not int or not 0 <= flow <= FLOW_LIMIT
                    or len(values) > 16 or any(type(v) not in (int, float, bool)
                    or not math.isfinite(v) for v in values)):
                raise ValueError("Non-numeric audio trace")
            key = (code, flow)
            count = self.counts.get(key, 0) + 1
            self.counts[key] = count
            previous = self.last.get(key, now)
            self.last[key] = now
            gap, duration = now - previous, now - begin if begin else 0
            if not (force or count <= 3 or gap >= 50_000_000 or duration >= 50_000_000
                    or now - self.saved.get(key, self.origin) >= 1_000_000_000):
                return
            if len(self.events) >= LIMIT:
                self.dropped += 1
                return
            self.events.append([now, code, flow, count, gap, duration, *values])
            self.saved[key] = now
        except Exception:
            self.errors += 1

    def _heartbeat(self, previous):
        now = time.monotonic_ns()
        self.point("loop", begin=previous)
        if not self.expired:
            self.timer = self.loop.call_later(.02, self._heartbeat, now)

    def _signal(self, *_):
        if not self.requested:
            self.requested = True
            if self.loop is not None:
                self.loop.call_soon(self.poll)

    def poll(self):
        """Синхронный player вызывает это только на границе native mainloop."""
        if not self.requested:
            return
        self.requested = False
        if self.serial >= CHECKPOINT_LIMIT:
            self.checkpoint_quota = True
            return
        begin = time.monotonic_ns()
        successful = False
        try:
            self.serial += 1
            report = {
                "schema": "altnet-audio-trace-v1", "role": self.role, "pid": self.pid,
                "originNs": self.origin, "epochNs": self.wall, "throughNs": begin,
                "serial": self.serial, "events": self.events,
                "counts": [[*k, v] for k, v in self.counts.items()], "stages": STAGES,
                "windowStartNs": self.window_start, "windowEndNs": begin,
                "previousCounts": [[*k, v] for k, v in self.previous_counts.items()],
                "dropped": self.dropped, "flowOverflow": self.flow_overflow,
                "windowFlowOverflow": self.flow_overflow - self.previous_flow_overflow,
                "errors": self.errors, "expired": self.expired,
                "checkpoints": list(self.checkpoints), "limit": LIMIT,
                "checkpointLimit": CHECKPOINT_LIMIT,
            }
            self._write(f"{self.basename}.{self.serial:04d}.json", report)
            successful = True
        except Exception:
            self.errors += 1
        finally:
            end = time.monotonic_ns()
            self.checkpoints.append([self.serial, begin, end, int(successful)])
            if successful:
                # Сначала durable atomic JSON, только затем освобождаем окно.
                self.events.clear()
                self.dropped = self.errors = 0
                self.window_start = end
                self.previous_counts = dict(self.counts)
                self.previous_flow_overflow = self.flow_overflow
            try:
                self._write(self.basename + ".checkpoints.json", {
                    "schema": "altnet-audio-trace-checkpoints-v1", "pid": self.pid,
                    "checkpoints": self.checkpoints, "checkpointLimit": CHECKPOINT_LIMIT,
                    "indexWriteCostIncluded": False,
                })
            except Exception:
                self.errors += 1
            self.point("checkpoint", begin=begin, force=True)


def get_trace(role):
    if os.environ.get("ALTNET_AIR_TRACE") != "1":
        return None
    if role not in _instances:
        try:
            _instances[role] = AudioTrace(role, os.environ.get("ALTNET_AIR_DIAGNOSTICS", ""))
        except Exception:
            _instances[role] = None
    return _instances[role]
