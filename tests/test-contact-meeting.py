"""Границы доверия, свежесть и ограничения поиска через общего знакомого."""
import os
from pathlib import Path
import runpy
import tempfile
import time
import unittest
from types import SimpleNamespace

api=runpy.run_path(str(Path(__file__).resolve().parents[1]/"browser/tor-browser/linux/contact_sync.py"))
Meeting,Mailbox=api["Meeting"],api["Mailbox"]


class Introductions(unittest.TestCase):
    def setUp(self):
        self.a,self.b,self.c=("a"*64,"b"*64,"c"*64)
        ids=[self.a,self.b,self.c]
        self.state={}
        pairs={(a,b):os.urandom(32) for a in ids for b in ids if a<b}
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for i,dev in enumerate(ids):
            mail=Mailbox(Path(self.tmp.name)/(dev[:1]+".sqlite"),os.urandom(32))
            self.addCleanup(mail.db.close)
            peers={other:{"key":pairs[tuple(sorted((dev,other)))],"dev":other,"route":None,
                          "auth":api["b64"](os.urandom(32))} for other in ids if dev!=other}
            self.state[dev]=SimpleNamespace(me={"address":"201::"+str(i+1)},local_pin=dev,
                                            self_device=dev,mail=mail,peers=peers)
        self.meet={d:Meeting(s) for d,s in self.state.items()}
        self.now=int(time.time())

    def offers(self,dev):
        return self.meet[dev].offers(self.state[dev].peers[self.c],self.now)

    def match(self,dev,rows):
        return self.meet[self.c].match(self.state[self.c].peers[dev],rows,self.now)

    def test_direct_route_requires_mutual_match_and_authenticated_exchange(self):
        a,req_a=self.offers(self.a)
        b,req_b=self.offers(self.b)
        self.assertEqual(self.match(self.a,a),[])
        self.assertEqual(self.match(self.a,a),[])
        answers=self.match(self.b,b)
        self.assertEqual(answers,a)
        self.meet[self.b].learn(req_b,answers,self.now)
        peer=self.state[self.b].peers[self.a]
        self.assertEqual(peer["candidate"][0],("201::1",self.a))
        self.assertIsNone(peer["route"])
        self.meet[self.a].learn(req_a,self.match(self.a,a),self.now)
        self.assertEqual(self.state[self.a].peers[self.b]["candidate"][0],("201::2",self.b))
        dumped=list(self.meet[self.c].db.execute("SELECT * FROM meeting"))
        self.assertNotIn("201::1",str(dumped))
        self.assertNotIn(self.a,str(dumped))
        # После удаления проверенного контакта посредник прекращает выдачу его предложений.
        self.state[self.c].peers.pop(self.a)
        self.meet[self.c]=Meeting(self.state[self.c])
        self.assertEqual(self.match(self.b,b),[])

    def test_ignore_corrupt_expired_reflected_and_unknown(self):
        a,_=self.offers(self.a)
        b,req=self.offers(self.b)
        remote=self.state[self.b].peers[self.a]
        meet=self.meet[self.b]
        row=a[0]
        tampered=bytearray(api["binary"](row["box"]))
        tampered[-1]^=4
        meet.learn(req,[dict(row,box=api["b64"](tampered)),b[0],dict(row,slot="z"*43)],self.now)
        meet.learn(req,[row],row["expires"]+1)
        self.assertNotIn("candidate",remote)
        remote["since"]=self.now+1
        meet.learn(req,[row],self.now)
        self.assertNotIn("candidate",remote)
        remote["since"]=0
        self.state[self.b].peers.pop(self.a)
        meet.learn(req,[row],self.now)
        self.assertNotIn("candidate",remote)

    def test_one_hop_no_new_contact_and_no_replay_or_fallback_to_internet(self):
        rows,_=self.offers(self.a)
        _,req=self.offers(self.b)
        remote=self.state[self.b].peers[self.a]
        meet=self.meet[self.b]
        for address in ("::1","192.0.2.3","2001:db8::1"):
            row=rows[0].copy()
            msg={"at":self.now,"address":address,"pin":self.a,"slot":row["slot"]}
            row["box"]=api["seal"](remote["key"],"meeting-route-v1:"+self.b,msg)
            meet.learn(req,[row],self.now)
            self.assertNotIn("candidate",remote)
        meet.learn(req,rows,self.now)
        remote.pop("candidate")
        meet.learn(req,rows,self.now+5)
        self.assertNotIn("candidate",remote)
        remote["route"]=("201::1",self.a)
        self.assertEqual(self.offers(self.b)[0],[])

    def test_adjacent_windows_and_authenticated_route_wins(self):
        edge=(self.now//Meeting.window+1)*Meeting.window
        self.now=edge-1
        a,_=self.offers(self.a)
        self.match(self.a,a)
        self.now=edge+1
        b,req=self.offers(self.b)
        replies=self.match(self.b,b)
        self.assertTrue(replies)
        remote=self.state[self.b].peers[self.a]
        remote["route"]=("201::7",self.c)
        self.meet[self.b].learn(req,replies,self.now)
        self.assertNotIn("candidate",remote)
        self.assertEqual(remote["route"],("201::7",self.c))

    def test_relay_batch_and_per_author_quota(self):
        sample,_=self.offers(self.a)
        with self.assertRaises(ValueError):self.match(self.a,sample*(Meeting.batch+1))
        for _ in range(Meeting.owner_limit//Meeting.batch+2):
            rows=[dict(sample[0],slot=api["b64"](os.urandom(32))) for _ in range(Meeting.batch)]
            self.match(self.a,rows)
        self.assertEqual(self.meet[self.c].db.execute("SELECT count(*) FROM meeting").fetchone()[0],Meeting.owner_limit)


if __name__=="__main__":unittest.main()

