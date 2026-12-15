"""Изолированное основание анонимной доставки; mock SOCKS не является сетью Tor."""
import asyncio
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import os
from pathlib import Path
import runpy
import socket
import ssl
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'browser/tor-browser/linux'))
sys.path.insert(0,str(ROOT/'scripts'))
api=runpy.run_path(str(ROOT/'browser/tor-browser/linux/anonymous_reputation_transport.py'))


def cert_pair(root, label):
    key=ed25519.Ed25519PrivateKey.generate()
    name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'AltNet test '+label)])
    now=datetime.now(timezone.utc)
    cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=1))
          .not_valid_after(now+timedelta(days=1)).add_extension(x509.BasicConstraints(ca=False,path_length=None),critical=True)
          .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH,ExtendedKeyUsageOID.SERVER_AUTH]),critical=False)
          .sign(key,algorithm=None))
    pem=cert.public_bytes(serialization.Encoding.PEM)
    private=key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption())
    cp=root/(label+'.pem'); kp=root/(label+'.key')
    cp.write_bytes(pem);kp.write_bytes(private);os.chmod(kp,0o600)
    return cp,kp,pem,cert.public_bytes(serialization.Encoding.DER)


def context(pair, peer, server):
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version=ctx.maximum_version=ssl.TLSVersion.TLSv1_3
    ctx.check_hostname=False
    ctx.verify_mode=ssl.CERT_REQUIRED
    ctx.verify_flags |= getattr(ssl,'VERIFY_X509_PARTIAL_CHAIN',0)
    ctx.load_cert_chain(pair[0],pair[1])
    ctx.load_verify_locations(cadata=peer[2].decode())
    ctx.set_alpn_protocols([api['PROTOCOL']])
    if server:ctx.num_tickets=0
    return ctx


def onion():
    pub=os.urandom(32)
    digest=hashlib.sha3_256(b'.onion checksum'+pub+b'\x03').digest()[:2]
    return base64.b32encode(pub+digest+b'\x03').decode().lower()+'.onion'


class TorTransport(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='altanon-',dir=os.environ.get('TMPDIR'))
        self.addCleanup(self.tmp.cleanup)
        # WSL's H: filesystem does not support Unix sockets; the socket itself
        # lives only in tmpfs and is removed after the test. Keys stay on H:.
        self.sockdir=tempfile.TemporaryDirectory(prefix='altanon-',dir='/dev/shm')
        self.addCleanup(self.sockdir.cleanup)
        self.root=Path(self.tmp.name)
        self.a=cert_pair(self.root,'a'); self.b=cert_pair(self.root,'b'); self.c=cert_pair(self.root,'c')
        self.proxy=Path(self.sockdir.name)/'socks';self.saved=set();self.active=True;self.allow_save=True;self.attempts=[]
        self.save_entered=None;self.save_resume=None
        globals_=api['tor_socket'].__globals__
        original=globals_['allowed_proxies'];globals_['allowed_proxies']=lambda:(self.proxy,)
        self.addCleanup(lambda:globals_.__setitem__('allowed_proxies',original))
        self.listener=socket.socket();self.listener.bind(('127.0.0.1',0));self.listener.listen()
        async def save(ident,token):
            if not self.allow_save:return False
            if self.save_entered is not None:
                self.save_entered.set()
                await self.save_resume.wait()
            self.saved.add((ident,token));return True
        self.server_ctx=context(self.b,self.a,True)
        self.allowed=lambda:self.active
        self.reply_ctx=context(self.b,self.a,False)
        self.reply_host=onion()
        self.reply_channel=api['DeliveryChannel'](
            (self.proxy,self.reply_host,self.reply_ctx,self.a[3],self.allowed),save)
        self.addCleanup(self.reply_channel.close)
        self.server=await api['serve_onion_listener'](self.listener,self.server_ctx,self.a[3],
            current=self.allowed,save_verified=save,channel=self.reply_channel)
        self.proxy_tasks=set()
        self.proxyserver=await asyncio.start_unix_server(self._fake_socks,path=str(self.proxy))
        self.addAsyncCleanup(self._close)

    async def _close(self):
        self.reply_channel.close()
        self.server.close();self.proxyserver.close()
        await self.server.wait_closed();await self.proxyserver.wait_closed()
        # Closing the listening socket does not finish existing SOCKS relays.
        # Let both ends observe EOF before the per-test loop is destroyed.
        pending=tuple(self.proxy_tasks)
        if pending:
            await asyncio.wait_for(asyncio.gather(*pending),3)

    async def _fake_socks(self,reader,writer):
        self.proxy_tasks.add(asyncio.current_task())
        remote=None; tasks=[]
        try:
            assert await reader.readexactly(3)==b'\x05\x01\x02'
            writer.write(b'\x05\x02');await writer.drain()
            header=await reader.readexactly(2); assert header[0]==1
            user=await reader.readexactly(header[1]);plen=(await reader.readexactly(1))[0]
            isolation=await reader.readexactly(plen)
            assert user==b'<torS0X>0' and len(isolation)==64
            self.attempts.append(isolation)
            writer.write(b'\x01\x00');await writer.drain()
            hdr=await reader.readexactly(5);assert hdr[:4]==b'\x05\x01\x00\x03'
            host=await reader.readexactly(hdr[4]);port=await reader.readexactly(2)
            assert host.endswith(b'.onion') and port==b'\x01\xbb'
            if getattr(self,'first_open',None) and not self.first_open.is_set():
                self.first_open.set()
                self.first_bytes=await reader.read(1)
                self.first_closed.set()
                return
            target,remote=await asyncio.open_connection('127.0.0.1',self.server.sockets[0].getsockname()[1])
            writer.write(b'\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00');await writer.drain()
            async def forward(src,dst):
                while data:=await src.read(65536):
                    dst.write(data);await dst.drain()
            tasks=[asyncio.create_task(forward(reader,remote)),asyncio.create_task(forward(target,writer))]
            await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
        except (OSError,asyncio.IncompleteReadError,ConnectionError):
            pass
        finally:
            for task in tasks:task.cancel()
            streams=[s for s in (remote,writer) if s is not None]
            for stream in streams:stream.close()
            await asyncio.gather(*tasks,*(s.wait_closed() for s in streams),return_exceptions=True)
            self.proxy_tasks.discard(asyncio.current_task())

    async def test_pinned_tls_and_retries_with_isolated_socks(self):
        token='alt://reputation/v1/test-document'
        ident=hashlib.sha256(token.encode()).hexdigest()
        result=await api['send_one'](self.proxy,onion(),context(self.a,self.b,False),self.b[3],token,current=lambda:self.active)
        self.assertEqual(result,ident);self.assertEqual(self.saved,{(ident,token)})
        await api['send_one'](self.proxy,onion(),context(self.a,self.b,False),self.b[3],token,current=lambda:self.active)
        self.assertEqual(len(self.saved),1);self.assertNotEqual(*self.attempts)

    async def _recover(self,cert):
        self.first_open=asyncio.Event()
        self.first_closed=asyncio.Event()
        pool=asyncio.Semaphore(1)
        current=lambda:self.active
        signal=api['RouteSignal'](pool,current)
        token='alt://reputation-graph/v2/queued'
        task=asyncio.create_task(api['send_one'](self.proxy,onion(),context(self.a,self.b,False),
                                cert,token,current=current,spare=signal))
        try:
            await asyncio.wait_for(self.first_open.wait(),2)
            self.assertEqual(len(self.attempts),1)
            signal.refreshed=signal.received=True
            signal.ready.set()
            return await asyncio.wait_for(task,3)
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
            await asyncio.wait_for(self.first_closed.wait(),2)
            self.assertEqual(self.first_bytes,b'')
            self.assertEqual(len(self.attempts),2)
            self.assertNotEqual(*self.attempts)
            self.assertTrue(signal.used and signal.won)
            self.assertFalse(pool.locked())

    async def test_parallel_winner_gets_only_document_after_mutual_tls(self):
        token='alt://reputation-graph/v2/queued'
        ident=await self._recover(self.b[3])
        self.assertEqual(ident,hashlib.sha256(token.encode()).hexdigest())
        self.assertEqual(self.saved,{(ident,token)})

    async def test_parallel_winner_with_wrong_pin_gets_nothing(self):
        with self.assertRaises(ValueError):
            await self._recover(self.c[3])
        self.assertEqual(self.saved,set())

    def duplex_pair(self, protocols=None):
        offered=[api['DUPLEX'],api['SERIES'],api['PROTOCOL']]
        self.server_ctx.set_alpn_protocols(protocols or offered)
        ctx=context(self.a,self.b,False)
        ctx.set_alpn_protocols(offered)
        self.reply_ctx.set_alpn_protocols(offered)
        self.replies=set()
        async def receive(ident,token):
            self.replies.add((ident,token))
            return self.allow_save
        self.channel=api['DeliveryChannel']((self.proxy,onion(),ctx,self.b[3],self.allowed),receive)
        self.addCleanup(self.channel.close)
        self.progress=[]
        async def send(value,*,reverse=False):
            channel=self.reply_channel if reverse else self.channel
            token='alt://reputation-graph/v2/'+value
            ident=await api['send_one'](*channel.binding[:4],token,current=self.allowed,
                                         progress=self.progress.append,channel=channel)
            self.assertEqual(ident,hashlib.sha256(token.encode()).hexdigest())
            self.assertIn((ident,token),self.replies if reverse else self.saved)
        return send

    async def test_duplex_response_and_crossed_documents_use_one_authenticated_stream(self):
        send=self.duplex_pair()
        await send('initial')
        await send('reply',reverse=True)
        await asyncio.gather(send('edit'),send('withdraw',reverse=True))
        self.assertEqual((len(self.saved),len(self.replies)),(2,2))
        self.assertEqual(self.progress.count('reused'),3)
        self.assertEqual(len(self.attempts),1)

    async def test_duplex_no_wrong_route_or_unconfirmed_reply(self):
        send=self.duplex_pair()
        await send('initial')
        with self.assertRaises(ValueError):
            await api['send_one'](self.proxy,onion(),self.reply_ctx,self.a[3],
                'alt://reputation-graph/v2/wrong',current=self.allowed,channel=self.reply_channel)
        self.assertFalse(self.replies)
        self.allow_save=False
        with self.assertRaises((ValueError,OSError)):
            await send('declined',reverse=True)
        self.assertFalse(self.reply_channel.streams)
        self.assertNotIn('reused',self.progress)
        self.assertEqual(len(self.attempts),1)

    async def test_duplex_revocation_during_save_prevents_receipt(self):
        send=self.duplex_pair()
        await send('initial')
        self.save_entered=asyncio.Event()
        self.save_resume=asyncio.Event()
        job=asyncio.create_task(send('again'))
        await asyncio.wait_for(self.save_entered.wait(),2)
        self.active=False
        self.save_resume.set()
        with self.assertRaises((ValueError,OSError)):
            await job
        with self.assertRaises(ValueError):
            await send('late',reverse=True)
        self.assertFalse(self.replies)
        self.assertNotIn('reused',self.progress)

    async def test_duplex_respects_limit_and_idle_expiry(self):
        send=self.duplex_pair()
        for n in range(5):
            await send(str(n))
        self.assertEqual(len(self.attempts),2)
        self.channel.streams[False].expires=0
        await send('fresh')
        self.assertEqual(len(self.attempts),3)

    async def test_duplex_falls_back_to_series_or_single_document(self):
        send=self.duplex_pair([api['SERIES'],api['PROTOCOL']])
        await send('1')
        await send('2')
        self.assertEqual(len(self.attempts),1)
        self.assertFalse(self.reply_channel.streams)
        self.channel.close()
        self.server_ctx.set_alpn_protocols([api['PROTOCOL']])
        await send('3')
        await send('4')
        self.assertEqual(len(self.attempts),3)
        self.assertFalse(self.channel.streams)

    async def test_duplex_previous_receipt_for_same_document_is_not_a_new_ack(self):
        send=self.duplex_pair()
        write=api['_write']
        receipts=[]
        async def replay(writer,frame):
            if frame.get('status')=='saved':
                receipts.append(frame)
                frame=receipts[0]
            await write(writer,frame)
        with patch.dict(write.__globals__,_write=replay):
            await send('repeated')
            with self.assertRaises((ValueError,OSError)):
                await send('repeated')
        self.assertEqual(len(receipts),2)
        self.assertEqual(receipts[0]['id'],receipts[1]['id'])
        self.assertNotEqual(receipts[0]['ref'],receipts[1]['ref'])
        self.assertFalse(self.channel.streams)
        self.assertNotIn('reused',self.progress)

    async def test_duplex_unsolicited_receipt_and_idle_shutdown(self):
        send=self.duplex_pair()
        await send('one')
        stream=self.channel.streams[False]
        peer=self.reply_channel.streams[True]
        await api['_write'](peer.writer,{'id':'1'*64,'ref':'2'*32,'status':'saved'})
        await asyncio.wait_for(stream.task,2)
        await asyncio.wait_for(peer.task,2)
        self.assertFalse(self.channel.streams or self.reply_channel.streams)
        with patch.dict(api['_write'].__globals__,IDLE_SECONDS=.2):
            await send('two')
            await asyncio.sleep(.5)
        self.assertFalse(self.channel.streams or self.reply_channel.streams)
        self.assertEqual(len(self.attempts),2)

    async def test_duplex_client_refuses_other_device_pin(self):
        self.duplex_pair()
        host=self.channel.binding[1]
        context_a=self.channel.binding[2]
        other=api['DeliveryChannel']((self.proxy,host,context_a,self.c[3],self.allowed),
                                      self.channel.save_verified)
        self.addCleanup(other.close)
        with self.assertRaises(ValueError):
            await api['send_one'](self.proxy,host,context_a,self.c[3],
                                   'alt://reputation-graph/v2/invalid-peer',
                                   current=self.allowed,channel=other)
        self.assertFalse(other.streams or self.saved or self.replies)

    async def test_duplex_cannot_push_document_ahead_of_initial_receipt(self):
        send=self.duplex_pair()
        write=api['_write']
        async def early(writer,frame):
            if frame.get('status')=='saved':
                token='alt://reputation-graph/v2/early'
                frame={'id':api['_token'](token),'ref':'0'*32,'token':token}
            await write(writer,frame)
        with patch.dict(write.__globals__,_write=early):
            with self.assertRaises((ValueError,OSError)):
                await send('first')
        self.assertFalse(self.channel.streams or self.replies)

    async def test_duplex_disconnect_during_save_retries_with_fresh_isolation(self):
        send=self.duplex_pair()
        await send('initial')
        self.save_entered=asyncio.Event()
        self.save_resume=asyncio.Event()
        sending=asyncio.create_task(send('delayed'))
        await asyncio.wait_for(self.save_entered.wait(),2)
        stream=self.reply_channel.streams[True]
        self.reply_channel.close()
        self.save_resume.set()
        await asyncio.wait_for(stream.task,2)
        with self.assertRaises((ValueError,OSError)):
            await asyncio.wait_for(sending,2)
        await send('delayed')
        self.assertEqual(len(self.attempts),2)
        self.assertNotEqual(*self.attempts)
        self.assertEqual(len(self.saved),2)
        self.assertNotIn('reused',self.progress)

    def series_sender(self, legacy=False):
        protocols=[api['SERIES'],api['PROTOCOL']]
        if not legacy:self.server_ctx.set_alpn_protocols(protocols)
        ctx=context(self.a,self.b,False)
        ctx.set_alpn_protocols(protocols)
        channel=api['DeliveryChannel']()
        self.addCleanup(channel.close)
        progress=[]
        current=lambda:self.active
        async def send(host,i):
            token='alt://reputation-graph/v2/entry-'+str(i)
            ident=await api['send_one'](self.proxy,host,ctx,self.b[3],token,current=current,
                                         channel=channel,progress=progress.append)
            self.assertIn((ident,token),self.saved)
        return send,channel,progress

    async def test_series_uses_two_connections_for_five_distinct_receipts(self):
        send,channel,progress=self.series_sender()
        host=onion()
        for i in range(5):await send(host,i)
        self.assertEqual(len(self.saved),5)
        self.assertEqual(len(self.attempts),2)
        self.assertNotEqual(*self.attempts)
        self.assertEqual(progress.count('reused'),3)
        channel.close()
        self.assertIsNone(channel.pending)
        self.assertIsNone(channel.timer)

    async def test_series_old_receiver_still_gets_one_document_per_connection(self):
        send,channel,progress=self.series_sender(legacy=True)
        host=onion()
        for i in range(2):await send(host,i)
        self.assertIsNone(channel.pending)
        self.assertEqual(len(self.attempts),2)
        self.assertNotIn('reused',progress)

    async def test_series_expiry_and_different_destination_require_new_connection(self):
        send,channel,progress=self.series_sender()
        host=onion()
        await send(host,1)
        self.assertIsNotNone(channel.timer)
        channel.pending=(*channel.pending[:-1],0)
        await send(host,2)
        await send(onion(),3)
        self.assertEqual(len(self.attempts),3)
        self.assertNotIn('reused',progress)

    async def test_series_no_receipt_for_failed_save_or_locked_profile(self):
        send,channel,progress=self.series_sender()
        host=onion()
        await send(host,1)
        self.allow_save=False
        with self.assertRaises((OSError,ValueError,asyncio.IncompleteReadError)):
            await send(host,2)
        self.assertIsNone(channel.pending)
        self.allow_save=True
        await send(host,3)
        self.active=False
        with self.assertRaises(ValueError):await send(host,4)
        self.assertEqual(len(self.saved),2)
        self.assertNotIn('reused',progress)

    async def test_wrong_recipient_certificate_and_profile_close_fail_closed(self):
        token='alt://reputation/v1/secret'
        with self.assertRaises((ValueError,ssl.SSLError,ConnectionError,asyncio.IncompleteReadError)):
            await api['send_one'](self.proxy,onion(),context(self.a,self.b,False),self.c[3],token,current=lambda:self.active)
        self.assertEqual(self.saved,set())
        self.active=False
        with self.assertRaises(ValueError):
            await api['send_one'](self.proxy,onion(),context(self.a,self.b,False),self.b[3],token,current=lambda:self.active)

    async def test_queue_is_encrypted_and_survives_restart(self):
        key=os.urandom(32);path=self.root/'out.sqlite';token='alt://reputation/v1/private-marker';peer='a'*64
        box=api['Outbox'](path,key);ident=box.queue(peer,token);box.close()
        self.assertNotIn(token.encode(),path.read_bytes());self.assertNotIn(peer.encode(),path.read_bytes())
        box=api['Outbox'](path,key)
        self.assertEqual(box.pending(peer)[0]['id'],ident)
        box.acknowledged(peer,ident);self.assertEqual(box.pending(peer),[]);box.close()

    async def test_offline_queue_never_silently_expires_and_limit_is_explicit(self):
        box=api['Outbox'](self.root/'bounded.sqlite',os.urandom(32));self.addCleanup(box.close)
        peer='b'*64
        first=box.queue(peer,'alt://reputation/v1/first')
        with patch('contact_sync.time.time',return_value=time.time()+40*365*86400):
            self.assertEqual(box.pending(peer)[0]['id'],first)
            box.mail.prune()
            self.assertEqual(box.pending(peer)[0]['id'],first)
        for i in range(127):box.queue(peer,'alt://reputation/v1/entry-'+str(i))
        with self.assertRaises(ValueError):box.queue(peer,'alt://reputation/v1/queue-full')
        self.assertEqual(len(box.pending(peer)),128)
        box.cancel(peer,first)
        box.queue(peer,'alt://reputation/v1/after-cancel')
        self.assertEqual(len(box.pending(peer)),128)

    async def test_queue_only_clears_after_authenticated_saved_response(self):
        key=os.urandom(32);box=api['Outbox'](self.root/'retry.sqlite',key)
        self.addCleanup(box.close)
        token='alt://reputation/v1/signed-example';peer='a'*64
        ident=box.queue(peer,token)
        with self.assertRaises((ValueError,ssl.SSLError,ConnectionError,asyncio.IncompleteReadError)):
            await api['flush_one'](box,peer,self.proxy,onion(),context(self.a,self.b,False),self.c[3],current=lambda:self.active)
        self.assertEqual(box.pending(peer)[0]['id'],ident)
        self.assertEqual(await api['flush_one'](box,peer,self.proxy,onion(),context(self.a,self.b,False),self.b[3],current=lambda:self.active),ident)
        self.assertEqual(box.pending(peer),[])

    async def test_queue_rejects_malformed_or_unsupported_documents(self):
        box=api['Outbox'](self.root/'invalid.sqlite',os.urandom(32));self.addCleanup(box.close)
        for token in ('alt://reputation/v1/кириллица', 'alt://reputation/v1/contains space',
                      'alt://reputation/v2/standalone-event', 'alt://reputation-graph/v2/',
                      'alt://reputation-graph/v2/noncanonical='):
            with self.assertRaises(ValueError):box.queue('a'*64,token)
        self.assertEqual(box.pending('a'*64),[])

    async def test_v2_history_is_retained_until_verified_and_saved(self):
        box=api['Outbox'](self.root/'history.sqlite',os.urandom(32));self.addCleanup(box.close)
        peer='b'*64; token='alt://reputation-graph/v2/signed_history'
        ident=box.queue(peer,token)
        self.active=False
        with self.assertRaises(ValueError):
            await api['flush_one'](box,peer,self.proxy,onion(),context(self.a,self.b,False),self.b[3],current=lambda:self.active)
        self.assertEqual(box.pending(peer)[0]['id'],ident)
        self.active=True
        self.assertEqual(await api['flush_one'](box,peer,self.proxy,onion(),context(self.a,self.b,False),self.b[3],current=lambda:self.active),ident)
        self.assertIn((ident,token),self.saved)
        self.assertEqual(box.pending(peer),[])

    async def test_v2_rejected_by_verifier_remains_pending(self):
        box=api['Outbox'](self.root/'rejected-history.sqlite',os.urandom(32));self.addCleanup(box.close)
        peer='c'*64; token='alt://reputation-graph/v2/unverified_history'
        ident=box.queue(peer,token)
        self.allow_save=False
        with self.assertRaises((ValueError,ssl.SSLError,ConnectionError,asyncio.IncompleteReadError)):
            await api['flush_one'](box,peer,self.proxy,onion(),context(self.a,self.b,False),self.b[3],current=lambda:self.active)
        self.assertEqual(box.pending(peer)[0]['id'],ident)
        self.assertNotIn((ident,token),self.saved)

    async def test_lock_during_save_prevents_ack_but_callback_must_gate_its_write(self):
        box=api['Outbox'](self.root/'lock-history.sqlite',os.urandom(32));self.addCleanup(box.close)
        peer='d'*64; token='alt://reputation-graph/v2/lock_history'
        ident=box.queue(peer,token)
        self.save_entered=asyncio.Event();self.save_resume=asyncio.Event()
        pending=asyncio.create_task(api['flush_one'](box,peer,self.proxy,onion(),context(self.a,self.b,False),self.b[3],current=lambda:True))
        await asyncio.wait_for(self.save_entered.wait(),5)
        self.active=False;self.save_resume.set()
        with self.assertRaises((ValueError,ssl.SSLError,ConnectionError,asyncio.IncompleteReadError)):
            await pending
        self.assertEqual(box.pending(peer)[0]['id'],ident)
        # This deliberately unsafe test callback writes after lock. The absence
        # of ACK alone does not provide an atomic native lock or protect storage.
        self.assertIn((ident,token),self.saved)

    async def test_destination_must_be_onion_and_proxy_must_be_permitted(self):
        with self.assertRaises(ValueError):
            await api['tor_socket'](self.proxy,'127.0.0.1')
        with self.assertRaises(ValueError):
            await api['tor_socket'](Path('/tmp/untrusted-proxy'),onion())
        self.assertEqual(self.attempts,[])


if __name__=='__main__':unittest.main()
