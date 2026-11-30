import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from bridge_sources import ARCHIVE, DIST, INDEX, Sources
from site_mesh import MeshRoute


class Policy(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.routes=[MeshRoute("tun0","201::1",f"201::{n}",17889) for n in range(2,9)]
        self.source=Sources(self.root/"catalog",self.root/"key","gpgv",mesh_routes=lambda:self.routes)
        self.digest="1"*64

    def test_official_failover_preserves_version_and_tor_route(self):
        filename = "16.0.3/tor-expert-bundle-linux-x86_64-16.0.3.tar.gz"
        main, backup = DIST + filename, ARCHIVE + filename
        catalog_page = f'<a href="{main}">Stable</a>'.encode()
        directories = b'<a href="9.5/">old</a><a href="16.0.3/">stable</a><a href="17.0a1/">alpha</a>'
        directories += b'<a href="//example.org/99.0/">unknown origin</a>'
        scenarios = [
            ({INDEX: catalog_page, main+".asc": b"sig", main: b"bundle"}, "official", [INDEX, main+".asc", main]),
            ({DIST: directories, main+".asc": b"sig", main: b"bundle"}, "official", [INDEX, DIST, main+".asc", main]),
            ({INDEX: catalog_page, main+".asc": b"sig", backup+".asc": b"sig", backup: b"bundle"},
             "official_archive", [INDEX, main+".asc", main, backup+".asc", backup]),
            ({ARCHIVE: directories, backup+".asc": b"sig", backup: b"bundle"},
             "official_archive", [INDEX, DIST, ARCHIVE, backup+".asc", backup]),
        ]
        self.source.route = lambda: 9150
        for resources, status, expected in scenarios:
            with self.subTest(status=status, urls=expected):
                def serve(url, path, limit, cancelled, port):
                    self.assertFalse(cancelled())
                    self.assertEqual(port, 9150)
                    if url not in resources:
                        raise OSError("unavailable")
                    path.write_bytes(resources[url])

                with patch("bridge_sources.fetch", side_effect=serve) as fetch, patch.object(self.source, "accept") as accept:
                    self.assertTrue(self.source.refresh(lambda: False))
                    accept.assert_called_once()
                    self.assertEqual(self.source.status, status)
                    self.assertEqual([call.args[0] for call in fetch.call_args_list], expected)

    def test_unchanged_signature_saves_bandwidth_and_missing_files_get_repaired(self):
        filename = "16.0.3/tor-expert-bundle-linux-x86_64-16.0.3.tar.gz"
        self.source.current = {"sha256": self.digest}
        self.source.route = lambda: 9150
        cached = self.source.root / self.digest
        cached.mkdir()
        files = {INDEX: f'<a href="{DIST}{filename}">stable</a>'.encode(),
                 DIST + filename + ".asc": b"signature", DIST + filename: b"bundle"}
        def serve(url, dest, *args):
            dest.write_bytes(files[url])
        for missing in (None, "signature", "bundle"):
            with self.subTest(missing=missing):
                for name in ("signature", "bundle"):
                    (cached / name).write_bytes(name.encode())
                if missing:
                    (cached / missing).unlink()
                with patch("bridge_sources.fetch", side_effect=serve) as fetch, patch.object(self.source, "accept") as accept:
                    self.assertTrue(self.source.refresh(lambda: False))
                    self.assertEqual(fetch.call_count, 3 if missing else 2)
                    self.assertEqual(accept.call_count, 1 if missing else 0)

    def test_bad_signature_retries_the_other_origin_without_replacing_cache(self):
        filename = "16.0.3/tor-expert-bundle-linux-x86_64-16.0.3.tar.gz"
        self.source.current = {"signed_at":9, "sha256":self.digest}
        self.source.route = lambda: 9150
        cached = self.source.root / self.digest
        cached.mkdir()
        (cached/"bundle").write_bytes(b"previous bundle")
        (cached/"signature").write_bytes(b"old")
        def serve(url, destination, limit, cancelled, port):
            data = f'<a href="{DIST}{filename}">stable</a>'.encode() if url==INDEX else b"invalid"
            destination.write_bytes(data)
        with patch("bridge_sources.fetch", side_effect=serve) as fetch, \
                patch("bridge_sources.catalog.load_catalog", side_effect=ValueError("bad signature")) as verify, \
                patch("bridge_sources.download",side_effect=OSError()):
            self.assertFalse(self.source.refresh(lambda:False))
            self.assertEqual(verify.call_count,2)
            self.assertEqual(fetch.call_args.args[0], ARCHIVE + filename)
        self.assertEqual(self.source.current["sha256"], self.digest)
        self.assertEqual((cached/"signature").read_bytes(), b"old")

    def test_route_loss_stops_official_requests(self):
        route = [9150]
        self.source.route = lambda: route[0]
        self.routes.clear()
        def offline(*args):
            route[0] = 0
            raise OSError("disconnected")
        with patch("bridge_sources.fetch", side_effect=offline) as fetch:
            self.assertFalse(self.source.refresh(lambda:False))
            fetch.assert_called_once()
            self.assertEqual(self.source.status,"waiting_tor")

    def test_healthy_download_can_take_longer_than_a_minute(self):
        from email.message import Message
        from bridge_sources import fetch
        from bridge_exchange import transfer_deadline
        source=Mock(status=200,headers=Message())
        chunks=[b"x"*65536]*12
        source.headers["Content-Length"]=str(65536*len(chunks))
        source.read1.side_effect=[*chunks,b""]
        path=self.root/"download"
        with patch("bridge_sources.http.client.HTTPSConnection") as connect, \
                patch("bridge_sources.time.monotonic",side_effect=range(0,140,10)):
            connect.return_value.getresponse.return_value=source
            fetch("https://dist.torproject.org/test",path,2**20,lambda:False,9050)
        self.assertEqual(path.stat().st_size,len(chunks)*65536)
        self.assertEqual(transfer_deadline(10,0),70)
        self.assertLessEqual(transfer_deadline(10,96<<20),10+3*3600)

    def test_revoke_while_fetching(self):
        def fetch(route,path,dest,limit,cancelled):
            self.assertFalse(cancelled())
            if path=="/v1/catalog":dest.write_text(self.digest)
            else:
                self.routes.clear()
                self.assertTrue(cancelled())
                raise InterruptedError()
        with patch("bridge_sources.download",side_effect=fetch),patch.object(self.source,"accept") as accept:
            self.assertFalse(self.source.refresh(lambda:False))
            accept.assert_not_called()

    def test_peer_rotation_and_strict_digest(self):
        checked=[]
        def invalid(route,path,dest,*args):
            checked.append(route)
            dest.write_text("http://invalid.example/")
        with patch("bridge_sources.download",side_effect=invalid),patch.object(self.source,"accept") as accept:
            for _ in range(2):self.assertFalse(self.source.refresh(lambda:False))
            self.assertEqual(set(checked),set(self.routes));self.assertEqual(len(checked),8)
            accept.assert_not_called()

    def test_mirror_only_exposes_published_vendor_files(self):
        self.source.current={"sha256":self.digest,"signed_at":11}
        for name in ("/connection.json","/v1/../manual","/v1/"+self.digest+"/private","/v1/other/bundle"):
            self.assertIsNone(self.source.mirror_file(name))
        self.assertEqual(self.source.mirror_file("/v1/catalog"),self.digest.encode())

    def test_rollback_before_any_persistent_copy(self):
        self.source.current={"sha256":self.digest,"signed_at":12}
        (self.root/"bundle").write_bytes(b"test catalog")
        (self.root/"signature").write_bytes(b"test signature")
        for stamp in (11,12):
            with patch("bridge_sources.catalog.load_catalog",return_value={"sha256":"2"*64,"signed_at":stamp}):
                with self.assertRaises(ValueError):
                    self.source.accept(self.root/"bundle",self.root/"signature")
        self.assertEqual(list(self.source.root.iterdir()),[])


if __name__=="__main__":unittest.main()

