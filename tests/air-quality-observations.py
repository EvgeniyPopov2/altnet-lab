"""Потеря видеодорожки в стендовом звонке не должна прерывать запись динамика."""
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch


class Measurements(unittest.TestCase):
    def test_audio_is_recorded_when_video_feedback_disappears(self):
        suite=runpy.run_path(str(Path(__file__).with_name("external-air-quality.py")))
        seen=[]
        def panel(op,**kwargs):
            seen.append(op)
            if op=="hd_view":
                return dict(level=None,width=0,height=0,painted=0,detailFrames=0,
                            drawn=0,distinct=0,coalesced=0)
            return {"av_mark_sweep":True, "hd_count_frames":False,
                    "hd_stages":{"airError":"reconnecting"}, "hd_changes":[],
                    "av_audio_progress":{"voiceTcp":{}}, "av_sweep_speech":{"recorded":True}}[op]

        clock=suite["time"]
        with patch.dict(suite["PHASES"],free=1), patch.object(clock,"sleep"), \
                patch.object(clock,"monotonic",side_effect=[0.,0.,0.,2.,2.]):
            row=suite["sample"](panel,"free")
        self.assertIn("av_sweep_speech",seen)
        self.assertTrue(row["speech"]["recorded"])
        self.assertFalse(row["videoObserved"])
        self.assertFalse(suite["verdict"]({"free":row}))


if __name__=="__main__":
    unittest.main()
