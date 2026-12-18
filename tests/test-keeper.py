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
