"""Pure checks of native fixture counter parsing and unchanged speech gates."""
import importlib.util
from pathlib import Path
import socket
import struct
import unittest
from unittest.mock import patch

import numpy as np

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('native_fixture', HERE/'native_coalescing.py')
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)


class Checks(unittest.TestCase):
    def test_linux_tcp_info_counts_and_short_layout_refusal(self):
        raw = bytearray(256)
        for offset, value, kind in ((136,1201,'I'),(156,1200,'I'),(200,72000,'Q'),(208,120,'Q')):
            struct.pack_into('='+kind,raw,offset,value)
        class Socket:
            def getsockopt(self,*args):
                return bytes(raw)
        with patch.object(socket,'TCP_INFO',11,create=True):
            self.assertEqual(fixture.tcp_info(Socket()),
                             dict(segmentsOut=1201,dataSegmentsOut=1200,bytesSent=72000,bytesRetransmitted=120))
            raw[:] = raw[:100]
            with self.assertRaises(RuntimeError):
                fixture.tcp_info(Socket())

    def signal(self):
        rate = fixture.RATE
        t = np.arange(rate)/rate
        envelope = np.exp(-((t-.18)/.06)**2)+np.exp(-((t-.50)/.07)**2)+np.exp(-((t-.82)/.06)**2)
        word = 7000*envelope*np.sin(2*np.pi*(170*t+380*t*t+30*t*t*t))
        timeline = np.arange((fixture.SECONDS+2)*rate)/rate
        source = 2400*np.sin(2*np.pi*640*timeline)
        for position in fixture.POSITIONS:
            first = round((position+.2)*rate)
            source[first:first+len(word)] += .5*word
        return source, word

    def test_six_whole_phrases_and_delay_are_measured(self):
        source,word = self.signal()
        result = fixture.speech(source,word,0)
        self.assertEqual(result['expected'],6)
        self.assertEqual(result['whole'],6)
        for phrase in result['phrases']:
            self.assertAlmostEqual(phrase['delayMs'],200.,delta=.125)
            self.assertLessEqual(phrase['spreadMs'],.125)

    def test_marker_alone_cannot_pass_speech(self):
        source,word = self.signal()
        marker = 2400*np.sin(2*np.pi*640*np.arange(len(source))/fixture.RATE)
        self.assertEqual(fixture.speech(marker,word,0)['whole'],0)

    def test_midword_pause_fails_original_120ms_spread(self):
        source,word = self.signal()
        cut = round((fixture.POSITIONS[2]+.2+.45)*fixture.RATE)
        broken = np.r_[source[:cut],np.zeros(round(.35*fixture.RATE)),source[cut:]]
        result = fixture.speech(broken,word,0)
        self.assertFalse(result['phrases'][2]['whole'])
        self.assertGreater(result['phrases'][2]['spreadMs'],120)


if __name__=='__main__':
    unittest.main()
