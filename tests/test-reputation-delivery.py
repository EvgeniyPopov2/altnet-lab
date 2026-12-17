"""Verify durable authenticated-contact delivery without user data."""
import hashlib
import os
from pathlib import Path
import runpy
import tempfile
import unittest
from types import SimpleNamespace

api = runpy.run_path(str(Path(__file__).resolve().parents[1] / "browser/tor-browser/linux/contact_sync.py"))
Mailbox, Delivery = api["Mailbox"], api["ReputationDelivery"]


class ReputationTransport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.key = os.urandom(32)
        self.path = Path(self.tmp.name) / "mail.sqlite"
        self.a, self.b = "a"*64, "b"*64
        self.p = {"id": self.b, "dev": "1"*64, "auth": "q"*43, "next": 5}
        self.mail = Mailbox(self.path, self.key)
        self.addCleanup(lambda: self.mail.db.close())
        self.sync = SimpleNamespace(mail=self.mail, peers={self.p["dev"]: self.p})
        self.transport = Delivery(self.sync)

    def test_channel_delivery_targets_only_the_invited_device(self):
        second = dict(self.p, dev="2"*64, auth="r"*43)
        self.sync.peers[second["dev"]] = second
        token = "alt://community/v1/encrypted"
        for device in (None, "0"*64):
            with self.assertRaises(ValueError):
                self.transport.queue(self.b, token, device)
        with self.assertRaises(ValueError):
            self.transport.queue(self.b, "alt://reputation/v1/test", self.p["dev"])
        ident = self.transport.queue(self.b, token, self.p["dev"])
        self.assertNotIn("rep1", self.transport.outgoing(second))
        self.transport.receive(second, {"repAcks1":[ident]})
        packet = self.transport.outgoing(self.p)
        self.assertEqual(packet["rep1"]["token"], token)
        self.transport.receive(self.p, packet)
        self.assertEqual(self.transport.next()["device"], self.p["dev"])
        self.transport.acknowledge(self.b, self.p["dev"], ident)
        self.assertIn(ident, self.transport.outgoing(self.p)["repAcks1"])
        self.assertNotIn(ident, self.transport.outgoing(second)["repAcks1"])

    def test_background_chat_needs_exact_device_and_approved_epoch(self):
        token = "alt://community/v1/encrypted"
        dev, stream = self.p["dev"], "a"*64
        def send(key=stream, epoch=9):
            return self.transport.queue(self.b, token+"batch", dev, stream=key, epoch=epoch, automatic=True)
        with self.assertRaises(ValueError):
            send()
        old = self.transport.queue(self.b, token, dev, stream=stream, epoch=9)
        for key, epoch in ((stream, 8), (stream, 0), ("c"*64, 9)):
            with self.assertRaises(ValueError):
                send(key, epoch)
        self.assertEqual(self.transport.outgoing(self.p)["rep1"]["id"], old)
        current = send()
        self.assertEqual(self.transport.outgoing(self.p)["rep1"]["id"], current)
        self.assertEqual(len(self.mail.rows("rep-out-" + dev)), 1)
        self.transport.queue(self.b, token+"closed", dev, stream=stream, epoch=0)
        with self.assertRaises(ValueError):
            send()
        with self.assertRaises(ValueError):
            self.transport.queue(self.b, "alt://reputation/v1/test", dev, stream=stream, epoch=9, automatic=True)

    def test_persistent_queue_ack_and_authenticated_binding(self):
        token = "alt://reputation/v1/example"
        ident = self.transport.queue(self.b, token)
        self.assertEqual(ident, hashlib.sha256(token.encode()).hexdigest())
        self.assertEqual(self.p["next"], 0)
        self.mail.db.close()
        self.mail = Mailbox(self.path, self.key)
        self.sync.mail = self.mail
        self.assertEqual(self.transport.outgoing(self.p)["rep1"], {"id":ident,"token":token})
        other = {"id":"c"*64,"dev":"2"*64,"auth":"r"*43}
        self.transport.receive(other, {"repAcks1":[ident]})
        self.assertIsNotNone(self.transport.outgoing(self.p).get("rep1"))
        self.transport.receive(self.p, {"repAcks1":[ident]})
        self.assertNotIn("rep1", self.transport.outgoing(self.p))

    def test_inbox_requires_explicit_ack_and_replay_stays_seen(self):
        token = "alt://reputation/v1/another"
        ident = hashlib.sha256(token.encode()).hexdigest()
        payload = {"rep1":{"id":ident,"token":token}}
        self.transport.receive(self.p, payload)
        expected = {"id":ident,"sender":self.b,"device":self.p["dev"],"token":token}
        self.assertEqual(self.transport.next(), expected)
        self.assertEqual(self.transport.outgoing(self.p)["repAcks1"], [])
        self.transport.receive(self.p, payload)
        self.assertEqual(len(self.mail.rows("rep-in")), 1)
        with self.assertRaises(ValueError):
            self.transport.acknowledge(self.a, self.p["dev"], ident)
        self.transport.acknowledge(self.b, self.p["dev"], ident)
        self.assertIsNone(self.transport.next())
        self.transport.receive(self.p, payload)
        self.assertIsNone(self.transport.next())
        self.assertEqual(self.transport.outgoing(self.p)["repAcks1"], [ident])
        self.assertNotIn(token.encode(), self.path.read_bytes())

    def test_rejects_tampering_unknown_peer_and_large_records(self):
        with self.assertRaises(ValueError):
            self.transport.queue(self.a, "alt://reputation/v1/x")
        with self.assertRaises(ValueError):
            self.transport.queue(self.b, "alt://reputation/v1/" + "a"*60000)
        with self.assertRaises(ValueError):
            self.transport.receive(self.p, {"rep1":{"id":"a"*64,"token":"alt://reputation/v1/x"}})
        self.assertIsNone(self.transport.next())

    def test_removed_contact_cannot_be_read_or_acknowledged(self):
        token = "alt://reputation/v1/content"
        ident = hashlib.sha256(token.encode()).hexdigest()
        self.transport.receive(self.p, {"rep1":{"id":ident,"token":token}})
        self.sync.peers.clear()
        self.assertIsNone(self.transport.next())
        with self.assertRaises(ValueError):
            self.transport.acknowledge(self.b, self.p["dev"], ident)

    def test_rejection_does_not_confirm_or_block_other_messages(self):
        first = "alt://reputation/v1/first"
        second = "alt://reputation/v1/second"
        ids = [hashlib.sha256(token.encode()).hexdigest() for token in (first, second)]
        for token, ident in zip((first, second), ids):
            self.transport.receive(self.p, {"rep1":{"id":ident,"token":token}})
        self.transport.acknowledge(self.b, self.p["dev"], ids[0], discard=True)
        self.assertEqual(self.transport.next()["id"], ids[1])
        outbound = self.transport.outgoing(self.p)
        self.assertEqual(outbound["repAcks1"], [])
        self.assertEqual(outbound["repRejects1"], [ids[0]])
        self.transport.receive(self.p, {"rep1":{"id":ids[0],"token":first}})
        self.assertEqual(len(self.mail.rows("rep-in")), 1)

    def test_confirmation_rotation_covers_large_receipt_backlog(self):
        now = __import__("time").time()
        for number in range(70):
            ident = format(number, "064x")
            self.mail.put("rep-ack-"+self.p["dev"], "", ident, ident, int(now)+100)
        batches = [self.transport.outgoing(self.p)["repAcks1"] for _ in range(3)]
        self.assertEqual(len(set().union(*map(set, batches))), 70)

    def test_global_outbox_quota_is_atomic_and_retry_is_idempotent(self):
        for n in range(128):
            slot="rep-out-"+format(n, "064x")
            self.mail.put(slot, "", "x", {"id":"a"*64}, int(__import__("time").time())+100)
        with self.assertRaises(ValueError):
            self.transport.queue(self.b, "alt://reputation/v1/new")
        self.assertEqual(self.mail.rows("rep-out-"+self.p["dev"]), [])
        self.mail.remove("rep-out-"+format(0,"064x"),"x")
        token="alt://reputation/v1/new"
        self.assertEqual(self.transport.queue(self.b,token),self.transport.queue(self.b,token))


if __name__ == "__main__":
    unittest.main()
