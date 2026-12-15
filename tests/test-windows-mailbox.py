"""Проверки Windows без выхода в сеть и доступа к профилям."""
import json
import os
from pathlib import Path
import socket
import ssl
import subprocess
import asyncio
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
if sys.platform=='win32':
    sys.path[:0]=[str(ROOT/'browser/tor-browser'/name) for name in ('windows','linux','native')]+[str(ROOT/'scripts')]
    import windows_mail as local
    import win32security
    import mailbox_bridge as bridges
    import anonymous_tor_session as sessions
    import anonymous_reputation_transport as transport
    import reputation_mailbox as mail


@unittest.skipUnless(sys.platform=='win32','Windows only')
class WindowsMail(unittest.TestCase):
    def test_exact_owner_of_connected_socket(self):
        with socket.socket() as listener:
            listener.bind(('127.0.0.1',0))
            listener.listen()
            with socket.create_connection(listener.getsockname(),2) as client,listener.accept()[0]:
                self.assertTrue(local.owns_connection(client,os.getpid()))
                self.assertFalse(local.owns_connection(client,os.getpid()+1))

    def test_refuse_arbitrary_socks_and_direct_mode(self):
        self.assertFalse(bridges.direct_allowed())
        with self.assertRaises(ValueError):
            sessions.PrivateTorSession(mode='direct',current=lambda:True,policy_current=lambda m:True)
        with patch.object(transport,'onion_address',return_value='example.onion'),self.assertRaises(ValueError):
            asyncio.run(transport.tor_socket(('127.0.0.1',9050),'example.onion'))

    def test_create_private_directory(self):
        with tempfile.TemporaryDirectory() as parent:
            folder=local.private_dir(Path(parent))
            self.assertTrue(folder.is_relative_to(Path(parent).resolve()))
            sd=win32security.GetFileSecurity(str(folder),win32security.DACL_SECURITY_INFORMATION)
            self.assertTrue(sd.GetSecurityDescriptorControl()[0]&0x1000)
            acl=sd.GetSecurityDescriptorDacl()
            self.assertEqual(acl.GetAceCount(),2)
            self.assertNotIn('S-1-1-0',[win32security.ConvertSidToStringSid(acl.GetAce(i)[2]) for i in range(2)])

    def test_credential_transfer_repeated_and_wrong_key_rejected(self):
        import secrets
        first=secrets.token_bytes(32)
        def private(seed):
            return mail.ed25519.Ed25519PrivateKey.from_private_bytes(seed).private_bytes(
                mail.ser.Encoding.PEM,mail.ser.PrivateFormat.PKCS8,mail.ser.NoEncryption())
        key=private(first)
        cert=ssl.DER_cert_to_PEM_cert(mail.meeting_certificate(mail.b64(first),'server')).encode('ascii')
        for _ in range(12):
            local.load_chain(ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER),cert,key)
        other=private(secrets.token_bytes(32))
        with self.assertRaises(ssl.SSLError):
            local.load_chain(ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER),cert,other)

    def test_bridge_catalog_and_cancellation(self):
        with tempfile.TemporaryDirectory() as name,patch.object(bridges,'ROOT',Path(name)):
            p=Path(name)/'catalog.json'
            lines=['obfs4 192.0.2.1:443 '+'A'*40+' cert=fixture iat-mode=0']
            def save(items,client=None):
                p.write_text(json.dumps(dict(bridges=items,snowflake=[],client=client)))
            for items in ([],[lines[0]+'\nUseBridges 0'],['127.0.0.1:1']):
                save(items)
                with self.assertRaises(ValueError):bridges.BridgeLease()
            save(lines)
            lease=bridges.BridgeLease()
            self.assertIn('UseBridges 1',lease.config())
            lease.close()
            self.assertFalse(lease.current())
            with self.assertRaises(ValueError):lease.config()
            save(lines,dict(command=sys.executable,sha256='0'*64))
            with self.assertRaises(ValueError):bridges.BridgeLease()

    def test_bound_client_pause_revokes_lease(self):
        import attach_windows,hashlib
        from unittest.mock import MagicMock
        client=MagicMock()
        client.status.return_value=dict(torConnected=True)
        with tempfile.TemporaryDirectory() as name,patch.object(bridges,'ROOT',Path(name)),\
                patch.object(attach_windows,'ROOT',None),patch.object(attach_windows,'Client',return_value=client):
            folder=Path(name)
            lines=['obfs4 192.0.2.1:443 '+ch*40+' cert=fixture iat-mode=0' for ch in 'AB']
            config=dict(root=name,command=sys.executable,sha256=hashlib.sha256(Path(sys.executable).read_bytes()).hexdigest())
            (folder/'catalog.json').write_text(json.dumps(dict(bridges=lines,snowflake=[],client=config)))
            prefs=folder/'state/connection.json'
            prefs.parent.mkdir()
            prefs.write_text(json.dumps(dict(lastGood=['F'*40])))
            with self.assertRaises(ValueError):bridges.BridgeLease()
            prefs.write_text(json.dumps(dict(lastGood=['A'*40])))
            lease=bridges.BridgeLease()
            self.assertEqual(lease._lines,(lines[0],))
            client.status.return_value=dict(torConnected=False)
            self.assertTrue(lease._closed.wait(3))
            self.assertFalse(lease.current())
            with self.assertRaises(ValueError):lease.config()

    def test_session_kills_tor_on_loss_of_permission(self):
        path=os.environ.get('ALTNET_QA_MAIL_TOR')
        if not path:self.skipTest('Set ALTNET_QA_MAIL_TOR to verified test binary')
        active=threading.Event()
        active.set()
        with patch.object(sessions,'TOR',Path(path).resolve(strict=True)):
            tor=sessions.PrivateTorSession(mode='offline',current=active.is_set,policy_current=lambda m:m=='offline')
            try:
                self.assertTrue(tor.ready())
                with self.assertRaises(OSError):tor.connect()
                active.clear()
                tor._watcher.join(6)
                self.assertFalse(tor.ready())
                self.assertFalse(tor._root.exists())
                self.assertIsNone(tor._proc)
            finally:tor.terminate()

    def test_eof_during_stalled_event_loop(self):
        # Родитель закрывает ввод без команды при аварийном завершении Gecko.
        # Поток должен отозвать разрешение до следующего тика asyncio.
        code="""
import asyncio,sys
sys.path.insert(0,sys.argv[1])
from windows_mail import ParentPipe
async def test():
    reader=asyncio.StreamReader()
    pipe=ParentPipe(reader)
    assert await reader.readline()==b'{}\\n'
    print('ready',flush=True)
    assert pipe.revoked.wait(3)
    assert await reader.readline()==b''
    pipe.close()
asyncio.run(test())
"""
        with subprocess.Popen([sys.executable,'-B','-u','-c',code,str(ROOT/'browser/tor-browser/windows')],
                stdin=subprocess.PIPE,stdout=subprocess.PIPE) as child:
            try:
                child.stdin.write(b'{}\n')
                child.stdin.flush()
                self.assertEqual(child.stdout.readline().strip(),b'ready')
                child.stdin.close()
                self.assertEqual(child.wait(timeout=6),0)
            finally:
                if child.poll() is None:child.kill()


if __name__=='__main__':unittest.main()
