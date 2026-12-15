"""Проверки изолированной аренды Tor-ключей; живой Tor здесь не имитируется."""
import base64
from contextlib import contextmanager
import hashlib
from pathlib import Path
import sys
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'browser/tor-browser/linux'))
sys.path.insert(0, str(ROOT / 'scripts'))
from anonymous_tor_credentials import TorClientAuthLeases


def address(seed):
    public = hashlib.sha256(seed).digest()
    version = b'\x03'
    checksum = hashlib.sha3_256(b'.onion checksum' + public + version).digest()[:2]
    return base64.b32encode(public + checksum + version).decode().lower() + '.onion'


class Stream:
    def __init__(self, owner):
        self.owner = owner
    def write(self, data):
        self.owner.commands.append(data)
    def readline(self, limit):
        return self.owner.responses.pop(0)


class Owner:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.commands = []
        self.terminations = 0
        self.fail_termination = False
    @contextmanager
    def controller(self):
        yield None, Stream(self)
    def terminate(self):
        self.terminations += 1
        if self.fail_termination:
            raise RuntimeError('secret test sentinel')


class TestLeases(unittest.TestCase):
    def test_reference_count_conflict_and_removal(self):
        owner = Owner(b'250 OK\r\n', b'250 OK\r\n')
        leases = TorClientAuthLeases(owner)
        host, secret = address(b'a'), b'x' * 32
        with leases.lease(host, secret):
            with leases.lease(host, secret):
                self.assertEqual(len(owner.commands), 1)
                with self.assertRaises(ValueError):
                    with leases.lease(host, b'y' * 32): pass
            self.assertEqual(len(owner.commands), 1)
        self.assertTrue(owner.commands[1].startswith(b'ONION_CLIENT_AUTH_REMOVE '))
        leases.close()
        self.assertEqual(owner.terminations, 1)

    def test_close_cancels_active_lease_and_rejects_reuse(self):
        owner = Owner(b'252 cached\r\n')
        leases = TorClientAuthLeases(owner)
        with leases.lease(address(b'a'), b'x' * 32):
            leases.close()
            with self.assertRaises(RuntimeError):
                with leases.lease(address(b'b'), b'y' * 32): pass
        self.assertEqual(owner.terminations, 1)
        self.assertEqual(len(owner.commands), 1)

    def test_failure_terminates_private_owner_and_hides_secrets(self):
        owner = Owner(b'551 secret test sentinel\r\n')
        leases = TorClientAuthLeases(owner)
        with self.assertRaisesRegex(RuntimeError, 'Не удалось установить') as error:
            with leases.lease(address(b'a'), b'x' * 32): pass
        self.assertNotIn('secret test sentinel', str(error.exception))
        self.assertEqual(owner.terminations, 1)

    def test_existing_tor_credential_ends_session(self):
        # 251 means Tor replaced an already existing key: exclusivity failed.
        owner = Owner(b'251 replaced\r\n')
        leases = TorClientAuthLeases(owner)
        with self.assertRaises(RuntimeError):
            with leases.lease(address(b'a'), b'x' * 32): pass
        self.assertEqual(owner.terminations, 1)

    def test_remove_failure_terminates_and_termination_failure_is_retryable(self):
        owner = Owner(b'250 OK\r\n', b'551 failed\r\n')
        leases = TorClientAuthLeases(owner)
        with self.assertRaisesRegex(RuntimeError, 'удалить'):
            with leases.lease(address(b'a'), b'x' * 32): pass
        self.assertEqual(owner.terminations, 1)
        owner = Owner()
        owner.fail_termination = True
        leases = TorClientAuthLeases(owner)
        with self.assertRaisesRegex(RuntimeError, 'завершить'):
            leases.close()
        owner.fail_termination = False
        leases.close()
        self.assertEqual(owner.terminations, 2)

    def test_invalid_input_never_reaches_tor(self):
        owner = Owner()
        leases = TorClientAuthLeases(owner)
        for host, secret in [('127.0.0.1', b'x' * 32), (address(b'a'), b'bad'), (address(b'a'), bytes(32))]:
            with self.assertRaises(ValueError):
                with leases.lease(host, secret): pass
        self.assertEqual(owner.commands, [])

    def test_close_interrupts_a_stalled_add(self):
        started, released = threading.Event(), threading.Event()
        class BlockedStream(Stream):
            def readline(self, limit):
                started.set()
                if not released.wait(3):
                    raise TimeoutError('stalled')
                return b''
        class BlockedOwner(Owner):
            @contextmanager
            def controller(self):
                yield None, BlockedStream(self)
            def terminate(self):
                self.terminations += 1
                released.set()
        owner = BlockedOwner()
        leases = TorClientAuthLeases(owner)
        errors = []
        def acquire():
            try:
                with leases.lease(address(b'a'), b'x' * 32): pass
            except Exception as error:
                errors.append(error)
        worker = threading.Thread(target=acquire, daemon=True)
        worker.start()
        self.assertTrue(started.wait(1))
        leases.close()
        worker.join(1)
        self.assertFalse(worker.is_alive())
        self.assertEqual(owner.terminations, 1)
        self.assertEqual(len(errors), 1)


if __name__ == '__main__':
    unittest.main()
