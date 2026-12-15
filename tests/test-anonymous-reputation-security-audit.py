"""Изолированные проверки сохранности очереди; это не сетевая проверка Tor."""
import hashlib
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'browser/tor-browser/linux'))
sys.path.insert(0, str(ROOT / 'scripts'))
api = runpy.run_path(str(ROOT / 'browser/tor-browser/linux/anonymous_reputation_transport.py'))


class QueueAcknowledgementAudit(unittest.IsolatedAsyncioTestCase):
    async def test_unmatched_ack_and_lock_leave_queue_durable(self):
        # Все документы и ключи синтетические; проверка не использует профили.
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as tmp:
            path = Path(tmp) / 'pending.sqlite'
            key = os.urandom(32)
            recipient = 'a' * 64
            token = 'alt://reputation-graph/v2/synthetic-document'
            box = api['Outbox'](path, key)
            ident = box.queue(recipient, token)
            self.assertEqual(ident, hashlib.sha256(token.encode()).hexdigest())
            current = True

            async def wrong_ack(*args, **kwargs):
                return 'f' * 64

            async def lock_before_ack(*args, **kwargs):
                nonlocal current
                current = False
                return ident

            async def correct_ack(*args, **kwargs):
                return ident

            namespace = api['flush_one'].__globals__
            for sender in (wrong_ack, lock_before_ack):
                with patch.dict(namespace, {'send_one': sender}):
                    with self.assertRaises(ValueError):
                        await api['flush_one'](box, recipient, None, None, None, None,
                                               current=lambda: current)
                self.assertEqual(box.pending(recipient)[0]['id'], ident)
            box.close()
            box = api['Outbox'](path, key)
            try:
                self.assertEqual(box.pending(recipient)[0]['id'], ident)
                current = True
                with patch.dict(namespace, {'send_one': correct_ack}):
                    self.assertEqual(await api['flush_one'](box, recipient, None, None, None, None,
                                                            current=lambda: current), ident)
                self.assertEqual(box.pending(recipient), [])
            finally:
                box.close()


if __name__ == '__main__':
    unittest.main()
