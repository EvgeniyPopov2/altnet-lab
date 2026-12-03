"""Pure regression of the reserve AFTER writing the already-read current PCM.

No audio server is used. The production class is imported unchanged; only the
observed number of complete future records is supplied by each deterministic
case. Native speech/recovery acceptance remains in air-native-recovery.py.
"""
import argparse
from array import array
import importlib.util
import math
from pathlib import Path
import unittest
from unittest.mock import patch

DEFAULT = Path(__file__).resolve().parents[1] / 'browser/tor-browser/linux/air_playout.py'
SUBJECT = DEFAULT


def load_subject():
    spec = importlib.util.spec_from_file_location('ready_reserve_subject', SUBJECT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ReadyReserve(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ap = load_subject()
        cls.quiet = bytes(cls.ap.FRAME_BYTES)

    def warm(self, frame=None):
        recovery = self.ap.PauseRecovery()
        for _ in range(4):
            self.assertEqual(recovery.shorten(self.quiet if frame is None else frame),
                             self.quiet if frame is None else frame)
        return recovery

    def recover(self, recovery, frame, lead, target=220, queued=3):
        with patch.object(self.ap, 'queued_frames', return_value=queued):
            return recovery.recover(frame, -1, lead_ms=lead, target_ms=target)

    def test_small_pipe_ready_current_releases_backlog(self):
        # Before-write Pulse170 + three queued20 + current SHORTENED15 =245.
        output = self.recover(self.warm(), self.quiet, 170)
        self.assertEqual(len(output), 1440)
        self.assertGreater(170 + 3*20 + len(output)/96, 220 + 20)

    def test_exact_post_cut_boundary_preserves_all_samples(self):
        # Using the ORIGINAL current20 would erroneously authorize this cut.
        for lead in (204, 205):
            self.assertEqual(self.recover(self.warm(), self.quiet, lead, queued=1), self.quiet)
        self.assertEqual(len(self.recover(self.warm(), self.quiet, 205.001, queued=1)), 1440)

    def test_no_future_record_even_with_high_device_lead(self):
        self.assertEqual(self.recover(self.warm(), self.quiet, 700, queued=0), self.quiet)

    def test_unknown_invalid_budget_stays_byte_exact(self):
        for lead, target in ((None,220),(700,None),(-1,220),(700,-1),
                             (math.nan,220),(math.inf,220),(700,math.nan),(700,math.inf)):
            with self.subTest(lead=lead,target=target):
                self.assertEqual(self.recover(self.warm(),self.quiet,lead,target),self.quiet)

    def test_first_four_frames_and_weak_speech_stay_byte_exact(self):
        recovery = self.ap.PauseRecovery()
        for _ in range(4):
            self.assertEqual(self.recover(recovery,self.quiet,700),self.quiet)
        self.assertEqual(len(self.recover(recovery,self.quiet,700)),1440)
        weak = array('h', [18]*479+[65]+[18]*480).tobytes()
        self.assertEqual(self.recover(recovery,weak,700),weak)
        self.assertEqual(self.recover(recovery,self.quiet,700),self.quiet)

    def test_exact_constant_background_and_periodic_marker(self):
        dc = array('h',[18]*960).tobytes()
        cycle = [-300, -200, -100, 100, 200, 300, 200, 100, -100, -200] * 6
        marker = array('h',cycle*16).tobytes()
        for frame in (self.quiet,dc,marker):
            with self.subTest(kind=frame[:4]):
                output = self.recover(self.warm(frame),frame,700)
                self.assertLess(len(output),len(frame))
                self.assertGreaterEqual(len(output),len(frame)-480)
                # Shortening exact periodic/constant background preserves its samples.
                self.assertEqual(set(array('h',output)),set(array('h',frame)))

    def test_regular_20_40_100ms_batches_preserve_device_reserve(self):
        weak = array('h',[0]*480+[65]+[18]*479).tobytes()
        for batch in (1,2,5):
            recovery, lead, output = self.ap.PauseRecovery(),220.,[]
            source = ([self.quiet]*49+[weak])*10
            for start in range(0,len(source),batch):
                frames=source[start:start+batch]
                lead -= len(frames)*20
                for index,frame in enumerate(frames):
                    result=self.recover(recovery,frame,lead,queued=len(frames)-index-1)
                    output.append(result);lead += len(result)/96
                self.assertEqual(lead,220)
            self.assertEqual(b''.join(output),b''.join(source))

    def test_variable_actual_shortening_not_assumed_fifteen_ms(self):
        # Actual shortened length is authoritative, even if the eligible period
        # removes fewer samples than the maximum 5 ms.
        recovery=self.ap.PauseRecovery()
        with patch.object(recovery,'shorten',return_value=self.quiet[:1824]):
            self.assertEqual(self.recover(recovery,self.quiet,161,queued=3),self.quiet)
            self.assertEqual(len(self.recover(recovery,self.quiet,162,queued=3)),1824)

    def test_static_recovery_call_site_shape_is_unchanged(self):
        # A static shape check, not a dynamic proof of partial-write scheduling.
        # The independent baseline comparison also preserves the whole play loop.
        import ast
        tree=ast.parse(SUBJECT.read_text(encoding='utf-8'))
        play=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='play')
        calls=[n for n in ast.walk(play) if isinstance(n,ast.Call) and
               isinstance(n.func,ast.Attribute) and n.func.attr=='recover']
        self.assertEqual(len(calls),1)
        self.assertEqual(ast.unparse(calls[0].args[0]),'audio')
        # The algorithm outside PauseRecovery is independently checked against
        # the SHA-pinned baseline by the paired native workflow verifier.


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--subject',type=Path,default=DEFAULT)
    args,remaining=parser.parse_known_args()
    SUBJECT=args.subject.resolve(strict=True)
    unittest.main(argv=[__file__,*remaining])
