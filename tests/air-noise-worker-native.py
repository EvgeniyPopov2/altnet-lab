"""Explicit Linux-only subprocess/pipe regression, synthetic PCM and no model."""
import argparse
import asyncio
import ctypes
import hashlib
import io
import json
import os
from pathlib import Path
import runpy
import signal
import struct
import sys
import time
import unittest

HERE = Path(__file__).resolve().parent
SELF = Path(__file__).resolve()
HELPER = HERE/'fixtures/noise-worker-candidate/air_noise_worker.py'
HELPER_SHA = 'bfa59c20c107175cda0bdcb6692167a8ebd43e11292dd7ee7de95124078d9d21'
VOICE_SHA = '4108459c72c4f90c0ebc4145e001b063c464a974bd6d2a9b1d03921da4e419eb'
EXECUTE = '--execute' in sys.argv and sys.platform.startswith('linux')
EVIDENCE = {}
API = None
IPC_DEADLINE_SECONDS = .020
SCHEDULER_TOLERANCE_SECONDS = .030
EXPECTED_EVIDENCE = {'echo','failureModes','stoppedChildDelayedReap','loadDeadline','cancel','offMusic','parentDeath'}


async def measured_process(worker, frame):
    began = time.monotonic()
    result = await worker.process(frame)
    elapsed = time.monotonic()-began
    # This is an observed test bound, not an increase to the worker's 20ms IPC deadline.
    if elapsed > IPC_DEADLINE_SECONDS+SCHEDULER_TOLERANCE_SECONDS:
        raise AssertionError(f'Audio return delayed {elapsed:.6f}s')
    return result, elapsed


def technical_passed(result, evidence):
    return (result.wasSuccessful() and result.testsRun == 7 and not result.skipped
            and set(evidence) == EXPECTED_EVIDENCE)


class LocalContracts(unittest.IsolatedAsyncioTestCase):
    async def test_real_elapsed_guard_rejects_slow_return(self):
        class Slow:
            async def process(self, frame):
                await asyncio.sleep(.070)
                return frame
        with self.assertRaisesRegex(AssertionError, 'Audio return delayed'):
            await measured_process(Slow(), bytes(1920))

    async def test_quick_return_retains_bytes_and_measured_time(self):
        class Quick:
            async def process(self, frame): return frame
        frame = pcm(0)
        actual, elapsed = await measured_process(Quick(), frame)
        self.assertIs(actual, frame)
        self.assertGreaterEqual(elapsed, 0.)
        self.assertLess(elapsed, .010)

    async def test_incomplete_or_skipped_native_run_never_claims_pass(self):
        result = unittest.TestResult(); result.testsRun = 7
        evidence = dict.fromkeys(EXPECTED_EVIDENCE, {})
        self.assertTrue(technical_passed(result, evidence))
        for field in EXPECTED_EVIDENCE:
            missing = dict(evidence); missing.pop(field)
            self.assertFalse(technical_passed(result, missing))
        result.skipped.append(('native','not executed'))
        self.assertFalse(technical_passed(result, evidence))
        result.skipped.clear(); result.testsRun = 6
        self.assertFalse(technical_passed(result, evidence))

    async def test_pinned_sources_and_sample_delay_backend(self):
        api = load_api()
        self.assertEqual(api['PCM_BYTES'], 1920)
        backend = Backend('echo')
        source = [pcm(i) for i in range(10)]
        output = [struct.pack('<960h', *(round(v*32768) for v in backend.process(frame))) for frame in source]
        self.assertEqual(b''.join(output), (bytes(4800)+b''.join(source))[:10*1920])


def sha(path): return hashlib.sha256(path.read_bytes()).hexdigest()


def load_api():
    assert sha(HELPER) == HELPER_SHA
    assert sha(HELPER.with_name('voice_transport.py')) == VOICE_SHA
    return runpy.run_path(str(HELPER))


def pcm(index):
    return struct.pack('<960h', *[((index*960+j)*17)%24000-12000 for j in range(960)])


class Backend:
    """Known sample delay only; deliberately no denoiser or neural inference."""
    delay_samples = 2400

    def __init__(self, mode):
        self.mode, self.count = mode, 0
        if mode == 'load-hang': time.sleep(120)
        self.reset()

    def reset(self): self.buffer = bytes(self.delay_samples*2)

    def process(self, frame):
        self.count += 1
        if self.count == 5:
            if self.mode == 'hang': time.sleep(120)
            if self.mode == 'late': time.sleep(.100)
            if self.mode == 'eof': raise SystemExit(4)
            if self.mode == 'nan': return [float('nan')]*960
        joined = self.buffer+frame
        out, self.buffer = joined[:1920], joined[1920:]
        return [v/32768 for v in struct.unpack('<960h', out)]

    def close(self): pass


def child(mode, parent):
    assert sys.platform.startswith('linux') and mode in ('echo','hang','late','eof','nan','load-hang')
    load_api()['serve'](lambda:Backend(mode), int(parent))


def identity(pid):
    # PID is obtained from our own supervisor, never from process discovery.
    parts = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()
    return {'pid': pid, 'state': parts[0], 'parent': int(parts[1]), 'startTicks': int(parts[19])}


async def supervisor(parent_pid):
    api = load_api()
    api['parent_lifetime'](int(parent_pid))
    worker = api['NoiseWorker']([sys.executable,'-IB',str(SELF),'--child','echo'], delay_samples=2400)
    assert await worker.preload()
    process = worker.process_handle
    row = identity(process.pid)
    assert row['parent'] == os.getpid()
    print(json.dumps(row), flush=True)
    await asyncio.Event().wait()  # Test owner kills us to exercise PDEATHSIG.


@unittest.skipUnless(EXECUTE, 'Use --execute on isolated Linux; default does not spawn')
class NativeWorker(unittest.IsolatedAsyncioTestCase):
    async def open_worker(self, mode='echo', **kwargs):
        worker = API['NoiseWorker']([sys.executable,'-IB',str(SELF),'--child',mode], delay_samples=2400, **kwargs)
        self.addAsyncCleanup(worker.close)
        self.assertTrue(await worker.preload())
        process = worker.process_handle
        self.assertEqual(identity(process.pid)['parent'], os.getpid())
        return worker, process

    async def assert_reaped(self, worker, process):
        await worker.close()
        self.assertIsNotNone(process.returncode)
        self.assertIsNone(worker.process_handle)
        self.assertFalse(Path(f'/proc/{process.pid}').exists())
        self.assertFalse(worker.status()['ownedProcessPending'])

    async def test_real_pipe_echo_50ms_alignment_and_single_process(self):
        worker, process = await self.open_worker()
        source = [pcm(i) for i in range(20)]
        output = []; elapsed = []
        for frame in source:
            value, seconds = await measured_process(worker, frame)
            output.append(value); elapsed.append(seconds)
            self.assertFalse(worker.failed, 'Real 20ms IPC deadline exceeded on echo')
            self.assertIs(worker.process_handle, process)
            await asyncio.sleep(.020)
        expected = (bytes(4800)+b''.join(source))[:20*1920]
        self.assertEqual(b''.join(output), expected)
        await self.assert_reaped(worker, process)
        EVIDENCE['echo'] = {'records':20, 'delaySamples':2400, 'exactSamples':True,
            'outputSha256':hashlib.sha256(expected).hexdigest(), 'singleProcess':True, 'reaped':True,
            'processSeconds':elapsed, 'maxProcessSeconds':max(elapsed)}

    async def test_hang_eof_late_nan_preserve_continuous_aligned_dry(self):
        evidence = {}
        for mode in ('hang','eof','late','nan'):
            worker, process = await self.open_worker(mode)
            source = [pcm(i) for i in range(12)]
            output = []; elapsed = []
            for i, frame in enumerate(source):
                value, seconds = await measured_process(worker, frame)
                output.append(value); elapsed.append(seconds)
                if i < 4: self.assertFalse(worker.failed)
            expected = (bytes(4800)+b''.join(source))[:12*1920]
            self.assertEqual(b''.join(output), expected)
            self.assertTrue(worker.failed)
            self.assertEqual(worker.sequence, 5)
            await self.assert_reaped(worker, process)
            evidence[mode] = {'records':12, 'processedBeforeFailure':4,
                'fallbackContinuousSamples':True, 'reaped':True, 'returnCode':process.returncode,
                'outputSha256':hashlib.sha256(expected).hexdigest(), 'processSeconds':elapsed,
                'failureProcessSeconds':elapsed[4], 'maxProcessSeconds':max(elapsed)}
        EVIDENCE['failureModes'] = evidence

    async def test_stopped_child_dry_returns_before_delayed_real_reap(self):
        worker, process = await self.open_worker()
        source = [pcm(i) for i in range(20)]; output = []; elapsed = []
        for frame in source[:4]:
            value, seconds = await measured_process(worker, frame)
            output.append(value); elapsed.append(seconds)
        self.assertFalse(worker.failed)
        # Stop only our child. Delay its real wait() as a controlled cleanup
        # scheduler stall; stdout/stdin, SIGKILL and OS reaping remain real.
        process.send_signal(signal.SIGSTOP)
        stop_deadline = time.monotonic()+1.
        while identity(process.pid)['state'] not in ('T', 't'):
            self.assertLess(time.monotonic(), stop_deadline)
            await asyncio.sleep(.001)
        original_wait = process.wait
        entered_wait = asyncio.Event(); release_wait = asyncio.Event()
        async def delayed_wait():
            entered_wait.set()
            await release_wait.wait()
            return await original_wait()
        process.wait = delayed_wait
        try:
            value, seconds = await measured_process(worker, source[4])
            output.append(value); elapsed.append(seconds)
            self.assertTrue(worker.failed)
            await asyncio.wait_for(entered_wait.wait(), .100)
            self.assertFalse(worker.reap_task.done())
            self.assertIs(worker.process_handle, process)
            self.assertFalse(await worker.preload(), 'Failed worker must not restart before cleanup')
            # Keep the reaper waiting for >250ms while subsequent audio proceeds.
            hold_began = time.monotonic()
            for frame in source[5:]:
                value, seconds = await measured_process(worker, frame)
                output.append(value); elapsed.append(seconds)
                self.assertLess(seconds, .010, 'Ready dry fallback blocked on cleanup')
                self.assertFalse(worker.reap_task.done())
                self.assertIs(worker.process_handle, process)
                await asyncio.sleep(.020)
            held = time.monotonic()-hold_began
            self.assertGreaterEqual(held, .250)
            self.assertEqual(worker.sequence, 5)
            expected = (bytes(4800)+b''.join(source))[:20*1920]
            self.assertEqual(b''.join(output), expected)
        finally:
            release_wait.set()
            await self.assert_reaped(worker, process)
        EVIDENCE['stoppedChildDelayedReap'] = {'records':20,'singleProcess':True,
            'realPipes':True,'childStopped':True,'cleanupWaitHeldSeconds':held,
            'ipcDeadlineSeconds':IPC_DEADLINE_SECONDS,'testSchedulerToleranceSeconds':SCHEDULER_TOLERANCE_SECONDS,
            'processSeconds':elapsed,'timeoutReturnSeconds':elapsed[4],
            'subsequentDryMaxSeconds':max(elapsed[5:]),'exactContinuousSamples':True,'reaped':True,
            'outputSha256':hashlib.sha256(expected).hexdigest()}

    async def test_preload_hang_has_deadline_and_real_child_is_reaped(self):
        worker = API['NoiseWorker']([sys.executable,'-IB',str(SELF),'--child','load-hang'],
            delay_samples=2400, startup_timeout=.250)
        self.addAsyncCleanup(worker.close)
        began = time.monotonic()
        self.assertFalse(await worker.preload())
        process = worker.process_handle
        await worker.close()
        elapsed = time.monotonic()-began
        self.assertLess(elapsed, 2.)
        self.assertFalse(worker.status()['ownedProcessPending'])
        if process is not None:
            self.assertIsNotNone(process.returncode)
            self.assertFalse(Path(f'/proc/{process.pid}').exists())
        EVIDENCE['loadDeadline'] = {'elapsedSeconds':elapsed, 'failed':True, 'reaped':True}

    async def test_actual_process_cancellation_and_reset_revoke_pending_record(self):
        worker, process = await self.open_worker('hang')
        for i in range(4): await worker.process(pcm(i))
        pending = asyncio.create_task(worker.process(pcm(4)))
        await asyncio.sleep(.005)
        self.assertTrue(worker.busy)
        worker.reset(); pending.cancel()
        with self.assertRaises(asyncio.CancelledError): await pending
        await self.assert_reaped(worker, process)
        EVIDENCE['cancel'] = {'pendingRevoked':True, 'reaped':True}

    async def test_off_music_actual_session_path_has_exact_bytes_no_worker_records(self):
        worker, process = await self.open_worker()
        module = runpy.run_path(str(HERE/'air-noise-worker.py'))
        session = module['classes']()['Session']()
        device = object(); session.devices = device; session.noise_worker = worker
        for mode in ('off','music'):
            session.noise.configure(mode)
            for i in range(8):
                frame = pcm(i)
                self.assertIs(await session.filter_microphone(frame, device), frame)
        self.assertEqual(worker.sequence, 0)
        await session.leave()
        self.assertIsNotNone(process.returncode)
        self.assertFalse(Path(f'/proc/{process.pid}').exists())
        EVIDENCE['offMusic'] = {'records':16, 'exactBytes':True, 'ipcAudioRecords':0, 'leaveReaped':True}

    async def test_parent_death_kills_and_test_subreaper_reaps_exact_owned_child(self):
        # Adopt only this test process's orphan descendants so the test itself
        # can reap its known child instead of leaving a zombie with PID1.
        lib = ctypes.CDLL(None, use_errno=True)
        old = ctypes.c_int()
        self.assertEqual(lib.prctl(37, ctypes.byref(old), 0, 0, 0), 0)  # PR_GET_CHILD_SUBREAPER
        self.assertEqual(lib.prctl(36, 1, 0, 0, 0), 0)  # PR_SET_CHILD_SUBREAPER
        owner = None; child_pid = None; child_fd = None; reaped = False
        try:
            owner = await asyncio.create_subprocess_exec(sys.executable,'-IB',str(SELF),'--supervisor',str(os.getpid()),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, limit=4096)
            line = await asyncio.wait_for(owner.stdout.readline(), 5.)
            self.assertLessEqual(len(line), 1024)
            row = json.loads(line); child_pid = row['pid']
            self.assertEqual(row['parent'], owner.pid)
            self.assertEqual(identity(child_pid)['startTicks'], row['startTicks'])
            command = Path(f'/proc/{child_pid}/cmdline').read_bytes().split(b'\0')
            self.assertIn(str(SELF).encode(), command); self.assertIn(b'--child', command)
            child_fd = os.pidfd_open(child_pid)
            owner.kill(); await asyncio.wait_for(owner.wait(), 2.)
            deadline = time.monotonic()+2.
            while time.monotonic() < deadline:
                pid, status = os.waitpid(child_pid, os.WNOHANG)
                if pid:
                    reaped = True
                    self.assertTrue(os.WIFSIGNALED(status))
                    self.assertEqual(os.WTERMSIG(status), signal.SIGKILL)
                    break
                await asyncio.sleep(.010)
            self.assertTrue(reaped, 'Owned worker survived parent death')
            self.assertFalse(Path(f'/proc/{child_pid}').exists())
            EVIDENCE['parentDeath'] = {'kernelSigkill':True, 'pidfdIdentityProtected':True,
                'exactOwnedGrandchildReaped':True}
        finally:
            if owner is not None and owner.returncode is None:
                owner.kill(); await owner.wait()
            if child_fd is not None:
                if not reaped:
                    try: signal.pidfd_send_signal(child_fd, signal.SIGKILL)
                    except ProcessLookupError: pass
                os.close(child_fd)
            if child_pid is not None and not reaped:
                deadline = time.monotonic()+2.
                while time.monotonic() < deadline:
                    try: pid, _ = os.waitpid(child_pid, os.WNOHANG)
                    except ChildProcessError: break
                    if pid: break
                    await asyncio.sleep(.010)
            self.assertEqual(lib.prctl(36, old.value, 0, 0, 0), 0)
            if 'parentDeath' in EVIDENCE:
                EVIDENCE['parentDeath']['subreaperRestored'] = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--self-test', action='store_true')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    assert not (args.execute and args.self_test)
    if args.self_test:
        result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(LocalContracts))
        raise SystemExit(0 if result.wasSuccessful() else 1)
    if not args.execute:
        print(json.dumps({'status':'prepared-not-executed','realSubprocess':False,'modelUsed':False}))
        return
    assert sys.platform.startswith('linux') and args.output is not None
    assert not args.output.exists()
    os.umask(0o077); args.output.mkdir(parents=True, mode=0o700)
    global API
    API = load_api()
    began = time.monotonic()
    log = io.StringIO()
    result = unittest.TextTestRunner(stream=log, verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(NativeWorker))
    text = log.getvalue(); assert len(text.encode()) <= 32768
    passed = technical_passed(result, EVIDENCE)
    report = {'schema':'altnet-noise-worker-native-v1','technicalPassed':passed,
        'acceptedAudioQuality':False,'modelUsed':False,'microphoneUsed':False,'networkUsed':False,
        'testsRun':result.testsRun,'failures':len(result.failures),'errors':len(result.errors),'skipped':len(result.skipped),
        'elapsedSeconds':time.monotonic()-began,'helperSha256':sha(HELPER),
        'candidateVoiceSha256':sha(HELPER.with_name('voice_transport.py')),'evidence':EVIDENCE,
        'limitation':'Synthetic sample-delay backend only; no real denoiser, acoustic acceptance or target-device load claim.'}
    payload = json.dumps(report,indent=2,allow_nan=False)+'\n'
    assert len(payload.encode()) <= 32768
    (args.output/'report.json').write_text(payload,encoding='utf-8')
    (args.output/'tests.txt').write_text(text,encoding='utf-8')
    print(json.dumps({'technicalPassed':passed,'testsRun':result.testsRun,'modelUsed':False}))
    raise SystemExit(0 if passed else 1)


if __name__ == '__main__':
    if len(sys.argv) == 4 and sys.argv[1] == '--child': child(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 3 and sys.argv[1] == '--supervisor': asyncio.run(supervisor(sys.argv[2]))
    else: main()
