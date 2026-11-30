"""Публичные реплики, резерв, сбой тома и конкурентная запись."""
import base64
import concurrent.futures
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
root=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root/"scripts"),str(root/"browser/tor-browser/linux")]
import network_store as store


def fixture(payload):
    raw=b"\x01\x55\x12\x20"+hashlib.sha256(payload).digest()
    cid="b"+base64.b32encode(raw).decode().lower().rstrip("=")
    h=b"\xa2\x65roots\x81\xd8\x2a\x58\x25\x00"+raw+b"\x67version\x01"
    return cid, bytes([len(h)])+h+bytes([36+len(payload)])+raw+payload


class Replicas(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.parent=Path(temp.name)
        ctx=patch.object(store,"STATE",self.parent/"policy")
        ctx.start();self.addCleanup(ctx.stop)
        self.a,self.b=fixture(b"a"),fixture(b"b")

    def test_integrity_limit_and_restart(self):
        self.assertEqual(store.status()["quota"],0)
        with self.assertRaises(ValueError):store.pin(*self.a)
        store.configure(self.parent,len(self.a[1]),0)
        with self.assertRaises(ValueError):store.pin(self.b[0],self.a[1])
        with self.assertRaises(ValueError):store.pin(self.a[0],self.a[1][:-1]+b"x")
        store.pin(*self.a);store.pin(*self.a)
        self.assertEqual(store.read(self.a[0]),self.a[1])
        with self.assertRaises(ValueError):store.pin(*self.b)
        self.assertEqual(store.status()["additional"],0)
        store.configure(self.parent,len(self.a[1])*3,2**62)
        with self.assertRaises(ValueError):store.pin(*self.b)
        self.assertEqual(store.read(self.a[0]),self.a[1])
        store.configure(self.parent,0,0)
        with self.assertRaises(FileNotFoundError):store.read(self.a[0])

    def test_volume_and_competing_writers(self):
        store.configure(self.parent,len(self.a[1]),0)
        directory=Path(store.settings()["path"])
        (directory/(".pending-"+"a"*24)).write_bytes(b"abandoned")
        def put(value):
            try:store.pin(*value);return True
            except ValueError:return False
        with concurrent.futures.ThreadPoolExecutor(2) as workers:
            self.assertEqual(sorted(workers.map(put,[self.a,self.b])),[False,True])
        directory.rename(self.parent/"detached")
        directory.mkdir()
        with self.assertRaises(ValueError):store.pin(*self.a)
        self.assertFalse(list(directory.iterdir()))
        self.assertFalse(store.status()["online"])
        store.configure(self.parent,0,0)
        self.assertFalse(store.available(self.a[0]))
        directory.rmdir()
        directory.symlink_to(self.parent/"detached")
        with self.assertRaises(OSError):store.configure(self.parent,len(self.a[1]),0)


if __name__=="__main__":unittest.main()

