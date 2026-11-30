import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from bridge_sources import Sources
from site_mesh import MeshRoute


class Policy(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.routes=[MeshRoute("tun0","201::1",f"201::{n}",17889) for n in range(2,9)]
        self.source=Sources(self.root/"catalog",self.root/"key","gpgv",mesh_routes=lambda:self.routes)
        self.digest="1"*64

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

