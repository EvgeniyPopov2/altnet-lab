"""Проверка кэша каталога без подключения к Tor и без обращения к личному профилю."""
from datetime import datetime, timezone
from pathlib import Path
import os
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace

if sys.platform=='win32':
    sys.path[:0]=[str(Path(__file__).resolve().parents[1]/p) for p in ('browser/tor-browser/windows','scripts')]
    import mail_directory as cache
    import mailbox_bridge as bridges
    import win32security


@unittest.skipUnless(sys.platform=='win32','Windows only')
class PublicDirectoryTests(unittest.TestCase):
    def setUp(self):
        tree=tempfile.TemporaryDirectory()
        self.addCleanup(tree.cleanup)
        self.root=Path(tree.name).resolve()
        self.data=self.root/'data'
        self.data.mkdir()
        self.profile=self.root/'profile'
        self.profile.mkdir()
        self.target=self.root/'fresh'
        self.target.mkdir()
        self.active=True
        self.snapshot=cache.PublicDirectory(self.profile,'catalog',lambda:self.active)
        self.now=int(time.time())
        def stamp(delta):
            return datetime.fromtimestamp(self.now+delta,tz=timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
        consensus=f'valid-after {stamp(-600)}\nvalid-until {stamp(3600)}\n'.encode()
        self.expected={'cached-certs':b'certificate','cached-microdesc-consensus':consensus,
                       'cached-microdescs':b'directory-test-vector','cached-microdescs.new':b'journal'}
        for name,value in self.expected.items():
            (self.data/name).write_bytes(value)
        for name in ('state','cached-descriptors.new','cached-routers','bridge','hs_ed25519_secret_key','cookie'):
            (self.data/name).write_bytes(b'NEVER_INCLUDE_THIS')
        self.path=self.snapshot.path

    def test_roundtrip_only_public_names_and_restricted_acl(self):
        self.snapshot.publish(self.data)
        self.assertTrue(self.snapshot.saved)
        self.assertNotIn(b'directory-test-vector',self.path.read_bytes())
        policy=win32security.GetFileSecurity(str(self.path),win32security.DACL_SECURITY_INFORMATION)
        self.assertTrue(policy.GetSecurityDescriptorControl()[0]&0x1000)
        self.assertEqual(policy.GetSecurityDescriptorDacl().GetAceCount(),2)
        self.assertTrue(self.snapshot.restore(self.target))
        self.assertEqual({p.name:p.read_bytes() for p in self.target.iterdir()},self.expected)
        import win32crypt
        self.assertNotIn(b'NEVER_INCLUDE_THIS',win32crypt.CryptUnprotectData(
            self.path.read_bytes(),self.snapshot.entropy,None,None,1)[1])

    def test_profile_and_lease_scope(self):
        self.snapshot.publish(self.data)
        self.assertFalse(cache.PublicDirectory(self.profile,'other',lambda:True).restore(self.target))
        other=self.root/'second'
        other.mkdir()
        (other/cache.NAME).write_bytes(self.path.read_bytes())
        self.assertFalse(cache.PublicDirectory(other,'catalog',lambda:True).restore(self.target))
        self.assertFalse(any(self.target.iterdir()))

    def test_expiry_tamper_and_clock_rollback(self):
        self.snapshot.publish(self.data)
        for age in (-100,3601,10801):
            with patch.object(cache.time,'time',return_value=self.now+age):
                self.assertFalse(self.snapshot.restore(self.target))
        value=bytearray(self.path.read_bytes())
        value[len(value)//2]^=127
        self.path.write_bytes(value)
        self.assertFalse(self.snapshot.restore(self.target))
        self.assertFalse(any(self.target.iterdir()))

    def test_collision_removes_only_new_files(self):
        self.snapshot.publish(self.data)
        previous=self.target/'cached-microdescs'
        previous.write_bytes(b'original')
        self.assertFalse(self.snapshot.restore(self.target))
        self.assertEqual(list(self.target.iterdir()),[previous])
        self.assertEqual(previous.read_bytes(),b'original')

    def test_unavailable_or_revoked(self):
        self.assertFalse(self.snapshot.restore(self.target))
        self.active=False
        self.snapshot.publish(self.data)
        self.assertFalse(self.path.exists())
        self.active=True
        self.snapshot.publish(self.data)
        self.active=False
        self.assertFalse(self.snapshot.restore(self.target))
        self.assertFalse(any(self.target.iterdir()))

    def test_hardlink_and_oversize(self):
        os.link(self.data/'cached-certs',self.root/'alias')
        self.snapshot.publish(self.data)
        self.assertFalse(self.path.exists())
        (self.root/'alias').unlink()
        (self.data/'cached-certs').write_bytes(b'x'*(cache.MIB+1))
        self.snapshot.publish(self.data)
        self.assertFalse(self.path.exists())

    def test_cache_write_failure_keeps_previous(self):
        self.snapshot.publish(self.data)
        old=self.path.read_bytes()
        new=cache.PublicDirectory(self.profile,'catalog',lambda:True)
        with patch.object(cache.os,'replace',side_effect=PermissionError()):
            new.publish(self.data)
        self.assertFalse(new.saved)
        self.assertEqual(self.path.read_bytes(),old)
        self.assertEqual(list(self.profile.iterdir()),[self.path])

    def test_skip_rewrite_of_current_consensus(self):
        self.snapshot.publish(self.data)
        old=self.path.read_bytes()
        again=cache.PublicDirectory(self.profile,'catalog',lambda:True)
        self.assertTrue(again.restore(self.target))
        again.publish(self.target)
        self.assertFalse(again.saved)
        self.assertEqual(self.path.read_bytes(),old)

    def test_no_confirmed_route_no_snapshot(self):
        lease=object.__new__(bridges.BridgeLease)
        lease.current=lambda:True
        lease._lines=('obfs4 192.0.2.1:443 '+'A'*40+' cert=fixture',)
        with patch.object(bridges,'profile_cache',return_value=self.snapshot):
            lease.seed_directory(self.data,lambda:True)
        status=SimpleNamespace(progress=100,ready=True,bridges_enabled=True,established=True,hops={'B'*40})
        with patch.object(bridges,'inspect',return_value=status):
            self.assertIsNone(lease.confirmed(None))
            self.assertFalse(self.path.exists())
            status.hops={'A'*40}
            status.bridges_enabled=False
            self.assertIsNone(lease.confirmed(None))
            self.assertFalse(self.path.exists())
            status.bridges_enabled=True
            self.assertEqual(lease.confirmed(None),'obfs4')
            self.assertTrue(self.path.exists())

    def test_stalled_bridge_retry_requires_no_progress_and_live_permission(self):
        lease=object.__new__(bridges.BridgeLease)
        lease.current=lambda:True
        lease._lines=('obfs4 192.0.2.1:443 '+'A'*40+' cert=fixture',)
        status=SimpleNamespace(progress=5,ready=False,bridges_enabled=True,established=False,
                               repeated_failure=False,hops=set())
        with patch.object(bridges,'profile_cache',return_value=None), \
                patch.object(bridges,'inspect',return_value=status), \
                patch.object(bridges.time,'monotonic') as clock:
            def poll(now,progress,expected):
                clock.return_value=now
                status.progress=progress
                self.assertIsNone(lease.confirmed(None))
                self.assertEqual(lease.bootstrap_stalled(),expected)
            lease.seed_directory(self.data,lambda:True)
            poll(0,5,False)
            poll(44,5,False)
            poll(45,10,False)
            poll(89,10,False)
            poll(90,10,True)
            lease.current=lambda:False
            self.assertFalse(lease.bootstrap_stalled())
            lease.current=lambda:True
            lease.seed_directory(self.data,lambda:True)
            self.assertFalse(lease.bootstrap_stalled())
            poll(91,45,False)
            poll(150,45,False)
            status.repeated_failure=True
            poll(151,50,False)
            poll(175,50,False)
            poll(176,50,True)
            status.bridges_enabled=False
            poll(177,50,False)
            status.bridges_enabled=True
            status.established=True
            poll(178,50,False)
            self.assertFalse(self.path.exists())

    def test_unset_profile_cannot_use_ambient_cache(self):
        for value in ('','relative',r'\\example.invalid\test'):
            with patch.dict(os.environ,ALTNET_MAIL_CACHE_PROFILE=value):
                self.assertIsNone(cache.profile_cache('catalog',lambda:True))


if __name__=='__main__':
    unittest.main()
