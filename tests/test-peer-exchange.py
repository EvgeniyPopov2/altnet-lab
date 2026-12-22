"""Fast entry recommendations. No dial-outs, real signatures and encrypted mailbox."""
import asyncio
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
import runpy
import secrets
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, patch

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

linux = Path(__file__).resolve().parents[1]/"browser/tor-browser/linux"
join = runpy.run_path(str(linux/"join_link.py"))
sync = runpy.run_path(str(linux/"contact_sync.py"))
api = join["bootstrap"]
Exchange = join["EntryExchange"]
one = "tls://11.250.179.1:17907?key="+"1"*64
two = "tls://11.251.179.1:17907?key="+"2"*64
onion = "onion://"+api["onion_host"](bytes(32))+":17907?key="+"3"*64


def identity():
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "test")])
    key = Ed25519PrivateKey.generate()
    now = datetime.now(timezone.utc)
    der = (x509.CertificateBuilder().subject_name(name).issuer_name(name).serial_number(42)
           .public_key(key.public_key()).not_valid_before(now-timedelta(days=1))
           .not_valid_after(now+timedelta(days=1)).sign(key, None).public_bytes(serialization.Encoding.DER))
    return dict(id=secrets.token_hex(32), device=secrets.token_hex(32)), key, der


class ExchangeTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.now = int(time.time())
        self.clock = stack.enter_context(patch.object(time, "time", side_effect=lambda:self.now))
        self.me, key, _ = identity()
        self.mail = sync["Mailbox"](":memory:",secrets.token_bytes(32))
        stack.callback(self.mail.db.close)
        self.sync = NS(me=self.me, peers={})
        self.links = NS(sync=self.sync, mail=self.mail, key=key, saved=[], operator=[],
                        transport=api["CallRoutes"](), lobby=NS(known={}))
        self.exchange = Exchange(self.links)
        self.keys = {}
        self.a, self.b, self.c = [self.contact() for _ in range(3)]
        self.exchange.refresh_at = float("inf")

    def contact(self):
        person, key, der = identity()
        self.keys[person["device"]] = key
        self.links.lobby.known[person["id"]] = (person, der)
        p = dict(id=person["id"], dev=person["device"], entryTrust="verified", since=0)
        self.sync.peers[p["dev"]] = p
        return p

    def snapshot(self, p, *uris, target=None, issued=None, depth=0):
        record = dict(issued=self.now if issued is None else issued, v=1,
                      entries=[[uri,self.now+3600,depth] for uri in uris])
        person = self.links.lobby.known[p["id"]][0]
        record["signature"] = self.keys[p["dev"]].sign(
            Exchange.message(person, target or self.me, record)).hex()
        return record

    def test_quorum_distinct_contacts_and_reload(self):
        self.exchange.receive(self.a,self.snapshot(self.a,one))
        self.assertEqual(self.exchange.candidates([]),[])
        self.assertEqual(self.exchange.pending,1)
        self.exchange.receive(self.b,self.snapshot(self.b,one))
        self.assertEqual(Exchange(self.links).candidates([]),[one])
        self.assertNotIn(one, str(self.mail.db.execute("SELECT * FROM mail").fetchall()))
        self.assertFalse(self.mail.rows(join["CACHE"]))
        self.b["entryTrust"] = "caution"
        self.assertEqual(self.exchange.candidates([]),[])
        self.a["entryTrust"] = "trusted"
        self.assertEqual(self.exchange.candidates([]),[one])
        self.links.lobby.known.pop(self.a["id"])
        self.assertEqual(Exchange(self.links).candidates([]),[])

    def test_device_replacement_is_not_an_extra_vote(self):
        self.exchange.receive(self.a,self.snapshot(self.a,one))
        person, der = self.links.lobby.known.pop(self.b["id"])
        self.b["id"] = person["id"] = self.a["id"]
        self.links.lobby.known[person["id"]] = (person,der)
        self.exchange.receive(self.b,self.snapshot(self.b,one))
        self.assertEqual(self.exchange.candidates([]),[])
        self.assertEqual(Exchange(self.links).candidates([]),[])

    def test_signature_binds_sender_recipient_and_contents(self):
        bad = self.snapshot(self.a,one)
        bad["entries"][0][0] = two
        for record in [bad,self.snapshot(self.b,one),
                       self.snapshot(self.a,one,target={**self.me,"device":"0"*64}),
                       self.snapshot(self.a,one,target={**self.me,"id":"0"*64})]:
            with self.assertRaises(InvalidSignature):
                self.exchange.receive(self.a,record)
        self.assertFalse(self.mail.rows(Exchange.SLOT))

    def test_refuse_noncanonical_duplicate_mixed_or_local(self):
        for uri in [one.replace("17907","443"),one.replace("tls","tcp"),one.split("?")[0],
                    one.replace("11.250.179.1","127.0.0.1"),one.replace("11.250.179.1","192.168.3.8"),
                    one.replace("11.250.179.1","[fc00::1]"),one.replace("11.250.179.1","example.org"),
                    one.replace("11.250.179.1","[2606:4700:0000::1]"),one.replace("11.250.179.1","[::1]"),
                    one.replace("11.250.179.1","169.254.169.254"),onion,two,two.replace("2"*64,"3"*64),
                    one.replace("1"*64,"2"*64)]:
            with self.assertRaises(ValueError):
                self.exchange.receive(self.a,self.snapshot(self.a,two,uri))
        self.assertFalse(self.exchange.sources)

    def test_expiry_clock_and_limits(self):
        self.a["entryTrust"] = "trusted"
        self.a["since"] = self.now-100
        for bad in [self.snapshot(self.a,one,depth=True),self.snapshot(self.a,one,depth=3),
                    self.snapshot(self.a,one,issued=self.now+61),self.snapshot(self.a,one,issued=self.now-101),
                    self.snapshot(self.a,*([one]*5)), {**self.snapshot(self.a,one),"extra":"a"}]:
            with self.assertRaises(ValueError):
                self.exchange.receive(self.a,bad)
        self.exchange.receive(self.a,self.snapshot(self.a,one))
        self.now += 3600
        self.assertEqual(self.exchange.candidates([]),[])

    def test_withdrawal_survives_replay_and_restart(self):
        self.a["entryTrust"] = "trusted"
        old = self.snapshot(self.a,one,two)
        self.exchange.receive(self.a,old)
        self.now += 1
        self.exchange.receive(self.a,self.snapshot(self.a,one))
        self.assertEqual(self.exchange.candidates([]),[one])
        self.now += 1
        self.exchange.receive(self.a,self.snapshot(self.a))
        cold = Exchange(self.links)
        cold.receive(self.a,old)
        self.assertEqual(cold.candidates([]),[])

    def test_conflicts_cannot_overwrite_operator_pin(self):
        self.a["entryTrust"] = self.b["entryTrust"] = "trusted"
        self.exchange.receive(self.a,self.snapshot(self.a,one))
        conflict = one.replace("1"*64,"a"*64)
        self.assertEqual(self.exchange.candidates([conflict]),[])
        self.exchange.receive(self.b,self.snapshot(self.b,conflict))
        self.assertEqual(self.exchange.candidates([]),[])

    def test_no_private_export_or_own_device_or_tor(self):
        self.links.operator = self.links.saved = [one]
        self.assertEqual(self.exchange.offer(self.a)["entries"],[])
        self.b["own"] = True
        self.assertIsNone(self.exchange.offer(self.b))
        self.b["own"] = False
        for slot in (join["CACHE"],join["GUEST"]):
            self.mail.put(slot,"","current",dict(entries=[onion]),self.now+100)
            self.assertIsNone(self.exchange.offer(self.a))
            self.exchange.receive(self.b,self.snapshot(self.b,two))
            self.assertFalse(self.exchange.sources)
            self.mail.remove(slot,"current")

    def test_forward_only_live_pinned_no_echo_or_extension(self):
        self.a["entryTrust"] = "trusted"
        original = self.snapshot(self.a,one)
        self.exchange.receive(self.a,original)
        self.exchange.receive(self.b,self.snapshot(self.b,two,depth=2))
        self.b["entryTrust"] = "trusted"
        self.links.transport.fast = NS(paths={one:NS(online=False),two:NS(online=True)})
        self.assertFalse(self.exchange.offer(self.c)["entries"])
        self.now += 40
        self.links.transport.fast.paths[one].online = True
        self.links.operator = [one]
        self.assertNotIn(one, self.exchange.candidates([one]))
        self.assertFalse(self.exchange.offer(self.a)["entries"])
        record = self.exchange.offer(self.c)
        self.assertEqual(record["entries"],[[one,original["entries"][0][1],1]])
        self.assertNotIn(self.a["id"],str(record))
        self.now += 1
        self.links.transport.fast.paths[one].online = False
        self.assertFalse(self.exchange.offer(self.c)["entries"])

    def test_opt_out_clears_leases_persists_and_withdraws_only(self):
        self.sync.copy_wake = asyncio.Event()
        self.links.lobby.room = None
        self.a["entryTrust"] = "trusted"
        self.exchange.receive(self.a,self.snapshot(self.a,one))
        self.exchange.local = [two]
        self.assertTrue(self.exchange.offer(self.b)["entries"])
        self.now += 1
        self.exchange.set_enabled(False)
        self.assertFalse(self.mail.rows(Exchange.SLOT))
        cold = Exchange(self.links)
        self.assertFalse(cold.enabled())
        self.assertEqual(cold.offer(self.b)["entries"],[])
        cold.receive(self.a,self.snapshot(self.a,one))
        self.assertFalse(cold.sources)
        self.now += Exchange.LIFETIME+1
        self.assertIsNone(cold.offer(self.b))
        cold.set_enabled(True)
        self.assertTrue(Exchange(self.links).enabled())
        self.assertTrue(self.sync.copy_wake.is_set())

    def test_origin_list_requires_explicit_permission(self):
        with patch.dict(api,{"installed_peers":lambda *,distribute:[one] if distribute else [two]}):
            self.exchange.refresh_at = 0
            record = self.exchange.offer(self.a)
            self.assertEqual(record["entries"],[[one,self.now+Exchange.LIFETIME,0]])
            self.assertIs(record,self.exchange.offer(self.a))


class PoolTests(unittest.IsolatedAsyncioTestCase):
    async def test_keep_live_path_and_retire_only_withdrawn_worker(self):
        routes = api["CallRoutes"]()
        pool = routes.fast = api["FastPool"]([one])
        active = pool.active = pool.paths[one] = api["DirectPath"](one)
        active.bootstrap = True
        active.worker.close = AsyncMock()
        pool.job = asyncio.create_task(asyncio.sleep(30))
        try:
            await routes.update([one,two])
            self.assertIs(pool.active,active)
            spare = pool.paths[two] = api["DirectPath"](two)
            spare.worker.close = AsyncMock()
            await routes.update([one])
            spare.worker.close.assert_awaited_once()
            active.worker.close.assert_not_awaited()
            self.assertIs(pool.active,active)
            self.assertEqual(pool.generation,0)
        finally:
            await routes.close()


if __name__ == "__main__":
    unittest.main()
