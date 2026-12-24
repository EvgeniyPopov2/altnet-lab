"""Synthetic AltNet test only. The rendezvous holds profile cards and sealed DM batches.
Run with 'local participant.mjs' or use the isolated GitHub Actions guests.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import base64
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time


def encode(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")+b"\n"


def read(stream):
    data = stream.readline(65000)
    if not data.endswith(b"\n"):
        raise ValueError("Incomplete QA frame")
    return json.loads(data)


def actor(bundle, slot, exchange):
    with subprocess.Popen(["node", str(bundle), str(slot)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as child:
        try:
            for step in range(6):
                reply = exchange(step, read(child.stdout))
                child.stdin.write(encode(reply))
                child.stdin.flush()
            result = read(child.stdout)
            assert result == dict(ok=True, peer=slot, dialogs=2, sent=72, received=72, eventsConfirmed=78)
            assert child.wait(timeout=10) == 0
            return result
        finally:
            if child.poll() is None:
                child.terminate()


class Barrier:
    """One bounded batch per actor per turn. Lost replies can replay the exact batch."""
    def __init__(self):
        self.cv = threading.Condition()
        self.rows = [{} for _ in range(6)]

    def exchange(self, slot, step, message, wait):
        if type(step) is not int or not 0 <= step < 6 or slot not in range(3):
            raise ValueError("Unexpected stage")
        with self.cv:
            row = self.rows[step]
            if step and len(self.rows[step-1]) != 3:
                raise ValueError("Out of order")
            if row.setdefault(slot, message) != message:
                raise ValueError("Unexpected replacement")
            self.cv.notify_all()
            if not self.cv.wait_for(lambda: len(row) == 3, timeout=wait):
                raise TimeoutError("Waiting for participants")
            return [row[i] for i in range(3)]


def local(bundle):
    gate = Barrier()
    loss = LostReply()

    def participant(slot):
        def step(n, value):
            if n == 1 and slot == 2:
                time.sleep(1)
            reply = gate.exchange(slot, n, value, 30)
            if loss.drop(slot, n):
                time.sleep(.2)
                retry = gate.exchange(slot, n, value, 30)
                assert not loss.drop(slot, n) and retry == reply
                return retry
            return reply
        return actor(bundle, slot, step)

    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(participant, range(3)))
        assert loss.dropped and loss.retried
        return results


@contextmanager
def process(command):
    child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        yield child
    finally:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=8)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


class LostReply:
    """Однократная потеря ответа после приёма данных. Повтор идёт тем же пакетом."""
    def __init__(self):
        self.lock = threading.Lock()
        self.dropped = False
        self.retried = False

    def drop(self, slot, stage):
        if (slot, stage) != (2, 3):
            return False
        with self.lock:
            if not self.dropped:
                self.dropped = True
                return True
            self.retried = True
            return False


class Room(socketserver.ThreadingTCPServer):
    daemon_threads = True
    request_queue_size = 8

    def handle_error(self, request, client_address):
        pass  # Do not log addresses or frames.


class Request(socketserver.StreamRequestHandler):
    timeout = 20

    def handle(self):
        message = read(self.rfile)
        slot = message["slot"]
        if type(slot) is not int or slot not in (1, 2):
            return
        if not hmac.compare_digest(self.server.tokens[slot], message["ticket"]):
            return
        reply = self.server.gate.exchange(slot, message["stage"], message["value"], 12)
        if self.server.loss.drop(slot, message["stage"]):
            # Закрываем только это тестовое соединение до записи ответа.
            return
        self.wfile.write(encode(reply))


def config(root, lines):
    path = root / "torrc"
    path.write_text("\n".join(['DataDirectory "'+(root/"data").as_posix()+'"', "SafeLogging 1",
                              "AvoidDiskWrites 1", *lines, ""]), encoding="utf-8")
    return str(path)


def host(bundle, tor, dispatch):
    # The operator receives only temporary room tickets, never participant keys.
    from nacl.public import PrivateKey
    with tempfile.TemporaryDirectory(prefix="altnet-qa-") as tmp, Room(("127.0.0.1", 0), Request) as server:
        server.gate = Barrier()
        server.loss = LostReply()
        root = Path(tmp)
        service = root / "service"
        auth = service / "authorized_clients"
        auth.mkdir(mode=0o700, parents=True)
        invites, server.tokens = {}, {}

        def b32(key):
            return base64.b32encode(bytes(key)).decode("ascii").rstrip("=")

        for i in (1, 2):
            secret = PrivateKey.generate()
            (auth / (str(i)+".auth")).write_text("descriptor:x25519:"+b32(secret.public_key)+"\n")
            server.tokens[i] = secrets.token_hex(32)
            invites[i] = dict(auth=b32(secret), slot=i, ticket=server.tokens[i])
        conf = config(root, ["SocksPort 0", 'HiddenServiceDir "'+service.as_posix()+'"',
                       "HiddenServiceVersion 3", "HiddenServicePort 80 127.0.0.1:"+str(server.server_address[1])])
        with process([str(tor), "-f", conf]) as child:
            for _ in range(100):
                if child.poll() is not None:
                    raise RuntimeError("QA Tor unavailable")
                if (service/"hostname").exists():
                    break
                time.sleep(.2)
            onion = (service/"hostname").read_text().strip()
            assert re.fullmatch(r"[a-z2-7]{56}\.onion", onion)
            for entry in invites.values():
                entry.update(onion=onion)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                with dispatch(invites) as check:
                    def exchange(stage, value):
                        deadline = time.monotonic() + (420 if stage == 0 else 90)
                        while time.monotonic() < deadline and child.poll() is None:
                            try:
                                result = server.gate.exchange(0, stage, value, 8)
                                print("Completed round", stage, flush=True)
                                return result
                            except TimeoutError:
                                check()
                        raise TimeoutError("Incomplete network run")
                    result = actor(bundle, 0, exchange)
                    assert server.loss.dropped and server.loss.retried
                    return dict(result, replayAfterDisconnect=True)
            finally:
                server.shutdown()


def guest(bundle, tor):
    entry = json.loads(os.environ.pop("ALT_QA_TICKET"))
    slot = entry["slot"]
    assert slot in (1, 2) and re.fullmatch("[a-f0-9]{64}", entry["ticket"])
    assert re.fullmatch("[A-Z2-7]{52}", entry["auth"])
    assert re.fullmatch(r"[a-z2-7]{56}\.onion", entry["onion"])
    with tempfile.TemporaryDirectory(prefix="altnet-qa-") as tmp:
        root = Path(tmp)
        auth = root / "auth"
        auth.mkdir(mode=0o700)
        key = auth/"guest.auth_private"
        key.write_text(entry["onion"][:-6]+":descriptor:x25519:"+entry["auth"]+"\n")
        key.chmod(0o600)
        conf = config(root, ["ClientOnly 1", "SocksPort 127.0.0.1:19054 OnionTrafficOnly",
                             'ClientOnionAuthDir "'+auth.as_posix()+'"'])
        with process([str(tor), "-f", conf]) as child:
            def exchange(stage, value):
                deadline = time.monotonic() + (285 if stage == 0 else 85)
                while time.monotonic() < deadline and child.poll() is None:
                    try:
                        with socket.create_connection(("127.0.0.1", 19054), timeout=28) as conn, conn.makefile("rb") as stream:
                            conn.sendall(b"\x05\x01\x00")
                            if stream.read(2) != b"\x05\x00":
                                raise OSError()
                            addr = entry["onion"].encode("ascii")
                            conn.sendall(b"\x05\x01\x00\x03"+bytes([len(addr)])+addr+b"\x00\x50")
                            if stream.read(4) != b"\x05\x00\x00\x01" or len(stream.read(6)) != 6:
                                raise OSError()
                            conn.sendall(encode(dict(ticket=entry["ticket"],slot=slot,stage=stage,value=value)))
                            return read(stream)
                    except (OSError,ValueError):
                        time.sleep(2)
                raise TimeoutError("Closed QA route unavailable")
            return actor(bundle, slot, exchange)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    if sys.argv[1] == "local":
        print(json.dumps(local(sys.argv[2])))
    elif sys.argv[1] == "guest":
        print(json.dumps(guest(sys.argv[2], sys.argv[3])))
    else:
        raise ValueError("Choose local or guest")
