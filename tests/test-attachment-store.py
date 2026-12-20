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

    def test_linked_reads_never_turn_inbox_into_upload_or_list(self):
        reader="6"*64
        self.local("send",self.payload)
        req=dict(id=self.file,mode="linked",grant="verified",part=0)
        # Signature and lease verification are covered against real signatures in test-keeper.
        with patch("keeper_service.linked_reader",return_value=(self.peer,False)):
            self.assertEqual(self.serve(dict(req,span=2,batch=1),reader),self.payload)
            with self.assertRaises(ValueError):self.serve(dict(req,list=True),reader)
            with self.assertRaises(ValueError):self.serve(dict(req,mode="pick"),reader)
            with self.assertRaises(ValueError):self.serve(dict(req,id="1"*64),reader)
        with store.database("fast",self.base["owner"]) as db:
            db.execute("UPDATE items SET outgoing=0")
        for sent in (False,True):
            with patch("keeper_service.linked_reader",return_value=(self.peer,sent)):
                with self.assertRaises(ValueError):self.serve(req,reader)

    def test_stripes_repair_without_author_and_spare(self):
        members=[store.peer_key(str(n)*64,"9"*64) for n in range(1,5)]
        owner="f"*64
        source=store.peer_key(owner,"7"*64)
        # 43 полных блока и последний блок нечётной длины.
        raw=(bytes(range(256))*((43*store.CHUNK)//256+1))[:43*store.CHUNK]+b"Q"*51
        self.local("send",raw,helpers=members,automatic=True,stripe=True)
        offers=[json.loads(self.serve(dict(mode="offers"),m))[0] for m in members]
        self.assertEqual(len(set(x["plan"]["lane"] for x in offers)),4)
        self.assertTrue(all(x["size"]==44*store.WIDTH for x in offers))
        def local(n,action,data=b"",**opt):
            return store.local(dict(profile="fast",owner=str(n+1)*64,issuer=owner,device="7"*64,action=action,**opt),data)
        def get(n,peer,mode,**kw):
            return store.serve("fast",str(n+1)*64,peer,dict(mode=mode,**kw))
        with patch.object(store,"environment",side_effect=lambda mode:mode==2):
            for n,m in enumerate(members):
                local(n,"settings",quota=5,mode=2,paused=False)
                first=local(n,"keep",**offers[n])
                if n==3:
                    self.assertEqual(first,b"standby")
                    self.assertEqual(json.loads(local(n,"usage"))["used"],0)
                    with self.assertRaises(ValueError):self.serve(dict(mode="pick",id=self.file,part=0),m)
                    break
                self.assertEqual(first,b"0")
                for part in range(0,44,8):
                    batch=self.serve(dict(mode="pick",id=self.file,part=part,span=min(8,44-part),batch=1),m)
                    ack=local(n,"seal",batch,id=self.file,automatic=True,part=part)
                self.assertEqual(ack,b"done")
                self.assertEqual(json.loads(get(n,self.peer,"index"))[0]["lane"],n)
                self.assertEqual(get(n,source,"proof",id=self.file).decode(),offers[n]["digest"])
            self.local("forget")
            def piece(n,who,p):
                return get(n,who,"share",origin=source,id=self.file,part=p)
            with self.assertRaises(ValueError):piece(0,"e"*64,1)
            with self.assertRaises(ValueError):piece(0,self.peer,1)
            with self.assertRaises(ValueError):get(0,members[2],"forward",origin=source,id=self.file,part=1)
            with store.database("fast","1"*64) as db:
                db.execute("DELETE FROM sealed WHERE id=? AND pos=13",(self.file,))
            [broken]=json.loads(local(0,"held",automatic=True))
            self.assertFalse(broken["complete"])
            self.assertEqual(broken["count"],43)
            self.assertEqual(get(0,self.peer,"index"),b"[]")
            self.assertEqual(local(0,"keep",**broken["repair"]),b"13")
            def rebuild(n,role,pos):
                a,b=[piece(k,members[n],pos) for k in range(3) if k!=role]
                recovered=(int.from_bytes(a,"little")^int.from_bytes(b,"little")).to_bytes(store.WIDTH,"little")
                return local(n,"seal",recovered,part=pos,id=self.file,automatic=True)
            self.assertEqual(rebuild(0,0,13),b"done")
            self.assertEqual(get(0,source,"proof",id=self.file).decode(),offers[0]["digest"])
            # Доброволец отключил выдачу. Резерв восполняет недоступный фрагмент.
            local(0,"settings",quota=5,mode=2,paused=True)
            with self.assertRaises(ValueError):piece(0,members[3],0)
            self.assertEqual(local(3,"keep",replacement=0,**offers[3]),b"0")
            for pos in range(44):ack=rebuild(3,0,pos)
            self.assertEqual(ack,b"done")
            self.assertEqual(get(3,source,"proof",id=self.file).decode(),offers[0]["digest"])
            self.assertEqual(json.loads(get(3,self.peer,"index"))[0]["lane"],0)
            local(3,"drop",id=self.file)
            with self.assertRaises(ValueError):local(3,"keep",**offers[3])
            self.assertEqual(local(3,"held",automatic=True),b"[]")

    def test_refill_seats_have_no_original_blocks(self):
        members=[store.peer_key(format(n,"x")*64,"9"*64) for n in range(11)]
        raw=b"z"*(store.STRIPE_MIN+3)
        with self.assertRaises(ValueError):
            self.local("send",raw,helpers=members,automatic=True,stripe=True)
        for size,count in ((5,3),(9,6),(10,6)):
            self.file=format(size,"064x")
            self.local("send",raw,helpers=members[:size],automatic=True,stripe=True)
            peer=members[size-1]
            [offer]=[o for o in json.loads(self.serve(dict(mode="offers"),peer)) if o["id"]==self.file]
            self.assertEqual(len(offer["plan"]["hashes"]),count)
            self.assertEqual(offer["plan"]["lane"],size-1)
            self.assertEqual(offer["plan"]["members"],members[:size])
            with self.assertRaises(ValueError):
                self.serve(dict(mode="pick",id=self.file,part=0),peer)

    def test_six_lanes_permissions_and_storage(self):
        members=[store.peer_key(str(n)*64,"9"*64) for n in range(1,7)]
        raw=bytes((17*i+i//257)%256 for i in range(509))
        raw=(raw*(store.STRIPE_MIN//len(raw)+1))[:store.STRIPE_MIN+3]
        with self.assertRaises(ValueError):
            self.local("send",raw,helpers=members[:2],automatic=True,stripe=True)
        with self.assertRaises(ValueError):
            self.local("send",raw,helpers=members[:-1]+members[:1],automatic=True,stripe=True)
        self.local("send",raw,helpers=members,automatic=True,stripe=True)
        offers=[json.loads(self.serve(dict(mode="offers"),m))[0] for m in members]
        self.assertEqual(len(set(x["digest"] for x in offers)),6)
        for n,m in enumerate(members):
            self.assertEqual(offers[n]["plan"]["lane"],n)
            self.assertEqual(offers[n]["size"],43*store.CHUNK//4)
            last=self.serve(dict(mode="pick",id=self.file,part=42),m)
            self.assertEqual(last,store.split_block(raw[42*store.CHUNK:],6)[n])
        with self.assertRaises(ValueError):
            self.serve(dict(mode="pick",id=self.file,part=1),"8"*64)
        def local(action,data=b"",**opt):
            return store.local(dict(profile="fast",owner="4"*64,issuer="c"*64,device="9"*64,action=action,**opt),data)
        source=store.peer_key("c"*64,"9"*64)
        offer=offers[3]
        with patch.object(store,"environment",side_effect=lambda mode:mode==2):
            local("settings",quota=1024,mode=2,paused=False)
            check=lambda:store.serve("fast","4"*64,source,{"mode":"sixCapacity"})
            self.assertEqual(check(),b"0")
            local("held",automatic=True)
            self.assertGreater(int(check()),0)
            for broken in (dict(offer,replacement=0),dict(offer,size=offer["size"]*2),
                           dict(offer,digest=offers[0]["digest"]),dict(offer,plan=dict(offer["plan"],hashes=offer["plan"]["hashes"][:3]))):
                with self.assertRaises(ValueError):local("keep",**broken)
            self.assertEqual(local("keep",**offer),b"0")
            for pos in range(0,43,8):
                payload=self.serve(dict(mode="pick",id=self.file,part=pos,span=min(8,43-pos),batch=1),members[3])
                result=local("seal",payload,id=self.file,automatic=True,part=pos)
            self.assertEqual(result,b"done")
            status=json.loads(local("usage"))
            self.assertEqual((status["fragments"],status["reserve"],status["used"]),(1,0,offer["size"]))
            [entry]=json.loads(store.serve("fast","4"*64,self.peer,dict(mode="index")))
            self.assertEqual((entry["lane"],entry["lanes"]),(3,6))
            self.assertEqual(store.serve("fast","4"*64,members[2],dict(mode="probe",id=self.file,origin=source)),b"3")
            local("settings",quota=0,mode=2,paused=True)
            with self.assertRaises(ValueError):
                store.serve("fast","4"*64,members[2],dict(mode="share",id=self.file,origin=source,part=0))
            local("drop",id=self.file)
            self.assertEqual(local("held",automatic=True),b"[]")

    def test_reserve_and_background_budget(self):
        members=[store.peer_key(str(n)*64,"9"*64) for n in range(1,9)]
        raw=b"w"*store.STRIPE_MIN
        self.local("send",raw,helpers=members,automatic=True,stripe=True)
        self.assertEqual(self.local("reread",part=0,span=1),raw[:store.CHUNK])
        source=store.peer_key("c"*64,"9"*64)
        owner="8"*64
        def local(action,data=b"",**opt):
            return store.local(dict(profile="fast",owner=owner,issuer="c"*64,device="9"*64,action=action,**opt),data)
        def configure(q=1024,permanent=True):
            return local("settings",quota=q,permanent=permanent,background=1,mode=2,paused=False)
        [item]=json.loads(self.serve(dict(mode="offers"),members[-1]))
        self.assertEqual(item["plan"]["lane"],7)
        with patch.object(store,"environment",return_value=True):
            with self.assertRaises(ValueError):configure(128)
            configure(permanent=False)
            with self.assertRaises(ValueError):local("keep",**item)
            configure()
            with self.assertRaises(ValueError):local("keep",replacement=1,**item)
            local("held",automatic=True)
            self.assertTrue(json.loads(store.serve("fast",owner,source,dict(mode="reserveCapacity")))["permanent"])
            self.assertEqual(local("keep",**item),b"standby")
            self.assertEqual(json.loads(local("usage"))["used"],0)
            self.assertEqual(store.serve("fast",owner,source,dict(mode="proof",id=self.file)),b"standby")
            self.assertEqual(local("keep",replacement=2,**item),b"0")
            for n in (1,6,True):
                with self.assertRaises(ValueError):local("keep",replacement=n,**item)
            probe=dict(mode="probe",origin=source,id=self.file)
            with self.assertRaises(ValueError):store.serve("fast",owner,members[1],probe)
            piece=self.serve(dict(mode="pick",id=self.file,part=0),members[2])
            self.assertEqual(local("seal",piece,id=self.file,part=0,automatic=True),b"ok")
            self.assertEqual(store.serve("fast",owner,members[1],probe),b"working")
            with patch.object(store.time,"time",return_value=store.time.time()+125):
                with self.assertRaises(ValueError):store.serve("fast",owner,members[1],probe)
            local("allow",id=self.file,automatic=True,size=store.MIB)
            with self.assertRaises(ValueError):local("allow",id=self.file,automatic=True,size=1)
            status=json.loads(local("usage"))
            self.assertTrue(status["exhausted"])
            self.assertEqual(status["incoming"],store.MIB)
            self.assertEqual(status["pending"],[source])
            self.assertFalse(status["enabled"])
            local("drop",id=self.file)
            with self.assertRaises(ValueError):local("keep",**item)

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

    def test_stream_visibility_and_two_helpers(self):
        helpers=["7"*64,"8"*64]
        self.local("begin",size=len(self.payload))
        with self.assertRaises(ValueError):self.local("commit",helpers=helpers)
        with self.assertRaises(ValueError):self.local("stage",self.payload,part=1)
        self.local("stage",self.payload,part=0)
        self.assertEqual(self.serve({"list":True}),b"[]")
        for peer in helpers:self.assertEqual(self.serve(dict(mode="offers"),peer),b"[]")
        with self.assertRaises(ValueError):self.local("commit",helpers=helpers+["9"*64])
        with self.assertRaises(ValueError):self.local("commit",helpers=helpers[:1]*2)
        self.local("commit",helpers=helpers,automatic=True)
        for peer in helpers:
            [item]=json.loads(self.serve(dict(mode="offers"),peer))
            self.assertTrue(item["automatic"])
            self.assertEqual(self.serve(dict(mode="pick",id=self.file,part=0,batch=1,span=2),peer),self.payload)
        self.assertEqual(self.serve(dict(mode="offers"),"9"*64),b"[]")
        self.assertEqual(self.serve(dict(id=self.file,part=0,batch=1,span=2)),self.payload)

    def test_consent_reservation_pause_and_purge(self):
        with patch.object(store,"environment",side_effect=lambda mode:mode==2):
            def settings(q,p=False):
                return json.loads(self.local("settings",quota=q,mode=2,paused=p))
            self.assertFalse(json.loads(self.local("usage"))["enabled"])
            settings(128)
            self.assertEqual(self.serve(dict(mode="capacity")),b"0")
            self.local("held",automatic=True)
            self.assertEqual(self.serve(dict(mode="capacity")),b"128")
            with patch.object(store.time,"time",return_value=store.time.time()+181):
                self.assertEqual(self.serve(dict(mode="capacity")),b"0")
            self.assertEqual(self.serve(dict(mode="capacity"),"9"*64),b"0")
            target="8"*64
            digest=store.hashlib.sha256(b"e"*120+self.payload).hexdigest()
            def keep():
                return self.local("keep",automatic=True,size=len(self.payload),target=target,
                                  digest=digest,until=int(store.time.time())+600)
            settings(0)
            with self.assertRaises(ValueError):keep()
            settings(1)
            keep()
            self.assertEqual(json.loads(self.local("usage"))["used"],len(self.payload))
            self.local("seal",self.payload,part=0,automatic=True)
            self.assertEqual(len(json.loads(self.serve(dict(mode="index"),target))),1)
            self.assertEqual(self.serve(dict(mode="index"),"9"*64),b"[]")
            self.assertEqual(settings(0,True)["done"],1)
            with self.assertRaises(ValueError):self.serve(dict(mode="index"),target)
            self.assertEqual(json.loads(self.local("purge"))["used"],0)
            self.assertEqual(json.loads(self.local("usage"))["mode"],0)

    def test_power_and_tariff_policy(self):
        with patch.object(store.Path,"iterdir",return_value=[Path("test")]), \
             patch.object(store.Path,"read_text",side_effect=["Battery","Discharging"]):
            self.assertFalse(store.environment(2))
        with patch.object(store.Path,"iterdir",return_value=[]), patch.object(store.subprocess,"run") as query:
            self.assertFalse(store.environment(0))
            self.assertTrue(store.environment(2))
            query.assert_not_called()
            for report in (b"",b"GENERAL.METERED:unknown",b"GENERAL.METERED:yes",b"GENERAL.METERED:no\nGENERAL.METERED:yes"):
                query.return_value.stdout=report
                self.assertFalse(store.environment(1))
            query.return_value.stdout=b"GENERAL.METERED:no"
            self.assertTrue(store.environment(1))
            query.side_effect=OSError()
            self.assertFalse(store.environment(1))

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
