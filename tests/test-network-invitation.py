"""Принятие сети возможно только в выбранном проверенном быстром профиле."""
import os
from pathlib import Path
import runpy
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from cryptography.exceptions import InvalidTag, InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

api=runpy.run_path(str(Path(__file__).resolve().parents[1]/"browser/tor-browser/linux/contact_sync.py"))


class Invitations(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.now=int(time.time())
        self.a,self.b,self.c=(self.make(person,dev) for person,dev in (("a","1"),("b","2"),("c","3")))
        self.ab,self.ba=self.pair(self.a,self.b)
        self.ac,self.ca=self.pair(self.a,self.c)
        self.seed,self.read=os.urandom(32),os.urandom(32)
        self.pub=Ed25519PrivateKey.from_private_bytes(self.seed).public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)
        self.config=dict(issuer=self.pub.hex(),readKey=self.read.hex(),mirrors=["202::1"])
        self.a.mail.put("network-member","","current",self.config,2**62)
        cat=self.a.network.catalog()
        self.packet=self.a.network.api["issue"]([dict(address="201::1",pin="a"*64,access="b"*64)],self.seed,self.read,7,self.now)
        cat.accept(self.packet)

    def make(self,person,device):
        path=Path(self.tmp.name)/(person+".sqlite")
        mail=api["Mailbox"](path,os.urandom(32))
        self.addCleanup(mail.db.close)
        s=SimpleNamespace(me={"id":person*64},self_device=device*64,mail=mail,peers={},path=path)
        self.open_invitations(s)
        return s

    def open_invitations(self,s):
        s.network=api["NetworkInvitations"](s)
        read=s.network.api["open_network"]
        # Установленная на тестовом компьютере сеть не должна влиять на пустой профиль.
        s.network.api["open_network"]=lambda sync:read(sync,Path(self.tmp.name)/"no-machine-enrollment.json")

    def pair(self,x,y):
        k=os.urandom(32)
        def peer(node,remote):
            p=dict(id=remote.me["id"],dev=remote.self_device,key=k,since=0)
            node.peers[p["dev"]]=p
            return p
        return peer(x,y),peer(y,x)

    def offer(self):
        self.a.network.issue(self.ab)
        return self.a.network.outgoing(self.ab)

    def test_targeted_consent_and_persistence(self):
        sent=self.offer()
        self.assertEqual(self.a.network.outgoing(self.ac),{})
        self.b.network.receive(self.ba,sent)
        self.assertIsNone(self.b.network.catalog())
        notice,=self.b.network.pending()
        self.assertEqual(notice["sender"],self.a.me["id"])
        self.assertNotIn("readKey",notice)
        self.a.network.receive(self.ab,self.b.network.outgoing(self.ba))
        self.assertEqual(self.a.network.outgoing(self.ab),{})
        self.open_invitations(self.b)
        self.b.network.decide(notice["id"],True)
        self.open_invitations(self.b)
        self.assertEqual(self.b.network.catalog().rev,7)
        self.assertEqual(self.b.network.catalog().read_key,self.read)
        self.assertEqual(self.b.network.pending(),[])
        self.b.network.receive(self.ba,sent)
        self.assertEqual(self.b.network.pending(),[])
        data=self.b.path.read_bytes()
        self.assertNotIn(self.read.hex().encode(),data)
        self.assertNotIn(self.a.self_device.encode(),data)
        self.assertNotIn(self.seed.hex().encode(),str(sent).encode())
        with self.assertRaises(ValueError):self.b.network.decide(notice["id"],True)

    def test_decline_replay_expiry_and_removed_contact(self):
        sent=self.offer()
        self.b.network.receive(self.ba,sent)
        offer=sent["networkOffer"]["id"]
        self.b.network.decide(offer,False)
        self.b.network.receive(self.ba,sent)
        self.assertEqual(self.b.network.pending(),[])
        self.assertIsNone(self.b.network.catalog())
        sent=self.offer()
        self.b.network.receive(self.ba,sent)
        self.ba["since"]=self.now+60
        self.assertEqual(self.b.network.pending(),[])
        with self.assertRaises(ValueError):self.b.network.decide(sent["networkOffer"]["id"],True)
        self.ba["since"]=0
        until=self.b.network.pending()[0]["until"]
        with patch("time.time",return_value=until):
            self.assertEqual(self.b.network.pending(),[])
            with self.assertRaises(ValueError):self.b.network.decide(sent["networkOffer"]["id"],True)
        del self.b.peers[self.ba["dev"]]
        with self.assertRaises(ValueError):self.b.network.decide(sent["networkOffer"]["id"],True)
        self.assertIsNone(self.b.network.catalog())

    def test_wrong_recipient_forged_snapshot_and_wrong_read_key(self):
        sent=self.offer()
        with self.assertRaises(InvalidTag):self.c.network.receive(self.ca,sent)
        env=sent["networkOffer"]
        label="network-invite-v1:"+self.b.self_device
        original=api["unseal"](self.ab["key"],label,env["box"])
        for changes,exception in ((dict(target=self.c.me["id"]),ValueError),
                                  (dict(packet=api["b64"](self.packet[:-1]+bytes([self.packet[-1]^1]))),InvalidSignature),
                                  (dict(config=dict(self.config,readKey=os.urandom(32).hex())),InvalidTag),
                                  (dict(config=dict(self.config,mirrors=["::1"])),ValueError)):
            modified=dict(id=env["id"],box=api["seal"](self.ab["key"],label,dict(original,**changes)))
            with self.assertRaises(exception):self.b.network.receive(self.ba,dict(networkOffer=modified))
        self.assertFalse(self.b.network.pending())
        self.assertIsNone(self.b.network.catalog())

    def test_existing_trust_wins_even_if_changed_between_preview_and_accept(self):
        sent=self.offer()
        self.b.network.receive(self.ba,sent)
        other=dict(self.config,issuer=os.urandom(32).hex())
        self.b.mail.put("network-member","","current",other,2**62)
        with self.assertRaisesRegex(ValueError,"другой сети"):
            self.b.network.decide(sent["networkOffer"]["id"],True)
        self.assertEqual(self.b.network.catalog().public.hex(),other["issuer"])
        self.assertEqual(self.b.network.catalog().rev,0)

    def test_unenrolled_or_expired_issuer_cannot_invite(self):
        with self.assertRaises(ValueError):self.b.network.issue(self.ba)
        with patch("time.time",return_value=self.now+2*86400):
            with self.assertRaises(ValueError):self.a.network.issue(self.ab)


if __name__=="__main__":unittest.main()
