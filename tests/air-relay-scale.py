"""Проверка дерева в памяти. Сеть и декодирование проверяет verify-live-channel.py --relay."""
from pathlib import Path
import asyncio
import json
import sys
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from cryptography.exceptions import InvalidSignature, InvalidTag

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"browser/tor-browser/linux"))
import air_live as live
import air_relay as dist
import air_tracks as track


def uid(n):
    return f"{n:064x}"


def viewer(limit):
    return live.Viewer(vars(track), limit)


def member(slots=0, view=True, limit=0):
    return dist.Member(slots, view, limit, Mock(), viewer)


def network():
    lobby = SimpleNamespace(me={"id":uid(0)}, route_current=lambda:True, guests=set())
    host = SimpleNamespace(lobby=lobby, host=True, source="screen", fmt="720p30",
                           active="c123456789012345:321", allowed=set())
    return dist.Network(host, viewer, live.layers, 0, True, host.active)


class RelayHeadroom(unittest.TestCase):
    def test_balance_by_load_preserving_a_healthy_ticket(self):
        root,a,b,x,y,z=map(uid,range(6))
        peers={a:member(4,False),b:member(4,False),x:member(),y:member(),z:member()}
        peers[x].kbps,peers[y].kbps=1800,90
        routes=dist.plan(root,peers,set())
        self.assertEqual([routes[i] for i in (x,y,z)],[a,b,b])
        peers[z].adaptive=peers[z].hearing=True
        peers[z].fps=24
        peers[a].kbps,peers[x].kbps,peers[y].kbps=900,100,1800
        self.assertEqual(dist.plan(root,peers,set(),routes)[z],b)
        self.assertEqual(dist.plan(root,peers,{(z,b)},routes)[z],a)

    def test_probe_needs_current_ack_and_full_both_tracks(self):
        e=dist.Output(uid(1),2,SimpleNamespace(slots=1),dist.Delivery())
        e.flight=dist.VideoCredit()
        e.tasks={"audio":True,"video":True}
        e.rtt,e.confirmed=.9,10.
        profiles=live.modes((1280,720,30))
        self.assertIsNone(e.helper_probe(profiles,10.))
        for i in range(10):
            e.flight.sent(8.2+i*.1,3600)
            e.flight.ack(9.1+i*.1)
        p=e.helper_probe(profiles,10.)
        self.assertEqual(p[:3],(e.flight,1,10.))
        self.assertLessEqual(p[3],96)
        self.assertLessEqual(p[4],768*1024)
        self.assertIsNone(e.helper_probe(profiles,12.))
        for prop,value in (("slow",11.),("share",100),("mask",6),("credit_wait",9.)):
            with patch.object(e,prop,value):
                self.assertIsNone(e.helper_probe(profiles,10.))
        e.budget.slots=0
        self.assertIsNone(e.helper_probe(profiles,10.))

    def test_probe_scoped_to_ticket_level_and_deadline(self):
        tree=network()
        a,x=uid(1),uid(2)
        h=tree.members[a]=member(2,False)
        m=tree.members[x]=member()
        h.adaptive=m.adaptive=True
        tree.refresh()
        m.hearing=True
        token=tree.tokens[x]
        h.config["children"][x][1]=2
        def report(probes):
            tree.feedback(a,h,dict(limit=0,busy=False,audio=False,broken=None,
                need=False,offer=[2,2],ready=None,failed=None,fps=0,kbps=0,missing=[],
                slow={},stripes={token:[dist.FULL,920]},probes=probes))
        for bad in ([token],{token:True},{token:4},{uid(9):0}):
            with self.assertRaises(ValueError):report(bad)
        report({token:0})
        now=h.probed_at
        self.assertTrue(tree.can_raise_video(x,1,now))
        self.assertFalse(tree.can_raise_video(x,2,now))
        self.assertFalse(tree.can_raise_video(x,1,now+2))
        report({token:1})
        self.assertFalse(tree.can_raise_video(x,1,h.probed_at))
        report({token:0})
        tree.tokens[x]=uid(3)
        self.assertFalse(tree.can_raise_video(x,1,h.probed_at))


class Security(unittest.IsolatedAsyncioTestCase):
    def test_return_waits_for_current_primary_replies(self):
        tree=network()
        peer,helper=uid(2),uid(1)
        m=member()
        tree.members={peer:m,helper:member(2,False)}
        m.return_ip="200::2"
        m.link=SimpleNamespace(writers={False:1,True:2},closed=False,last_main=10,main_replies=3)
        m.watch_return(10,True)
        def plan():
            return dist.plan(tree.root,tree.members,set(),{peer:tree.root,helper:tree.root})[peer]
        self.assertEqual(m.link.main_replies,0)
        m.watch_return(19)
        self.assertEqual(plan(),tree.root)
        m.link.main_replies=3
        m.watch_return(40)
        self.assertEqual(plan(),tree.root)
        m.link.last_main=41
        m.watch_return(41)
        self.assertEqual(plan(),helper)
        m.watch_return(42,True)
        m.link.writers.pop(False)
        m.link.main_replies,m.link.last_main=3,80
        m.watch_return(80)
        self.assertEqual(plan(),tree.root)
        m.link.closed=True
        m.watch_return(81)
        self.assertFalse(m.keep_return)

    def test_voice_tail_is_bounded_and_does_not_cross_epochs(self):
        src=network().source
        e=dist.Output(uid(1),0)
        data=[]
        for i in range(40):
            packet=src.seal(dist.AUDIO,0,False,b"voice")
            data.append(packet)
            e.remember_voice(1+.02*i,packet)
        self.assertEqual(e.last_voice(1.8,src.epoch),b"".join(data[-32:]))
        self.assertEqual(e.last_voice(3,src.epoch),b"")
        src.rotate()
        self.assertEqual(e.last_voice(1.8,src.epoch),b"")
        for i in range(30):
            e.remember_voice(2,src.seal(dist.AUDIO,0,False,bytes(1275)))
        self.assertLessEqual(len(e.last_voice(2,src.epoch)),8192)

    def test_distant_acks_allow_hd_without_forcing_an_overload(self):
        from collections import deque
        for rtt,expected in ((1.15,0),(1.6,0),(1.9,0),(2.4,1)):
            with self.subTest(rtt=rtt),patch.object(dist.time,"monotonic",return_value=100) as clock:
                tree=network()
                tree.live.profiles=live.modes((1280,720,30))
                user=uid(2)
                m=tree.members[user]=member()
                m.hearing=m.distant=True
                m.quality.quality.level=4
                tree.refresh()
                e=tree.outputs[user]
                f=e.flight=dist.VideoCredit()
                pending=deque()
                next_frame=feedback=0
                level=4
                for i in range(1250):
                    now=100+i*.02
                    clock.return_value=now
                    while pending and pending[0]<=now:
                        pending.popleft()
                        _,delay,_=f.ack(now)
                        e.rtt=delay
                        e.confirmed=now
                        e.video_capacity=f.capacity
                    if now>=feedback:
                        m.fps=tree.live.profiles[level][2] if e.confirmed else 0
                        m.quality.acknowledge(now,True)
                        feedback=now+rtt+.85
                    if not i%10:
                        tree.refresh()
                        level=m.config["quality"]
                    if now>=next_frame:
                        fps,br=tree.live.profiles[level][-2:]
                        size=round(br/8/fps)+102
                        if f.allows(size):
                            f.sent(now,size)
                            pending.append(now+rtt)
                            next_frame=now+1/fps
                    self.assertLessEqual(len(pending),96)
                    self.assertLessEqual(f.bytes,768*1024)
                self.assertEqual(level,expected)

    def test_long_path_does_not_confuse_a_fast_outlier_with_congestion(self):
        f=dist.VideoCredit()
        # Приходы строго по порядку, вместе с короткой пачкой подтверждений.
        for i in range(18):
            f.sent(10+i*.1,800)
        for i in range(18):
            f.ack(max(10.7,10+i*.1+(.70 if i==0 else 1.15)))
        self.assertIsNotNone(f.allowance_for(12.9,30,1800000))
        f.sent(13.,800)
        self.assertIsNone(f.allowance_for(16,30,1800000))

    def test_ack_gap_cannot_promote_or_follow_a_new_token(self):
        tree=network()
        peer=uid(2)
        m=tree.members[peer]=member()
        tree.live.profiles=live.modes((1280,720,30))
        m.distant=m.hearing=True
        q=m.quality.quality
        q.level=4
        tree.refresh()
        m.fps=8
        edge=tree.outputs[peer]
        f=edge.flight=dist.VideoCredit()
        now=time.monotonic()
        q.last_change=q.last_pressure=m.quality.healthy=now-4
        edge.last_probe=f,4,now-.3
        edge.confirmed=now-.2
        self.assertTrue(tree.brief_ack_gap(peer,4,now))
        tree.refresh()
        self.assertEqual(q.level,4)
        self.assertEqual(m.quality.healthy,now-4)
        self.assertFalse(tree.brief_ack_gap(peer,4,now+.6))
        edge.credit_wait=now
        self.assertFalse(tree.brief_ack_gap(peer,4,now))
        edge.credit_wait=None
        edge.flight=dist.VideoCredit()
        self.assertFalse(tree.brief_ack_gap(peer,4,now))
        edge.flight=f
        tree.tokens[peer]=uid(33)
        self.assertFalse(tree.brief_ack_gap(peer,4,now))

    async def test_first_mirror_fills_in_flight_voice_only_once(self):
        tree=network()
        helper,child=uid(1),uid(2)
        tree.members={helper:member(2),child:member()}
        for m in tree.members.values():m.adaptive=True
        m=tree.members[child]
        m.mirror=m.parallel=True
        m.return_ip="200::2"
        tree.live.tasks=set()
        tree.refresh()
        m.ready=tree.tickets[child]
        budget=tree.mirror_budget
        budget.window=Window(tree.me)
        await budget.sample(time.monotonic())
        tree.refresh()
        edge=tree.mirrors[child]
        for i in range(10):
            tree.publish(dist.AUDIO,0,False,b"tone")
        self.assertTrue(edge.audio.empty())
        history=edge.last_voice(time.monotonic(),tree.source.epoch)
        self.assertTrue(history)
        async def end(*args):pass
        edge.send_media=end
        packet=tree.hello("audio",ticket=edge.token)
        for expected in [b"A"+history,b"A"]:
            writer=Mock()
            await tree.serve({"id":child},packet,None,writer)
            self.assertEqual(b"".join(v.args[0] for v in writer.write.call_args_list),expected)
        self.assertGreater(budget.window.resources.budget["sent"],0)

    def test_return_scope(self):
        tree=network()
        who=uid(2)
        tree.lobby.me["address"]="200::1"
        tree.lobby.known={who:({"address":"200::2"},None)}
        child=tree.members[who]=member()
        child.link=SimpleNamespace(current=lambda:True,closed=False)
        for bad in (None,1,"127.0.0.1","::1","200::2","200::1","200::5%lo","300::1","0200::4"):
            with self.assertRaises(ValueError):tree.bind_return(who,child,bad)
        tree.bind_return(who,child,"200::3")
        with self.assertRaises(ValueError):tree.bind_return(who,child,"200::4")
        self.assertTrue(tree.accepts_return(who,"200::3"))
        self.assertFalse(tree.accepts_return(who,"200::4"))
        self.assertFalse(tree.accepts_return(uid(3),"200::3"))
        child.link.current=lambda:False
        self.assertFalse(tree.accepts_return(who,"200::3"))
        tree.members.clear()
        self.assertFalse(tree.accepts_return(who,"200::3"))

    def test_confirmed_long_path_recovers_hd_within_flight_limit(self):
        tree=network()
        tree.live.profiles=live.modes((1280,720,30))
        peer=uid(2)
        m=member()
        tree.members={peer:m}
        tree.refresh()
        e=tree.outputs[peer]
        e.select(2)
        e.rtt=1.15
        e.video_capacity=96*1024
        m.distant=True
        f=e.flight=dist.VideoCredit()
        now=e.confirmed=time.monotonic()
        for i in range(19):
            at=now-.9+i*.05
            f.sent(at-1.15,4100)
            f.ack(at)
        self.assertFalse(tree.can_raise_video(peer,1,now))
        m.hearing=True
        self.assertIsNone(f.allowance_for(now,60,8000000))
        self.assertIsNone(f.allowance_for(now+2,30,1800000))
        self.assertTrue(tree.can_raise_video(peer,1,now))
        self.assertIsNone(f.probe)
        e.select(1)
        self.assertGreater(f.limit,36)
        self.assertLessEqual(f.limit,64)
        self.assertLessEqual(f.capacity,512*1024)
        self.assertGreater(f.capacity,300*1024)
        f.sent(now,1000)
        self.assertTrue(f.ack(now+3)[2])
        self.assertIsNone(f.probe)
        self.assertLessEqual(f.capacity,48*1024)
        self.assertIsNone(f.allowance_for(now+3,30,1800000))

    def test_probe_does_not_cross_streams(self):
        e=dist.Output(uid(1),2)
        f=e.flight=dist.VideoCredit()
        e.next_window=(f,1,time.monotonic(),48,400000)
        e.flight=dist.VideoCredit()
        e.select(1)
        self.assertIsNone(e.flight.probe)
        self.assertIsNone(e.next_window)


    async def test_rekey_does_not_wait_for_old_poll_and_preserves_reply_order(self):
        tree=network()
        who=uid(4)
        tree.live.allowed={(who,1)}
        tree.live.tasks=set()
        writes=asyncio.Queue()
        async def output(writer,obj):writes.put_nowait(obj)
        tree.live.send=output
        stream=asyncio.StreamReader()
        seen=[]
        observe=tree.feedback
        def feedback(w,m,data):
            observe(w,m,data)
            seen.append(data["fps"])
        tree.feedback=feedback
        job=asyncio.create_task(tree.control(who,tree.hello("control",slots=0,view=True,limit=0),stream,None,None))
        def reply(fps):
            value=dict(limit=0,busy=False,broken=None,missing=[],fps=fps,kbps=0,audio=True,need=False,slow={})
            raw=json.dumps(value).encode()
            stream.feed_data(len(raw).to_bytes(4,"big")+raw)
        try:
            await asyncio.sleep(0)
            tree.refresh()
            old=await asyncio.wait_for(writes.get(),1)
            tree.source.rotate()
            tree.refresh()
            new=await asyncio.wait_for(writes.get(),1)
            self.assertGreater(new["epoch"],old["epoch"])
            self.assertNotEqual(new["key"],old["key"])
            self.assertNotIn("floor",new)
            tree.source.rotate()
            tree.refresh()
            reply(7)
            await asyncio.sleep(.035)
            self.assertEqual(seen,[7])
            self.assertTrue(writes.empty())
            reply(8)
            third=await asyncio.wait_for(writes.get(),1)
            self.assertEqual(third["epoch"],tree.source.epoch)
            self.assertEqual(seen,[7,8])
        finally:
            job.cancel()
            await asyncio.gather(job,return_exceptions=True)

    async def test_priority_cannot_grant_revoked_or_blind_member_a_key(self):
        for revoke in (True,False):
            tree=network()
            who=uid(1)
            tree.live.allowed={(who,1)}
            peer=tree.members[who]=member(2,False)
            tree.refresh()
            peer.priority.clear()
            tree.source.rotate()
            tree.refresh()
            self.assertTrue(peer.priority.is_set())
            writes=asyncio.Queue()
            async def output(writer,obj):writes.put_nowait(obj)
            tree.live.send=output
            reader=asyncio.StreamReader()
            if revoke:
                tree.revoke(set())
                with self.assertRaises(ValueError):
                    await asyncio.wait_for(tree.priority_reply(who,peer,reader,None),1)
                self.assertTrue(writes.empty())
            else:
                job=asyncio.create_task(tree.priority_reply(who,peer,reader,None))
                try:
                    notice=await asyncio.wait_for(writes.get(),1)
                    self.assertIsNone(notice["key"])
                    reader.feed_data(bytes(4))
                    with self.assertRaises(ValueError):await asyncio.wait_for(job,1)
                finally:
                    job.cancel()
                    await asyncio.gather(job,return_exceptions=True)

    async def test_pins_and_tickets(self):
        tree = network()
        child = uid(1)
        tree.members[child] = member()
        tree.refresh()
        token = tree.tokens[child]
        info = tree.hello("audio", ticket=token)
        for who, change in [(uid(2),{}), (child,{"ticket":uid(0)}),
                            (child,{"live":"other"}), (child,{"format":"1080p60"}),
                            (child,{"dist":0}), (child,{"extra":1})]:
            with self.assertRaises(ValueError):
                await tree.serve({"id":who}, {**info, **change}, None, None)
        with self.assertRaises(ValueError):
            await tree.serve({"id":uid(2)}, tree.hello("control",slots=2,view=True,limit=0),None,None)
        tree.live.allowed={(uid(2),1)}
        for slots, view in [(5, True), (True, True), (0, False)]:
            with self.assertRaises(ValueError):
                await tree.serve({"id":uid(2)}, tree.hello("control",slots=slots,view=view,limit=0),None,None)
        tree.lobby.route_current=lambda:False
        with self.assertRaises(ValueError):
            await tree.serve({"id":child}, info, None, None)

    def test_end_to_end(self):
        tree = network()
        tree.members = {uid(1):member(2, False), uid(2):member(), uid(3):member()}
        tree.refresh()
        source = tree.source
        self.assertIsNone(tree.members[uid(1)].config["key"])
        rx = dist.Receiver(tree.context, source.public, [0]*6)
        rx.install(source.epoch, source.key.hex())
        helper = dist.Receiver(tree.context, source.public, [0]*6)
        helper.install(source.epoch, None)
        record = source.seal(5, 0, False, b"private sound")
        fields = dist.HEADER.unpack_from(record)
        late = dist.Receiver(tree.context,source.public,source.numbers)
        late.install(source.epoch,source.key.hex())
        self.assertFalse(late.verify(record, fields))
        self.assertTrue(helper.verify(record, fields))
        self.assertNotIn(b"private sound",record)
        with self.assertRaises(ValueError):
            helper.open(record, fields)
        # Даже зритель с ключом просмотра не может выдать себя за источник.
        for change in (0, 10, dist.HEADER.size, -1):
            corrupted = bytearray(record)
            corrupted[change] ^= 1
            with self.assertRaises(InvalidSignature):
                rx.verify(bytes(corrupted), dist.HEADER.unpack_from(corrupted))
        other = dist.Receiver(tree.context+b"X", source.public, [0]*6)
        other.install(source.epoch, source.key.hex())
        with self.assertRaises(InvalidSignature):
            other.verify(record,fields)
        self.assertTrue(rx.verify(record,fields))
        self.assertEqual(rx.open(record,fields),b"private sound")
        with self.assertRaises(ValueError):
            rx.verify(record,fields)
        old = tree.members[uid(1)].config["children"][uid(2)][0]
        tree.revoke({(uid(1),1),(uid(3),1)})
        self.assertNotIn(uid(2), tree.members[uid(1)].config["children"])
        self.assertNotIn(old, str(tree.tokens))
        future = source.seal(5,0,False,b"future")
        with self.assertRaises(InvalidTag):
            rx.aead.decrypt(dist.struct.pack("!IQ",5,2), future[dist.HEADER.size:-64],
                            tree.context+future[:dist.HEADER.size])
        rx.install(source.epoch, source.key.hex())
        with self.assertRaises(ValueError):
            rx.install(1,None)

    def test_backpressure(self):
        edge = dist.Output(uid(1),1)
        for i in range(100):
            edge.enqueue(b"v"*65536,0,i%9==0)
            edge.enqueue(bytes([i]),5,False)
        self.assertLessEqual(edge.size,256*1024)
        self.assertLessEqual(len(edge.frames),12)
        self.assertGreater(edge.slow,time.monotonic())
        self.assertEqual(edge.audio.qsize(),8)
        self.assertEqual(edge.audio.get_nowait(),bytes([92]))
        edge.reset_video()
        edge.enqueue(b"delta",0,False)
        self.assertFalse(edge.frames)
        edge.enqueue(b"key",0,True)
        self.assertEqual(edge.frames[0],b"key")

    def test_unmatched_contacts(self):
        tree = network()
        tree.members = {uid(1):member(2), uid(2):member(), uid(3):member()}
        tree.refresh()
        helper = tree.members[uid(1)]
        unknown = uid(2)
        token = tree.tokens[unknown]
        wire = dist.assignment(helper.config)
        self.assertNotIn(unknown, json.dumps(wire))
        tree.lobby.known = {uid(1):None, uid(3):None}
        self.assertIsNone(tree.resolve(dist.reference(token, unknown), token))
        self.assertEqual(tree.resolve(dist.reference(token, uid(3)), token), uid(3))
        tree.feedback(uid(1),helper,dict(limit=0, busy=False, audio=True, broken=None,
            need=False, slow={}, missing=[token], fps=24, kbps=500))
        tree.refresh()
        self.assertEqual(tree.routes[unknown],tree.root)
        self.assertEqual(tree.routes[uid(3)],uid(1))
        self.assertNotEqual(token,tree.tokens[unknown])

    def test_throttle_one_branch(self):
        tree = network()
        tree.members = {uid(1):member(2), uid(2):member(), uid(3):member()}
        tree.refresh()
        edge = tree.outputs[uid(1)]
        tree.publish(0,0,True,b"old")
        self.assertTrue(edge.frames)
        edge.select(16)
        self.assertFalse(edge.frames)
        self.assertFalse(edge.ready.is_set())
        self.assertEqual(edge.size,0)
        tree.feedback(uid(1),tree.members[uid(1)],dict(limit=0,busy=False,audio=True,
            broken=None,need=False,slow={tree.tokens[uid(2)]:4},missing=[],fps=30,kbps=800))
        tree.refresh()
        self.assertEqual([m.config["quality"] for m in tree.members.values()],[0,4,0])
        self.assertEqual(tree.demand,{0,4})

    def test_capacity(self):
        tree = network()
        tree.members = {uid(i):member() for i in range(1,257)}
        tree.refresh()
        self.assertEqual(len(tree.outputs),4)
        self.assertEqual(tree.status()["relay"]["waiting"],252)
        tree.members[uid(1)].slots = 2
        tree.refresh()
        self.assertEqual(len(tree.routes),6)
        tree.avoid[uid(2),uid(1)]=time.monotonic()+5
        tree.refresh()
        self.assertEqual(tree.routes[uid(2)],tree.root)

    def test_parallel_capacity_on_replan(self):
        from random import Random
        g=Random(55009)
        trials=active=0
        for count in [1,2,3,4,5,8,11,24,128,256]:
            for _run in range(10):
                t=network()
                for i in range(1,count+1):
                    slots=g.choice([0,0,0,2,4])
                    node=t.members[uid(i)]=member(slots,not slots or bool(g.randrange(2)),g.randrange(5))
                    node.adaptive=True
                    node.parallel=not slots
                for _ in range(12):
                    t.refresh()
                    self.assertLessEqual(len(t.outputs)+len(t.reserved),dist.ROOTS)
                    for who,m in t.members.items():
                        config=m.config
                        self.assertLessEqual(len(config["children"])+len(config["warm"]),m.slots)
                        if who in t.twins:
                            parent,ticket=t.twins[who]
                            self.assertEqual(len({parent,t.routes[who],t.root}),3)
                            self.assertNotEqual(t.spares.get(who),parent)
                            self.assertEqual(t.routes[parent],t.root)
                            self.assertEqual(t.routes[t.routes[who]],t.root)
                            self.assertEqual(t.members[parent].config["children"][who],[ticket,1<<config["quality"]])
                            m.paired=ticket
                            active+=1
                        m.slots=g.randint(0,m.maximum)
                        m.grade=g.randrange(4)
                    trials+=1
        self.assertEqual(trials,1200)
        self.assertGreater(active,0)

    def test_many(self):
        tree = network()
        tree.members = {uid(i):member(4 if i<=80 else 0, True, i%5) for i in range(1,257)}
        tree.refresh()
        self.assertEqual(len(tree.routes),256)
        self.assertEqual(len(tree.outputs),4)
        self.assertEqual(len(tree.demand),3)
        depth={tree.root:0}
        for child,parent in tree.routes.items():
            depth[child]=1+depth[parent]
            self.assertLessEqual(depth[child],5)
        rx = {who:dist.Receiver(tree.context,tree.source.public,[0]*6) for who in tree.members}
        outs = {tree.root:tree.outputs}
        for who,m in tree.members.items():
            cfg = m.config
            rx[who].install(cfg["epoch"],cfg["key"])
            self.assertLessEqual(len(cfg["children"]),m.slots)
            wire = json.dumps(dist.assignment(cfg))
            self.assertNotIn(cfg["edge"][0], wire)
            self.assertLess(len(wire),4096)
            outs[who]={k:dist.Output(*v) for k,v in cfg["children"].items()}
        checked=delivered=0
        # Один пакет на качество, все переходы проверяют подлинность до отправки.
        for seq in range(4):
            for level in sorted(tree.demand | {dist.AUDIO}):
                payload=bytes([seq,level])*(60 if level==5 else 4096)
                tree.publish(level,seq,level!=5,payload)
                for who,parent in tree.routes.items():
                    edge=outs[parent][who]
                    audio=level==dist.AUDIO
                    if not audio and not (edge.mask & (1<<level)):
                        continue
                    packet=edge.audio.get_nowait() if audio else edge.frames.popleft()
                    if not audio:edge.size-=len(packet)
                    fields=dist.HEADER.unpack_from(packet)
                    self.assertTrue(rx[who].verify(packet,fields))
                    checked+=1
                    for branch in outs[who].values():
                        branch.enqueue(packet,level,not audio)
                    if audio or tree.members[who].config["quality"]==level:
                        self.assertEqual(rx[who].open(packet,fields),payload)
                        delivered+=1
        self.assertEqual(delivered,256*4*2)
        stats=dict(viewers=len(rx),direct=len(tree.outputs),depth=max(depth.values()),
                   layers=len(tree.demand),verified=checked,opened=delivered)
        tree.revoke({(uid(i),1) for i in range(5,257)})
        self.assertEqual(len(tree.routes),252)
        self.assertEqual(len(tree.outputs),4)
        print(json.dumps({**stats,"afterRemovingFirstFour":len(tree.routes)}),flush=True)



class Window:
    """Изолированный аналог локального бюджета быстрого профиля."""
    def __init__(self, token):
        self.token, self.anonymous, self.paused = token, False, False
        self.resources = SimpleNamespace(battery=None,draining=None,low=False,empty=False,
            hot=False,warm=False,tight_ram=False,economical=lambda:False,
            budget=dict(sent=0,received=0,limitMiB=0,month="2026-01",blocked=False))

    async def probe(self):
        return True

    async def require_budget(self,upload):
        if self.resources.budget["blocked"]:
            raise ValueError()

    def allows(self,upload):
        return not self.paused

    async def debit(self,amount,upload):
        if self.resources.budget["blocked"]:
            raise ValueError()
        self.resources.budget["sent" if upload else "received"] += amount


class Adaptive(unittest.IsolatedAsyncioTestCase):
    def pair(self):
        tree=network()
        tree.members={uid(1):member(2,False),uid(2):member(2,False),uid(3):member()}
        for m in tree.members.values():
            m.adaptive=True
        tree.members[uid(3)].parallel=True
        tree.refresh()
        return tree

    def test_alarm_scoped_to_authorized_live_reserve(self):
        tree=network()
        helper,child=uid(1),uid(2)
        tree.members={helper:member(2),child:member()}
        for m in tree.members.values():m.adaptive=True
        tree.refresh()
        spare=tree.reserved[child]
        token=tree.tokens[child]
        spare.tasks["audio"]=Mock()
        self.assertFalse(tree.signal_loss(child,spare,token))
        spare.tasks["video"]=Mock()
        self.assertFalse(tree.signal_loss(uid(9),spare,token))
        self.assertFalse(tree.signal_loss(child,spare,uid(9)))
        self.assertFalse(tree.signal_loss(child,dist.Reservation(spare.token),token))
        tree.lobby.route_current=lambda:False
        self.assertFalse(tree.signal_loss(child,spare,token))
        tree.lobby.route_current=lambda:True
        self.assertFalse(tree.urgent.is_set())
        self.assertTrue(tree.signal_loss(child,spare,token))
        self.assertFalse(tree.signal_loss(child,spare,token))
        self.assertEqual(tree.alarms,1)
        self.assertTrue(tree.urgent.is_set())
        tree.refresh()
        self.assertEqual(tree.tokens[child],spare.token)
        self.assertEqual(tree.routes[child],tree.root)
        self.assertFalse(tree.signal_loss(child,spare,token))
        self.assertNotIn(helper,tree.losses)

    def test_alarm_no_duplicate_no_parallel_no_legacy(self):
        tree=network()
        tree.alarm_capable=False
        tree.backup=[tree.root,uid(3)]
        tree.upstream=[uid(1),uid(2)]
        tree.early={"audio","video"}
        tree.primed={k:(Mock(),Mock()) for k in tree.early}
        w=tree.primed["audio"][1]
        tree.notify_loss(uid(2))
        tree.alarm_capable=True
        tree.notify_loss(uid(5))
        tree.second=[uid(4),uid(5)]
        tree.notify_loss(uid(2))
        tree.second=None
        w.write.assert_not_called()
        tree.notify_loss(uid(2))
        tree.notify_loss(uid(2))
        w.write.assert_called_once_with(b"F"+bytes.fromhex(uid(2)))
        self.assertEqual(tree.broken,uid(2))

    def test_retry_spare_bounded_and_reset(self):
        m=member()
        self.assertEqual([m.reserve_delay(i,True) for i in range(6)],[4,8,16,32,60,60])
        m.ready=uid(7)
        m.reserve_delay(10,False)
        m.reserve_delay(19,False)
        self.assertEqual(m.reserve_failures,5)
        m.reserve_delay(20,False)
        self.assertEqual(m.reserve_delay(21,True),4)

    def test_limit_survives_multiple_authenticated_bursts(self):
        quota=dist.AudioWindow()
        for i in range(100):
            quota.admit(i*.005)
        self.assertAlmostEqual(quota.remaining(.95),.05)
        with self.assertRaises(ValueError):
            quota.admit(.999)
        quota.admit(1.)
        with self.assertRaises(ValueError):
            quota.admit(1.)
        for i in range(1,100):
            quota.admit(1.+i*.005)
        self.assertEqual(len(quota.times),100)
        self.assertGreater(quota.remaining(1.999),0.)
        self.assertFalse(quota.remaining(2.))

    def test_playout_adjusts_to_measured_reserve(self):
        c=dist.PlayoutClock()
        c.standby_delay(.01)
        self.assertAlmostEqual(c.due("audio",0,0),.1)
        c.standby_delay(8)
        prior=.10
        for n in range(1,220):
            due=c.due("audio",n*.02,0)
            self.assertLessEqual(due-prior,.0211)
            prior=due
        self.assertAlmostEqual(c.floor,.26)
        c.standby_delay(0)
        self.assertAlmostEqual(c.floor,.08)

    def test_warmup_ends_on_ready_or_deadline(self):
        for ready,now in ((True,11),(False,31)):
            m=member()
            m.distant=True
            m.start_until=30
            m.warmup(10,True)
            self.assertEqual(m.quality.quality.level,4)
            m.quality.quality.level=2
            m.warmup(now,not ready)
            self.assertEqual(m.quality.quality.level,2)
            m.warmup(now+1,True)
            self.assertEqual(m.quality.quality.level,2)

    def test_separate_audio_burst_credits(self):
        net=network()
        net.upstream=[uid(1),uid(2)]
        net.second=[uid(3),uid(4)]
        net.retry_audio=8
        net.opening_audio[uid(4)]=1
        g=net.audio_recovery(uid(4),2)
        self.assertEqual(g.pause(2.,0,2.),0.)
        self.assertGreater(g.pause(2.4,100,2.),0.)
        self.assertEqual(g.pause(3.2,100,3.1),0.)

    def test_slow_audio_drift_does_not_depend_on_video_cadence(self):
        trend=dist.RouteTrend()
        for n in range(1,151):
            now=n*.0216
            trend.observe(now,(1,5,n,0,False,32))
            if n%4==0:
                trend.observe(now,(1,0,n//4,round(1000*now),False,300))
            if n<=85:self.assertFalse(trend.warning(now))
        self.assertTrue(trend.warning(now))
        self.assertFalse(trend.video.rising(now,.001))
        self.assertFalse(trend.warning(now+.6))

    def test_video_step_needs_space_in_bytes_and_no_sender_backlog(self):
        tree=network()
        tree.live.profiles=live.modes((1280,720,30))
        peer=uid(2)
        tree.members={peer:member()}
        tree.refresh()
        e=tree.outputs[peer]
        e.rtt,e.confirmed=1.2,100
        e.video_capacity=32*1024
        self.assertTrue(tree.can_raise_video(peer,4,100))
        self.assertFalse(tree.can_raise_video(peer,3,100))
        e.video_capacity=64*1024
        self.assertTrue(tree.can_raise_video(peer,3,100))
        for i in range(3):e.enqueue(tree.source.seal(0,i,i==0,b"frame"),0,i==0)
        self.assertFalse(tree.can_raise_video(peer,3,100))
        e.reset_video()
        self.assertFalse(tree.can_raise_video(peer,3,102))

    def test_video_step_must_fit_actual_return_time(self):
        tree=network()
        tree.live.profiles=live.modes((1280,720,30))
        peer,helper=uid(2),uid(1)
        tree.members={peer:member()}
        tree.refresh()
        e=tree.outputs[peer]
        e.video_capacity=32*1024
        e.rtt,e.confirmed=1.6,100
        self.assertTrue(tree.can_raise_video(peer,4,101))
        self.assertFalse(tree.can_raise_video(peer,3,101))
        self.assertFalse(tree.can_raise_video(peer,4,106))
        e.rtt,e.confirmed=.09,109
        self.assertTrue(tree.can_raise_video(peer,1,109))
        tree.members[helper]=member(2,False)
        tree.refresh()
        m=tree.members[helper]
        self.assertEqual(tree.routes[peer],helper)
        m.stripes={e.token:[255,70]}
        self.assertFalse(tree.can_raise_video(peer,3,108))
        m.stripes[tree.tokens[peer]]=[255,1900]
        self.assertFalse(tree.can_raise_video(peer,4,108))
        m.stripes[tree.tokens[peer]]=[255,100]
        self.assertTrue(tree.can_raise_video(peer,1,109))

    async def test_video_backpressure_before_next_ack_leaves_audio_intact(self):
        src=network().source
        peer=dist.Output(uid(1),4)
        reader=asyncio.StreamReader()
        writes=[]
        async def drain():pass
        writer=SimpleNamespace(write=writes.append,drain=drain)
        async def until(predicate):
            for _ in range(150):
                if predicate():return
                await asyncio.sleep(.005)
            self.fail("video sender did not reach expected state")
        job=asyncio.create_task(peer.send_media('video',reader,writer))
        try:
            peer.enqueue(src.seal(2,0,True,b'image'),2,True)
            await until(lambda:len(writes)==1)
            reader.feed_data(b'A')
            await until(lambda:peer.video_capacity)
            for n in range(1,11):
                peer.enqueue(src.seal(2,50*n,False,b'delta'),2,False)
            await until(lambda:peer.credit_wait is not None)
            self.assertFalse(peer.slow)
            peer.credit_wait-=.31
            peer.enqueue(src.seal(2,550,False,b'delta'),2,False)
            self.assertEqual(peer.cap,3)
            self.assertGreater(peer.slow,time.monotonic())
            self.assertLess(len(peer.frames),12)
            sound=src.seal(5,0,False,b'voice')
            peer.enqueue(sound,5,False)
            self.assertEqual(peer.audio.get_nowait(),sound)
            reader.feed_data(b'A'*6)
            await until(lambda:peer.credit_wait is None)
        finally:
            job.cancel()
            await asyncio.gather(job,return_exceptions=True)
        self.assertIsNone(peer.credit_wait)

    async def test_opus_coalescing_preserves_records_and_quota(self):
        src=network().source
        sounds=[bytes([i])*100 for i in range(5)]
        records=[src.seal(5,0,False,d) for d in sounds]
        for rtt,mirror,writes in ((.04,False,5),(.9,False,3),(0,True,3)):
            sent,charges=[],[]
            async def debit(amount,upload):
                self.assertTrue(upload)
                charges.append(amount)
                return True
            output=dist.Output(uid(1),0,SimpleNamespace(debit=debit))
            output.rtt,output.distant_audio=rtt,mirror
            for record in records:output.enqueue(record,5,False)
            async def drain():
                if output.audio.empty():output.close()
            writer=SimpleNamespace(write=sent.append,drain=drain)
            await asyncio.wait_for(output.send_media("audio",asyncio.StreamReader(),writer),1)
            self.assertEqual(len(sent),writes)
            self.assertEqual(charges,list(map(len,sent)))
            self.assertEqual(sent[0],records[0])
            self.assertEqual(b"".join(sent),b"".join(records))
            rx=dist.Receiver(src.context,src.public,[0]*6)
            rx.install(src.epoch,src.key.hex())
            decoded=[]
            for data in sent:
                while data:
                    fields=dist.HEADER.unpack_from(data)
                    size=dist.HEADER.size+80+fields[-1]
                    record,data=data[:size],data[size:]
                    self.assertTrue(rx.verify(record,fields))
                    decoded.append(rx.open(record,fields))
            self.assertEqual(decoded,sounds)

    async def test_coalesced_audio_cannot_pass_after_revocation(self):
        src=network().source
        output=dist.Output(uid(1),0)
        output.rtt=1
        sent=[]
        data=src.seal(5,0,False,b"audio")
        output.enqueue(data,5,False)
        output.enqueue(src.seal(5,0,False,b"next"),5,False)
        async def drain():pass
        writer=SimpleNamespace(write=sent.append,drain=drain)
        async def revoke(delay):
            self.assertLessEqual(delay,.025)
            output.close()
        with patch.object(dist.asyncio,'sleep',revoke),self.assertRaises(ValueError):
            await asyncio.wait_for(output.send_media("audio",asyncio.StreamReader(),writer),1)
        self.assertEqual(sent,[data])

    async def test_video_before_quality_command_is_presented_once(self):
        tree=network()
        tree.live.profiles=live.modes((1280,720,30))
        tree.live.track=vars(track)
        token=uid(2)
        tree.slots=0
        tree.upstream=[uid(1),token]
        tree.lobby.known={uid(1):None}
        tree.selected=0
        tree.rx=dist.Receiver(tree.context,tree.source.public,[0]*6)
        tree.rx.install(tree.source.epoch,tree.source.key.hex())
        tree.playout=Mock()
        key=b"\x10\x00\x00\x9d\x01\x2a"+dist.struct.pack("<HH",640,360)
        delta=b"\x11\x00\x00x"
        def show(part,picture,stamp,level,is_key):
            self.assertEqual((part,level),("video",2))
            if is_key:tree.need_key=False
        tree.playout.put.side_effect=show
        reader,writer=asyncio.StreamReader(),Mock()
        async def drain():pass
        writer.drain=drain
        tree.readers[token,"video"]=asyncio.current_task()
        for stamp,data in enumerate((key,delta)):
            reader.feed_data(tree.source.seal(2,stamp*67,stamp==0,data))
        reader.feed_eof()
        with self.assertRaises(asyncio.IncompleteReadError):
            await tree.receive("video",reader,writer)
        tree.playout.put.assert_not_called()
        self.assertEqual(tree.rx.last[2],2)
        update=dict(edge=[dist.reference(token,uid(1)),token],quality=2,children={},
                    key=tree.source.key.hex(),epoch=tree.source.epoch)
        tree.apply(update)
        tree.apply(update)
        self.assertEqual([x.args[1] for x in tree.playout.put.call_args_list],[key,delta])
        self.assertEqual(tree.rx.last[2],2)
        self.assertFalse(tree.pending_layer.frames)

    def test_short_rising_burst_does_not_spend_standby(self):
        trend=dist.RouteTrend()
        for n in range(1,51):
            now=n*.024
            trend.observe(now,(1,5,n,0,False,40))
            self.assertFalse(trend.warning(now))
        self.assertTrue(trend.audio.rising(now,.10))
        for _ in range(10):
            self.assertFalse(trend.warning(now+.2))
        for n in range(51,151):
            now=max(now,n*.02)
            trend.observe(now,(1,5,n,0,False,40))
            self.assertFalse(trend.warning(now))

    def test_recovery_cancels_pending_alarm_immediately(self):
        trend=dist.RouteTrend()
        for n in range(1,101):
            trend.observe(n*.024,(1,5,n,0,False,45))
        self.assertTrue(trend.warning(2.4))
        for n in range(101,121):
            trend.observe(2.4,(1,5,n,0,False,45))
        self.assertFalse(trend.warning(2.4))

    def test_healthy_viewer_resists_bitrate_reranking_until_slot_revoked(self):
        tree=network()
        a,b,c=uid(1),uid(2),uid(3)
        tree.members={a:member(2),b:member(2),c:member()}
        for m in tree.members.values():m.adaptive=True
        tree.refresh()
        old=tree.tokens[c]
        viewer=tree.members[c]
        viewer.hearing,viewer.fps,viewer.kbps=True,8,40
        viewer.ready=tree.tickets[c]
        tree.members[a].grade,tree.members[b].grade=0,3
        for _ in range(10):
            tree.refresh()
            self.assertEqual(tree.tokens[c],old)
            self.assertEqual(tree.routes[c],a)
        tree.consider(a,tree.members[a],[0,0])
        tree.refresh()
        self.assertEqual(tree.routes[c],b)
        self.assertNotEqual(tree.tokens[c],old)

    def test_root_is_not_a_departed_helper(self):
        root,a,b,c=map(uid,range(4))
        peers={a:member(2),b:member(2),c:member()}
        peers[a].grade,peers[b].grade=3,1
        self.assertEqual(dist.plan(root,peers,set(),{c:root},{c:b})[c],a)
        self.assertEqual(dist.plan(root,peers,{(c,root)},{c:root},{c:b})[c],b)

    def test_early_key_is_authenticated_bounded_and_scope_specific(self):
        tree=network()
        rx=dist.Receiver(tree.context,tree.source.public,[0]*6)
        rx.install(tree.source.epoch,tree.source.key.hex())
        pending=dist.PendingLayer()
        edge=[uid(1),uid(2)]
        def offer(n,key=False,size=12,invalid=False):
            record=tree.source.seal(2,n,key,b'x'*size)
            fields=dist.HEADER.unpack_from(record)
            last=rx.last[2]
            if invalid:record=record[:-1]+bytes([record[-1]^1])
            if rx.verify(record,fields):
                pending.keep(edge[1],record,fields,last,10+n*.01)
        with self.assertRaises(InvalidSignature):offer(0,True,invalid=True)
        self.assertFalse(pending.frames)
        offer(1,True)
        offer(2)
        frames=pending.take(edge,rx.epoch,2,10.2)
        self.assertEqual([rx.open(r,f) for r,f,_ in frames],[b'x'*12]*2)
        self.assertFalse(pending.take(edge,rx.epoch,2,10.2))
        for ticket,epoch,level,now in ((edge,rx.epoch,2,11),([uid(1),uid(3)],rx.epoch,2,10.2),
                                         (edge,rx.epoch+1,2,10.2),(edge,rx.epoch,3,10.2)):
            offer(3,True)
            self.assertFalse(pending.take(ticket,epoch,level,now))
        offer(4,True,80000)
        offer(5,False,80000)
        self.assertFalse(pending.frames)
        for n in range(9):offer(n,n==0)
        self.assertFalse(pending.frames)
        offer(1,True)
        tree.source.seal(2,2,False,b'gap')
        offer(3)
        self.assertFalse(pending.frames)

    def test_fresh_key_survives_first_promotion_only(self):
        src=network().source
        for age,epoch,expect in ((.05,src.epoch,True),(.25,src.epoch,False),(.01,src.epoch+1,False)):
            output=dist.Output(uid(1),1)
            with patch.object(dist.time,'monotonic',return_value=1):
                output.enqueue(src.seal(0,10,True,b'image'),0,True)
            with patch.object(dist.time,'monotonic',return_value=1+age):
                self.assertEqual(output.begin_video(epoch),expect)
                self.assertEqual(bool(output.frames),expect)
                self.assertFalse(output.begin_video(epoch))
                self.assertFalse(output.frames)

    def test_fresh_key_skips_only_stale_same_layer(self):
        src=network().source
        output=dist.Output(uid(1),3)
        for level,stamp,key in ((0,0,True),(1,0,True),(0,100,False),(0,300,True)):
            output.enqueue(src.seal(level,stamp,key,b'image'),level,key)
        self.assertEqual([(h[1],h[3]) for h in map(dist.HEADER.unpack_from,output.frames)],
                         [(1,0),(0,300)])
        self.assertEqual(output.size,sum(map(len,output.frames)))

    def test_arrival_trend_uses_drift_not_absolute_delay(self):
        for delay in (.02,1.8):
            trend=dist.RouteTrend()
            for n in range(1,270):
                t=n*.02
                now=t+delay+(.14 if n in (33,200) else 0)
                now=max(now,trend.audio.last or 0)
                trend.observe(now,(1,5,n,0,False,30))
                self.assertFalse(trend.warning(now))
        trend=dist.RouteTrend()
        for n in range(1,90):
            t=n*.02
            trend.observe(t*1.10,(1,5,n,0,False,30))
            trend.observe(t*1.10,(1,1,n,n*20,False,300))
        self.assertTrue(trend.warning(t*1.10))
        self.assertFalse(trend.warning(t*1.10+1))
        trend.observe(3,(1,5,90,0,False,0))
        self.assertFalse(trend.warning(3))

    def test_audio_only_video_only_and_idle(self):
        speech,silent,film=[dist.RouteTrend() for _ in range(3)]
        for n in range(1,101):
            speech.observe(n*.024,(1,5,n,0,False,45))
            silent.observe(n*.21,(1,5,n,0,False,0))
            film.observe(n*.052,(1,1,n,n*40,False,500))
        self.assertTrue(speech.warning(2.4))
        self.assertTrue(film.warning(5.2))
        self.assertFalse(silent.warning(21.))
        for n in range(101,201):
            speech.observe(.4+n*.02,(1,5,n,0,False,45))
        self.assertFalse(speech.warning(4.4))

    def test_video_can_lag_while_voice_is_healthy(self):
        trend=dist.RouteTrend()
        for n in range(1,111):
            trend.observe(n*.04,(1,1,n,n*30,False,300))
            trend.observe(n*.04,(1,5,2*n,0,False,40))
        self.assertTrue(trend.warning(4.4))
        self.assertFalse(trend.audio.rising(4.4,.001))

    def test_preempt_only_confirmed_reserve_and_current_ticket(self):
        tree=network()
        helper,watcher=uid(1),uid(2)
        tree.members={helper:member(2,False),watcher:member()}
        for m in tree.members.values():m.adaptive=True
        tree.refresh()
        m=tree.members[watcher]
        token=tree.tokens[watcher]
        spare=tree.tickets[watcher]
        def feedback(warn,ready):
            tree.feedback(watcher,m,dict(offer=[0,2],ready=ready,failed=None,
                rising=warn,busy=False,audio=True,broken=None,
                slow={},missing=[],need=False,limit=0,kbps=100,fps=22))
        for bad in ([False],[token,token],[uid(7),uid(8),uid(9)],None,token):
            with self.assertRaises(ValueError):feedback(bad,spare)
        for risk,ready in (([uid(9)],spare),([token],None),([token],uid(8))):
            feedback(risk,ready)
            tree.refresh()
            self.assertEqual(tree.tokens[watcher],token)
            self.assertEqual(tree.preventive,0)
        feedback([token],spare)
        tree.refresh()
        self.assertEqual(tree.routes[watcher],tree.root)
        self.assertEqual(tree.tokens[watcher],spare)
        self.assertEqual(tree.preventive,1)
        self.assertNotIn(helper,tree.losses)
        for _ in range(5):tree.refresh()
        self.assertEqual(tree.routes[watcher],tree.root)

    def test_preempt_one_or_both_paired_paths(self):
        for mode in ('primary','secondary','both','unready','cooldown'):
            tree=self.pair()
            who=uid(3)
            m=tree.members[who]
            main=tree.tokens[who]
            other,second=tree.twins[who]
            spare=tree.tickets[who]
            m.paired=second
            m.ready=spare if mode!='unready' else None
            if mode=='cooldown':m.hold_until=time.monotonic()+1
            m.warning={'primary':{main},'secondary':{second}}.get(mode,{main,second})
            tree.refresh()
            self.assertEqual(tree.preventive,int(mode not in ('unready','cooldown')))
            expected={'primary':second,'secondary':main,'both':spare}.get(mode,main)
            self.assertEqual(tree.tokens[who],expected)
            if mode=='primary':self.assertEqual(tree.routes[who],other)
            if mode=='both':self.assertEqual(tree.routes[who],tree.root)
            if mode in ('unready','cooldown'):self.assertIn(who,tree.twins)
            else:self.assertNotIn(who,tree.twins)

    def test_risk_is_scoped_to_live_authenticated_readers(self):
        net=network()
        net.slots=0
        net.predict=True
        net.upstream=[uid(1),uid(2)]
        net.backup=[net.root,uid(3)]
        net.trends={uid(2):Mock()}
        net.online={(uid(2),k):object() for k in ('audio','video')}
        self.assertFalse(net.risk(1))
        net.primed={'audio':1,'video':1}
        self.assertEqual(net.risk(1),[uid(2)])
        net.failed_spare=uid(3)
        self.assertFalse(net.risk(1))
        net.failed_spare=None
        net.predict=False
        self.assertFalse(net.risk(1))
        net.predict=True
        net.online.clear()
        self.assertFalse(net.risk(1))

    def test_video_share_favors_fast_link_and_keeps_coverage(self):
        plan=dist.VideoSplit((uid(1),uid(2)))
        initial=plan.choose(0,(255,100),(255,350))
        self.assertEqual(initial,(63,192))
        wider=plan.choose(5,(63,500),(192,50))
        self.assertEqual(wider,(63,240))
        self.assertEqual(plan.choose(6,(63,500),(192,50)),wider)
        self.assertEqual(plan.choose(7,(63,500),(240,50)),(15,240))
        for first in (63,15):
            self.assertEqual(first|240,255)
        self.assertEqual(plan.choose(10,(15,500),(240,50)),(15,252))
        self.assertEqual(plan.choose(11,(15,500),(252,50)),(3,252))
        self.assertEqual(plan.choose(12,(3,1),(252,5000)),(3,252))

        # Все переходы между долями при разном порядке подтверждений.
        for start in range(1,8):
            for target in range(1,8):
                for lagging in (0,1):
                    split=dist.VideoSplit((uid(1),uid(2)))
                    applied=list(split.choose(0,(255,8-start),(255,start)))
                    for now in range(4,24):
                        issued=split.choose(now,(applied[0],8-target),(applied[1],target))
                        for side in (1-lagging,lagging):
                            if side!=lagging or now%2:
                                applied[side]=issued[side]
                            self.assertEqual(applied[0]|applied[1],255)
                    self.assertEqual(applied[0].bit_count(),target)
                    self.assertFalse(applied[0]&applied[1])

    def test_only_confirmed_split_reduces_shared_upload(self):
        tree=self.pair()
        watcher=uid(3)
        parent=tree.routes[watcher]
        a=tree.tokens[watcher]
        other,b=tree.twins[watcher]
        m=tree.members[watcher]
        m.paired=b
        for p,t in [(parent,a),(other,b)]:
            tree.members[p].stripes={t:[255,100]}
        tree.refresh()
        self.assertFalse(tree.splits)  # прежний клиент
        m.stripes={}
        tree.refresh()
        self.assertEqual(tree.outputs[parent].layer_share[0],255)
        for p,t in [(parent,a),(other,b)]:
            tree.members[p].stripes={t:[tree.members[p].config["shares"][t],100]}
        tree.refresh()
        self.assertEqual(tree.outputs[parent].layer_share[0],15)
        self.assertEqual(tree.outputs[other].layer_share[0],240)
        tree.publish(0,0,True,b"key")
        for i in range(8):
            tree.publish(0,i,False,b"delta")
            tree.publish(5,i,False,b"audio")
        left,right=tree.outputs[parent],tree.outputs[other]
        self.assertEqual(list(left.audio._queue),list(right.audio._queue))
        self.assertEqual(left.audio.qsize(),8)
        self.assertEqual(len(left.frames),5)
        self.assertEqual(len(right.frames),5)
        self.assertEqual(set(left.frames)&set(right.frames),{left.frames[0]})
        self.assertEqual(len(set(left.frames)|set(right.frames)),9)
        self.assertGreater(left.video_skipped,0)
        tree.members[uid(4)]=member()
        tree.refresh()
        full=tree.routes[uid(4)]
        self.assertEqual(tree.outputs[full].layer_share[0],255)
        self.assertNotIn(tree.tokens[uid(4)],tree.members[full].config["shares"])
        tree.members[watcher].paired=None
        tree.refresh()
        self.assertFalse(tree.splits)
        self.assertTrue(all(e.layer_share[0]==255 for e in tree.outputs.values()))

    def test_reject_invalid_split_feedback(self):
        tree=self.pair()
        for row in ([0,1],[True,100],[255,0],[256,500],[2,5001],[1],{},None):
            m=tree.members[uid(1)]
            with self.assertRaises(ValueError):
                tree.feedback(uid(1),m,dict(offer=[2,2],ready=None,failed=None,
                    stripes={uid(6):row},busy=False,audio=False,broken=None,
                    slow={},missing=[],need=False,limit=0,kbps=0,fps=0))

    async def test_merge_authentication_order_and_bounds(self):
        tree=self.pair()
        rx=tree.rx=dist.Receiver(tree.context,tree.source.public,[0]*6)
        rx.install(tree.source.epoch,tree.source.key.hex())
        tree.selected=0
        frames=[]
        def show(record,fields,last,now):
            self.assertTrue(fields[2]==last+1 or fields[4])
            frames.append(rx.open(record,fields))
            tree.need_key=False
        tree.present=show
        def put(record,lane):
            fields=dist.HEADER.unpack_from(record)
            return rx.verify(record,fields,lane,defer=True) and tree.merge.accept(
                record,fields,time.monotonic())
        a,b=[0]*6,[0]*6
        stream=[tree.source.seal(0,i,i in (0,6,25),bytes([i])) for i in range(26)]
        self.assertTrue(put(stream[0],a))
        self.assertFalse(put(stream[0],b))
        self.assertTrue(put(stream[2],a))
        self.assertEqual(rx.last[0],1)
        with self.assertRaises(InvalidSignature):
            put(stream[1][:-1]+bytes([stream[1][-1]^1]),b)
        self.assertTrue(put(stream[1],b))
        self.assertEqual(frames,[bytes([i]) for i in range(3)])
        self.assertFalse(put(stream[2],b))
        self.assertEqual(tree.merge.reordered,1)
        self.assertIsNone(tree.merge.timer)
        put(stream[4],a)
        tree.merge.expire()
        self.assertTrue(tree.need_key)
        self.assertEqual(tree.merge.expired,1)
        put(stream[5],b)
        self.assertEqual(len(frames),3)
        put(stream[6],a)
        self.assertFalse(tree.need_key)
        for i in range(8,24):
            put(stream[i],a)
            self.assertLessEqual(len(tree.merge.pool),12)
        self.assertTrue(tree.need_key)
        put(stream[25],b)
        self.assertEqual(frames[-1],bytes([25]))
        self.assertFalse(tree.merge.pool)
        tree.merge.clear()

    def test_parallel_placement_and_revocation(self):
        tree=self.pair()
        who=uid(3)
        main=tree.routes[who]
        other,ticket=tree.twins[who]
        self.assertEqual({main,other},set(tree.outputs))
        self.assertEqual(tree.spares[who],tree.root)
        self.assertEqual(len({ticket,tree.tokens[who],tree.tickets[who]}),3)
        for i in (other,main):
            self.assertIsNone(tree.members[i].config["key"])
            self.assertIn(who,tree.members[i].config["children"])
        wire=dist.assignment(tree.members[who].config)
        for i in tree.members:
            self.assertNotIn(i,json.dumps(wire))
        tree.refresh()
        self.assertEqual(tree.twins[who],[other,ticket])
        tree.members[who].paired=ticket
        tree.forced=False
        del tree.members[main]
        tree.refresh()
        self.assertFalse(tree.forced)
        self.assertEqual((tree.routes[who],tree.tokens[who]),(other,ticket))
        self.assertFalse(tree.twins)
        self.assertEqual(tree.spares[who],tree.root)
        epoch=tree.source.epoch
        tree.revoke({(other,1)})
        self.assertGreater(tree.source.epoch,epoch)
        self.assertFalse(tree.outputs)
        self.assertNotIn(ticket,str(tree.members[other].config))

    def test_parallel_never_displaces_a_viewer(self):
        tree=self.pair()
        for i in (1,2):
            tree.members[uid(i)].slots=1
        tree.members[uid(4)]=member()
        tree.refresh()
        self.assertFalse(tree.twins)
        self.assertEqual({tree.routes[uid(i)] for i in (3,4)},set(tree.outputs))
        del tree.members[uid(4)]
        tree.avoid[uid(3),uid(2)]=time.monotonic()+10
        tree.refresh()
        self.assertFalse(tree.twins)
        tree.avoid.clear()
        tree.members[uid(3)].parallel=False
        tree.refresh()
        self.assertFalse(tree.twins)

    def test_parallel_strict_per_ticket(self):
        tree=self.pair()
        rx=dist.Receiver(tree.context,tree.source.public,[0]*6)
        rx.install(tree.source.epoch,tree.source.key.hex())
        a,b=[0]*6,[0]*6
        def verify(record,lane):
            return rx.verify(record,dist.HEADER.unpack_from(record),lane)
        one,two,three=[tree.source.seal(5,0,False,b"abc") for _ in range(3)]
        self.assertTrue(verify(one,a))
        self.assertTrue(verify(two,b))
        self.assertFalse(verify(two,a))
        with self.assertRaises(ValueError):verify(one,b)
        with self.assertRaises(ValueError):verify(two,a)
        self.assertTrue(verify(three,a))
        with self.assertRaises(InvalidSignature):verify(three[:-1]+bytes([three[-1]^1]),b)
        self.assertFalse(verify(three,b))
        self.assertEqual(rx.last[5],3)

    async def test_mirror_uses_separate_grant_and_expires(self):
        tree=network()
        helper,child=uid(1),uid(2)
        tree.members={helper:member(2),child:member()}
        for m in tree.members.values():m.adaptive=True
        m=tree.members[child]
        m.mirror=m.parallel=True
        tree.refresh()
        self.assertNotIn(child,tree.mirrors)
        m.ready=tree.tickets[child]
        tree.refresh()
        self.assertNotIn(child,tree.mirrors)  # Нет политики ведущего.
        budget=tree.mirror_budget
        budget.window=Window(tree.me)
        await budget.sample(time.monotonic())
        tree.refresh()
        edge=tree.mirrors[child]
        self.assertNotIn(edge.token,(m.ready,tree.tokens[child]))
        self.assertEqual(m.config["mirror"],edge.token)
        for who,part,token in [(child,"video",edge.token),(helper,"audio",edge.token),
                               (child,"audio",m.ready),(child,"audio",tree.tokens[child])]:
            with self.assertRaises(ValueError):
                await tree.serve({"id":who},tree.hello(part,ticket=token),None,None)
        tree.twins[child]=[helper,uid(7)]
        tree.assign_mirrors()
        self.assertTrue(edge.closed)
        self.assertFalse(tree.mirrors)
        tree.twins.clear()
        tree.refresh()
        self.assertNotEqual(tree.mirrors[child].token,edge.token)
        m.mirror=False
        tree.refresh()
        self.assertNotIn("mirror",m.config)
        self.assertFalse(tree.mirrors)
        m.mirror=True
        tree.refresh()
        self.assertIn(child,tree.mirrors)
        tree.revoke({(helper,1)})
        self.assertNotIn(child,tree.mirrors)

    async def test_mirror_upload_budget_and_profile(self):
        w=Window(uid(3))
        lobby=SimpleNamespace(me={"id":uid(3)},sync=SimpleNamespace(copies=SimpleNamespace(window=w)))
        budget=dist.Allowance(lobby,2,False,optional=True)
        now=time.monotonic()
        await budget.sample(now)
        self.assertTrue(await budget.debit(200,True))
        self.assertEqual(w.resources.budget["sent"],65536)
        for i,k in enumerate(("draining","low","warm","hot","tight_ram")):
            setattr(w.resources,k,True)
            await budget.sample(now+2+i*2)
            self.assertFalse(budget.allowed())
            setattr(w.resources,k,False)
        w.resources.budget.update(sendMiB=32)
        await budget.sample(now+12)
        self.assertFalse(budget.allowed())
        w.anonymous=True
        self.assertIsNone(dist.Allowance(lobby,2,False,optional=True).window)
        w.anonymous=False
        w.token=uid(4)
        self.assertIsNone(dist.Allowance(lobby,2,False,optional=True).window)

    async def test_parallel_requires_local_budget(self):
        w=Window(uid(3))
        lobby=SimpleNamespace(me={"id":uid(3)},sync=SimpleNamespace(copies=SimpleNamespace(window=w)))
        budget=dist.Allowance(lobby,1,True,download=True)
        now=time.monotonic()
        await budget.sample(now)
        self.assertTrue(await budget.debit(200,False))
        self.assertEqual(w.resources.budget["received"],65536)
        for i,k in enumerate(("draining","low","warm","hot","tight_ram")):
            setattr(w.resources,k,True)
            await budget.sample(now+2+i*2)
            self.assertFalse(budget.allowed())
            setattr(w.resources,k,False)
        w.resources.budget.update(receiveMiB=32)
        await budget.sample(now+12)
        self.assertFalse(budget.allowed())
        w.resources.budget.update(receiveMiB=100)
        await budget.sample(now+14)
        self.assertTrue(budget.allowed())
        w.paused=True
        self.assertFalse(await budget.debit(100,False))

    async def test_policy(self):
        w = Window(uid(1))
        lobby = SimpleNamespace(me={"id":uid(1)},sync=SimpleNamespace(copies=SimpleNamespace(window=w)))
        budget = dist.Allowance(lobby,4,True)
        g = w.resources
        now = time.monotonic()
        await budget.sample(now)
        self.assertEqual((budget.slots,budget.grade),(4,3))
        self.assertTrue(await budget.debit(1024, True))
        self.assertTrue(await budget.debit(1024, True))
        self.assertEqual(g.budget["sent"],65536)
        g.draining,g.battery=True,38
        await budget.sample(now+2)
        self.assertEqual(budget.slots,1)
        g.low = True
        await budget.sample(now+4)
        self.assertEqual((budget.slots,budget.reason),(0,"battery"))
        self.assertFalse(await budget.debit(42,True))
        g.draining,g.low=False,False
        g.budget.update(sendMiB=1,sent=900000)
        await budget.sample(now+6)
        self.assertEqual((budget.slots,budget.reason),(0,"traffic"))
        g.budget.update(sendMiB=128,sent=0)
        await budget.sample(now+8)
        self.assertEqual(budget.slots,4)
        w.paused=True
        self.assertFalse(await budget.debit(42,True))
        self.assertEqual(g.budget["sent"],0)
        w.anonymous=True
        denied=dist.Allowance(lobby,4,True)
        await denied.sample(now)
        self.assertFalse(denied.slots)
        w.anonymous,w.token=False,uid(2)
        self.assertIsNone(dist.Allowance(lobby,4,True).window)

    def test_confirmations_and_stability(self):
        a,b=dist.Delivery(),dist.Delivery()
        for i in range(20):
            a.ack(i/10,18000,.04)
            b.ack(i/10,2000,.2)
        self.assertGreater(a.score(2),b.score(2))
        a.failures.extend([2,3])
        self.assertLess(a.score(4),b.score(4))
        self.assertEqual(a.score(45),2)
        tree=network()
        tree.members={uid(1):member(2),uid(2):member(2),uid(3):member()}
        for m in tree.members.values():m.adaptive=True
        tree.members[uid(1)].grade,tree.members[uid(2)].grade=3,1
        tree.refresh()
        self.assertEqual(tree.routes[uid(3)],uid(1))
        self.assertEqual(tree.spares[uid(3)],uid(2))
        old=tree.tickets[uid(3)]
        tree.members[uid(3)].ready=old
        tree.consider(uid(1),tree.members[uid(1)],[0,0])
        tree.refresh()
        self.assertEqual(tree.routes[uid(3)],uid(2))
        self.assertEqual(tree.tokens[uid(3)],old)
        self.assertNotIn(uid(3),tree.members[uid(1)].config["children"])
        tree.consider(uid(1),tree.members[uid(1)],[2,3])
        self.assertEqual(tree.members[uid(1)].slots,0)
        with self.assertRaises(ValueError):
            tree.consider(uid(1),tree.members[uid(1)],[4,3])

    def test_rerank_live_offers(self):
        tree=network()
        fast,other,viewer_id=uid(2),uid(1),uid(3)
        tree.members={other:member(2),fast:member(2),viewer_id:member()}
        for m in tree.members.values():m.adaptive=True
        # Один зритель и два добровольца. Подтверждения получены
        # на том же интервале и влияют на выбор независимо от порядка входа.
        def report(name,size,delay,initial=False):
            sender=network()
            sender.allowance.slots,sender.allowance.grade=2,3
            now=time.monotonic()
            for i in range(21):
                sender.delivery.ack(now-2+i/10,size,delay)
            tree.consider(name,tree.members[name],sender.offer(),initial)
            return sender

        a=report(fast,18000,.04,True)
        b=report(other,7500,.09,True)
        tree.refresh()
        self.assertEqual(tree.routes[viewer_id],fast)
        self.assertEqual(tree.spares[viewer_id],other)
        ticket=tree.tickets[viewer_id]
        tree.members[viewer_id].ready=ticket
        # Падение на один класс не перестраивает действующую ветвь.
        report(fast,7500,.09)
        tree.refresh()
        self.assertEqual(tree.routes[viewer_id],fast)
        a.delivery.failures.extend([time.monotonic()]*2)
        tree.consider(fast,tree.members[fast],a.offer())
        tree.refresh()
        self.assertEqual(tree.routes[viewer_id],other)
        self.assertEqual(tree.tokens[viewer_id],ticket)
        self.assertEqual(tree.spares[viewer_id],tree.root)
        b.allowance.hold('traffic')
        tree.consider(other,tree.members[other],b.offer())
        tree.refresh()
        self.assertNotIn(other,tree.routes.values())
        self.assertNotIn(other,tree.spares.values())

    def test_kernel_rtt_and_optional_fields(self):
        raw=bytearray(148)
        for offset,n in [(68,650000),(100,7),(144,516)]:
            dist.struct.pack_into("=I",raw,offset,n)
        stream=Mock()
        read=stream.get_extra_info.return_value.getsockopt
        with patch.object(dist.sys,"platform","linux"), patch.object(dist.socket,"TCP_INFO",11,create=True):
            read.return_value=bytes(raw)
            self.assertEqual(dist.tcp_sample(stream),(.65,7,516))
            read.return_value=bytes(raw[:104])
            self.assertEqual(dist.tcp_sample(stream),(.65,7,0))
            read.return_value=bytes(raw[:68])
            self.assertIsNone(dist.tcp_sample(stream))
            read.side_effect=OSError()
            self.assertIsNone(dist.tcp_sample(stream))
        self.assertIsNone(dist.tcp_sample(None))

    def test_first_flight_remains_bounded_and_unconfirmed(self):
        for kernel,limit in [(None,3),((.02,0,0),3),((1.,0,0),10),((12.,0,0),16)]:
            f=dist.VideoCredit()
            f.tcp=kernel
            f.warmup()
            self.assertEqual(f.limit,limit)
            self.assertEqual(f.capacity,16384)
            f.sent(1.,15000)
            self.assertFalse(f.allows(2000))
            self.assertFalse(f.arrivals)
            self.assertIsNone(f.base)

    def test_pacing_per_stream_excludes_local_churn_and_long_gaps(self):
        f=dist.VideoCredit()
        f.last_frame=1.,4,2,100
        frame=(4,2,6,200,0,1800)
        self.assertFalse(f.pause(1.,frame))
        f.tcp=(.4,0,0)
        self.assertAlmostEqual(f.pause(1.,frame),.075)
        self.assertAlmostEqual(f.pause(1.05,frame),.025)
        self.assertFalse(f.pause(1.1,frame))
        self.assertFalse(f.pause(1.,(5,2,6,200,1,1000)))
        self.assertFalse(f.pause(1.,(4,3,6,200,1,1000)))
        self.assertFalse(f.pause(1.,(4,2,6,800,0,1000)))
        f.tcp=None
        f.sent(.4,100)
        f.ack(1.)
        self.assertAlmostEqual(f.pause(1.,(4,2,6,350,0,1000)),.09)
        self.assertFalse(dist.VideoCredit().pause(1.,frame))

    def test_sudden_ack_stall_beats_old_minimum_without_kernel_timing(self):
        f=dist.VideoCredit()
        f.sent(.01,500)
        f.ack(.03)
        f.sent(.1,500)
        f.ack(.64)
        self.assertLess(f.base,.025)
        f.last_frame=.64,1,0,20
        frame=(1,0,6,103,0,900)
        self.assertAlmostEqual(f.pause(.64,frame),.06225)
        f.sent(.64,500)
        f.ack(.66)
        self.assertAlmostEqual(f.pause(.66,frame),.04225)
        f.last_frame=1.8,1,0,20
        self.assertEqual(f.pause(1.8,frame),0.)

    async def test_paced_layer_switch_does_not_send_stale_frame(self):
        src=network().source
        peer=dist.Output(uid(1),4)
        reader=asyncio.StreamReader()
        writes=[]
        async def drain():pass
        writer=SimpleNamespace(write=writes.append,drain=drain)
        async def until(predicate):
            for _ in range(250):
                if predicate():return
                await asyncio.sleep(.002)
            self.fail("no progress")
        with patch.object(dist,"tcp_sample",return_value=(.85,0,0)):
            task=asyncio.create_task(peer.send_media("video",reader,writer))
            try:
                first=src.seal(2,0,True,b"first")
                peer.enqueue(first,2,True)
                peer.enqueue(src.seal(2,125,False,b"old"),2,False)
                await until(lambda:peer.flight and peer.flight.paced)
                reader.feed_data(b"A")
                await until(lambda:peer.confirmed)
                self.assertEqual(writes,[first])
                peer.select(8)
                fresh=src.seal(3,170,True,b"new")
                peer.enqueue(fresh,3,True)
                await until(lambda:len(writes)>1)
                self.assertEqual(writes,[first,fresh])
            finally:
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)
            self.assertIsNone(peer.flight)

    def test_delay_and_congestion(self):
        flight=dist.VideoCredit()
        with self.assertRaises(ValueError):flight.ack(0)
        flight.sent(0,1000)
        self.assertEqual(flight.ack(.7),(1000,.7,False))
        for i in range(24):
            self.assertTrue(flight.allows(1000))
            flight.sent(i*.02+1,1000)
        self.assertFalse(flight.allows(1))
        self.assertTrue(flight.ack(3)[2])
        self.assertFalse(flight.allows(96*1024))
        for i in range(23):flight.ack(3+i*.01)
        self.assertTrue(flight.allows(96*1024))
        self.assertEqual(flight.bytes,0)

    def test_buffer_only_for_distributed_playback(self):
        tree=network()
        self.assertIsNone(tree.playout)
        tree.live.host=False
        tree.live.owner=uid(2)
        helper=dist.Network(tree.live,viewer,live.layers,2,False,tree.live.active)
        self.assertIsNone(helper.playout)
        for slots in (0,2):
            watcher=dist.Network(tree.live,viewer,live.layers,slots,True,tree.live.active)
            self.assertIsNotNone(watcher.playout)
            self.assertFalse(watcher.playout.clock.extended)

    def test_late_routes_keep_cadence_through_one_second_burst(self):
        for kind,hz in (("audio",50),("video",12)):
            c=dist.PlayoutClock()
            c.extend(0,1.35)
            due=[]
            for n in range(5*hz):
                t=n/hz
                arrival=2.1 if 1<=t<2.1 else t
                due.append(c.due(kind,arrival,round(1000*t)))
            self.assertTrue(all(.96/hz<=b-a<=1.07/hz for a,b in zip(due,due[1:])))
            self.assertLessEqual(c.target,1.50)

    def test_two_distinct_stalls_grow_then_release_the_buffer(self):
        c=dist.PlayoutClock()
        c.initial_delay(.12)
        c.observe(1.,.55)
        c.observe(1.05,.51)
        self.assertFalse(c.extended)
        c.observe(4.,.54)
        self.assertTrue(c.extended)
        self.assertGreater(c.target,1.)
        initial=c.target
        c.due("audio",4,0)
        for i in range(1,301):
            c.due("audio",4+.020*i,0)
        self.assertAlmostEqual(c.target,initial)
        for i in range(301,3501):
            c.due("audio",4+.020*i,0)
        self.assertAlmostEqual(c.target,.08)
        self.assertLess(c.last["audio"][2]-74,.10)

    def test_quiet_audio_does_not_inflate_reserve(self):
        c=dist.PlayoutClock()
        for i in range(200):
            c.due("audio",i*.20,0,silence=True)
        self.assertFalse(c.extended)
        self.assertLessEqual(c.target,.10)

    def test_profile_bounds_shared_delay_before_and_after_upshift(self):
        c=dist.PlayoutClock()
        c.profile(12,88000)
        c.initial_delay(5)
        self.assertEqual(c.target,1.50)
        c.profile(30,1800000)
        self.assertLess(c.target,.8)
        c.observe(20,1.35)
        self.assertLess(c.target,.8)
        self.assertAlmostEqual(c.due("audio",22,0),c.due("video",22,1))
        c.profile(60,8000000)
        self.assertLess(c.target,.18)

    def test_video_read_waits_only_for_bounded_decoder_space(self):
        pl=dist.Playout(network())
        queue=pl.pending["video"]
        for i in range(25):
            queue.append((100+i*.03,99,b"v"*8192,i,0,False,0))
            pl.size["video"]+=8192
        self.assertEqual(pl.read_delay(32768,100),0)
        pl.clock.initial_delay(1)
        self.assertEqual(pl.read_delay(8192,100),0)
        self.assertAlmostEqual(pl.read_delay(32768,100),.062)
        self.assertEqual(pl.read_delay(96*1024,100),.24)
        self.assertEqual(pl.read_delay(32768,101),.001)
        self.assertEqual(len(queue),25)
        self.assertFalse(any(pl.drops.values()))

    async def test_long_viewer_queue_is_bounded_and_purged(self):
        tree=network()
        tree.live.muted=False
        tree.live.preview=viewer(0)
        tree.live.job=asyncio.create_task
        tree.live.connected=set()
        tree.upstream=[uid(5),uid(6)]
        pl=tree.playout=dist.Playout(tree)
        try:
            pl.clock.initial_delay(4.)
            for i in range(130):
                pl.put("audio",b"v"*220)
                pl.put("video",b"p"*3000,i*33,3,i%30==0)
            for part,count,limit in (("audio",88,16384),("video",96,256*1024)):
                q=pl.pending[part]
                self.assertLessEqual(len(q),count)
                self.assertLessEqual(pl.peak_bytes[part],limit)
                self.assertGreater(pl.drops[part],0)
                self.assertTrue(all(a[0]<b[0] for a,b in zip(q,list(q)[1:])))
            pl.discard("audio")
            self.assertFalse(pl.pending["audio"])
            tree.close()
            self.assertFalse(pl.work)
            self.assertFalse(pl.pending["video"])
            self.assertFalse(pl.clock.extended)
        finally:
            pl.clear()

    def test_adaptive_playout_clock(self):
        c=dist.PlayoutClock()
        self.assertAlmostEqual(c.due("audio",0,0),.10)
        due=[c.due("audio",.003,0) for _ in range(4)]
        self.assertTrue(all(.018<b-a<.022 for a,b in zip(due,due[1:])))
        c.due("audio",.35,0)
        self.assertAlmostEqual(c.target,.34)
        for i in range(1300):
            c.due("audio",.37+i*.02,0)
        self.assertAlmostEqual(c.target,.08)
        a=c.due("video",30,10)
        b=c.due("video",30,110)
        self.assertTrue(.096<b-a<.106)
        self.assertEqual(c.due("video",44,121),44)

    async def test_preserve_verified_audio_on_switch_and_cancel_on_exit(self):
        tree=network()
        tree.live.muted=False
        tree.live.preview=viewer(0)
        tree.live.job=asyncio.create_task
        tree.live.connected=set()
        tree.upstream=[uid(5),uid(6)]
        history=[]
        played=asyncio.Event()
        async def output(reader):
            while True:
                size=int.from_bytes(await reader.readexactly(2),"big")
                history.append(await reader.readexactly(size))
                if len(history)==2:
                    played.set()
        tree.live.play=output
        pl=tree.playout=dist.Playout(tree)
        try:
            pl.put("audio",b"old")
            pl.path+=1
            pl.put("audio",b"new")
            self.assertFalse(history)
            await asyncio.wait_for(played.wait(),2)
            self.assertEqual(history,[b"old",b"new"])
            self.assertEqual(pl.first["audio"][0],1)
            pl.put("audio",b"mute")
            pl.discard("audio")
            tree.live.muted=True
            pl.put("audio",b"forbidden")
            pl.put("video",b"picture",100,2,True)
            tree.close()
            await asyncio.sleep(.15)
            self.assertEqual(history,[b"old",b"new"])
            self.assertFalse(tree.live.preview.queue.frames)
            self.assertFalse(pl.work)
        finally:
            pl.clear()

    async def test_burst_does_not_break_video_chain(self):
        tree=network()
        tree.live.muted=False
        tree.live.preview=viewer(0)
        tree.live.job=asyncio.create_task
        pl=dist.Playout(tree)
        try:
            for i in range(10):
                pl.put("video",bytes([i]),100*i,3,i==0)
            for i in range(27):
                pl.put("audio",bytes([i]))
            for part,count in (("audio",27),("video",10)):
                q=pl.pending[part]
                self.assertEqual([x[2][0] for x in q],list(range(count)))
                self.assertEqual(pl.drops[part],0)
                self.assertTrue(all(b[0]>a[0] for a,b in zip(q,list(q)[1:])))
                self.assertLessEqual(q[-1][0]-time.monotonic(),.541)
            self.assertFalse(tree.need_key)
        finally:
            pl.clear()

    async def test_promotion_cannot_age_queued_video_past_deadline(self):
        tree=network()
        tree.live.preview=viewer(0)
        tree.live.job=asyncio.create_task
        pl=dist.Playout(tree)
        try:
            pl.clock.extend(0,1.5)
            with patch.object(dist,"time",SimpleNamespace(monotonic=lambda:now)):
                for i in range(3):
                    now=i*.10
                    pl.put("video",b"old",100*i,3,i==0)
                deadlines=[item[0] for item in pl.pending["video"]]
                now=1.1
                pl.path+=1
                pl.put("video",b"new",1500,3,True)
                q=list(pl.pending["video"])
                self.assertEqual(len(q),4)
                self.assertTrue(all(r[0]<=d for r,d in zip(q,deadlines)))
                self.assertTrue(all(r[0]-r[1]<=pl.clock.MAX_QUEUE for r in q))
                self.assertTrue(all(a[0]<b[0] for a,b in zip(q,q[1:])))
        finally:
            pl.clear()

    async def test_expired_chain_preserves_independent_reserve_frame(self):
        tree=network()
        tree.live.preview=viewer(0)
        tree.live.job=asyncio.create_task
        tree.upstream=[uid(5),uid(6)]
        pl=dist.Playout(tree)
        try:
            pl.clock.extend(0,1.5)
            with patch.object(dist,"time",SimpleNamespace(monotonic=lambda:now)):
                now=0.
                pl.put("video",b"old",0,3,True)
                now=.2
                pl.put("video",b"unusable",200,3,False)
                pl.path+=1
                now=.3
                pl.put("video",b"new",300,3,True)
                now=1.91
                await pl.work["video"]
            self.assertEqual(pl.drops["video"],2)
            self.assertEqual(pl.size["video"],0)
            self.assertEqual(tree.live.preview.queue.pop(),(300,b"new"))
            self.assertEqual(pl.first["video"][0],1)
            self.assertFalse(tree.need_key)
        finally:
            pl.clear()

    async def test_playout_bounds(self):
        tree=network()
        tree.live.muted=False
        tree.live.preview=viewer(0)
        tree.live.job=asyncio.create_task
        pl=dist.Playout(tree)
        try:
            for i in range(100):
                pl.put("audio",b"x"*1275)
            self.assertLessEqual(pl.size["audio"],16384)
            self.assertLessEqual(len(pl.pending["audio"]),28)
            self.assertTrue(pl.drops["audio"])
            for i in range(3):
                pl.put("video",b"v"*96000,i*30,0,i==0)
            self.assertTrue(tree.need_key)
            self.assertFalse(pl.pending["video"])
            self.assertTrue(pl.drops["video"])
        finally:
            pl.clear()

    async def test_new_reserve_needs_host_approval(self):
        tree=network()
        parent,child=uid(1),uid(2)
        tree.members={parent:member(2),child:member()}
        for m in tree.members.values():m.adaptive=True
        tree.refresh()
        ticket=tree.tickets[child]
        src=asyncio.StreamReader()
        dst=asyncio.StreamReader()
        tree.live.tasks=set()
        req=tree.hello("listen-audio",ticket=ticket)
        with self.assertRaises(ValueError):
            await tree.serve({"id":child},dict(req,ticket=uid(88)),src,Pipe(dst))
        job=asyncio.create_task(tree.serve({"id":child},req,src,Pipe(dst)))
        try:
            self.assertEqual(await asyncio.wait_for(dst.readexactly(1),1),b"R")
            tree.publish(5,0,False,b"secret")
            await asyncio.sleep(.02)
            self.assertFalse(dst._buffer)
            tree.revoke({(parent,1)})
            await asyncio.gather(job,return_exceptions=True)
            self.assertFalse(dst._buffer)
            self.assertNotIn(child,tree.outputs)
        finally:
            job.cancel()
            await asyncio.gather(job,return_exceptions=True)

    def test_burst_after_replacing_stalled_audio(self):
        tree=network()
        tree.upstream=[uid(5),uid(6)]
        tree.last_audio_at=2.
        primary=tree.audio_recovery(uid(6),3.3)
        second=tree.audio_recovery(uid(7),3.3)
        self.assertEqual(primary.pause(3.3,0,3.3),0.)
        self.assertEqual(second.pause(3.3,0,3.3),0.)
        self.assertEqual(second.pause(3.45,100,3.3),0.)
        self.assertAlmostEqual(primary.pause(3.45,100,3.3),.87)
        tree.retry_audio=primary.retry
        again=tree.audio_recovery(uid(6),4.4)
        self.assertEqual(again.pause(4.4,0,4.4),0.)
        self.assertEqual(again.pause(4.5,100,4.4),0.)

    def test_audio_burst_after_stall(self):
        guard = dist.AudioRecovery(0.)
        # Обычный всплеск без предшествующего простоя не получает отсрочку.
        self.assertEqual(guard.pause(.1,100,0.),0.)
        self.assertEqual(guard.pause(1.7,0,1.7),0.)
        self.assertEqual(guard.pause(1.9,99,1.7),0.)
        self.assertAlmostEqual(guard.pause(2.,100,1.7),.72)
        self.assertEqual(guard.pause(2.8,100,2.7),0.)
        self.assertEqual(guard.pause(3.6,100,3.55),0.)
        self.assertEqual(guard.pause(7.,100,5.),0.)
        self.assertGreater(guard.pause(7.5,100,7.),0.)

    def test_first_feedback_burst(self):
        flight=dist.VideoCredit()
        for i in range(16):
            self.assertTrue(flight.allows(3000))
            flight.sent(i*.06,3000)
        self.assertFalse(flight.allows(1))
        self.assertFalse(flight.congested(1,8,False))
        self.assertFalse(flight.congested(1.2,5,False))
        self.assertFalse(flight.congested(1.3,1,False))
        self.assertFalse(flight.congested(2,8,False))
        self.assertTrue(flight.congested(2.31,7,False))
        self.assertTrue(flight.congested(2.32,1,True))
        self.assertFalse(flight.congested(2.33,1,False))
        flight=dist.VideoCredit()
        flight.sent(0,55*1024)
        self.assertFalse(flight.allows(1025))

    def test_new_path_cannot_inherit_old_throughput(self):
        tree=network()
        helper,user=uid(1),uid(2)
        viewer=member()
        tree.members={helper:member(2),user:viewer}
        tree.refresh()
        self.assertEqual(tree.routes[user],helper)
        viewer.distant=True
        viewer.fps,viewer.kbps=30,1500
        q=viewer.quality.quality
        q.level=2
        q.last_change=q.last_pressure=time.monotonic()-20
        viewer.quality.healthy=q.last_change
        del tree.members[helper]
        tree.refresh()
        self.assertEqual(tree.routes[user],tree.root)
        self.assertEqual((viewer.fps,viewer.kbps),(0,0))
        self.assertEqual(viewer.config["quality"],2)

    def test_expiry_and_limits(self):
        tree=network()
        tree.members={uid(i):member(4 if i<=80 else 0) for i in range(1,257)}
        for m in tree.members.values():m.adaptive=True
        tree.refresh()
        self.assertEqual(len(tree.routes),256)
        self.assertTrue(tree.spares)
        self.assertLessEqual(len(tree.reserved)+len(tree.outputs),4)
        for who,m in tree.members.items():
            self.assertLessEqual(len(m.config['children'])+len(m.config['warm']),m.maximum)
            if who in tree.spares:
                self.assertNotEqual(tree.routes[who],tree.spares[who])
                self.assertNotIn(tree.spares[who],json.dumps(dist.assignment(m.config)))
        child,parent=next(iter(tree.spares.items()))
        tree.avoid[child,parent]=time.monotonic()+60
        tree.refresh()
        self.assertNotEqual(tree.spares.get(child),parent)
        tree.avoid[child,parent]=time.monotonic()-1
        tree.refresh()
        self.assertNotIn((child,parent),tree.avoid)
        tree.interrupted[child,parent]=time.monotonic()+40
        tree.consider(parent,tree.members[parent],[0,0])
        self.assertNotIn((child,parent),tree.interrupted)

    async def test_unresponsive_reserve(self):
        tree=network()
        reader,writer=asyncio.StreamReader(),Mock()
        token=uid(2)
        reader.feed_data(b"K")
        reader.feed_eof()
        tree.primed['video']=(reader,writer)
        with patch.object(dist,'RESERVE_INTERVAL',.001):
            task=asyncio.create_task(tree.monitor_spare('video',token))
            tree.preparing['video']=task
            await asyncio.wait_for(task,1)
        self.assertEqual(writer.write.call_count,2)
        self.assertEqual(tree.failed_spare,token)
        self.assertFalse(tree.primed)
        writer.close.assert_called_once()

    async def test_reserve_does_not_authorize_media(self):
        tree=network()
        parent,child=uid(1),uid(2)
        tree.members={parent:member(2),child:member()}
        for m in tree.members.values():m.adaptive=True
        tree.refresh()
        ticket=tree.tickets[child]
        self.assertIn(child,tree.reserved)
        self.assertNotIn(child,tree.outputs)
        for part in ("audio","video"):
            with self.assertRaises(ValueError):
                await tree.serve({"id":child},tree.hello(part,ticket=ticket),None,None)
        tree.revoke({(parent,1)})
        self.assertFalse(tree.reserved)
        with self.assertRaises(ValueError):
            await tree.serve({"id":child},tree.hello("ready-audio",ticket=ticket),None,None)


class Pipe:
    """Изолированный дуплекс. Таймеры, диспетчер и формат пакетов настоящие."""
    def __init__(self, reader):
        self.target = reader

    def write(self, data):
        if self.target.at_eof():
            raise ConnectionResetError()
        self.target.feed_data(data)

    async def drain(self):
        await asyncio.sleep(0)

    def close(self):
        self.target.feed_eof()


async def send(writer, obj):
    data = json.dumps(obj).encode()
    writer.write(len(data).to_bytes(4,"big")+data)
    await writer.drain()


class GuardTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.open = True
        self.spent = []
        self.permitted = True
        async def debit(n,upload):
            self.spent.append((n,upload))
            return self.permitted
        self.budget = SimpleNamespace(download=False,debit=debit)
        self.wire = [asyncio.StreamReader() for i in range(4)]
        self.first,self.second,self.partner,self.other = self.wire
        self.a = dist.ControlLink(self.first,Pipe(self.partner),send,self.budget,lambda:self.open)
        self.b = dist.ControlLink(self.partner,Pipe(self.first),send,
                                  SimpleNamespace(download=True,debit=debit),lambda:self.open)
        self.a.add(True,self.second,Pipe(self.other))
        self.b.add(True,self.other,Pipe(self.second))

    async def asyncTearDown(self):
        for link in (self.a,self.b):
            link.close()
        await asyncio.sleep(0)
        self.assertFalse(self.a.pending or self.b.pending)

    async def test_control_survives_either_socket(self):
        for i in range(2):
            await self.a.send({"n":i})
        self.assertEqual(await self.b.receive(),{"n":0})
        self.assertEqual(await self.b.receive(),{"n":1})
        self.assertEqual(sum(upload for n,upload in self.spent),2)
        self.first.feed_eof()
        await asyncio.sleep(.01)
        self.assertFalse(self.a.dual() or self.b.dual())
        self.assertFalse(self.a.closed or self.b.closed)
        await self.b.send({"answer":2})
        self.assertEqual(await self.a.receive(),{"answer":2})
        self.assertEqual(sum(upload for n,upload in self.spent),2)
        self.second.feed_eof()
        with self.assertRaises(ValueError):
            await asyncio.wait_for(self.a.receive(),.25)
        self.assertTrue(self.a.closed)

    async def test_late_copy_never_counts_as_new_feedback(self):
        for i in (1,2):
            body=json.dumps({"n":i}).encode()
            packet=len(body).to_bytes(4,"big")+body
            self.other.feed_data(i.to_bytes(8,"big")+packet)
            self.assertEqual(await self.b.receive(),{"n":i})
            self.partner.feed_data(packet)
        await asyncio.sleep(.01)
        self.assertFalse(self.b.pending or self.b.changed.is_set())
        self.assertEqual(self.b.received,2)

    async def test_slow_split_copy_is_skipped_without_losing_the_spare(self):
        self.b.split_route=True
        body=b"{}"
        frame=len(body).to_bytes(4,"big")+body
        for i in range(6):
            self.partner.feed_data(frame)
            self.assertEqual(await self.b.receive(),{})
        for i in range(1,7):
            self.other.feed_data(i.to_bytes(8,"big")+frame)
        await asyncio.sleep(.01)
        self.assertTrue(self.b.dual())
        self.assertEqual(self.b.received,6)
        self.assertFalse(self.b.pending or self.b.changed.is_set())
        self.partner.feed_eof()
        self.other.feed_data((7).to_bytes(8,"big")+frame)
        self.assertEqual(await self.b.receive(),{})
        self.assertEqual(self.b.received,7)

    async def test_split_stale_window_is_bounded(self):
        self.b.split_route=True
        self.b.received=10
        self.other.feed_data((1).to_bytes(8,"big")+b"\0\0\0\2{}")
        await asyncio.sleep(.01)
        self.assertEqual(set(self.b.writers),{False})
        self.assertFalse(self.b.pending or self.b.changed.is_set())

    async def test_invalid_length_or_skipped_reply_closes_both(self):
        self.other.feed_data((3).to_bytes(8,"big")+b"\0\0\0\2{}")
        self.first.feed_data((4097).to_bytes(4,"big"))
        await asyncio.sleep(.01)
        self.assertTrue(self.a.closed and self.b.closed)

    async def test_limit_removes_duplicate_only(self):
        self.permitted=False
        await self.a.send({"single":1})
        self.assertEqual(await self.b.receive(),{"single":1})
        self.assertEqual(set(self.a.writers),{False})
        with self.assertRaises(ValueError):
            self.a.add(True,self.second,Pipe(self.other))

    async def test_revocation_during_accounting_disallows_write(self):
        async def revoke(*args):
            self.open=False
            return True
        self.budget.debit=revoke
        with self.assertRaises(ValueError):await self.a.send({"epoch":5})
        self.assertFalse(self.b.pending)
        self.assertFalse(self.partner._buffer or self.other._buffer)

    async def test_control_ticket_scope(self):
        host=network()
        user=uid(2)
        host.live.allowed={(user,1)}
        peer=host.members[user]=member()
        peer.adaptive=True
        host.refresh()
        host.mirror_budget.allowed=lambda:True
        peer.link=self.a
        self.a.ticket=uid(111)
        packet=host.hello("guard",ticket=self.a.ticket)
        # Второй вход по тому же билету, чужое устройство, неверное
        # назначение и повторное использование для медиа запрещены.
        for who, change in [(user,{}),(uid(7),{}),(user,dict(part="audio"))]:
            with self.assertRaises(ValueError):
                await host.serve({"id":who},{**packet,**change},None,None)
        self.a.used=False
        for change in (dict(ticket=uid(112)),dict(live="expired")):
            with self.assertRaises(ValueError):
                await host.serve({"id":user},{**packet,**change},None,None)
        peer.view=False
        with self.assertRaises(ValueError):
            await host.serve({"id":user},packet,None,None)


class Simulation(unittest.TestCase):
    def test_control_and_media(self):
        asyncio.run(self.stream())

    def test_parallel_handoff(self):
        asyncio.run(self.stream(True))

    def test_loss_of_both_active_paths(self):
        asyncio.run(self.stream(True,both=True))

    def test_promote_before_either_relay_disconnects(self):
        asyncio.run(self.stream(True,ramp=True))

    async def stream(self,pair=False,both=False,ramp=False):
        total = 3 if pair else 256
        clients = {}
        tasks = set()
        audio = set()
        errors = []
        session = "c123456789012345:321"

        slow=None

        class Paced(asyncio.StreamReader):
            # Только чтение звука на первой ветви зрителя. Контрольные
            # сообщения, проверка подписей и вторая ветвь не меняются.
            next_at=0.
            voice=False

            async def readexactly(self,n):
                data=await super().readexactly(n)
                if self.voice and self.parent==slow and n==dist.HEADER.size:
                    now=time.monotonic()
                    self.next_at=max(self.next_at+.028,now)
                    await asyncio.sleep(self.next_at-now)
                return data

        async def connect(me, parent, _):
            upstream=asyncio.StreamReader()
            downstream=Paced() if ramp and me==uid(3) else asyncio.StreamReader()

            async def accept():
                sender = clients[parent]
                reply = Pipe(downstream)
                try:
                    info = await dist.message(upstream)
                    if ramp and me==uid(3):
                        downstream.parent=parent
                        downstream.voice=info["part"]=="audio"
                    await sender.network.serve({"id":me}, info, upstream, reply)
                except (ValueError, asyncio.IncompleteReadError, ConnectionError):
                    if not downstream.at_eof():
                        errors.append(parent)
                finally:
                    reply.close()
            job = asyncio.create_task(accept())
            tasks.add(job)
            job.add_done_callback(tasks.discard)
            return downstream, Pipe(upstream)

        async def play(reader, name):
            while True:
                n = int.from_bytes(await reader.readexactly(2),"big")
                if n:
                    self.assertEqual(await reader.readexactly(n), b"audio")
                    audio.add(name)

        async def wait_for(ok):
            async def check():
                while not ok():
                    await asyncio.sleep(.01)
            await asyncio.wait_for(check(),12)

        known = {uid(i):(uid(i),None) for i in range(total+1)}
        for i in range(total+1):
            name = uid(i)
            lobby = SimpleNamespace(known=known, me={"id":name}, guests=set(),
                route_current=lambda:True, signal_stream=lambda p,d,me=name:connect(me,p,d))
            lobby.sync = SimpleNamespace(copies=SimpleNamespace(window=Window(name)))
            endpoint = clients[name] = live.Live(lobby,vars(track),None,None,send)
            endpoint.host, endpoint.owner = not i,uid(0)
            endpoint.active, endpoint.source, endpoint.fmt = session, "screen","720p30"
            endpoint.profiles = live.modes(track.FORMATS[endpoint.fmt])
            endpoint.connected, endpoint.preview = set(), viewer(0)
            endpoint.limit, endpoint.busy, endpoint.silent, endpoint.muted = 0, False, True, False
            endpoint.play = lambda r,me=name:play(r,me)
            helper=0<i<=2 if pair else i<=80
            endpoint.network=dist.Network(endpoint,viewer,live.layers,4 if helper else 0,not(pair and helper),session)
        root = clients[uid(0)]
        root.allowed = {(uid(i),i) for i in range(1,total+1)}
        receivers = list(clients.values())[1:]
        # В опыте с 256 зрителями посылаем ровно один кадр каждой
        # ступени. Первый ответ может изменить ступень уже после открытия
        # сокета. Нужен план, учитывающий ответы всех участников.
        first_plan = False
        if not pair:
            replied = set()
            feedback, refresh = root.network.feedback, root.network.refresh
            def acknowledged(who, member, reply):
                feedback(who, member, reply)
                replied.add(who)
            def planned():
                nonlocal first_plan
                refresh()
                first_plan = len(replied)==total
            root.network.feedback = acknowledged
            root.network.refresh = planned
        try:
            for endpoint in clients.values():
                endpoint.network.start()
            # Два сокета могут открыться ещё со старым назначением. До
            # единственного кадра проверяем применение плана на обоих концах
            # каждого ребра, включая поколение ключа и маску слоёв.
            def ready(ep):
                net, host = ep.network, root.network
                who = net.me
                member = host.members.get(who)
                if not member or not member.config or not net.rx or not net.upstream:
                    return False
                parent, token = net.upstream
                if (not parent or net.rx.epoch != host.source.epoch or
                        host.routes.get(who) != parent or host.tokens.get(who) != token or
                        member.config["quality"] != net.selected or len(ep.connected) != 2):
                    return False
                edge = clients[parent].network.outputs.get(who)
                if edge is None or edge.token != token:
                    return False
                return ((parent == host.me or
                         host.members[parent].config["children"].get(who) == [token, edge.mask])
                        and all(p in edge.tasks and (token, p) in net.online
                                for p in ("audio", "video")))

            await wait_for(lambda:(pair or first_plan) and
                           all(len(ep.connected)==2 if pair else ready(ep) for ep in receivers))
            if pair:
                watcher=clients[uid(3)]
                net=watcher.network
                await wait_for(lambda:net.pair_ready() and root.network.members[uid(3)].paired and
                               len(net.online)==4 and len(net.primed)==2)
                saved=dict(net.readers)
                old=net.upstream[0]
                second=net.second
                for helper in receivers[:2]:
                    self.assertIsNone(helper.network.rx.aead)
                got=[]
                silence=asyncio.Event()
                original=net.playout.put
                def collect(part,data,*args):
                    # Во время ожидания сеть также передаёт пустые блоки тишины.
                    # Считаем только тестовую речь и изображения.
                    if data:
                        got.append(part)
                    elif part=="audio":
                        silence.set()
                    original(part,data,*args)
                net.playout.put=collect
                root.network.publish(5,0,False,b"")
                await asyncio.wait_for(silence.wait(),3)
                self.assertFalse(got)
                frame=b"\x10\x00\x00\x9d\x01\x2a"+dist.struct.pack("<HH",1280,720)+b"x"*4096
                root.network.publish(0,123,True,frame)
                root.network.publish(5,0,False,b"audio")
                await wait_for(lambda:net.late_bytes>4096 and audio)
                self.assertEqual(sorted(got),["audio","video"])
                self.assertGreater(net.parallel_bytes,4096)
                if ramp:
                    slow=old
                    start=time.monotonic()
                    sent=0
                    while time.monotonic()-start<6 and not net.handoffs:
                        # Забираем кадры, как клиент. Иначе переполнение
                        # очереди верно определяется как локальная нагрузка.
                        while watcher.preview.queue.frames:
                            watcher.preview.queue.pop()
                        if sent%5==0:
                            root.network.publish(0,200+sent*20,True,frame)
                        root.network.publish(5,0,False,b"audio")
                        sent+=1
                        await asyncio.sleep(max(0,start+.02*sent-time.monotonic()))
                    self.assertEqual(root.network.preventive,1)
                    self.assertEqual((net.handoffs,net.switches),(1,0))
                    self.assertEqual(net.upstream,second)
                    self.assertIsNone(net.second)
                    self.assertIn((uid(3),slow),root.network.avoid)
                    self.assertEqual(set(root.network.members),set(known)-{uid(0)})
                    for part in ("audio","video"):
                        self.assertIs(net.readers[second[1],part],saved[second[1],part])
                    await wait_for(lambda:got.count("audio")==sent+1 and got.count("video")==1+(sent+4)//5)
                    self.assertFalse(errors)
                    return
                clients[old].close()
                if both:
                    # В этом варианте обе активные ветви исчезают до того,
                    # как диспетчер сможет обработать первое отключение.
                    clients[second[0]].close()
                    await wait_for(lambda:net.switches==1 and not net.second)
                    self.assertEqual(net.upstream[0],root.network.me)
                    self.assertEqual(net.fast_switches,1)
                    self.assertFalse(set(saved).intersection(net.readers))
                else:
                    await wait_for(lambda:net.handoffs==1 and not net.second)
                    self.assertEqual(net.upstream,second)
                    for p in ("audio","video"):
                        self.assertIs(net.readers[second[1],p],saved[second[1],p])
                root.network.publish(0,456,True,frame)
                root.network.publish(5,0,False,b"audio")
                await wait_for(lambda:len(got)==4)
                self.assertEqual(sorted(got),["audio","audio","video","video"])
                self.assertEqual(net.switches,int(both))
                return
            self.assertEqual(len(root.network.outputs),4)
            self.assertEqual(len(root.network.members),total)
            self.assertLessEqual(root.network.source.epoch,3)
            # Как в захвате, выпускаем один кадр каждой реально заказанной
            # ступени. При задержке ответа часть зрителей выбирает другой слой.
            def publish_frames(stamp):
                frames={}
                for layer in root.network.demand:
                    size=root.profiles[layer][:2]
                    frame=b"\x10\x00\x00\x9d\x01\x2a"+dist.struct.pack("<HH",*size)+b"x"*4096
                    frames[layer]=frame
                    root.network.publish(layer,stamp,True,frame)
                return frames

            def check_frames(group,stamp,frames):
                for ep in group:
                    t,data=ep.preview.queue.pop()
                    self.assertEqual(t,stamp)
                    self.assertEqual(data,frames[ep.preview.level])

            first_frames=publish_frames(123)
            root.network.publish(5,0,False,b"audio")
            await wait_for(lambda:len(audio)==total and all(ep.preview.queue.frames for ep in receivers))
            check_frames(receivers,123,first_frames)
            self.assertFalse(errors)
            # Падение всех четырёх верхних ретрансляторов без выхода остальных.
            first = list(root.network.outputs)
            old_epoch = root.network.source.epoch
            for name in first:
                clients[name].close()
            survivors = [ep for ep in receivers if ep.active]
            await wait_for(lambda:len(root.network.members)==total-4 and
                all(ready(ep) for ep in survivors))
            self.assertGreater(root.network.source.epoch,old_epoch)
            self.assertTrue(set(first).isdisjoint(root.network.outputs))
            before = len(audio)
            audio.clear()
            last_frames=publish_frames(456)
            root.network.publish(5,0,False,b"audio")
            await wait_for(lambda:len(audio)==len(survivors) and all(ep.preview.queue.frames for ep in survivors))
            check_frames(survivors,456,last_frames)
            self.assertEqual(len(root.network.outputs),4)
            print(json.dumps(dict(liveSessions=total,clientAudio=before,
                                  clientVideo=total,rootBranches=len(root.network.outputs),
                                  afterFailure=len(audio),inMemory=True)),flush=True)
        finally:
            jobs=list(tasks)
            for endpoint in clients.values():
                jobs.extend(endpoint.tasks)
                endpoint.close()
            for job in jobs:
                job.cancel()
            _, pending = await asyncio.wait(jobs, timeout=3)
            for job in pending:
                job.cancel()
            await asyncio.gather(*jobs,return_exceptions=True)
            self.assertFalse(pending, "После выхода остались задачи раздачи")


if __name__=="__main__":
    unittest.main()
