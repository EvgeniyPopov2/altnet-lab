"""Отдельный Tor в tmpfs; реальные проверки выполняются с DisableNetwork."""
import base64
import asyncio
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'browser/tor-browser/linux'))
sys.path.insert(0, str(ROOT / 'scripts'))
from anonymous_tor_session import PrivateTorSession
from anonymous_tor_credentials import TorClientAuthLeases
from anonymous_personal_onion import PersonalOnion
import anonymous_reputation_transport as transport
from bridge_tor import command


@unittest.skipUnless(Path('/usr/bin/tor').is_file() and Path('/dev/shm').is_dir(), 'Требуется Linux с отдельным Tor')
class TestPrivateTorSession(unittest.TestCase):
    def session(self):
        state = {'open': True, 'mode': 'offline'}
        session = PrivateTorSession(mode='offline', current=lambda:state['open'],
                                    policy_current=lambda mode:state['mode']==mode)
        self.addCleanup(session.terminate)
        deadline = time.monotonic() + 15
        while not session.ready():
            if time.monotonic() >= deadline:
                self.fail('Отдельный Tor не создал сокеты')
            time.sleep(.05)
        return session, state

    def test_explicit_policy_and_no_fallback(self):
        with self.assertRaises(ValueError):
            PrivateTorSession(mode='bridge', current=lambda:True, policy_current=lambda _:True)
        with self.assertRaises(ValueError):
            PrivateTorSession(mode='direct', current=lambda:True, policy_current=lambda _:False)
        with self.assertRaises(ValueError):
            PrivateTorSession(mode='offline', current=lambda:False, policy_current=lambda _:True)

    def test_private_control_credentials_and_close(self):
        session, _ = self.session()
        root, proc = session._root, session._proc
        with session.controller() as (_, stream):
            self.assertIn(b'DisableNetwork=1', command(stream,b'GETCONF DisableNetwork').splitlines())
            reply = command(stream,b'ADD_ONION NEW:ED25519-V3 Flags=DiscardPK Port=443,127.0.0.1:9')
            host = next(line[10:].decode('ascii')+'.onion' for line in reply.splitlines() if line.startswith(b'ServiceID='))
        credentials = TorClientAuthLeases(session)
        with credentials.lease(host,b'x'*32):
            with session.controller() as (_, stream):
                self.assertIn(b'CLIENT '+host[:-6].encode(),command(stream,b'ONION_CLIENT_AUTH_VIEW'))
        with session.controller() as (_, stream):
            self.assertNotIn(b'CLIENT '+host[:-6].encode(),command(stream,b'ONION_CLIENT_AUTH_VIEW'))
        credentials.close()
        self.assertIsNotNone(proc.poll())
        self.assertFalse(root.exists())
        with self.assertRaises(RuntimeError):
            _ = session.socks

    def test_transport_rejects_forged_or_offline_owner_without_fallback(self):
        session, _ = self.session()
        with session.controller() as (_, stream):
            reply=command(stream,b'ADD_ONION NEW:ED25519-V3 Flags=DiscardPK Port=443,127.0.0.1:9')
            host=next(line[10:].decode('ascii')+'.onion' for line in reply.splitlines() if line.startswith(b'ServiceID='))
        class Forged:
            socks=Path('/run/tor/socks')
        class ForgedSession(PrivateTorSession):
            @property
            def socks(self):return Path('/run/tor/socks')
            def ready(self):return True
        class ForgedPath(type(Path())):
            def __eq__(self,other):return True
            def __str__(self):return '/tmp/attacker-socks'
        forged_session=object.__new__(ForgedSession)
        forged_path=ForgedPath('/run/tor/socks')
        with patch('anonymous_reputation_transport.asyncio.open_unix_connection') as connect:
            for forged in (Forged(),forged_session,forged_path):
                with self.assertRaises(ValueError):
                    asyncio.run(transport.tor_socket(forged,host))
            connect.assert_not_called()
        with self.assertRaises(RuntimeError):
            asyncio.run(transport.tor_socket(session,host))
        session.terminate()
        with self.assertRaises(RuntimeError):
            asyncio.run(transport.tor_socket(session,host))

    def test_client_authorization_is_confined_to_owned_process(self):
        first, _ = self.session()
        second, _ = self.session()
        self.assertNotEqual(first._proc.pid,second._proc.pid)
        with first.controller() as (_, stream):
            reply=command(stream,b'ADD_ONION NEW:ED25519-V3 Flags=DiscardPK Port=443,127.0.0.1:9')
            host=next(line[10:].decode('ascii')+'.onion' for line in reply.splitlines() if line.startswith(b'ServiceID='))
        credentials=TorClientAuthLeases(first)
        with credentials.lease(host,b'x'*32):
            with second.controller() as (_,stream):
                self.assertNotIn(b'CLIENT '+host[:-6].encode(),command(stream,b'ONION_CLIENT_AUTH_VIEW'))
        credentials.close()
        self.assertTrue(second.ready())
        with second.controller() as (_,stream):
            self.assertIn(b'DisableNetwork=1',command(stream,b'GETCONF DisableNetwork').splitlines())

    def test_lock_or_policy_change_terminates_only_owned_process(self):
        for field in ('open', 'mode'):
            session, state = self.session()
            proc, root = session._proc, session._root
            state[field] = False if field == 'open' else 'bridge'
            deadline = time.monotonic() + 5
            while proc.poll() is None and time.monotonic() < deadline:
                time.sleep(.05)
            self.assertIsNotNone(proc.poll())
            deadline = time.monotonic() + 5
            while root.exists() and time.monotonic() < deadline:
                time.sleep(.05)
            self.assertFalse(root.exists())
            self.assertFalse(session.ready())

    def test_blocking_controller_is_closed_when_owner_stops(self):
        session, _ = self.session()
        with session.controller() as (_,stream):
            session.terminate()
            try:
                stream.write(b'GETINFO version\r\n')
                data = stream.readline(4096)
            except OSError:
                data = b''
            self.assertEqual(data,b'')

    def test_owner_process_exit_closes_owned_tor(self):
        code = '''
import sys,time
from pathlib import Path
root=Path(sys.argv[1])
sys.path[:0]=[str(root/'browser/tor-browser/linux'),str(root/'scripts')]
from anonymous_tor_session import PrivateTorSession
s=PrivateTorSession(mode='offline',current=lambda:True,policy_current=lambda mode:True)
until=time.monotonic()+15
while not s.ready():
    if time.monotonic()>until: raise RuntimeError('not ready')
    time.sleep(.05)
print(str(s._proc.pid)+' '+str(s._root),flush=True)
while True: time.sleep(1)
'''
        parent = subprocess.Popen([sys.executable, '-u', '-c', code, str(ROOT)],
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True)
        root = None
        try:
            line = parent.stdout.readline().strip()
            pid_text, root_text = line.split(' ',1)
            pid = int(pid_text)
            root = Path(root_text)
            self.assertEqual(root.parent,Path('/dev/shm'))
            self.assertTrue(root.name.startswith('altnet-private-tor-'))
            parent.terminate(); parent.wait(timeout=5)
            def running():
                try:
                    state=Path('/proc/'+str(pid)+'/stat').read_text()
                    return state[state.rfind(')')+2:state.rfind(')')+3] != 'Z'
                except FileNotFoundError:
                    return False
            deadline=time.monotonic()+8
            while running() and time.monotonic()<deadline: time.sleep(.05)
            self.assertFalse(running(), 'Tor не завершился после закрытия владельца')
        finally:
            if parent.poll() is None:
                parent.terminate(); parent.wait(timeout=5)
            parent.stdout.close()
            if root is not None and root.parent==Path('/dev/shm') and root.name.startswith('altnet-private-tor-') and not root.is_symlink():
                shutil.rmtree(root,ignore_errors=True)

    def test_owner_stop_closes_personal_listener_and_existing_connections(self):
        owner, _ = self.session()
        generator, _ = self.session()
        closed = threading.Event()
        connections = []
        def cleanup():
            for connection in connections:
                try: connection.shutdown(socket.SHUT_RDWR)
                except OSError: pass
                connection.close()
            closed.set()
        persisted=[]
        def persist(host,key,client):
            persisted.append((host,key,client));return True
        service=PersonalOnion(owner.controller,base64.b32encode(b'\x03'*32).rstrip(b'='),
                              persist,lambda:True,cleanup,offline_controller=generator.controller)
        self.addCleanup(service.close)
        client=socket.create_connection(service.listener.getsockname(),timeout=3)
        self.addCleanup(client.close)
        accepted,_=service.listener.accept();connections.append(accepted)
        owner.terminate()
        self.assertTrue(closed.wait(5),'Закрытие Tor не завершило обработчик')
        self.assertTrue(service.closed)
        self.assertEqual(service.listener.fileno(),-1)
        client.settimeout(3)
        self.assertEqual(client.recv(1),b'')

    def test_unexpected_watcher_failure_terminates_owned_tor(self):
        session, _ = self.session()
        process, root = session._proc, session._root
        with patch('anonymous_tor_session.select.select',side_effect=RuntimeError('test failure')):
            deadline=time.monotonic()+5
            while process.poll() is None and time.monotonic()<deadline: time.sleep(.05)
        self.assertIsNotNone(process.poll())
        deadline=time.monotonic()+5
        while root.exists() and time.monotonic()<deadline: time.sleep(.05)
        self.assertFalse(root.exists())

    def test_missing_control_socket_cannot_leave_unowned_process_running(self):
        class NeverReady:
            stopped=False
            def poll(self):return 0 if self.stopped else None
            def terminate(self):self.stopped=True
            def kill(self):self.stopped=True
            def wait(self,timeout=None):return 0
        process=NeverReady()
        with patch('anonymous_tor_session._CONTROL_START_DEADLINE',.3), \
             patch('anonymous_tor_session.subprocess.Popen',return_value=process):
            session=PrivateTorSession(mode='offline',current=lambda:True,policy_current=lambda _:True)
            self.addCleanup(session.terminate)
            deadline=time.monotonic()+3
            while not process.stopped and time.monotonic()<deadline:time.sleep(.05)
            self.assertTrue(process.stopped)
            deadline=time.monotonic()+3
            while session._root.exists() and time.monotonic()<deadline:time.sleep(.05)
            self.assertFalse(session._root.exists())
            self.assertFalse(session.ready())

    def test_explicit_lock_stops_tor_while_policy_check_is_stalled(self):
        blocked, entered, release = threading.Event(), threading.Event(), threading.Event()
        def policy(mode):
            if blocked.is_set():
                entered.set()
                release.wait(5)
            return mode=='offline'
        session=PrivateTorSession(mode='offline',current=lambda:True,policy_current=policy)
        self.addCleanup(session.terminate)
        self.addCleanup(release.set)
        deadline=time.monotonic()+15
        while not session.ready():
            if time.monotonic()>=deadline:self.fail('Отдельный Tor не создал сокеты')
            time.sleep(.05)
        process=session._proc
        blocked.set()
        self.assertTrue(entered.wait(3))
        session.terminate()
        self.assertIsNotNone(process.poll())
        self.assertFalse(session._root.exists())
        release.set()
        session._watcher.join(timeout=3)
        self.assertFalse(session._watcher.is_alive())


if __name__ == '__main__':
    unittest.main()
