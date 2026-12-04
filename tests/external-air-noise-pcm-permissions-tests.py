"""No audio/network: actual recorder/export creation under a public umask."""
from pathlib import Path
import os
import runpy
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

API = runpy.run_path(str(Path(__file__).with_name('external-air-noise-probe.py')))
GLOBALS = API['private_pcm'].__globals__


class TestPrivatePcm(unittest.TestCase):
    def test_explicit_creation_flags_and_ownership_before_fdopen(self):
        info = SimpleNamespace(st_mode=stat.S_IFREG | 0o600, st_nlink=1, st_uid=123)
        result = object()
        with patch.object(os, 'open', return_value=42) as op, patch.object(os, 'fstat', return_value=info), \
             patch.object(os, 'geteuid', return_value=123, create=True), patch.object(os, 'fdopen', return_value=result) as wrap:
            self.assertIs(API['private_pcm']('owned.pcm'), result)
            args = op.call_args.args
            self.assertEqual(args[2], 0o600)
            self.assertTrue(args[1] & os.O_EXCL and args[1] & os.O_CREAT)
            wrap.assert_called_once_with(42, 'wb')

    def test_bad_mode_or_owner_closes_before_child_can_use_file(self):
        for mode, uid, links in ((0o644, 123, 1), (0o600, 124, 1), (0o600, 123, 2)):
            info = SimpleNamespace(st_mode=stat.S_IFREG | mode, st_nlink=links, st_uid=uid)
            with self.subTest(mode=mode, uid=uid, links=links), patch.object(os, 'open', return_value=42), \
                 patch.object(os, 'fstat', return_value=info), patch.object(os, 'geteuid', return_value=123, create=True), \
                 patch.object(os, 'fdopen') as wrap, patch.object(os, 'close') as close:
                with self.assertRaises(ValueError):
                    API['private_pcm']('owned.pcm')
                wrap.assert_not_called()
                close.assert_called_once_with(42)

    @unittest.skipUnless(os.name == 'posix', 'Needs native POSIX inode permissions')
    def test_umask022_real_inode_and_no_overwrite(self):
        with tempfile.TemporaryDirectory(prefix='noise-permissions-') as root:
            path = Path(root) / 'capture.pcm'
            previous = os.umask(0o022)
            try:
                with API['private_pcm'](path) as output:
                    self.assertEqual(stat.S_IMODE(os.fstat(output.fileno()).st_mode), 0o600)
                    output.write(b'\x12\x34')
                with self.assertRaises(FileExistsError):
                    API['private_pcm'](path)
                self.assertEqual(path.read_bytes(), b'\x12\x34')
                link = Path(root) / 'capture-link.pcm'
                link.symlink_to(path)
                with self.assertRaises(FileExistsError):
                    API['private_pcm'](link)
                self.assertTrue(link.is_symlink())
                self.assertEqual(path.read_bytes(), b'\x12\x34')
            finally:
                os.umask(previous)

    @unittest.skipUnless(os.name == 'posix', 'Needs native POSIX inode permissions')
    def test_actual_monitor_and_export_paths_are_private_at_creation(self):
        class Base:
            def __init__(self, root):
                self.root, self.stack = root, None
                self.media = {'child': child}
            def stop(self):
                pass
        seen = []
        def child(stack, argv, stdout):
            seen.append((argv, stat.S_IMODE(os.fstat(stdout.fileno()).st_mode)))
            self.assertEqual(seen[-1][1], 0o600)
            stdout.write(b'\x12\x34')
            return SimpleNamespace(poll=lambda: 0)
        with tempfile.TemporaryDirectory(prefix='noise-permissions-') as tmp:
            root = Path(tmp) / 'capture'; root.mkdir(mode=0o700)
            report = Path(tmp) / 'result.json'
            probe = API['extend_probe'](Base)(root)
            previous = os.umask(0o022)
            try:
                with patch.dict(os.environ, {'PULSE_SERVER': 'unix:/private/test', 'ALTNET_QA_RESULT': str(report)}), \
                     patch.object(GLOBALS['subprocess'], 'run'), \
                     patch.object(GLOBALS['subprocess'], 'check_output', return_value='100%'):
                    probe.do('av_noise_listen', {})
                    self.assertEqual(len(seen), 2)
                    result = probe.do('av_noise_export', {})
                    self.assertTrue(result['exported'])
                for folder in (root, Path(tmp) / 'noise-live-pcm'):
                    for name in API['NAMES']:
                        self.assertEqual(stat.S_IMODE((folder / name).stat().st_mode), 0o600)
                        self.assertEqual((folder / name).read_bytes(), b'\x12\x34')
            finally:
                os.umask(previous)


if __name__ == '__main__':
    unittest.main()
