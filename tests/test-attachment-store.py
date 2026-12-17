"""Временные базы, только синтетический шифротекст. Запускать под Linux."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"browser/tor-browser/linux"))
import attachment_store as store


class Storage(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home=patch.object(store,"ROOT",Path(tmp.name)/"files")
        home.start()
        self.addCleanup(home.stop)
        self.base=dict(issuer="a"*64,device="b"*64,owner="c"*64,profile="fast")
        self.peer=store.peer_key("a"*64,"b"*64)
        self.file="d"*64
        self.payload=b"z"*store.CHUNK+b"q"*55

    def local(self,action,data=b"",**changes):
        return store.local(dict(self.base,action=action,id=self.file,header="e"*120,**changes),data)

    def serve(self,request,peer=None):
        return store.serve("fast",self.base["owner"],peer or self.peer,request)

    def test_isolation(self):
        self.local("send",self.payload)
        rows=json.loads(self.serve({"list":True}))
        self.assertEqual(rows,[dict(id=self.file,header="e"*120)])
        self.assertEqual(self.serve(dict(id=self.file,part=1)),b"q"*55)
        self.assertEqual(self.local("inbox"),b"[]")
        self.assertEqual(self.local("outbox",profile="anon"),b"[]")
        self.assertEqual(self.local("outbox",owner="f"*64),b"[]")
        stranger=store.peer_key("a"*64,"1"*64)
        self.assertEqual(self.serve({"list":True},stranger),b"[]")
        with self.assertRaises(ValueError):
            self.serve(dict(id=self.file,part=0),stranger)
        self.local("forget",device="1"*64)
        self.assertEqual(self.serve(dict(id=self.file,part=0)),self.payload[:store.CHUNK])
        self.local("forget")
        self.assertEqual(self.serve({"list":True}),b"[]")

    def test_durable_pause_and_order(self):
        self.local("start")
        with self.assertRaises(ValueError):
            self.local("append",b"q"*55,part=1)
        self.local("append",self.payload[:store.CHUNK],part=0)
        self.local("pause")
        for index in (0,1):
            with self.assertRaises(ValueError):
                self.local("append",b"q"*55,part=index)
        row=json.loads(self.local("inbox"))[0]
        self.assertTrue(row["paused"])
        self.assertEqual(row["count"],1)
        self.assertEqual(self.local("read",part=0),self.payload[:store.CHUNK])
        self.local("resume")
        self.local("append",b"q"*55,part=1)
        self.assertEqual(self.serve({"list":True}),b"[]")
        with self.assertRaises(ValueError):
            self.serve(dict(id=self.file,part=1))
        with self.assertRaises(ValueError):
            self.local("append",b"q"*55,part=1)
        self.assertEqual(json.loads(self.local("inbox"))[0]["count"],2)

    def test_expiry(self):
        with patch.object(store.time,"time",return_value=100):
            self.local("send",self.payload)
        self.assertEqual(self.serve({"list":True}),b"[]")
        with self.assertRaises(ValueError):
            self.serve(dict(id=self.file,part=0))
        self.assertEqual(self.local("outbox"),b"[]")

    def test_bounds_and_rollback(self):
        with self.assertRaises(ValueError):
            self.local("send",b"x"*(store.CHUNK+1))
        self.assertEqual(self.local("outbox"),b"[]")
        with self.assertRaises(ValueError):
            self.local("outbox",owner="../other")
        self.local("send",self.payload)
        for part in (True,-1,54,1.0,"0"):
            with self.assertRaises(ValueError):
                self.serve(dict(id=self.file,part=part))
        with self.assertRaises(ValueError):
            self.serve({"list":True,"peer":self.peer})


if __name__=="__main__":
    unittest.main()
