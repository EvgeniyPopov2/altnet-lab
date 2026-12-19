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
        self.peers=[dict(id=str(n)*64,dev=str(n)*64,route=True,own=False) for n in range(1,5)]
        self.sync=SimpleNamespace(me=dict(id=self.id),peers={p["dev"]:p for p in self.peers},
            lobby=SimpleNamespace(room=False,route_current=lambda:True),fetch_copy=AsyncMock(return_value=self.data))
        self.manager=fast.FastCopies(self.sync,{i:[self.cid] for i in [*self.sync.peers,self.id]})
        self.addAsyncCleanup(self.manager.close)
        store.configure(self.root,store.GIB,0)
        self.plan={"site":self.cid,"bytes":len(self.data)}

    async def test_fourth_ticket_only_for_distinct_indexes(self):
        async def submit(n,query):
            p=self.peers[n]
            return await self.manager.command(dict(op="attachment",issuer=p["id"],device=p["dev"],query=query))
        for n in range(3):self.assertIn("ticket",await submit(n,dict(mode="index")))
        for q in (dict(mode="forward"),dict(mode="primeIndex"),dict(mode="index",part=0)):
            self.assertEqual(await submit(3,q),{})
        self.assertEqual(await submit(2,dict(mode="index")),{})
        self.assertIn("ticket",await submit(3,dict(mode="index")))
        self.assertEqual(await submit(3,dict(mode="index")),{})
        self.assertEqual(len(self.manager.file_jobs),4)

    async def test_no_extra_ticket_with_active_download(self):
        for i,p in enumerate(self.peers):
            q=dict(mode="index") if i else dict(mode="forward",part=0)
            entry=await self.manager.command(dict(op="attachment",issuer=p["id"],device=p["dev"],query=q))
            self.assertEqual("ticket" in entry,i<3)

    async def test_attachment_disconnect_only_for_idempotent_reads(self):
        import ssl
        peer=self.peers[0]
        async def submit(error,**query):
            self.sync.fetch_copy=AsyncMock(side_effect=error)
            subject=dict(op="attachment",issuer=peer["id"],device=peer["dev"])
            ticket=await self.manager.command(dict(subject,query=query))
            await asyncio.wait_for(self.manager.file_jobs[ticket["ticket"]][0],1)
            result=await self.manager.command(dict(subject,**ticket))
            self.assertFalse(self.manager.file_jobs)
            return result
        for error in (ConnectionResetError(),asyncio.IncompleteReadError(b"short",12),asyncio.TimeoutError()):
            for query in ({},{"mode":"forward"}):
                self.assertEqual(await submit(error,part=0,**query),{"interrupted":True})
        for error in (ValueError(),PermissionError(),ssl.SSLError(),OSError("disk")):
            self.assertEqual(await submit(error,part=0),{})
        for query in ({"mode":"proof"},{"mode":"share","part":4},{"mode":"index"}):
            self.assertEqual(await submit(ConnectionResetError(),**query),{})

    async def test_attachment_refresh_does_not_consume_proof_or_block_other_device(self):
        started=asyncio.Event()
        async def fetch(peer,*args,attachment):
            if attachment.get("list"):
                started.set()
                await release.wait()
            return ("list" if attachment.get("list") else attachment["mode"]).encode()
        release=asyncio.Event()
        self.sync.fetch_copy=fetch
        cmd=self.manager.command
        def ask(n,**arg):
            return cmd(dict(op="attachment",issuer=self.peers[n]["id"],device=self.peers[n]["dev"],**arg))
        first=await ask(0,query={"list":True})
        await asyncio.wait_for(started.wait(),1)
        second=await ask(0,query={"mode":"proof","id":"c"*64})
        other=await ask(1,query={"mode":"index"})
        self.assertEqual(await ask(1,**first),{})
        self.assertEqual(await ask(2,query={"mode":"index"}),{})
        await asyncio.wait_for(self.manager.file_jobs[other["ticket"]][0],1)
        self.assertEqual(await ask(0,**second),{"waiting":True})
        release.set()
        for i,ticket,payload in [(0,second,b"proof"),(0,first,b"list"),(1,other,b"index")]:
            await asyncio.wait_for(self.manager.file_jobs[ticket["ticket"]][0],1)
            self.assertEqual((await ask(i,**ticket))["chunk"],base64.urlsafe_b64encode(payload).decode().rstrip("="))
            self.assertEqual(await ask(i,**ticket),{})

    def two_blocks(self,count=2):
        def cid(key):
            return "b"+base64.b32encode(key).decode().lower().rstrip("=")
        def record(value,codec):
            key=bytes((1,codec,18,32))+hashlib.sha256(value).digest()
            return key,bytes([len(key)+len(value)])+key+value
        raw=[record(bytes([i+1])*5,0x55) for i in range(count)]
        root,manifest=record(b"\xa1\x67version\x02",0x71)
        head=b"\xa2\x65roots\x81\xd8\x2a\x58\x25\x00"+root+b"\x67version\x01"
        data=bytes([len(head)])+head+manifest+b"".join(v for _,v in raw)
        salt="a"*32
        for p in self.peers[:2]:
            self.manager.observe(p,dict(salt=salt,tags=[fast.tag(salt,cid(root))]))
        return cid(root),[cid(k) for k,_ in raw],data

    async def test_real_block_rates_and_failed_peer(self):
        m=self.manager
        a,b=self.peers[:2]
        for p in (a,b):m.observe(p,self.plan)
        def record(value):
            key=b"\x01\x55\x12\x20"+hashlib.sha256(value).digest()
            n=len(key)+len(value)
            return bytes((128|n&127,128|(n>>7)&127,n>>14))+key+value
        data=self.data+record(b"z"*131072)
        self.sync.fetch_copy.side_effect=[data,data[:-1]+b"!",data]
        m.lookup(self.cid)
        await m.download["task"]
        self.assertEqual(m.samples,1)
        m.discard(m.download)
        m.lookup(self.cid)
        await m.download["task"]
        self.assertEqual(m.download["data"],data)
        self.assertEqual(m.samples,2)
        self.assertNotIn(b["dev"],m.rates)
        self.assertIn(b["dev"],m.slow_until)
        self.assertEqual([x.args[0] for x in self.sync.fetch_copy.await_args_list],[a,b,a])

    async def test_prefer_fast_holder_skip_slow_split_and_keep_fallback(self):
        cid,ids,data=self.two_blocks()
        m=self.manager
        a,b=self.peers[:2]
        m.measured(a,True,131072,2)
        m.measured(b,True,131072,0.5)
        self.sync.fetch_copy.side_effect=[data,OSError(),data]
        m.lookup(cid,ids)
        await m.download["task"]
        self.sync.fetch_copy.assert_awaited_once()
        self.assertEqual(self.sync.fetch_copy.await_args.args[0],b)
        self.assertEqual(m.download["data"],data)
        self.assertEqual(m.report()["speedChoices"],1)
        self.assertEqual(m.last_choice,(256,64))
        m.discard(m.download)
        m.lookup(cid,ids)
        await m.download["task"]
        self.assertEqual(m.download["source"],a["dev"])
        self.assertEqual(m.choices,1)
        self.assertEqual(m.dual_reads,0)

    def test_expiry_route_relief_and_owner_boundaries(self):
        m=self.manager
        a,b=self.peers[:2]
        for p in (a,b):m.observe(p,self.plan)
        m.measured(a,True,32000,1)
        m.measured(a,True,131072,0)
        self.assertFalse(m.samples)
        m.measured(a,True,131072,2)
        m.measured(b,True,131072,0.5)
        now=fast.time.monotonic()
        self.assertEqual(m.prefer_speed([a,b],now),(b["dev"],256,64))
        m.offers[b["dev"]][1]["relief"]=True
        self.assertIsNone(m.prefer_speed([a,b],now))
        m.offers[b["dev"]][1].pop("relief")
        m.slow_until[b["dev"]]=now+10
        self.assertIsNone(m.prefer_speed([a,b],now))
        self.assertFalse(m.rate(a,now+91))
        b["route"]="changed"
        self.assertFalse(m.rate(b,now))
        b["id"]=a["id"]
        m.measured(b,"changed",131072,1)
        self.assertIsNone(m.prefer_speed([a,b],now+12))
        m.observe(b,None)
        self.assertFalse(m.rates)

    async def test_confirmation_during_previous_exchange_cannot_be_postponed(self):
        import contact_sync as cs
        from unittest.mock import Mock
        p=self.peers[0]
        p.update(key=b"q"*32,route=("contact","digest"),delay=2,copy_version=1,next=0)
        client=cs.Sync.__new__(cs.Sync)
        client.copy_wake=asyncio.Event()
        client.meeting=SimpleNamespace(batch=8,offers=lambda *_:([],{}))
        client.self_device=self.id
        client.peers={p["dev"]:p}
        client.tokens={}
        client.active=set()
        client.open_peer=AsyncMock(return_value=(None,Mock()))
        client.wanted=lambda:[]
        client.accept_payload=lambda *_:None
        client.payload=lambda *_:{"inventory":p["copy_version"]}
        challenge="a"*64
        received=[]
        async def send(writer,message):
            if "nonce" in message:
                proof=cs.b64(cs.mac(p["key"],"server:"+message["nonce"]+challenge+p["route"][1]))
                received.extend([dict(proof=proof,want=[],payload={},seen=None),{"ok":True}])
            elif message["inventory"]==1:
                p.update(copy_version=2,next=0)
        async def read(_):return received.pop(0)
        client.write=send
        client.read=read
        for changed in (True,False):
            received.append(dict(challenge=challenge))
            client.copy_wake.clear()
            await client.exchange(p)
            self.assertFalse(p["failed"])
            self.assertEqual(p["next"]==0,changed)
            self.assertEqual(client.copy_wake.is_set(),changed)

    async def test_commit_updates_inventory_and_wakes_sender_once(self):
        m=self.manager
        store.set_consent(self.id,True,False)
        p,q=self.peers[:2]
        q.update(failed=True,next=93)
        self.sync.copy_wake=asyncio.Event()
        m.observe(p,self.plan)
        await m.tick()
        await m.download["task"]
        self.assertFalse(m.announce())
        self.sync.copy_wake.clear()
        before=p.get("copy_version",0)
        await m.command(dict(op="commit",id=m.report()["pending"],cid=self.cid))
        self.assertTrue(fast.has_copy(m.announce(),self.cid))
        self.assertTrue(self.sync.copy_wake.is_set())
        self.assertEqual((p["next"],p["copy_version"],q["next"]),(-1,before+1,93))
        self.sync.copy_wake.clear()
        await m.refresh()
        self.assertFalse(self.sync.copy_wake.is_set())

    async def test_slow_consumer_can_read_last_tls_chunk_before_sender_closes(self):
        # Ubuntu 22.04, Python 3.10. Быстрая раздача целиком уходит в буфер,
        # пока экономичный получатель ещё читает с ограничением в 1 МиБ/с.
        import socket,ssl,subprocess,secrets
        import contact_sync as cs
        crt,keyfile=self.root/"crt",self.root/"key"
        subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-keyout",str(keyfile),
                        "-out",str(crt),"-nodes","-days","1","-subj","/CN=local"],
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
        server=cs.Sync.__new__(cs.Sync)
        client=cs.Sync.__new__(cs.Sync)
        server.receivers=set()
        server.local_pin=hashlib.sha256(ssl.PEM_cert_to_DER_cert(crt.read_text())).hexdigest()
        client.self_device="a"*64
        key=secrets.token_bytes(32)
        data=b'Q'*2870675
        who=dict(key=key,own=False)
        server.auth={cs.b64(cs.mac(key,"peer:"+client.self_device)):who}
        requests=[]
        async def send(p,request,w):
            requests.append(request)
            await server.write(w,{"bytes":len(data)})
            for b in range(0,len(data),192*1024):
                w.write(data[b:b+192*1024])
                await w.drain()
        server.copies=SimpleNamespace(send=send)
        win=store.TransferWindow(client.self_device)
        win.resources.metrics(4000,3010,62,4)
        client.copies=SimpleNamespace(idle=lambda:True,window=win)
        client.copies.incomingBytes=0
        ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version=ctx.maximum_version=ssl.TLSVersion.TLSv1_3
        ctx.load_cert_chain(crt,keyfile)
        sock=socket.socket(socket.AF_INET6)
        sock.bind(("::1",0))
        self.addCleanup(sock.close)
        who["route"]=("::1",server.local_pin)
        def new_conn(addr,port):
            s=socket.socket(socket.AF_INET6)
            s.setblocking(False)
            return s
        client.lobby=SimpleNamespace(bound=new_conn)
        with patch.object(cs,"PORT",sock.getsockname()[1]):
            async with await asyncio.start_server(server.receive,sock=sock,ssl=ctx):
                result=await asyncio.wait_for(client.fetch_copy(who,self.cid,len(data)),12)
                self.assertEqual(len(result),len(data))
                self.assertEqual(hashlib.sha256(result).digest(),hashlib.sha256(data).digest())
                self.assertEqual(client.copies.incomingBytes,len(data))
                # Загрузка части сайта использует своё согласование slices,
                # без повторного использования канала хранения вложений.
                sliced=await asyncio.wait_for(client.fetch_copy(who,self.cid,None,select=[self.cid]),12)
                self.assertEqual(sliced,data)
                self.assertEqual(requests[-1]["select"],[self.cid])

    async def test_adaptive_parallel_blocks_without_redundant_reads(self):
        cid,ids,data=self.two_blocks(16)
        m=self.manager
        second=asyncio.Event()
        requests=[]
        async def fetch(p,key,_,**options):
            self.assertTrue(options["permitted"]())
            self.assertEqual(key,cid)
            group=options["select"]
            requests.extend(group)
            if p is self.peers[1]:
                await asyncio.wait_for(second.wait(),2)
            elif len(requests)==16:second.set()
            return fast.select_car(data,key,group)
        self.sync.fetch_copy.side_effect=fetch
        m.lookup(cid,ids)
        await m.download["task"]
        self.assertEqual(m.download["data"],data)
        self.assertCountEqual(requests,ids)
        self.assertEqual(m.report()["lastSplit"],(14,2))
        self.assertEqual(m.report()["parallelBlocks"],16)

    async def test_batch_keeps_only_verified_work_and_reassigns_missing(self):
        cid,ids,data=self.two_blocks(12)
        m=self.manager
        calls=[[],[]]
        async def fetch(p,key,_,**options):
            i=self.peers.index(p)
            wanted=options["select"]
            calls[i]+=wanted
            if i==1:return data  # Ответ шире запроса, хотя все хеши корректны.
            return fast.select_car(data,key,wanted)
        self.sync.fetch_copy.side_effect=fetch
        m.lookup(cid,ids)
        await m.download["task"]
        self.assertEqual(m.download["data"],data)
        self.assertCountEqual(calls[0],ids)
        self.assertEqual(calls[1],ids[2:4])
        self.assertEqual(m.report()["reassignedBlocks"],2)
        self.assertEqual(m.report()["dualReads"],0)

    async def test_range_reselects_current_advertisements_after_disconnect(self):
        for mode in ("new","gone","relief","same","expired","route","both","single"):
            with self.subTest(mode=mode):
                m=self.manager
                m.offers.clear()
                m.slow_until.clear()
                m.last_read.clear()
                m.rates.clear()
                m.last_recovery=None
                cid,ids,data=self.two_blocks(32)
                a,b,c,d=self.peers
                c["id"]=b["id"] if mode=="same" else "3"*64
                if mode=="single":
                    m.offers.pop(b["dev"])
                    a["slice_route"]=a["route"]
                calls=[]
                seen=set()
                first=asyncio.Event()
                async def fetch(p,key,_,**options):
                    group=options["select"]
                    calls.append(p)
                    self.assertTrue(options["permitted"]())
                    if p is a and not first.is_set():
                        first.set()
                    elif (p is a and mode in ("both","single")) or p is b:
                        await first.wait()
                        if p is b or mode=="single":
                            await asyncio.sleep(.01)
                            salt="7"*32
                            offer=dict(salt=salt,tags=[fast.tag(salt,cid)])
                            if mode=="relief":offer["relief"]=True
                            m.observe(c,offer)
                            if mode=="gone":m.observe(c,None)
                            if mode=="expired":m.offers[c["dev"]]=(0,offer)
                            if mode=="route":c["failed"]=True
                        options["progress"](8192)
                        raise ConnectionResetError()
                    if p is a and len(calls)>2:await asyncio.sleep(.03)
                    self.assertTrue(seen.isdisjoint(group))
                    seen.update(group)
                    return fast.select_car(data,key,group)
                self.sync.fetch_copy.side_effect=fetch
                m.lookup(cid,ids)
                await m.download["task"]
                self.assertEqual(m.download["data"],data)
                self.assertEqual(seen,set(ids))
                rec=m.report()["lastRecovery"]
                self.assertGreaterEqual(rec["retained"],2)
                self.assertEqual(rec["requested"],32+rec["reassigned"])
                self.assertGreaterEqual(rec["discardedBytes"],8192)
                use=mode in ("new","both","single")
                self.assertEqual(c in calls,use)
                self.assertEqual(rec["replacements"],int(use))
                m.discard(m.download)
                c.pop("failed",None)

    async def test_no_retry_after_lock_during_range(self):
        cid,ids,data=self.two_blocks(16)
        m=self.manager
        for p in self.peers[2:]:
            m.observe(p,dict(salt="a"*32,tags=[fast.tag("a"*32,cid)]))
        async def fetch(p,key,_,**options):
            m.closed=True
            raise ConnectionResetError()
        self.sync.fetch_copy.side_effect=fetch
        m.lookup(cid,ids)
        await m.download["task"]
        self.assertIsNone(m.download)
        self.assertLessEqual(self.sync.fetch_copy.await_count,2)
        self.assertFalse(m.report()["lastRecovery"])

    async def test_new_route_mid_download_does_not_inherit_grant(self):
        cid,ids,data=self.two_blocks(8)
        m=self.manager
        async def fetch(p,key,_,**options):
            p["route"]="changed"
            self.assertFalse(options["permitted"]())
            return fast.select_car(data,key,options["select"])
        self.sync.fetch_copy.side_effect=fetch
        m.lookup(cid,ids)
        await m.download["task"]
        self.assertIsNone(m.download)
        self.assertEqual(self.sync.fetch_copy.await_count,2)
        self.assertFalse(m.rates)

    async def test_no_cid_sent_to_old_peer_or_after_revocation(self):
        import contact_sync as cs
        from unittest.mock import Mock
        p=self.peers[0]
        p.update(key=b"q"*32,route=("contact","digest"))
        for old in (True,False):
            client=cs.Sync.__new__(cs.Sync)
            client.copies=self.manager
            client.self_device=self.id
            writer=Mock()
            client.open_peer=AsyncMock(return_value=(None,writer))
            received=[dict(challenge="a"*64)]
            async def send(w,message):
                proof=cs.b64(cs.mac(p["key"],"copy-server:"+message["nonce"]+"a"*64+p["route"][1]))
                received.append(dict(proof=proof,slices=not old))
            async def read(_):return received.pop(0)
            client.write=AsyncMock(side_effect=send)
            client.read=read
            with self.assertRaises(ValueError):
                await client.fetch_copy(p,self.cid,None,select=["block"],permitted=lambda:old or bool(received))
            self.assertEqual(client.write.await_count,1)
            self.assertNotIn("cid",client.write.await_args.args[1])
            writer.close.assert_called_once()

    def test_strict_car_order_and_bounds(self):
        cid,ids,data=self.two_blocks(6)
        from replica_car import checked_slice,combine_selected,slice_limit
        header,blocks=checked_slice(data,cid,ids)
        for group in [ids+ids[:1],ids[:-1],ids[:-1]+[self.cid],[],ids*11]:
            with self.assertRaises(ValueError):checked_slice(data,cid,group)
        with self.assertRaises(ValueError):checked_slice(data[:-1]+b"!",cid,ids)
        with self.assertRaises(ValueError):checked_slice(bytes(slice_limit(1)+1),cid,ids[:1])
        with self.assertRaises(ValueError):combine_selected(header,blocks,cid,ids[:-1])
        self.assertEqual(combine_selected(header,blocks,cid,ids),data)

    async def test_split_read_retries_only_the_corrupt_half(self):
        root,ids,data=self.two_blocks()
        m=self.manager
        first,last=[fast.select_car(data,root,[key]) for key in ids]
        self.sync.fetch_copy.side_effect=[first,last[:-1]+b"!",last]
        m.start(root,self.peers[:2],select=ids)
        await m.download["task"]
        self.assertEqual(m.download["data"],data)
        calls=self.sync.fetch_copy.await_args_list
        self.assertEqual([c.kwargs["select"] for c in calls],[[ids[0]],[ids[1]],[ids[1]]])
        self.assertEqual([c.args[0] for c in calls],[self.peers[i] for i in [0,1,0]])
        self.assertEqual(m.dual_reads,0)

    async def test_two_devices_of_one_owner_are_not_two_sources(self):
        root,ids,data=self.two_blocks()
        self.peers[1]["id"]=self.peers[0]["id"]
        self.sync.fetch_copy.return_value=data
        m=self.manager
        m.start(root,self.peers[:2],select=ids)
        await m.download["task"]
        self.assertEqual(m.download["data"],data)
        self.sync.fetch_copy.assert_awaited_once()
        self.assertEqual(self.sync.fetch_copy.await_args.kwargs["select"],ids)
        self.assertEqual(m.dual_reads,0)

    async def test_call_during_split_read_discards_both_halves(self):
        root,ids,data=self.two_blocks()
        async def answer(*args,**kwargs):
            self.sync.lobby.room=True
            return data
        self.sync.fetch_copy.side_effect=answer
        m=self.manager
        m.start(root,self.peers[:2],select=ids)
        await m.download["task"]
        self.assertIsNone(m.download)
        self.assertEqual(m.dual_reads,0)

    async def test_partial_read_is_never_an_automatic_placement(self):
        for request in [dict(cid=self.cid,auto=True,select="start"),
                        dict(cid=self.cid,auto=False,select=["../file"]),
                        dict(cid=self.cid,auto=True,via=True,select="start")]:
            with self.assertRaises(ValueError):
                await self.manager.send(self.peers[0],request,None)
        self.assertIsNone(self.manager.download)
        self.assertFalse(self.manager.sending)

    async def test_direct_reads_from_different_owners_raise_target_only_for_active_site(self):
        store.set_consent(self.id,False,True)
        folder=self.root/"published-car";folder.mkdir()
        (folder/(self.cid+".car")).write_bytes(self.data)
        (folder/"current").write_text(self.cid+" both")
        m=self.manager
        self.sync.write=AsyncMock()
        await m.refresh()
        writer=SimpleNamespace(write=lambda block:None,drain=AsyncMock())
        p,q,r,s=self.peers
        await m.send(p,dict(cid=self.cid,auto=True),writer)
        await m.send(q,dict(cid=self.cid,auto=False),writer)
        await m.send(dict(q,dev="5"*64),dict(cid=self.cid,auto=False),writer)
        self.assertEqual(m.report()["target"],2)
        writer.drain.side_effect=OSError()
        with self.assertRaises(OSError):await m.send(r,dict(cid=self.cid,auto=False),writer)
        self.assertEqual(m.report()["target"],2)
        writer.drain.side_effect=None
        await m.send(r,dict(cid=self.cid,auto=False),writer)
        self.assertEqual(m.report()["target"],3)
        self.assertTrue(m.reserve(q,self.cid))
        self.assertFalse(m.reserve(dict(q,dev="5"*64),self.cid))
        self.assertTrue(m.reserve(r,self.cid))
        self.assertFalse(m.reserve(s,self.cid))
        (folder/"paused").touch()
        await m.refresh()
        self.assertEqual(m.report()["target"],2)
        self.assertFalse(m.demand.recent)

    async def test_alternative_gets_full_body_time_even_after_failed_first_route(self):
        m=self.manager
        first,second=self.peers[:2]
        for p in (first,second):m.observe(p,self.plan)
        self.sync.fetch_copy.side_effect=[asyncio.TimeoutError(),self.data,self.data]
        key=m.lookup(self.cid)
        await m.download["task"]
        self.assertEqual(self.sync.fetch_copy.await_args_list[0].kwargs,dict(setup_timeout=8))
        self.assertEqual(self.sync.fetch_copy.await_args_list[1].kwargs,{})
        self.assertEqual(m.download["source"],second["dev"])
        await m.command(dict(op="drop",id=key))
        m.lookup(self.cid)
        await m.download["task"]
        self.assertEqual(m.download["source"],second["dev"])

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


    def stamped(self):
        salt="d"*32
        return dict(salt=salt,tags=[fast.tag(salt,self.cid)])

    async def forward(self):
        store.set_consent(self.id,True,False,assist=True)
        store.pin(self.cid,self.data)
        m=self.manager
        m.observe(self.peers[0],self.plan,{"ask":self.cid})
        m.observe(self.peers[1],{},dict(accept=True))
        await m.refresh()
        m.plan_neighbors()
        return m

    async def test_only_one_indirect_target_and_no_identity_in_payload(self):
        m=await self.forward()
        a,b,c=self.peers[:3]
        m.observe(c,{},dict(accept=True))
        m.plan_neighbors()
        offer=m.neighbor_payload(b,m.announce())
        self.assertEqual(offer,dict(assist=True,offer=self.cid,size=len(self.data)))
        self.assertTrue(m.can_forward(b,self.cid))
        self.assertFalse(m.can_forward(c,self.cid))
        self.assertEqual(m.neighbor_payload(c,m.announce()),dict(assist=True))
        m.assigned_until=0
        m.plan_neighbors()
        self.assertTrue(m.can_forward(c,self.cid))
        self.assertFalse(m.can_forward(b,self.cid))
        m.observe(c,self.stamped(),dict(accept=True))
        m.plan_neighbors()
        self.assertIsNone(m.assignment)
        self.assertEqual(m.neighbor_payload(a,m.announce()),dict(assist=True,found=self.cid))
        self.assertNotIn("found",m.neighbor_payload(b,m.announce()))

    async def test_relay_requires_current_signed_card_and_fresh_request(self):
        m=await self.forward()
        a,b=self.peers[:2]
        self.assertTrue(m.can_forward(b,self.cid))
        m.sites[a["id"]]=[]
        self.assertFalse(m.can_forward(b,self.cid))
        m.sites[a["id"]]=[self.cid]
        m.offers[a["dev"]]=(0,self.plan)
        self.assertFalse(m.can_forward(b,self.cid))
        m.observe(a,self.plan)
        m.plan_neighbors()
        self.assertIsNone(m.assignment)
        m.observe(a,self.plan,{"ask":self.cid})
        m.plan_neighbors()
        store.set_consent(self.id,True,False)
        self.assertFalse(m.can_forward(b,self.cid))
        self.assertFalse(m.neighbor_payload(b,m.announce()))

    async def test_relay_never_counts_as_direct_or_grants_another_hop(self):
        m=self.manager
        m.publication=(self.cid,len(self.data),None)
        m.rights=dict(extend=True)
        a,b=self.peers[:2]
        m.observe(a,self.stamped(),dict(assist=True))
        m.plan_neighbors()
        m.observe(a,self.stamped(),dict(assist=True,found=self.cid))
        m.plan_neighbors()
        self.assertTrue(m.report()["indirect"])
        self.assertEqual(m.report()["copies"],1)
        self.assertEqual(m.plan[a["dev"]],dict(ask=self.cid))
        m.observe(b,self.stamped(),dict(assist=True))
        m.plan_neighbors()
        self.assertFalse(m.report()["indirect"])
        self.assertFalse(m.plan)
        m.observe(b,dict(self.stamped(),relief=True),dict(assist=True))
        m.plan_neighbors()
        self.assertEqual(m.plan,{b["dev"]:dict(ask=self.cid)})
        # После паузы прежнее подтверждение от a не относится к новому запросу у b.
        self.assertFalse(m.report()["indirect"])
        m.observe(b,dict(self.stamped(),relief=True),dict(assist=True,found=self.cid))
        m.plan_neighbors()
        self.assertTrue(m.report()["indirect"])
        self.assertEqual(m.report()["copies"],2)

    async def test_unanswered_request_rotates_and_late_receipt_is_not_counted(self):
        m=self.manager
        m.publication=(self.cid,len(self.data),None)
        m.rights=dict(extend=True)
        a,b=self.peers[:2]
        for p in (a,b):m.observe(p,dict(self.stamped(),relief=True),dict(assist=True))
        m.plan_neighbors()
        self.assertEqual(m.plan,{a["dev"]:dict(ask=self.cid)})
        m.helper_until=0
        m.plan_neighbors()
        self.assertEqual(m.plan,{b["dev"]:dict(ask=self.cid)})
        m.observe(a,self.stamped(),dict(assist=True,found=self.cid))
        m.plan_neighbors()
        self.assertFalse(m.report()["indirect"])
        m.observe(b,dict(self.stamped(),relief=True),dict(assist=True,found=self.cid))
        m.helper_until=0
        m.plan_neighbors()
        self.assertTrue(m.report()["indirect"])
        self.assertEqual(m.plan,{b["dev"]:dict(ask=self.cid)})
        m.rights={}
        m.plan_neighbors()
        self.assertIsNone(m.helper)
        self.assertFalse(m.report()["indirect"])

    async def test_referred_commit_requires_explicit_opt_in(self):
        m=self.manager
        store.set_consent(self.id,True,False)
        p=self.peers[0]
        m.sites.clear()
        near=dict(assist=True,offer=self.cid,size=len(self.data))
        m.observe(p,self.stamped(),near)
        await m.tick()
        self.assertIsNone(m.download)
        store.set_consent(self.id,True,False,accept=True,assist=True)
        await m.refresh()
        await m.tick()
        await m.download["task"]
        self.sync.fetch_copy.assert_awaited_once_with(p,self.cid,len(self.data),via=True)
        key=m.report()["pending"]
        self.assertTrue(key)
        m.observe(p,self.stamped())
        with self.assertRaises(ValueError):await m.command(dict(op="commit",id=key,cid=self.cid))
        m.observe(p,self.stamped(),near)
        store.set_consent(self.id,True,False)
        with self.assertRaises(ValueError):await m.command(dict(op="commit",id=key,cid=self.cid))
        self.assertFalse(store.available(self.cid))
        store.set_consent(self.id,True,False,accept=True,assist=True)
        await m.command(dict(op="commit",id=key,cid=self.cid))
        self.assertEqual(m.report()["viaStored"],1)
        m.observe(self.peers[1],{},dict(accept=True))
        await m.tick()
        self.assertIsNone(m.assignment)
        self.assertNotIn("offer",m.neighbor_payload(self.peers[1],m.announce()))

    def test_strict_neighbor_policy_and_formats(self):
        for option in ("extend","assist","accept"):
            with self.assertRaises(ValueError):store.set_consent(self.id,False,False,**{option:True})
        store.set_consent(self.id,True,True,extend=True,assist=True,accept=True)
        store.configure(self.root,0,0)
        policy=store.consent(self.id)
        self.assertTrue(policy["extend"])
        self.assertFalse(policy["assist"] or policy["accept"])
        for bad in (dict(ask=self.cid),dict(assist=True,offer=self.cid),dict(accept=1),dict(assist=False),
                    dict(owner=self.id),dict(assist=True,offer=self.cid,size=0),dict(found=self.cid)):
            with self.assertRaises(ValueError):fast.parse_neighbor(bad,self.stamped())
        with self.assertRaises(ValueError):fast.parse_neighbor(dict(assist=True,offer=self.cid,size=1),{})

    async def test_publication_gate_and_call_never_clear_pins(self):
        w=SimpleNamespace(write=unittest.mock.Mock(),drain=AsyncMock())
        store.pin(self.cid,self.data)
        self.manager.window.allows=lambda upload=False:not upload
        with self.assertRaises(ValueError):
            await self.manager.send(self.peers[0],dict(cid=self.cid,auto=False),w)
        self.manager.window.allows=lambda upload=False:True
        await self.manager.command(dict(op="priority",busy=True))
        self.assertFalse(self.manager.idle())
        await self.manager.command(dict(op="priority",busy=False))
        self.assertTrue(self.manager.idle())
        self.assertEqual(store.read(self.cid),self.data)
        self.assertEqual(self.manager.report()["outgoingBytes"],0)
        w.write.assert_not_called()

    async def test_withdrawal_while_sending_prevents_bytes(self):
        m=await self.forward()
        writer=SimpleNamespace(write=unittest.mock.Mock(),drain=AsyncMock())
        async def revoke(*args):store.set_consent(self.id,True,False)
        m.sync.write=revoke
        with self.assertRaises(ValueError):await m.send(self.peers[1],dict(auto=True,via=True,cid=self.cid),writer)
        writer.write.assert_not_called()
        self.assertFalse(m.sending)


if __name__=="__main__":unittest.main()
