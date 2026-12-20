"""Автономная выдача. Вся проверка использует временные данные."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"browser/tor-browser/linux"))
import keeper_service as keeper
import keeper_client as client
import attachment_store as store
import contact_sync as contacts


class Keeper(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.v=keeper.Vault(self.root,1,1)
        self.addCleanup(self.v.db.close)
        self.id="d"*64
        self.origin="a"*64
        self.width=keeper.UNIT//4
        self.data=os.urandom(self.width*3)
        self.meta=dict(id=self.id,header="H"*128,size=len(self.data),until=int(time.time())+600,
            origin=self.origin,target="b"*64,lane=3,lanes=6,
            digest=hashlib.sha256(b"H"*128+self.data).hexdigest(),
            access=[dict(role=role,key=key*64,tag=key*43) for role,key in
                    [("read","1"),("proof","2"),("repair","3")]])

    def test_capacity_labels_are_local_short_lived_and_not_peer_controlled(self):
        from types import SimpleNamespace
        copies=SimpleNamespace(keeper=SimpleNamespace(placement_key=os.urandom(32)))
        query={"mode":"reserveCapacity"}
        reply=json.dumps(dict(permanent=True,room=100,autonomous=True,
            localHost="0"*64,localPin="1"*64,extra="not forwarded")).encode()
        def info(host,pin="a",port=()):
            return json.loads(client.local_capacity(copies,query,reply,(host,pin*64,*port)))
        a=info("201::1")
        self.assertEqual(set(a),{"room","permanent","autonomous","localHost","localPin"})
        self.assertFalse(a["autonomous"])
        self.assertTrue(info("201::1",port=(17923,))["autonomous"])
        self.assertNotEqual(a["localHost"],"0"*64)
        self.assertNotEqual(a["localPin"],"1"*64)
        self.assertEqual(info("201:0::1","b")["localHost"],a["localHost"])
        self.assertEqual(info("201::2")["localPin"],a["localPin"])
        self.assertNotEqual(info("201::2")["localHost"],a["localHost"])
        copies.keeper.placement_key=os.urandom(32)
        for key in ("localHost","localPin"):self.assertNotEqual(info("201::1")[key],a[key])
        self.assertEqual(client.local_capacity(copies,{"mode":"index"},b"[]",None),b"[]")
        self.assertEqual(client.local_capacity(copies,query,b"0",None),b"0")

    def test_capacity_query_discloses_no_group_or_recipient_to_regular_peer(self):
        import asyncio
        from types import SimpleNamespace
        p=dict(own=False,dev=self.id,route=("201::2","9"*64))
        async def fetch(peer,*args,attachment):
            self.assertIs(peer,p)
            self.assertEqual(attachment,{"mode":"sixCapacity"})
            return b"120"
        sync=SimpleNamespace(peers={self.id:p},fetch_copy=fetch)
        copies=SimpleNamespace(sync=sync,idle=lambda:True,keeper=SimpleNamespace(placement_key=os.urandom(32)))
        result=json.loads(asyncio.run(client.retrieve(copies,p,dict(mode="sixCapacity",target=self.origin))))
        self.assertEqual(result["room"],120)
        self.assertEqual(len(result["localHost"]),64)
        self.assertNotIn(p["route"][0],str(result))
        self.assertNotIn(p["route"][1],str(result))

    def finish(self):
        self.v.begin(self.meta)
        self.v.append(self.id,0,self.data)

    def authorize(self):
        self.v.quota=30*keeper.MONTH
        self.v.budget=40*keeper.MONTH
        self.owner="f"*64
        self.until=int(time.time())+400
        self.people=[dict(peer=key*64,tag=key*43,key=key*64,caller=self.owner,
                          inbound="e"*64,outbound="d"*64,routes=[["201::2","9"*64,17908]])
                     for key in "ab01234"]
        self.v.authorize(self.owner,self.until,self.people)
        self.wire=8*keeper.MONTH+173
        self.blocks=(self.wire+keeper.UNIT-1)//keeper.UNIT
        self.parts=os.urandom(self.width*self.blocks)
        h=hashlib.sha256(self.meta["header"].encode()+self.parts).hexdigest()
        self.offer=dict(id=self.id,target="b"*64,header=self.meta["header"],until=self.until,
                        automatic=True,size=len(self.parts),digest=h,plan=dict(lane=5,wire=self.wire,
                        hashes=["c"*64]*5+[h],members=[k*64 for k in "01234f"]))

    def assign_spare(self):
        self.authorize()
        self.people.append(dict(self.people[0],peer="5"*64,key="5"*64,tag="5"*43))
        self.v.authorize(self.owner,self.until,self.people)
        self.offer.update(plan=dict(self.offer["plan"],lane=6,members=[k*64 for k in "012345f"]),
                          digest="c"*64)
        self.assertEqual(self.v.admit("a"*43,self.offer),dict(assigned=True))
        return self.v.watches()[0]

    def assign_refill(self,seat=8):
        self.authorize()
        # Все участники заданы владельцем службы. У каждого собственный ключ.
        members=list("0123456789" if seat>=6 else "01234")
        members[seat]="f"
        for k in members:
            if k not in "01234f":
                self.people.append(dict(self.people[0],peer=k*64,key=k*64,tag=k*43))
        self.v.authorize(self.owner,self.until,self.people)
        count=6 if seat>=6 else 3
        hashes=["c"*64]*count
        hashes[count-1]=self.offer["digest"]
        self.offer.update(plan=dict(self.offer["plan"],lane=seat,members=[k*64 for k in members],hashes=hashes),
                          digest=hashes[seat%count],size=len(self.parts)*(1 if count==6 else 2))
        self.assertEqual(self.v.admit("a"*43,self.offer),dict(assigned=True))
        return self.v.watches()[0]

    def pool_fixture(self,seat=8):
        import asyncio
        self.authorize()
        names="0123456789ce"
        digest=self.offer["digest"]
        self.nodes={}
        for pos in (seat,10,11):
            root=self.root/names[pos]
            root.mkdir()
            node=keeper.Vault(root,32,64)
            self.addCleanup(node.db.close)
            self.nodes[pos]=node
            peers=[dict(self.people[0],peer=k*64,key=k*64,tag=k*43,caller=names[pos]*64)
                   for k in names+"ab" if k!=names[pos]]
            node.authorize(names[pos]*64,self.until,peers)
            plan=dict(lane=pos,members=[k*64 for k in names],wire=self.wire,pool=True,hashes=["c"*64]*5+[digest])
            offer=dict(self.offer,plan=plan,digest=plan["hashes"][pos%6])
            node.admit("a"*43,offer)
            if pos>=10:
                self.assertEqual(node.usage()["used"],0)
                self.assertEqual(node.usage()["candidates"],1)
                self.assertFalse(node.spare_status("a"*43,self.id))
                with self.assertRaises(ValueError):node.read("b"*43,dict(mode="forward",id=self.id,origin=self.origin,part=0))
        v=self.nodes[seat]
        [job]=v.watches()
        v.activate(job,v.refill_source(job),keeper.receipt(job,1))
        v.promote(job,5)
        self.assertFalse(list(v.recruiters()))
        for n in range(0,self.blocks,8):v.append(self.id,n,self.parts[n*self.width:(n+8)*self.width])
        def server(index):
            instance=keeper.Server.__new__(keeper.Server)
            instance.vault=self.nodes[index]
            instance.lock=asyncio.Lock()
            instance.preferred={}
            async def request(entry,route,query,size):
                node=self.nodes[names.index(entry["peer"][0])]
                tag=names[index]*43
                data=node.read(tag,query) if query["mode"]=="refill" else node.pool_request(tag,query)
                self.assertEqual(len(data),size)
                return data
            instance.request_piece=request
            return instance
        self.server=server
        self.query=dict(id=self.id,origin=self.origin,mode="poolHold",slot=seat%2,receipt=keeper.receipt(job,5).hex())
        self.run_async=asyncio.run
        return v

    def test_pool_survey_skips_only_impossible_successors(self):
        members=list("01234567")
        plan=dict(pool=True,hashes=["x"]*3,members=members,lane=3)
        self.assertEqual(keeper.survey_members(plan),members[:3])
        self.assertEqual(keeper.survey_members(dict(plan,lane=4)),members[:4])
        self.assertEqual(keeper.survey_members(dict(plan,lane=7,parent=4)),members[:5])
        self.assertEqual(keeper.survey_members(dict(plan,lane=5,parent=7)),members)
        # Вторая независимая цепочка может уже получить замену из пула.
        six=dict(plan,lane=6,hashes=["x"]*6,members=list("0123456789ab"))
        self.assertEqual(keeper.survey_members(six),six["members"])
        self.assertEqual(keeper.survey_members(dict(plan,pool=False,members=members[:5])),members[:5])

    def test_pool_recovers_after_interrupted_batch_without_polling_idle_candidates(self):
        import asyncio
        self.authorize()
        self.people.append(dict(self.people[0],peer="5"*64,key="5"*64,tag="5"*43))
        self.v.authorize(self.owner,self.until,self.people)
        parts=[store.split_block(os.urandom(keeper.UNIT),3) for _ in range(self.blocks)]
        hashes=[hashlib.sha256(self.meta["header"].encode()+b"".join(row[i] for row in parts)).hexdigest() for i in range(3)]
        self.offer.update(size=len(parts)*len(parts[0][0]),digest=hashes[0],
                          plan=dict(lane=3,wire=self.wire,pool=True,hashes=hashes,members=[k*64 for k in "012f45"]))
        self.v.admit("a"*43,self.offer)
        [job]=self.v.watches()
        self.v.promote(job,1)
        (self.root/"publisher").write_bytes(os.urandom(32))
        spans=[]
        async def route(entry,dst,query,expected):
            k=job["plan"]["members"].index(entry["peer"])
            self.assertLess(k,3)
            if k==1:raise ConnectionResetError()
            if query["mode"]=="probe":return str(k).encode()
            pos,span=query["part"],query["span"]
            spans.append((pos,span))
            if pos==4 and span==4:raise ConnectionResetError()
            return b"".join(row[k] for row in parts[pos:pos+span])
        async def trial():
            with patch.object(keeper,"fingerprint",return_value="d"*64):
                srv=keeper.Server(self.v)
            srv.request_piece=route
            task=self.v.inspect()[0]
            with self.assertRaises(ConnectionResetError):await srv.mend(*task)
            self.assertEqual(self.v.gap(self.id,task[1])[0],4)
            self.v.db.execute("UPDATE orders SET attempts=1 WHERE id=?",(self.id,))
            spans.clear()
            await srv.mend(*task)
            if self.id in srv.resuming:await srv.mend(*task)
        asyncio.run(trial())
        self.assertEqual(spans[0],(4,2))
        self.assertTrue(all(pos>=4 and span<=(2 if pos<36 else 4) for pos,span in spans))
        self.assertEqual(self.v.read("a"*43,dict(mode="proof",id=self.id)),hashes[1].encode())

    def test_promoted_repair_retries_and_yields_to_competing_work(self):
        job=self.assign_spare()
        self.v.promote(job,1)
        self.assertFalse(self.v.yield_repair(self.id,95))
        self.assertTrue(self.v.yield_repair(self.id,300))
        now=int(time.time())
        for attempt,delay in [(1,15),(2,30),(3,360),(9,1800)]:
            self.v.db.execute("UPDATE orders SET attempts=?,touched=? WHERE id=?",(attempt,now,self.id))
            with patch.object(time,"time",return_value=now+delay-1):
                self.assertEqual(self.v.inspect(),[])
            if now+delay<self.until:
                with patch.object(time,"time",return_value=now+delay):
                    self.assertEqual(self.v.inspect()[0][0],self.id)
        other="9"*64
        self.v.admit("a"*43,dict(self.offer,id=other))
        self.v.promote(self.v.watches()[0],2)
        self.assertFalse(self.v.yield_repair(self.id,89))
        self.assertTrue(self.v.yield_repair(self.id,90))

    def test_pool_selects_room_without_reserving_other_members(self):
        v=self.pool_fixture(9)
        self.nodes[10].quota=3*keeper.MONTH
        self.run_async(self.server(9).recruit(*next(v.recruiters())))
        self.assertFalse(self.nodes[10].watches())
        [job]=self.nodes[11].watches()
        self.assertTrue(self.nodes[11].queued(self.id))
        self.assertTrue(keeper.secondary_slot(job["plan"]))
        self.run_async(self.server(11).check_reserve(job,keeper.Watch()))
        self.assertEqual(self.nodes[11].counts()["replenished"],1)
        self.assertFalse(list(v.recruiters()))
        self.assertEqual(self.nodes[11].usage()["used"],len(self.parts))

    def test_pool_live_quota_and_budget_then_retry(self):
        v=self.pool_fixture()
        self.nodes[10].quota=keeper.MONTH
        self.nodes[11].budget=keeper.MONTH
        self.run_async(self.server(8).recruit(*next(v.recruiters())))
        self.assertTrue(list(v.recruiters()))
        self.nodes[11].budget=64*keeper.MONTH
        self.run_async(self.server(8).recruit(*next(v.recruiters())))
        self.assertEqual(self.nodes[10].usage()["used"],0)
        self.assertTrue(self.nodes[11].queued(self.id))

    def test_pool_old_receipt_wrong_branch_and_revocation(self):
        self.pool_fixture()
        node=self.nodes[10]
        for tag,changes in (("2",{}),("8",dict(slot=True)),("8",dict(slot=1)),("8",dict(receipt="0"*64)),
                            ("8",dict(origin="0"*64)),("8",dict(routes=[]))):
            with self.assertRaises(ValueError):node.pool_request(tag*43,dict(self.query,**changes))
        self.assertEqual(node.usage()["used"],0)
        node.authorize("c"*64,self.until,[])
        with self.assertRaises(ValueError):node.pool_request("8"*43,self.query)
        self.assertEqual(node.counts()["candidates"],0)

    def test_pool_lost_nomination_cannot_win_twice(self):
        v=self.pool_fixture()
        self.run_async(self.server(8).recruit(*next(v.recruiters())))
        [old]=self.nodes[10].watches()
        with patch.object(time,"time",return_value=time.time()+190):
            self.run_async(self.server(8).recruit(*next(v.recruiters())))
            [new]=self.nodes[11].watches()
            self.run_async(self.server(10).check_reserve(old,keeper.Watch()))
            self.assertEqual(self.nodes[10].usage()["used"],0)
            self.run_async(self.server(11).check_reserve(new,keeper.Watch()))
            self.assertFalse(list(v.recruiters()))
            self.assertTrue(v.confirm_pool(self.id,"e"*64))
            self.assertFalse(v.confirm_pool(self.id,"c"*64))

    def test_pool_unconfirmed_hold_expires_and_can_retry(self):
        self.pool_fixture()
        node=self.nodes[10]
        self.assertEqual(node.pool_request("8"*43,self.query),b"1")
        self.assertEqual(node.pool_request("8"*43,self.query),b"0")
        with patch.object(time,"time",return_value=time.time()+245):
            node.prune()
            self.assertEqual(node.usage()["used"],0)
            self.assertEqual(node.usage()["candidates"],1)
        with patch.object(time,"time",return_value=self.until+1):
            node.prune()
            self.assertEqual(node.usage()["candidates"],0)

    def test_refill_requires_matching_receipt_and_keeps_quota(self):
        job=self.assign_refill()
        src=self.v.refill_source(job)
        self.assertEqual(src["peer"],"6"*64)
        self.assertEqual(self.v.counts()["queued"],1)
        self.assertEqual(self.v.usage()["reserved"],job["size"])
        with self.assertRaises(ValueError):self.v.promote(job,3)
        for ack in (b"working",b"1",keeper.receipt(dict(job,until=job["until"]+1),1)):
            with self.assertRaises(ValueError):self.v.activate(job,src,ack)
        ack=keeper.receipt(job,1)
        with self.assertRaises(ValueError):self.v.activate(job,self.v.lease("7"*43),ack)
        self.v.budget=self.v.spare_cost()-1
        with self.assertRaises(ValueError):self.v.activate(job,src,ack)
        self.v.budget=40*keeper.MONTH
        self.v.activate(job,src,ack)
        self.assertEqual(self.v.usage()["used"],job["size"])
        with self.assertRaises(ValueError):self.v.activate(job,src,ack)
        self.assertEqual(self.v.admit("a"*43,self.offer),dict(assigned=True))
        self.v.db.close()
        self.v=keeper.Vault(self.root,30,40)
        self.addCleanup(self.v.db.close)
        self.assertEqual(self.v.refill_counts(),dict(queued=0,replenished=1,candidates=0))
        self.v.promote(job,5)
        self.assertEqual(self.v.refill_counts(),dict(queued=0,replenished=0,candidates=0))
        self.assertEqual(self.v.usage()["used"],job["size"])

    def test_refill_second_slot_does_not_duplicate_first(self):
        job=self.assign_refill(9)
        src=self.v.refill_source(job)
        self.assertEqual(src["peer"],"7"*64)
        self.v.activate(job,src,keeper.receipt(job,0))
        first=dict(job["plan"],lane=8)
        for i in range(6):
            for j in range(i+1,6):
                up=set(range(6))-{i,j}
                self.assertEqual(keeper.missing_lane(first,up),(i,60))
                self.assertEqual(keeper.missing_lane(job["plan"],up),(j,60))

    def test_refill_three_revoke_during_probe(self):
        job=self.assign_refill(4)
        src=self.v.refill_source(job)
        self.assertEqual(src["peer"],"3"*64)
        stripped=[p for p in self.people if p["peer"]!=src["peer"]]
        self.v.authorize(self.owner,self.until,stripped)
        with self.assertRaises(ValueError):self.v.activate(job,src,keeper.receipt(job,1))
        self.assertEqual(self.v.usage()["reserved"],0)
        self.assertEqual(self.v.usage()["queued"],0)

    def test_refill_three_patrol_without_author(self):
        import asyncio
        job=self.assign_refill(4)
        server=keeper.Server.__new__(keeper.Server)
        server.vault=self.v
        server.lock=asyncio.Lock()
        calls=[]
        async def probe(entry,route,query,length):
            calls.append((entry["peer"],query["mode"],length))
            return keeper.receipt(job,2)
        server.request_piece=probe
        watch=keeper.Watch()
        asyncio.run(server.check_reserve(job,watch))
        self.assertEqual(calls,[("3"*64,"refill",32)])
        self.assertEqual(self.v.counts()["replenished"],1)
        self.assertEqual(self.v.usage()["used"],job["size"])
        self.assertEqual(self.v.db.execute("SELECT COUNT(*) FROM blocks").fetchone(),(0,))
        self.assertIsNone(watch.observe(job["plan"],{0,2},False,10))
        self.assertEqual(watch.observe(job["plan"],{0,2},False,70),1)

    def test_refill_sender_requires_full_verified_role_and_paired_peer(self):
        job=self.assign_refill(6)
        self.v.promote(job,5)
        query=dict(mode="refill",id=job["id"],origin=job["origin"])
        with self.assertRaises(ValueError):self.v.read("8"*43,query)
        for n in range(0,self.blocks,8):
            self.v.append(self.id,n,self.parts[n*self.width:(n+8)*self.width])
        self.assertEqual(self.v.read("8"*43,query),keeper.receipt(job,5))
        for tag in "ab079":
            with self.assertRaises(ValueError):self.v.read(tag*43,query)
        with patch.object(time,"time",return_value=self.until+1):
            with self.assertRaises(ValueError):self.v.read("8"*43,query)

    def test_spare_quota_no_data_no_early_proof(self):
        job=self.assign_spare()
        self.assertTrue(client.is_reserve(job))
        self.assertEqual(self.v.usage()["reserved"],len(self.parts))
        self.assertEqual(self.v.counts()["waiting"],1)
        self.assertEqual(self.v.usage()["ready"],0)
        self.assertEqual(self.v.read("a"*43,dict(mode="proof",id=self.id)),b"standby")
        with self.assertRaises(ValueError):self.v.read("b"*43,dict(mode="proof",id=self.id))
        self.assertEqual(self.v.read("b"*43,dict(mode="index")),b"[]")
        self.v.sync([],reset=False)
        self.v.admit("a"*43,self.offer)
        self.assertEqual(self.v.usage()["used"],len(self.parts))
        self.v.quota=len(self.parts)
        with self.assertRaises(ValueError):self.v.admit("a"*43,dict(self.offer,id="e"*64))
        self.assertEqual(self.v.db.execute("SELECT COUNT(*) FROM blocks").fetchone()[0],0)

    def test_spare_assignment_durable_and_verified(self):
        job=self.assign_spare()
        self.v.db.close()
        self.v=keeper.Vault(self.root,30,40)
        self.addCleanup(self.v.db.close)
        self.assertEqual(self.v.watches(),[job])
        with self.assertRaises(ValueError):self.v.promote(dict(job,size=10),5)
        row=self.v.promote(job,5)
        self.assertEqual(row["digest"],self.offer["plan"]["hashes"][5])
        self.assertEqual(self.v.usage()["reserved"],0)
        self.assertEqual(self.v.usage()["used"],len(self.parts))
        self.assertEqual(self.v.counts()["covered"],0)
        self.assertEqual(self.v.admit("a"*43,self.offer),dict(assigned=True))
        with self.assertRaises(ValueError):self.v.promote(job,0)
        self.v.append(self.id,0,self.parts[:8*self.width])
        self.assertEqual(self.v.read("1"*43,dict(mode="probe",id=self.id,origin=self.origin)),b"working")
        self.v.db.close()
        self.v=keeper.Vault(self.root,30,40)
        self.addCleanup(self.v.db.close)
        self.v.authorize(self.owner,self.until,self.people)
        self.assertEqual(self.v.gap(self.id,row)[0],8)
        for pos in range(8,self.blocks,8):
            self.v.append(self.id,pos,self.parts[pos*self.width:(pos+8)*self.width])
        self.assertEqual(self.v.counts()["covered"],1)
        self.assertEqual(self.v.read("a"*43,dict(mode="proof",id=self.id)),row["digest"].encode())
        self.assertEqual(json.loads(self.v.read("b"*43,dict(mode="index")))[0]["lane"],5)
        self.assertEqual(self.v.read("b"*43,dict(mode="forward",id=self.id,origin=self.origin,part=0)),self.parts[:self.width])
        self.v.authorize(self.owner,self.until,self.people[1:])
        self.assertEqual(self.v.usage()["items"],0)

    def test_spare_rejects_replay_and_lost_trust(self):
        job=self.assign_spare()
        plan=job["plan"]
        with self.assertRaises(ValueError):self.v.admit("a"*43,dict(self.offer,until=self.until+1))
        with self.assertRaises(ValueError):self.v.admit("a"*43,dict(self.offer,plan=dict(plan,hashes=["c"*64]*6)))
        self.v.authorize(self.owner,self.until,self.people[:-1])
        self.assertEqual(self.v.watches(),[])
        with self.assertRaises(ValueError):self.v.promote(job,1)
        with self.assertRaises(ValueError):self.v.admit("a"*43,self.offer)
        self.assertEqual(self.v.usage()["used"],0)

    def test_reserve_budget_and_expiry(self):
        job=self.assign_spare()
        self.v.budget=len(self.parts)*4-1
        with self.assertRaises(ValueError):self.v.promote(job,4)
        self.assertEqual(self.v.usage()["waiting"],1)
        with patch.object(keeper.time,"time",return_value=self.until+1):
            with self.assertRaises(ValueError):self.v.promote(job,4)
            self.v.prune()
            self.assertEqual(self.v.usage()["items"],0)

    def test_all_two_failure_combinations(self):
        import itertools
        for a,b in itertools.combinations(range(6),2):
            for seat in (6,7):
                w=keeper.Watch()
                plan=dict(lane=seat,hashes=[None]*6)
                ready=set(range(6))-{a,b}
                self.assertIsNone(w.observe(plan,ready,False,0))
                self.assertIsNone(w.observe(plan,ready,False,59))
                self.assertEqual(w.observe(plan,ready,False,60),a if seat==6 else b)

    def test_survey_duration_is_not_added_to_healthy_interval(self):
        plan=dict(lane=6,hashes=[None]*6)
        w=keeper.Watch()
        live=set(range(6))
        self.assertIsNone(w.observe(plan,live,False,23,0))
        self.assertEqual(w.due,60)
        # Не запускать повтор немедленно после затянувшегося опроса.
        self.assertIsNone(w.observe(plan,live,False,135,60))
        self.assertEqual(w.due,145)
        self.assertIsNone(w.observe(plan,live,False,145,150))
        self.assertEqual(w.due,205)
        self.assertIsNone(w.observe(plan,set(),False,260,205))
        self.assertEqual(w.due,270)
        self.assertIsNone(w.observe(plan,live,True,300,270))
        self.assertEqual(w.due,330)

    def test_slow_surveys_keep_full_confirmation_window(self):
        for seat,lost,delay in [(6,{1,2},60),(7,{1,2},60),(7,{1},180)]:
            plan=dict(lane=seat,hashes=[None]*6)
            for duration in (0,3,7,10,14,20,52):
                w=keeper.Watch()
                start=0
                for _ in range(12):
                    end=start+duration
                    lane=w.observe(plan,set(range(6))-lost,False,end,start)
                    if lane is not None:
                        self.assertGreaterEqual(end-duration,delay)
                        self.assertEqual(lane,max(lost) if seat==7 else min(lost))
                        break
                    self.assertGreaterEqual(w.due,end+10)
                    self.assertGreaterEqual(w.due,start+20)
                    start=w.due
                else:self.fail("Подтверждённое отключение не обнаружено")

    def test_quick_return_during_slow_poll_resets_suspicion(self):
        plan=dict(lane=6,hashes=[None]*6)
        w=keeper.Watch()
        live=set(range(6))
        for start,end,roles in [(0,13,live-{1,2}),(23,38,live-{1,2}),(48,72,live),
                                (108,124,live-{1,2}),(158,183,live-{1,2})]:
            self.assertIsNone(w.observe(plan,roles,False,end,start))
        self.assertEqual(w.first,124)
        self.assertEqual(w.observe(plan,live-{1,2},False,203,193),1)

    def test_partial_watch_needs_two_complete_surveys_and_expires(self):
        plan=dict(lane=3,hashes=[None]*3)
        w=keeper.Watch()
        self.assertIsNone(w.observe(plan,{0,1},False,0))
        self.assertIsNone(w.observe(plan,{1},False,35))
        self.assertEqual((w.first,w.lane,w.due),(0,2,45))
        self.assertIsNone(w.observe(plan,{1},False,62))
        self.assertEqual(w.observe(plan,{0,1},False,78),2)
        for seen,busy,at in [({2},False,40),({0},True,40),({0},False,110)]:
            w=keeper.Watch()
            w.observe(plan,{0,1},False,0)
            self.assertIsNone(w.observe(plan,seen,busy,at))
            self.assertIsNone(w.lane)
            self.assertIsNone(w.observe(plan,{0,1},False,at+30))
        w=keeper.Watch()
        for at,delay in enumerate((10,20,40,60,60)):
            self.assertIsNone(w.observe(plan,set(),False,at))
            self.assertEqual(w.due,at+delay)

    def test_source_hint_used_once_and_invalidated_by_lease_or_timeout(self):
        job=self.assign_spare()
        (self.root/"publisher").write_bytes(os.urandom(32))
        with patch.object(keeper,"fingerprint",return_value="d"*64):
            srv=keeper.Server(self.v)
        src=self.v.lease("0"*43)
        sources={0:(0,src,src["routes"][0])}
        meta=self.v.promote(job,5)
        def hint():srv.remember_sources(job,5,sources)
        hint()
        self.assertEqual(srv.take_sources(self.id,meta),sources)
        self.assertIsNone(srv.take_sources(self.id,meta))
        hint()
        with patch.object(time,"monotonic",return_value=time.monotonic()+31):
            self.assertIsNone(srv.take_sources(self.id,meta))
        hint()
        with patch.object(self.v,"lease",return_value=dict(src,inbound="7"*64)):
            self.assertIsNone(srv.take_sources(self.id,meta))
        hint()
        with patch.object(self.v,"lease",side_effect=ValueError):
            self.assertIsNone(srv.take_sources(self.id,meta))
        hint()
        self.assertIsNone(srv.take_sources(self.id,dict(meta,lane=4)))

    def test_standby_flapping_busy_and_network_partition(self):
        w=keeper.Watch()
        plan=dict(lane=3,hashes=[None]*3)
        for now,seen,busy in [(0,{0,1},False),(15,{0,1,2},False),(62,{0,1},False),
                              (125,{0},False),(130,{1,2},False),(192,{1,2},True),
                              (205,{1,2},False),(900,{1,2},False),(932,{0,1},False)]:
            self.assertIsNone(w.observe(plan,seen,busy,now))
        self.assertEqual(w.observe(plan,{0,1},False,992),2)
        plan=dict(lane=7,hashes=[None]*6)
        for at in (0,61,179):self.assertIsNone(w.observe(plan,set(range(5)),False,at))
        self.assertEqual(w.observe(plan,set(range(5)),False,180),5)

    def test_six_lane_slice_respects_competing_work_and_time_cap(self):
        # Продвигаем только часы службы, каждый полный набор ответов занимает
        # 95 условных секунд. Таймеры asyncio работают в реальном времени.
        import asyncio
        job=self.assign_spare()
        meta=self.v.promote(job,1)
        (self.root/"publisher").write_bytes(os.urandom(32))
        with patch.object(keeper,"fingerprint",return_value="d"*64):
            srv=keeper.Server(self.v)
        now=0
        calls=0
        async def route(entry,dst,query,expected):
            nonlocal now,calls
            lane=job["plan"]["members"].index(entry["peer"])
            if lane not in (0,2,3,5):raise ConnectionRefusedError()
            if query["mode"]=="probe":return str(lane).encode()
            calls+=1
            if calls%4==0:now+=95
            return bytes(expected)
        srv.request_piece=route
        with patch.object(keeper,"time",wraps=time) as clock:
            clock.monotonic.side_effect=lambda:now
            task=self.v.inspect()[0]
            asyncio.run(srv.mend(*task))
            self.assertEqual(self.v.gap(self.id,meta)[0],32)
            self.assertIn(self.id,srv.resuming)
            self.assertTrue(srv.repair_due.is_set())
            # При втором поручении отдаём очередь на первой границе после 90 с.
            other="9"*64
            self.v.admit("a"*43,dict(self.offer,id=other))
            self.v.promote(self.v.watches()[0],2)
            srv.resuming.clear()
            asyncio.run(srv.mend(*task))
            self.assertEqual(self.v.gap(self.id,meta)[0],40)
            self.assertFalse(srv.repairs)

    def test_two_services_restore_distinct_encrypted_parts(self):
        # Два независимых хранилища и реальные циклы опроса и ремонта.
        # Вместо сетевого ввода передаём блоки четырёх уцелевших ролей.
        import asyncio
        self.authorize()
        # Переход через границу 16 порций и неполная последняя порция.
        self.blocks=129
        self.offer["plan"]["wire"]=self.blocks*keeper.UNIT
        self.offer["size"]=self.blocks*self.width
        members=[k*64 for k in "012345ef"]
        first={members[seat]:[] for seat in (6,7)}
        data=[store.split_block(os.urandom(keeper.UNIT),6) for _ in range(self.blocks)]
        parts=[b"".join(row[j] for row in data) for j in range(6)]
        hashes=[hashlib.sha256(self.offer["header"].encode()+p).hexdigest() for p in parts]
        async def fetch(p,route,query,expected):
            j=members.index(p["peer"])
            if j not in (0,2,3,5):raise ConnectionRefusedError()
            if query["mode"]=="probe":return str(j).encode()
            self.assertEqual(query["mode"],"share")
            start=query["part"]*self.width
            if not start:first[p["caller"]].append(j)
            return parts[j][start:start+expected]
        async def trial():
            servers=[]
            for seat in (6,7):
                root=self.root/str(seat)
                root.mkdir()
                (root/"publisher").write_bytes(os.urandom(32))
                v=keeper.Vault(root,30,40)
                self.addCleanup(v.db.close)
                people=[dict(self.people[0],peer=k*64,key=k*64,tag=k*43,caller=members[seat])
                        for k in "ab012345ef" if k*64!=members[seat]]
                v.authorize(members[seat],self.until,people)
                job=dict(self.offer,digest=hashes[seat%6],plan=dict(self.offer["plan"],
                         lane=seat,members=members,hashes=hashes))
                self.assertEqual(v.admit("a"*43,job),dict(assigned=True))
                with patch.object(keeper,"fingerprint",return_value="d"*64):
                    srv=keeper.Server(v)
                srv.request_piece=fetch
                await srv.patrol()
                watch=srv.watches[self.id][1]
                self.assertEqual(watch.lane,1 if seat==6 else 4)
                self.assertEqual(v.usage()["ready"],0)
                watch.first-=61
                watch.due=0
                servers.append(srv)
            await asyncio.gather(*(s.patrol() for s in servers))
            for s in servers:
                self.assertTrue(s.repair_due.is_set())
                self.assertIn(self.id,s.confirmed)
                # Опрос уже успешно завершён. Начать чтение можно сразу.
                async def unnecessary(*args):raise AssertionError("Лишний повторный опрос")
                s.survey=unnecessary
            for s in servers:s.repair_due.clear()
            await asyncio.gather(*(s.mend(*s.vault.inspect()[0]) for s in servers))
            self.assertEqual(first[members[6]],[0,2,3,5])
            self.assertEqual(first[members[7]],[3,5,0,2])
            for s in servers:
                self.assertTrue(s.repair_due.is_set())
                self.assertIn(self.id,s.resuming)
                self.assertIn(self.id,s.confirmed)
                self.assertFalse(s.repairs)
                task=s.vault.inspect(s.resuming)[0]
                self.assertEqual(s.vault.gap(self.id,task[1])[:2],(128,1))
                await s.mend(*task)
            for s,lane in zip(servers,(1,4)):
                self.assertEqual(s.vault.counts()["covered"],1)
                self.assertEqual(s.vault.read("a"*43,dict(mode="proof",id=self.id)),hashes[lane].encode())
        asyncio.run(trial())

    def observe_series(self,job,series,start=1000):
        plan=job["plan"]
        result=[]
        for j,sample in enumerate(series):
            sources={}
            for n,peer in enumerate(plan["members"][:len(plan["hashes"])]):
                if n==sample or sample=="partition" or isinstance(sample,tuple) and n in sample:continue
                sources[n]=(n,dict(peer=peer),None)
            result.append(self.v.forecast(job,sources,sample=="busy",self.v.route_stamp(job),start+30*j))
        return result

    def test_confirmed_speed_is_local_expiring_and_scoped(self):
        from types import SimpleNamespace
        pub=client.Publisher(None)
        dst=("201::2","9"*64,17923)
        def status(chosen=dst):
            raw=json.dumps(dict(permanent=True,room=8,spare6=4,autonomous=True,localKiB=999)).encode()
            return json.loads(client.local_capacity(SimpleNamespace(keeper=pub),dict(mode="reserveCapacity"),raw,chosen))
        self.assertNotIn("localKiB",status())
        pub.measure(dst,1024*100,2)
        self.assertEqual(status()["localKiB"],50)
        pub.measure(dst,1024*100,1)
        self.assertEqual(status()["localKiB"],62)
        self.assertNotIn("localKiB",status((dst[0],"0"*64,17923)))
        self.assertEqual(status()["spare6"],4)
        with patch.object(client.time,"monotonic",return_value=time.monotonic()+901):
            self.assertNotIn("localKiB",status())

    def test_new_reserve_respects_earlier_repair_budgets(self):
        job=self.assign_spare()
        self.v.budget=7*job["size"]
        status=json.loads(self.v.read("a"*43,dict(mode="reserveCapacity",target="b"*64)))
        self.assertLess(status["spare6"]*keeper.MONTH,job["size"])
        with self.assertRaises(ValueError):self.v.admit("a"*43,dict(self.offer,id="e"*64))
        self.assertEqual(self.v.counts()["waiting"],1)
        self.v.promote(job,1,preventive=True)
        self.assertEqual(self.v.counts()["copying"],1)

    def test_forecast_every_joint_pair_and_staggered_losses(self):
        import itertools
        job=self.assign_spare()
        for a,b in itertools.combinations(range(6),2):
            for seat in (6,7):
                candidate=dict(job,plan=dict(job["plan"],lane=seat))
                pair=(a,b)
                for series in ([None,pair,None,pair,None],[None,a,None,b,None,a,None,b,None]):
                    result=self.observe_series(candidate,series)
                    self.assertEqual(result[-1],a if seat==6 else b)
                    self.assertNotIn(b,result[:4])
        self.assertEqual(self.v.counts()["preventive"],0)

    def test_forecast_requires_repeat_and_distinct_live_sources(self):
        job=self.assign_spare()
        for series in ([None,(0,1),(0,1),None,None],[None,(1,2),None,(0,3),None],
                       [None,(1,2),None,"partition",(1,2),None],
                       [None,(1,2),None,(0,1,2),(1,2),None],
                       [None,(1,2),None,(1,2)]):
            self.assertEqual(self.observe_series(job,series),[None]*len(series))
        self.assertEqual(self.observe_series(job,[None,(0,1),None,(0,1)]),[None]*4)
        sources={n:(n,dict(peer=p),None) for n,p in enumerate(job["plan"]["members"][:6])}
        self.assertEqual(self.v.forecast(job,sources,False,self.v.route_stamp(job),1120,{0}),1)

    def test_forecast_restarts_without_reusing_old_trust(self):
        job=self.assign_spare()
        self.observe_series(job,[None,(2,4),None])
        self.v.db.close()
        self.v=keeper.Vault(self.root,30,40)
        self.addCleanup(self.v.db.close)
        self.assertEqual(self.observe_series(job,[(2,4),None],1090),[None,2])
        self.people[-1].update(routes=[["201::9","5"*64,17908]])
        self.v.authorize(self.owner,self.until,self.people)
        self.assertEqual(self.observe_series(job,[(2,4),None],1150),[None,None])

    def test_forecast_requires_two_separate_losses_and_return(self):
        job=self.assign_spare()
        self.assertEqual(self.observe_series(job,[1,None,1,1,None,1,None]),[None]*6+[1])
        self.assertEqual(self.v.counts()["waiting"],1)
        self.assertEqual(self.v.counts()["preventive"],0)
        self.assertEqual(self.v.usage()["received"],0)
        self.assertEqual(self.v.db.execute("SELECT COUNT(*) FROM blocks").fetchone()[0],0)

    def test_forecast_rejects_partitions_stale_history_and_new_routes(self):
        job=self.assign_spare()
        for middle in ("busy","partition",None):
            series=[None,1,None,middle,2,None]
            self.assertEqual(self.observe_series(job,series),[None]*len(series))
        for middle in ("busy","partition"):
            self.assertEqual(self.observe_series(job,[None,0,None,middle,0,None]),[None]*6)
        for t in (1200,2050,200):
            self.assertEqual(self.observe_series(job,[None,3,None],t),[None]*3)
        self.people[-1].update(routes=[["201::9","5"*64,17908]])
        self.v.authorize(self.owner,self.until,self.people)
        self.assertEqual(self.observe_series(job,[3,None],290),[None,None])
        self.assertEqual(self.observe_series(job,[None]*12,400),[None]*12)
        [(h,)]=self.v.db.execute("SELECT history FROM observations")
        self.assertEqual(len(json.loads(h)),12)
        self.assertNotIn("201::",h)

    def test_forecast_restart_revoke_and_second_reserve(self):
        job=self.assign_spare()
        self.assertEqual(self.observe_series(job,[None,5,None]),[None]*3)
        self.v.db.close()
        self.v=keeper.Vault(self.root,30,40)
        self.addCleanup(self.v.db.close)
        self.assertEqual(self.observe_series(job,[5,None],1090),[None,5])
        secondary=dict(job,plan=dict(job["plan"],lane=7))
        self.assertEqual(self.observe_series(secondary,[None,4,None,4,None],1200),[None]*5)
        self.v.authorize(self.owner,self.until,self.people[:-1])
        self.assertEqual(self.v.db.execute("SELECT COUNT(*) FROM observations").fetchone()[0],0)
        with self.assertRaises(ValueError):self.v.promote(job,5,preventive=True)

    def test_forecast_preventive_copy_and_receipt(self):
        job=self.assign_spare()
        self.v.promote(job,5,preventive=True)
        self.assertEqual(self.v.counts()["copying"],1)
        self.assertEqual(self.v.counts()["preventive"],0)
        self.assertEqual(self.v.read("b"*43,dict(mode="index")),b"[]")
        for pos in range(0,self.blocks,8):
            self.v.append(self.id,pos,self.parts[pos*self.width:(pos+8)*self.width])
        self.assertEqual(self.v.counts()["preventive"],1)
        self.assertEqual(self.v.counts()["copying"],0)
        self.assertEqual(self.v.counts()["covered"],1)
        self.assertEqual(self.v.usage()["used"],len(self.parts))
        self.v.authorize(self.owner,self.until,[])
        self.assertEqual(self.v.counts()["preventive"],0)

    def test_forecast_interrupted_copy_recovers_only_remaining_blocks(self):
        import asyncio
        job=self.assign_spare()
        parts=[store.split_block(os.urandom(keeper.UNIT),6) for _ in range(self.blocks)]
        self.parts=b"".join(row[5] for row in parts)
        digest=hashlib.sha256(self.meta["header"].encode()+self.parts).hexdigest()
        self.v.sync([])
        self.v.authorize(self.owner,self.until,self.people)
        self.offer["plan"]["hashes"][5]=digest
        self.v.admit("a"*43,self.offer)
        job=self.v.watches()[0]
        self.v.promote(job,5,preventive=True)
        (self.root/"publisher").write_bytes(os.urandom(32))
        calls=[]
        async def fetch(p,route,query,expected):
            k=job["plan"]["members"].index(p["peer"])
            if query["mode"]=="probe":return str(k).encode()
            pos=query["part"]
            calls.append((k,pos))
            if k==5 and pos:raise ConnectionResetError()
            return b"".join(row[k] for row in parts[pos:pos+query["span"]])
        async def trial():
            with patch.object(keeper,"fingerprint",return_value="d"*64):
                srv=keeper.Server(self.v)
            srv.request_piece=fetch
            await srv.mend(*self.v.inspect()[0])
        asyncio.run(trial())
        self.assertEqual(calls[:2],[(5,0),(5,8)])
        self.assertTrue(all(k!=5 and pos>=8 for k,pos in calls[2:]))
        self.assertEqual(self.v.read("a"*43,dict(mode="proof",id=self.id)),digest.encode())
        self.assertEqual(self.v.counts()["preventive"],1)

    def test_forecast_damaged_copy_never_published(self):
        job=self.assign_spare()
        self.v.promote(job,5,preventive=True)
        for pos in range(0,self.blocks-8,8):
            self.v.append(self.id,pos,self.parts[pos*self.width:(pos+8)*self.width])
        last=((self.blocks-1)//8)*8
        tail=self.parts[last*self.width:]
        with self.assertRaises(ValueError):
            self.v.append(self.id,last,tail[:-1]+bytes([tail[-1]^1]))
        self.assertEqual(self.v.counts()["preventive"],0)
        self.assertEqual(self.v.read("b"*43,dict(mode="index")),b"[]")
        self.assertEqual(self.v.db.execute("SELECT COUNT(*) FROM blocks").fetchone()[0],0)
        with self.assertRaises(ValueError):
            self.v.read("a"*43,dict(mode="proof",id=self.id))

    def test_forecast_report_scoped_to_paired_device(self):
        owner,dev="3"*64,"4"*64
        stats=dict(total=3,ready=2,peers=7,covered=1,waiting=2,queued=1,replenished=1,preventive=1,copying=1)
        def usage():
            return json.loads(store.local(dict(profile="fast",owner=owner,issuer=owner,
                                               device=dev,action="usage"),b""))["keeper"]
        with patch.object(store,"ROOT",self.root/"storage"),patch.object(Path,"home",return_value=self.root):
            client.incoming_report(owner,dev,stats,int(time.time())+600)
            self.assertNotIn("preventive",usage())
            paired=self.root/".config/altnet-keeper"/(store.peer_key(owner,dev)+".json")
            paired.parent.mkdir(parents=True)
            paired.touch()
            current=usage()
            self.assertEqual((current["preventive"],current["copying"]),(1,1))
            self.assertEqual((current["queued"],current["replenished"]),(1,1))
            for bad in (dict(queued=-1),dict(replenished=2),dict(queued=False),dict(copying=-1),dict(preventive=2),dict(preventive=True),dict(copying=3)):
                with self.assertRaises(ValueError):client.incoming_report(owner,dev,dict(stats,**bad),0)
            self.assertEqual(usage()["preventive"],1)
            client.incoming_report(owner,dev,dict(total=0,ready=0,peers=0),0)
            self.assertEqual((usage()["preventive"],usage()["copying"]),(0,0))

    def test_scoped_intake_and_revoke(self):
        self.authorize()
        tag="a"*43
        self.assertGreater(int(self.v.read(tag,dict(mode="sixCapacity",target="b"*64))),0)
        self.assertEqual(self.v.admit(tag,self.offer),dict(pos=0,ready=False))
        self.v.pending(tag,self.id,0,self.width)
        self.v.append(self.id,0,self.parts[:self.width])
        self.assertEqual(self.v.admit(tag,self.offer)["pos"],1)
        with self.assertRaises(ValueError):self.v.pending("b"*43,self.id,1,self.width)
        self.v.sync([],reset=False)
        self.assertEqual(self.v.counts()["total"],1)
        self.v.authorize(self.owner,self.until,self.people[1:])
        self.assertEqual(self.v.counts()["total"],0)
        with self.assertRaises(ValueError):self.v.pending(tag,self.id,1,self.width)
        with self.assertRaises(ValueError):self.v.admit(tag,self.offer)
        with self.assertRaises(ValueError):self.v.reader_key(tag)

    def test_expired_role_closed_before_prune(self):
        self.authorize()
        data=b"a"*75
        offer=dict(self.offer,plan=None,size=len(data),until=self.until+80,
                   digest=hashlib.sha256(self.offer["header"].encode()+data).hexdigest())
        self.v.admit("a"*43,offer)
        self.v.append(self.id,0,data)
        self.assertEqual(self.v.read("a"*43,dict(mode="proof",id=self.id)),offer["digest"].encode())
        with patch.object(keeper.time,"time",return_value=self.until+1):
            with self.assertRaises(ValueError):self.v.reader_key("b"*43)
            self.assertEqual(self.v.read("b"*43,dict(mode="index")),b"[]")
            self.v.prune()
            self.assertEqual(self.v.counts()["total"],0)

    def test_unknown_sender_wrong_role_or_recipient(self):
        self.authorize()
        for bad in (dict(target="8"*64),dict(origin="8"*64),dict(automatic=False),
                    dict(access=self.meta["access"]),dict(plan=dict(self.offer["plan"],lane=0)),
                    dict(plan=dict(self.offer["plan"],members=["c"*64]*6)),dict(size=self.width)):
            with self.assertRaises(ValueError):self.v.admit("a"*43,dict(self.offer,**bad))
        with self.assertRaises(ValueError):self.v.admit("9"*43,self.offer)
        with self.assertRaises(ValueError):self.v.admit("b"*43,self.offer)
        self.assertEqual(self.v.counts()["total"],0)

    def test_damage_only_requests_gaps(self):
        self.authorize()
        self.v.admit("a"*43,self.offer)
        for pos in range(0,self.blocks,8):
            self.v.append(self.id,pos,self.parts[pos*self.width:(pos+8)*self.width])
        with self.v.db:
            self.v.db.execute("DELETE FROM blocks WHERE pos IN (0,1,39)")
            self.v.db.execute("UPDATE blocks SET data=? WHERE pos=20",(b"?"*self.width,))
        [(i,row,members)]=self.v.inspect()
        self.assertEqual(self.v.counts()["ready"],0)
        for pos,n in [(0,2),(20,1),(39,1)]:
            self.assertEqual(self.v.gap(i,row),(pos,n,self.width))
            self.v.append(i,pos,self.parts[pos*self.width:(pos+n)*self.width])
        self.assertEqual(self.v.counts()["ready"],1)
        self.assertEqual(self.v.read("0"*43,dict(mode="probe",origin=self.origin,id=i)),b"5")
        with self.assertRaises(ValueError):self.v.read("0"*43,dict(mode="forward",origin=self.origin,id=i,part=0))

    def test_repair_all_missing_lanes(self):
        import itertools
        for n,k in [(6,4),(3,2)]:
            parts=store.split_block(os.urandom(keeper.UNIT),n)
            for picked in itertools.combinations(range(n),k):
                for lost in set(range(n))-set(picked):
                    self.assertEqual(keeper.restore(n,lost,picked,[parts[j] for j in picked]),parts[lost])
            with self.assertRaises(ValueError):keeper.restore(n,n-1,[0]*k,[parts[0]]*k)

    def test_only_mesh_fixed_ports_and_separate_auth(self):
        self.authorize()
        for addr,port in (("::1",17908),("127.0.0.1",17923),("201::2%eth0",17923),("2001::1",17908),("202::1",22)):
            with self.assertRaises(ValueError):
                self.v.authorize(self.owner,self.until,[dict(self.people[0],routes=[[addr,"d"*64,port]])])
        self.assertEqual(self.v.counts()["peers"],7)
        raw=os.urandom(32)
        a,b="a"*64,"b"*64
        derived=client.repair_base(raw,a,b)
        self.assertNotEqual(derived,client.repair_base(raw,b,a))
        self.assertNotEqual(derived,client.scoped(raw,"d"*64,a,b))
        self.assertNotEqual(contacts.mac(derived,str(self.until)),contacts.mac(derived,str(self.until+1)))

    def test_partial_restart_and_expiry(self):
        self.v.begin(self.meta)
        self.v.append(self.id,0,self.data[:self.width])
        with self.assertRaises(ValueError):self.v.reader_key("1"*43)
        self.assertEqual(self.v.read("1"*43,{"mode":"index"}),b"[]")
        self.v.db.close()
        self.v=keeper.Vault(self.root,1,1)
        self.addCleanup(self.v.db.close)
        self.assertEqual(self.v.begin(self.meta)["pos"],1)
        self.assertTrue(self.v.append(self.id,1,self.data[self.width:])["ready"])
        self.assertEqual(self.v.reader_key("1"*43),bytes.fromhex("1"*64))
        with patch.object(keeper.time,"time",return_value=self.meta["until"]+1):
            with self.assertRaises(ValueError):self.v.reader_key("1"*43)
            self.v.prune()
            self.assertEqual(self.v.usage()["items"],0)
            for name in ("blocks","grants"):
                self.assertEqual(self.v.db.execute("SELECT COUNT(*) FROM "+name).fetchone()[0],0)

    def test_linked_reader_requires_signature_original_party_live_lease_and_one_id(self):
        import base64
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        def encode(data):
            return base64.urlsafe_b64encode(data).rstrip(b"=").decode()
        def compact(data):
            return json.dumps(data,separators=(",",":")).encode()
        key=Ed25519PrivateKey.generate()
        x=encode(key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw))
        by=hashlib.sha256(compact(dict(crv="Ed25519",kty="OKP",x=x))).hexdigest()
        owner="a"*64
        reader="6"*64
        peer=store.peer_key(owner,reader)
        now=int(time.time())
        def grant(**kw):
            claim=dict(profile="fast",owner=owner,x=x,reader=reader,id=self.id,sent=False,expires=(now+60)*1000)
            claim.update(kw)
            data=encode(compact(dict(alg="EdDSA",typ="altnet-linked-part-v1+jws")))+"."+encode(compact(claim))
            return data+"."+encode(key.sign(data.encode()))
        self.meta["target"]=store.peer_key(owner,by)
        self.finish()
        tag="4"*43
        lookup=dict(mode="forward",id=self.id,grant=grant())
        req=dict(lookup,part=0,span=3,batch=1)
        with self.assertRaises(ValueError):self.v.read(tag,req)
        self.v.authorize("9"*64,now+120,[dict(peer=peer,tag=tag,key="4"*64,inbound="5"*64,outbound="6"*64,caller="9"*64,routes=[])])
        self.assertEqual(self.v.read(tag,req),self.data)
        self.assertEqual(json.loads(self.v.read(tag,lookup)),dict(lane=3,lanes=6))
        for bad in [grant(sent=True),grant(id="b"*64),grant(reader="7"*64),grant(profile="anon"),
                    grant(expires=now*1000),grant(owner="b"*64),grant()+"A"]:
            with self.assertRaises(ValueError):self.v.read(tag,dict(req,grant=bad))
        with self.assertRaises(ValueError):self.v.read(tag,dict(req,mode="share"))
        with self.assertRaises(ValueError):self.v.read(tag,dict(req,mode="index"))
        self.v.authorize("9"*64,now+120,[])
        with self.assertRaises(ValueError):self.v.read(tag,req)

    def test_roles_do_not_overlap(self):
        self.finish()
        for mode,who in (("probe","3"),("share","3"),("proof","2"),("forward","1")):
            item=dict(mode=mode,id=self.id)
            if mode!="proof":item["origin"]=self.origin
            if mode in ("share","forward"):item.update(part=0,span=3)
            for key in ("1","2","3","4"):
                if key==who:
                    value=self.v.read(key*43,item)
                    if "part" in item:self.assertEqual(value,self.data)
                    else:self.assertEqual(value,self.meta["digest"].encode() if mode=="proof" else b"3")
                else:
                    with self.assertRaises(ValueError):self.v.read(key*43,item)
            if mode!="proof":
                with self.assertRaises(ValueError):self.v.read(who*43,dict(item,origin="e"*64))
        self.assertEqual(self.v.read("2"*43,{"mode":"index"}),b"[]")
        self.assertNotIn(b"access",self.v.read("1"*43,{"mode":"index"}))

    def test_no_read_after_revoke(self):
        self.finish()
        self.v.begin(dict(self.meta,access=self.meta["access"][:1]))
        with self.assertRaises(ValueError):self.v.reader_key("3"*43)
        self.assertEqual(self.v.sync([])["used"],0)
        with self.assertRaises(ValueError):self.v.reader_key("1"*43)

    def test_corruption_and_replay(self):
        self.v.begin(self.meta)
        with self.assertRaises(ValueError):self.v.append(self.id,1,self.data[:self.width])
        with self.assertRaises(ValueError):self.v.append(self.id,0,b"0"*len(self.data))
        self.assertEqual(self.v.usage()["used"],0)
        self.finish()
        with self.assertRaises(ValueError):self.v.append(self.id,0,self.data)
        with self.assertRaises(ValueError):self.v.begin(dict(self.meta,lane=0))
        with self.v.db:self.v.db.execute("UPDATE blocks SET data=? WHERE pos=1",(b"0"*self.width,))
        with self.assertRaises(ValueError):self.v.read("1"*43,dict(mode="forward",id=self.id,part=1,origin=self.origin))

    def test_full_copy_and_short_tail(self):
        data=os.urandom(keeper.UNIT+24)
        item=dict(self.meta,size=len(data),lane=0,lanes=1,digest=hashlib.sha256(b"H"*128+data).hexdigest())
        self.v.begin(item)
        self.v.append(self.id,0,data)
        self.assertNotIn("lane",json.loads(self.v.read("1"*43,dict(mode="index")))[0])
        self.assertEqual(self.v.read("1"*43,dict(mode="forward",id=self.id,origin=self.origin,part=1)),data[-24:])
        with self.assertRaises(ValueError):self.v.read("3"*43,dict(mode="probe",id=self.id,origin=self.origin))

    def test_limits_and_time(self):
        for bad in (dict(size=24*self.width),dict(lane=6),dict(size=-1),dict(until=int(time.time())+8*86400),
                    dict(access=[]),dict(access=self.meta["access"]*2),dict(until=True)):
            with self.assertRaises(ValueError):self.v.begin(dict(self.meta,**bad))
        self.v.charge(keeper.MONTH-1,False)
        self.v.charge(1,True)
        with self.assertRaises(ValueError):self.v.charge(1,True)
        self.assertEqual(self.v.usage()["sent"],1)
        with patch.object(keeper.time,"strftime",return_value="2000-01"):
            with self.assertRaises(ValueError):self.v.charge(1,False)
        with patch.object(keeper.time,"strftime",return_value="2099-12"):
            self.v.charge(2,True)
            self.assertEqual(self.v.usage()["received"],0)

    def test_reject_ordinary_addresses_and_weak_permissions(self):
        grant=self.root/"link"
        data=dict(address="201::2",pin="f"*64,token="e"*64)
        grant.write_text(json.dumps(data))
        with patch.object(client,"FOLDER",self.root/"conf"):
            grant.chmod(0o644)
            with self.assertRaises(ValueError):client.link(grant,self.id,False)
            grant.chmod(0o600)
            for ip in ("127.0.0.1","::1","2001:db8::1","example.com","203::1%lo"):
                grant.write_text(json.dumps(dict(data,address=ip)))
                with self.assertRaises(ValueError):client.link(grant,self.id,False)
            grant.write_text(json.dumps(data))
            client.link(grant,self.id,False)
            with self.assertRaises(FileExistsError):client.link(grant,self.id,True)
            with self.assertRaises(ValueError):client.link(grant,"../name",True)

    def test_separate_credentials(self):
        raw=os.urandom(32)
        derived=client.scoped(raw,"1"*64,"2"*64,"3"*64)
        self.assertNotEqual(derived,raw)
        self.assertNotEqual(derived,client.scoped(raw,"4"*64,"2"*64,"3"*64))
        self.assertNotEqual(derived,client.scoped(raw,"1"*64,"3"*64,"2"*64))
        self.assertNotEqual(contacts.mac(derived,"login:check"),contacts.mac(raw,"login:check"))

    def test_only_complete_automatic_copies_of_fast_profile(self):
        with patch.object(store,"ROOT",self.root/"storage"),patch.object(store,"environment",return_value=True):
            owner="9"*64
            def command(op,body=b"",**kw):
                return store.local(dict(profile="fast",owner=owner,issuer=self.origin,device="c"*64,action=op,**kw),body)
            command("settings",quota=1024,permanent=True,mode=2,paused=False)
            for auto in (False,True):
                i="1"*64 if auto else "0"*64
                command("keep",automatic=auto,**{**{k:self.meta[k] for k in ("size","digest","header","until","target")},"id":i})
                self.assertEqual(client.snapshot(owner)[0],[])
                command("seal",self.data,id=i,part=0,automatic=auto)
            self.assertEqual(len(client.snapshot(owner)[0]),1)
            command("settings",quota=1024,permanent=True,mode=2,paused=True)
            self.assertEqual(client.snapshot(owner)[0],[])
            with self.assertRaises(ValueError):client.portion(owner,"1"*64,0)


if __name__=="__main__":unittest.main()
