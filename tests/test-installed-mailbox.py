"""Проверки режима приёмки установленного клиента без ВМ и без сети."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import hashlib
import io
import runpy
import shlex
import tarfile
import unittest
from unittest.mock import patch
import zipfile

HERE = Path(__file__).parent
manifest = runpy.run_path(str(HERE/'ubuntu-installation-manifest.py'))['manifest']
Guest = runpy.run_path(str(HERE/'verify-gecko-tor-signed-reputation-3vm.py'))['GeckoGuest']


class InstalledClient(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.dist = base/'dist'
        self.dist.mkdir()
        (self.dist/'index.html').write_bytes(b'<head></head>')
        (self.dist/'app.js').write_bytes(b'app')
        self.package = base/'client.tar.gz'
        data = io.BytesIO()
        with zipfile.ZipFile(data,'w') as z:
            z.writestr('altnet-workspace-client/index.html',b'<head><meta name="altnet-native-storage" content="1"></head>')
            z.writestr('altnet-workspace-client/app.js',b'app')
        self.files = {'Browser/omni.ja':data.getvalue(), 'altnet-browser':b'launcher',
                      'Browser/altnet-linux/reputation_mailbox.py':b'mail'}

    def pack(self, extra=None):
        with tarfile.open(self.package,'w:gz') as archive:
            for name,data in self.files.items():
                member = tarfile.TarInfo('altnet-browser/'+name)
                member.size = len(data)
                archive.addfile(member,io.BytesIO(data))
            if extra:
                archive.addfile(extra)
        return manifest(self.package,self.dist)

    def test_exact_hashes(self):
        result = self.pack()
        self.assertEqual(result['package'],hashlib.sha256(self.package.read_bytes()).hexdigest())
        self.assertEqual(result['entries'],{k:hashlib.sha256(v).hexdigest() for k,v in self.files.items()})

    def test_mismatch_and_unexpected_file(self):
        (self.dist/'app.js').write_bytes(b'other')
        with self.assertRaises(ValueError):
            self.pack()
        (self.dist/'app.js').write_bytes(b'app')
        (self.dist/'extra.js').write_bytes(b'other')
        with self.assertRaises(ValueError):
            self.pack()

    def test_untrusted_archive_entries(self):
        link = tarfile.TarInfo('altnet-browser/link')
        link.type = tarfile.SYMTYPE
        link.linkname = 'altnet-browser'
        for member in [link,tarfile.TarInfo('altnet-browser/../escape'),tarfile.TarInfo('altnet-browser/BUILD-SHA256'),
                       tarfile.TarInfo('altnet-browser/Browser/omni.ja')]:
            with self.subTest(name=member.name),self.assertRaises(ValueError):
                self.pack(member)

    def test_no_runtime_overlay(self):
        commands = []
        def execute(cmd,timeout):
            commands.append(shlex.split(cmd))
            return None,None,None
        stage = SimpleNamespace(ssh=SimpleNamespace(exec_command=execute),
                                hashes={'ubuntu-mailbox-guest.py':'sample'},directory='/dev/shm/stage')
        with patch.dict(Guest.__init__.__globals__,command=lambda *_:'/dev/shm/altnet-gecko-profile.Abcd1234',
                        verify_installation=lambda *_:None):
            Guest(stage,'ubuntu-mailbox-guest.py',installed=self.pack())
            self.assertIn('/opt/altnet-browser/altnet-browser',commands[0])
            self.assertNotIn('--bind',' '.join(commands[0]))
            for name in ('omni.ja','reputation_mailbox.py'):
                stage.hashes={name:'sample'}
                with self.assertRaises(AssertionError):
                    Guest(stage,'ubuntu-mailbox-guest.py',installed=self.pack())
            self.assertEqual(len(commands),1)

    def test_wrong_installed_hash_stops_before_launch(self):
        stage=SimpleNamespace(ssh=None,hashes={},directory='/dev/shm/stage')
        with patch.dict(Guest.__init__.__globals__,command=lambda *_:'0'*64):
            with self.assertRaises(AssertionError):
                Guest(stage,'ubuntu-mailbox-guest.py',installed=self.pack())


if __name__ == '__main__':
    unittest.main()
