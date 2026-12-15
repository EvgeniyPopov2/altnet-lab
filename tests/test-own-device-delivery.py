"""Изолированная очередь своих устройств: хранение, ACK, квоты и границы доверия."""
import hashlib
import asyncio
import base64
import os
from pathlib import Path
import runpy
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from unittest.mock import AsyncMock

api=runpy.run_path(str(Path(__file__).resolve().parents[1]/"browser/tor-browser/linux/contact_sync.py"))
Mailbox,Delivery=api["Mailbox"],api["OwnDeviceDelivery"]

class OwnDeviceQueue(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"mail.sqlite";self.key=os.urandom(32)
        self.owner="a"*64;self.own="1"*64;self.other="2"*64
        self.peer={"id":self.owner,"dev":self.other,"auth":"q"*43,"own":True,"next":9,"route":None}
        self.mail=Mailbox(self.path,self.key);self.addCleanup(lambda:self.mail.db.close())
        self.sync=SimpleNamespace(mail=self.mail,me={"id":self.owner},self_device=self.own,peers={self.other:self.peer})
        self.queue=Delivery(self.sync)
    def token(self,n):return "alt-device-sync-v2."+str(n)

    def test_roster_ack_is_distinct_from_data_sync(self):
        token="alt-device-roster-v1.fixture";version="b"*64
        ident=self.queue.queue(self.other,token,version)
        self.assertEqual(self.queue.status(self.other)["kind"],"roster")
        self.assertEqual(self.queue.status(self.other)["state"],"pending")
        self.queue.receive(self.peer,{"deviceAcks1":[ident]})
        self.assertEqual(self.queue.status(self.other)["state"],"accepted")
        self.assertEqual(self.queue.status(self.other)["kind"],"roster")
        # A later full data packet at the same state version must not be
        # deduplicated against an already acknowledged roster-only packet.
        data_id=self.queue.queue(self.other,self.token(9),version)
        self.assertNotEqual(data_id,ident)
        self.assertEqual(self.queue.status(self.other)["kind"],"data")
        self.assertEqual(self.queue.status(self.other)["state"],"pending")

    def test_long_offline_restart_and_ack(self):
        token=self.token(1);version="a"*64;ident=self.queue.queue(self.other,token,version)
        self.assertEqual(self.queue.status(self.other)["state"],"pending")
        self.assertEqual(self.queue.status(self.other)["route"],"searching")
        now=time.time()
        with patch("time.time",return_value=now+100*86400):
            self.mail.prune()
            self.assertEqual(self.queue.outgoing(self.peer)["device1"],{"id":ident,"token":token})
            self.assertEqual(self.queue.queue(self.other,self.token(2),version),ident)
        self.mail.db.close();self.mail=Mailbox(self.path,self.key);self.sync.mail=self.mail
        self.assertEqual(self.queue.outgoing(self.peer)["device1"]["id"],ident)
        self.queue.receive(self.peer,{"deviceAcks1":[ident]})
        self.assertEqual(self.queue.status(self.other)["state"],"accepted")
        self.assertNotIn("device1",self.queue.outgoing(self.peer))
        self.assertNotIn(token.encode(),self.path.read_bytes())

    def test_inbox_requires_ack_and_replays_idempotently(self):
        token=self.token(3);ident=hashlib.sha256(token.encode()).hexdigest()
        self.queue.receive(self.peer,{"device1":{"id":ident,"token":token},"deviceAcks1":[]})
        self.assertEqual(self.queue.next(),{"id":ident,"device":self.other,"token":token})
        self.assertEqual(self.queue.outgoing(self.peer)["deviceAcks1"],[])
        self.queue.acknowledge(self.other,ident)
        self.assertIsNone(self.queue.next())
        self.queue.receive(self.peer,{"device1":{"id":ident,"token":token},"deviceAcks1":[]})
        self.assertIsNone(self.queue.next())
        self.assertIn(ident,self.queue.outgoing(self.peer)["deviceAcks1"])

    def test_own_connection_cannot_use_contact_or_invitation_payload(self):
        with self.assertRaises(ValueError):self.queue.receive(self.peer,{"items":[],"card":"x"})
        with self.assertRaises(ValueError):self.queue.receive(self.peer,{"networkOffer":"x"})
        stranger={**self.peer,"id":"b"*64,"own":False}
        with self.assertRaises(ValueError):self.queue.receive(stranger,{"deviceAcks1":[]})
        with self.assertRaises(ValueError):self.queue.queue("3"*64,self.token(1),"a"*64)
        old=self.peer;self.sync.peers[self.other]={**old}
        with self.assertRaises(ValueError):self.queue.receive(old,{"deviceAcks1":[]})

    def test_bad_packet_does_not_block_other_pending_packets(self):
        ids=[]
        for i in range(2):
            token=self.token(i);ident=hashlib.sha256(token.encode()).hexdigest();ids.append(ident)
            self.queue.receive(self.peer,{"device1":{"id":ident,"token":token}})
        self.assertEqual({self.queue.next()["id"],self.queue.next()["id"]},set(ids))
        self.queue.acknowledge(self.other,ids[1])
        self.assertEqual(self.queue.next()["id"],ids[0])

    def test_quota_never_drops_unacknowledged_packets(self):
        for i in range(32):self.queue.queue(self.other,self.token(i),format(i,"064x"))
        before=self.mail.rows("device-out-"+self.other)
        with self.assertRaises(ValueError):self.queue.queue(self.other,self.token(33),"f"*64)
        self.assertEqual(self.mail.rows("device-out-"+self.other),before)

class RouteBoundary(unittest.IsolatedAsyncioTestCase):
    async def test_no_ipv4_socket_or_multicast_for_contacts_or_own_devices(self):
        import socket
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as root:
            pair=Path(root)/"pair";pair.mkdir()
            me={"id":"a"*64,"device":"1"*64,"certificate":base64.b64encode(b"cert").decode(),"address":"200::1"}
            lobby=SimpleNamespace(me=me,known={},pair=pair,bound=Mock(return_value=object()))
            sync=api["Sync"](lobby)
            sync.refresh_directory=AsyncMock()
            fake_server=SimpleNamespace(close=Mock(),wait_closed=AsyncMock())
            context=SimpleNamespace(minimum_version=None,maximum_version=None,num_tickets=None,load_cert_chain=Mock())
            peers=[{"id":"a"*64,"device":"2"*64,"key":base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("=")},
                   {"id":"b"*64,"device":"3"*64,"key":base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("=")}]
            settings={"peers":peers,"storage":base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("=")}
            armed=[True]
            def no_ipv4(event,args):
                if armed[0] and event=="socket.__new__" and len(args)>1 and args[1]==socket.AF_INET:
                    raise AssertionError("IPv4 socket is forbidden")
            sys.addaudithook(no_ipv4)
            try:
                with patch("ssl.SSLContext",return_value=context),patch("asyncio.start_server",new=AsyncMock(return_value=fake_server)):
                    await sync.start(settings,"test-card",[])
                    await asyncio.sleep(0)
                    self.assertEqual(sync.own_devices.status("2"*64)["route"],"searching")
                    self.assertFalse(hasattr(sync,"beacon"))
                    await sync.close()
            finally:armed[0]=False

if __name__=="__main__":unittest.main()
