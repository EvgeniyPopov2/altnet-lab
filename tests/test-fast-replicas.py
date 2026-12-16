"""Локальная политика и границы передачи между проверенными контактами."""
import asyncio
import base64
import hashlib
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch,AsyncMock

root=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root/"scripts"),str(root/"browser/tor-browser/linux")]
import fast_replicas as fast
import network_store as store


class Fast(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        mock=patch.object(store,"STATE",self.root/"policy")
        mock.start()
        self.addCleanup(mock.stop)
        block=b"\xa0"
        raw=b"\x01\x71\x12\x20"+hashlib.sha256(block).digest()
        self.cid="b"+base64.b32encode(raw).decode().lower().rstrip("=")
        head=b"\xa2\x65roots\x81\xd8\x2a\x58\x25\x00"+raw+b"\x67version\x01"
        self.data=bytes([len(head)])+head+bytes([len(raw)+1])+raw+block
        self.id="a"*64
        self.peers=[dict(id=str(n)*64,dev=str(n)*64,route=True) for n in range(1,5)]
        self.sync=SimpleNamespace(me=dict(id=self.id),peers={p["dev"]:p for p in self.peers},
            lobby=SimpleNamespace(room=False,route_current=lambda:True),fetch_copy=AsyncMock(return_value=self.data))
        self.manager=fast.FastCopies(self.sync,{i:[self.cid] for i in [*self.sync.peers,self.id]})
        self.addAsyncCleanup(self.manager.close)
        store.configure(self.root,store.GIB,0)
        self.plan={"site":self.cid,"bytes":len(self.data)}

    def test_explicit_and_scoped(self):
        self.assertFalse(store.consent(self.id)["automatic"])
        store.set_consent(self.id,True,True)
        self.assertFalse(store.consent("b"*64)["automatic"])
        self.assertFalse(store.consent("b"*64)["distribute"])
        store.configure(self.root,0,0)
        self.assertFalse(store.consent(self.id)["automatic"])
        self.assertTrue(store.consent(self.id)["distribute"])
        with self.assertRaises(ValueError):store.set_consent(self.id,True,True)

    def test_release_and_pause(self):
        folder=self.root/"published-car";folder.mkdir()
        (folder/(self.cid+".car")).write_bytes(self.data)
        (folder/"current").write_text(self.cid+" both")
        self.assertIsNone(fast.active(self.id,[self.cid]))
        store.set_consent(self.id,False,True)
        self.assertIsNone(fast.active(self.id,[]))
        self.assertEqual(fast.active(self.id,[self.cid])[1],len(self.data))
        (folder/"current").write_text(self.cid+" tor")
        self.assertIsNone(fast.active(self.id,[self.cid]))
        (folder/"current").write_text(self.cid+" both")
        (folder/"paused").touch()
        self.assertIsNone(fast.active(self.id,[self.cid]))

    def test_capacity_checked_during_commit(self):
        store.set_consent(self.id,True,False)
        self.assertTrue(store.accepts(store.STATE,self.cid,len(self.data),issuer=self.id))
        store.configure(self.root,store.GIB,2**42)
        with self.assertRaises(ValueError):
            store.pin(self.cid,self.data,state=store.STATE,automatic=True,issuer=self.id)
        self.assertEqual(store.status()["count"],0)

    def test_explicit_delete_prevents_return(self):
        store.set_consent(self.id,True,False)
        store.pin(self.cid,self.data,state=store.STATE,automatic=True,issuer=self.id)
        self.assertEqual(store.read(self.cid),self.data)
        store.fast_remove(self.cid)
        self.assertFalse(store.accepts(store.STATE,self.cid,len(self.data),issuer=self.id))
        with self.assertRaises(ValueError):store.pin(self.cid,self.data,state=store.STATE,automatic=True,issuer=self.id)
        store.pin(self.cid,self.data)
        self.assertEqual(store.read(self.cid),self.data)

    def test_distinct_owners_and_one_extra_only(self):
        m=self.manager
        m.publication=(self.cid,1,None)
        for p in self.peers[:2]:self.assertTrue(m.reserve(p,self.cid))
        self.assertFalse(m.reserve(self.peers[2],self.cid))
        salt="d"*32
        row=dict(salt=salt,tags=[fast.tag(salt,self.cid)])
        for p in self.peers[:2]:m.observe(p,dict(row,relief=True))
        self.assertEqual(m.report()["copies"],2)
        self.assertFalse(m.reserve(self.peers[0],self.cid))
        self.assertTrue(m.reserve(self.peers[2],self.cid))
        self.assertFalse(m.reserve(self.peers[3],self.cid))
        m.observe(self.peers[2],row)
        self.assertEqual(m.report()["copies"],3)
        m.offers[self.peers[0]["dev"]]=(0,row)
        self.assertEqual(m.report()["copies"],2)

    def test_no_disk_statistics_or_invalid_tags(self):
        m=self.manager
        m.pins=[self.cid]
        self.assertFalse(m.announce())
        store.set_consent(self.id,True,False)
        offer=m.announce()
        self.assertEqual(set(offer),{"salt","tags"})
        self.assertNotEqual(offer,m.announce())
        for row in [dict(offer,free=0),dict(offer,relief=1),dict(offer,tags=["x"]),dict(offer,tags=offer["tags"]*257),
                    dict(site=self.cid,bytes=True),dict(site=self.cid,bytes=fast.MAX_CAR+1)]:
            with self.assertRaises(ValueError):fast.parse_offer(row)

    async def test_no_request_without_card_or_during_call(self):
        m=self.manager
        store.set_consent(self.id,True,False)
        p=self.peers[0]
        m.observe(p,self.plan)
        self.sync.lobby.room=True
        await m.tick()
        self.assertIsNone(m.download)
        self.sync.lobby.room=False
        m.sites.clear()
        await m.tick()
        self.sync.fetch_copy.assert_not_awaited()

    async def test_buffer_cannot_commit_after_revocation(self):
        m=self.manager
        store.set_consent(self.id,True,False)
        m.observe(self.peers[0],self.plan)
        await m.tick()
        await m.download["task"]
        self.assertFalse(store.available(self.cid))
        key=m.report()["pending"]
        self.assertTrue(key)
        self.assertEqual((await m.command(dict(op="chunk",id=key,offset=0)))["cid"],self.cid)
        store.set_consent(self.id,False,False)
        with self.assertRaises(ValueError):await m.command(dict(op="commit",id=key,cid=self.cid))
        self.assertFalse(store.available(self.cid))

    async def test_corrupt_response_does_not_reach_commit(self):
        m=self.manager
        store.set_consent(self.id,True,False)
        m.observe(self.peers[0],self.plan)
        self.sync.fetch_copy.return_value=self.data[:-1]+b"x"
        await m.tick()
        await m.download["task"]
        self.assertIsNone(m.report()["pending"])
        self.assertFalse(store.available(self.cid))


    async def test_prefer_unloaded_and_rotate_then_retry(self):
        m=self.manager
        salt="a"*32
        row=dict(salt=salt,tags=[fast.tag(salt,self.cid)])
        for i,p in enumerate(self.peers):m.observe(p,dict(row,relief=True) if i==0 else row)
        m.offers[self.peers[3]["dev"]]=(0,row)
        for expected in [1,2]:
            key=m.lookup(self.cid)
            await m.download["task"]
            self.assertEqual(self.sync.fetch_copy.await_args.args[0],self.peers[expected])
            self.assertEqual(m.report()["pending"],None)
            await m.command(dict(op="drop",id=key))
        self.sync.fetch_copy.side_effect=[OSError(),ValueError(),self.data]
        key=m.lookup(self.cid)
        await m.download["task"]
        self.assertEqual(m.download["source"],self.peers[0]["dev"])
        self.assertEqual(self.sync.fetch_copy.await_count,5)
        with self.assertRaises(ValueError):await m.command(dict(op="commit",id=key,cid=self.cid))
        self.assertFalse(store.available(self.cid))

    async def test_call_during_download_cancels_and_drops_buffer(self):
        m=self.manager
        store.set_consent(self.id,True,False)
        m.observe(self.peers[0],self.plan)
        started=asyncio.Event()
        async def hold(*args):
            started.set()
            await asyncio.Event().wait()
        self.sync.fetch_copy.side_effect=hold
        await m.tick()
        job=m.download
        await asyncio.wait_for(started.wait(),3)
        self.sync.lobby.room=True
        await m.tick()
        await asyncio.gather(job["task"],return_exceptions=True)
        self.assertTrue(job["task"].cancelled())
        self.assertIsNone(m.download)
        self.assertFalse(store.available(self.cid))

    async def test_incomplete_or_expired_offer_cannot_be_committed(self):
        m=self.manager
        store.set_consent(self.id,True,False)
        p=self.peers[0]
        m.observe(p,self.plan)
        await m.tick()
        await m.download["task"]
        key=m.report()["pending"]
        self.assertEqual(await m.command(dict(op="chunk",id="wrong",offset=0)),{})
        for offset in (-1,True,len(self.data)):
            with self.assertRaises(ValueError):await m.command(dict(op="chunk",id=key,offset=offset))
        m.offers[p["dev"]]=(0,self.plan)
        with self.assertRaises(ValueError):await m.command(dict(op="commit",id=key,cid=self.cid))
        m.observe(p,dict(site=self.cid))
        with self.assertRaises(ValueError):await m.command(dict(op="commit",id=key,cid=self.cid))
        self.assertFalse(store.available(self.cid))

    async def test_lost_route_discards_complete_copy_before_write(self):
        m=self.manager
        store.set_consent(self.id,True,False)
        m.observe(self.peers[0],self.plan)
        await m.tick()
        await m.download["task"]
        key=m.report()["pending"]
        self.sync.lobby.route_current=lambda:False
        self.assertEqual(await m.command(dict(op="commit",id=key,cid=self.cid)),{})
        await m.tick()
        self.assertIsNone(m.download)
        self.assertFalse(store.available(self.cid))

    async def test_pressure_transmits_only_a_flag_and_keeps_original(self):
        m=self.manager
        store.set_consent(self.id,True,False)
        store.pin(self.cid,self.data)
        for reserve in (2**42,0):
            store.configure(self.root,store.GIB,reserve)
            await m.refresh()
            offer=m.announce()
            self.assertEqual(set(offer),{"salt","tags","relief"} if reserve else {"salt","tags"})
            self.assertTrue(fast.has_copy(offer,self.cid))
            self.assertEqual(store.read(self.cid),self.data)
            self.assertIsNone(m.lookup(self.cid))
        self.sync.fetch_copy.assert_not_awaited()


if __name__=="__main__":unittest.main()
