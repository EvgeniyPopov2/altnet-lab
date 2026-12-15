"""QA: реальные mTLS входящие рамки на loopback, без Tor и аккаунтов."""
import hashlib
from pathlib import Path
import runpy
import unittest

base=Path(__file__).resolve().parent
Worker=runpy.run_path(str(base/'test-local-mtls-lease-child.py'))['Worker']
Worker.__init__.__globals__['CHILD']=base/'local-mtls-ingress-child.experimental.py'
TOKEN='alt://reputation/v1/dGVzdA'
def ident(token):return hashlib.sha256(token.encode('ascii')).hexdigest()


class LocalMutualTlsIngress(unittest.TestCase):
    def setUp(self):self.w=Worker();self.addCleanup(self.w.end)
    def inject(self,x,token=TOKEN):
        wire=ident(token);self.w.send({'id':2,'op':'inject','wireId':wire,'token':token})
        self.assertEqual(self.w.read(),{'id':2,'status':'inject-triggered'})
        message=self.w.read();self.assertEqual(message,{'event':'received','lease':x['lease'],'generation':1,
            'peerDER':x['peerDER'],'id':wire,'token':token})
        self.assertNotIn('sender',message);self.assertNotIn('device',message)
        return wire
    def test_ingress_and_ack_use_same_live_lease(self):
        x=self.w.open();wire=self.inject(x)
        self.w.send({'id':3,'op':'ack','lease':x['lease'],'generation':1,'wireId':wire,'delayMs':0})
        self.assertEqual(self.w.read(),{'id':3,'status':'sent'})
        self.w.send({'id':4,'op':'lock'});self.assertEqual(self.w.read(),{'id':4,'status':'closed'})
        self.assertEqual(self.w.proc.wait(timeout=10),0);self.assertIsNone(self.w.read())
    def test_just_under_document_limit(self):
        x=self.w.open();wire=self.inject(x,'alt://reputation/v1/'+'A'*59000)
        self.w.send({'id':3,'op':'ack','lease':x['lease'],'generation':1,'wireId':wire,'delayMs':0})
        self.assertEqual(self.w.read(),{'id':3,'status':'sent'})
        self.w.send({'id':4,'op':'lock'});self.assertEqual(self.w.read(),{'id':4,'status':'closed'})
    def test_forged_sender_field_revokes(self):
        x=self.w.open();self.w.send({'id':2,'op':'inject-extra','wireId':ident(TOKEN),'token':TOKEN})
        self.assertEqual(self.w.read(),{'id':2,'status':'inject-triggered'})
        self.assertEqual(self.w.read(),{'event':'revoked','lease':x['lease'],'generation':1})
        self.w.send({'id':3,'op':'lock'});self.assertEqual(self.w.read(),{'id':3,'status':'closed'})
    def test_bad_wire_hash_revokes_before_delivery(self):
        x=self.w.open();self.w.send({'id':2,'op':'inject','wireId':'f'*64,'token':TOKEN})
        self.assertEqual(self.w.read(),{'id':2,'status':'inject-triggered'})
        self.assertEqual(self.w.read(),{'event':'revoked','lease':x['lease'],'generation':1})
        self.w.send({'id':3,'op':'lock'});self.assertEqual(self.w.read(),{'id':3,'status':'closed'})
    def test_oversized_header_revokes_before_payload(self):
        x=self.w.open();self.w.send({'id':2,'op':'inject-oversize'})
        self.assertEqual(self.w.read(),{'id':2,'status':'inject-triggered'})
        self.assertEqual(self.w.read(),{'event':'revoked','lease':x['lease'],'generation':1})
        self.w.send({'id':3,'op':'lock'});self.assertEqual(self.w.read(),{'id':3,'status':'closed'})
    def test_duplicate_frame_revokes_and_no_ack(self):
        x=self.w.open();wire=self.inject(x)
        self.w.send({'id':3,'op':'inject','wireId':wire,'token':TOKEN})
        self.assertEqual(self.w.read(),{'id':3,'status':'inject-triggered'})
        self.assertEqual(self.w.read(),{'event':'revoked','lease':x['lease'],'generation':1})
        self.w.send({'id':4,'op':'ack','lease':x['lease'],'generation':1,'wireId':wire,'delayMs':0})
        self.assertIsNone(self.w.read());self.assertEqual(self.w.proc.wait(timeout=10),0)
    def test_partial_frame_timeout_revokes_before_eof(self):
        self.w.end();self.w=Worker('--short-frame-timeout');self.addCleanup(self.w.end)
        x=self.w.open();self.w.send({'id':2,'op':'inject-partial'})
        self.assertEqual(self.w.read(),{'id':2,'status':'inject-triggered'})
        self.assertEqual(self.w.read(),{'event':'revoked','lease':x['lease'],'generation':1})
        self.w.send({'id':3,'op':'lock'});self.assertEqual(self.w.read(),{'id':3,'status':'closed'})
    def test_ack_without_verified_received_frame_fails(self):
        x=self.w.open();self.w.send({'id':2,'op':'ack','lease':x['lease'],'generation':1,'wireId':ident(TOKEN),'delayMs':0})
        self.assertIsNone(self.w.read());self.assertEqual(self.w.proc.wait(timeout=10),0)
    def test_lock_cancels_pending_ack_after_received(self):
        x=self.w.open();wire=self.inject(x)
        self.w.send({'id':3,'op':'ack','lease':x['lease'],'generation':1,'wireId':wire,'delayMs':1000})
        self.w.send({'id':4,'op':'lock'})
        self.assertEqual(self.w.read(),{'id':3,'status':'cancelled'})
        self.assertEqual(self.w.read(),{'id':4,'status':'closed'})
        self.assertEqual(self.w.proc.wait(timeout=10),0);self.assertIsNone(self.w.read())
    def test_peer_eof_during_partial_frame_revokes(self):
        x=self.w.open();self.w.send({'id':2,'op':'inject-partial'})
        self.assertEqual(self.w.read(),{'id':2,'status':'inject-triggered'})
        self.w.send({'id':3,'op':'drop'})
        events=[self.w.read(),self.w.read()]
        self.assertIn({'id':3,'status':'drop-triggered'},events)
        self.assertIn({'event':'revoked','lease':x['lease'],'generation':1},events)
        self.w.send({'id':4,'op':'lock'});self.assertEqual(self.w.read(),{'id':4,'status':'closed'})


if __name__=='__main__':unittest.main()
