"""Самопроверка измерителя обрыва. Сети и устройств не требует."""
from pathlib import Path
import runpy
import unittest

api = runpy.run_path(str(Path(__file__).with_name("peer-call-probe.py")))


class ProbeTests(unittest.TestCase):
    def test_stage_times_do_not_export_unknown_fields(self):
        times = api["stage_times"]({"standbyWake":2.1,"mediaReady":3.2,"other":3.7},2.)
        self.assertEqual(len(times),12)
        self.assertEqual([x for x in times if x],[100,1200])

    def test_tone(self):
        for side, allowed in enumerate(api["TONES"]):
            for mark,freq in enumerate(allowed):
                data = api["tone"](freq)
                self.assertEqual(api["frequency"](data,allowed),mark)
                self.assertIsNone(api["frequency"](data,api["TONES"][1-side]))
            self.assertIsNone(api["frequency"](bytes(1920),allowed))

    def test_buffered_pcm_is_not_fresh(self):
        events = [(i/50,0) for i in range(510)]+[(i/50,1) for i in range(600,1101)]
        stats = api["summary"](events,10.,22.,True)
        self.assertEqual(stats[:2],[1800,2000])
        self.assertEqual(stats[4:],[0,0])

    def test_secondary_stall(self):
        events = [(i,0) for i in range(10)]+[(i,1) for i in (11,16,17,18,19,20,21,22)]
        self.assertEqual(api["summary"](events,10,22,False)[:2],[5000,1000])

    def test_no_return(self):
        with self.assertRaises(AssertionError):
            api["summary"]([(i,0) for i in range(25)],10,22,False)

    def test_frozen_frame_and_sender(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow проверяется в режиме видеозвонка")
        import io, base64
        probe = object.__new__(api["CallProbe"])
        probe.last,probe.video,probe.side = None,[],1
        def packet(side,mark):
            out = io.BytesIO()
            Image.new("RGB",(160,90),api["COLORS"][side][mark]).save(out,format="JPEG")
            return dict(jpeg=base64.b64encode(out.getvalue()))
        for stage in (0,0,1,1):
            probe.decode(packet(0,stage))
        self.assertEqual([mark for _,mark in probe.video],[0,1])
        with self.assertRaises(AssertionError):
            probe.decode(packet(1,1))


if __name__=="__main__":
    unittest.main()
