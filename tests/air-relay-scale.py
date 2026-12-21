"""Проверка дерева в памяти. Сеть и декодирование проверяет verify-live-channel.py --relay."""
from pathlib import Path
import asyncio
import json
import sys
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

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


class Security(unittest.IsolatedAsyncioTestCase):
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


class Simulation(unittest.TestCase):
    def test_control_and_media(self):
        asyncio.run(self.stream())

    async def stream(self):
        total = 256
        clients = {}
        tasks = set()
        audio = set()
        errors = []
        session = "c123456789012345:321"

        async def connect(me, parent, _):
            upstream, downstream = asyncio.StreamReader(), asyncio.StreamReader()

            async def accept():
                sender = clients[parent]
                reply = Pipe(downstream)
                try:
                    info = await dist.message(upstream)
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
            endpoint = clients[name] = live.Live(lobby,vars(track),None,None,send)
            endpoint.host, endpoint.owner = not i,uid(0)
            endpoint.active, endpoint.source, endpoint.fmt = session, "screen","720p30"
            endpoint.profiles = live.modes(track.FORMATS[endpoint.fmt])
            endpoint.connected, endpoint.preview = set(), viewer(0)
            endpoint.limit, endpoint.busy, endpoint.silent = 0, False, True
            endpoint.play = lambda r,me=name:play(r,me)
            endpoint.network=dist.Network(endpoint,viewer,live.layers,4 if i<=80 else 0,True,session)
        root = clients[uid(0)]
        root.allowed = {(uid(i),i) for i in range(1,total+1)}
        receivers = list(clients.values())[1:]
        try:
            for endpoint in clients.values():
                endpoint.network.start()
            await wait_for(lambda:all(len(ep.connected)==2 for ep in receivers))
            self.assertEqual(len(root.network.outputs),4)
            self.assertEqual(len(root.network.members),total)
            self.assertLessEqual(root.network.source.epoch,3)
            # Синтетический заголовок VP8. Декодер работает в проверке на ВМ.
            frame=b"\x10\x00\x00\x9d\x01\x2a"+dist.struct.pack("<HH",1280,720)+b"x"*4096
            root.network.publish(0,123,True,frame)
            root.network.publish(5,0,False,b"audio")
            await wait_for(lambda:len(audio)==total and all(ep.preview.queue.frames for ep in receivers))
            self.assertTrue(all(ep.preview.queue.pop()==(123,frame) for ep in receivers))
            self.assertFalse(errors)
            # Падение всех четырёх верхних ретрансляторов без выхода остальных.
            first = list(root.network.outputs)
            old_epoch = root.network.source.epoch
            for name in first:
                clients[name].close()
            survivors = [ep for ep in receivers if ep.active]
            await wait_for(lambda:len(root.network.members)==total-4 and
                all(ep.network.rx and ep.network.rx.epoch==root.network.source.epoch
                    and ep.network.upstream and ep.network.upstream[0]==root.network.routes[ep.network.me]
                    and len(ep.connected)==2 for ep in survivors))
            self.assertGreater(root.network.source.epoch,old_epoch)
            self.assertTrue(set(first).isdisjoint(root.network.outputs))
            before = len(audio)
            audio.clear()
            root.network.publish(0,456,True,frame)
            root.network.publish(5,0,False,b"audio")
            await wait_for(lambda:len(audio)==len(survivors) and all(ep.preview.queue.frames for ep in survivors))
            self.assertTrue(all(ep.preview.queue.pop()==(456,frame) for ep in survivors))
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
