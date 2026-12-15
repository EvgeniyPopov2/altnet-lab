"""Exercise the Tor peer refresh with real curl and a loopback SOCKS5 fixture on Linux."""
from contextlib import contextmanager
import os
from pathlib import Path
from socketserver import StreamRequestHandler, TCPServer
import subprocess
import tempfile
from threading import Thread
import unittest

ROOT = Path(__file__).resolve().parents[1]


class PeerProxy(StreamRequestHandler):
    def byte(self):
        return self.rfile.read(1)[0]

    def handle(self):
        assert self.byte() == 5
        methods = self.rfile.read(self.byte())
        assert 2 in methods
        self.wfile.write(b"\x05\x02")
        assert self.byte() == 1
        user = self.rfile.read(self.byte())
        self.rfile.read(self.byte())
        self.wfile.write(b"\x01\x00")
        assert self.rfile.read(4) == b"\x05\x01\x00\x03"  # destination name goes to the proxy
        host = self.rfile.read(self.byte())
        self.rfile.read(2)
        self.server.requests.append((user, host))
        self.wfile.write(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x50")
        while self.rfile.readline(8192) not in (b"\r\n", b""):
            pass
        body = self.server.body
        self.wfile.write(b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: "
                         + str(len(body)).encode() + b"\r\n\r\n" + body)


@contextmanager
def proxy():
    with TCPServer(("127.0.0.1", 0), PeerProxy) as server:
        server.requests = []
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


class TestRefresh(unittest.TestCase):
    def test_remote_dns_isolation_and_preservation_of_cached_peers(self):
        with tempfile.TemporaryDirectory() as tmp, proxy() as server:
            work = Path(tmp)
            source, output, conf = (work / n for n in ("sources", "peers.env", "torsocks.conf"))
            source.write_text("http://peers.invalid/list")
            conf.write_text(f"TorAddress 127.0.0.1\nTorPort {server.server_address[1]}\n")
            systemctl = work / "systemctl"
            systemctl.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$EVENTS"\n')
            systemctl.chmod(0o755)
            script = (ROOT / "scripts/altnet-peers-refresh.sh").read_text()
            for old, path in (("/etc/default/altnet-peers.sources",source),("/etc/default/discovery.peers.anon",output)):
                self.assertEqual(script.count(old), 1)
                script = script.replace(old, str(path))
            env = {**os.environ, "PATH": str(work)+os.pathsep+os.environ["PATH"], "NO_PROXY":"*",
                   "no_proxy":"*", "TORSOCKS_CONF_FILE":str(conf), "EVENTS":str(work/"events")}
            def refresh():
                subprocess.run(["bash","-s"], input=script, text=True, env=env, check=True, timeout=12)
            server.body = b"/dns4/node.test/tcp/443\r\n"
            refresh()
            expected = b'PEERS="/dns4/node.test/tcp/443"\n'
            self.assertEqual(output.read_bytes(), expected)
            refresh()
            server.body = b"unusable reply\n"
            refresh()
            self.assertEqual(output.read_bytes(), expected)
            self.assertEqual((work/"events").read_text().splitlines(), ["try-reload-or-restart discovery@anon.service"])
            self.assertEqual([h for _, h in server.requests], [b"peers.invalid"]*3)
            self.assertEqual(len({u for u,_ in server.requests}), 3)


if __name__ == "__main__":
    unittest.main()
