"""Регрессии поточной обработки на Ubuntu. Все пути и данные одноразовые."""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

worker = Path(__file__).resolve().parents[1]/"browser/tor-browser/linux/document_cdr.py"
if os.environ.get("ALTNET_INSTALLED_CDR") == "1":
    worker = Path("/opt/altnet-browser/Browser/altnet-linux/document_cdr.py")
spec = importlib.util.spec_from_file_location("cdr", worker)
cdr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cdr)


def cid(data):
    return "cidv1-sha256-"+hashlib.sha256(data).hexdigest()


class StreamTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {**os.environ, "HOME": tmp.name}

    @unittest.skipUnless(sys.platform=="linux","requires directory locks")
    def test_scanner_slot_serializes_separate_workers_and_recovers(self):
        # The second interpreter opens its own descriptors, as a second viewer would.
        helper="""import runpy,sys
scan_slot=runpy.run_path(sys.argv[1])['scan_slot']
with scan_slot():
    print('admitted',flush=True)
"""
        import select
        p=None
        with patch.dict(os.environ,HOME=str(self.root)):
            try:
                with cdr.scan_slot() as waiting:
                    self.assertFalse(waiting())
                    p=subprocess.Popen([sys.executable,"-IBu","-c",helper,str(worker)],stdout=subprocess.PIPE)
                    deadline=time.monotonic()+8
                    while not waiting() and time.monotonic()<deadline:
                        time.sleep(.025)
                    self.assertTrue(waiting())
                    self.assertFalse(select.select([p.stdout],[],[],.15)[0])
                self.assertEqual(p.communicate(timeout=8)[0],b"admitted\n")
                self.assertEqual(p.returncode,0)
            finally:
                if p and p.poll() is None:
                    p.kill()
                    p.communicate()
            with cdr.scan_slot() as waiting:
                self.assertFalse(waiting())
        self.assertFalse(any(f.is_file() for f in self.root.rglob("*")))

    @unittest.skipUnless(sys.platform=="linux","requires directory locks")
    def test_scanner_refuses_shared_or_redirected_slot(self):
        path=self.root/".local/share/altnet/attachments-v1"
        path.mkdir(parents=True)
        path.chmod(0o755)
        with patch.dict(os.environ,HOME=str(self.root)):
            with self.assertRaises(cdr.Blocked),cdr.scan_slot():
                self.fail("admitted unsafe directory")
            path.rmdir()
            path.symlink_to(self.root)
            with self.assertRaises(cdr.Blocked),cdr.scan_slot():
                self.fail("admitted redirected directory")

    def test_low_memory_restarts_scanner_before_output_and_keeps_slot(self):
        from contextlib import contextmanager
        events=[]
        @contextmanager
        def slot():
            events.append("lock")
            try:yield lambda:False
            finally:events.append("unlock")
        @contextmanager
        def engine():
            events.append("start")
            def scan(data):
                events.append(data)
                if data==b"blocked":raise cdr.Blocked()
            try:yield scan
            finally:events.append("stop")
        with patch.object(cdr,"scan_slot",slot),patch.object(cdr,"clip_engine",engine):
            with self.assertRaises(cdr.Blocked):
                with cdr.clip_scanner() as (check,waiting,release):
                    check(b"source")
                    release()
                    events.append("encode")
                    self.assertFalse(waiting())
                    check(b"blocked")
        self.assertEqual(events,["lock","start",b"source","stop","encode","start",b"blocked","stop","unlock"])

    def test_stream_rereads_overlap_even_on_last_byte(self):
        size=60*2048
        data=os.urandom(size*2+1)
        seen=[]
        with patch.object(cdr,"MIB",2048),patch.object(cdr,"scan",side_effect=seen.append):
            cdr.stream_scan(io.BytesIO(data))
        self.assertEqual(seen,[data[:size],data[size-65536:2*size],data[2*size-65536:]])

    def test_digest_before_save_and_bounds(self):
        data = b"example"
        for kind, size, n in [("txt", len(data), len(data)), ("txt", cdr.STREAM_LIMIT+1, 0),
                              ("zip", len(data), 0), ("txt", len(data), cdr.STREAM_BLOCK+1)]:
            spec = dict(kind=kind, size=size, receive=True, cid=cid(data+b"wrong"))
            request = json.dumps(spec).encode()+b"\n"+json.dumps(dict(n=n)).encode()+b"\n"+data
            p = subprocess.run([sys.executable, "-IB", str(worker), "--stream"],
                               input=request, capture_output=True, timeout=15, env=self.env)
            self.assertEqual(p.returncode, 10)
            self.assertNotIn(data, p.stdout)
            self.assertFalse((self.root/"Downloads").exists())
            self.assertFalse(any(f.is_file() for f in self.root.rglob("*")))

    def test_text_clean_before_digest_and_second_scan(self):
        data = b"\xef\xbb\xbf"+b"a"*(cdr.MIB-1)+b"\r\n"+b"b"*16
        expected = b"a"*(cdr.MIB-1)+b"\n"+b"b"*16
        clean = io.BytesIO()
        with patch.object(cdr, "scan") as scan:
            row = cdr.stream_clean(io.BytesIO(data), clean, "txt")
            self.assertEqual(scan.call_count, 2)
            self.assertEqual(scan.call_args.args[0], expected)
        self.assertEqual(row["cid"], cid(expected))
        self.assertEqual(clean.read(), expected)
        with patch.object(cdr, "scan", side_effect=[None, cdr.Blocked()]):
            with self.assertRaises(cdr.Blocked):
                cdr.stream_clean(io.BytesIO(data), io.BytesIO(), "txt")

    def test_binary_or_hidden_control_rejected(self):
        for data in [b"PK\x03\x04", b"MZ...", b"#!bin", b"\x00", b"\x80", "x\u202e".encode()]:
            with self.assertRaises((cdr.Blocked, UnicodeError)):
                cdr.stream_text(io.BytesIO(data), io.BytesIO())

    @unittest.skipUnless(os.environ.get("ALTNET_LIVE_CDR") == "1", "Requires ClamAV and FFmpeg")
    def test_both_ends_video_and_metadata(self):
        path = self.root/"source.webm"
        subprocess.run(["ffmpeg","-nostdin","-loglevel","error","-f","lavfi","-i","testsrc2=s=320x240:r=12",
                        "-f","lavfi","-i","sine=frequency=440","-t","1","-c:v","libvpx-vp9","-c:a","libopus",
                        "-metadata","title=SECRET_SYNTHETIC",str(path)],check=True,timeout=40)
        data = path.read_bytes()
        self.assertIn(b"SECRET_SYNTHETIC", data)
        for receive in (False, True):
            with subprocess.Popen([sys.executable, "-IB", str(worker), "--stream"], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, env=self.env) as p:
                def step(obj,payload=b""):
                    p.stdin.write(json.dumps(obj).encode()+b"\n"+payload)
                    p.stdin.flush()
                    kind, size = struct.unpack(">BI",p.stdout.read(5))
                    result = p.stdout.read(size)
                    return result if kind else json.loads(result)
                self.assertTrue(step(dict(kind="webm",size=len(data),receive=receive,cid=cid(data)))["ok"])
                self.assertTrue(step(dict(n=len(data)),data)["ok"])
                deadline = time.monotonic()+210
                while time.monotonic()<deadline:
                    status = step(dict(phase="poll"))
                    if not status.get("working"):
                        break
                    time.sleep(.5)
                self.assertEqual(status["kind"], "webm")
                self.assertFalse((self.root/"Downloads").exists())
                if not receive:
                    data = step(dict(phase="read"))
                    self.assertEqual(status["cid"],cid(data))
                    self.assertNotIn(b"SECRET_SYNTHETIC", data)
                    p.terminate()
                else:
                    saved = self.root/"Downloads"/step(dict(phase="save"))["name"]
                    self.assertEqual(status["cid"],cid(saved.read_bytes()))
                    self.assertNotIn(b"SECRET_SYNTHETIC",saved.read_bytes())
                    info = subprocess.check_output(["ffprobe","-v","error","-show_entries","stream=codec_name",
                                                    "-of","csv=p=0",str(saved)]).decode()
                    self.assertIn("vp9", info)
                    self.assertIn("opus", info)


if __name__ == "__main__":
    unittest.main()
