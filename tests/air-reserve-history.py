#!/usr/bin/env python3
"""История неудачного уменьшения запаса: исходный PCM/пороги не меняются.

Это детерминированная проверка решений политики, не модель реального lead
PulseAudio и не обещание, что LONG перекрывает произвольный разрыв WAN.
"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'browser/tor-browser/linux'))
from air_playout import InputWait, Reserve, SHORT, MEDIUM, LONG, STABLE_SECONDS


class HistoryReserveTests(unittest.TestCase):
    def setUp(self):
        self.reserve = Reserve()

    def tick(self, now, wait=0, underrun=False, start=False, video=False):
        return self.reserve.observe(now, video=video, start=start, underrun=underrun, input_wait=wait)

    def short_after_one_event(self):
        self.assertEqual(self.tick(0, start=True), SHORT)
        self.assertEqual(self.tick(.1, .253244, True), LONG)
        self.assertEqual(self.tick(8.1), MEDIUM)
        self.assertEqual(self.tick(16.1), SHORT)

    def failed_short_decay(self):
        self.short_after_one_event()
        # WAN runner: 338,257 мс входной голодовки через 1,702 с после SHORT.
        self.assertEqual(self.tick(17.802, .338257, True), LONG)
        self.assertEqual(self.reserve.decay_wait, 16)
        return 17.802

    def test_isolated_event_preserves_eight_second_steps(self):
        self.tick(0, start=True)
        self.tick(1, .338257, True)
        self.assertEqual(self.tick(8.999), LONG)
        self.assertEqual(self.tick(9), MEDIUM)
        self.assertEqual(self.tick(16.999), MEDIUM)
        self.assertEqual(self.tick(17), SHORT)
        self.assertEqual(self.reserve.decay_wait, STABLE_SECONDS)

    def test_runner_338ms_failed_short_decay_delays_next_lowering(self):
        at = self.failed_short_decay()
        self.assertEqual(self.tick(at+8.001), LONG)
        self.assertEqual(self.tick(at+15.999), LONG)
        self.assertEqual(self.tick(at+16.001), MEDIUM)
        self.assertEqual(self.tick(at+24.002), MEDIUM)
        self.assertEqual(self.tick(at+32.002), SHORT)

    def test_runner_253ms_gap_six_seconds_after_short_remembers_failed_decay(self):
        self.short_after_one_event()
        self.assertEqual(self.tick(22.308, .253244, True), LONG)
        self.assertEqual(self.reserve.decay_wait, 16)
        self.assertEqual(self.tick(30.309), LONG)

    def test_failure_after_medium_is_remembered_but_long_gap_is_not_hidden(self):
        self.tick(0, start=True)
        self.tick(.1, .338257, True)
        self.assertEqual(self.tick(8.1), MEDIUM)
        # WAN runner: 754,268 мс через 3,891 с после уменьшения до MEDIUM.
        self.assertEqual(self.tick(11.991, .754268, True), LONG)
        self.assertEqual(self.reserve.decay_wait, 16)
        self.assertFalse(self.reserve.recovering)
        self.assertEqual(self.reserve.stable_since, 11.991)

    def test_repeated_failed_downsteps_back_off_to_bounded_32(self):
        now = self.failed_short_decay()
        for expected in (32, 32, 32):
            now += self.reserve.decay_wait + .001
            self.assertEqual(self.tick(now), MEDIUM)
            now += 1
            self.assertEqual(self.tick(now, .253244, True), LONG)
            self.assertEqual(self.reserve.decay_wait, expected)
        self.assertEqual(Reserve.MAX_STABLE_SECONDS, 32)
        self.assertEqual((SHORT, MEDIUM, LONG), (220, 420, 700))

    def test_one_callback_and_same_input_wait_do_not_count_as_two_failures(self):
        now = self.failed_short_decay()
        self.assertIsNone(self.reserve.last_decay)
        for offset in (.02, .04, .06):
            self.assertEqual(self.tick(now+offset, .338257, True), LONG)
            self.assertEqual(self.reserve.decay_wait, 16)

    def test_gap_without_underrun_after_decay_also_retains_reserve(self):
        self.short_after_one_event()
        self.assertEqual(self.tick(17.802, .338257), LONG)
        self.assertEqual(self.reserve.decay_wait, 16)

    def test_medium_wait_does_not_invent_a_severe_failed_decay(self):
        self.short_after_one_event()
        self.assertEqual(self.tick(17.802, .12), MEDIUM)
        self.assertEqual(self.reserve.decay_wait, 8)

    def test_old_failure_outside_recent_decay_window_keeps_original_delay(self):
        self.short_after_one_event()
        self.assertEqual(self.tick(24.101, .338257, True), LONG)
        self.assertEqual(self.reserve.decay_wait, 8)

    def test_stable_recovery_returns_short_then_forgets_history(self):
        now = self.failed_short_decay()
        self.tick(now+16.001)
        self.assertEqual(self.tick(now+32.002), SHORT)
        returned = now+32.002
        self.tick(returned+31.999)
        self.assertEqual(self.reserve.decay_wait, 16)
        self.tick(returned+32.001)
        self.assertEqual(self.reserve.decay_wait, 8)
        self.assertIsNone(self.reserve.last_decay)
        self.assertIsNone(self.reserve.short_since)
        self.tick(returned+33, .338257, True)
        self.assertEqual(self.tick(returned+41.001), MEDIUM)

    def test_32_second_backoff_also_eventually_returns_short(self):
        now = self.failed_short_decay()+16.001
        self.tick(now)
        now += 1
        self.tick(now, .338257, True)
        self.assertEqual(self.reserve.decay_wait, 32)
        self.assertEqual(self.tick(now+31.999), LONG)
        self.assertEqual(self.tick(now+32.001), MEDIUM)
        self.assertEqual(self.tick(now+64.002), SHORT)
        self.tick(now+96.003)
        self.assertEqual(self.reserve.decay_wait, 8)

    def test_new_start_and_new_call_do_not_inherit_history(self):
        now = self.failed_short_decay()
        self.assertEqual(self.tick(now+.02, start=True), SHORT)
        self.assertEqual(self.reserve.decay_wait, 8)
        self.assertIsNone(self.reserve.last_decay)
        self.assertIsNone(self.reserve.short_since)
        other = Reserve()
        self.assertEqual(other.target, SHORT)
        self.assertEqual(other.decay_wait, 8)
        self.assertIsNone(other.last_decay)

    def test_video_toggle_does_not_reset_backoff_or_suppress_underrun(self):
        now = self.failed_short_decay()
        self.assertEqual(self.tick(now+1, video=True), LONG)
        self.assertEqual(self.tick(now+2, video=False, underrun=True), LONG)
        self.assertEqual(self.reserve.decay_wait, 16)
        self.assertEqual(self.reserve.stable_since, now+2)

    def test_output_backpressure_does_not_create_history(self):
        self.tick(0, start=True)
        self.tick(.1, .253244, True)
        self.tick(8.1)
        wait = InputWait()
        wait.unavailable(8.15)
        wait.output_blocked(8.16)
        waited = wait.complete_record(8.66)
        self.assertAlmostEqual(waited, .01)
        self.assertEqual(self.tick(8.66, waited), MEDIUM)
        self.assertEqual(self.reserve.decay_wait, 8)
        self.assertEqual(self.tick(16.1), SHORT)

    def test_resize_grace_suppresses_only_gap_not_real_underrun(self):
        self.tick(0, start=True)
        self.tick(.1, .253244, True)
        self.tick(8.1)
        self.assertEqual(self.tick(8.2, .5), MEDIUM)
        self.assertEqual(self.reserve.decay_wait, 8)
        self.assertEqual(self.tick(8.21, .5, True), LONG)
        self.assertEqual(self.reserve.decay_wait, 16)

    def test_unknown_936ms_hole_still_obeys_original_long_target_and_callback(self):
        self.tick(0, start=True)
        self.assertEqual(self.tick(.936, .936, True), LONG)
        self.assertEqual(self.reserve.decay_wait, 8)
        self.assertFalse(self.reserve.recovering)
        self.assertEqual(self.reserve.stable_since, .936)


if __name__ == '__main__':
    unittest.main()
