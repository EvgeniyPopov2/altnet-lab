"""Инварианты общего реестра без сети и без доступа к реальным ключам."""
import asyncio
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"browser/tor-browser/linux"))
from name_witness import Witness, grant, initialize, public
from network_names import AUTO, REQUEST, ROTATED, CLAIM, Network, hashed, name_hash, query, signed, text
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


class Local:
    def __init__(self, peers):
        self.peers = peers
        self.offline = set()

    async def call(self, key, request):
        if key in self.offline:
            raise ConnectionError
        return self.peers[key].handle(request, int(time.time()))


@unittest.skipUnless(sys.platform.startswith("linux"), "Служба проверяющего требует права файлов Linux")
class TestNetworkNames(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.paths = [Path(tmp.name)/str(i) for i in range(6)]
        self.rows = [dict(**initialize(p), host=f"200::{i+1}", port=18999, onion="a"*55+chr(97+i)+".onion")
                     for i, p in enumerate(self.paths)]
        self.net = Network(dict(version=2, members=self.rows))
        self.w = [Witness(p, self.net) for p in self.paths]
        self.addCleanup(lambda: [w.close() for w in self.w])
        self.client = Local({w.key:w for w in self.w})
        self.key = Ed25519PrivateKey.generate()
        self.owner = hashed("profile")
        self.mark = name_hash("evgeniy")
        self.now = int(time.time())
        self.ticket = self.request()

    def request(self, **args):
        return signed(self.key, CLAIM, dict(dict(net=self.net.root,owner=self.owner,name=self.mark,
                                                  device=public(self.key),until=self.now+800),**args))

    def allow(self):
        for p in self.paths:
            grant(p, self.net, self.owner, public(self.key), self.now)

    def call(self, name="evgeniy", ticket=None):
        return asyncio.run(query(self.net, self.client, name, ticket))

    def test_quorum_after_outage(self):
        self.allow()
        ordered = sorted(self.net.keys,key=lambda k:hashed(self.mark+k))
        self.client.offline = set(ordered[:3])
        self.assertEqual(self.call(ticket=self.ticket)["state"], "pending")
        self.client.offline = set(ordered[:2])
        result = self.call(ticket=self.ticket)
        self.assertEqual((len(result["votes"]),result["reserves"]), (4,2))
        self.assertTrue(all(not self.net.ballot(t)["until"] for t in result["votes"]))
        self.assertEqual(self.call()["state"], "confirmed")
        self.assertEqual(self.call("another",self.request(name=name_hash("another")))["state"],"used")

    def test_admission_bound_to_key_and_identity(self):
        self.assertEqual(self.call(ticket=self.ticket)["state"],"denied")
        self.allow()
        self.assertEqual(self.call(ticket=self.request(owner=hashed("other")))["state"],"denied")
        self.key = Ed25519PrivateKey.generate()
        self.assertEqual(self.call(ticket=self.request())["state"],"denied")
        for bad in [self.request(until=self.now-1), self.request(net=hashed("other")),self.request(name=hashed("other"))]:
            with self.assertRaises(ValueError):
                self.call(ticket=bad)
        with self.assertRaises(ValueError):
            grant(self.paths[0],self.net,self.owner,public(self.key),self.now)

    def test_wrong_or_repeated_ballot(self):
        self.allow()
        v = self.w[0].handle(dict(op="request",ticket=self.ticket),self.now)["votes"][0]
        with self.assertRaises(ValueError):
            self.w[1].handle(dict(op="commit",ticket=self.ticket,proof=[v]*4),self.now)
        with self.assertRaises(Exception):
            self.net.ballot(v[:-8]+"abcdef12")
        with self.assertRaises(ValueError):
            self.w[1].handle(dict(op="sync",source=self.w[0].key,after=0),self.now)
        self.assertFalse(any(w.page(0) for w in self.w))

    def test_rebuild_after_corrupt_index_and_replay(self):
        self.allow()
        self.assertEqual(self.call(ticket=self.ticket)["state"],"confirmed")
        self.w[0].close()
        (self.paths[0]/"replica.sqlite").write_bytes(b"corrupt")
        self.w[0] = Witness(self.paths[0], self.net)
        for w in self.w[1:]:
            self.w[0].absorb(w.key,w.page(0))
        self.assertEqual(len(self.w[0].answer(self.mark)),4)
        donor = next(w for w in self.w[1:] if w.page(0))
        with self.assertRaises(ValueError):
            self.w[0].absorb(donor.key,donor.page(0))

    def test_never_reinitialize_guard(self):
        self.w[0].close()
        (self.paths[0]/"guard.sqlite").rename(self.paths[0]/"lost")
        with self.assertRaises(ValueError):
            Witness(self.paths[0],self.net)
        with self.assertRaises(FileExistsError):
            initialize(self.paths[0])

    def test_rolled_back_guard_fails_closed(self):
        self.allow()
        self.assertEqual(self.call(ticket=self.ticket)["state"],"confirmed")
        i=next(i for i,w in enumerate(self.w) if w.page(0))
        w=self.w[i]
        with w.db:
            w.db.execute("DELETE FROM log")
        w.close()
        with self.assertRaises(ValueError):
            Witness(self.paths[i],self.net)

    def test_mass_registration_limits(self):
        path = self.paths[0]
        self.allow()
        with self.assertRaises(sqlite3.IntegrityError):
            grant(path, self.net, hashed("duplicate"), public(self.key), self.now)
        for i in range(31):
            grant(path, self.net, hashed(str(i)), public(Ed25519PrivateKey.generate()), self.now)
        with self.assertRaises(ValueError):
            grant(path, self.net, hashed("overflow"), public(Ed25519PrivateKey.generate()), self.now)
        grant(path, self.net, hashed("next"), public(Ed25519PrivateKey.generate()), self.now+86401)
        for w in self.w:
            late = self.request(until=self.now+172801+600)
            self.assertEqual(w.handle(dict(op="request",ticket=late),self.now+172801)["state"],"denied")

    def test_partition_race_and_rejoin(self):
        self.allow()
        first = self.ticket
        self.key = Ed25519PrivateKey.generate()
        self.owner = hashed("competitor")
        self.allow()
        second = self.request()
        for ticket, offline in [(first,self.net.keys[:3]),(second,self.net.keys[3:])]:
            self.client.offline = set(offline)
            self.assertEqual(self.call(ticket=ticket)["state"],"pending")
        self.client.offline.clear()
        self.assertEqual(self.call(ticket=second)["state"],"pending")
        self.assertFalse(any(w.page(0) for w in self.w))
        # После истечения временных блокировок одна заявка собирает четыре подписи.
        future = self.now+901
        request = self.request(until=future+600)
        ready = [w.handle(dict(op="request",ticket=request),future)["votes"][0] for w in self.w[:4]]
        for w in self.w[:4]:
            w.handle(dict(op="commit",ticket=request,proof=ready),future)
        result = self.call()
        self.assertEqual(result["state"], "confirmed")
        self.assertEqual({self.net.ballot(v)["owner"] for v in result["votes"]},{self.owner})

    def test_retry_uses_the_same_ticket_without_duplicate_votes(self):
        self.allow()
        counts = {}
        original = self.client.call

        async def unstable(key, request):
            self.assertEqual(request["ticket"], self.ticket)
            counter = key, request["op"]
            counts[counter] = counts.get(counter, 0) + 1
            if counts[counter] == 1:
                raise ConnectionError
            return await original(key, request)

        self.client.call = unstable
        self.assertEqual(self.call(ticket=self.ticket)["state"],"confirmed")
        self.assertEqual(max(counts.values()),2)
        self.assertTrue(all(len(w.page(0)) <= 1 for w in self.w))

    def test_interrupted_owner_can_resume_but_not_switch_names(self):
        self.allow()
        w = self.w[0]
        self.assertEqual(w.handle(dict(op="request",ticket=self.ticket),self.now)["state"],"ready")
        self.assertEqual(w.handle(dict(op="request",ticket=self.request(name=name_hash("other"))),self.now)["state"],"busy")
        newer = self.request(until=self.now+805)
        self.assertEqual(w.handle(dict(op="request",ticket=newer),self.now+5)["state"],"ready")
        self.assertEqual(w.handle(dict(op="request",ticket=self.ticket),self.now+5)["state"],"busy")
        self.assertEqual(self.call(ticket=newer)["state"],"confirmed")

    def test_bad_endpoint_or_duplicate_seat(self):
        for update in (dict(host="::1"),dict(host="127.0.0.1"),dict(onion="example.com"),
                       dict(key=self.rows[0]["key"]),dict(tls=self.rows[0]["tls"])):
            with self.assertRaises(ValueError):
                Network(dict(version=2,members=self.rows[:-1]+[{**self.rows[-1],**update}]))


@unittest.skipUnless(sys.platform.startswith("linux"), "Служба проверяющего требует права файлов Linux")
class TestAutoNames(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.paths = [Path(tmp.name)/str(i) for i in range(8)]
        self.rows = [dict(**initialize(p), host=f"200::{i+1}", port=17916, onion="a"*55+chr(97+i)+".onion")
                     for i,p in enumerate(self.paths)]
        self.net = Network(dict(version=3, period=60, members=self.rows))
        self.w = [Witness(p, self.net) for p in self.paths]
        self.addCleanup(lambda: [w.close() for w in self.w])
        self.client = Local({w.key:w for w in self.w})
        self.now = int(time.time())
        self.root, self.device = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()

    def ticket(self, name="arctic", root=None, device=None, now=None, **changes):
        root, device = root or self.root, device or self.device
        cert = dict(root=public(root),device=public(device))
        owner = hashed(text(dict(crv="Ed25519",kty="OKP",x=cert["root"])))
        claim = dict(net=self.net.root, name=name_hash(name), owner=owner, device=public(device),
                     until=(now or self.now)+800, authority=signed(root,AUTO,cert))
        claim.update(changes)
        return signed(device, REQUEST, claim)

    def grow(self, extra=2):
        paths = [self.paths[0].parent/str(i+8) for i in range(extra)]
        rows = [dict(**initialize(p), host=f"200::{i+9}", port=17916, onion="b"*55+chr(97+i)+".onion")
                for i,p in enumerate(paths)]
        self.config = dict(version=3, period=60, members=self.rows, candidates=rows)
        for w in self.w:
            w.close()
        self.paths.extend(paths)
        self.w = [Witness(p, Network(self.config)) for p in self.paths]
        self.client.peers = {w.key:w for w in self.w}
        self.assertEqual(self.net.root, self.w[0].net.root)

    def sync(self):
        for w in self.w:
            for origin in self.w:
                w.absorb(origin.key, origin.page(w.cursor(origin.key)))

    def poll(self, now, offline=()):
        live = [w for w in self.w if w not in offline and w.key not in w.net.retired]
        reports = {w.key:w.monitor(hashed("sample")) for w in live}
        for w in live:
            w.evaluate(reports, now)

    def handover(self, old, start=0):
        for t in range(start, start+32, 2):
            self.poll(t, [old])
        leader = next(w for w in self.w if old.key in w.net.retired)
        step = list(leader.net.steps.values())[-1]
        for w in self.w:
            if old.key not in w.net.retired:
                w.install(step)
        self.poll(start+34, [old])
        return step

    def test_quorum_enroll_and_two_replacements(self):
        self.grow()
        result = asyncio.run(query(self.net,self.client,"arctic",self.ticket()))
        self.sync()
        for t in range(0,12,2):
            self.poll(t)
        self.assertTrue(all(len(w.ready)==2 for w in self.w[:8]))
        for w in self.w[8:]:
            self.assertEqual(w.handle(dict(op="request",ticket=self.ticket("other",Ed25519PrivateKey.generate(),
                             Ed25519PrivateKey.generate())),self.now)["state"],"standby")
        old = next(w for w in self.w if w.page(0))
        first = self.handover(old,12)
        self.client.offline.add(old.key)
        guest = self.ticket("second",Ed25519PrivateKey.generate(),Ed25519PrivateKey.generate())
        newer = asyncio.run(query(self.net,self.client,"second",guest))
        self.assertEqual(len(newer["trail"]),1)
        self.assertEqual(len(newer["votes"]),5)
        self.sync()
        other = next(w for w in self.w[:8] if w != old and w.page(0))
        self.handover(other,50)
        self.client.offline.add(other.key)
        cold = Network(dict(version=3,period=60,members=self.rows))
        chain = self.w[-1].handle(dict(op="get",name=name_hash("arctic")),self.now)
        self.assertEqual(len(chain["moves"]),2)
        self.assertLess(len(text(chain)),32768)
        for name, saved in [("arctic", result), ("second", newer)]:
            answer = asyncio.run(query(cold,self.client,name))
            self.assertEqual(len(answer["trail"]),2)
            self.assertEqual(cold.ballot(answer["votes"][0])["owner"],cold.ballot(saved["votes"][0])["owner"])
        self.assertEqual(asyncio.run(query(cold,self.client,"third",self.ticket("third")))["state"],"used")
        self.assertTrue(first["row"]["key"] in cold.keys)
        self.assertNotIn(old.key,cold.keys)

    def test_quorum_distribution_and_persistent_discovery(self):
        self.grow(1)
        for t in range(0,14,2):
            self.poll(t)
        issuer = self.w[0]
        entry = issuer.recommend([])
        self.assertIsNone(issuer.recommend([entry["row"]["key"]]))
        config = dict(version=3,period=60,members=self.rows)
        # Отдельный узел стартует только с исходным составом.
        self.w[1].close()
        with sqlite3.connect(self.paths[1]/"guard.sqlite") as db:
            db.execute("DELETE FROM reserve")
        self.w[1] = reader = Witness(self.paths[1],Network(config))
        for bad in [dict(row=dict(entry["row"],host="200::99")),
                    dict(signatures=entry["signatures"][:1]*5),dict(signatures=entry["signatures"][:4])]:
            with self.assertRaises((ValueError,InvalidSignature)):
                reader.learn(dict(entry,**bad))
        self.assertEqual(len(reader.net.members),8)
        reader.learn(entry)
        self.assertNotIn(entry["row"]["key"],reader.net.keys)
        reader.close()
        self.w[1] = reader = Witness(self.paths[1],Network(config))
        self.assertEqual(reader.recommend([]),entry)
        self.assertEqual(reader.net.candidates(),[entry["row"]["key"]])

    def test_two_independent_nominations_required(self):
        self.grow(1)
        for t in range(0,8,2):
            self.poll(t)
        reader = self.w[4]
        reader.close()
        self.w[4] = reader = Witness(self.paths[4],Network(dict(version=3,period=60,members=self.rows)))
        a,b = self.w[:2]
        first,second = a.introductions([]),b.introductions([])
        self.assertEqual(len(first),1)
        reader.discover({a.key:dict(introductions=first),b.key:dict(introductions=first)})
        self.assertFalse(reader.net.candidates())
        bad = dict(second[0], row=dict(second[0]["row"], port=20000))
        reader.discover({a.key:dict(introductions=first),b.key:dict(introductions=[bad])})
        self.assertFalse(reader.net.candidates())
        reader.discover({a.key:dict(introductions=first),b.key:dict(introductions=second)})
        self.assertEqual(reader.net.candidates(),[self.w[8].key])
        self.assertFalse(reader.ready)
        self.assertEqual(reader.introductions([]),[])
        for t in range(8,20,2):
            self.poll(t)
        self.assertEqual(reader.ready,{self.w[8].key})
        reader.close()
        self.w[4] = reader = Witness(self.paths[4],Network(dict(version=3,period=60,members=self.rows)))
        self.assertEqual(reader.ready,{self.w[8].key})
        self.assertEqual(reader.introductions([]),[])

    def test_ranking_penalizes_stale_replica_and_flapping(self):
        self.grow()
        weak, strong = sorted(self.w[8:],key=lambda w:w.key)
        old = self.w[1]
        for t in range(0,16,2):
            self.poll(t,[old])
        # Небольшой сбой кандидата с первым ключом. Второй участник стабильнее.
        self.poll(16,[old,weak])
        for t in range(18,34,2):
            self.poll(t,[old])
        # В живой службе кандидат получает сертификат перехода через опрос.
        issuer = self.w[0]
        self.assertIn(old.key,issuer.net.retired)
        transition = issuer.net.steps[self.net.root]
        self.assertEqual(transition["row"]["key"],strong.key)
        strong.install(transition)
        self.assertIn(old.key,strong.net.retired)
        self.assertIn(strong.key,strong.net.keys)
        self.assertNotIn(weak.key,strong.net.keys)

    def test_service_history_persists_without_profile_ratings(self):
        self.grow(1)
        reader = self.w[0]
        candidate = self.w[8].key
        snapshot = reader.checkpoint()[0]
        for _ in range(5):
            reader.observe({candidate:{"snapshot":hashed("fork")}},snapshot)
        reader.close()
        self.w[0] = reader = Witness(self.paths[0],Network(self.config))
        for _ in range(4):
            reader.observe({candidate:{"snapshot":snapshot}},snapshot)
        self.assertNotIn(candidate,reader.ratings)
        for _ in range(12):
            reader.observe({candidate:{"snapshot":snapshot}},snapshot)
        self.assertEqual(reader.ratings[candidate],100)
        for _ in range(3):
            reader.observe({},snapshot)
        self.assertNotIn(candidate,reader.ratings)
        self.assertEqual(len(reader.db.execute("SELECT history FROM reliability").fetchone()[0]),12)

    def test_secure_entry_refresh_and_export_after_full_turnover(self):
        from network_names import client_network, refresh_entries
        import copy
        self.grow(8)
        cached = None
        first = asyncio.run(query(self.net,self.client,"arctic",self.ticket()))
        self.sync()
        config = dict(version=3,period=60,members=self.rows)
        original = set(self.net.keys)
        for i, old in enumerate(self.w[:8]):
            self.handover(old, 42*i)
            self.client.offline.add(old.key)
            if i==3:
                cached = self.w[-1].net.trail()
        latest = self.w[-1].net
        self.assertFalse(original.intersection(latest.keys))
        self.assertEqual(len(latest.steps),8)
        rebuilt=client_network(latest.publication(),cached)
        self.assertEqual(rebuilt.view,latest.view)
        self.assertEqual(client_network(config,latest.trail()).keys,latest.keys)
        via_cache=client_network(config,cached)
        self.assertEqual(asyncio.run(query(via_cache,self.client,"arctic"))["state"],"confirmed")
        self.assertEqual(via_cache.view,latest.view)
        class Hints(Local):
            profile="fast"
            async def call(self,key,request):
                assert set(request)=={"op","view"} and request["op"]=="entrances"
                return await super().call(key,request)
        cold=client_network(dict(config,candidates=self.config["candidates"][:1]))
        asyncio.run(refresh_entries(cold,Hints(self.client.peers)))
        self.assertEqual(cold.view,latest.view)
        old_vote=cold.ballot(first["votes"][0])
        self.assertIn(old_vote["witness"],original)
        for damage in ("pin","signatures","row","old"):
            chain=copy.deepcopy(latest.trail())
            if damage=="row":
                chain[-1][damage]["port"]+=1
            elif damage=="signatures":
                chain[-1][damage].pop()
            else:
                chain[-1][damage]=hashed("alien")
            before=via_cache.view
            with self.assertRaises((ValueError,InvalidSignature)):
                via_cache.resume(chain)
            self.assertEqual(via_cache.view,before)

        # Чистый диск, первоначальные службы недоступны, только новый выпуск.
        from name_witness import service_network
        path = self.paths[0].parent/"joining"
        row = dict(**initialize(path), host="200::99", port=17916, onion="e"*56+".onion")
        config = dict(latest.publication(), candidates=[row])
        provider, now = self.w[-1], self.now
        class Archive:
            async def call(self, key, msg):
                assert key == provider.key and msg["op"] == "receipts"
                return provider.handle(msg, now, True)
        class Truncated:
            async def call(self, key, msg):
                return []
        class Duplicate(Archive):
            async def call(self, key, msg):
                batch = copy.deepcopy(await super().call(key, msg))
                batch[0][1] = batch[0][0]
                return batch
        empty = Witness(path, service_network(config))
        try:
            self.assertEqual(empty.net.view, latest.root)
            first_step = next(iter(latest.steps.values()))
            for peer in (Truncated(), Duplicate()):
                with self.assertRaises(ValueError):
                    asyncio.run(empty.catch_up(peer, provider.key, first_step))
                self.assertEqual(empty.net.view, latest.root)
            with self.assertRaises(ValueError):
                provider.handle(dict(op="receipts", version=latest.root, offset=0), now)
            for step in latest.steps.values():
                asyncio.run(empty.catch_up(Archive(), provider.key, step))
            self.assertEqual(empty.net.view, latest.view)
            self.assertNotIn(empty.key, empty.net.keys)
        finally:
            empty.close()
        again = Witness(path, service_network(config))
        self.addCleanup(again.close)
        self.assertEqual(again.net.view, latest.view)
        self.assertEqual(len(again.answer(name_hash("arctic"))), 5)
        self.assertEqual(again.receipt_page(latest.root, 0), provider.receipt_page(latest.root, 0))

    def test_paginated_history_and_checkpoint_boundary(self):
        from unittest.mock import patch
        from name_witness import service_network
        from network_names import client_network, LOCAL_LIMIT, LIMIT, CHECKPOINT_SIZE
        self.grow(CHECKPOINT_SIZE)
        # Пять регистраций пересекают границу страницы и окно выдачи допусков.
        for i in range(5):
            now = self.now + 301*(i//4)
            with patch("time.time", return_value=now):
                name = f"winter{i}"
                ticket = self.ticket(name, Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate(), now)
                self.assertEqual(asyncio.run(query(self.net, self.client, name, ticket))["state"], "confirmed")
        self.sync()
        provider = self.w[-1]
        step = self.handover(self.w[0])
        path = self.paths[0].parent/"spare"
        row = dict(**initialize(path), host="200::99", port=17916, onion="c"*56+".onion")
        config = dict(provider.net.publication(), candidates=[row])
        newcomer = Witness(path, service_network(config))
        self.addCleanup(newcomer.close)
        sizes = []
        class Receipts:
            async def call(self, key, msg):
                page = provider.handle(msg, 0, True)
                sizes.append((msg["offset"], len(page)))
                assert len(text(page)) < LIMIT
                return page
        asyncio.run(newcomer.catch_up(Receipts(), provider.key, step))
        self.assertEqual(sizes, [(0, 4), (4, 1)])
        self.assertEqual(len(newcomer.saved), 5)
        for i in range(1, CHECKPOINT_SIZE):
            old = next(w for w in self.w if w.key in provider.net.keys)
            self.handover(old, 42*i)
        release = provider.net.publication()
        self.assertLess(len(text(release)), LOCAL_LIMIT)
        current = client_network(release)
        self.assertEqual(len(current.steps), CHECKPOINT_SIZE)
        self.assertFalse(set(self.net.keys).intersection(current.keys))
        self.client.offline.update(current.retired)
        reply = asyncio.run(query(current, self.client, "winter4"))
        self.assertEqual(len(reply["votes"]), 5)
        self.assertLess(len(text(reply)), LOCAL_LIMIT)
        # Размер локальной истории не повышает лимит отдельного сетевого ответа.
        answer = provider.handle(dict(op="entrances", view=self.net.root), self.now)
        self.assertLess(len(text(answer)), LIMIT)
        self.assertTrue(0 < len(answer["moves"]) <= CHECKPOINT_SIZE)
        # Маленькие сертификаты могут поместиться в одну страницу. Принудительно
        # сужаем окно и проверяем продолжение через единственный новый адрес.
        from network_names import refresh_entries
        seed = release["checkpoints"][0]["proof"][-1]["row"]
        cold = Network(dict(version=3, period=60, members=self.rows, candidates=[seed]))
        pages = []
        class SingleSeed:
            profile = "fast"
            async def call(self, key, msg):
                assert key == seed["key"] and set(msg) == {"op", "view"}
                page = provider.handle(msg, 0)
                assert len(text(page)) < 8192
                pages.append(msg["view"])
                return page
        with patch("name_witness.LIMIT", 8192):
            asyncio.run(refresh_entries(cold, SingleSeed()))
        self.assertGreater(len(pages), 1)
        self.assertEqual(len(set(pages)), len(pages))
        self.assertEqual(cold.view, current.view)

    def test_large_legacy_archive_and_interrupted_upgrade(self):
        from unittest.mock import patch
        from name_witness import pack, read_archive, snapshot_hash
        from network_names import HANDOVER, transition
        self.grow(1)
        w = self.w[-1]
        net, db = w.net, w.db
        voters = net.keys[:5]
        pairs = {}
        for i in range(1,258):
            name, owner = name_hash(f"account{i}"), hashed(f"owner{i}")
            votes = [signed(self.client.peers[k].signer, ROTATED,
                            dict(witness=k, net=net.view, name=name, owner=owner, until=0, seq=i, epoch=7))
                     for k in voters]
            pairs[name] = (owner,votes)
        snapshot = snapshot_hash(pairs)
        old, row = net.keys[7], net.members[w.key]
        head = transition(net.view,old,row,snapshot)
        signatures = [signed(self.client.peers[k].signer,HANDOVER,dict(witness=k,change=head)) for k in voters]
        step = dict(old=old,row=row,snapshot=snapshot,signatures=signatures)
        with db:
            db.execute("DROP TABLE archive_tip")
            db.execute("PRAGMA user_version=1")
            db.execute("INSERT INTO changes VALUES(1,?)",(text(step),))
            db.executemany("INSERT INTO saved VALUES(?,?,?)",((k,v[0],text(v[1])) for k,v in pairs.items()))
        count = 0
        def interrupted(value):
            nonlocal count
            count += 1
            if count == 128:
                raise OSError("Имитируем сбой записи")
            return pack(value)
        with self.assertRaises(OSError), patch("name_witness.pack",interrupted), db:
            db.execute("BEGIN IMMEDIATE")
            read_archive(db,Network(self.config),upgrade=True)
        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],1)
        self.assertEqual(db.execute("SELECT count(*) FROM saved WHERE typeof(proof)='text'").fetchone()[0],257)
        self.assertEqual(db.execute("SELECT step FROM changes").fetchone()[0],text(step))
        for _ in range(2):
            w.close()
            self.w[-1] = w = Witness(self.paths[-1],Network(self.config))
            self.assertEqual(w.net.view, head)
            self.assertEqual(w.saved, pairs)
            self.assertEqual(sum(len(w.receipt_page(net.root,i)) for i in range(0,257,4)),257)

    def test_partial_archive_and_compact_catchup(self):
        from network_names import LIMIT, expand_receipt
        from name_witness import service_network
        from unittest.mock import patch
        self.grow(1)
        for i in range(9):
            now = self.now + 301*(i//4)
            with patch("time.time", return_value=now):
                ticket = self.ticket(f"store{i}",Ed25519PrivateKey.generate(),Ed25519PrivateKey.generate(),now)
                self.assertEqual(asyncio.run(query(self.net,self.client,f"store{i}",ticket))["state"],"confirmed")
        self.sync()
        provider = self.w[-1]
        step = self.handover(self.w[0])
        path = self.paths[0].parent/"joining"
        row = dict(**initialize(path),host="200::99",port=17916,onion="g"*56+".onion")
        config = dict(provider.net.publication(),candidates=[row])
        newcomer = Witness(path,service_network(config))
        self.addCleanup(newcomer.close)
        request = dict(op="receipts",version=self.net.root,offset=0,compact=1)
        with self.assertRaises(ValueError):
            provider.handle(request,0)
        data = provider.handle(request,0,True)
        self.assertFalse(data["more"])
        self.assertEqual(len(data["batch"]),9)
        self.assertLess(len(text(data)),LIMIT)
        for item in data["batch"]:
            self.assertEqual(expand_receipt(newcomer.net,self.net.root,item),provider.saved[item[0]][1])
        class Peer:
            def __init__(self,result):
                self.result = result
            async def call(self, key, job):
                return self.result
        import copy
        for bad in ("owner","skip","duplicate","signature","empty","slot"):
            page = copy.deepcopy(data)
            batch = page["batch"]
            if bad=="owner": batch[0][1] = hashed("fake")
            if bad=="skip": batch.pop()
            if bad=="duplicate": batch[1] = batch[0]
            if bad=="signature": batch[0][2][0][-1] = batch[0][2][1][-1]
            if bad=="empty": page = dict(batch=[],more=True)
            if bad=="slot": batch[0][2][0][0] = -1
            with self.assertRaises((ValueError,InvalidSignature)):
                asyncio.run(newcomer.catch_up(Peer(page),provider.key,step))
            self.assertEqual(newcomer.net.root,newcomer.net.view)
            self.assertEqual(newcomer.db.execute("SELECT count(*) FROM saved").fetchone()[0],0)
        asyncio.run(newcomer.catch_up(Peer(data),provider.key,step))
        self.assertEqual(newcomer.saved,provider.saved)

    def test_batch_does_not_change_trust_or_leak_owner(self):
        from network_names import refresh_entries, LIMIT
        import copy
        self.grow(2)
        self.handover(self.w[0])
        self.handover(self.w[1],42)
        provider = self.w[-1]
        message = dict(op="entrances",view=self.net.root,compact=1)
        batch = provider.handle(message,0)
        self.assertEqual(len(batch["series"]),2)
        self.assertLess(len(text(batch)),LIMIT)
        self.assertLess(len(text(batch)),len(text(provider.handle(dict(op="entrances",view=self.net.root),0))))
        class Peer:
            profile="fast"
            async def call(self,key,job):
                assert set(job)=={"op","view"} and job["op"]=="entrances"
                return payload
        for damage in ("signature","skip","old","slot","pin","order","extra",None):
            cold = Network(self.config)
            payload = copy.deepcopy(batch)
            moves = payload["series"]
            if damage=="signature": moves[-1][-1][0]=moves[-1][-1][1]
            if damage=="skip": moves.pop(0)
            if damage=="old": moves[0][0]=False
            if damage=="slot": moves[1][-1][1][0]=-1
            if damage=="pin": moves[-1][1]["port"]+=1
            if damage=="order": moves.reverse()
            if damage=="extra": payload["moves"]=[]
            asyncio.run(refresh_entries(cold,Peer()))
            self.assertEqual(cold.view,cold.root if damage else provider.net.view)
        for w in self.w:
            if w.net.view == provider.net.view:
                self.assertEqual(w.db.execute("SELECT count(*) FROM reserve WHERE view<>?",(w.net.view,)).fetchone()[0],0)

    def test_pre_compaction_transport_and_incomplete_reply(self):
        from network_names import Transport
        class Old(Transport):
            def __init__(self,net,partial):
                self.profile="fast"
                self.net=net
                self.count=0
                self.partial=partial
                self.legacy_until={}
            async def fetch(self,row,request):
                self.count+=1
                if "compact" in request:
                    raise asyncio.IncompleteReadError(self.partial,None)
                return dict(moves=[])
        for partial in (b"",b"bad"):
            peer=Old(self.net,partial)
            job=peer.call(self.w[0].key,dict(op="entrances",view=self.net.root))
            if partial:
                with self.assertRaises(asyncio.IncompleteReadError):
                    asyncio.run(job)
                self.assertEqual(peer.count,1)
            else:
                self.assertEqual(asyncio.run(job),dict(moves=[]))
                self.assertEqual(peer.count,2)
                key = self.w[0].key
                request = dict(op="entrances",view=self.net.root)
                asyncio.run(peer.call(key,request))
                self.assertEqual(peer.count,3)
                asyncio.run(peer.call(self.w[1].key,request))
                self.assertEqual(peer.count,5)
                peer.legacy_until[(key,"entrances")]=0
                asyncio.run(peer.call(key,request))
                self.assertEqual(peer.count,7)

    def test_compressed_record_bounds(self):
        import zlib
        from name_witness import pack, unpack
        raw = pack(["authority"]*100)
        self.assertEqual(unpack(raw), ["authority"]*100)
        for bad in (raw[:-1], raw+b"x", raw+raw[8:], raw[:8]+b"broken", b"ZIP1"+raw[4:],
                    b"ANZ1"+(65537).to_bytes(4,"big")+raw[8:],
                    b"ANZ1"+(100).to_bytes(4,"big")+zlib.compress(b" "*1000000),
                    b"ANZ1"+(13).to_bytes(4,"big")+zlib.compress(b'{"x":1,"x":1}')):
            with self.assertRaises(ValueError):
                unpack(bad)

    def test_many_reserves_and_bounded_monitor(self):
        from name_witness import probe_pool
        from network_names import LIMIT, ROSTER_PAGE, PROBE_WORKERS
        self.grow(25)
        for now in range(0,14,2):
            self.poll(now)
        reader = self.w[0]
        self.assertEqual(len(reader.ready), 25)
        self.assertEqual(len(reader.net.keys), 8)
        client, case = self.client, self
        class Mesh:
            active = peak = 0
            async def call(self, key, job):
                case.assertLessEqual(len(job["known"]), ROSTER_PAGE)
                self.active += 1
                self.peak = max(self.peak, self.active)
                await asyncio.sleep(0)
                self.active -= 1
                reply = client.peers[key].handle(job, 0, True)
                case.assertLess(len(text(reply)), LIMIT)
                case.assertLessEqual(len(reply["endorse"]), ROSTER_PAGE)
                return reply
        mesh = Mesh()
        reports = asyncio.run(probe_pool(reader, mesh, reader.net.view))
        self.assertEqual(len(reports), 32)
        self.assertLessEqual(mesh.peak, PROBE_WORKERS)
        for w in self.w[1:8]:
            self.assertEqual(len(reports[w.key]["pages"]), 3)
            self.assertEqual(set(reports[w.key]["endorse"]), reader.ready)
            self.assertEqual(set(reports[w.key]["ratings"]), reader.ready)
        keys = sorted(reader.ready)
        bad = dict(op="monitor", nonce=hashed("test"), view=reader.net.view)
        for known in [keys, [keys[0]]*2, keys[1::-1], ["invalid"]]:
            with self.assertRaises(ValueError):
                reader.handle(dict(bad, known=known), 0, True)
        tail = reader.handle(dict(bad, known=[], after=keys[-2]), 0, True)
        self.assertEqual(tail["entry"]["row"]["key"], keys[-1])
        self.assertEqual(tail["introductions"][0]["row"]["key"], keys[-1])
        self.poll(14, self.w[8:-1])
        reader.close()
        self.w[0] = Witness(self.paths[0], Network(self.config))
        self.assertEqual(self.w[0].ready, set(keys))

    def test_roster_larger_than_one_local_message(self):
        from network_names import LOCAL_LIMIT, read_config
        rows = [dict(**initialize(self.paths[0].parent/("v"+str(i))), host=f"200::{100+i}",
                     port=17916, onion="d"*54+chr(97+i//26)+chr(97+i%26)+".onion")
                for i in range(112)]
        config = dict(version=3, period=60, members=self.rows, candidates=rows)
        self.assertGreater(len(text(config)), LOCAL_LIMIT)
        net = Network(read_config(text(config)))
        self.assertEqual(len(net.candidates()), len(rows))
        self.assertEqual(net.root, self.net.root)
        for field in ("key","onion","tls","host"):
            with self.assertRaises(ValueError):
                Network(dict(config,candidates=rows[:-1]+[dict(rows[-1], **{field:rows[0][field]})]))

    def test_corrupt_archive_fails_closed(self):
        from name_witness import pack, unpack, read_archive
        self.grow(1)
        self.handover(self.w[0])
        w = self.w[-1]
        db = w.db
        data = db.execute("SELECT step FROM changes WHERE version=1").fetchone()[0]
        step = unpack(data)
        changed = dict(step, signatures=step["signatures"][:1]*5)
        for sql,args in [("DELETE FROM changes", ()), ("UPDATE changes SET step=?", (data[:-1],)),
                         ("UPDATE changes SET step=?", (pack(changed),))]:
            with self.assertRaises((InvalidSignature, ValueError)), db:
                db.execute(sql,args)
                read_archive(db,Network(self.config))
            self.assertEqual(db.execute("SELECT step FROM changes").fetchone()[0],data)

    def append_change(self,w,keys,i):
        from network_names import HANDOVER, transition
        p = self.paths[-1].parent/("spare"+str(i))
        row = dict(**initialize(p), host=f"200::{100+i}", port=17916,
                   onion="z"*54+chr(97+i//26)+chr(97+i%26)+".onion")
        from cryptography.hazmat.primitives import serialization
        keys[row["key"]] = serialization.load_pem_private_key((p/"vote.pem").read_bytes(), password=None)
        net = w.net
        snapshot, _ = w.checkpoint()
        old = net.keys[7]
        head = transition(net.view, old, row, snapshot)
        signatures = [signed(keys[k], HANDOVER, dict(witness=k, change=head)) for k in net.keys[:5]]
        w.install(dict(old=old, row=row, snapshot=snapshot, signatures=signatures))

    def recovery_fixture(self):
        from network_names import SUCCESSION, AUTHORIZE
        self.grow(1)
        self.client.profile = "fast"
        mark = name_hash("arctic")
        owner = hashed(text(dict(crv="Ed25519", kty="OKP", x=public(self.root))))
        keys = {x.key:x.signer for x in self.w}
        answer = asyncio.run(query(self.net,self.client,"arctic",self.ticket()))
        self.assertEqual(answer["state"],"confirmed")
        self.sync()

        def change(signer, prior=()):
            writer, future = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
            link = signed(signer, SUCCESSION, dict(i=len(prior)+1, key=public(signer),
                          writer=public(writer), next=public(future)))
            chain = [*prior, link]
            nonce = hashed(public(future))
            grant = dict(net=self.net.root, name=mark, owner=owner, writer=public(writer),
                         nonce=nonce, head=hashed(text(chain)))
            return dict(owner=owner,nonce=nonce,chain=chain,authorization=signed(writer, AUTHORIZE, grant)), future
        return mark, keys, change

    def test_mail_successor_requires_latest_kit_and_survives_restart(self):
        from network_names import control_lookup, successor, control_vote
        mark, _, change = self.recovery_fixture()
        one, new_key = change(self.root)
        two, _ = change(new_key, one["chain"])
        lookup = dict(one, chain=[], authorization=None)
        def verify(request):
            reply = asyncio.run(control_lookup(self.net,self.client,"arctic",request))
            return reply["controls"]
        self.assertEqual(len(verify(one)),5)
        self.assertEqual(len(verify(one)),5)
        self.assertFalse(verify(change(self.root)[0]))
        self.assertEqual(len(verify(two)),5)
        self.assertFalse(verify(one))
        for i in range(8):
            w = self.w[i]
            w.close()
            self.w[i] = self.client.peers[w.key] = Witness(self.paths[i],Network(self.config))
            self.assertEqual(self.w[i].controls[mark][1],two["chain"])
        self.assertFalse(verify(one))
        votes = verify(lookup)
        self.assertEqual(len(votes),5)
        writer = successor(two["owner"],two["chain"])
        for token in votes:
            self.assertTrue(any(token==w.control(mark,lookup) and control_vote(self.net,w.key,mark,lookup,token)
                                == (writer,hashed(text(two["chain"]))) for w in self.w[:8]))
        self.client.offline.update(self.net.keys[4:])
        self.assertFalse(verify(lookup))

    def test_mail_split_quorum_cannot_choose_between_conflicting_restores(self):
        from network_names import control_lookup
        mark, _, change = self.recovery_fixture()
        one, _ = change(self.root)
        two, _ = change(self.root)
        def collect(request):
            return asyncio.run(control_lookup(self.net,self.client,"arctic",request))["controls"]
        self.client.offline = set(self.net.keys[4:])
        self.assertFalse(collect(one))
        self.client.offline = set(self.net.keys[:4])
        self.assertFalse(collect(two))
        self.client.offline.clear()
        for request in [one, two, dict(one, chain=[], authorization=None)]:
            self.assertFalse(collect(request))
        for w in self.w[:8]:
            self.assertEqual(len(w.answer(mark)),5)
            self.assertEqual(w.controls[mark][0],one["owner"])

    def test_mail_rejects_foreign_grant_fork_and_tampered_log(self):
        mark, _, change = self.recovery_fixture()
        one, _ = change(self.root)
        w = self.w[0]
        for request in [dict(one,owner=hashed("other")),dict(one,nonce=hashed("stale")),
                        dict(one,authorization=change(self.root)[0]["authorization"]),
                        change(self.device)[0],change(self.root,one["chain"])[0]]:
            with self.assertRaises((ValueError,InvalidSignature)):
                w.control(mark,request)
        with self.assertRaises(ValueError):
            w.control(name_hash("other"),one)
        with self.assertRaises(ValueError):
            w.handle(dict(op="controls",version=self.net.view,offset=0),self.now)
        self.assertFalse(w.controls)
        w.control(mark,one)
        with w.db:
            w.db.execute("DELETE FROM mail_control")
        w.close()
        with self.assertRaises(ValueError):
            Witness(self.paths[0],Network(self.config))

    def test_mail_controls_join_signed_handover(self):
        import json
        mark, keys, change = self.recovery_fixture()
        w, warm, cold = self.w[0],self.w[1],self.w[-1]
        one, _ = change(self.root)
        old = w.checkpoint()[0]
        w.control(mark,one)
        self.assertNotEqual(old,w.checkpoint()[0])
        class Member:
            async def call(self, key, job):
                return json.loads(text(w.handle(job,0,member=True)))
        asyncio.run(warm.sync_controls(Member(),w.key,w.net.view,1))
        self.assertEqual(warm.checkpoint()[0],w.checkpoint()[0])
        view = w.net.view
        self.append_change(w,keys,1)
        step = w.net.steps[view]
        class Missing(Member):
            async def call(self, key, job):
                return [] if job["op"]=="controls" else await super().call(key,job)
        with self.assertRaises(ValueError):
            asyncio.run(cold.catch_up(Missing(),w.key,step))
        self.assertEqual(cold.net.view,view)
        self.assertFalse(cold.controls)
        asyncio.run(cold.catch_up(Member(),w.key,step))
        self.assertEqual(cold.controls,w.controls)
        self.assertEqual(cold.checkpoint()[0],w.checkpoint()[0])
        for i in range(2,13):
            self.append_change(cold,keys,i)
        cold.close()
        cold = self.w[-1] = Witness(self.paths[-1],Network(self.config))
        self.assertEqual(cold.controls[mark],(one["owner"],one["chain"]))
        self.assertEqual(len(cold.answer(mark)),5)

    def test_ten_closed_intervals_and_cold_sync(self):
        from network_names import LIMIT, expand_move
        self.grow(1)
        w = self.w[-1]
        keys = {x.key:x.signer for x in self.w}
        for key in w.net.keys[:5]:
            value = dict(net=w.net.view,witness=key,name=name_hash("original"),
                         owner=hashed("original"),epoch=7,until=0,seq=1)
            w.absorb(key, [[1,signed(keys[key],ROTATED,value)]])
        for i in range(121):
            self.append_change(w,keys,i)
            count = w.db.execute("SELECT count(*) FROM changes").fetchone()[0]
            self.assertEqual(count,(i+1)%12)
        head = w.net.view
        w.close()
        w = self.w[-1] = Witness(self.paths[-1],Network(self.config))
        self.assertEqual(w.db.execute("SELECT count(*) FROM checkpoints").fetchone()[0],10)
        self.assertEqual(w.net.view,head)
        proof = w.answer(name_hash("original"))
        self.assertEqual(len(proof),5)
        self.assertEqual({w.net.ballot(s)["owner"] for s in proof},{hashed("original")})
        # Обе формы ответа передают одну и ту же проверяемую историю.
        counts = []
        for options in ({},{"compact":1}):
            cold = Network(self.config)
            count = 0
            while cold.view != head:
                result = w.handle(dict(op="entrances",view=cold.view,**options),0)
                self.assertLessEqual(len(text(result).encode())+1,LIMIT)
                batch = result["series" if options else "moves"]
                self.assertTrue(batch)
                for item in batch:
                    cold.advance(expand_move(cold,item) if options else item)
                count += 1
            self.assertEqual(cold.checkpoints,w.net.checkpoints)
            self.assertEqual(cold.trail(),w.net.trail())
            counts.append(count)
        self.assertLess(counts[1],counts[0])

    def test_multiple_checkpoints_reopen_tampering_and_rollback(self):
        import copy
        import io
        from network_names import (client_network, read_config, read_request,
                                   response_lines, LOCAL_LIMIT)
        self.grow(1)
        w = self.w[-1]
        keys = {x.key:x.signer for x in self.w}
        path = self.paths[-1]
        def reopen():
            w.close()
            self.w[-1] = Witness(path, Network(self.config))
            return self.w[-1]

        def record(n):
            # Имитируем подтверждённое имя между двумя снимками.
            net = w.net
            for key in net.keys[:5]:
                seq = w.cursor(key)+1
                value = dict(net=net.view, witness=key, name=name_hash(n), owner=hashed(n),
                             epoch=7, until=0, seq=seq)
                w.absorb(key, [[seq, signed(keys[key], ROTATED, value)]])

        record("original")
        for i in range(25):
            self.append_change(w,keys,i)
            self.assertEqual(w.db.execute("SELECT count(*) FROM changes").fetchone()[0],(i+1)%12)
            if i == 11:
                legacy = w.net.publication()
                legacy["bootstrap"] = legacy.pop("checkpoints")[0]["proof"]
                del legacy["head"]
                self.assertEqual(client_network(legacy).view, w.net.view)
                def legacy_rows():
                    w.db.execute("DROP TABLE archive_tip")
                    w.db.executemany("INSERT OR REPLACE INTO changes(version,step) VALUES(?,?)",
                                     ((n,text(s)) for n,s in enumerate(w.net.steps.values(),1)))
                    w.db.executemany("UPDATE saved SET proof=? WHERE name=?",
                                     ((text(v[1]),n) for n,v in w.saved.items()))
                with w.db:
                    legacy_rows()
                    w.db.execute("DROP TABLE checkpoints")
                    w.db.execute("PRAGMA user_version=0")
                w = reopen()
                record("middle")
            if i == 23:
                from name_witness import read_archive
                with w.db:
                    legacy_rows()
                    w.db.executemany("UPDATE checkpoints SET page=? WHERE height=?",
                                     ((text(p),p["height"]) for p in w.net.checkpoints))
                    w.db.execute("PRAGMA user_version=1")
                with self.assertRaises(ValueError), w.db:
                    w.db.execute("UPDATE checkpoints SET page='{}' WHERE height=24")
                    read_archive(w.db,Network(self.config),upgrade=True)
                self.assertEqual(w.db.execute("PRAGMA user_version").fetchone()[0],1)
                self.assertEqual(w.db.execute("SELECT typeof(step) FROM changes LIMIT 1").fetchone()[0],"text")
                w = reopen()
                with w.db:
                    w.db.execute("BEGIN")
                    saved, _, raw, size = read_archive(w.db,Network(self.config))
                    self.assertLess(size, raw//2)
                    self.assertEqual(saved, w.saved)
                self.assertEqual(w.db.execute("PRAGMA user_version").fetchone()[0],3)
                self.assertEqual(w.db.execute("SELECT count(*) FROM changes").fetchone()[0],0)
                # Версия 2 дублировала старые решения по одному, заголовок хранился отдельно.
                from name_witness import pack, summary
                with w.db:
                    w.db.executemany("INSERT INTO changes VALUES(?,?)",
                                     ((n,pack(s)) for n,s in enumerate(w.net.steps.values(),1)))
                    w.db.executemany("UPDATE checkpoints SET page=? WHERE height=?",
                                     ((pack(summary(p)),p["height"]) for p in w.net.checkpoints))
                    w.db.execute("PRAGMA user_version=2")
                with self.assertRaises(ValueError), w.db:
                    w.db.execute("UPDATE archive_tip SET height=23")
                    read_archive(w.db,Network(self.config),upgrade=True)
                self.assertEqual(w.db.execute("SELECT count(*) FROM changes").fetchone()[0],24)
                w = reopen()
                self.assertEqual(w.db.execute("SELECT count(*) FROM changes").fetchone()[0],0)
                self.assertEqual(w.db.execute("PRAGMA user_version").fetchone()[0],3)
                record("final")
        w = reopen()
        for name in ("original", "middle", "final"):
            votes = w.answer(name_hash(name))
            self.assertEqual(len(votes), 5)
            self.assertEqual({w.net.ballot(v)["owner"] for v in votes}, {hashed(name)})
        release = w.net.publication()
        self.assertEqual([p["height"] for p in release["checkpoints"]], [12, 24])
        self.assertEqual(len(release["bootstrap"]), 1)
        self.assertGreater(len(text(release)), LOCAL_LIMIT)
        prefix = release["checkpoints"][0]
        origin = dict(height=12,head=prefix["head"])
        starter = dict(release,checkpoints=[prefix],head=prefix["head"],bootstrap=[])
        self.assertEqual(client_network(starter,release["bootstrap"],release["checkpoints"][1:],origin).view,w.net.view)
        for bad in (dict(origin,head=w.net.view),dict(origin,height=24),dict(origin,height=12.0)):
            with self.assertRaises(ValueError):
                client_network(starter,[],[],bad)
        with self.assertRaises(ValueError):
            client_network(starter,release["bootstrap"],[],origin)
        latest = client_network(read_config(text(release).encode()), legacy["bootstrap"])
        self.assertEqual(latest.view, w.net.view)
        frames = list(response_lines(dict(trail=latest.trail(), checkpoints=latest.checkpoints)))
        self.assertEqual(len(frames),3)
        self.assertTrue(all(len(line) < LOCAL_LIMIT for line in frames))
        lines = [text(dict(op="registry", pages=2, value=dict(trail=latest.trail())))] + [
            text(page) for page in latest.checkpoints]
        data = read_request(io.BytesIO("\n".join(lines).encode()))["value"]
        self.assertEqual(client_network(self.config, data["trail"], data["checkpoints"]).view, latest.view)
        with self.assertRaises(ValueError):
            read_request(io.BytesIO("\n".join(lines[:-1]).encode()))
        # Две полные границы и остаток на чистом диске. Получатель проверяет
        # каждую квитанцию исходного состава, а не только счётчики у источника.
        from name_witness import service_network
        late = path.parent/"joining"
        row = dict(**initialize(late), host="200::99", port=17916, onion="m"*56+".onion")
        config = dict(release, candidates=[row])
        newcomer = Witness(late, service_network(config))
        class Archive:
            async def call(self, key, msg):
                assert msg["op"] == "receipts"
                return w.handle(msg, 0, True)
        try:
            self.assertEqual(len(newcomer.net.candidates()), 1)
            for step in latest.steps.values():
                asyncio.run(newcomer.catch_up(Archive(), w.key, step))
            self.assertEqual(newcomer.net.view,latest.view)
        finally:
            newcomer.close()
        resumed = Witness(late, service_network(config))
        try:
            self.assertEqual(resumed.saved, w.saved)
            self.assertEqual(resumed.net.checkpoints, w.net.checkpoints)
            for name in ("original","middle","final"):
                reply = resumed.handle(dict(op="request", view=resumed.net.view, ticket=self.ticket(name)), self.now)
                self.assertEqual(reply["state"], "record")
                self.assertEqual(len(reply["votes"]), 5)
                self.assertTrue(all(resumed.net.ballot(t)["owner"] == hashed(name) for t in reply["votes"]))
            with resumed.db:
                resumed.db.execute("DELETE FROM saved WHERE name=?", (name_hash("middle"),))
        finally:
            resumed.close()
        with self.assertRaises(ValueError):
            Witness(late, service_network(config))
        for damage in ("base","head","keys","snapshot","height","gap","duplicate","vote","pin"):
            copy_release = copy.deepcopy(release)
            pages = copy_release["checkpoints"]
            if damage == "gap":
                pages.pop(0)
            elif damage == "duplicate":
                pages[1] = pages[0]
            elif damage == "vote":
                proof = pages[1]["proof"][4]["signatures"]
                proof[0] = proof[1]
            elif damage == "pin":
                pages[0]["proof"][1]["row"]["port"] += 1
            else:
                pages[1][damage] = pages[0][damage]
            with self.assertRaises((ValueError, InvalidSignature), msg=damage):
                client_network(copy_release)
        with w.db:
            w.db.execute("DELETE FROM checkpoints WHERE height=12")
        w.close()
        with self.assertRaises(ValueError):
            Witness(path, Network(self.config))

    def test_register_during_first_poll_after_turnover(self):
        from unittest.mock import patch
        self.grow(1)
        old = self.w[0]
        self.handover(old)
        self.client.offline.add(old.key)
        live = self.w[-1].net
        # Журнал перехода уже записан, но подписанты ещё не видели кворум.
        for w in self.w:
            w.current = False
        client, now = self.client, self.now
        tickets, delays = set(), []
        class Warming:
            async def call(self, key, request):
                tickets.add(request["ticket"])
                return await client.call(key, request)
        async def monitor(delay):
            delays.append(delay)
            if len(delays) == 2:
                for w in self.w:
                    w.current = True
        token = self.ticket()
        with patch("time.time", return_value=now), patch("asyncio.sleep", monitor):
            answer = asyncio.run(query(live, Warming(), "arctic", token))
        self.assertEqual(delays, [0.6, 1.2])
        self.assertEqual(tickets, {token})
        self.assertEqual(len(answer["votes"]), live.q)
        for key in live.keys:
            self.assertLessEqual(len(client.peers[key].page(0)), 1)

    def test_isolated_retry_retains_successful_path_for_commit(self):
        from unittest.mock import patch
        client = self.client
        calls, paths = {}, {}
        class Isolated:
            def __init__(self, net, profile):
                self.profile = profile

            async def call(self, key, message):
                if self.profile != "anon":
                    raise AssertionError("Смена профиля")
                if message["op"] == "request":
                    calls[key] = calls.get(key, 0) + 1
                    if calls[key] <= 2:
                        raise ConnectionError
                    paths[key] = self
                if message["op"] == "commit" and paths.get(key) is not self:
                    raise ConnectionError
                return await client.call(key, message)

        with patch("network_names.Transport", Isolated):
            reply = asyncio.run(query(self.net,Isolated(self.net,"anon"),"arctic",self.ticket()))
        self.assertEqual(len(reply["votes"]),5)
        self.assertEqual(max(calls.values()),3)

    def test_production_outage_and_probation_boundaries(self):
        # Продвигаем только время независимых опросов. Сетевой код, проверка
        # подписей кандидата и приём в резерв используют обычные настройки.
        folder = self.paths[0].parent/"production"
        folder.mkdir()
        paths = [folder/str(i) for i in range(9)]
        rows = [dict(**initialize(p), host=f"200::{i+1}", port=17916, onion="c"*55+chr(97+i)+".onion")
                for i,p in enumerate(paths)]
        config = dict(version=3, period=86400, members=rows[:8], candidates=rows[8:])
        peers = [Witness(p,Network(config)) for p in paths]
        self.addCleanup(lambda: [w.close() for w in peers])
        active, lost, candidate = peers[0], peers[1], peers[8]
        reports = {w.key:w.monitor(hashed("sample")) for w in peers if w!=lost}
        day = 86400
        for t in range(0, day, 180):
            active.evaluate(reports,t)
        self.assertFalse(active.endorse)
        for w in peers[:8]:
            if w!=lost:
                w.evaluate(reports,0)
                for t in range(180,day+1,180):
                    w.evaluate(reports,t)
        reports = {w.key:w.monitor(hashed("sample")) for w in peers if w!=lost}
        for t in range(day+180,7*day,180):
            active.evaluate(reports,t)
        self.assertIn(candidate.key,active.ready)
        self.assertIsNone(active.offer)
        active.evaluate(reports,7*day)
        self.assertEqual(active.offer["old"],lost.key)
        self.assertFalse(active.seal)
        reports[lost.key]=lost.monitor(hashed("sample"))
        active.evaluate(reports,7*day+30)
        self.assertIsNone(active.offer)

    def test_lagging_candidate_and_tampered_snapshot(self):
        self.grow(1)
        asyncio.run(query(self.net,self.client,"arctic",self.ticket()))
        candidate = self.w[-1]
        for w in self.w[:-1]:
            for origin in self.w[:-1]:
                w.absorb(origin.key,origin.page(w.cursor(origin.key)))
        for t in range(0,46,2):
            self.poll(t,self.w[:1])
        self.assertFalse(any(w.ready or w.seal or w.net.steps for w in self.w))
        self.sync()
        step = self.handover(self.w[0],46)
        self.assertEqual(candidate.net.view,self.w[1].net.view)
        # Даже настоящий сертификат перехода не позволяет начать голосовать
        # с отсутствующими записями.
        path=self.paths[-1].parent/"empty"
        row=dict(**initialize(path),host="200::99",port=17916,onion="d"*56+".onion")
        empty=Witness(path,Network(dict(self.config,candidates=self.config["candidates"]+[row])))
        self.addCleanup(empty.close)
        with self.assertRaises(ValueError):
            empty.install(step)
        self.assertEqual(empty.net.view,self.net.root)
        self.assertEqual(empty.db.execute("SELECT count(*) FROM changes").fetchone()[0],0)

    def test_no_promotion_on_flap_sleep_or_partition(self):
        self.grow()
        for t in [0,4,8,12,16,20,99,103]:
            self.poll(t,self.w[:1])
        self.poll(107)
        for t in range(110,150,3):
            self.poll(t,self.w[:4])
        self.assertFalse(any(w.net.steps or w.seal for w in self.w))

    def test_reject_substitution_and_duplicate_signers(self):
        self.grow()
        step = self.handover(self.w[2])
        net = Network(dict(version=3,period=60,members=self.rows))
        for bad in [dict(row=dict(step["row"],port=12345)),dict(snapshot=hashed("fake")),
                    dict(signatures=step["signatures"][:4]),dict(signatures=step["signatures"][:1]*5)]:
            with self.assertRaises((ValueError,InvalidSignature)):
                net.advance(dict(step,**bad))
        net.advance(step)
        with self.assertRaises(ValueError):
            net.advance(step)

    def test_incomplete_replica_and_seal_after_restart(self):
        self.grow(1)
        result = asyncio.run(query(self.net,self.client,"arctic",self.ticket()))
        self.assertEqual(len(result["votes"]),5)
        self.assertTrue(any(w.checkpoint()[0] is None for w in self.w))
        for t in range(0,40,2):
            self.poll(t, self.w[:1])
        self.assertFalse(any(w.seal for w in self.w))
        self.sync()
        for t in range(40,54,2):
            self.poll(t,self.w[:1])
            if any(w.seal for w in self.w):
                break
        i = next(i for i,w in enumerate(self.w) if w.seal)
        self.w[i].close()
        self.w[i] = w = Witness(self.paths[i],Network(self.config))
        self.assertTrue(w.seal)
        self.assertEqual(w.handle(dict(op="request",ticket=self.ticket("other",Ed25519PrivateKey.generate(),
                         Ed25519PrivateKey.generate())),self.now)["state"],"standby")
        with self.assertRaises(sqlite3.IntegrityError):
            w.seal_once(w.offer)

    def test_durable_records_survive_replica_loss(self):
        self.grow(1)
        result = asyncio.run(query(self.net,self.client,"arctic",self.ticket()))
        self.sync()
        step = self.handover(self.w[0])
        self.w[-1].close()
        (self.paths[-1]/"replica.sqlite").unlink()
        self.w[-1] = w = Witness(self.paths[-1],Network(self.config))
        self.assertEqual(set(w.answer(name_hash("arctic"))),set(result["votes"]))
        self.assertTrue(w.key in w.net.keys and step["old"] in w.net.retired)
        self.assertEqual(w.handle(dict(view=w.net.view,op="request",ticket=self.ticket("another")),self.now)["state"],"used")
        with w.db:
            w.db.execute("DELETE FROM saved")
        w.close()
        with self.assertRaises(ValueError):
            Witness(self.paths[-1],Network(self.config))

    def test_admission_without_manual_grant(self):
        ticket = self.ticket()
        result = asyncio.run(query(self.net,self.client,"arctic",ticket))
        self.assertEqual(len(result["votes"]),5)
        self.assertEqual(asyncio.run(query(self.net,self.client,"other",self.ticket("other")))["state"],"used")
        with self.assertRaises(ValueError):
            grant(self.paths[0],self.net,hashed("manual"),public(self.device),self.now)

    def test_root_binding_and_invalid_signature(self):
        good = self.net.ticket(self.ticket(),self.now)
        for token in [self.ticket(owner=hashed("victim")), self.ticket(net=hashed("foreign")),
                      self.ticket(device=Ed25519PrivateKey.generate(),authority=good["authority"]),
                      self.ticket(authority=good["authority"][:-5]+"abcxy"), self.ticket(until=self.now-1)]:
            with self.assertRaises((ValueError,InvalidSignature)):
                self.w[0].handle(dict(op="request",ticket=token),self.now)
        self.assertEqual(self.w[0].db.execute("SELECT count(*) FROM grants").fetchone()[0],0)

    def test_rotation_and_history_across_restart(self):
        first = self.now
        current = [w for w in self.w if self.net.active(w.key,self.net.epoch(first))]
        idle = next(w for w in self.w if w not in current)
        self.assertEqual(len(current),7)
        request = dict(op="request", ticket=self.ticket())
        self.assertEqual(idle.handle(request,first)["state"],"standby")
        active = [w for w in current if self.net.active(w.key,self.net.epoch(first+60))]
        retiring = next(w for w in current if w not in active)
        proof = [w.handle(request,first)["votes"][0] for w in [retiring]+active[:4]]
        commit = dict(op="commit", ticket=request["ticket"], proof=proof)
        self.assertEqual(retiring.handle(commit,first+60)["state"],"standby")
        signed_votes = [w.handle(commit,first+60)["votes"][0] for w in [idle]+active[:4]]
        self.assertEqual(len({self.net.ballot(s)["witness"] for s in signed_votes}),5)
        i = self.w.index(idle)
        idle.close()
        self.w[i] = Witness(self.paths[i],self.net)
        self.assertEqual(self.w[i].page(0)[0][1],signed_votes[0])
        for w in active[:4]:
            self.w[i].absorb(w.key,w.page(0))
        self.assertEqual(set(self.w[i].answer(name_hash("arctic"))),set(signed_votes))

    def test_inactive_signature_and_pool_substitution(self):
        w = self.w[0]
        epoch = self.net.keys.index(w.key)
        bad = signed(w.signer,ROTATED,w.value(name_hash("arctic"),hashed("someone"),0,1,epoch))
        with self.assertRaises(ValueError):
            self.net.ballot(bad)
        different = Network(dict(version=3, period=86400, members=self.rows))
        with self.assertRaises(ValueError):
            different.ticket(self.ticket(),self.now)
        with self.assertRaises(ValueError):
            Network(dict(version=3, period=60, members=self.rows[:-1]+[self.rows[0]]))
        with self.assertRaises(ValueError):
            Network(dict(version=3, period=1, members=self.rows))

    def test_auto_limits_across_restart(self):
        i = next(i for i,w in enumerate(self.w) if self.net.active(w.key,self.net.epoch(self.now)))
        w = self.w[i]
        for j in range(4):
            q = dict(op="request",ticket=self.ticket("arctic"+str(j),Ed25519PrivateKey.generate(),Ed25519PrivateKey.generate()))
            self.assertEqual(w.handle(q,self.now)["state"],"ready")
            self.assertEqual(w.handle(q,self.now)["state"],"ready")
        w.close()
        self.w[i] = Witness(self.paths[i],self.net)
        q = dict(op="request",ticket=self.ticket())
        self.assertEqual(self.w[i].handle(q,self.now)["state"],"denied")
        self.assertEqual(self.w[i].handle(q,self.now+480)["state"],"ready")

    def test_complete_cycle_and_all_two_failure_pairs(self):
        from itertools import combinations
        counts = dict.fromkeys(self.net.keys, 0)
        base = self.net.epoch(self.now)
        for epoch in range(base, base+8):
            active = {k for k in counts if self.net.active(k,epoch)}
            self.assertEqual(len(active),7)
            for k in active:
                counts[k] += 1
            for missing in combinations(self.net.keys,2):
                self.assertGreaterEqual(len(active.difference(missing)),self.net.q)
        self.assertEqual(set(counts.values()),{7})
        quorums = list(combinations(self.net.keys,self.net.q))
        self.assertEqual(len(quorums),56)
        self.assertEqual(min(len(set(a).intersection(b)) for a,b in combinations(quorums,2)),2)

    def test_daily_admission_count_and_expiry(self):
        w = next(w for w in self.w if self.net.active(w.key,self.net.epoch(self.now)))
        for j in range(32):
            now = self.now+480*(j//4)
            ticket = self.ticket("daily"+str(j),Ed25519PrivateKey.generate(),Ed25519PrivateKey.generate(),now)
            self.assertEqual(w.handle(dict(op="request",ticket=ticket),now)["state"],"ready")
        for elapsed, state in [(480*8,"denied"),(86400,"ready")]:
            now = self.now + elapsed
            q = dict(op="request",ticket=self.ticket(now=now))
            self.assertEqual(w.handle(q,now)["state"],state)

    def test_partition_and_competing_owners(self):
        k = self.net.keys
        self.client.offline = set(k[:4])
        self.assertEqual(asyncio.run(query(self.net,self.client,"arctic",self.ticket()))["state"],"pending")
        self.client.offline = set(k[4:])
        second = self.ticket(root=Ed25519PrivateKey.generate(),device=Ed25519PrivateKey.generate())
        self.assertEqual(asyncio.run(query(self.net,self.client,"arctic",second))["state"],"pending")
        self.assertFalse(any(w.page(0) for w in self.w))


if __name__=="__main__":
    unittest.main()
