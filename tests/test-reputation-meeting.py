"""Проверки закрытия, границ сообщений и квитанций без выхода в сеть."""
import asyncio
import base64
from contextlib import ExitStack, nullcontext
import hashlib
import json
import socket
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'browser/tor-browser/linux'), str(ROOT/'scripts')]
import reputation_mailbox as mail
import anonymous_reputation_transport as transport


class TorReplicaTail(unittest.IsolatedAsyncioTestCase):
    async def test_offer_authorizes_only_one_matching_read(self):
        film,origin="b"*64,"a"*64
        listing=json.dumps([dict(id=film)]).encode()
        scope=mail.attachment_scope(dict(mode="forward",origin=origin),listing)
        pull=dict(mode="forward",origin=origin,id=film,part=0)
        s=mail.Showcase.__new__(mail.Showcase)
        s.current=lambda:True
        s.route={"attachmentPeer":"alice"}
        s.offer_channel=None
        reader,writer=asyncio.StreamReader(),Mock()
        writer.is_closing.return_value=False
        s.retain_offer_channel(reader,writer,scope)
        mail._prepared_attachments.add(s)
        self.addCleanup(s.drop_offer_channel)
        with patch.object(mail.traffic,"allowed",return_value=True):
            for bad in (dict(pull,id="c"*64),dict(pull,origin="d"*64),dict(pull,mode="share"),
                        dict(pull,part=True),dict(pull,other=1)):
                self.assertIsNone(s.take_offer_channel(dict(attachment=bad)))
            self.assertIsNone(s.take_offer_channel(dict(cid=film)))
            self.assertEqual(s.take_offer_channel(dict(attachment=pull)),(reader,writer))
            self.assertIsNone(s.take_offer_channel(dict(attachment=pull)))
            s.retain_offer_channel(reader,writer,scope)
            mail._prepared_attachments.add(s)
            s.current=lambda:False
            self.assertIsNone(s.take_offer_channel(dict(attachment=pull)))
            self.assertNotIn(s,mail._prepared_attachments)
            writer.close.assert_called_once()

    async def test_attachment_follow_reserves_again_and_rechecks_rights(self):
        import attachment_store
        sends=asyncio.Semaphore(1)
        film="b"*64
        good=dict(mode="forward",origin="a"*64,id=film,part=0)
        for warm,revoked,query in [(False,False,good),(True,False,good),(True,True,good),
                                   (True,False,dict(good,id="e"*64)),(True,False,dict(good,mode="share"))]:
            active=True
            async def follow(*args,**kwargs):
                nonlocal active
                self.assertFalse(sends.locked())
                active=not revoked
                return dict(attachment=query)
            traffic=Mock(window=None,allowed=lambda *a:True,reserve=AsyncMock(),write=AsyncMock())
            with patch.object(mail,"traffic",traffic),patch.object(mail,"_read",side_effect=follow) as read, \
                    patch.object(mail,"_write",AsyncMock()),patch.object(attachment_store,"serve",
                    side_effect=[json.dumps([dict(id=film)]).encode(),b"block"]) as serve:
                transfer=mail.serve_attachment(None,None,dict(mode="index"),dict(scope="s"),
                                                lambda:active,sends,"peer",warm)
                if revoked or query!=good:
                    with self.assertRaises(ValueError):await transfer
                else:await transfer
                count=2 if warm and not revoked and query==good else 1
                self.assertEqual(read.await_count,int(warm))
                self.assertEqual(serve.call_count,count)
                self.assertEqual(traffic.reserve.await_count,count)
                self.assertEqual(traffic.write.await_count,count)

    async def test_slow_mirror_drains_tls_without_holding_send_slot(self):
        # Ubuntu 22.04, Python 3.10. close_notify во время паузы чтения может
        # сломать resume_reading перед последними 2–4 блоками.
        import ssl, subprocess, tempfile
        data=b"Q"*2870675
        cid="bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq"
        slots=asyncio.Semaphore(1)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"source.car"
            path.write_bytes(data)
            crt,key=Path(tmp)/"crt",Path(tmp)/"key"
            subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-keyout",str(key),
                            "-out",str(crt),"-nodes","-days","1","-subj","/CN=localhost",
                            "-addext","subjectAltName=IP:127.0.0.1"],
                           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
            ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.minimum_version=ssl.TLSVersion.TLSv1_3
            ctx.load_cert_chain(crt,key)
            client=ssl.create_default_context(cafile=str(crt))
            ended=asyncio.Event()
            async def share(reader,writer):
                try:
                    await mail.serve_showcase(reader,writer,{"items":[cid]},lambda:True,slots,
                                              True,mail.Distribution(),(0,0))
                finally:
                    writer.close()
                    ended.set()
            with patch.object(mail,"active_publication",return_value=path), \
                 patch.object(mail,"publication_offer",return_value={"cid":cid,"bytes":len(data)}):
                async with await asyncio.start_server(share,"127.0.0.1",0,ssl=ctx) as server:
                    port=server.sockets[0].getsockname()[1]
                    reader,writer=await asyncio.open_connection("127.0.0.1",port,ssl=client)
                    received=bytearray()
                    try:
                        await mail._write(writer,{"mirror":cid})
                        self.assertEqual(await mail._read(reader),{"size":len(data)})
                        while len(received)<len(data):
                            await asyncio.sleep(.01)
                            count=min(mail.SITE_CHUNK,len(data)-len(received))
                            try:received+=await asyncio.wait_for(reader.readexactly(count),3)
                            except Exception as exc:
                                self.fail(f"Read {len(received)}/{len(data)} bytes before {type(exc).__name__}")
                        self.assertEqual(hashlib.sha256(received).digest(),hashlib.sha256(data).digest())
                        self.assertFalse(slots.locked())
                        self.assertFalse(ended.is_set())
                    finally:
                        writer.close()
                        await asyncio.wait_for(ended.wait(),3)


class TrafficPriority(unittest.IsolatedAsyncioTestCase):
    async def test_blocks_upload_before_first_byte_and_respects_manual_pause_after_call(self):
        traffic=mail.PublicationTraffic()
        traffic.window=Mock()
        traffic.window.resources.pace=AsyncMock()
        traffic.window.allows.side_effect=lambda upload: not upload
        sink=Mock(drain=AsyncMock())
        traffic.priority=True
        self.assertFalse(traffic.allowed())
        with self.assertRaises(ValueError):
            await traffic.write(sink,b"voice")
        traffic.priority=False
        self.assertTrue(traffic.allowed())
        with self.assertRaises(ValueError):
            await traffic.write(sink,b"pause")
        sink.write.assert_not_called()
        self.assertEqual(traffic.outgoing,0)
        self.assertIsNone(traffic.pending)

    async def test_aggregates_only_payload_and_stops_before_next_chunk(self):
        traffic=mail.PublicationTraffic()
        traffic.window=Mock()
        traffic.window.resources.pace=AsyncMock()
        traffic.window.allows.return_value=True
        sink=Mock(drain=AsyncMock())
        with patch.object(mail,"emit") as output:
            await traffic.write(sink,b"1234")
            timer=traffic.pending
            self.addCleanup(timer.cancel)
            traffic.count(incoming=17)
            await traffic.write(sink,b"56")
            self.assertIs(traffic.pending,timer)
            traffic.priority=True
            with self.assertRaises(ValueError):
                await traffic.write(sink,b"789")
            self.assertEqual(sink.write.call_count,2)
            output.assert_not_called()
            timer.cancel()
            traffic.flush()
            output.assert_called_once_with(type="traffic",incoming=17,outgoing=6)
            self.assertEqual((traffic.incoming,traffic.outgoing,traffic.pending),(0,0,None))


class Showcases(unittest.IsolatedAsyncioTestCase):
    cid = 'bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq'

    async def test_v12_receipt_uses_held_stream_only_after_local_commit(self):
        active=True
        s=mail.Showcase(None,None,{"index":1,"showcase":{}},None,None,lambda:active)
        self.addCleanup(s.drop_commit)
        writer=Mock()
        s.hold_commit(self.cid,writer)
        with patch.object(mail,"replica_tags",return_value={"salt":"a"*32,"tags":["b"*64]}) as tags, \
                patch.object(mail,"_write",AsyncMock()) as send:
            await s.committed("not this transfer")
            tags.assert_not_called()
            send.assert_not_awaited()
            await s.committed(self.cid)
            send.assert_awaited_once_with(writer,tags.return_value)
            writer.close.assert_called_once()
            self.assertIsNone(s.post_commit)
            await s.committed(self.cid)
            s.hold_commit(self.cid,Mock())
            active=False
            await s.committed(self.cid)
            self.assertEqual(send.await_count,1)
            self.assertIsNone(s.post_commit)

    async def test_v12_invalid_or_unrelated_inventory_cannot_confirm(self):
        active=True
        s=mail.Showcase(None,None,{"index":1,"group":2,"showcase":{}},None,None,lambda:active,distribution=Mock())
        salt="a"*32
        tag=hashlib.sha256(("altnet-replica-v1:"+salt+":"+self.cid).encode("ascii")).hexdigest()
        offer={"salt":salt,"tags":[tag]}
        with patch.object(mail,"publication_offer",return_value={"cid":self.cid,"bytes":42}) as plan, \
                patch.object(mail,"emit") as emit,patch.object(mail,"repair_status",return_value=None):
            self.assertFalse(s.accept_receipt(self.cid,None,{"salt":salt,"tags":["0"*64]}))
            self.assertFalse(s.accept_receipt(self.cid,None,None))
            with self.assertRaises(ValueError):s.accept_receipt(self.cid,None,dict(offer,cid=self.cid))
            emit.assert_not_called()
            self.assertTrue(s.accept_receipt(self.cid,None,offer))
            emit.assert_called_once_with(type="replicas",index=1,offer=offer,committed=True,selective=True)
            plan.return_value=None
            self.assertFalse(s.accept_receipt(self.cid,None,offer))
            plan.return_value={"cid":self.cid,"bytes":42,"striped":True}
            self.assertFalse(s.accept_receipt(self.cid,None,offer))
            group=next(iter(mail.GROUPS))
            self.assertFalse(s.accept_receipt(self.cid,group,offer))
            self.assertTrue(s.accept_receipt(self.cid,group,dict(offer,tags=[mail.part_tag(salt,self.cid,group)])))
            active=False
            self.assertFalse(s.accept_receipt(self.cid,None,offer))
            self.assertEqual(emit.call_count,2)

    async def test_v12_receipt_before_card_requires_native_signature_check(self):
        s=mail.Showcase(None,None,{"index":1,"group":2,"showcase":{}},None,None,lambda:True,distribution=Mock())
        salt="a"*32
        tag=hashlib.sha256(("altnet-replica-v1:"+salt+":"+self.cid).encode("ascii")).hexdigest()
        offer={"salt":salt,"tags":[tag]}
        confirm=AsyncMock(side_effect=[False,True])
        with patch.object(mail,"publication_offer",return_value={"cid":self.cid,"bytes":42}), \
                patch.object(mail,"emit") as emit,patch.object(mail,"repair_status",return_value=None):
            self.assertFalse(await s.verify_receipt(confirm,self.cid,None,offer,None))
            self.assertFalse(await s.verify_receipt(confirm,self.cid,None,offer,b"invalid"))
            self.assertFalse(s.card_verified)
            emit.assert_not_called()
            self.assertTrue(await s.verify_receipt(confirm,self.cid,None,offer,b"signed"))
            confirm.assert_awaited_with(1,"showcase",hashlib.sha256(b"signed").hexdigest(),s.current,token="signed")
            self.assertTrue(s.card_verified)
            self.assertTrue(await s.verify_receipt(confirm,self.cid,None,offer,None))
            self.assertEqual(confirm.await_count,2)

    async def test_v12_signed_card_is_optional_and_bounded(self):
        s=mail.Showcase(None,None,{"index":1,"showcase":{"token":"signed"}},None,None,lambda:True)
        writer=Mock(drain=AsyncMock())
        s.hold_commit(self.cid,writer,True)
        offer={"salt":"a"*32,"tags":["b"*64]}
        with patch.object(mail,"replica_tags",return_value=offer),patch.object(mail,"_write",AsyncMock()) as send:
            await s.committed(self.cid)
            send.assert_awaited_once_with(writer,dict(offer,cardBytes=6))
            writer.write.assert_called_once_with(b"signed")
        for size in (True,0,mail.CARD_LIMIT+1,6):
            reader=Mock(readexactly=AsyncMock(return_value=b"signed"))
            ack=AsyncMock(return_value=True)
            with patch.object(mail,"_read",AsyncMock(side_effect=[{"mirror":self.cid},dict(offer,cardBytes=size)])), \
                    patch.object(mail,"serve_payload",AsyncMock(return_value=(self.cid,None))):
                await mail.serve_showcase(reader,Mock(),{},lambda:True,None,receipt=ack,request_card=True)
                if size==6:ack.assert_awaited_once_with(self.cid,None,offer,b"signed")
                else:
                    ack.assert_not_awaited()
                    reader.readexactly.assert_not_awaited()

    async def test_v12_falls_back_to_inventory_when_receipt_lost(self):
        for answer,ok in [(None,False),({"tags":[]},False),({"tags":["tag"]},True)]:
            ack=AsyncMock(return_value=ok)
            with patch.object(mail,"_read",AsyncMock(side_effect=[{"mirror":self.cid},answer or asyncio.IncompleteReadError(b"",4)])), \
                    patch.object(mail,"serve_payload",AsyncMock(return_value=(self.cid,None))):
                result=await mail.serve_showcase(Mock(),Mock(),{},lambda:True,None,receipt=ack)
                self.assertEqual(result,None if ok else (self.cid,None))
                if answer:ack.assert_awaited_once_with(self.cid,None,answer,None)
                else:ack.assert_not_called()

    async def test_receipt_requires_inventory_and_coalesces(self):
        planner=Mock()
        s=mail.Showcase(None,None,{"index":1,"group":2,"showcase":{}},None,None,lambda:True,distribution=planner)
        self.addCleanup(s.cancel_receipt)
        salt="a"*32
        tag=hashlib.sha256(("altnet-replica-v1:"+salt+":"+self.cid).encode("ascii")).hexdigest()
        with patch.object(mail,"publication_offer",return_value={"cid":self.cid,"bytes":42}),patch.object(mail,"repair_status",return_value=None):
            s.expect_copy(self.cid,None)
            timer=s.receipt_timer
            s.expect_copy(self.cid,None)
            self.assertIs(s.receipt_timer,timer)
            timer.cancel()
            s.check_receipt((6,12))
            self.assertTrue(s.refresh_requested.is_set())
            self.assertFalse(await s.wait_for_refresh(0.1))
            planner.observe.assert_not_called()
            s.update_distribution(None,None)
            self.assertTrue(s.receipt)
            s.update_distribution({"salt":salt,"tags":[tag]},None)
            self.assertIsNone(s.receipt_timer)
            self.assertIsNone(s.receipt)

    async def test_receipt_cancels_on_lock_revocation_or_exhaustion(self):
        s=mail.Showcase(None,None,{"index":1,"showcase":{}},None,None,lambda:True)
        for plan,active,expected in [(None,True,False),({"cid":self.cid},False,False),
                                     ({"cid":self.cid,"striped":True},True,False),({"cid":self.cid},True,True)]:
            s.current=lambda:True
            s.expect_copy(self.cid,None)
            s.current=lambda:active
            with patch.object(mail,"publication_offer",return_value=plan):
                timer=s.receipt_timer
                s.check_receipt(())
                self.assertTrue(timer.cancelled())
                self.assertIsNone(s.receipt)
                self.assertEqual(s.refresh_requested.is_set(),expected)

    async def test_offer_refresh_bounded_and_stopped_on_lock(self):
        active=True
        s=mail.Showcase(None,None,{"index":1},None,None,lambda:active)
        s.refresh_offers()
        self.assertTrue(s.refresh_requested.is_set())
        s.refresh_requested.clear()
        s.refresh_offers()
        self.assertFalse(s.refresh_requested.is_set())
        active=False
        s.refresh_allowed=0
        s.refresh_offers()
        self.assertFalse(s.refresh_requested.is_set())

    async def test_first_offer_serves_pending_refresh_without_another_request(self):
        active=True
        s=mail.Showcase(None,None,{"index":1},None,None,lambda:active)
        attempts=[]
        @mail.asynccontextmanager
        async def request(query,limit):
            attempts.append(query)
            reader=asyncio.StreamReader()
            reader.feed_data(b'card')
            yield reader,4,None,None
        async def confirmed(*args,**kwargs):
            s.refresh_offers()
            self.assertEqual((s.lookup.STALL_SECONDS,s.lookup.EVENT_SECONDS,s.lookup.EARLY_RETRY_SECONDS),(2,1.5,12))
            return True
        async def wait(interval):
            nonlocal active
            active=False
            self.assertFalse(s.refresh_requested.is_set())
            self.assertFalse(s.first_inventory)
            self.assertEqual((s.lookup.STALL_SECONDS,s.lookup.EVENT_SECONDS),(4,3))
            return False
        s.request=request
        s.wait_for_refresh=wait
        with patch.object(mail,'emit'):
            await s.poll(confirmed,asyncio.Semaphore(1))
        self.assertEqual(attempts,[{"card":None}])

    async def test_offer_refresh_interrupts_failure_delay_once(self):
        active=True
        s=mail.Showcase(None,None,{"index":1},None,None,lambda:active)
        attempts=[]
        def attempt(query,limit):
            nonlocal active
            attempts.append(query)
            if len(attempts)==2:
                active=False
            raise OSError("offline")
        s.request=attempt
        task=asyncio.create_task(s.poll(None,asyncio.Semaphore(1)))
        await asyncio.sleep(0)
        self.assertEqual(len(attempts),1)
        s.refresh_offers()
        await asyncio.wait_for(task,1)
        self.assertEqual(attempts,[{"card":None},{"card":None}])
        self.assertFalse(s.refresh_requested.is_set())

    def test_progressive_scoped_selection_integrity_and_legacy(self):
        def cid(data,codec):
            return bytes([1,codec,18,32])+hashlib.sha256(data).digest()
        def text(key):
            return "b"+base64.b32encode(key).decode("ascii").lower().rstrip("=")
        def block(data,codec=0x55):
            return bytes([36+len(data)])+cid(data,codec)+data
        page=block(b"article")
        image=block(b"photo")
        video=block(b"movie")
        photo_key=text(cid(b"photo",0x55))
        for version in (1,2):
            data=b"\xa1\x67version"+bytes([version])
            root=cid(data,0x71)
            header=b"\xa2\x65roots\x81\xd8\x2a\x58\x25\x00"+root+b"\x67version\x01"
            head=bytes([len(header)])+header+block(data,0x71)
            car=head+page+image+video
            self.assertEqual(mail.select_car(car,text(root),"start"),head+page if version==2 else car)
            self.assertEqual(mail.select_car(car,text(root),[photo_key]),head+image if version==2 else car)
            with self.assertRaises(ValueError):
                mail.select_car(car[:-1]+b"!",text(root),"start")
        for invalid in ([],[photo_key,photo_key],[text(root)],["../photo"],[text(cid(b"other",0x55))],
                        [photo_key]*65,True,{},None):
            with self.assertRaises(ValueError):mail.select_car(car,text(root),invalid)

    async def test_v10_followup_cannot_change_publication_or_role(self):
        for other in ({"replica":self.cid,"select":"start"},{"cid":"different","select":"start"},
                      {"cid":self.cid},{"mirror":self.cid,"select":"start"}):
            first={"cid":self.cid,"select":"start"}
            with patch.object(mail,"_read",AsyncMock(side_effect=[first,other])), \
                 patch.object(mail,"serve_payload",AsyncMock()) as serve:
                with self.assertRaises(ValueError):
                    await mail.serve_showcase(None,None,{},lambda:True,None,progressive=True)
                self.assertEqual(serve.await_count,1)
        with patch.object(mail,"_read",AsyncMock(return_value={"mirror":self.cid,"select":"start"})), \
             patch.object(mail,"serve_payload",AsyncMock()) as serve:
            with self.assertRaises(ValueError):
                await mail.serve_showcase(None,None,{},lambda:True,None,progressive=True)
            serve.assert_not_called()

    async def test_parallel_query_discloses_no_cid_after_downgrade_or_withdrawal(self):
        salt="4"*32
        tag=hashlib.sha256(("altnet-replica-v1:"+salt+":"+self.cid).encode()).hexdigest()
        offer=dict(salt=salt,tags=[tag])
        for version,verified,held in [(mail.FOLLOW,True,offer),(mail.STREAMS,False,offer),
                                      (mail.RECEIPTS,True,None),(mail.RECEIPTS,True,dict(offer,relief=True))]:
            route=dict(index=1,host="pair",auth=mail.b64(bytes(32)))
            auth=Mock()
            auth.lease.return_value=nullcontext()
            client=mail.Showcase(None,auth,route,b"x"*256,None,lambda:True)
            client.card_verified=verified
            client.latest_offer=held
            client.offer_until=mail.time.monotonic()+150
            writer=Mock()
            client.take_offer_channel=Mock(return_value=(asyncio.StreamReader(),writer))
            query={"replica":self.cid,"select":["block"]}
            with patch.object(mail,"circuit",AsyncMock(return_value=True)), \
                    patch.object(mail,"_pin",return_value=version),patch.object(mail,"_write",AsyncMock()) as writes:
                with self.assertRaises(ValueError):
                    async with client.request(query,100,parts_only=True):self.fail("unexpected disclosure")
                writes.assert_not_awaited()
                writer.close.assert_called_once()

    def test_expired_range_grant_is_not_reused(self):
        client=mail.Showcase(None,Mock(),{"index":1},b"x"*256,None,lambda:True)
        salt="4"*32
        tag=hashlib.sha256(("altnet-replica-v1:"+salt+":"+self.cid).encode()).hexdigest()
        client.latest_offer=dict(salt=salt,tags=[tag])
        client.card_verified=True
        client.offer_until=mail.time.monotonic()+10
        self.assertTrue(client.range_allowed(self.cid))
        client.offer_until=mail.time.monotonic()-1
        self.assertFalse(client.range_allowed(self.cid))

    async def test_v11_only_follow_verified_replica_volumes(self):
        for streams,role,allowed in [(True,"replica",True),(False,"replica",False),(True,"cid",False)]:
            first={"replica":"previous","select":"start"}
            other={role:self.cid,"select":"start"}
            with patch.object(mail,"_read",AsyncMock(side_effect=[first,other,asyncio.TimeoutError()])), \
                 patch.object(mail,"serve_payload",AsyncMock()) as serve:
                run=mail.serve_showcase(None,None,{},lambda:True,None,progressive=True,streams=streams)
                if allowed:
                    await run
                    self.assertEqual(serve.await_count,2)
                else:
                    with self.assertRaises(ValueError):await run
                    self.assertEqual(serve.await_count,1)
        client=mail.Showcase(None,None,dict(index=1),None,None,lambda:True)
        reader=asyncio.StreamReader()
        writer=Mock(is_closing=Mock(return_value=False))
        client.retain_offer_channel(reader,writer,("replica","previous",True))
        query=dict(replica=self.cid,select="start")
        self.assertIsNone(client.take_offer_channel(query))
        salt="4"*32
        tag=hashlib.sha256(("altnet-replica-v1:"+salt+":"+self.cid).encode()).hexdigest()
        client.latest_offer=dict(salt=salt,tags=[tag])
        self.assertIsNone(client.take_offer_channel(dict(cid=self.cid,select="start")))
        self.assertEqual(client.take_offer_channel(query),(reader,writer))

    def test_hot_target_owner_expiry_and_only_one_relief(self):
        plan=mail.Distribution()
        cid=self.cid
        for now in range(10):plan.demand.completed(cid,1,now)
        self.assertEqual(plan.demand.target(cid,10),2)
        plan.demand.completed(cid,2,20)
        self.assertEqual(plan.demand.target(cid,30),3)
        self.assertEqual(plan.demand.target("old",30),2)
        with patch.object(mail.time,"monotonic",return_value=25):
            for i in range(3):self.assertTrue(plan.reserve(i,i,cid))
            self.assertFalse(plan.reserve(0,7,cid))
            self.assertFalse(plan.reserve(3,3,cid))
            salt="1"*32
            tag=hashlib.sha256(("altnet-replica-v1:"+salt+":"+cid).encode()).hexdigest()
            for i in range(2):plan.observe(i,i,cid,dict(salt=salt,tags=[tag],relief=True))
            self.assertTrue(plan.reserve(3,3,cid))
            self.assertFalse(plan.reserve(4,4,cid))
        self.assertEqual(plan.demand.target(cid,309),2)
        for i in range(200):plan.demand.completed(cid,i,i)
        self.assertEqual(len(plan.demand.recent),2)
        plan.demand.completed("new",1,200)
        self.assertEqual(plan.demand.target(cid,201),2)

    def test_slow_senders_signal_only_with_permission_and_expire(self):
        busy=mail.SendPressure()
        busy.completed(1,9,10)
        busy.completed(1,15,20)
        busy.completed(2,7.99,30)
        self.assertFalse(busy.active(31))
        busy.completed(2,8,35)
        self.assertTrue(busy.active(36))
        self.assertFalse(busy.active(170))
        local=dict(scope="2"*64)
        with patch.object(mail,"replica_store") as storage:
            cfg=dict(quota=1000,items=[dict(cid=self.cid)],automatic=True,balance=False)
            storage.return_value.tor_status.return_value=cfg
            self.assertNotIn("relief",mail.replica_tags(local,True,True,True))
            cfg["balance"]=True
            self.assertNotIn("relief",mail.replica_tags(local,True,False,True))
            self.assertEqual(set(mail.replica_tags(local,True,True,True)),{"salt","tags","relief"})
            cfg["automatic"]=False
            self.assertNotIn("relief",mail.replica_tags(local,True,True,True))

    async def test_v9_one_connection_v8_two_with_same_confirmed_read(self):
        for version,want in [(mail.FOLLOW,1),(mail.NEIGHBORS,2)]:
            route=dict(index=1,host="pair",auth=mail.b64(bytes(32)))
            auth=Mock()
            auth.lease.return_value=nullcontext()
            cert=b"x"*256
            client=mail.Showcase(None,auth,route,cert,None,lambda:True)
            attempts=[]
            def pending(*args,repeat):
                attempts.append(repeat)
                return nullcontext(False)
            if version==mail.FOLLOW:
                client.refresh_offers()
            client.lookup.pending=pending
            def channel():
                reader=asyncio.StreamReader()
                writer=Mock(is_closing=Mock(return_value=False))
                tls=writer.get_extra_info.return_value
                tls.version.return_value="TLSv1.3"
                tls.getpeercert.return_value=cert
                tls.selected_alpn_protocol.return_value=version
                if version==mail.FOLLOW or not pairs:reader.feed_data(b"card")
                if version==mail.FOLLOW or pairs:reader.feed_data(b"car")
                pairs.append(writer)
                return reader,writer
            pairs=[]
            headers=[dict(size=4,copies=None,seed=None),dict(size=3)]
            with patch.object(mail,"circuit",AsyncMock(return_value=True)), \
                    patch.object(mail,"recipient_socket",AsyncMock()) as connect, \
                    patch.object(mail.asyncio,"open_connection",AsyncMock(side_effect=lambda **kw:channel())), \
                    patch.object(mail,"_read",AsyncMock(side_effect=headers)), \
                    patch.object(mail,"_write",AsyncMock()) as writes, patch.object(mail,"emit") as output:
                async with client.request({"card":None},100) as (reader,size,_,_):
                    self.assertEqual(await reader.readexactly(size),b"card")
                    client.signed=(self.cid,)
                result=await client.fetch(2,self.cid)
            self.assertEqual(connect.await_count,want)
            self.assertEqual(attempts,[True] if version==mail.FOLLOW else [False,False])
            self.assertEqual(len(pairs),want)
            self.assertEqual([x.args[1] for x in writes.await_args_list],[dict(card=None),dict(cid=self.cid)])
            self.assertEqual(result,{"reused":True} if want==1 else None)
            self.assertEqual(mail.raw(output.call_args.kwargs["chunk"]),b"car")
            for writer in pairs:writer.close.assert_called_once()
            self.assertIsNone(client.offer_channel)

    async def test_expired_offer_channel_never_sends_after_sleep(self):
        client=mail.Showcase(None,None,dict(index=1),None,None,lambda:True)
        writer=Mock(is_closing=Mock(return_value=False))
        client.signed=(self.cid,)
        with patch.object(mail.time,"monotonic",return_value=0) as now:
            client.retain_offer_channel(asyncio.StreamReader(),writer,None)
            now.return_value=3
            self.assertIsNone(client.take_offer_channel(dict(cid=self.cid)))
        writer.close.assert_called_once()
        self.assertIsNone(client.offer_channel)

    async def test_offer_channel_restricted_to_confirmed_owner_or_tag_and_once(self):
        alive=[True]
        client=mail.Showcase(None,None,dict(index=1),None,None,lambda:alive[0])
        reader=asyncio.StreamReader()
        writer=Mock(is_closing=Mock(return_value=False))
        client.retain_offer_channel(reader,writer,None)
        for key in ("card","cid","replica","stripe","mirror","via"):
            self.assertIsNone(client.take_offer_channel({key:self.cid}))
        client.signed=(self.cid,)
        self.assertEqual(client.take_offer_channel({"cid":self.cid}),(reader,writer))
        self.assertIsNone(client.take_offer_channel({"cid":self.cid}))
        salt="4"*32
        tag=hashlib.sha256(("altnet-replica-v1:"+salt+":"+self.cid).encode()).hexdigest()
        offer=dict(salt=salt,tags=[tag])
        client.retain_offer_channel(reader,writer,offer)
        self.assertEqual(client.take_offer_channel({"replica":self.cid}),(reader,writer))
        client.retain_offer_channel(reader,writer,offer)
        alive[0]=False
        self.assertIsNone(client.take_offer_channel({"replica":self.cid}))
        writer.close.assert_called_once()

    async def test_only_first_card_v9_allows_one_read_never_a_placement(self):
        local=dict(items=[],token="signed")
        for version,known,action in [(8,None,"replica"),(9,"known","replica"),(9,None,"replica"),
                                      (9,None,"card"),(9,None,"mirror"),(9,None,"via")]:
            writer=Mock(drain=AsyncMock())
            queries=[{"card":known},{action:self.cid}]
            with patch.object(mail,"_read",AsyncMock(side_effect=queries)) as receive, \
                    patch.object(mail,"_write",AsyncMock()),patch.object(mail,"serve_copy",AsyncMock()) as copy:
                async def run():
                    await mail.serve_showcase(None,writer,local,lambda:True,asyncio.Semaphore(2),True,follow=version==9)
                if action!="replica":
                    with self.assertRaises(ValueError):await run()
                else:await run()
                allowed=version==9 and known is None
                self.assertEqual(receive.await_count,2 if allowed else 1)
                self.assertEqual(copy.await_count,int(allowed and action=="replica"))

    async def test_reused_connection_checks_tls_again_before_sending_cid(self):
        route=dict(index=1,host="pair",auth=mail.b64(bytes(32)))
        auth=Mock()
        auth.lease.return_value=nullcontext()
        client=mail.Showcase(None,auth,route,None,None,lambda:True)
        reader=asyncio.StreamReader()
        writer=Mock(is_closing=Mock(return_value=False))
        client.signed=(self.cid,)
        client.retain_offer_channel(reader,writer,None)
        with patch.object(mail,"circuit",AsyncMock(return_value=True)),patch.object(mail,"_pin",side_effect=ValueError()), \
                patch.object(mail,"_write",AsyncMock()) as send:
            with self.assertRaises(ValueError):
                async with client.request({"cid":self.cid},100):self.fail()
            send.assert_not_awaited()
        writer.close.assert_called_once()

    async def test_recommended_resume_at_verified_stream_boundary(self):
        chunk=mail.SITE_CHUNK
        data=b"A"*chunk+b"B"*chunk+b"end"
        store=Mock()
        plan=mail.Distribution()
        route=dict(index=1,group=7,showcase=dict(scope="2"*64))
        client=mail.Showcase(None,None,route,None,None,lambda:True,distribution=plan)
        now=mail.time.monotonic()
        plan.neighbors.waiting[7,1]=({"cid":self.cid,"bytes":len(data)},now+150)
        for action in ("resume","cancel","cert","wrong-size","exhaust","unavailable"):
            requests=[]
            out=[]
            rights=dict(accept=True)
            @mail.asynccontextmanager
            async def request(query,limit):
                requests.append(query)
                reader=asyncio.StreamReader()
                wrong=action=="wrong-size" and len(requests)>1
                if len(requests)==1:
                    reader.feed_data(data[:chunk+36])
                    if action=="cancel":rights["accept"]=False
                elif action=="cert":raise mail.ssl.SSLError()
                elif action=="unavailable":raise ValueError()
                elif action!="exhaust":reader.feed_data(data[query["offset"]:])
                reader.feed_eof()
                yield reader,len(data)-int(wrong),None,None
            client.request=request
            with patch.object(mail,"replica_store",return_value=store), \
                    patch.object(mail,"neighbor_policy",return_value=rights), \
                    patch.object(mail,"emit",side_effect=lambda **v:out.append(mail.raw(v["chunk"]))), \
                    patch.object(mail.asyncio,"sleep",AsyncMock()):
                if action=="resume":
                    await client.fetch(2,self.cid,True,len(data),via=True)
                    self.assertEqual(b"".join(out),data)
                else:
                    with self.assertRaises((ValueError,mail.ssl.SSLError,asyncio.IncompleteReadError)):
                        await client.fetch(2,self.cid,True,len(data),via=True)
                    self.assertLess(len(b"".join(out)),len(data))
            self.assertEqual(len(requests),1 if action=="cancel" else 3 if action=="exhaust" else 2)
            self.assertEqual(requests[0],{"via":self.cid})
            for q in requests[1:]:self.assertEqual(q,{"via":self.cid,"offset":chunk})

    async def test_resume_response_excludes_prefix_and_rejects_bad_offsets(self):
        chunk=mail.SITE_CHUNK
        data=b"A"*chunk+b"B"
        local=dict(scope="a"*64)
        writer=Mock(drain=AsyncMock())
        store=Mock()
        store.read.return_value=data
        with patch.object(mail,"replica_store",return_value=store),patch.object(mail,"_write",AsyncMock()) as header:
            for bad in (-1,True,chunk-1,2*chunk):
                with self.assertRaises(ValueError):
                    await mail.serve_copy(writer,local,self.cid,lambda:True,offset=bad)
            header.assert_not_called()
            writer.write.assert_not_called()
            await mail.serve_copy(writer,local,self.cid,lambda:True,offset=chunk)
            header.assert_awaited_once_with(writer,{"size":len(data),"offset":chunk})
            writer.write.assert_called_once_with(b"B")

    async def test_v7_does_not_send_or_accept_neighbor_fields(self):
        local=dict(items=[self.cid],token="signed")
        writer=Mock(drain=AsyncMock())
        plan=dict(cid=self.cid,bytes=100)
        roles=dict(assist=True,accept=False)
        planner=mail.Distribution()
        async def send(request,v8):
            with patch.object(mail,"_read",AsyncMock(return_value=request)), \
                    patch.object(mail,"publication_offer",return_value=plan), \
                    patch.object(mail,"neighbor_policy",return_value=dict(extend=True)), \
                    patch.object(mail,"_write",AsyncMock()) as reply:
                await mail.serve_showcase(None,writer,local,lambda:True,asyncio.Semaphore(2),
                                          True,planner,(0,0),True,"key",True,True,v8)
                return reply.await_args.args[1]
        for version in (False,True):
            self.assertEqual(set(await send(dict(card=None),version)),{"size","copies","seed"})
        with self.assertRaises(ValueError):await send(dict(card=None,roles=roles),False)
        with self.assertRaises(ValueError):await send(dict(card=None,roles=dict(roles,accept=1)),True)
        verified=await send(dict(card=None,roles=roles),True)
        self.assertEqual(verified["neighbor"],dict(ask=True,suggest=None,held=None))
        self.assertEqual(verified["seed"],plan)

    async def test_no_recommended_transfer_after_withdrawal(self):
        local=dict(items=[],token="signed",scope="0"*64)
        send=AsyncMock()
        async def receive(writer,local,cid,current,*,offset=0):
            if not current():raise ValueError()
        send.side_effect=receive
        planner=mail.Distribution()
        async def fetch(peer):
            with patch.object(mail,"_read",AsyncMock(return_value={"via":self.cid})), \
                    patch.object(mail,"serve_copy",send):
                await mail.serve_showcase(None,None,local,lambda:True,asyncio.Semaphore(2),
                                          True,planner,peer,neighbors=True)
        with patch.object(mail,"neighbor_policy",return_value=dict(assist=True)) as policy:
            with self.assertRaises(ValueError):await fetch((1,1))
            planner.neighbors.helping[(0,0)]=dict(item=dict(cid=self.cid,bytes=100),target=(1,1),
                current=lambda:True,until=mail.time.monotonic()+60,lease=mail.time.monotonic()+60)
            await fetch((1,1))
            with self.assertRaises(ValueError):await fetch((1,2))
            policy.return_value=dict(assist=False)
            with self.assertRaises(ValueError):await fetch((1,1))

    def test_neighbor_consent_and_message_boundaries(self):
        seed=dict(cid=self.cid,bytes=1024)
        roles=dict(assist=True,accept=True)
        tags={"salt":"1"*32,"tags":[hashlib.sha256(
            ("altnet-replica-v1:"+"1"*32+":"+self.cid).encode()).hexdigest()]}
        msg=dict(ask=True,suggest=seed,held=self.cid)
        mail.check_recommendation(msg,roles,seed,tags)
        for bad in (None,dict(msg,ask=1),dict(msg,group=1),dict(msg,held="wrong"),
                    dict(msg,suggest=dict(seed,bytes=True)),dict(msg,suggest=dict(seed,bytes=mail.MAX_CAR+1))):
            with self.assertRaises(ValueError):mail.check_recommendation(bad,roles,seed,tags)
        for flags,src,offer in ((roles,seed,None),(roles,None,tags),(roles,dict(seed,striped=True),tags),
                                (dict(roles,accept=False),seed,tags),(dict(roles,assist=False),seed,tags)):
            with self.assertRaises(ValueError):mail.check_recommendation(msg,flags,src,offer)

    def test_one_hop_needs_signed_active_card_and_a_local_full_copy(self):
        pool=mail.Neighbors()
        a,c,d=(0,1),(1,3),(2,5)
        seed=dict(cid=self.cid,bytes=1024)
        flags=dict(assist=True,accept=True,extend=False)
        msg=dict(ask=True,suggest=None,held=None)
        tags={"salt":"2"*32,"tags":[hashlib.sha256(
            ("altnet-replica-v1:"+"2"*32+":"+self.cid).encode()).hexdigest()]}
        def reply(peer,roles=flags,inventory=tags):
            return pool.reply(peer,roles,None,inventory,flags,{})
        def observe(src,items,offer=None,request=None):
            pool.observe(src,request,seed,items,offer,flags,lambda:True)
        observe(a,[],request=msg)
        self.assertIsNone(reply(c)["suggest"])
        observe(a,[self.cid],request=msg)
        self.assertIsNone(reply(c,inventory=None)["suggest"])
        self.assertIsNone(reply((a[0],12))["suggest"])
        self.assertIsNone(reply(c,dict(flags,accept=False))["suggest"])
        self.assertEqual(reply(c)["suggest"],seed)
        self.assertIsNone(reply(d)["suggest"])
        self.assertTrue(pool.serving(c,self.cid))
        self.assertFalse(pool.serving(d,self.cid))
        self.assertIsNone(reply(a)["held"])
        observe(c,[],tags)
        self.assertEqual(reply(a)["held"],self.cid)
        observe(c,[],dict(tags,relief=True))
        self.assertIsNone(reply(a)["held"])
        observe(a,[self.cid])
        self.assertFalse(pool.serving(c,self.cid))
        observe(a,[self.cid],request=dict(msg,ask=False,suggest=seed))
        self.assertTrue(pool.permitted(a,self.cid,1024))
        self.assertFalse(pool.permitted(a,self.cid,1025))
        self.assertIsNone(reply(d)["suggest"])

    def test_helper_timeout_and_late_receipt(self):
        plan=dict(cid=self.cid,bytes=20)
        pool=mail.Neighbors()
        first,other=(1,3),(2,4)
        with patch.object(mail.time,"monotonic") as clock:
            clock.return_value=1
            self.assertTrue(pool.choose(first,plan,{}))
            clock.return_value=151
            self.assertFalse(pool.choose(other,plan,{}))
            clock.return_value=182
            self.assertFalse(pool.choose(first,plan,{}))
            self.assertTrue(pool.choose(other,plan,{}))
            tags={"salt":"2"*32,"tags":[hashlib.sha256(
                ("altnet-replica-v1:"+"2"*32+":"+self.cid).encode()).hexdigest()]}
            msg=dict(held=self.cid,ask=False,suggest=None)
            def confirmed(peer):
                return pool.observe(peer,msg,None,[],tags,dict(extend=True),lambda:True)
            self.assertIsNone(confirmed(first))
            self.assertEqual(confirmed(other),self.cid)
            slots={p[0]:(self.cid,p[1],400,False) for p in (first,other)}
            self.assertFalse(pool.choose(other,plan,slots))
            self.assertIsNone(confirmed(other))

    def test_neighbor_expiry_and_stopped_session(self):
        pool=mail.Neighbors()
        seed=dict(cid=self.cid,bytes=120)
        consent=dict(accept=True,assist=True)
        msg=dict(ask=True,suggest=seed,held=None)
        with patch.object(mail.time,"monotonic") as clock:
            clock.return_value=50
            pool.observe((0,0),msg,seed,[self.cid],None,consent,lambda:False)
            self.assertFalse(list(pool.ready()))
            pool.observe((0,0),msg,seed,[self.cid],None,consent,lambda:True)
            self.assertTrue(pool.permitted((0,0),self.cid,120))
            clock.return_value=200
            self.assertFalse(list(pool.ready()))
            self.assertFalse(pool.permitted((0,0),self.cid,120))

    @unittest.skipUnless(sys.platform=="linux","Linux isolated startup")
    def test_isolated_launch_resolves_sibling_modules(self):
        import subprocess
        import tempfile
        import shutil
        with tempfile.TemporaryDirectory() as temp:
            for parent in (ROOT/"scripts",ROOT/"browser/tor-browser/linux"):
                for src in parent.glob("*.py"):
                    if src.name.startswith(("bridge_","anonymous_")) or src.name in {
                            "site_onion.py","site_mesh.py","contact_sync.py","mailbox_bridge.py","reputation_mailbox.py","replica_car.py"}:
                        shutil.copyfile(src,Path(temp)/src.name)
            subprocess.run([sys.executable,"-IB","-c","import runpy;runpy.run_path('reputation_mailbox.py')"],
                           cwd=temp,check=True,timeout=12)

    def test_repair_recheck_window_respects_consent_and_global_budget(self):
        plan=mail.Distribution()
        with patch.object(mail.time,"monotonic",return_value=1) as now:
            for i in range(10):self.assertEqual(plan.next_poll(i,True,True,None),60)
            now.return_value=110
            for args in ((False,True,None),(True,None,None),(True,True,{"group":1})):
                self.assertEqual(plan.next_poll(0,*args),60)
            self.assertEqual([plan.next_poll(i,True,True,None) for i in range(10)],[20]*6+[60]*4)
            self.assertEqual(plan.next_poll(0,True,True,None),60)
            now.return_value=300
            self.assertEqual(plan.next_poll(1,True,True,None),60)

    def test_repair_uses_grace_one_leader_and_one_lease(self):
        def status(g):
            return {"items":[dict(cid=self.cid,group=g,bytes=596)]}
        def offer(g):
            salt="a"*32
            return dict(salt=salt,tags=[mail.part_tag(salt,self.cid,g)])
        with patch.object(mail.time,"monotonic",return_value=1) as now:
            for missing in range(3):
                now.return_value=1
                lead,other=[g for g in range(3) if g!=missing]
                pool=mail.RepairPool()
                pool.observe((9,9),offer(missing),status(lead))
                pool.observe((8,8),offer(other),status(lead))
                now.return_value=180
                pool.observe((8,8),offer(other),status(lead))
                pool.observe((4,4),None,status(lead))
                pool.observe((5,5),None,status(lead))
                self.assertIsNone(pool.suggest((4,4),status(lead)))
                now.return_value=181
                self.assertIsNone(pool.suggest((4,4),None))
                self.assertIsNone(pool.suggest((7,7),status(lead)))
                self.assertIsNone(pool.suggest((8,1),status(lead)))
                self.assertEqual(pool.suggest((4,4),status(lead)),dict(cid=self.cid,group=missing,bytes=596))
                self.assertIsNone(pool.suggest((5,5),status(lead)))
                pool.observe((4,4),offer(missing),status(lead))
                self.assertIsNone(pool.suggest((5,5),status(lead)))
                pool.observe((4,4),None,None)
                self.assertFalse(pool.items)
                self.assertFalse(pool.contacts)

    def test_larger_group_does_not_duplicate_proposal_and_stale_peer_is_ignored(self):
        for own,other in [(2,0),(0,1)]:
            pool=mail.RepairPool()
            status={"items":[dict(cid=self.cid,group=own,bytes=596)]}
            salt="c"*32
            with patch.object(mail.time,"monotonic",return_value=0) as now:
                pool.observe((1,1),None,status)
                now.return_value=181
                pool.observe((8,8),dict(salt=salt,tags=[mail.part_tag(salt,self.cid,other)]),status)
                self.assertIsNone(pool.suggest((1,1),status))
                pool.observe((1,1),None,status)
                if own==2:self.assertIsNone(pool.suggest((1,1),status))
                else:self.assertEqual(pool.suggest((1,1),status)["group"],2)
                now.return_value=335
                pool.observe((1,1),None,status)
                self.assertIsNone(pool.suggest((1,1),status))

    def test_bound_compact_signature_never_accepts_v5_or_modified_pair(self):
        key=mail.ed25519.Ed25519PrivateKey.generate()
        digest=hashlib.sha256(b"pair").digest()
        sig=mail.b64(key.sign(mail.compact_manifest(self.cid,2,1056,digest)))
        with patch.object(mail.x509,"load_der_x509_certificate") as cert:
            cert.return_value.public_key.return_value=key.public_key()
            message=dict(signature=sig,group=2)
            self.assertEqual(mail.check_manifest(message,b"cert",self.cid,1056,digest,compact=True),2)
            with self.assertRaises(ValueError):mail.check_manifest(message,b"cert",self.cid,1056,digest)
            for bad in (dict(group=1),dict(group=None),dict(signature="!")):
                with self.assertRaises(ValueError):
                    mail.check_manifest({**message,**bad},b"cert",self.cid,1056,digest,compact=True)
            with self.assertRaises(ValueError):
                mail.check_manifest(message,b"cert",self.cid,1056,b"x"*32,compact=True)
        for bad in (True,0,67,69,71,2**30):
            with self.assertRaises(ValueError):mail.check_hint(dict(cid=self.cid,group=1,bytes=bad))

    async def test_no_repair_download_when_consent_quota_or_contact_check_fails(self):
        store=Mock()
        routes={i:Mock(index=i,route={"group":0,"showcase":{"scope":"a"*64}},current=lambda:True) for i in range(2)}
        for r in routes.values():r.fetch_pair=AsyncMock()
        hint=dict(cid=self.cid,group=1,bytes=596)
        with patch.object(mail,"replica_store",return_value=store),patch.object(mail,"repair_status",return_value=None) as consent:
            async def attempt():
                with self.assertRaises(ValueError):
                    await mail.recover(1,routes[0],routes,self.cid,[[0,0],[1,2]],hint)
            await attempt()
            consent.return_value={"automatic":True}
            store.accepts.return_value=False
            await attempt()
            store.accepts.return_value=True
            await attempt()
            for r in routes.values():r.fetch_pair.assert_not_awaited()

    async def test_enough_pairs_do_not_consume_a_third_transfer(self):
        store=Mock()
        store.read.side_effect=FileNotFoundError()
        routes={i:Mock(index=i,route={"showcase":{"scope":"a"*64}},current=lambda:True) for i in range(3)}
        for i,r in routes.items():
            r.fetch_pair=AsyncMock(return_value=(b"h",{2*i:b"x",2*i+1:b"y"}))
        with patch.object(mail,"replica_store",return_value=store),patch.object(mail,"emit"), \
                patch.object(mail,"restore",return_value=b"car"):
            await mail.recover(1,routes[0],routes,self.cid,[[0,0],[1,1],[2,2]])
            routes[2].fetch_pair.assert_not_awaited()

    def test_stripes_hidden_from_old_peers_and_assignments_are_distinct(self):
        store=Mock()
        status={"quota":512,"items":[{"cid":self.cid,"group":1}]}
        store.tor_status.return_value=status
        with patch.object(mail,"replica_store",return_value=store):
            self.assertIsNone(mail.replica_tags({"scope":"a"*64}))
            offer=mail.replica_tags({"scope":"a"*64},True)
        self.assertFalse(mail.matches_copy(offer,self.cid))
        planner=mail.Distribution()
        with patch.object(mail.time,"monotonic",return_value=1) as now:
            planner.assign(2,1,self.cid,offer)
            self.assertIsNone(planner.assign(2,2,self.cid))
            self.assertEqual(planner.assign(0,0,self.cid),0)
            self.assertEqual(planner.assign(3,3,self.cid),2)
            self.assertIsNone(planner.assign(4,4,self.cid))
            now.return_value=120
            planner.assign(2,1,self.cid,offer)
            now.return_value=185
            self.assertEqual(planner.assign(4,4,self.cid),0)
            self.assertEqual(planner.assign(5,5,self.cid),2)

    def test_assignment_signature_binds_cid_group_size_content_and_pair(self):
        key=mail.ed25519.Ed25519PrivateKey.generate()
        digest=hashlib.sha256(b"public CAR").digest()
        sig=mail.b64(key.sign(mail.manifest(self.cid,0,10,digest)))
        with patch.object(mail.x509,"load_der_x509_certificate") as cert:
            cert.return_value.public_key.return_value=key.public_key()
            def check(group=0,cid=self.cid,size=10,value=digest):
                return mail.check_manifest(dict(signature=sig,group=group),b"cert",cid,size,value)
            self.assertEqual(check(),0)
            for args in (dict(group=True),dict(group=1),dict(group=3),dict(size=11),dict(value=b"x"*32),
                         dict(cid=self.cid[:-2]+"aa")):
                with self.assertRaises(ValueError):check(**args)
            cert.return_value.public_key.return_value=mail.ed25519.Ed25519PrivateKey.generate().public_key()
            with self.assertRaises(ValueError):check()

    async def test_one_missing_pair_still_renders_and_duplicate_never_counts(self):
        store=Mock()
        store.read.side_effect=FileNotFoundError()
        routes={i:Mock(index=i,route={"showcase":{"scope":"a"*64}},current=lambda:True) for i in range(3)}
        for i,r in routes.items():
            r.fetch_pair=AsyncMock(return_value=(b"h",{2*i:b"x",2*i+1:b"y"}))
        routes[0].fetch_pair.side_effect=ValueError()
        with patch.object(mail,"replica_store",return_value=store), patch.object(mail,"emit") as emit, \
                patch.object(mail,"restore",return_value=b"car") as decode:
            for loc in ([[0,0]],[[1,1],[2,1]],[[0,0],[1,1]]):
                with self.assertRaises(ValueError):await mail.recover(1,routes[0],routes,self.cid,loc)
            emit.assert_not_called()
            await mail.recover(1,routes[0],routes,self.cid,[[0,0],[1,1],[2,2]])
            self.assertEqual(set(decode.call_args.args[1]),{2,3,4,5})
            self.assertEqual(emit.call_args.kwargs["chunk"],mail.b64(b"car"))

    async def test_local_pair_skips_its_remote_duplicate_and_delays_backup(self):
        store=Mock()
        routes={i:Mock(index=i,route={"showcase":{"scope":"a"*64}},current=lambda:True) for i in range(3)}
        for i,r in routes.items():
            r.fetch_pair=AsyncMock(return_value=(b"h",{2*i:b"x",2*i+1:b"y"}))
        with patch.object(mail,"replica_store",return_value=store),patch.object(mail,"emit"), \
                patch.object(mail,"unpack_pair",return_value=(b"h",{0:b"x",1:b"y"})), \
                patch.object(mail,"restore",return_value=b"car"):
            await mail.recover(1,routes[0],routes,self.cid,[[0,0],[1,1],[2,2]])
            routes[0].fetch_pair.assert_not_awaited()
            routes[1].fetch_pair.assert_awaited_once()
            routes[2].fetch_pair.assert_not_awaited()

    async def test_repair_hint_only_in_volunteer_reply_and_v5_stays_compatible(self):
        local=dict(items=[],token="signed")
        writer=Mock(drain=AsyncMock())
        distribution=Mock()
        distribution.pool.suggest.return_value=dict(cid=self.cid,group=1,bytes=596)
        async def send(healing):
            await mail.serve_showcase(None,writer,local,lambda:True,asyncio.Semaphore(2),
                                      True,distribution,(0,0),True,"key",healing)
        with patch.object(mail,"_read",AsyncMock(return_value={"card":None})) as request, \
                patch.object(mail,"publication_offer",return_value=None), \
                patch.object(mail,"repair_status",return_value={"repair":True}), \
                patch.object(mail,"_write",AsyncMock()) as reply:
            for healing in [False,True]:
                await send(healing)
                self.assertEqual(set(reply.await_args.args[1]),{"size","copies","seed"})
            distribution.pool.suggest.assert_not_called()
            request.return_value={"card":hashlib.sha256(b"signed").hexdigest(),"volunteer":True}
            with self.assertRaises(ValueError):await send(False)
            await send(True)
            self.assertEqual(reply.await_args.args[1]["repair"],distribution.pool.suggest.return_value)
            self.assertEqual(reply.await_args.args[1]["size"],0)

    async def test_v4_sees_no_stripe_plan_and_cannot_request_an_assignment(self):
        plan=dict(cid=self.cid,bytes=1056,striped=True)
        local=dict(items=[self.cid],token="signed")
        writer=Mock(drain=AsyncMock())
        with patch.object(mail,"_read",AsyncMock(return_value={"card":None})) as request, \
                patch.object(mail,"publication_offer",return_value=plan), \
                patch.object(mail,"_write",AsyncMock()) as reply:
            await mail.serve_showcase(None,writer,local,lambda:True,asyncio.Semaphore(2),
                                      True,mail.Distribution(),(0,0),True)
            self.assertIsNone(reply.await_args.args[1]["seed"])
            for query in ({"stripe":self.cid},{"part":self.cid,"group":0}):
                request.return_value=query
                with self.assertRaises(ValueError):
                    await mail.serve_showcase(None,writer,local,lambda:True,asyncio.Semaphore(2),
                                              True,mail.Distribution(),(0,0),True)

    async def test_conflicting_archives_never_merge_and_revoked_local_pair_stops_delivery(self):
        store=Mock()
        store.read.side_effect=FileNotFoundError()
        routes={i:Mock(index=i,route={"showcase":{"scope":"a"*64}},current=lambda:True) for i in range(2)}
        for i,r in routes.items():
            r.fetch_pair=AsyncMock(return_value=(bytes([i]),{2*i:b"x",2*i+1:b"y"}))
        with patch.object(mail,"replica_store",return_value=store), patch.object(mail,"emit") as emit, \
                patch.object(mail,"restore",return_value=b"car") as decode, \
                patch.object(mail,"unpack_pair",return_value=(bytes([1]),{0:b"x",1:b"y"})):
            with self.assertRaises(ValueError):
                await mail.recover(1,routes[0],routes,self.cid,[[0,0],[1,1]])
            decode.assert_not_called()
            store.read.side_effect=None
            store.available.side_effect=[True,False]
            with self.assertRaises(ValueError):
                await mail.recover(1,routes[1],routes,self.cid,[[1,1]])
            decode.assert_called_once()
            emit.assert_not_called()

    @unittest.skipUnless(sys.platform=="linux","Unix socket")
    async def test_only_valid_transient_socks_replies_allow_retry(self):
        proxy = Path("/run/tor/socks")
        for code in (1, 2, 3, 4, 5, 6, 7, 8):
            reader = asyncio.StreamReader()
            reader.feed_data(b'\x05\x02\x01\x00' + bytes([5, code, 0, 1]))
            reader.feed_eof()
            writer = Mock(drain=AsyncMock(), wait_closed=AsyncMock())
            with patch.object(transport, 'allowed_proxies', return_value=(proxy,)), \
                    patch.object(transport, 'onion_address', return_value='fixture.onion'), \
                    patch.object(asyncio, 'open_unix_connection', AsyncMock(return_value=(reader, writer))), \
                    self.assertRaises(ValueError) as failure:
                await transport.tor_socket(proxy, 'fixture.onion')
            writer.close.assert_called_once()
            self.assertEqual(mail.retryable_read(failure.exception, {"cid": self.cid}), code in (3, 4, 5, 6))

    def test_only_transient_site_read_failures_allow_retry(self):
        for error in (transport.RouteUnavailable(), ConnectionResetError(), asyncio.TimeoutError(),
                      asyncio.IncompleteReadError(b"", 4)):
            self.assertTrue(mail.retryable_read(error, {"attachment":{"part":0}}))
            self.assertTrue(mail.retryable_read(error, {"attachment":{"mode":"forward","part":3}}))
            for q in ({"mode":"index"},{"mode":"share","part":1},{"mode":"probe"}):
                self.assertFalse(mail.retryable_read(error, {"attachment":q}))
            self.assertTrue(mail.retryable_read(error, {"cid": self.cid, "replica": True}))
            self.assertTrue(mail.retryable_read(error, {"cid": self.cid}))
            for key in ("parts", "mirror"):
                self.assertFalse(mail.retryable_read(error, {"cid": self.cid, key: 1}))
        for error in (ValueError(), RuntimeError(), mail.ssl.SSLError(), PermissionError()):
            self.assertFalse(mail.retryable_read(error, {"cid": self.cid}))

    async def test_close_during_auth_cleanup_does_not_enter_backoff(self):
        catalog = mail.Showcase(None, None, {"index": 2}, None, None, Mock(side_effect=[True, False]))
        catalog.request = Mock(side_effect=RuntimeError("controller closed"))
        with patch.object(mail.asyncio, "sleep", AsyncMock()) as sleep:
            await catalog.poll(None, asyncio.Semaphore(1))
            sleep.assert_not_awaited()

    async def test_no_card_or_cid_for_a_ratings_only_pair(self):
        writer = Mock()
        tls = writer.get_extra_info.return_value
        cert = b'x'*256
        tls.version.return_value = 'TLSv1.3'
        tls.getpeercert.return_value = cert
        tls.selected_alpn_protocol.return_value = mail.SHOWCASE
        with self.assertRaises(ValueError):
            transport._pin(writer, cert, duplex=True, series=True)
        with self.assertRaises(ValueError):
            transport._pin(writer, b'y'*256, showcase=True)
        self.assertEqual(transport._pin(writer, cert, showcase=True), mail.SHOWCASE)
        tls.selected_alpn_protocol.return_value = mail.REPLICAS
        with self.assertRaises(ValueError):
            transport._pin(writer, cert, duplex=True, series=True)
        self.assertEqual(transport._pin(writer, cert, showcase=True), mail.REPLICAS)
        tls.selected_alpn_protocol.return_value = mail.DISTRIBUTION
        with self.assertRaises(ValueError):
            transport._pin(writer,cert,series=True,duplex=True)
        self.assertEqual(transport._pin(writer,cert,showcase=True),mail.DISTRIBUTION)
        tls.selected_alpn_protocol.return_value=mail.NEIGHBORS
        with self.assertRaises(ValueError):transport._pin(writer,cert,series=True,duplex=True)
        self.assertEqual(transport._pin(writer,cert,showcase=True),mail.NEIGHBORS)
        tls.selected_alpn_protocol.return_value=mail.FOLLOW
        with self.assertRaises(ValueError):transport._pin(writer,cert,series=True,duplex=True)
        self.assertEqual(transport._pin(writer,cert,showcase=True),mail.FOLLOW)

    def test_expired_slot_goes_to_another_owner_but_not_to_a_second_device(self):
        planner=mail.Distribution()
        salt="d"*32
        offer={"salt":salt,"tags":[hashlib.sha256(
            ("altnet-replica-v1:"+salt+":"+self.cid).encode()).hexdigest()]}
        with patch.object(mail.time,"monotonic",return_value=0) as now:
            self.assertTrue(planner.reserve(0,0,self.cid))
            self.assertFalse(planner.reserve(0,1,self.cid))
            self.assertTrue(planner.reserve(1,2,self.cid))
            self.assertFalse(planner.reserve(2,3,self.cid))
            now.return_value=120
            planner.observe(0,0,self.cid,offer)
            planner.observe(1,2,self.cid,None)
            now.return_value=181
            self.assertFalse(planner.reserve(0,1,self.cid))
            self.assertTrue(planner.reserve(2,3,self.cid))
            self.assertEqual(set(planner.slots),{0,2})
            self.assertFalse(planner.reserve(3,4,self.cid))
            self.assertTrue(planner.reserve(3,4,"other"))

    def test_only_one_standby_device_can_repair_a_full_plan(self):
        planner=mail.Distribution()
        with patch.object(mail.time,"monotonic",return_value=0) as now:
            self.assertFalse(planner.standby(3,3,self.cid))
            for i in [1,2]:self.assertTrue(planner.reserve(i,i,self.cid))
            self.assertFalse(planner.standby(1,9,self.cid))
            self.assertTrue(planner.standby(3,3,self.cid))
            self.assertFalse(planner.standby(3,4,self.cid))
            self.assertFalse(planner.standby(4,4,self.cid))
            now.return_value=60
            self.assertTrue(planner.standby(3,3,self.cid))
            now.return_value=180
            self.assertTrue(planner.reserve(3,3,self.cid))
            self.assertFalse(planner.standby(3,3,self.cid))
            self.assertFalse(planner.standby(4,4,"changed"))
            self.assertIsNone(planner.spare)

    async def test_v2_and_manual_publishers_do_not_assign_sites(self):
        writer=Mock(drain=AsyncMock())
        local={"items":[self.cid],"token":"signed"}
        with patch.object(mail,"_read",AsyncMock(return_value={"mirror":self.cid})), \
                patch.object(mail,"_write",AsyncMock()) as write:
            with self.assertRaises(ValueError):
                await mail.serve_showcase(None,writer,local,lambda:True,asyncio.Semaphore(2),True)
            write.assert_not_awaited()
        self.assertIsNone(mail.publication_offer(local))

    async def test_third_volunteer_can_take_an_expired_slot_without_replacing_live_copy(self):
        from tempfile import TemporaryDirectory
        planner = mail.Distribution()
        slots = asyncio.Semaphore(2)
        local = {"items":[self.cid],"token":"signed","scope":"8"*64}
        with TemporaryDirectory() as tmp, patch.object(mail.Path,"home",return_value=Path(tmp)), \
                patch.object(mail.sys,"platform","linux"), \
                patch.object(mail,"_read",AsyncMock(return_value={"mirror":self.cid})), \
                patch.object(mail,"_write",AsyncMock()) as header, \
                patch.object(mail,"publication_offer",return_value={"cid":self.cid,"bytes":5}) as plan, \
                patch.object(mail,"time") as timer:
            clock=timer.monotonic
            clock.return_value=0
            root=Path(tmp)/".local/share/altnet/published-car"
            root.mkdir(parents=True)
            (root/"current").write_text(self.cid+" tor")
            (root/(self.cid+".car")).write_bytes(b"hello")
            async def request(owner,device):
                writer=Mock(drain=AsyncMock())
                delivered=await mail.serve_showcase(None,writer,local,lambda:True,slots,True,planner,(owner,device))
                content=b"".join(c.args[0] for c in writer.write.call_args_list)
                self.assertEqual(delivered,(self.cid,None) if content else None)
                self.assertEqual(header.await_args.args[1],{"size":len(content)})
                return content
            self.assertEqual(await request(0,0),b"hello")
            self.assertEqual(await request(0,1),b"")
            clock.return_value=60
            self.assertEqual(await request(1,2),b"hello")
            self.assertEqual(await request(2,3),b"")
            clock.return_value=181
            self.assertEqual(await request(2,3),b"hello")
            self.assertEqual(await request(0,0),b"")
            clock.return_value=450
            plan.return_value=None
            self.assertEqual(await request(0,0),b"")

    def test_explicit_relief_only_in_v7_no_disk_metrics(self):
        store=Mock()
        store.tor_status.return_value={"quota":131072,"used":123456,"free":654321,"relief":True,
                                       "items":[{"cid":self.cid}]}
        with patch.object(mail,"replica_store",return_value=store):
            legacy=mail.replica_tags({"scope":"a"*64},True)
            current=mail.replica_tags({"scope":"a"*64},True,True)
        self.assertEqual(set(legacy),{"salt","tags"})
        self.assertTrue(mail.matches_copy(current,self.cid))
        self.assertEqual(set(current),{"salt","tags","relief"})
        with self.assertRaises(ValueError):mail.check_tags(current)
        mail.check_tags(current,True)
        for value in (0,1,False,"true",None):
            with self.assertRaises(ValueError):mail.check_tags(dict(current,relief=value),True)
        with self.assertRaises(ValueError):mail.check_tags(dict(current,free=654321),True)

    def test_relief_schedules_only_one_extra_and_never_uses_same_owner(self):
        salt="d"*32
        tag=hashlib.sha256(("altnet-replica-v1:"+salt+":"+self.cid).encode()).hexdigest()
        hot=dict(salt=salt,tags=[tag],relief=True)
        p=mail.Distribution()
        for owner in (1,2):p.observe(owner,0,self.cid,hot)
        self.assertFalse(p.reserve(1,1,self.cid))
        self.assertTrue(p.reserve(3,0,self.cid))
        self.assertFalse(p.reserve(4,0,self.cid))
        self.assertEqual(set(p.slots),{1,2,3})
        self.assertEqual([p.assign(i,0,self.cid) for i in range(3)],[0,1,2])
        hot["tags"]=[mail.part_tag(salt,self.cid,1)]
        p.assign(1,0,self.cid,hot)
        self.assertIsNone(p.assign(1,1,self.cid))
        self.assertEqual(p.assign(3,0,self.cid),1)
        self.assertIsNone(p.assign(4,0,self.cid))
        self.assertEqual(len(p.parts),4)
        self.assertTrue(p.parts[1][-1])

    def test_replica_offer_is_bounded_and_rotates_per_response(self):
        state = Mock()
        local = {"scope": "c"*64}
        status = {"quota": 1024, "items": [{"cid": self.cid}]}
        state.tor_status.return_value = status
        with patch.dict(sys.modules, network_store=state), patch.object(mail.sys, "platform", "linux"):
            self.assertIsNone(mail.replica_tags({}))
            first, second = mail.replica_tags(local), mail.replica_tags(local)
            self.assertNotEqual(first["salt"], second["salt"])
            self.assertNotEqual(first["tags"], second["tags"])
            self.assertNotIn(self.cid,json.dumps(first))
            self.assertEqual(first["tags"],[hashlib.sha256(
                ("altnet-replica-v1:"+first["salt"]+":"+self.cid).encode()).hexdigest()])
            mail.check_tags(first)
            for bad in (dict(first,scope=local["scope"]), dict(first,salt=""), dict(first,tags=[]),
                        dict(first,tags=[self.cid]), dict(first,tags=first["tags"]*2),
                        dict(first,tags=[f"{i:064x}" for i in range(257)])):
                with self.assertRaises(ValueError):mail.check_tags(bad)
            status["quota"]=0
            self.assertIsNone(mail.replica_tags(local))

    async def test_only_v2_can_get_a_copy_and_revocation_stops_stream(self):
        local = {"scope": "b"*64,"items": []}
        state = Mock()
        state.read.return_value = b"x"*(mail.SITE_CHUNK+1)
        writer = Mock(drain=AsyncMock())
        state.available.side_effect=[True,True,False]
        with patch.dict(sys.modules, network_store=state), patch.object(mail.sys,"platform","linux"), \
                patch.object(mail, "_read", AsyncMock(return_value={"replica":self.cid})), \
                patch.object(mail, "_write", AsyncMock()) as write:
            sends=asyncio.Semaphore(1)
            with self.assertRaises(ValueError):
                await mail.serve_showcase(None, writer, local, lambda:True, sends)
            state.read.assert_not_called()
            with self.assertRaises(ValueError):
                await mail.serve_showcase(None, writer, local, lambda:True, sends, True)
            write.assert_awaited_once_with(writer,{"size":mail.SITE_CHUNK+1})
            writer.write.assert_called_once_with(b"x"*mail.SITE_CHUNK)
            self.assertFalse(sends.locked())

    async def test_never_expose_paused_unlisted_or_inactive_site(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as home, patch.object(mail.Path, 'home', return_value=Path(home)), \
                patch.object(mail.sys, 'platform', 'linux'):
            root = Path(home)/'.local/share/altnet/published-car'
            root.mkdir(parents=True)
            for mode in ('tor', 'both'):
                (root/'current').write_text(self.cid+' '+mode)
                self.assertEqual(mail.active_publication(self.cid, [self.cid]), root/(self.cid+'.car'))
                with self.assertRaises(ValueError):
                    mail.active_publication(self.cid, [])
                with self.assertRaises(ValueError):
                    mail.active_publication('../current', ['../current'])
            (root/'paused').touch()
            with self.assertRaises(ValueError):
                mail.active_publication(self.cid, [self.cid])
            (root/'paused').unlink()
            for active in (self.cid+' fast', 'other tor', ''):
                (root/'current').write_text(active)
                with self.assertRaises(ValueError):
                    mail.active_publication(self.cid, [self.cid])

    async def test_known_card_has_no_body_and_revocation_stops_request(self):
        token = 'signed'
        local = {'token':token, 'items':[self.cid]}
        writer = Mock(drain=AsyncMock())
        with patch.object(mail, '_read', AsyncMock(return_value={'card':hashlib.sha256(token.encode()).hexdigest()})), \
                patch.object(mail, '_write', AsyncMock()) as header:
            await mail.serve_showcase(None, writer, local, lambda:True, None)
            header.assert_awaited_once_with(writer, {'size':0})
            writer.write.assert_not_called()
            with self.assertRaises(ValueError):
                await mail.serve_showcase(None, writer, local, lambda:False, None)
            self.assertEqual(header.await_count, 1)


class WarmQueue(unittest.TestCase):
    def test_only_one_job_for_live_route_and_no_address_change(self):
        queue=asyncio.Queue(maxsize=1)
        active=True
        lanes={3:(queue,lambda:active)}
        token='alt://reputation-graph/v2/dGVzdA'
        job=dict(token=token,hash=transport._token(token))
        cmd=dict(enqueue=job,index=3)
        for invalid in [dict(cmd,index=True),dict(cmd,index=4),dict(cmd,host='new'),
                        dict(cmd,enqueue=dict(job,hash='0'*64)),dict(cmd,enqueue=dict(job,cert='new'))]:
            with self.assertRaises(ValueError):
                mail.enqueue_rating(invalid,lanes)
        self.assertTrue(queue.empty())
        mail.enqueue_rating(cmd,lanes)
        with self.assertRaises(ValueError):
            mail.enqueue_rating(cmd,lanes)
        self.assertEqual(queue.get_nowait(),[job])
        active=False
        with self.assertRaises(ValueError):
            mail.enqueue_rating(cmd,lanes)
        self.assertTrue(queue.empty())


class BootstrapRetry(unittest.IsolatedAsyncioTestCase):
    async def run_bridge(self, answers, elapsed=0, revoke=False, stalls=True):
        events=[]
        now=[0.]
        permission=[True]
        bridge=Mock()
        bridge.bootstrap_stalled.return_value=stalls
        def check(stream):
            now[0]+=elapsed
            return answers.pop(0)
        bridge.confirmed.side_effect=check
        def close():
            events.append('closed')
            if revoke:
                permission[0]=False
        async def open_tor(stack,mode,online,lease):
            self.assertTrue(online())
            self.assertIs(bridge,lease)
            self.assertTrue(not events or events[-1]=='closed')
            events.append(mode)
            stack.callback(close)
            tor=Mock()
            tor.controller.side_effect=lambda:nullcontext((None,Mock()))
            return tor
        with patch.object(mail,'started',open_tor), \
                patch.object(mail,'time',Mock(monotonic=lambda:now[0])), \
                patch.object(mail,'asyncio',Mock(sleep=AsyncMock())):
            with ExitStack() as stack:
                tor,kind=await mail.start_network(stack,lambda:permission[0],bridge)
                self.assertEqual(tor is not None,kind is not None)
                if tor is not None:
                    self.assertEqual(events[-1],'bridge')
        return events,kind

    async def test_close_before_restart_and_verify_again(self):
        self.assertEqual(await self.run_bridge([None,'obfs4'],45),
                         (['bridge','closed']*2,'obfs4'))

    async def test_one_restart_only_with_shared_deadline(self):
        self.assertEqual(await self.run_bridge([None]*3,50),(['bridge','closed']*2,None))

    async def test_second_stall_releases_bridge_after_ninety_seconds(self):
        # После двух остановок снова запрашиваем разрешение у диспетчера.
        answers=[None,None,'obfs4']
        self.assertEqual(await self.run_bridge(answers,45),(['bridge','closed']*2,None))
        self.assertEqual(answers,['obfs4'])

    async def test_second_attempt_has_a_minimum_budget_and_can_progress(self):
        self.assertEqual(await self.run_bridge([None,None,'obfs4'],25),(['bridge','closed']*2,'obfs4'))
        self.assertEqual(await self.run_bridge([None,None,'snowflake'],45,stalls=False),
                         (['bridge','closed'],'snowflake'))

    async def test_revocation_during_shutdown_prevents_retry(self):
        self.assertEqual(await self.run_bridge([None],45,revoke=True),(['bridge','closed'],None))

    async def test_slow_progress_and_late_stall_keep_first_process(self):
        self.assertEqual(await self.run_bridge([None,'snowflake'],50,stalls=False),
                         (['bridge','closed'],'snowflake'))
        self.assertEqual(await self.run_bridge([None,'obfs4'],91),(['bridge','closed'],'obfs4'))


class TemporaryPair(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.offer = 'alt-anon-mailbox-intro-v2.one'
        self.other = 'alt-anon-mailbox-intro-v2.two'
        self.route = dict(index=2, meet=dict(listen=True, offer=self.offer))
        self.writer = Mock()
        self.writer.wait_closed = AsyncMock()
        self.writer.drain = AsyncMock()
        self.peer = mail.meeting_certificate(mail.b64(b'x'*32), 'server')
        tls = self.writer.get_extra_info.return_value
        tls.getpeercert.return_value = self.peer
        tls.version.return_value = 'TLSv1.3'
        tls.selected_alpn_protocol.return_value = mail.PROTOCOL
        self.finish = Mock()
        self.confirm = AsyncMock(return_value='linked')

    async def exchange(self, *frames, current=lambda: True):
        reader = asyncio.StreamReader()
        sink = Mock()
        sink.write.side_effect = reader.feed_data
        sink.drain = AsyncMock()
        for frame in frames:
            await mail._write(sink, frame)
        reader.feed_eof()
        await mail.exchange_intro(reader, self.writer, self.route, self.peer, current, self.confirm, self.finish)

    async def own(self, body, header=None, ack=None):
        reader = asyncio.StreamReader()
        sink = Mock()
        sink.write.side_effect = reader.feed_data
        sink.drain = AsyncMock()
        await mail._write(sink, header or dict(deviceSync=1,bytes=len(body),received=None))
        reader.feed_data(body)
        if ack:
            await mail._write(sink, dict(deviceSync=1,bytes=0,received=ack))
        reader.feed_eof()
        await mail.device_exchange(reader, self.writer, self.route, self.peer, lambda:True, self.confirm, self.finish)

    async def test_own_ack_after_commit(self):
        body = b'alt-device-sync-v2.' + b'a'*120000
        self.confirm.return_value = dict(packet=None,restart=True)
        await self.own(body)
        self.confirm.assert_awaited_once()
        self.assertEqual(self.confirm.await_args.kwargs['token'],body.decode('ascii'))
        self.finish.assert_called_once()
        out = asyncio.StreamReader()
        out.feed_data(self.writer.write.call_args.args[0])
        self.assertEqual(await mail._read(out),dict(deviceSync=1,bytes=0,received=hashlib.sha256(body).hexdigest()))
        self.writer.close.assert_called_once()

    async def test_own_no_ack_on_lock_or_disk_failure(self):
        self.confirm.return_value = False
        await self.own(b'alt-device-sync-v2.x')
        self.writer.write.assert_not_called()
        self.writer.close.assert_called_once()

    async def test_own_strict_frames(self):
        for extra in [dict(deviceSync=True),dict(bytes=True),dict(bytes=-1),dict(bytes=mail.DEVICE_LIMIT+1),
                      dict(received='unexpected'),dict(token='unexpected')]:
            with self.assertRaises(ValueError):
                await self.own(b'', {**dict(deviceSync=1,bytes=0,received=None),**extra})
        with self.assertRaises(ValueError):
            await self.own(b'alt-anon-mailbox-intro-v2.x')
        self.confirm.assert_not_awaited()
        self.writer.write.assert_not_called()

    async def test_own_mismatched_receipt_is_not_forwarded(self):
        self.confirm.return_value = dict(packet='alt-device-sync-v2.outgoing')
        with self.assertRaises(ValueError):
            await self.own(b'',ack='0'*64)
        self.confirm.assert_awaited_once()

    async def test_cancel_during_bootstrap(self):
        active = True
        def not_ready():
            nonlocal active
            active = False
            return False
        with patch.object(mail, 'PrivateTorSession') as tor:
            tor.return_value.ready.side_effect = not_ready
            with ExitStack() as stack:
                self.assertIsNone(await mail.started(stack, 'offline', lambda: active))
            tor.return_value.terminate.assert_called_once()

    async def test_two_receipts_read_from_parent_after_bridge_confirmation(self):
        # Сокет управления Tor закрывается после проверки моста. Обе
        # квитанции должны прийти через исходный канал нативного клиента.
        route = dict(index=0,host='fixture',cert='',auth='',local={'auth':'','host':'fixture','key':''},
                     expires=int(mail.time.time())+60,
                     jobs=[dict(hash=value,token=value) for value in ('first','second')])
        parent = asyncio.StreamReader()
        parent.feed_data(json.dumps([route]).encode()+b'\n')
        sent = []
        pipe = Mock()
        async def open_parent(factory, stream):
            return pipe,None
        async def start(stack, mode, current, bridge=None):
            # Пускаем обработчик команд в ожидание первой квитанции.
            await asyncio.sleep(0)
            session = Mock()
            session.ready.return_value = True
            session.controller.return_value = nullcontext((None,object()))
            return session
        def emit(**event):
            if event['type']=='saved':
                sent.append(event['hash'])
                parent.feed_data(json.dumps(dict(seq=event['seq'],ok=True)).encode()+b'\n')
                if len(sent)==2:
                    parent.feed_eof()
        async def acknowledge(tor,host,ctx,peer,token,**kwargs):
            return token
        with ExitStack() as stack:
            def replace(name,value):
                stack.enter_context(patch.object(mail,name,value))
            stack.enter_context(patch.object(asyncio.get_running_loop(),'connect_read_pipe',open_parent))
            stack.enter_context(patch.object(asyncio,'StreamReader',return_value=parent))
            replace('direct_allowed',lambda:False)
            lease = Mock()
            lease.current.return_value=True
            lease.confirmed.return_value='obfs4'
            replace('BridgeLease',lambda:lease)
            replace('started',start)
            replace('emit',emit)
            replace('PersonalOnion',Mock())
            auth=Mock()
            auth.lease.return_value=nullcontext()
            replace('TorClientAuthLeases',lambda tor:auth)
            replace('serve_onion_listener',AsyncMock(return_value=Mock()))
            replace('contexts',lambda *args,ratings=False:(None,None))
            replace('circuit',AsyncMock(return_value=True))
            replace('_token',lambda value:value)
            replace('send_one',acknowledge)
            await asyncio.wait_for(mail.serve(),3)
        self.assertEqual(sent,['first','second'])
        lease.confirmed.assert_called_once()
        lease.close.assert_called_once()
        pipe.close.assert_called_once()

    def test_delivery_timing_accumulates_failed_attempts_without_backoff(self):
        signal=transport.RouteSignal(None,lambda:True,repeat=True)
        signal.refreshed=signal.used=True
        signal.followup.refreshed=signal.followup.used=signal.followup.won=True
        timer=mail.DeliveryTiming()
        with patch.object(mail,'time') as clock:
            clock.monotonic.side_effect=[0,60,62,70,72,76]
            timer.progress('route')
            timer.finish(transport.RouteSignal(None,lambda:True))
            for stage in ('route','secure','receipt'):
                timer.progress(stage)
            timer.finish(signal)
        self.assertEqual(timer.snapshot(),dict(attempts=2,routeMs=68000,secureMs=2000,receiptMs=4000,
                         refreshes=2,spares=2,renewals=1,renewalWins=1))

    async def test_refresh_while_both_socks_wait_never_opens_three_streams(self):
        pub=b'a'*32
        checksum=hashlib.sha3_256(b'.onion checksum'+pub+b'\x03').digest()[:2]
        host=base64.b32encode(pub+checksum+b'\x03').lower().decode()+'.onion'
        tor=Mock()
        tor.controller.side_effect=lambda:nullcontext((None,Mock()))
        lookup=mail.RecipientLookup()
        lookup.STALL_SECONDS=lookup.EVENT_SECONDS=.005
        lookup.EARLY_RETRY_SECONDS=.05
        slots=asyncio.Semaphore(1)
        events=[]
        async def open_socket(*args):
            number=1+sum(e>0 for e in events)
            events.append(number)
            try:
                if number==3:return self.writer
                await asyncio.Future()
            finally:
                events.append(-number)
        with patch.object(mail,'command') as fetch, patch.object(transport,'tor_socket',open_socket):
            async with lookup.pending(tor,host,lambda:True,slots,repeat=True) as signal:
                result=await asyncio.wait_for(mail.recipient_socket(tor,host,lambda:True,signal),2)
                self.assertIs(result,self.writer)
                self.assertEqual(events,[1,2,-2,3,-3,-1])
                self.assertTrue(signal.used and signal.followup.used and signal.followup.won)
                self.assertFalse(signal.won)
                self.assertEqual(fetch.call_count,2)
                self.assertFalse(slots.locked())
            async with lookup.pending(tor,host,lambda:True,slots,repeat=True) as later:
                self.assertIsNone(later.followup)
                await asyncio.sleep(.02)
                self.assertEqual(fetch.call_count,2)

    async def test_late_success_during_rotation_keeps_socket_and_no_third_dial(self):
        slots=asyncio.Semaphore(1)
        signal=transport.RouteSignal(slots,lambda:True,repeat=True)
        signal.refreshed=signal.followup.refreshed=True
        signal.ready.set()
        attempts=[]
        async def open_socket(*args):
            attempts.append(1)
            if len(attempts)==1:await asyncio.Future()
            signal.followup.ready.set()
            try:await asyncio.Future()
            except asyncio.CancelledError:return self.writer
        with patch.object(transport,'tor_socket',open_socket):
            self.assertIs(await asyncio.wait_for(mail.recipient_socket(None,'target',lambda:True,signal),1),self.writer)
        self.assertEqual(len(attempts),2)
        self.assertFalse(slots.locked() or signal.followup.used)
        self.assertTrue(signal.won)
        self.writer.close.assert_not_called()

    async def test_no_renewal_after_revocation_while_previous_spare_closes(self):
        slots=asyncio.Semaphore(1)
        active=True
        signal=transport.RouteSignal(slots,lambda:active,repeat=True)
        signal.refreshed=signal.followup.refreshed=True
        signal.ready.set()
        attempts=[]
        async def open_socket(*args):
            nonlocal active
            attempts.append(1)
            if len(attempts)==1:await asyncio.Future()
            signal.followup.ready.set()
            try:await asyncio.Future()
            finally:active=False
        with patch.object(transport,'tor_socket',open_socket),self.assertRaises(ValueError):
            await asyncio.wait_for(mail.recipient_socket(None,'target',lambda:active,signal),1)
        self.assertEqual(len(attempts),2)
        self.assertFalse(slots.locked() or signal.followup.used)

    async def test_timeout_of_primary_leaves_spare_alive_during_next_lookup(self):
        slots=asyncio.Semaphore(1)
        signal=transport.RouteSignal(slots,lambda:True,repeat=True)
        signal.refreshed=signal.followup.refreshed=True
        signal.ready.set()
        second=asyncio.Event()
        release=asyncio.Event()
        events=[]
        async def open_socket(*args):
            number=len(events)+1
            events.append(number)
            if number==1:
                await second.wait()
                raise asyncio.TimeoutError()
            if number==2:
                second.set()
                await release.wait()
                return self.writer
            release.set()
            await asyncio.Future()
        with patch.object(transport,'tor_socket',open_socket):
            task=asyncio.create_task(mail.recipient_socket(None,'target',lambda:True,signal))
            await asyncio.wait_for(second.wait(),1)
            for _ in range(10):
                if not slots.locked():break
                await asyncio.sleep(.01)
            self.assertFalse(slots.locked())
            signal.followup.ready.set()
            self.assertIs(await asyncio.wait_for(task,1),self.writer)
        self.assertEqual(events,[1,2,3])
        self.assertTrue(signal.won and signal.followup.used)
        self.assertFalse(signal.followup.won or slots.locked())

    async def test_cancel_during_second_lookup_releases_slot_and_both_pending_requests(self):
        slots=asyncio.Semaphore(1)
        signal=transport.RouteSignal(slots,lambda:True,repeat=True)
        signal.refreshed=signal.followup.refreshed=True
        signal.ready.set()
        opened=[]
        closed=[]
        waiting=asyncio.Event()
        async def open_socket(*args):
            n=len(opened)+1
            opened.append(n)
            if n==2:signal.followup.ready.set()
            if n==3:waiting.set()
            try:await asyncio.Future()
            finally:closed.append(n)
        with patch.object(transport,'tor_socket',open_socket):
            task=asyncio.create_task(mail.recipient_socket(None,'target',lambda:True,signal))
            await asyncio.wait_for(waiting.wait(),1)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):await asyncio.wait_for(task,1)
        self.assertEqual(sorted(closed),[1,2,3])
        self.assertFalse(slots.locked())

    def test_only_one_early_retry_per_route(self):
        pub=b'a'*32
        checksum=hashlib.sha3_256(b'.onion checksum'+pub+b'\x03').digest()[:2]
        host=base64.b32encode(pub+checksum+b'\x03').decode().lower()+'.onion'
        tor=Mock()
        tor.controller.side_effect=lambda:nullcontext((None,Mock()))
        lookup=mail.RecipientLookup()
        clock=Mock()
        with patch.object(mail,'time',clock), patch.object(mail,'command') as fetch:
            for when,expected in [(100,1),(144,1),(145,2),(324,2),(325,3),(370,3)]:
                clock.monotonic.return_value=when
                lookup.refresh(tor,host,lambda:True)
                self.assertEqual(fetch.call_count,expected)

    async def test_only_matching_descriptor_wakes_spare_and_closes_observer(self):
        pub=b'a'*32
        checksum=hashlib.sha3_256(b'.onion checksum'+pub+b'\x03').digest()[:2]
        name=base64.b32encode(pub+checksum+b'\x03').lower()
        host=name.decode()+'.onion'
        tor=Mock()
        a,b=socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        class Events:
            def __enter__(self):return a, 'observer'
            def __exit__(self,*args):a.close()
        tor.controller.side_effect=[Events(),nullcontext((None,'control'))]
        lookup=mail.RecipientLookup()
        lookup.STALL_SECONDS=0
        pool=asyncio.Semaphore(1)
        entered=asyncio.Event()
        async def open_socket(*args):
            if not entered.is_set():
                entered.set()
                await asyncio.Future()
            return self.writer
        with patch.object(mail,'command') as fetch, patch.object(transport,'tor_socket',open_socket):
            async with lookup.pending(tor,host,lambda:True,pool) as signal:
                task=asyncio.create_task(mail.recipient_socket(tor,host,lambda:True,signal))
                await asyncio.wait_for(entered.wait(),1)
                b.sendall(b'650 HS_DESC RECEIVED '+b'b'*56+b' NO_AUTH UNKNOWN\r\n'
                          b'650 HS_DESC FAILED '+name+b' NO_AUTH UNKNOWN\r\n650 HS_DESC REC')
                await asyncio.sleep(.02)
                self.assertFalse(signal.ready.is_set())
                self.assertFalse(task.done())
                b.sendall(b'EIVED '+name+b' NO_AUTH UNKNOWN\r\n')
                self.assertIs(await asyncio.wait_for(task,1),self.writer)
                self.assertTrue(signal.received and signal.used and signal.won)
                self.assertFalse(pool.locked())
            self.assertEqual(a.fileno(),-1)
            self.assertEqual([x.args for x in fetch.call_args_list],
                             [('observer',b'SETEVENTS HS_DESC'),('control',b'HSFETCH '+name)])

    async def test_silent_observer_fallback_and_revocation(self):
        pub=b'b'*32
        checksum=hashlib.sha3_256(b'.onion checksum'+pub+b'\x03').digest()[:2]
        host=base64.b32encode(pub+checksum+b'\x03').lower().decode()+'.onion'
        tor=Mock()
        tor.controller.side_effect=lambda:nullcontext((None,Mock()))
        for revoke in [False,True]:
            active=True
            lookup=mail.RecipientLookup()
            lookup.STALL_SECONDS=0
            lookup.EVENT_SECONDS=.05
            with patch.object(mail,'command'):
                async with lookup.pending(tor,host,lambda:active,asyncio.Semaphore(1)) as signal:
                    await asyncio.sleep(.01)
                    self.assertTrue(signal.refreshed)
                    active=not revoke
                    await asyncio.sleep(.06)
                    self.assertEqual(signal.ready.is_set(),not revoke)
                    self.assertFalse(signal.received)
                    if revoke:self.assertIsNone(signal())

    async def test_ready_spare_never_steals_a_busy_slot(self):
        signal=transport.RouteSignal(asyncio.Semaphore(0),lambda:True)
        signal.refreshed=True
        signal.ready.set()
        async def open_socket(*args):
            await asyncio.sleep(.01)
            return self.writer
        with patch.object(transport,'tor_socket',AsyncMock(side_effect=open_socket)) as dial:
            sock=await asyncio.wait_for(mail.recipient_socket(None,'target',lambda:True,signal),1)
            self.assertIs(sock,self.writer)
            self.assertFalse(signal.used or signal.won)
            dial.assert_awaited_once()

    async def test_cancel_pending_descriptor_clears_observer_and_timer(self):
        pub=b'c'*32
        checksum=hashlib.sha3_256(b'.onion checksum'+pub+b'\x03').digest()[:2]
        host=base64.b32encode(pub+checksum+b'\x03').lower().decode()+'.onion'
        a,b=socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        class Events:
            def __enter__(self):return a, 'observer'
            def __exit__(self,*args):a.close()
        tor=Mock()
        tor.controller.side_effect=[Events(),nullcontext((None,'control'))]
        lookup=mail.RecipientLookup()
        lookup.STALL_SECONDS=0
        waiting=asyncio.Event()
        async def blocked():
            async with lookup.pending(tor,host,lambda:True,asyncio.Semaphore(1)) as signal:
                await signal.ready.wait()
        with patch.object(mail,'command',side_effect=lambda s,c:waiting.set() if s=='control' else None):
            task=asyncio.create_task(blocked())
            await asyncio.wait_for(waiting.wait(),1)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):await asyncio.wait_for(task,1)
            self.assertEqual(a.fileno(),-1)

    def test_limit_recipient_lookups_and_only_after_route_failures(self):
        pub = b'a'*32
        checksum = hashlib.sha3_256(b'.onion checksum'+pub+b'\x03').digest()[:2]
        name = base64.b32encode(pub+checksum+b'\x03').lower()
        host = name.decode() + '.onion'
        tor = Mock()
        stream = Mock()
        tor.controller.side_effect = lambda: nullcontext((None, stream))
        lookup = mail.RecipientLookup()
        with patch.object(mail, 'command') as fetch:
            for stage in ['route','secure','receipt','local','route']:
                lookup.retry(tor, host, lambda: True, stage)
            lookup.retry(tor, host, lambda: False, 'route')
            fetch.assert_not_called()
            for _ in range(8):
                lookup.retry(tor, host, lambda: True, 'route')
            fetch.assert_called_once_with(stream, b'HSFETCH '+name)
            lookup.allowed_at = 0
            with self.assertRaises(ValueError):
                lookup.retry(tor, 'invalid', lambda: True, 'route')
            fetch.assert_called_once()

    async def test_delayed_lookup_once_and_cancel_on_completion(self):
        pub=b'a'*32
        checksum=hashlib.sha3_256(b'.onion checksum'+pub+b'\x03').digest()[:2]
        name=base64.b32encode(pub+checksum+b'\x03').lower()
        host=name.decode()+'.onion'
        tor,stream=Mock(),Mock()
        tor.controller.side_effect=lambda:nullcontext((None,stream))
        lookup=mail.RecipientLookup()
        lookup.STALL_SECONDS=0
        current=True
        with patch.object(mail,'command') as fetch:
            async with lookup.pending(tor,host,lambda:True):
                pass
            async with lookup.pending(tor,host,lambda:current):
                current=False
                await asyncio.sleep(.01)
            fetch.assert_not_called()
            async with lookup.pending(tor,host,lambda:True,stream) as spare:
                self.assertIsNone(spare())
                await asyncio.sleep(.01)
                fetch.assert_called_once_with(stream,b'HSFETCH '+name)
                self.assertIs(spare(),stream)
            for _ in range(3):
                lookup.retry(tor,host,lambda:True,'route')
            async with lookup.pending(tor,host,lambda:True,stream) as spare:
                await asyncio.sleep(.01)
                self.assertIsNone(spare())
            fetch.assert_called_once()

    async def test_no_spare_when_tor_rejects_refresh(self):
        pub = b'a'*32
        checksum = hashlib.sha3_256(b'.onion checksum'+pub+b'\x03').digest()[:2]
        host = base64.b32encode(pub+checksum+b'\x03').lower().decode()+'.onion'
        tor = Mock()
        tor.controller.side_effect = lambda:nullcontext((None,Mock()))
        lookup = mail.RecipientLookup()
        lookup.STALL_SECONDS = 0
        with patch.object(mail,'command',side_effect=RuntimeError()) as fetch:
            async with lookup.pending(tor,host,lambda:True,asyncio.Semaphore(1)) as spare:
                await asyncio.sleep(.01)
                fetch.assert_called_once()
                self.assertIsNone(spare())

    async def test_regular_route_does_not_consume_extra_slot(self):
        spare = Mock(side_effect=AssertionError())
        with patch.object(transport, 'tor_socket', AsyncMock(return_value=self.writer)) as dial:
            result = await mail.recipient_socket(None,'target',lambda:True,spare)
            self.assertIs(result,self.writer)
            dial.assert_awaited_once()
            spare.assert_not_called()

    async def test_slow_route_uses_same_tor_and_closes_loser(self):
        slots = asyncio.Semaphore(1)
        first, second = Mock(), Mock()
        tor = object()
        started = asyncio.Event()
        async def open_socket(proxy, host):
            self.assertIs(proxy, tor)
            self.assertEqual(host, 'target')
            if not started.is_set():
                started.set()
                try:
                    await asyncio.Future()
                except asyncio.CancelledError:
                    return first  # Успел подключиться при отмене.
            self.assertTrue(slots.locked())
            return second
        with patch.object(transport, 'tor_socket', open_socket):
            result = await mail.recipient_socket(tor, 'target', lambda:True, lambda:slots, delay=0)
        self.assertIs(result, second)
        first.close.assert_called_once()
        second.close.assert_not_called()
        self.assertFalse(slots.locked())

    async def test_no_extra_socket_when_busy_or_no_refresh(self):
        for slots in (asyncio.Semaphore(0), None):
            async def fast(*args):
                await asyncio.sleep(.01)
                return self.writer
            with patch.object(transport, 'tor_socket', AsyncMock(side_effect=fast)) as dial:
                result = await mail.recipient_socket(None, 'target', lambda:True, lambda:slots, delay=0)
                self.assertIs(result, self.writer)
                dial.assert_awaited_once()

    async def test_slow_bootstrap_does_not_skip_reverse_or_run_it_too_soon(self):
        with patch.object(mail.time,'monotonic',return_value=150):
            attempt=mail.StartupAttempt(100,270)
            self.assertEqual(attempt.delay(),5)
            self.assertIsNone(mail.StartupAttempt(100,154).delay())

    async def test_only_one_device_exchange_on_concurrent_channels(self):
        for first in (True,False):
            opening = mail.DeviceOpening()
            closed = Mock()
            opening.extra.callback(closed)
            ready, release = asyncio.Event(), asyncio.Event()
            async def linked(reader, writer, route, peer, current, confirm, restart):
                await confirm(0,'device',None,current)
                ready.set()
                await release.wait()
            def receive(writer,extra):
                return opening.receive(None,writer,self.route,self.peer,lambda:True,self.confirm,self.finish,extra)
            with patch.object(mail,'device_exchange',linked):
                accepted = asyncio.create_task(receive(self.writer,first))
                await asyncio.wait_for(ready.wait(),1)
                loser = Mock()
                await receive(loser,not first)
                loser.close.assert_called_once()
                self.confirm.assert_awaited_once()
                self.assertIs(self.confirm.await_args.kwargs['startup'],first)
                self.confirm.reset_mock()
                if first:
                    closed.assert_not_called()
                else:
                    closed.assert_called_once()
                release.set()
                await accepted
                self.assertFalse(opening.busy)
                self.assertFalse(opening.available())
                closed.assert_called_once()

    async def test_reverse_schedule_stops_after_two_and_respects_expiry(self):
        with patch.object(mail.time,'monotonic',return_value=103) as clock, patch.object(mail.asyncio,'sleep',AsyncMock()):
            attempt=mail.StartupAttempt(100,220)
            self.assertEqual(attempt.delay(),23)
            clock.return_value=126
            self.assertTrue(await attempt.wait())
            self.assertEqual(attempt.delay(),30)
            clock.return_value=156
            self.assertTrue(await attempt.wait())
            self.assertFalse(await attempt.wait())
            self.assertEqual(attempt.attempts,2)
            self.assertFalse(await mail.StartupAttempt(100,150).wait())

    async def test_logical_server_commits_only_the_winning_first_frame(self):
        opening = mail.DeviceOpening()
        readers = [asyncio.StreamReader(),asyncio.StreamReader()]
        writers = [self.writer,Mock()]
        writers[1].get_extra_info.return_value = self.writer.get_extra_info.return_value
        writers[1].drain = AsyncMock()
        gate, entered = asyncio.Event(), asyncio.Event()
        async def hold(*args, **kwargs):
            entered.set()
            await gate.wait()
            return dict(packet=None,restart=True)
        self.confirm.side_effect = hold
        async def feed(i):
            sink = Mock()
            sink.drain = AsyncMock()
            sink.write.side_effect = readers[i].feed_data
            await mail._write(sink,dict(deviceSync=1,bytes=0,received=None))
        sessions = [asyncio.create_task(opening.receive(readers[i],writers[i],self.route,self.peer,
                    lambda:True,self.confirm,self.finish,bool(i))) for i in range(2)]
        try:
            await asyncio.sleep(.01)
            self.assertFalse(opening.busy)
            await feed(1)
            await asyncio.wait_for(entered.wait(),1)
            await feed(0)
            await asyncio.wait_for(sessions[0],1)
            self.confirm.assert_awaited_once()
            self.assertTrue(self.confirm.await_args.kwargs['startup'])
            self.assertTrue(opening.busy)
            writers[0].write.assert_not_called()
        finally:
            gate.set()
            for reader in readers:
                reader.feed_eof()
            await asyncio.gather(*sessions)
        self.assertTrue(opening.idle.is_set())
        self.assertFalse(opening.available())
        self.finish.assert_called_once()

    async def test_logical_client_sends_only_one_greeting(self):
        opening = mail.DeviceOpening()
        route = dict(self.route,meet={'listen':False})
        reader = asyncio.StreamReader()
        task = asyncio.create_task(opening.receive(reader,self.writer,route,self.peer,lambda:True,
                                   self.confirm,self.finish,True))
        try:
            await asyncio.sleep(.01)
            self.assertTrue(opening.busy)
            loser=Mock()
            await opening.receive(None,loser,route,self.peer,lambda:True,self.confirm,self.finish,False)
            loser.close.assert_called_once()
            loser.write.assert_not_called()
            self.writer.write.assert_called_once()
            self.confirm.assert_not_awaited()
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
        self.assertFalse(opening.busy)
        self.writer.close.assert_called_once()

    async def test_expired_or_revoked_window_does_not_confirm(self):
        for allowed in (False,True):
            opening=mail.DeviceOpening()
            if allowed:opening.deadline=0
            writer=Mock()
            await opening.receive(None,writer,self.route,self.peer,lambda:allowed,self.confirm,self.finish,True)
            self.confirm.assert_not_awaited()
            writer.close.assert_called_once()
        with patch.object(mail,'device_exchange',AsyncMock()) as primary:
            await opening.receive(None,self.writer,self.route,self.peer,lambda:True,self.confirm,self.finish,False)
            primary.assert_awaited_once()

    async def test_slot_returned_on_revocation_or_cancellation(self):
        for cancellation in (False, True):
            current = True
            slots = asyncio.Semaphore(1)
            started = asyncio.Event()
            release = asyncio.Event()
            first, second = Mock(), Mock()
            async def connect(*args):
                sock = second if slots.locked() else first
                if slots.locked():
                    started.set()
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    pass
                return sock
            with patch.object(transport, 'tor_socket', connect):
                task = asyncio.create_task(mail.recipient_socket(None, 'target', lambda:current,
                                                                 lambda:slots, delay=.01))
                await asyncio.wait_for(started.wait(), 1)
                if cancellation:
                    task.cancel()
                else:
                    current = False
                    release.set()
                with self.assertRaises((asyncio.CancelledError, ValueError, RuntimeError)):
                    await task
                first.close.assert_called_once()
                second.close.assert_called_once()
                self.assertFalse(slots.locked())

    async def test_both_fail_or_second_fails_before_first_succeeds(self):
        for fail in (True,False):
            slots = asyncio.Semaphore(1)
            async def connect(*args):
                if slots.locked():
                    raise OSError()
                await asyncio.sleep(.025)
                if fail:
                    raise OSError()
                return self.writer
            with patch.object(transport, 'tor_socket', connect):
                route = mail.recipient_socket(None, 'target', lambda:True, lambda:slots, delay=.01)
                if fail:
                    with self.assertRaises(OSError):
                        await route
                else:
                    self.assertIs(await route, self.writer)
                self.assertFalse(slots.locked())

    async def test_roles_and_pins(self):
        self.assertEqual(self.peer, mail.meeting_certificate(mail.b64(b'x'*32), 'server'))
        self.assertNotEqual(self.peer, mail.meeting_certificate(mail.b64(b'x'*32), 'client'))
        self.route['meet']['listen'] = False
        self.writer.get_extra_info.return_value.getpeercert.return_value = b'wrong'
        with self.assertRaises(ValueError):
            await self.exchange()
        self.writer.write.assert_not_called()
        self.writer.close.assert_called_once()
        self.confirm.assert_not_awaited()

    async def test_denied_or_locked_never_replies(self):
        self.confirm.return_value = False
        await self.exchange({'intro': self.other})
        self.confirm.assert_awaited_once()
        await self.exchange({'intro': self.other}, current=lambda: False)
        self.confirm.assert_awaited_once()
        self.writer.write.assert_not_called()
        self.finish.assert_not_called()

    async def test_no_ratings_in_bootstrap(self):
        await self.exchange({'intro': self.other, 'job': 'not permitted'})
        with self.assertRaises(ValueError):
            await self.exchange({'intro': 'alt://reputation-graph/v2/invalid'})
        self.writer.write.assert_not_called()
        self.confirm.assert_not_awaited()

    async def test_lost_receipt_then_same_intro(self):
        with self.assertRaises(asyncio.IncompleteReadError):
            await self.exchange({'intro': self.other})
        self.finish.assert_not_called()
        self.confirm.side_effect = [True, 'linked']
        await self.exchange({'intro': self.other}, {'received': mail.intro_hash(self.offer)})
        self.assertEqual([x.args[1] for x in self.confirm.await_args_list], ['intro', 'intro', 'introAck'])
        self.finish.assert_called_once()

    async def test_wrong_receipt_cannot_end_meeting(self):
        self.confirm.return_value = True
        await self.exchange({'intro': self.other}, {'received': mail.intro_hash(self.other)})
        self.confirm.assert_awaited_once()
        self.finish.assert_not_called()

    async def test_client_only_acknowledges_saved_offer(self):
        self.route['meet']['listen'] = False
        self.confirm.return_value = False
        await self.exchange({'intro': self.other})
        self.assertEqual(self.writer.write.call_count, 1)
        self.confirm.return_value = 'linked'
        await self.exchange({'intro': self.other})
        self.assertEqual(self.writer.write.call_count, 3)
        self.assertIn(mail.intro_hash(self.other).encode(), self.writer.write.call_args.args[0])
        self.finish.assert_called_once()


if __name__ == '__main__':
    unittest.main()
