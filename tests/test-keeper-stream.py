"""Перенос нескольких порций в одном сеансе. Только временные локальные данные."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"browser/tor-browser/linux"))
import keeper_service as ks
import contact_sync as sync


class Writer:
    def __init__(self):
        self.data=[]
        self.closed=False

    def write(self,data):
        self.data.append(data)

    async def drain(self):
        pass

    def close(self):
        self.closed=True

    def is_closing(self):
        return self.closed


class Streams(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path=Path(folder.name)
        (path/"publisher").write_bytes(os.urandom(32))
        self.v=ks.Vault(path,4,4)
        self.addCleanup(self.v.db.close)
        self.tag="t"*43
        self.key=bytes.fromhex("c"*64)
        self.i="d"*64
        self.origin="a"*64
        self.block=os.urandom(ks.UNIT//2)
        header="Q"*64
        self.meta=dict(id=self.i,origin=self.origin,target="b"*64,lane=0,lanes=3,
            header=header,digest=hashlib.sha256(header.encode()+self.block*2).hexdigest(),
            size=len(self.block)*2,until=int(time.time())+600,
            access=[dict(role="read",tag=self.tag,key=self.key.hex())])
        self.v.begin(self.meta)
        self.v.append(self.i,0,self.block*2)
        with patch.object(ks,"fingerprint",return_value="a"*64):self.srv=ks.Server(self.v)
        self.q=dict(mode="forward",id=self.i,origin=self.origin,part=0)

    async def series(self,change=None,after=None):
        writer=Writer()
        async def next_request(r,timeout):
            if after:after()
            return dict(attachment=dict(self.q,**(change or {"part":1})))
        reader=asyncio.StreamReader()
        reader.feed_eof()
        with patch.object(ks,"read_json",next_request):
            await self.srv.serve_parts(reader,writer,self.tag,dict(attachment=self.q),self.key,None)
        return writer.data

    async def test_bound_and_budget_per_frame(self):
        self.assertEqual((await self.series())[1::2],[self.block]*16)
        self.assertEqual(self.v.usage()["sent"],16*len(self.block))
        self.v.budget=self.v.usage()["sent"]+len(self.block)
        with self.assertRaises(ValueError):await self.series()
        self.assertEqual(self.v.usage()["sent"],17*len(self.block))

    async def test_revocation_between_blocks(self):
        with self.assertRaises(ValueError):await self.series(after=lambda:self.v.sync([]))
        self.assertEqual(self.v.usage()["sent"],len(self.block))

    async def test_scope_and_integrity_checked_on_next_request(self):
        for change in ({"mode":"share"},{"id":"e"*64},{"origin":"b"*64},{"part":2}):
            with self.assertRaises(ValueError):await self.series(change)
        def corrupt():
            with self.v.db:self.v.db.execute("UPDATE blocks SET data=? WHERE pos=1",(bytes(len(self.block)),))
        with self.assertRaises(ValueError):await self.series(after=corrupt)
        self.assertEqual(self.v.usage()["sent"],5*len(self.block))

    async def test_index_to_first_block_is_scoped(self):
        async def series(change=None,revoke=False):
            w=Writer()
            self.w=w
            r=asyncio.StreamReader()
            r.feed_eof()
            requests=[dict(attachment=dict(self.q,**(change or {}))),dict(attachment=dict(self.q,part=1))]
            async def next_request(_reader,_timeout):
                if revoke:self.v.sync([])
                if not requests:raise EOFError()
                return requests.pop(0)
            with patch.object(ks,"read_json",next_request):
                await self.srv.serve_parts(r,w,self.tag,dict(attachment={"mode":"index"}),self.key,None)
        with self.assertRaises(EOFError):await series()
        self.assertEqual(self.w.data[3::2],[self.block,self.block])
        for change in (dict(mode="share"),dict(id="f"*64),dict(origin="e"*64),dict(mode="index")):
            with self.assertRaises(ValueError):await series(change)
            self.assertEqual(len(self.w.data),2)
        with self.assertRaises(ValueError):await series(revoke=True)
        self.assertEqual(len(self.w.data),2)

    def paths(self):
        primary=["201::1","7"*64,17908]
        alternate=["201::2","8"*64,ks.PORT]
        entry=dict(tag=self.tag,peer=self.origin,routes=[primary,alternate],until=123)
        self.srv.active_paths[self.i]={}
        self.v.lease=lambda tag:entry
        return entry,primary,alternate,dict(self.q,mode="share",part=8,span=8)

    async def test_drop_retries_only_the_failed_batch(self):
        entry,a,b,q=self.paths()
        calls=[]
        async def fetch(p,r,msg,n):
            calls.append((r,msg["mode"],msg.get("part")))
            if r==a:raise asyncio.IncompleteReadError(b"bad",n)
            return b"4" if msg["mode"]=="probe" else b"good"
        self.srv.request_piece=fetch
        for pos in (8,16):
            self.assertEqual(await self.srv.routed_piece(4,entry,a,dict(q,part=pos),4),b"good")
        self.assertEqual(calls,[(a,"share",8),(b,"probe",None),(b,"share",8),(b,"share",16)])
        self.assertEqual(self.srv.switches,1)
        self.assertEqual(self.srv.candidates(entry),[b,a])
        self.assertEqual(self.srv.candidates(dict(entry,until=124)),[a,b])
        with patch.object(ks.time,"monotonic",return_value=time.monotonic()+181):
            self.assertEqual(self.srv.candidates(entry),[a,b])

    async def test_alternate_must_have_exact_lane(self):
        entry,a,b,q=self.paths()
        async def fetch(p,r,msg,n):
            if r==a:raise ConnectionResetError()
            self.assertEqual(msg,dict(mode="probe",id=q["id"],origin=q["origin"]))
            return b"3"
        self.srv.request_piece=fetch
        with self.assertRaises(ValueError):await self.srv.routed_piece(4,entry,a,q,4)
        self.assertEqual(self.srv.switches,0)

    async def test_revoke_after_probe_stops_transfer(self):
        entry,a,b,q=self.paths()
        async def fetch(p,r,msg,n):
            if r==a:raise asyncio.TimeoutError()
            self.assertEqual(msg["mode"],"probe")
            self.v.lease=lambda tag:None
            return b"4"
        self.srv.request_piece=fetch
        with self.assertRaises(ValueError):await self.srv.routed_piece(4,entry,a,q,4)
        self.assertFalse(self.srv.preferred)

    async def test_no_retry_after_rejection_or_cancellation(self):
        entry,a,b,q=self.paths()
        for error in (ValueError,asyncio.CancelledError):
            calls=[]
            async def fail(p,r,msg,n):
                calls.append(r)
                raise error()
            self.srv.request_piece=fail
            with self.assertRaises(error):await self.srv.routed_piece(4,entry,a,q,4)
            self.assertEqual(calls,[a])
        with self.assertRaises(ValueError):await self.srv.routed_piece(4,entry,["::1"],q,4)
        self.assertEqual(calls,[a])

    async def test_scoped_survey_avoids_failed_route(self):
        entry,a,b,q=self.paths()
        self.v.db.execute("INSERT INTO leases VALUES(?,?,?,?,?)",(self.origin,self.tag,2**32,"actor","{}"))
        calls=[]
        async def fetch(p,r,msg,n):
            calls.append(r)
            if r==a:raise asyncio.TimeoutError()
            return b"0"
        self.srv.request_piece=fetch
        for _ in range(2):
            rows,busy=await self.srv.survey(self.i,self.origin,[self.origin],6)
            self.assertFalse(busy)
            self.assertEqual(rows[0][2],b)
        self.assertEqual(calls,[a,b,b])
        self.assertEqual(self.srv.alternate_probes,1)

    async def test_watch_distinguishes_original_from_ready_reserve(self):
        members=[str(i)*64 for i in range(8)]
        entries={}
        for i in (0,6):
            tag=str(i)*43
            entries[tag]=dict(peer=members[i],tag=tag,routes=[["201::1","5"*64,ks.PORT]])
            self.v.db.execute("INSERT INTO leases VALUES(?,?,?,?,?)",(members[i],tag,2**32,"actor","{}"))
        self.v.lease=entries.__getitem__
        async def fetch(p,r,msg,n):return b"0"
        self.srv.request_piece=fetch
        covered=set()
        rows,busy=await self.srv.survey(self.i,self.origin,members,6,covered)
        self.assertEqual(covered,{0})
        self.assertEqual(rows[0][1]["peer"],members[0])
        self.assertFalse(busy)
        rows,_=await self.srv.survey(self.i,self.origin,members,6)
        self.assertEqual(rows[0][1]["peer"],members[6])
        self.assertEqual(len(rows),1)

    async def test_six_probes_progress_past_two_stalled_nodes(self):
        members=[str(i)*64 for i in range(6)]
        entries={}
        for i,peer in enumerate(members):
            tag=str(i)*43
            entries[tag]=dict(tag=tag,peer=peer,lane=i,routes=[["201::1","5"*64,ks.PORT]])
            self.v.db.execute("INSERT INTO leases VALUES(?,?,?,?,?)",(peer,tag,2**32,"actor","{}"))
        self.v.lease=entries.__getitem__
        active=peak=0
        ready=asyncio.Event()
        async def fetch(p,r,msg,n):
            nonlocal active,peak
            active+=1
            peak=max(active,peak)
            try:
                lane=p["lane"]
                if lane in (0,1):
                    await ready.wait()
                    raise asyncio.TimeoutError()
                await asyncio.sleep(.01)
                if lane==5:ready.set()
                return str(lane).encode()
            finally:active-=1
        self.srv.request_piece=fetch
        sources,busy=await asyncio.wait_for(self.srv.survey(self.i,self.origin,members,6),2)
        self.assertEqual(set(sources),{2,3,4,5})
        self.assertFalse(busy)
        self.assertEqual((peak,active),(4,0))

    async def test_next_lane_does_not_wait_for_slow_partner(self):
        started=[]
        free=asyncio.Event()
        async def fetch(lane,p,r,q,size):
            started.append(lane)
            if lane==0:await free.wait()
            if lane==2:free.set()
            return lane
        self.srv.routed_piece=fetch
        actual=await asyncio.wait_for(self.srv.collect([(i,i,None) for i in range(4)],{},1),1)
        self.assertEqual(actual,[0,1,2,3])
        self.assertEqual(started,[0,1,2,3])

    def four(self):
        entries={str(i):dict(tag=str(i),lane=i,routes=[["201::1","5"*64,ks.PORT]]) for i in range(4)}
        self.v.lease=entries.__getitem__
        return [(p["lane"],p,p["routes"][0]) for p in entries.values()]

    async def partial(self,budget):
        self.v.budget=budget
        self.calls=[0]*4
        async def connect(p,d):
            n=p["lane"]
            self.calls[n]+=1
            r=asyncio.StreamReader()
            header=json.dumps({"bytes":3}).encode()
            r.feed_data(len(header).to_bytes(4,"big")+header)
            r.feed_data(bytes([n])*(1 if n==1 and self.calls[n]==1 else 3))
            r.feed_eof()
            return r,Writer(),False
        self.srv.connect=connect
        return await self.srv.collect(self.four(),dict(self.q,mode="share",batch=1),3)

    async def test_one_truncated_lane_reuses_three_complete_answers(self):
        self.assertEqual(await self.partial(15),[bytes([n])*3 for n in range(4)])
        self.assertEqual(self.calls,[1,2,1,1])
        self.assertEqual(self.v.usage()["received"],15)

    async def test_truncated_lane_cannot_bypass_remaining_budget(self):
        with self.assertRaises(ValueError):await self.partial(14)
        self.assertEqual(self.v.usage()["received"],12)

    async def test_four_reads_abort_on_denial_revocation_or_second_loss(self):
        for failure in ("denial","revocation","two","persistent"):
            calls=[0]*4
            async def fetch(lane,p,r,q,size):
                calls[lane]+=1
                if lane==0:
                    if failure=="denial":raise ValueError()
                    if failure=="revocation":self.v.lease=lambda tag:None
                    raise ConnectionResetError()
                if lane==3 and failure=="two":raise asyncio.TimeoutError()
                return b"x"
            self.srv.routed_piece=fetch
            error=ValueError if failure in ("denial","revocation") else (asyncio.TimeoutError,ConnectionError)
            with self.assertRaises(error):await self.srv.collect(self.four(),{},1)
            self.assertEqual(calls[0],2 if failure=="persistent" else 1)
            self.assertLessEqual(max(calls[1:]),1)

    async def test_cancel_drains_both_workers_before_return(self):
        started=asyncio.Event()
        active=set()
        async def fetch(lane,p,r,q,size):
            active.add(lane)
            if len(active)==2:started.set()
            try:await asyncio.sleep(10)
            finally:active.remove(lane)
        self.srv.routed_piece=fetch
        task=asyncio.create_task(self.srv.collect(self.four(),{},1))
        await asyncio.wait_for(started.wait(),1)
        self.assertEqual(active,{0,1})
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):await task
        self.assertFalse(active)

    async def test_parallel_pairs_preserve_order(self):
        live=peak=0
        async def fetch(lane,p,r,q,size):
            nonlocal live,peak
            live+=1
            peak=max(peak,live)
            await asyncio.sleep(.01 if p%2==0 else .001)
            live-=1
            return p
        self.srv.routed_piece=fetch
        actual=await self.srv.collect([(i,i,None) for i in range(4)],{},1)
        self.assertEqual(actual,[0,1,2,3])
        self.assertEqual((live,peak),(0,2))

    async def test_failure_cancels_the_other_read(self):
        stopped=asyncio.Event()
        async def fetch(lane,p,r,q,size):
            if p==1:raise ConnectionResetError()
            try:await asyncio.sleep(10)
            finally:stopped.set()
        self.srv.routed_piece=fetch
        with self.assertRaises(ConnectionResetError):
            await self.srv.collect([(0,0,None),(1,1,None)],{},1)
        self.assertTrue(stopped.is_set())

    async def test_repair_closes_at_negotiated_frame_limit(self):
        self.srv.repairs[self.i]={}
        source={"tag":self.tag}
        self.v.lease=lambda tag:source
        writers=[]
        async def connect(p,d):
            writer=Writer()
            writers.append(writer)
            reader=asyncio.StreamReader()
            msg=json.dumps({"bytes":3}).encode()
            reader.feed_data((len(msg).to_bytes(4,"big")+msg+b"abc")*16)
            return reader,writer,True
        self.srv.connect=connect
        for j in range(17):
            data=await self.srv.request_piece(source,["201::1"],dict(self.q,mode="share",part=j),3)
            self.assertEqual(data,b"abc")
        self.assertEqual(len(writers),2)
        self.assertTrue(writers[0].closed)
        self.assertEqual(self.v.usage()["received"],51)

    def mesh_entries(self):
        members=[str(i)*64 for i in range(3)]
        entries={}
        for i,peer in enumerate(members):
            tag=str(i)*43
            entries[tag]=dict(tag=tag,peer=peer,lane=i,routes=[["201::1","5"*64,ks.PORT]])
            self.v.db.execute("INSERT INTO leases VALUES(?,?,?,?,?)",(peer,tag,2**32,"actor","{}"))
        self.v.lease=entries.__getitem__
        return members,entries

    async def test_partial_survey_retries_only_temporary_failures(self):
        members,entries=self.mesh_entries()
        calls=[0,0,0]
        async def fetch(p,r,msg,n):
            k=p["lane"]
            calls[k]+=1
            if k==1:raise ValueError()
            if k==2 and calls[k]==1:raise asyncio.TimeoutError()
            return str(k).encode()
        self.srv.request_piece=fetch
        sources,working=await self.srv.survey(self.i,self.origin,members,3)
        self.assertFalse(working)
        self.assertEqual(set(sources),{0,2})
        self.assertEqual(calls,[1,1,2])

    async def test_survey_does_not_double_traffic_during_total_outage(self):
        members,entries=self.mesh_entries()
        calls=[]
        async def fetch(p,r,msg,n):
            calls.append(p["lane"])
            raise asyncio.TimeoutError()
        self.srv.request_piece=fetch
        self.assertEqual(await self.srv.survey(self.i,self.origin,members,3),({},False))
        self.assertEqual(sorted(calls),[0,1,2])

    async def test_four_control_slots_allow_two_live_lanes_to_answer(self):
        members,entries=self.mesh_entries()
        ready=asyncio.Event()
        async def fetch(p,r,msg,n):
            if p["lane"]==2:
                ready.set()
                return b"2"
            await ready.wait()
            if p["lane"]==1:raise ValueError()
            return b"0"
        self.srv.request_piece=fetch
        sources,_=await asyncio.wait_for(self.srv.survey(self.i,self.origin,members,3),2)
        self.assertEqual(set(sources),{0,2})

    async def test_repair_uses_negotiated_stream_only(self):
        self.srv.repairs[self.i]={}
        source={"tag":self.tag}
        self.v.lease=lambda tag:source
        query=dict(self.q,mode="share")
        for supported in (False,True):
            writers=[]
            async def connect(p,d):
                writer=Writer()
                writers.append(writer)
                reader=asyncio.StreamReader()
                msg=json.dumps({"bytes":3}).encode()
                reader.feed_data((len(msg).to_bytes(4,"big")+msg+b"abc")*2)
                return reader,writer,supported
            self.srv.connect=connect
            for j in (0,1):
                data=await self.srv.request_piece(source,["201::1"],dict(query,part=j),3)
                self.assertEqual(data,b"abc")
            self.assertEqual(len(writers),1 if supported else 2)
            self.assertTrue(all(w.closed!=supported for w in writers))
        self.v.lease=lambda tag:None
        with self.assertRaises(ValueError):
            await self.srv.request_piece(source,["201::1"],query,3)
        self.assertTrue(writers[0].closed)
        self.assertEqual(self.v.usage()["received"],12)

    async def test_closed_client_preserves_keeper_timeout(self):
        from types import SimpleNamespace
        import keeper_client
        entry=dict(address="201::4",pin="9"*64,until=int(time.time())+600)
        peer=dict(dev=self.i,own=False,route=None,key=os.urandom(32))
        async def fail(*args,**kwargs):
            raise asyncio.TimeoutError()
        c=SimpleNamespace(self_device=self.origin,mail=SimpleNamespace(get=lambda *_:entry),
                          fetch_copy=fail,peers={self.i:peer})
        with self.assertRaises(asyncio.TimeoutError):
            await keeper_client.retrieve(SimpleNamespace(sync=c,idle=lambda:True),peer,self.q)

    async def test_prepared_login_is_single_use_and_scoped(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        c=sync.Sync.__new__(sync.Sync)
        c.keeper_streams={}
        c.self_device=self.origin
        window=SimpleNamespace(require_budget=AsyncMock(),allows=lambda:True,debit=AsyncMock(),
                               resources=SimpleNamespace(read=AsyncMock(return_value=b"[]")))
        c.copies=SimpleNamespace(idle=lambda:True,window=window,incomingBytes=0)
        peer=dict(dev=self.i,key=self.key,route=("201::4","9"*64,17923))
        nonce="c"*64
        proof=sync.b64(sync.mac(self.key,"copy-server:"+nonce+self.i+peer["route"][1]))
        prime=dict(mode="primeIndex")
        for supported,valid in [(True,False),(False,True),(True,True)]:
            w=Writer()
            c.open_peer=AsyncMock(return_value=(asyncio.StreamReader(),w))
            c.read=AsyncMock(side_effect=[{"challenge":self.i},
                dict(proof=proof if valid else "wrong",parts1=True,index1=supported),{"bytes":2}])
            c.write=AsyncMock()
            with patch.object(sync.secrets,"token_hex",return_value=nonce):
                if not valid:
                    with self.assertRaises(ValueError):await c.fetch_copy(peer,None,None,attachment=prime)
                else:
                    result=await c.fetch_copy(peer,None,None,attachment=prime)
                    self.assertEqual(result,b"1" if supported else b"0")
            self.assertEqual(c.write.await_count,1)
            self.assertEqual(set(c.write.await_args.args[1]),{"nonce","copy1","tag","proof"})
            if valid and supported:
                self.assertFalse(w.closed)
                self.assertEqual(await c.fetch_copy(peer,None,None,attachment=prime),b"1")
                self.assertEqual(await c.fetch_copy(peer,None,None,attachment=dict(mode="index")),b"[]")
                self.assertEqual(c.write.await_args.args[1],{"attachment":{"mode":"index"}})
                self.assertEqual(c.open_peer.await_count,1)
            self.assertTrue(w.closed)
            self.assertFalse(c.keeper_streams)
        with self.assertRaises(ValueError):
            await c.fetch_copy(dict(peer,route=peer["route"][:2]),None,None,attachment=prime)

    async def test_no_prime_on_direct_contact(self):
        import keeper_client
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        peer=dict(dev=self.i,own=False,route=("201::4","9"*64),key=self.key)
        c=SimpleNamespace(mail=None,fetch_copy=AsyncMock(),peers={self.i:peer})
        result=await keeper_client.retrieve(SimpleNamespace(sync=c,idle=lambda:True),peer,dict(mode="primeIndex"))
        self.assertEqual(result,b"0")
        c.fetch_copy.assert_not_called()

    async def test_pool_expires_and_is_bounded(self):
        c=sync.Sync.__new__(sync.Sync)
        c.keeper_streams={}
        writers=[Writer() for _ in range(5)]
        for n,w in enumerate(writers):c.save_stream(n,asyncio.StreamReader(),w,5)
        self.assertTrue(writers[0].closed)
        self.assertEqual(len(c.keeper_streams),4)
        old=c.keeper_streams[1]
        old[0].feed_eof()
        self.assertIsNone(c.release_stream(1))
        self.assertTrue(old[1].closed)
        self.assertTrue(old[3].cancelled())
        for n in list(c.keeper_streams):c.drop_stream(n)
        self.assertTrue(all(w.closed for w in writers))


if __name__=="__main__":
    unittest.main()
