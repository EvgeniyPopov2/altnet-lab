"""Доверие к каталогу, его срок и обработка смены служб без доступа к сети."""
import asyncio
import json
import os
from pathlib import Path
import runpy
import sqlite3
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from cryptography.exceptions import InvalidSignature,InvalidTag
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

folder=Path(__file__).resolve().parents[1]/"browser/tor-browser/linux"
api=runpy.run_path(str(folder/"meeting_catalog.py"))


class Trust(unittest.TestCase):
    def setUp(self):
        self.seed,self.reader=os.urandom(32),os.urandom(32)
        self.pub=Ed25519PrivateKey.from_private_bytes(self.seed).public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)
        self.rows=[dict(address="201::11",pin="a"*64,access="b"*64)]
        self.now=int(time.time())
        db=sqlite3.connect(":memory:",isolation_level=None)
        self.addCleanup(db.close)
        self.sync=SimpleNamespace(mail=SimpleNamespace(db=db))
        self.config=dict(issuer=self.pub.hex(),readKey=self.reader.hex(),mirrors=["202::1","202::2"])

    def sign(self,rev,rows=None,now=None):
        return api["issue"](self.rows if rows is None else rows,self.seed,self.reader,rev,self.now if now is None else now)

    def test_only_issuer_can_add_or_revoke_and_only_members_read(self):
        packet=self.sign(1)
        self.assertNotIn(b"201::11",packet)
        self.assertNotIn(b"b"*64,packet)
        self.assertIsNone(api["verify"](packet,self.pub,self.now)[2])
        self.assertEqual(api["verify"](packet,self.pub,self.now,self.reader)[2],api["entries"](self.rows))
        with self.assertRaises(InvalidTag):api["verify"](packet,self.pub,self.now,os.urandom(32))
        rogue=api["issue"](self.rows,os.urandom(32),self.reader,14,self.now)
        for bad in (rogue,packet[:-1]+bytes([packet[-1]^1])):
            with self.assertRaises(InvalidSignature):api["verify"](bad,self.pub,self.now,self.reader)

    def test_stale_mirror_cannot_undo_revocation_even_after_restart(self):
        cat=api["Catalog"](self.sync,self.config)
        old=self.sign(1)
        cat.accept(old)
        self.assertTrue(cat.current())
        cat.accept(self.sign(2,[]))
        cat.accept(old)
        cat.accept(self.sign(2))
        reopened=api["Catalog"](self.sync,self.config)
        self.assertEqual((reopened.current(),reopened.rev),([],2))
        cat.accept(self.sign(3))
        with patch.object(api["time"],"time",return_value=self.now+api["MAX_AGE"]):
            self.assertEqual(cat.current(),[])
            self.assertEqual(api["Catalog"](self.sync,self.config).current(),[])
            with self.assertRaises(ValueError):cat.accept(self.sign(4,now=self.now))
        with self.assertRaises(ValueError):cat.accept(self.sign(5,now=self.now+120))

    def test_cold_start_includes_only_mirrors_and_only_mesh_is_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            file=Path(tmp)/"network.json"
            self.assertIsNone(api["open_network"](self.sync,file))
            file.write_text(json.dumps(self.config))
            self.assertEqual(api["open_network"](self.sync,file).current(),[])
            for address in ("127.0.0.1","2001:db8::1","201::2%eth0",123):
                with self.assertRaises(ValueError):self.sign(1,[dict(self.rows[0],address=address)])
                file.write_text(json.dumps(dict(self.config,mirrors=[address])))
                with self.assertRaises(ValueError):api["open_network"](self.sync,file)
        with self.assertRaises(ValueError):self.sign(1,self.rows*2)

    def test_parallel_sessions_cannot_replace_a_newer_catalog(self):
        a=api["Catalog"](self.sync,self.config)
        b=api["Catalog"](self.sync,self.config)
        a.accept(self.sign(5,[]))
        b.accept(self.sign(1))
        self.assertEqual((b.rev,b.current()),(5,[]))


class Switching(unittest.IsolatedAsyncioTestCase):
    async def test_healthy_mirror_can_populate_empty_cache_while_issuer_is_unreachable(self):
        seed,reader=os.urandom(32),os.urandom(32)
        pub=Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)
        config=dict(issuer=pub.hex(),readKey=reader.hex(),mirrors=["202::1","202::2"])
        db=sqlite3.connect(":memory:",isolation_level=None)
        self.addCleanup(db.close)
        cat=api["Catalog"](SimpleNamespace(lobby=Mock(),mail=SimpleNamespace(db=db)),config)
        packet=api["issue"]([dict(address="201::2",pin="a"*64,access="b"*64)],seed,reader,7,int(time.time()))
        async def reply(bound,address):
            if address==config["mirrors"][0]:await asyncio.Event().wait()
            return packet
        with patch.dict(api["Catalog"].follow.__globals__,fetch=reply):
            task=asyncio.create_task(cat.follow())
            try:
                for _ in range(30):
                    await asyncio.sleep(.005)
                    if cat.current():break
                self.assertEqual(cat.rev,7)
                self.assertEqual(cat.current()[0][0],"201::2")
            finally:
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)

    async def test_malformed_enrollment_never_uses_the_old_list(self):
        directory=runpy.run_path(str(folder/"meeting_directory.py"))
        legacy=Mock()
        with patch.object(directory["runpy"],"run_path",return_value={"open_network":Mock(side_effect=ValueError()),"ERRORS":(ValueError,)}), patch.dict(directory["discover"].__globals__,configured=legacy):
            await directory["discover"](Mock())
        legacy.assert_not_called()

    async def test_failed_primary_tries_backup_in_same_cycle_and_cancels_worker(self):
        directory=runpy.run_path(str(folder/"meeting_directory.py"))
        a=("202::1",b"a",b"k")
        b=("202::2",b"b",b"l")
        contact=Mock()
        contact.meeting.offers.return_value=([{"slot":"dummy"}],{})
        service=Mock()
        service.current.return_value=[a,b]
        service.follow=asyncio.Event().wait
        attempted=[]
        done=asyncio.Event()
        async def query(sync,endpoint,offers):
            attempted.append(endpoint)
            if endpoint==a:raise ConnectionRefusedError()
            done.set()
            return []
        with patch.object(directory["runpy"],"run_path",return_value={"open_network":lambda _:service,"ERRORS":(ValueError,)}),patch.dict(directory["discover"].__globals__,query=query):
            task=asyncio.create_task(directory["discover"](contact))
            try:await asyncio.wait_for(done.wait(),1)
            finally:
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)
        self.assertEqual(attempted,[a,b])
        service.wake.set.assert_called_once()


if __name__=="__main__":unittest.main()
