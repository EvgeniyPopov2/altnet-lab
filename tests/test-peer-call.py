"""Самопроверка измерителя обрыва. Сети и устройств не требует."""
from pathlib import Path
import json
import sys
import runpy
import unittest

api = runpy.run_path(str(Path(__file__).with_name("peer-call-probe.py")))


def recovery_budget(report):
    """Проверяется полный отчёт после сверки счётчиков и закрытия стенда."""
    if (report["overlay"]!="Yggdrasil" or report["host"]["sync"] is not True
            or report["host"]["challenges"]<2 or report["timing"]["resumed"]!=1
            or report["timing"]["bytes"]!=16384 or report["timing"]["switchMs"]<=0
            or min(report["spareBytes"][k] for k in ("up","down"))<16384):
        raise ValueError("unverified route")
    for side in ("hostMedia","guestMedia"):
        for media,limit,minimum in (("audio",7000,60),("video",10000,4)):
            gap,fresh,before,after,_,_=report[side][media]
            if (not all(type(v) is int for v in (gap,fresh,before,after))
                    or not 0<=gap<=limit or not 0<fresh<=limit or min(before,after)<minimum):
                raise ValueError(f"{side} {media} recovery")


def verified_hd(report):
    recovery_budget(report)
    for side in ("hostMedia","guestMedia"):
        data=report[side]
        before,first,count,stall,duration,blocks=data["hd"][:6]
        if len(data["hd"]) not in (6,8) or (len(data["hd"])==8 and not 0<=data["hd"][7]<=stall):
            raise ValueError(f"{side} invalid HD timeline")
        if ((data["width"],data["height"])!=(1280,720) or before<30 or count<80
                or first<=0 or stall>=60 or blocks*20<duration-120):
            raise ValueError(f"{side} HD or speech continuity")


class ProbeTests(unittest.TestCase):
    def test_upscaled_video_is_not_hd(self):
        from PIL import Image,ImageDraw
        frame=Image.new("RGB",(1280,720))
        draw=ImageDraw.Draw(frame)
        for x in range(1088,1216,4):
            draw.rectangle((x,64,x+1,128),"white")
        self.assertTrue(api["hd_detail"](frame))
        self.assertFalse(api["hd_detail"](frame.resize((320,180)).resize(frame.size)))

    def test_speech_gap_until_end_of_hd_window(self):
        tones=[(i/50,1) for i in range(498)]
        stats=api["hd_stats"]([(-1,0),(3,1)],tones,0,10)
        self.assertEqual(stats[:4],[1,3000,1,40])
        self.assertEqual(stats[6:],[9940,40])
        early=[(i/50,1) for i in range(500) if i<20 or i>39]
        self.assertEqual(api["hd_stats"]([(3,1)],early,0,10)[6:],[380,0])
        self.assertEqual(api["hd_stats"]([(2.6,1)],early,0,10)[6:],[380,400])
        self.assertIsNone(api["hd_stats"]([(-1,0)],tones,0,10))

    def test_deadlines_cover_both_fresh_content_and_longest_pause(self):
        report=dict(overlay="Yggdrasil",host=dict(sync=True,challenges=2),
                    timing=dict(resumed=1,bytes=16384,switchMs=500),
                    spareBytes=dict(up=20000,down=20000))
        for side in ("hostMedia","guestMedia"):
            report[side]=dict(audio=[7000,7000,400,400,1,1],video=[10000,10000,80,80,1,1])
        recovery_budget(report)
        for side in ("hostMedia","guestMedia"):
            for medium in ("audio","video"):
                for index in (0,1):
                    report[side][medium][index]+=1
                    with self.assertRaises(ValueError):
                        recovery_budget(report)
                    report[side][medium][index]-=1
        report["spareBytes"]["down"]=0
        with self.assertRaises(ValueError):
            recovery_budget(report)

    def test_stage_times_do_not_export_unknown_fields(self):
        times = api["stage_times"]({"standbyWake":2.1,"mediaReady":3.2,"other":3.7},2.)
        self.assertEqual(len(times),14)
        self.assertEqual([x for x in times if x],[100,1200])

    def test_cut_collects_last_completed_write(self):
        import threading
        from unittest.mock import Mock
        gate = runpy.run_path(str(Path(__file__).with_name("keeper-wan-gate.py")))["PeerLink"]
        link = object.__new__(gate)
        link.server,source,sink=Mock(),Mock(),Mock()
        link.up=link.down=link.sending=0
        link.clients={(source,sink)}
        link.stopped=threading.Event()
        link.lock=threading.Condition()
        sending=threading.Event()
        source.recv.side_effect=[b"abc",b""]
        def finish(data):
            sending.set()
            if not link.stopped.wait(1):
                raise TimeoutError()
        sink.sendall.side_effect=finish
        pump=threading.Thread(target=link.pump,args=(source,sink,True))
        pump.start()
        self.assertTrue(sending.wait(1))
        stop=link.report(True)
        pump.join(1)
        self.assertFalse(pump.is_alive())
        self.assertEqual(stop,dict(up=3,down=0,open=0,cut=True))
        self.assertEqual(stop,link.report(False))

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
    if sys.argv[1:2] in (["--check-wan"],["--check-hd"]):
        if len(sys.argv)<3:
            raise SystemExit("Expected wan.json")
        for path in sys.argv[2:]:
            check=verified_hd if sys.argv[1]=="--check-hd" else recovery_budget
            check(json.loads(Path(path).read_text(encoding="utf-8")))
        print(f"Verified {len(sys.argv)-2} calls within 7 s audio and 10 s video")
    else:
        unittest.main()
