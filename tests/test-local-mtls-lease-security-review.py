"""Дополнительные QA-гонки локального TLS; Tor и пользовательские данные не используются."""
from pathlib import Path
import runpy
import unittest

Worker=runpy.run_path(str(Path(__file__).with_name('test-local-mtls-lease-child.py')))['Worker']


class LeaseAdversarial(unittest.TestCase):
    def setUp(self):
        self.worker=Worker()
        self.addCleanup(self.worker.end)

    def test_duplicate_json_keys_are_rejected(self):
        self.worker.proc.stdin.write('{"id":1,"id":2,"op":"open"}\n')
        self.worker.proc.stdin.flush()
        self.assertIsNone(self.worker.read())
        self.assertEqual(self.worker.proc.wait(timeout=10),0)

    def test_input_longer_than_limit_is_rejected(self):
        self.worker.proc.stdin.write('x'*4097+'\n')
        self.worker.proc.stdin.flush()
        self.assertIsNone(self.worker.read())
        self.assertEqual(self.worker.proc.wait(timeout=10),0)

    def test_peer_drop_cancels_pending_ack(self):
        opened=self.worker.open()
        self.worker.send({'id':2,'op':'ack','lease':opened['lease'],'generation':opened['generation'],
                          'wireId':'a'*64,'delayMs':1000})
        self.worker.send({'id':3,'op':'drop'})
        events=[self.worker.read(),self.worker.read(),self.worker.read()]
        self.assertIn({'id':2,'status':'cancelled'},events)
        self.assertIn({'id':3,'status':'drop-triggered'},events)
        self.assertIn({'event':'revoked','lease':opened['lease'],'generation':opened['generation']},events)
        self.assertFalse(any(event.get('status')=='sent' for event in events))
        self.worker.send({'id':4,'op':'lock'})
        self.assertEqual(self.worker.read(),{'id':4,'status':'closed'})

    def test_parent_eof_never_confirms_pending_ack(self):
        opened=self.worker.open()
        self.worker.send({'id':2,'op':'ack','lease':opened['lease'],'generation':opened['generation'],
                          'wireId':'a'*64,'delayMs':1000})
        self.worker.proc.stdin.close()
        self.assertEqual(self.worker.proc.wait(timeout=10),0)
        response=self.worker.read()
        self.assertIn(response,(None,{'id':2,'status':'cancelled'}))
        if response is not None:self.assertIsNone(self.worker.read())


if __name__=='__main__':unittest.main()
