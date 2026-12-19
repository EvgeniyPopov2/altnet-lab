"""Ubuntu only. Test the actual document worker in a disposable home, using synthetic video."""
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager


@unittest.skipUnless(os.environ.get("ALTNET_LIVE_CDR") == "1", "requires local Ubuntu scanners")
class FilmTransfer(unittest.TestCase):
    def test_missing_signatures_deny_video_before_ready(self):
        import runpy
        module = (Path("/opt/altnet-browser/Browser/altnet-linux/document_cdr.py")
                  if os.environ.get("ALTNET_INSTALLED_CDR") == "1"
                  else Path(__file__).resolve().parents[1]/"browser/tor-browser/linux/document_cdr.py")
        worker = runpy.run_path(str(module))
        start = worker["clip_worker"]
        with tempfile.TemporaryDirectory() as home:
            start.__globals__["SCAN_DIR"] = Path(home)
            replies = []
            with self.assertRaises(worker["Blocked"]):
                start(lambda: {}, replies.append)
            self.assertEqual(replies, [])

    def test_roundtrip(self):
        module = (Path("/opt/altnet-browser/Browser/altnet-linux/document_cdr.py")
                  if os.environ.get("ALTNET_INSTALLED_CDR") == "1"
                  else Path(__file__).resolve().parents[1]/"browser/tor-browser/linux/document_cdr.py")
        with tempfile.TemporaryDirectory() as home:
            src = Path(home)/"fixture.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                            "color=c=blue:s=1280x720:r=15:d=18", "-f", "lavfi", "-i",
                            "sine=frequency=470:duration=18", "-threads", "2", "-c:v", "mpeg4",
                            "-c:a", "aac", "-metadata", "title=HIDDEN_TEMP_NAME", str(src)],
                           check=True, timeout=60)
            self.assertIn(b"HIDDEN_TEMP_NAME", src.read_bytes())
            saved = Path(home)/"Downloads"

            @contextmanager
            def worker():
                with subprocess.Popen([sys.executable, "-IBu", str(module), "--stream"],
                                      env=dict(os.environ, HOME=home, TMPDIR=home), cwd=home,
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE) as p:
                    def step(msg, data=b""):
                        p.stdin.write(json.dumps(msg).encode()+b"\n"+data)
                        p.stdin.flush()
                        binary, n = struct.unpack(">BI", p.stdout.read(5))
                        self.assertTrue(0 < n <= 8*196608)
                        payload = p.stdout.read(n)
                        self.assertEqual(len(payload), n)
                        return payload if binary else json.loads(payload)

                    try:
                        yield step, p
                    finally:
                        if p.poll() is None:
                            p.kill()

            def ingest(step, data, **spec):
                self.assertEqual(step(dict(spec, size=len(data))), {"ok": True})
                for pos in range(0, len(data), 65536):
                    block = data[pos:pos+65536]
                    self.assertEqual(step(dict(n=len(block)), block), {"ok": True})

            def wait(step):
                for _ in range(900):
                    result = step(dict(phase="poll"))
                    if not result.get("working"):
                        self.assertNotIn("error", result)
                        return result
                    time.sleep(.5)
                self.fail("worker timeout")

            with worker() as (step, _):
                ingest(step, src.read_bytes(), kind="mp4", receive=False, vod=True)
                info = wait(step)
                self.assertEqual(info["kind"], "film")
                raw = bytearray()
                while len(raw) < info["size"]:
                    raw.extend(step(dict(phase="read")))
            self.assertEqual(info["size"], len(raw))
            self.assertEqual(info["cid"], "cidv1-sha256-"+hashlib.sha256(raw).hexdigest())
            self.assertNotIn(b"HIDDEN_TEMP_NAME", raw)
            self.assertEqual(raw[:8], b"ALTVOD1\n")
            offset = 12+struct.unpack(">I", raw[8:12])[0]
            levels = json.loads(raw[12:offset])["levels"]
            self.assertEqual([x["height"] for x in levels], [120, 180, 540])
            self.assertEqual([len(x["sizes"]) for x in levels], [3, 3, 3])
            # Бит в полном файле был изменён после создания подписанного описания.
            with worker() as (step, p):
                edited = raw.copy()
                edited[-1] ^= 1
                ingest(step, edited, kind="film", receive=True, cid=info["cid"])
                self.assertEqual(p.wait(timeout=10), 10)
            self.assertFalse(saved.exists())

            with worker() as (step, _):
                ingest(step, raw, kind="film", receive=True, cid=info["cid"])
                full = wait(step)
                self.assertEqual(full["kind"], "webm")
                self.assertFalse(saved.exists())
                name = step(dict(phase="save"))["name"]
                self.assertRegex(name, r"^altnet-[a-f0-9]{16}\.webm$")
            output = saved/name
            self.assertEqual(output.stat().st_size, full["size"])
            self.assertNotIn(b"HIDDEN_TEMP_NAME", output.read_bytes())
            streams = json.loads(subprocess.check_output(
                ["ffprobe", "-v", "error", "-count_frames", "-show_entries",
                 "stream=codec_type,height,nb_read_frames", "-of", "json", str(output)],
                timeout=60))["streams"]
            video, audio = sorted(streams, key=lambda x:x["codec_type"], reverse=True)
            self.assertEqual(video["height"], 720)
            self.assertGreaterEqual(int(video["nb_read_frames"]), 269)
            self.assertEqual(audio["codec_type"], "audio")
            self.assertGreater(int(audio["nb_read_frames"]), 850)


if __name__ == "__main__":
    unittest.main()
