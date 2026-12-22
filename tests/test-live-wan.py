"""Проверки формата сообщений и замеров без учётных данных и живой сети."""
import base64
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest

HERE=Path(__file__).resolve().parent
gate=runpy.run_path(str(HERE/"keeper-wan-gate.py"))
viewer=runpy.run_path(str(HERE/"live-wan-ubuntu.py"))
valid=gate["valid"]


class Timing(unittest.IsolatedAsyncioTestCase):
    def test_continuous_hd_requires_both_picture_and_sound(self):
        report=dict(before=[12,120,0,180,580,80,150],steady=[30,870,870,720,1470,80,98],
                    switches=0,gapAudio=88,gapVideo=301,opus=2240,missing=0,rx=1000000,tx=40000)
        self.assertTrue(valid("balance",report))
        self.assertTrue(viewer["stable_hd"](report))
        for change in (dict(missing=1),dict(gapAudio=121),dict(switches=1),dict(steady=[30,870,1,720,1470,80,98]),
                       dict(steady=[30,870,870,720,1330,80,98])):
            self.assertFalse(viewer["stable_hd"](dict(report,**change)))
        for change in (dict(extra=1),dict(gapVideo=-1),dict(steady=[True]*7),dict(steady=[])):
            self.assertFalse(valid("balance",dict(report,**change)))


    async def test_video_ack_timing_is_local_and_transparent(self):
        timing=viewer["FrameTiming"]()
        sent=[]
        async def read(n):return (2).to_bytes(4,"big")+bytes(n-4)
        async def drain():pass
        writer=SimpleNamespace(write=sent.append,drain=drain)
        reader=SimpleNamespace(readexactly=read)
        probe=timing.measure(reader,writer,lambda:True,lambda:1)
        scope=viewer["FrameTiming"].measure.__globals__
        before=scope["clock"]
        try:
            scope["clock"]=iter([1,1.080,1.082,1.083,1.086]).__next__
            self.assertEqual(await probe.readexactly(22),await read(22))
            self.assertEqual(await probe.readexactly(120),await read(120))
            probe.write(b"A")
            await probe.drain()
        finally:
            scope["clock"]=before
        self.assertEqual(sent,[b"A"])
        self.assertEqual(timing.rows,[[0]*7,[1,0,80,2,3,1,2]])


class LiveWAN(unittest.TestCase):
    def test_scoped_contact(self):
        peer=dict(id="a"*64,device="b"*64,name="Viewer",address="201::1",
                  certificate=base64.b64encode(bytes(300)).decode())
        self.assertTrue(valid("livePeer",peer))
        for change in (dict(address="::1"),dict(address="192.0.2.1"),dict(extra=1),
                       dict(device=""),dict(name="Host"),dict(certificate="AAAA")):
            self.assertFalse(valid("livePeer",dict(peer,**change)))

    def test_sample(self):
        peer=SimpleNamespace(frames=[(i/20,720 if i<=180 else 360) for i in range(261)],
                             sound=[i/50 for i in range(651)])
        row=viewer["sample"](peer,12)
        self.assertEqual(row,[12,240,180,360,600,20,50])
        report=dict(parallel=[],videoSplit=[],before=row,after=row,switches=1,gapAudio=140,gapVideo=180,tx=1000,rx=100000,backHD=600,playout=[1,95,101,110,115,0,0,150,190])
        self.assertTrue(valid("liveReport",report))
        viewer["check_media"](report)
        buffered=[1,820,910,1450,1710,0,0,830,1250,1440,8400,170000]
        self.assertTrue(valid("liveReport",dict(report,playout=buffered)))
        viewer["check_media"](dict(report,playout=buffered))
        for index,invalid in ((9,1501),(10,16385),(11,262145),(10,True)):
            bad=buffered.copy()
            bad[index]=invalid
            self.assertFalse(valid("liveReport",dict(report,playout=bad)))
            with self.assertRaises(AssertionError):
                viewer["check_media"](dict(report,playout=bad))
        with self.assertRaises(AssertionError):
            viewer["check_media"](dict(report,playout=buffered[:9]))
        with self.assertRaises(AssertionError):
            viewer["check_media"](dict(report,playout=buffered[:4]+[1801]+buffered[5:]))
        paired=dict(report,videoSplit=[64000,56000,100000,19000,1000,45,34,575,105,600,4,0],parallel=[83000,81000,131072,300,67,30,123,9000,1,170000])
        with self.assertRaises(AssertionError):
            viewer["check_media"](dict(paired,parallel=[83000,81000,131072,239,67,30,123,9000,1,170000]))
        self.assertTrue(valid("liveReport",paired))
        viewer["check_media"](paired)
        self.assertFalse(valid("liveReport",dict(paired,parallel=[1])))
        self.assertFalse(valid("liveReport",dict(paired,videoSplit=[True]*12)))
        self.assertFalse(valid("liveReport",dict(paired,videoSplit=[])))
        with self.assertRaises(AssertionError):
            viewer["check_media"](dict(paired,videoSplit=[64000,56000,100000,19000,1000,45,34,0,105,600,4,0]))
        with self.assertRaises(AssertionError):
            viewer["check_media"](dict(paired,parallel=[83000,0,131072,300,67,30,123,9000,1,170000]))
        for change in (dict(before=[12,10,0,144,600,20,50]),dict(switches=2),
                       dict(after=[12,240,180,360,10,20,50])):
            with self.assertRaises(AssertionError):
                viewer["check_media"](dict(report,**change))
        for change in (dict(playout=[1]),dict(address="201::1"),dict(rx=-1),dict(before=[1]),dict(switches=True)):
            self.assertFalse(valid("liveReport",dict(report,**change)))

    def test_continuity_includes_missing_middle_and_tail(self):
        audio=[n*.02 for n in range(2001)]
        frames=[(n*.1,180) for n in range(401)]
        sample=viewer["continuity"]
        self.assertEqual(sample(audio,frames,0,40),(20,100))
        self.assertEqual(sample([t for t in audio if not 19<t<21],
                                [p for p in frames if not 18<p[0]<22],0,40),(2000,4000))
        self.assertEqual(sample(audio[:1001],[],0,40),(20000,40000))

    def test_measurement_distinguishes_audio_and_video_counters(self):
        path=viewer["measured_lane"]
        audio=[[0]*6,[0]*6]
        video=[[0]*6,[0]*6]
        self.assertEqual(path(audio[0],audio),1)
        self.assertEqual(path(audio[1],audio),2)
        self.assertEqual(path(audio[0],video),0)
        self.assertEqual(path(video[1],video),2)
        self.assertEqual(path(None,[None,None]),0)

    def test_reference_needs_same_reserve_throughout(self):
        gate=viewer["StableStandby"]()
        a,b=object(),object()
        self.assertFalse(gate.observe(None,0))
        self.assertFalse(gate.observe(a,1))
        self.assertFalse(gate.observe(b,13.9))
        self.assertFalse(gate.observe(None,26.8))
        self.assertFalse(gate.observe(b,30))
        self.assertFalse(gate.observe(b,42.99))
        self.assertTrue(gate.observe(b,43))
        self.assertEqual((gate.restarts,gate.since),(2,30))
        pair=viewer["StableStandby"]()
        self.assertFalse(pair.observe((a,b),0,5))
        self.assertFalse(pair.observe((a,b),4.9,5))
        self.assertFalse(pair.observe((a,object()),5,5))
        self.assertFalse(pair.observe((a,b),6,5))
        self.assertTrue(pair.observe((a,b),11,5))
        self.assertEqual(pair.restarts,2)

    def test_no_single_frame_success(self):
        with self.assertRaises(AssertionError):
            viewer["sample"](SimpleNamespace(frames=[(1,720)],sound=[1,2]),12)


if __name__=="__main__":unittest.main()
