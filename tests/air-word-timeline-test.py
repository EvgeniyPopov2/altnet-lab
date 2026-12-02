"""Проверки привязки слова к пакетам и независимым часам."""
import base64
import hashlib
from pathlib import Path
import runpy
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
trace = runpy.run_path(str(HERE/"air-word-timeline.py"))
match = runpy.run_path(str(HERE/"air-match-words.py"))


def packet(i):
    return hashlib.sha256(str(i).encode()).digest()[:12]


def span(ids, stamp=0):
    return {"word":1,"monitorSeconds":stamp,"packets":base64.b64encode(b"".join(ids)).decode("ascii")}


class EvidenceTests(unittest.TestCase):
    def test_same_spoken_word_identified_despite_different_phase_offsets(self):
        frames = [packet(i) for i in range(60)]
        received = span(frames[7:40])
        earlier = span([packet(i+100) for i in range(37)], 1)
        matched = match["match_packets"](received,[earlier,span(frames[5:38],13)])
        self.assertEqual((matched["samePackets"],matched["sender"]["monitorSeconds"]),(31,13))

    def test_repeated_or_constant_packets_do_not_identify_a_word(self):
        word = span([packet(i) for i in range(30)])
        self.assertIsNone(match["match_packets"](word,[word,word]))
        silence = span([packet(2)]*30)
        self.assertIsNone(match["match_packets"](silence,[silence]))
        shortened = span([packet(i) for i in range(14,44)])
        self.assertIsNone(match["match_packets"](word,[shortened]))

    def test_scheduler_gap_requires_local_clock_overlap(self):
        clocks = [(11_000_000,202_000_000),(600_000_000,900_000_000)]
        gap = trace["gap_details"]((12_000_000,), (290_000_000,), 0, clocks, 2_000_000)
        self.assertEqual(gap,{"startMs":10.,"ms":278.,"timerOverlapMs":190.})
        other = trace["gap_details"]((300_000_000,), (390_000_000,),0,clocks,0)
        self.assertEqual(other["timerOverlapMs"],0)

    def test_deadline_and_native_write_record_remain_paired(self):
        fmt = trace["FRAME"]
        with tempfile.TemporaryDirectory() as name:
            folder=Path(name)
            row=fmt.pack(1,2,3,4,5,6,packet(7),bytes(1920))
            (folder/"word-play").write_bytes(row+row[:12])
            end=trace["offsets"](folder)
            self.assertEqual(end["play"],len(row))
            self.assertEqual(trace["entries"](folder,"play",0,end["play"])[0][:6],(1,2,3,4,5,6))


if __name__=="__main__":
    unittest.main()
