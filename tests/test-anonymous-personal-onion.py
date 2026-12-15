"""Изолированное управление onion: без запуска или изменения системного Tor."""
import base64
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import runpy
import socket
import sys
import time
import threading
import traceback
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'browser/tor-browser/linux'))
sys.path.insert(0,str(ROOT/'scripts'))
api=runpy.run_path(str(ROOT/'browser/tor-browser/linux/anonymous_personal_onion.py'))


def address():
    raw=os.urandom(32);version=b'\x03';checksum=hashlib.sha3_256(b'.onion checksum'+raw+version).digest()[:2]
    return base64.b32encode(raw+checksum+version).decode().lower()+'.onion'


class FakeTor:
    def __init__(self):
        self.host=address();self.key=b'ED25519-V3:'+base64.b64encode(os.urandom(64));self.requests=[];self.disabled=True
        self.open=[]

    @contextmanager
    def controller(self):
        a,b=socket.socketpair();self.open.extend([a,b]);fake=self
        class Stream:
            lines=[]
            def write(self,request):
                fake.requests.append(request)
                if request.startswith(b'GETCONF DisableNetwork'):
                    self.lines=[b'250-DisableNetwork='+str(int(fake.disabled)).encode()+b'\r\n',b'250 OK\r\n'];return
                rows=[b'250-ServiceID='+fake.host[:-6].encode()+b'\r\n']
                if b'NEW:ED25519-V3' in request:rows.append(b'250-PrivateKey='+fake.key+b'\r\n')
                self.lines=rows+[b'250 OK\r\n']
            def readline(self,limit):return self.lines.pop(0)
        try:yield a,Stream()
        finally:a.close();b.close()


class PersonalOnionTests(unittest.TestCase):
    def setUp(self):
        self.tor=FakeTor();self.active=True;self.stored=[];self.closed=[]
        self.auth=base64.b32encode(os.urandom(32)).rstrip(b'=')
    def open(self,**kwargs):
        return api['PersonalOnion'](self.tor.controller,self.auth,lambda *record:self.stored.append(record) or True,
                                    lambda:self.active,lambda:self.closed.append(True),
                                    offline_controller=self.tor.controller,**kwargs)
    def test_creation_restore_and_lock_closes_listener_and_controller(self):
        service=self.open();self.assertEqual(service.host,self.tor.host)
        self.assertEqual(self.stored,[(self.tor.host,self.tor.key,self.auth)])
        request=self.tor.requests[-1]
        self.assertIn(b'Flags=V3Auth',request);self.assertIn(b'ClientAuthV3='+self.auth,request)
        self.assertNotIn(b'Detach',request);self.assertIn(b'127.0.0.1:',request)
        self.active=False
        deadline=time.monotonic()+3
        while not service.closed and time.monotonic()<deadline:time.sleep(.03)
        self.assertTrue(service.closed);self.assertEqual(service.listener.fileno(),-1)
        deadline=time.monotonic()+3
        while not self.closed and time.monotonic()<deadline:time.sleep(.01)
        self.assertEqual(self.closed,[True])
        self.active=True
        restored=self.open(private_key=self.tor.key,expected_host=self.tor.host)
        self.assertEqual(restored.host,service.host);self.assertIn(self.tor.key,self.tor.requests[-1]);restored.close()

    def test_persist_precedes_network_onion_and_lock_during_persist_prevents_it(self):
        offline=FakeTor();network=FakeTor();network.host=offline.host
        calls=[]
        def persist(*_):
            calls.append(len(network.requests));self.active=False;return True
        with self.assertRaises(ValueError):
            api['PersonalOnion'](network.controller,self.auth,persist,lambda:self.active,lambda:None,
                                 offline_controller=offline.controller)
        self.assertEqual(calls,[0]);self.assertEqual(network.requests,[])

    def test_lock_while_network_controller_opens_prevents_announcement(self):
        offline=FakeTor();network=FakeTor();network.host=offline.host
        @contextmanager
        def locking_controller():
            with network.controller() as control:
                self.active=False
                yield control
        with self.assertRaises(ValueError):
            api['PersonalOnion'](locking_controller,self.auth,lambda *_:True,lambda:self.active,lambda:None,
                                 offline_controller=offline.controller)
        self.assertEqual(network.requests,[])
        self.assertTrue(all(s.fileno()==-1 for s in network.open))

    def test_restore_mismatch_cannot_overwrite_saved_state(self):
        offline=FakeTor();network=FakeTor();calls=[]
        with self.assertRaises(ValueError):
            api['PersonalOnion'](network.controller,self.auth,lambda *x:calls.append(x) or True,
                lambda:True,lambda:None,offline_controller=offline.controller,
                private_key=offline.key,expected_host=address())
        self.assertEqual(calls,[]);self.assertEqual(network.requests,[])

    def test_offline_generation_rejects_tor_with_network_enabled(self):
        self.tor.disabled=False
        with self.assertRaises(ValueError):self.open()
        self.assertFalse(any(b'ADD_ONION' in request for request in self.tor.requests))

    def test_callback_and_cleanup_errors_do_not_leak_secrets(self):
        secret='PRIVATE_SENTINEL_DO_NOT_LOG'
        def failing_persist(*_):raise RuntimeError(secret)
        with self.assertRaises(ValueError) as caught:
            api['PersonalOnion'](self.tor.controller,self.auth,failing_persist,lambda:True,lambda:None,
                                 offline_controller=self.tor.controller)
        self.assertNotIn(secret,''.join(traceback.format_exception(caught.exception)))
        @contextmanager
        def failing_controller():
            with self.tor.controller() as control:
                self.active=False
                yield control
            raise RuntimeError(secret)
        self.active=True
        with self.assertRaises(ValueError) as caught:
            api['PersonalOnion'](failing_controller,self.auth,lambda *_:True,lambda:self.active,lambda:None,
                                 offline_controller=self.tor.controller)
        self.assertNotIn(secret,''.join(traceback.format_exception(caught.exception)))

    def test_control_disconnect_stops_service(self):
        service=self.open()
        self.tor.open[-1].close()
        deadline=time.monotonic()+3
        while not service.closed and time.monotonic()<deadline:time.sleep(.03)
        self.assertTrue(service.closed);self.assertEqual(service.listener.fileno(),-1)
        deadline=time.monotonic()+3
        while not self.closed and time.monotonic()<deadline:time.sleep(.01)
        self.assertEqual(self.closed,[True])
        self.assertTrue(all(s.fileno()==-1 for s in self.tor.open))

    def test_blocked_callback_does_not_keep_service_or_control_open(self):
        entered=threading.Event();release=threading.Event()
        def blocking_callback():entered.set();release.wait(3)
        service=api['PersonalOnion'](self.tor.controller,self.auth,lambda *_:True,lambda:self.active,blocking_callback,
                                     offline_controller=self.tor.controller)
        try:
            self.active=False
            self.assertTrue(entered.wait(2))
            self.assertTrue(service.closed);self.assertEqual(service.listener.fileno(),-1)
            self.assertTrue(all(s.fileno()==-1 for s in self.tor.open))
        finally:release.set()

    def test_failing_controller_exit_still_closes_accepted_connections(self):
        @contextmanager
        def failing_exit():
            with self.tor.controller() as control:
                yield control
            raise RuntimeError('sensitive controller error')
        service=api['PersonalOnion'](failing_exit,self.auth,lambda *_:True,lambda:True,
                                     lambda:self.closed.append(True),offline_controller=self.tor.controller)
        service.close()
        self.assertTrue(service.closed);self.assertEqual(service.listener.fileno(),-1)
        self.assertEqual(self.closed,[True]);self.assertTrue(all(s.fileno()==-1 for s in self.tor.open))

    def test_close_cleans_up_if_callback_fails(self):
        def failing_callback():raise RuntimeError('sensitive callback error')
        service=api['PersonalOnion'](self.tor.controller,self.auth,lambda *_:True,lambda:True,failing_callback,
                                     offline_controller=self.tor.controller)
        service.close()
        self.assertTrue(service.closed);self.assertEqual(service.listener.fileno(),-1)
        self.assertTrue(all(s.fileno()==-1 for s in self.tor.open))

    def test_failed_storage_does_not_expose_listener_or_leave_control_open(self):
        with self.assertRaises(ValueError):
            api['PersonalOnion'](self.tor.controller,self.auth,lambda *_:False,lambda:True,lambda:None,
                                 offline_controller=self.tor.controller)
        self.assertTrue(all(s.fileno()==-1 for s in self.tor.open))

    def test_rejects_wrong_auth_and_wrong_saved_host(self):
        with self.assertRaises(ValueError):
            api['PersonalOnion'](self.tor.controller,b'A'*51+b'0',lambda *_:True,lambda:True,lambda:None,offline_controller=self.tor.controller)
        with self.assertRaises(ValueError):self.open(private_key=self.tor.key,expected_host=address())
        self.assertTrue(all(s.fileno()==-1 for s in self.tor.open))


if __name__=='__main__':unittest.main()
