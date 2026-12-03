"""Pure actual-code protocol, accounting and lifecycle regressions; no Pulse server."""
import asyncio
import ast
import copy
import ctypes as C
import importlib.util
import math
from pathlib import Path
import runpy
import stat
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1] / 'browser/tor-browser/linux'


def load(name):
    spec = importlib.util.spec_from_file_location('feedback_' + name, ROOT / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    with patch('ctypes.CDLL', return_value=Mock()):
        spec.loader.exec_module(module)
    return module


voice, player = load('voice_transport'), load('air_playout')


def record(*, flags=1, seq=1, stamp=10_000_000_000, ready=500_000,
           underflow=0, count=0, timing=10_000_000, magic=b'APF1'):
    return voice.PLAYOUT_FEEDBACK.pack(magic, flags, seq, stamp, ready, underflow, count, timing)


class Accounting(unittest.TestCase):
    def state(self, **kw):
        result = voice.PlayerFeedback()
        result.feed(record(**kw), kw.get('stamp', 10_000_000_000))
        return result

    def test_exact_record_layout_and_constant_bound(self):
        self.assertEqual(voice.PLAYOUT_FEEDBACK.format, player.PLAYOUT_FEEDBACK.format)
        self.assertEqual(voice.PLAYOUT_FEEDBACK.size, 56)
        self.assertEqual(voice.PLAYOUT_FEEDBACK_MAX_AGE_NS, 200_000_000)
        self.assertEqual(player.PLAYOUT_FEEDBACK_MAX_AGE_NS, 200_000_000)

    def test_actual_ready_decay_plus_only_parent_unwritten_full_frames(self):
        value = self.state()
        self.assertEqual(value.reserve_ms(9., 200, 10.05), 650)
        reserve = voice.PlayoutReserve(lambda start, queue, now: value.reserve_ms(start, queue, now))
        reserve.started = True; reserve.started_at = 9.
        reserve.runs[0] = 10
        reserve.output_until = 1000000.; reserve.gap_until = 1000000.
        self.assertEqual(reserve.feedback_ms(10.05), 650)
        # Neither the parent's huge prediction nor its false cooldown contributes.
        reserve.output_until = 0.
        self.assertEqual(reserve.feedback_ms(10.05), 650)

    def test_invalid_fresh_report_does_not_fall_back_to_large_parent_prediction(self):
        value = self.state(flags=0, ready=0)
        reserve = voice.PlayoutReserve(value.reserve_ms)
        reserve.started = True; reserve.started_at = 9.;reserve.output_until = 1000.;reserve.runs[0] = 42
        self.assertEqual(reserve.feedback_ms(10.01), 0)

    def test_freshness_includes_native_update_age_and_no_future_clock(self):
        value = self.state(timing=150_000_000)
        self.assertGreater(value.reserve_ms(9., 100, 10.05), 0)
        self.assertEqual(value.reserve_ms(9., 100, 10.050000001), 0)
        self.assertEqual(value.reserve_ms(9., 100, 9.99), 0)
        for now in (float('nan'), float('inf'), -1):
            self.assertEqual(value.reserve_ms(9., 100, now), 0)

    def test_current_run_underflow_remains_zero_for_two_seconds(self):
        value = self.state(underflow=9_500_000_000, count=1)
        self.assertEqual(value.reserve_ms(9., 840, 10.01), 0)
        value.feed(record(seq=2, stamp=11_500_000_000, underflow=9_500_000_000, count=1), 11_500_000_000)
        self.assertEqual(value.reserve_ms(9., 100, 11.5), 600)
        # Previous speech's underrun cannot poison a genuinely new start epoch.
        self.assertGreater(value.reserve_ms(10., 100, 11.5), 0)

    def test_mute_and_start_reset_actual_epoch_and_preserve_legacy(self):
        reserve = voice.PlayoutReserve()
        reserve.queued(b'a');reserve.taking(b'a');reserve.submitted(1.)
        self.assertEqual(reserve.started_at, 1.)
        reserve.queued(b'');reserve.taking(b'')
        self.assertEqual(reserve.started_at, 0.)
        self.assertIsNone(reserve.feedback_ms(2.))
        reserve.queued(b'b');reserve.taking(b'b');reserve.submitted(2.)
        self.assertEqual(reserve.started_at, 2.)
        reserve.submitted(2.5)
        self.assertEqual(reserve.feedback_ms(2.5), 0)  # Legacy 2s parent cooldown.

    def test_whole_frame_queue_only_and_total_clamp(self):
        value = self.state(ready=4_000_000)
        self.assertEqual(value.reserve_ms(9., 840, 10.), 4000)
        for bad in (True, -20, 1, 2000, float('nan'), 20.):
            self.assertEqual(value.reserve_ms(9., bad, 10.), 0)

    def test_partial_records_bounded_batch_and_eof(self):
        value = voice.PlayerFeedback(); data = record()
        for byte in data[:-1]:
            value.feed(bytes([byte]), 10_000_000_000)
        self.assertIsNone(value.sample);self.assertEqual(len(value.buffer),55)
        value.feed(data[-1:],10_000_000_000)
        self.assertEqual(value.reserve_ms(9.,0,10.),500)
        value.feed(b'',10_000_000_000)
        self.assertTrue(value.failed);self.assertEqual(value.reserve_ms(9.,840,10.),0)
        value = voice.PlayerFeedback();value.feed(b'x'*(56*16+1),10_000_000_000)
        self.assertTrue(value.failed);self.assertLess(len(value.buffer),56)

    def test_malformed_duplicate_oversize_stale_identity_records_fail_closed(self):
        bad = [dict(magic=b'BAD1'),dict(flags=2),dict(ready=4_000_001),dict(flags=0,ready=1),
               dict(stamp=10_000_000_001),dict(timing=200_000_001),dict(underflow=11_000_000_000,count=1),
               dict(underflow=9_000_000_000,count=0),dict(seq=0)]
        for kw in bad:
            with self.subTest(kw=kw):
                value=voice.PlayerFeedback();value.feed(record(**kw),10_000_000_000)
                self.assertTrue(value.failed)
        value=self.state();value.feed(record(),10_000_000_000);self.assertTrue(value.failed)
        value=self.state(underflow=9_000_000_000,count=1)
        value.feed(record(seq=2,underflow=8_000_000_000,count=2),10_000_000_000)
        self.assertTrue(value.failed)

    def test_dropped_whole_records_allow_sequence_gaps_not_stale_resurrection(self):
        value=self.state();value.feed(record(seq=15,stamp=10_100_000_000),10_100_000_000)
        self.assertEqual(value.sequence,15);self.assertGreater(value.reserve_ms(9.,0,10.1),0)
        value.feed(record(seq=16,stamp=10_000_000_000),10_100_000_000)
        self.assertTrue(value.failed)


class FakeLibrary:
    def __init__(self):
        self.info = player.TimingInfo()
        self.info.playing = 1;self.info.write_index=48000;self.info.read_index=0
        self.latency=500000;self.negative=0;self.success=0;self.state=2
        self.pa_operation_unref=Mock();self.pa_operation_cancel=Mock()
        self.pa_stream_update_timing_info=Mock(return_value=123)
    def pa_stream_get_timing_info(self,stream):return C.pointer(self.info)
    def pa_stream_get_latency(self,stream,value,negative):
        C.cast(value,C.POINTER(C.c_uint64)).contents.value=self.latency
        C.cast(negative,C.POINTER(C.c_int)).contents.value=self.negative
        return self.success
    def pa_stream_get_state(self,stream):return self.state


class ChildProtocol(unittest.TestCase):
    def setUp(self):
        self.clock=1_000_000_000;self.lib=FakeLibrary();self.written=[]
        self.patches=[patch.object(player.os,'fstat',return_value=SimpleNamespace(st_mode=stat.S_IFIFO)),
                      patch.object(player.os,'fpathconf',create=True,return_value=4096),
                      patch.object(player.os,'set_blocking'),
                      patch.object(player.os,'write',side_effect=lambda fd,data:self.written.append(data) or len(data)),
                      patch.object(player.time,'monotonic_ns',side_effect=lambda:self.clock)]
        for p in self.patches:p.start();self.addCleanup(p.stop)
        self.feedback=player.PulseFeedback(self.lib,42)
    def completed(self,success=1):
        self.feedback.poll();self.clock+=10_000_000;self.feedback.completed(42,success,None)
        return voice.PLAYOUT_FEEDBACK.unpack(self.written[-1])
    def test_singleflight_rate_limit_and_native_request_age_deducted(self):
        self.feedback.poll()
        for _ in range(10):self.feedback.poll()
        self.assertEqual(self.lib.pa_stream_update_timing_info.call_count,1)
        self.clock+=10_000_000;self.feedback.completed(42,1,None)
        row=voice.PLAYOUT_FEEDBACK.unpack(self.written[-1])
        self.assertEqual(row,(b'APF1',1,1,self.clock,490000,0,0,10000000))
        self.feedback.poll();self.assertEqual(self.lib.pa_stream_update_timing_info.call_count,1)
        self.clock=1_050_000_000;self.feedback.poll()
        self.assertEqual(self.lib.pa_stream_update_timing_info.call_count,2)
        self.lib.pa_operation_unref.assert_called_once_with(123)
    def test_corked_corrupt_negative_failed_timing_never_health(self):
        mutations=[lambda:setattr(self.lib.info,'playing',0),lambda:setattr(self.lib.info,'write_index_corrupt',1),
                   lambda:setattr(self.lib.info,'read_index_corrupt',1),lambda:setattr(self.lib,'negative',1),
                   lambda:setattr(self.lib,'success',-1),lambda:setattr(self.lib,'state',1),
                   lambda:setattr(self.lib.info,'read_index',50000)]
        for mutate in mutations:
            self.lib=FakeLibrary();self.feedback.lib=self.lib;self.clock+=50_000_000;mutate()
            row=self.completed();self.assertEqual(row[1],0);self.assertEqual(row[4],0)
        self.lib=FakeLibrary();self.feedback.lib=self.lib;self.clock+=50_000_000
        self.assertEqual(self.completed(0)[1],0)
    def test_timing_callback_timeout_not_made_fresh_by_emission(self):
        self.feedback.poll();self.clock+=250_000_000;self.feedback.completed(42,1,None)
        row=voice.PLAYOUT_FEEDBACK.unpack(self.written[-1])
        self.assertEqual(row[1],0);self.assertEqual(row[-1],250_000_000)
    def test_interpolated_latency_capped_by_exact_server_pcm_bytes(self):
        self.lib.latency=900_000
        self.lib.info.write_index=9600;self.lib.info.read_index=0
        row=self.completed()
        self.assertEqual(row[4],90_000)  # 9600/(48000*2) seconds minus10ms request.
        self.clock+=40_000_000;self.lib.info.write_index=960
        row=self.completed();self.assertEqual(row[4],0)
    def test_real_underflow_timestamp_counter_and_cancel_before_stream_close(self):
        self.feedback.underflow();self.clock+=1_000_000
        row=self.completed();self.assertEqual(row[5:7],(1_000_000_000,1))
        self.clock+=40_000_000;self.feedback.poll();self.feedback.close()
        self.lib.pa_operation_cancel.assert_called_once_with(123)
        count=len(self.written);self.feedback.completed(42,1,None);self.feedback.poll()
        self.assertEqual(len(self.written),count)
    def test_eagain_drops_atomic_record_without_pending_output_or_pcm_wait(self):
        with patch.object(player.os,'write',side_effect=BlockingIOError):
            self.feedback.poll();self.clock+=10_000_000;self.feedback.completed(42,1,None)
        self.assertFalse(self.feedback.broken);self.assertEqual(self.feedback.sequence,1)
        self.clock+=40_000_000;row=self.completed();self.assertEqual(row[2],2)
        with patch.object(player.os,'write',return_value=1):
            self.clock+=40_000_000;self.completed()
        self.assertTrue(self.feedback.broken)
    def test_nonpipe_not_accepted(self):
        with patch.object(player.os,'fstat',return_value=SimpleNamespace(st_mode=stat.S_IFREG)):
            with self.assertRaises(ValueError):player.PulseFeedback(self.lib,42)


class Lifecycle(unittest.IsolatedAsyncioTestCase):
    async def test_owned_bounded_async_reader_close_replacement_and_eof(self):
        loop=Mock();loop.is_closed.return_value=False
        process=SimpleNamespace(stdout=SimpleNamespace(fileno=lambda:45),poll=lambda:None)
        owner=SimpleNamespace(playback=process)
        with patch.object(voice.asyncio,'get_running_loop',return_value=loop):
            feedback=voice.PlaybackFeedback(owner,process)
        with patch.object(voice.os,'read',return_value=record()) as read, \
                patch.object(voice.time,'monotonic_ns',return_value=10_000_000_000):
            feedback.drain();read.assert_called_once_with(45,896)
        self.assertEqual(feedback.reserve_ms(9.,0,10.),500)
        owner.playback=object();self.assertEqual(feedback.reserve_ms(9.,840,10.),0)
        feedback.drain();loop.remove_reader.assert_called_once_with(45)
        feedback.close();loop.remove_reader.assert_called_once_with(45)
    async def test_close_after_loop_shutdown_does_not_skip_owned_process_cleanup(self):
        loop=Mock();loop.is_closed.return_value=False
        process=SimpleNamespace(stdout=SimpleNamespace(fileno=lambda:45),poll=lambda:None)
        owner=SimpleNamespace(playback=process)
        with patch.object(voice.asyncio,'get_running_loop',return_value=loop):
            feedback=voice.PlaybackFeedback(owner,process)
        loop.is_closed.return_value=True
        feedback.close();feedback.close()
        self.assertTrue(feedback.failed);loop.remove_reader.assert_not_called()
    async def test_expected_no_reader_is_zero_legacy_fallback_only_for_no_flag(self):
        output=voice.Pulse.__new__(voice.Pulse)
        output.feedback_expected=True;output.feedback=None
        self.assertEqual(output.reserve_feedback(1.,840,2.),0)
        output.feedback_expected=False
        self.assertIsNone(output.reserve_feedback(1.,840,2.))
    async def test_parent_pipe_pcm_and_flags_unchanged_with_feedback(self):
        output=voice.Pulse.__new__(voice.Pulse)
        output.playback=SimpleNamespace(poll=lambda:None,stdin=SimpleNamespace(fileno=lambda:44))
        output.feedback_expected=True;output.feedback=Mock()
        pcm=bytes(range(256))*7+b'a'*128
        self.assertEqual(len(pcm),1920)
        with patch.object(voice.os,'write',return_value=1921) as write:
            await output.play(pcm,video=True,start=True)
        write.assert_called_once_with(44,b'\x03'+pcm)
    async def test_feedback_registration_failure_preserves_pcm_and_does_not_retry(self):
        output=voice.Pulse.__new__(voice.Pulse)
        output.playback=SimpleNamespace(poll=lambda:None,stdin=SimpleNamespace(fileno=lambda:44))
        output.feedback_expected=True;output.feedback=None
        pcm=b'\x01\x02'*960
        with patch.object(voice,'PlaybackFeedback',side_effect=OSError) as attach, \
                patch.object(voice.os,'write',return_value=1921) as write:
            await output.play(pcm,video=True,start=True)
            await output.play(pcm,video=True,start=False)
        attach.assert_called_once();self.assertEqual(write.call_count,2)
        self.assertEqual(write.call_args.args,(44,b'\x01'+pcm))
        self.assertEqual(output.reserve_feedback(1.,840,2.),0)
        output.feedback.close()
    async def test_audio_process_flag_explicit_and_sink_stays_last_for_legacy_wrappers(self):
        with patch.object(voice,'start_audio',return_value='proc') as start:
            self.assertEqual(voice.audio_process('python',recording=False,sink='speakers'),'proc')
        args,recording=start.call_args.args
        self.assertEqual(args[-2:],['--feedback','speakers']);self.assertFalse(recording)


class Scope(unittest.TestCase):
    def setUp(self):
        self.strip=runpy.run_path(str(Path(__file__).with_name('air-playout-feedback-scope.py')))['strip_feedback']
    def normalized(self, tree, filename):
        return ast.dump(self.strip(tree,filename),include_attributes=False)
    def test_existing_pcm_write_pulse_budget_and_parent_pacing_mutants_remain_detected(self):
        for filename,owner,function in [('air_playout.py',None,'attributes'),
                                        ('voice_transport.py','Pulse','play'),
                                        ('voice_transport.py','Session','receive')]:
            original=ast.parse((ROOT/filename).read_text(encoding='utf-8'));changed=copy.deepcopy(original)
            parents=changed.body if owner is None else next(n for n in changed.body if isinstance(n,ast.ClassDef) and n.name==owner).body
            target=next(n for n in parents if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name==function)
            target.body.insert(0,ast.parse('raise RuntimeError("mutation")').body[0])
            self.assertNotEqual(self.normalized(original,filename),self.normalized(changed,filename))
    def test_feedback_normalizer_does_not_hide_changed_pcm_write(self):
        filename='voice_transport.py';original=ast.parse((ROOT/filename).read_text(encoding='utf-8'));changed=copy.deepcopy(original)
        pulse=next(n for n in changed.body if isinstance(n,ast.ClassDef) and n.name=='Pulse')
        play=next(n for n in pulse.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='play')
        write=next(n for n in ast.walk(play) if isinstance(n,ast.Call) and ast.unparse(n.func)=='os.write')
        write.args[1]=ast.parse('frame[:-2]',mode='eval').body
        self.assertNotEqual(self.normalized(original,filename),self.normalized(changed,filename))
    def test_native_feedback_abi_changes_not_normalized_away(self):
        tree=ast.parse((ROOT/'air_playout.py').read_text(encoding='utf-8'))
        signatures=next(n for n in ast.walk(tree) if isinstance(n,ast.Dict)
            and any(isinstance(k,ast.Constant) and k.value=='stream_update_timing_info' for k in n.keys))
        index=next(i for i,k in enumerate(signatures.keys) if isinstance(k,ast.Constant) and k.value=='stream_update_timing_info')
        signatures.values[index]=ast.parse('(P, [P])',mode='eval').body
        with self.assertRaises(ValueError):self.strip(tree,'air_playout.py')


if __name__ == '__main__':
    unittest.main()
