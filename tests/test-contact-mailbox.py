"""Проверки срока, подтверждений, изоляции адресата и очереди Эфира без сетевого стенда."""
import os
from pathlib import Path
import runpy
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from cryptography.exceptions import InvalidTag

sync=runpy.run_path(str(Path(__file__).resolve().parents[1]/"browser/tor-browser/linux/contact_sync.py"))
Mailbox,Sync,seal,unseal=[sync[k] for k in ("Mailbox","Sync","seal","unseal")]
device="a"*64
issuer="b"*64
offer="e"*64

class Notifications(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/"mail.sqlite"
        self.key=os.urandom(32)
        self.pair=os.urandom(32)
        self.store=Mailbox(self.path,self.key)
        self.addCleanup(lambda:self.store.db.close())
        self.rec=Sync(SimpleNamespace(me={"id":device,"device":device,"certificate":"QUJD"}))
        self.rec.mail=self.store
        self.peer={"key":self.pair,"id":issuer,"tx":"t"*43,"auth":"a"*43}
        self.tag="i"*43
        self.rec.in_tags={self.tag:self.peer}
        self.rec.peers={issuer:self.peer}
        self.now=int(time.time())

    def message(self):
        return {"tag":self.tag,"expires":self.now+sync["TTL"],"box":seal(self.pair,"missed:"+device,{"offer":offer,"at":self.now})}

    def test_receipt_survives_restart_and_deduplicates(self):
        item=self.message()
        self.rec.ingest(self.peer,[item,item])
        self.assertEqual(len(self.store.rows("in")),1)
        self.assertNotIn(issuer.encode(),self.path.read_bytes())
        self.store.db.close()
        self.store=self.rec.mail=Mailbox(self.path,self.key)
        with patch("time.time",return_value=self.now+10):
            self.assertEqual([m["offer"] for m in self.rec.missed()],[offer])
            self.rec.seen(offer)
            self.rec.ingest(self.peer,[item])
            self.assertEqual(self.rec.missed(),[])
        with patch("time.time",return_value=self.now+sync["TTL"]+400):
            self.store.prune()
            self.assertEqual(self.store.rows("seen"),[])
            self.rec.ingest(self.peer,[item])
            self.assertEqual(self.store.rows("in"),[])

    def test_relay_cannot_open_or_modify_notice(self):
        item=self.message()
        with self.assertRaises(InvalidTag):unseal(os.urandom(32),"missed:"+device,item["box"])
        with self.assertRaises(InvalidTag):unseal(self.pair,"missed:"+issuer,item["box"])
        raw=bytearray(sync["binary"](item["box"])); raw[-1]^=1
        with self.assertRaises(InvalidTag):self.rec.ingest(self.peer,[{**item,"box":sync["b64"](raw)}])
        self.assertEqual(self.store.rows("in"),[])
        self.rec.in_tags={}
        self.rec.ingest(self.peer,[item,item])
        self.assertEqual(self.rec.collect(set()),[])
        self.assertEqual(self.rec.collect({self.tag}),[item])

    def test_reconfirmed_contact_does_not_resurrect_older_mail(self):
        item=self.message()
        self.peer["since"]=self.now+1
        self.rec.ingest(self.peer,[item])
        self.assertEqual(self.store.rows("in"),[])
        self.peer["since"]=self.now-1
        self.rec.ingest(self.peer,[item])
        with patch("time.time",return_value=self.now+12):
            self.assertEqual(len(self.rec.missed()),1)
            self.rec.peers={}
            self.assertEqual(self.rec.missed(),[])
            self.peer["since"]=self.now+5
            self.rec.peers={issuer:self.peer}
            self.assertEqual(self.rec.missed(),[])

    def test_group_queue_rolls_back_on_storage_failure(self):
        with self.assertRaises(ValueError):
            with self.store.transaction():
                self.store.put("out","a","1",{"entry":1},self.now+150,1)
                self.store.put("out","b","2",{"entry":2},self.now+150,1)
        self.assertEqual(self.store.rows("out"),[])

if __name__=="__main__":unittest.main()

