"""Проверка аренд на отдельном Tor с DisableNetwork; системный Tor не используется."""
from contextlib import contextmanager
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'browser/tor-browser/linux'))
sys.path.insert(0, str(ROOT / 'scripts'))
from anonymous_tor_credentials import TorClientAuthLeases
from bridge_tor import command


class Owner:
    def __init__(self, path):
        self.control = path / 'control'
        self.cookie = path / 'cookie'
        self.child = subprocess.Popen(['/usr/bin/tor', '--defaults-torrc', '/dev/null',
            '--DataDirectory', str(path / 'data'), '--DisableNetwork', '1', '--SocksPort', '0',
            '--ControlSocket', str(self.control), '--CookieAuthentication', '1',
            '--CookieAuthFile', str(self.cookie), '--Log', 'err stderr'],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    @contextmanager
    def controller(self):
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(4)
            sock.connect(str(self.control))
            with sock.makefile('rwb', buffering=0) as stream:
                command(stream, b'AUTHENTICATE ' + self.cookie.read_bytes().hex().encode('ascii'))
                yield sock, stream
    def terminate(self):
        if self.child.poll() is None:
            self.child.terminate()
            try: self.child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.child.kill(); self.child.wait(timeout=5)


def main():
    with tempfile.TemporaryDirectory(prefix='altnet-auth-qa-', dir='/dev/shm') as tmp:
        owner = Owner(Path(tmp))
        try:
            deadline = time.monotonic() + 15
            while not (owner.control.is_socket() and owner.cookie.is_file()):
                if owner.child.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError('Test Tor did not start')
                time.sleep(.1)
            with owner.controller() as (_, stream):
                assert b'DisableNetwork=1' in command(stream, b'GETCONF DisableNetwork').splitlines()
                reply = command(stream, b'ADD_ONION NEW:ED25519-V3 Flags=DiscardPK Port=443,127.0.0.1:9')
                host = next(line[10:].decode('ascii') + '.onion' for line in reply.splitlines() if line.startswith(b'ServiceID='))
            leases = TorClientAuthLeases(owner)
            with leases.lease(host, b'x' * 32):
                with owner.controller() as (_, stream):
                    assert b'CLIENT ' + host[:-6].encode() in command(stream, b'ONION_CLIENT_AUTH_VIEW')
            with owner.controller() as (_, stream):
                assert b'CLIENT ' + host[:-6].encode() not in command(stream, b'ONION_CLIENT_AUTH_VIEW')
            leases.close()
            assert owner.child.poll() is not None
            print('PASS: isolated offline Tor installed and removed its client credential; process stopped')
        finally:
            owner.terminate()


if __name__ == '__main__':
    main()
