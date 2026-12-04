"""Experimental owned audio worker. No backend selection or automatic download.

One client belongs to one Session. A reviewed local backend entrypoint must
call serve(factory): construction happens in the child before READY. The
backend supplies normalized float samples with its declared causal delay.
No model or UI preset is selected by this module.
"""
import asyncio
import math
import os
import struct
import sys
import time

SAMPLES = 960
PCM_BYTES = SAMPLES * 2
FLOAT_BYTES = SAMPLES * 4
HEADER = struct.Struct('!4sQQI')
READY = struct.Struct('!4sI')


def require(value):
    if not value:
        raise ValueError('Invalid audio worker protocol')


class NoiseWorker:
    def __init__(self, command, *, delay_samples, deadline=.020,
                 startup_timeout=5., spawn=asyncio.create_subprocess_exec):
        require(isinstance(command, (list, tuple)) and command
                and all(isinstance(s, str) and s for s in command))
        require(type(delay_samples) is int and 0 <= delay_samples <= 5760)
        require(type(deadline) in (float, int) and math.isfinite(deadline) and 0 < deadline <= .020)
        require(type(startup_timeout) in (float, int) and 0 < startup_timeout <= 5.)
        self.command, self.delay_samples = tuple(command), delay_samples
        self.deadline, self.startup_timeout, self.spawn = deadline, startup_timeout, spawn
        self.process_handle = self.spawn_task = self.start_task = self.reap_task = self.close_task = None
        self.closed = self.failed = self.ready = self.busy = False
        self.generation, self.sequence = 0, 0
        self.reason = 'not-started'
        self.reset()

    def reset(self):
        # Revocation is synchronous. Late work cannot cross this generation.
        self.generation += 1
        self.dry = bytes(self.delay_samples * 2)

    def status(self):
        return {'ready': self.ready, 'failed': self.failed, 'closed': self.closed,
                'reason': self.reason, 'delaySamples': self.delay_samples,
                'ownedProcessPending': self.process_handle is not None
                    or (self.spawn_task is not None and not self.spawn_task.done())}

    async def _reap(self, process):
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        await asyncio.wait_for(process.wait(), 1.)
        if process.stdin is not None:
            process.stdin.close()
        if self.process_handle is process:
            self.process_handle = None

    def _retire(self, reason):
        self.failed, self.ready, self.reason = True, False, reason
        process = self.process_handle
        if process is not None and self.reap_task is None:
            # Stop the owned child immediately; reaping never holds audio IPC.
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
            self.reap_task = asyncio.create_task(self._reap(process))
            self.reap_task.add_done_callback(lambda task: None if task.cancelled() else task.exception())

    async def _start(self):
        began = time.monotonic()
        try:
            self.spawn_task = asyncio.create_task(self.spawn(*self.command, str(os.getpid()), stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                limit=8192))
            try:
                process = await asyncio.wait_for(asyncio.shield(self.spawn_task), self.startup_timeout)
            except asyncio.TimeoutError:
                # Never cancel and forget a spawn that could still produce a PID.
                self.failed, self.reason = True, 'spawn-timeout'
                self.reap_task = asyncio.create_task(self._late_spawn())
                self.reap_task.add_done_callback(lambda task: None if task.cancelled() else task.exception())
                return False
            self.process_handle = process
            if self.closed:
                self._retire('closed-during-start')
                return False
            remaining = self.startup_timeout - (time.monotonic()-began)
            if remaining <= 0:
                raise asyncio.TimeoutError
            packet = await asyncio.wait_for(process.stdout.readexactly(READY.size), remaining)
            magic, delay = READY.unpack(packet)
            require(magic == b'ANR1' and delay == self.delay_samples)
            if self.closed:
                self._retire('closed-during-start')
                return False
            self.ready, self.reason = True, 'ready'
            return True
        except (OSError, ValueError, asyncio.TimeoutError, asyncio.IncompleteReadError):
            self._retire('startup-failed')
            return False

    async def _late_spawn(self):
        try:
            process = await asyncio.shield(self.spawn_task)
        except OSError:
            return
        self.process_handle = process
        await self._reap(process)

    async def preload(self):
        if self.closed or self.failed:
            return False
        if self.start_task is None:
            self.start_task = asyncio.create_task(self._start())
        try:
            return await asyncio.shield(self.start_task)
        except asyncio.CancelledError:
            # Retain startup ownership even if subprocess creation completes late.
            await self.close()
            raise

    async def process(self, pcm):
        require(type(pcm) is bytes and len(pcm) == PCM_BYTES)
        if self.closed:
            return None
        if self.busy:
            raise RuntimeError('One audio record may be in flight')
        joined = self.dry + pcm
        fallback, self.dry = joined[:PCM_BYTES], joined[PCM_BYTES:]
        if not self.ready or self.failed:
            return fallback
        generation = self.generation
        self.sequence += 1
        sequence = self.sequence
        process = self.process_handle
        self.busy = True
        began = time.monotonic()

        async def exchange():
            process.stdin.write(HEADER.pack(b'ANI1', generation, sequence, SAMPLES) + pcm)
            await process.stdin.drain()
            header = await process.stdout.readexactly(HEADER.size)
            magic, returned_generation, returned_sequence, size = HEADER.unpack(header)
            require((magic, returned_generation, returned_sequence, size)
                    == (b'ANO1', generation, sequence, SAMPLES))
            raw = await process.stdout.readexactly(FLOAT_BYTES)
            values = struct.unpack('<960f', raw)
            require(all(math.isfinite(x) and -1. <= x <= 32767/32768 for x in values))
            # Reject saturation rather than hiding it with a limiter.
            return struct.pack('<960h', *(round(x*32768) for x in values))

        try:
            result = await asyncio.wait_for(exchange(), self.deadline)
            if time.monotonic()-began > self.deadline:
                raise asyncio.TimeoutError
        except asyncio.CancelledError:
            self._retire('cancelled-record')
            raise
        except (OSError, ValueError, asyncio.TimeoutError, asyncio.IncompleteReadError, struct.error):
            self._retire('record-failed')
            result = fallback
        finally:
            self.busy = False
        return result if not self.closed and generation == self.generation else None

    async def _close(self):
        self._retire('closed')
        if self.start_task is not None:
            await asyncio.shield(self.start_task)
        self._retire('closed')
        if self.reap_task is not None:
            # A stalled OS spawn is not claimed as cleaned up. Ownership remains
            # with the retained late-spawn reaper even when this wait fails.
            await asyncio.wait_for(asyncio.shield(self.reap_task), 1.)

    async def close(self):
        self.closed = True
        self.ready = False
        self.reset()
        if self.close_task is None:
            self.close_task = asyncio.create_task(self._close())
        # Cancellation of one waiter must not detach the owned child/reaper.
        await asyncio.shield(self.close_task)


def read_exact(stream, size):
    result = bytearray()
    while len(result) < size:
        part = stream.read(size-len(result))
        if not part:
            if not result:
                return None
            raise EOFError('Partial audio record')
        result.extend(part)
    return bytes(result)


def parent_lifetime(parent_pid):
    require(type(parent_pid) is int and parent_pid > 1 and os.getppid() == parent_pid)
    if sys.platform.startswith('linux'):
        import ctypes
        import signal
        # Production Linux child must also die if the owner exits abruptly.
        require(ctypes.CDLL(None).prctl(1, signal.SIGKILL, 0, 0, 0) == 0)
        require(os.getppid() == parent_pid)


def serve(factory, parent_pid, input_stream=None, output_stream=None):
    """Called by a reviewed, offline local backend executable; no plugin loader."""
    parent_lifetime(parent_pid)
    incoming = input_stream if input_stream is not None else sys.stdin.buffer
    outgoing = output_stream if output_stream is not None else sys.stdout.buffer
    backend = factory()  # Loading and any model initialization stay in the child.
    try:
        require(type(backend.delay_samples) is int and 0 <= backend.delay_samples <= 5760)
        outgoing.write(READY.pack(b'ANR1', backend.delay_samples)); outgoing.flush()
        last_generation, last_sequence = None, 0
        while True:
            raw = read_exact(incoming, HEADER.size)
            if raw is None:
                return
            magic, generation, sequence, size = HEADER.unpack(raw)
            require(magic == b'ANI1' and size == SAMPLES and sequence > last_sequence
                and generation > 0 and (last_generation is None or generation >= last_generation))
            pcm = read_exact(incoming, PCM_BYTES)
            require(pcm is not None)
            if generation != last_generation:
                backend.reset()
            values = backend.process(pcm)
            require(len(values) == SAMPLES)
            require(all(math.isfinite(x) and -1. <= x <= 32767/32768 for x in values))
            outgoing.write(HEADER.pack(b'ANO1', generation, sequence, SAMPLES)
                + struct.pack('<960f', *values))
            outgoing.flush()
            last_generation, last_sequence = generation, sequence
    finally:
        backend.close()
