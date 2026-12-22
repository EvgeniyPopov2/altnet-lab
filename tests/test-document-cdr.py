"""Run with python3 -IB tests/test-document-cdr.py. Live tests require the Ubuntu client tools."""
import importlib.util
from io import BytesIO
import os
from pathlib import Path
import stat
import subprocess
import sys
import unittest
from unittest.mock import patch
import zipfile

module = Path(__file__).resolve().parents[1]/"browser/tor-browser/linux/document_cdr.py"
if os.environ.get("ALTNET_INSTALLED_CDR") == "1":
    module = Path("/opt/altnet-browser/Browser/altnet-linux/document_cdr.py")
spec = importlib.util.spec_from_file_location("cdr", module)
cdr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cdr)


def pack(items, comment=b"secret", compression=zipfile.ZIP_DEFLATED):
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", compression=compression) as archive:
        archive.comment = comment
        for path, data in items:
            archive.writestr(path, data)
    return buf.getvalue()


def clean(raw):
    return cdr.sanitize("zip", raw, cdr.Budget())[1]


class MessageTests(unittest.TestCase):
    def test_animation_rebuilt_without_comments(self):
        from PIL import Image
        raw = BytesIO()
        a, b = [Image.new("RGB", (380, 128), color) for color in ("red", "blue")]
        a.save(raw, format="GIF", save_all=True, append_images=[b], duration=120, comment=b"secret")
        for kind, width in (("gif", 360), ("animated", 192)):
            clean = cdr.animation(kind, raw.getvalue())
            self.assertNotIn(b"secret", clean)
            with Image.open(BytesIO(clean)) as safe:
                self.assertEqual(safe.width, width)
                self.assertEqual(safe.n_frames, 2)
                self.assertEqual(safe.info["duration"], 120)

    def test_static_or_oversized_animation_denied(self):
        from PIL import Image
        for size in (32, 1025):
            raw = BytesIO()
            Image.new("RGB", (size, 20)).save(raw, format="GIF")
            with self.assertRaises(cdr.Blocked):
                cdr.animation("animated", raw.getvalue())
        with self.assertRaises(cdr.Blocked):
            cdr.animation("gif", b"<svg/>")
        with self.assertRaises(cdr.Blocked):
            cdr.recording("circle", b"OggS")

    def test_small_host_releases_signature_memory(self):
        for total, available, keep in ((2000000, 1000000, False), (4000000, 700000, False),
                                       (4000000, 1000000, True)):
            info = f"MemTotal: {total} kB\nMemAvailable: {available} kB\n"
            with patch.object(cdr.Path, "read_text", return_value=info):
                self.assertEqual(cdr.decoder_headroom(), keep)
        with patch.object(cdr.Path, "read_text", side_effect=OSError):
            self.assertFalse(cdr.decoder_headroom())

    def test_no_media_via_archive_or_large_operation(self):
        self.assertFalse(cdr.MESSAGES & cdr.FORMATS)
        with patch.object(cdr, "LIMIT", cdr.TRANSFER_LIMIT), self.assertRaises(cdr.Blocked):
            cdr.message_job("voice", b"OggS")


class ArchiveTests(unittest.TestCase):
    def test_metadata_does_not_change_content_id(self):
        item = zipfile.ZipInfo("office/private.txt", date_time=(2026, 6, 5, 10, 0, 0))
        item.external_attr = (stat.S_IFREG | 0o755) << 16
        item.comment = b"secret"
        first = clean(pack([(item, b"\xef\xbb\xbfhello\r\n")]))
        second = clean(pack([("other.txt", b"hello\n")], b"different"))
        self.assertEqual(first, second)
        self.assertNotIn(b"secret", first)
        with zipfile.ZipFile(BytesIO(first)) as z:
            self.assertEqual(z.namelist(), ["file-01.txt"])
            self.assertEqual(z.read(z.namelist()[0]), b"hello\n")
            i = z.infolist()[0]
            self.assertEqual(i.date_time, (1980, 1, 1, 0, 0, 0))
            self.assertEqual(i.external_attr >> 16, stat.S_IFREG | 0o600)
            self.assertFalse(i.comment or i.extra or z.comment)

    def test_whole_archive_blocked_if_one_member_is_unsafe(self):
        for name in ("../a.txt", "a/../b.txt", "/a.txt", r"c:\a.txt", "a.exe", "a.html",
                     "a\u202etxt.txt", "a.sh", "a.rar", "a.iso", "A.TXT"):
            with self.subTest(name=name), self.assertRaises(cdr.Blocked):
                clean(pack([("a.txt", b"safe"), (name, b"unsafe")]))
        for mode in (stat.S_IFLNK, stat.S_IFIFO, stat.S_IFBLK, stat.S_IFSOCK):
            item = zipfile.ZipInfo("a.txt")
            item.external_attr = (mode | 0o644) << 16
            with self.assertRaises(cdr.Blocked):
                clean(pack([(item, b"hello")]))

    def test_bounds_and_format(self):
        raw = pack([("a.txt", b"hello")])
        inner = pack([("raw.zip", raw)])
        self.assertTrue(clean(inner))
        for bad in (b"MZ"+raw, raw+b"tail", raw[:-1], pack([]), pack([("a.zip", inner)]),
                    pack([("a.txt", b"a"*65536)]), pack([(str(i)+".txt", b"a") for i in range(25)]),
                    pack([("a.txt", b"#!")]), pack([("a.txt", b"abc\0def")]),
                    raw.replace(b"PK\x01\x02\x14\x03\x14\x00\x00", b"PK\x01\x02\x14\x03\x14\x00\x01")):
            with self.assertRaises(cdr.Blocked):
                clean(bad)
        with self.assertRaises(cdr.Blocked):
            cdr.checked("zip", bytes(cdr.LIMIT+1))

    def test_office_active_parts_blocked(self):
        base = [("mimetype", b"application/vnd.oasis.opendocument.text"),
                ("META-INF/manifest.xml", b"<manifest/>")]
        for extra in (("content.xml", b"<script/>"), ("content.xml", b'<a href="file:///tmp/file"/>'),
                      ("content.xml", b'<scripts><x/></scripts>'), ("Basic/foo.xml", b"<x/>"),
                      ("word/vbaProject.bin", b"macro"), ("a.xml", b'<a targetMode="External"/>')):
            parts = [] if extra[0] == "content.xml" else [("content.xml", b"<document/>")]
            with self.assertRaises(cdr.Blocked):
                cdr.check_office(pack(base+parts+[extra]), "odt", cdr.Budget())

    def test_fail_closed_scanner(self):
        with patch.object(cdr, "SCAN_DIR", Path("/nonexistent/clamav")):
            with self.assertRaises(RuntimeError):
                cdr.checked("txt", b"text")
        for code, output in [(1, b"FOUND"), (2, b"stdin: OK"), (0, b""), (0, b"warning\nstdin: OK")]:
            with patch.object(Path, "is_file", return_value=True), patch.object(cdr, "isolate", return_value=[]), \
                    patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], code, output, b"")):
                with self.assertRaises(cdr.Blocked if code == 1 else RuntimeError):
                    cdr.scan(b"test")

    def test_both_scans_are_mandatory(self):
        raw = b"\xef\xbb\xbfHello\r\n"
        def fake(cmd, **kw):
            kw["stdout"].write(b"Hello\n")
            return subprocess.CompletedProcess(cmd, 0)
        with patch.object(cdr, "scan", side_effect=[None, cdr.Blocked()]) as scan, \
                patch.object(subprocess, "run", side_effect=fake):
            with self.assertRaises(cdr.Blocked):
                cdr.checked("txt", raw)
            self.assertEqual([call.args[0] for call in scan.call_args_list], [raw, b"Hello\n"])


@unittest.skipUnless(os.environ.get("ALTNET_LIVE_CDR") == "1", "requires local Ubuntu scanners")
class LiveTests(unittest.TestCase):
    def run_job(self, kind, data):
        proc = subprocess.run([sys.executable, "-IB", str(module), kind], input=data, capture_output=True, timeout=235)
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(proc.stdout)
        return proc.stdout

    def test_large_transfer_does_not_raise_publication_limit(self):
        raw = b"\xef\xbb\xbf"+b"AltNet-safe-"*920000+b"\r\n"
        self.assertLess(cdr.LIMIT, len(raw))
        self.assertEqual(cdr.TRANSFER_LIMIT, 64*1024*1024)
        cmd = [sys.executable, "-IB", str(module)]
        rejected = subprocess.run(cmd+["txt"], input=raw, capture_output=True, timeout=30)
        self.assertEqual((rejected.returncode, rejected.stdout), (10, b""))
        sent = subprocess.run(cmd+["--transfer","txt"], input=raw, capture_output=True, timeout=235)
        self.assertEqual(sent.returncode, 0)
        self.assertTrue(sent.stdout == raw[3:-2]+b"\n")

    def test_received_png_is_rebuilt(self):
        from PIL import Image, PngImagePlugin
        original=Image.new("RGBA",(17,15),(71,63,211,154))
        buf=BytesIO()
        meta=PngImagePlugin.PngInfo()
        meta.add_text("author","secret-owner")
        original.save(buf,"PNG",pnginfo=meta)
        result=self.run_job("png",buf.getvalue())
        self.assertNotIn(b"secret-owner",result)
        with Image.open(BytesIO(result)) as image:
            self.assertEqual(image.tobytes(),original.tobytes())
            self.assertNotIn("author",image.info)

    def test_office_and_pdf_in_zip(self):
        # A tiny, known ODT with a non-visible marker. All conversion is inside the real sandbox.
        raw = pack([
            ("mimetype", b"application/vnd.oasis.opendocument.text"),
            ("content.xml", b'<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
                            b'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" office:version="1.2">'
                            b'<office:body><office:text><text:p>AltNet</text:p></office:text></office:body></office:document-content>'),
            ("meta.xml", b'<office:document-meta xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
                         b'xmlns:dc="http://purl.org/dc/elements/1.1/"><office:meta><dc:creator>secret-owner</dc:creator>'
                         b'</office:meta></office:document-meta>'),
            ("META-INF/manifest.xml", b'<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0">'
                                      b'<manifest:file-entry manifest:full-path="/" manifest:media-type="application/vnd.oasis.opendocument.text"/>'
                                      b'<manifest:file-entry manifest:full-path="meta.xml" manifest:media-type="text/xml"/>'
                                      b'<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/></manifest:manifest>')])
        result = self.run_job("zip", pack([("secret.odt", raw), ("secret.zip", pack([("hidden.txt", b"ok")]))]))
        self.assertNotIn(b"secret", result)
        with zipfile.ZipFile(BytesIO(result)) as z:
            self.assertEqual(z.namelist(), ["file-01.pdf", "file-02.zip"])
            pdf = z.read("file-01.pdf")
        for page in [pdf, self.run_job("pdf", pdf.replace(b"%%EOF", b"% secret-doc\n%%EOF"))]:
            for token in (b"secret", b"/Info ", b"/JavaScript", b"/EmbeddedFiles", b"/Annots"):
                self.assertNotIn(token, page)
            verify = subprocess.check_output(["/usr/bin/pdfinfo", "-"], input=page)
            self.assertRegex(verify, rb"Pages:\s+1\n")
            from PIL import Image
            bitmap = subprocess.check_output(["/usr/bin/pdftoppm", "-scale-to", "850", "-singlefile", "-"], input=page)
            with Image.open(BytesIO(bitmap)) as image:
                self.assertLess(image.convert("L").getextrema()[0], 160)


if __name__ == "__main__":
    unittest.main()
