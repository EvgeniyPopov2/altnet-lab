"""Изолированная локальная проверка настоящего mTLS и тестового lease."""
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import unittest

CHILD=Path(__file__).with_name('local-mtls-lease-child.experimental.py')


class Worker:
    def __init__(self,*args):
        self.proc=subprocess.Popen([sys.executable,'-B',str(CHILD),*args],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,text=True,bufsize=1,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        self.lines=queue.Queue()
        def pump():
            for line in self.proc.stdout:self.lines.put(json.loads(line))
            self.lines.put(None)
        self.thread=threading.Thread(target=pump,daemon=True);self.thread.start()
    def send(self,value):self.proc.stdin.write(json.dumps(value)+'\n');self.proc.stdin.flush()
    def read(self):return self.lines.get(timeout=15)
    def open(self):
        self.send({'id':1,'op':'open'});reply=self.read()
        assert reply['id']==1 and reply['status']=='ready' and reply['peerDER']==reply['fixtureDER']
        assert len(reply['lease'])==64 and reply['generation']==1
        return reply
    def end(self):
        if self.proc.stderr.closed:return
        if self.proc.poll() is None:
            self.proc.stdin.close()
            try:self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:self.proc.kill();self.proc.wait(timeout=5)
        elif not self.proc.stdin.closed:self.proc.stdin.close()
        self.thread.join(timeout=3)
        self.proc.stdout.close()
        error=self.proc.stderr.read();self.proc.stderr.close()
        if error:raise AssertionError('unexpected child stderr')


class LocalMutualTls(unittest.TestCase):
    def setUp(self):self.w=Worker();self.addCleanup(self.w.end)
    def test_confirmed_ack_then_closed(self):
        x=self.w.open()
        self.w.send({'id':2,'op':'ack','lease':x['lease'],'generation':x['generation'],'wireId':'a'*64,'delayMs':0})
        self.assertEqual(self.w.read(),{'id':2,'status':'sent'})
        self.w.send({'id':3,'op':'lock'});self.assertEqual(self.w.read(),{'id':3,'status':'closed'})
        self.assertEqual(self.w.proc.wait(timeout=10),0);self.assertIsNone(self.w.read())
    def test_lock_cancels_pending_ack(self):
        x=self.w.open()
        self.w.send({'id':2,'op':'ack','lease':x['lease'],'generation':x['generation'],'wireId':'a'*64,'delayMs':1000})
        self.w.send({'id':3,'op':'lock'})
        self.assertEqual(self.w.read(),{'id':2,'status':'cancelled'})
        self.assertEqual(self.w.read(),{'id':3,'status':'closed'})
        self.assertEqual(self.w.proc.wait(timeout=10),0);self.assertIsNone(self.w.read())
    def test_wrong_lease_closes_without_ack(self):
        x=self.w.open()
        self.w.send({'id':2,'op':'ack','lease':'0'*64,'generation':x['generation'],'wireId':'a'*64,'delayMs':0})
        self.assertIsNone(self.w.read());self.assertEqual(self.w.proc.wait(timeout=10),0)
    def test_ack_is_one_shot(self):
        x=self.w.open()
        first={'id':2,'op':'ack','lease':x['lease'],'generation':x['generation'],'wireId':'a'*64,'delayMs':0}
        self.w.send(first);self.assertEqual(self.w.read(),{'id':2,'status':'sent'})
        self.w.send({**first,'id':3});self.assertIsNone(self.w.read());self.assertEqual(self.w.proc.wait(timeout=10),0)
    def test_peer_drop_revokes_exact_lease(self):
        x=self.w.open();self.w.send({'id':2,'op':'drop'})
        events=[self.w.read(),self.w.read()]
        self.assertIn({'event':'revoked','lease':x['lease'],'generation':1},events)
        self.assertIn({'id':2,'status':'drop-triggered'},events)
        self.w.send({'id':3,'op':'lock'});self.assertEqual(self.w.read(),{'id':3,'status':'closed'})
        self.assertEqual(self.w.proc.wait(timeout=10),0)
    def test_unexpected_peer_bytes_revoke_before_eof(self):
        x=self.w.open();self.w.send({'id':2,'op':'flood'})
        events=[self.w.read(),self.w.read()]
        self.assertIn({'event':'revoked','lease':x['lease'],'generation':1},events)
        self.assertIn({'id':2,'status':'flood-triggered'},events)
        self.w.send({'id':3,'op':'lock'});self.assertEqual(self.w.read(),{'id':3,'status':'closed'})
        self.assertEqual(self.w.proc.wait(timeout=10),0)
    def test_oversized_ipc_is_rejected_before_newline_or_eof(self):
        self.w.proc.stdin.write('x'*4097);self.w.proc.stdin.flush()
        self.assertIsNone(self.w.read());self.assertEqual(self.w.proc.wait(timeout=10),0)
    def test_eof_closes_child(self):
        self.w.open();self.w.proc.stdin.close()
        self.assertEqual(self.w.proc.wait(timeout=10),0);self.assertIsNone(self.w.read())
    def test_lock_before_open(self):
        self.w.send({'id':1,'op':'lock'});self.assertEqual(self.w.read(),{'id':1,'status':'closed'})
        self.assertEqual(self.w.proc.wait(timeout=10),0);self.assertIsNone(self.w.read())
    def test_lock_during_delayed_open(self):
        self.w.end();self.w=Worker('--delay-open');self.addCleanup(self.w.end)
        self.w.send({'id':1,'op':'open'});self.w.send({'id':2,'op':'lock'})
        self.assertEqual(self.w.read(),{'id':1,'status':'cancelled'})
        self.assertEqual(self.w.read(),{'id':2,'status':'closed'})
        self.assertEqual(self.w.proc.wait(timeout=10),0);self.assertIsNone(self.w.read())
    def test_lock_during_partially_created_sockets(self):
        self.w.end()
        for mode in ('--delay-after-listen','--delay-after-tls'):
            with self.subTest(mode=mode):
                self.w=Worker(mode);self.addCleanup(self.w.end)
                self.w.send({'id':1,'op':'open'});self.assertEqual(self.w.read(),{'event':'qa-open-paused'})
                self.w.send({'id':2,'op':'lock'})
                self.assertEqual(self.w.read(),{'id':1,'status':'cancelled'})
                self.assertEqual(self.w.read(),{'id':2,'status':'closed'})
                self.assertEqual(self.w.proc.wait(timeout=10),0);self.assertIsNone(self.w.read());self.w.end()
    def test_stale_generation_closes_without_ack(self):
        x=self.w.open()
        self.w.send({'id':2,'op':'ack','lease':x['lease'],'generation':2,'wireId':'a'*64,'delayMs':0})
        self.assertIsNone(self.w.read());self.assertEqual(self.w.proc.wait(timeout=10),0)


if __name__=='__main__':unittest.main()
