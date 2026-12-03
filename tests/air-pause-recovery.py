#!/usr/bin/env python3
"""Тихая речь не является тишиной, в том числе поверх периодического гула.

Проверяем реальные повреждавшиеся синтетические кадры из сохранённого replay.
Это консервативная защита отсчётов, а не универсальный распознаватель речи:
строго периодический сигнал не позволяет отличить фон от гласного звука.
"""
from array import array
import base64
import hashlib
import json
import math
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'browser/tor-browser/linux'))
from air_playout import PauseRecovery, RATE

FIXTURE = Path(__file__).with_name('fixtures') / 'quiet-speech-over-hum.json'
FIXTURE_SHA = '51695ea04db801c5db582546aad79a25d3d9eafa4fec0f0923f3c34021977483'
SAMPLES = RATE // 50


def speech_frames():
    raw = FIXTURE.read_bytes()
    if hashlib.sha256(raw).hexdigest() != FIXTURE_SHA:
        raise ValueError('Изменились сохранённые кадры тихой речи')
    data = json.loads(raw)
    result = []
    for row in data['records']:
        pcm = zlib.decompress(base64.b64decode(row['zlibBase64'], validate=True))
        if len(pcm) != SAMPLES * 2 or hashlib.sha256(pcm).hexdigest() != row['sha256']:
            raise ValueError('Повреждён исходный PCM-кадр')
        result.append((row['frame'], array('h', pcm)))
    if [i for i, _ in result] != [550, 577, 578, 579, 580, 581]:
        raise ValueError('Неполный набор реальных ошибочных сокращений')
    return result


def marker(phase=0, amplitude=1200):
    cycle = [int(amplitude * math.sin(2 * math.pi * i / 75)) for i in range(75)]
    return array('h', (cycle[(i + phase) % 75] for i in range(SAMPLES)))


class QuietSpeechRecoveryTests(unittest.TestCase):
    def test_all_six_original_damaged_speech_frames_are_preserved(self):
        for index, samples in speech_frames():
            with self.subTest(frame=index):
                self.assertEqual(PauseRecovery.removable(samples), 0)
                recovery = PauseRecovery()
                for _ in range(5):
                    recovery.shorten(marker().tobytes())
                self.assertEqual(recovery.shorten(samples.tobytes()), samples.tobytes())
                self.assertEqual(recovery.background_frames, 0)

    def test_real_speech_at_peak_below_old_quiet_threshold_is_preserved(self):
        for index, original in speech_frames():
            # Убираем известный маркер, затем ослабляем непериодическую речь.
            samples = array('h', (sample - int(1200 * math.sin(2 * math.pi * 640 *
                             ((index * SAMPLES + i) / RATE))) for i, sample in enumerate(original)))
            peak = max(abs(value) for value in samples)
            self.assertGreater(peak, 0)
            weak = array('h', (int(value * min(1., 65 / peak)) for value in samples))
            self.assertLessEqual(max(abs(value) for value in weak), 65)
            self.assertGreater(len(set(weak)), 1)
            with self.subTest(frame=index):
                recovery = PauseRecovery()
                self.assertEqual([recovery.shorten(weak.tobytes()) for _ in range(8)],
                                 [weak.tobytes()] * 8)

    def test_single_low_amplitude_transition_is_not_silence(self):
        for position in range(SAMPLES):
            samples = array('h', [0] * SAMPLES)
            samples[position] = 1
            self.assertEqual(PauseRecovery.removable(samples), 0, position)

    def test_periodicity_checks_every_sample_including_old_skipped_offsets(self):
        base = marker()
        for position in range(SAMPLES):
            samples = array('h', base)
            samples[position] += 1
            self.assertEqual(PauseRecovery.removable(samples), 0, position)

    def test_exact_periodic_marker_still_shortens_at_every_phase(self):
        for phase in range(75):
            samples = marker(phase)
            recovery = PauseRecovery()
            for _ in range(4):
                self.assertEqual(recovery.shorten(samples.tobytes()), samples.tobytes())
            shortened = recovery.shorten(samples.tobytes())
            self.assertLess(len(shortened), len(samples) * 2)
            self.assertGreaterEqual(len(shortened), (SAMPLES - RATE // 200) * 2)
            # Удалены целые периоды, ни фаза, ни оставшиеся отсчёты не изменены.
            self.assertEqual(shortened, samples.tobytes()[:len(shortened)])

    def test_digital_zero_and_low_constant_dc_remain_recoverable(self):
        for level in (0, 1, -1, 160, -160, 4096, -4096):
            pcm = array('h', [level] * SAMPLES).tobytes()
            recovery = PauseRecovery()
            for _ in range(4):
                self.assertEqual(recovery.shorten(pcm), pcm)
            self.assertEqual(recovery.shorten(pcm), pcm[:(SAMPLES - RATE // 200) * 2])

    def test_loud_periodic_and_constant_signals_are_not_shortened(self):
        for samples in (marker(amplitude=12000), array('h', [4097] * SAMPLES),
                        array('h', [-4097] * SAMPLES)):
            self.assertEqual(PauseRecovery.removable(samples), 0)

    def test_budget_guard_keeps_periodic_audio_without_excess_backlog(self):
        pcm = marker().tobytes()
        recovery = PauseRecovery()
        with patch('air_playout.queued_frames', return_value=2):
            self.assertEqual([recovery.recover(pcm, -1, lead_ms=160, target_ms=220)
                              for _ in range(20)], [pcm] * 20)
            self.assertLess(len(recovery.recover(pcm, -1, lead_ms=300, target_ms=220)), len(pcm))


if __name__ == '__main__':
    unittest.main()
