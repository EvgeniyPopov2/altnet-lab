"""Pure guards locally; native worker/VP8 controls only with --require-native."""
import hashlib
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import camera_fixture as fixture
SOURCE=None
if len(sys.argv)==3 and sys.argv[1]=='--require-native':
    SOURCE=Path(sys.argv[2]);sys.argv=sys.argv[:1]


class Pure(unittest.TestCase):
    def test_request_bounds(self):
        self.assertEqual(fixture.validate_request(0,30,30,0),900)
        for args in ((True,1,30,0),(2,1,30,0),(0,float('nan'),30,0),(0,31,30,0),
                     (0,.001,30,0),(0,1,60,0),(0,1,30,-1),(0,1,30,True)):
            with self.subTest(args=args),self.assertRaises(ValueError):fixture.validate_request(*args)

    def test_record_shape_initial_key_and_order(self):
        sink=fixture.RecordSink();record=lambda p,b:fixture.RECORD.pack(len(b),p,0)+b
        with self.assertRaises(ValueError):sink.write(record(0,b'\x01delta'))
        sink.write(record(33,b'\x00key'));sink.write(record(66,b'\x01delta'))
        for bad in (record(66,b'\x00x'),record(1,b'\x00x'),record(99,b'\x00x')[:-1],fixture.RECORD.pack(0,99,0)):
            with self.assertRaises(ValueError):sink.write(bad)

    def test_record_quota_before_append(self):
        sink=fixture.RecordSink();sink.total=fixture.MAX_BYTES
        with self.assertRaises(ValueError):sink.write(fixture.RECORD.pack(2,1,0)+b'\x00x')
        self.assertEqual(sink.records,[])

    def test_native_oversize_is_visible_and_empty_is_not_success(self):
        sink=fixture.RecordSink();sink.write(fixture.RECORD.pack(0,33,1))
        self.assertEqual(sink.skipped,[33]);self.assertEqual(sink.records,[])
        with self.assertRaises(ValueError):sink.write(fixture.RECORD.pack(0,66,0))
        f=fixture.CameraRecords((),{},{})
        verifier=fixture.DecodedVerifier(f,decoder=SimpleNamespace(),packet_factory=lambda x:x)
        self.assertFalse(verifier.result()['allFramesReceived'])

    def test_unknown_texture_rejected_before_source(self):
        with self.assertRaises(ValueError):fixture.frames(0,1,source_dir='unused',texture='foreign')

    def make_verifier(self,raw=b'pixels',width=4):
        expected={33:{'sha256':hashlib.sha256(b'pixels').hexdigest(),'width':4,'height':3},
                  66:{'sha256':hashlib.sha256(b'pixels').hexdigest(),'width':4,'height':3}}
        f=fixture.CameraRecords(((33,b'\x00x',True),(66,b'\x01x',False)),expected,{})
        picture=SimpleNamespace(width=width,height=3,to_ndarray=lambda **_:SimpleNamespace(tobytes=lambda:raw))
        return fixture.DecodedVerifier(f,decoder=SimpleNamespace(decode=lambda _: [picture]),packet_factory=lambda x:x)

    def test_pixels_order_and_unknown_stamp_fail(self):
        for verifier in (self.make_verifier(b'wrong'),self.make_verifier(width=5)):
            with self.assertRaises(ValueError):verifier.accept(33,b'\x00x')
        verifier=self.make_verifier()
        with self.assertRaises(ValueError):verifier.accept(34,b'\x00x')
        verifier.accept(33,b'\x00x')
        with self.assertRaises(ValueError):verifier.accept(33,b'\x00x')
        self.assertFalse(verifier.result()['allFramesReceived'])
        self.assertEqual(verifier.result()['missing'],1)
        verifier.accept(66,b'\x01x');self.assertTrue(verifier.result()['allFramesReceived'])

    def test_foreign_source_fails_before_native_import(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory)/'air_capture.py').write_text('raise RuntimeError("never execute")')
            with self.assertRaises(ValueError):fixture.frames(0,1,source_dir=directory)


class Native(unittest.TestCase):
    @unittest.skipUnless(SOURCE is not None,'Explicit --require-native SOURCE required')
    def test_two_independent_native_streams_and_actual_received_pixels(self):
        streams=[fixture.frames(index,1,source_dir=SOURCE) for index in (0,1)]
        self.assertNotEqual(streams[0].proof['sourceRgbSha256'],streams[1].proof['sourceRgbSha256'])
        self.assertNotEqual([r[0] for r in streams[0]],[r[0] for r in streams[1]])
        for stream in streams:
            self.assertGreaterEqual(len(stream),28)
            self.assertEqual((stream.proof['actualWidth'],stream.proof['actualHeight']),(1280,720))
            verifier=fixture.DecodedVerifier(stream)
            for pts,payload,_ in stream:verifier.accept(pts,payload)
            self.assertTrue(verifier.result()['allFramesReceived'])
        wrong=fixture.DecodedVerifier(streams[0])
        with self.assertRaises(ValueError):wrong.accept(streams[0].records[0][0],streams[1].records[0][1])

    @unittest.skipUnless(SOURCE is not None,'Explicit --require-native SOURCE required')
    def test_actual_initial_low_mode_and_fresh_independent_state(self):
        stream=fixture.frames(0,1,level=4,source_dir=SOURCE)
        self.assertEqual((stream.proof['actualWidth'],stream.proof['actualHeight']),(256,144))
        self.assertTrue(stream.records[0][2])
        self.assertGreaterEqual(len(stream),14)
        verifier=fixture.DecodedVerifier(stream)
        for pts,payload,_ in stream:verifier.accept(pts,payload)
        self.assertTrue(verifier.result()['allFramesReceived'])

    @unittest.skipUnless(SOURCE is not None,'Explicit --require-native SOURCE required')
    def test_structured_pixels_use_native_encoder_and_record_real_size(self):
        stream=fixture.frames(1,1,source_dir=SOURCE,texture='structured')
        self.assertEqual(stream.proof['sourceFrames'],30)
        self.assertEqual(stream.proof['encodedFrames']+stream.proof['oversizeSkippedFrames']+
                         stream.proof['sourcePacerSkippedFrames'],30)
        if stream.records:
            self.assertEqual(stream.proof['firstEncodedKeyframeBytes'],len(stream.records[0][1]))
            self.assertLessEqual(stream.proof['largestEncodedFrameBytes'],fixture.MAX_FRAME)
            verifier=fixture.DecodedVerifier(stream)
            for pts,payload,_ in stream:verifier.accept(pts,payload)
            self.assertTrue(verifier.result()['allFramesReceived'])
        else:self.assertFalse(stream.proof['sourceUsable'])


if __name__=='__main__':
    unittest.main()
