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

    def test_only_completed_deposits_can_be_fetched_by_recipient(self):
        volunteer=store.peer_key("f"*64,"9"*64)
        self.local("send",self.payload,helper=volunteer)
        self.assertEqual(self.serve({"mode":"offers"},self.peer),b"[]")
        [offer]=json.loads(self.serve({"mode":"offers"},volunteer))
        self.assertEqual(offer["target"],self.peer)
        self.assertNotIn("digest",json.loads(self.serve({"list":True}))[0])
        box=dict(owner="0"*64,profile="fast",issuer="c"*64,device="2"*64)
        source=store.peer_key(box["issuer"],box["device"])
        def remote(who,**params):
            return store.serve("fast",box["owner"],who,params)
        def local(action,data=b"",**opt):
            return store.local(dict(box,action=action,**opt),data)
        def piece(n):
            return self.serve(dict(mode="pick",id=self.file,part=n),volunteer)
        self.assertEqual(local("keep",**offer),b"0")
        local("seal",piece(0),part=0,id=self.file)
        self.assertEqual(local("keep",**offer),b"1")
        self.assertEqual(remote(self.peer,mode="forward",origin=source),b"[]")
        self.assertEqual(remote(source,mode="proof",id=self.file),b"-")
        with self.assertRaises(ValueError):
            remote(self.peer,mode="forward",origin=source,id=self.file,part=0)
        self.assertEqual(local("seal",b"x"*55,part=1,id=self.file),b"corrupt")
        self.assertEqual(local("held"),b"[]")
        local("keep",**offer)
        for pos in (0,1):local("seal",piece(pos),part=pos,id=self.file)
        self.local("forget")
        self.assertEqual(remote(source,mode="proof",id=self.file).decode(),offer["digest"])
        self.assertEqual(remote(volunteer,mode="forward",origin=source),b"[]")
        self.assertEqual(remote(self.peer,mode="forward",origin=volunteer),b"[]")
        with self.assertRaises(ValueError):
            remote(volunteer,mode="forward",origin=source,id=self.file,part=0)
        parts=[remote(self.peer,mode="forward",origin=source,id=self.file,part=n) for n in (0,1)]
        self.assertEqual(b"".join(parts),self.payload)
        local("drop",id=self.file)
        self.assertEqual(remote(self.peer,mode="forward",origin=source),b"[]")

    def test_large_and_tor_batch_bounds(self):
        data=b"v"*store.CHUNK*60
        self.local("send",data,profile="anon")
        def batch(**q):
            return store.serve("anon",self.base["owner"],self.peer,dict(id=self.file,**q))
        self.assertEqual(batch(part=52,span=8),data[52*store.CHUNK:])
        for span in (0,True,9,65):
            with self.assertRaises(ValueError):batch(part=0,span=span)
        with self.assertRaises(ValueError):batch(part=59,span=2)
        with self.assertRaises(ValueError):self.serve(dict(id=self.file,part=0,span=2))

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
        for part in (True,-1,342,1.0,"0"):
            with self.assertRaises(ValueError):
                self.serve(dict(id=self.file,part=part))
        with self.assertRaises(ValueError):
            self.serve({"list":True,"peer":self.peer})


if __name__=="__main__":
    unittest.main()
