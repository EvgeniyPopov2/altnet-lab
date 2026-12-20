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
from network_names import CLAIM, Network, hashed, name_hash, query, signed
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


if __name__=="__main__":
    unittest.main()
