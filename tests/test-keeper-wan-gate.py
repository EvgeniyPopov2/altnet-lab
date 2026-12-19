"""Временные входы WAN можно проверить без Tor, внешней сети и ключей стенда."""
import contextlib
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import runpy
import threading
import unittest


class GateTest(unittest.TestCase):
    def setUp(self):
        self.gate = runpy.run_path(str(Path(__file__).with_name("keeper-wan-gate.py")))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self.gate["Handler"])
        self.addCleanup(self.server.server_close)
        worker = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
        worker.start()
        self.addCleanup(self.server.shutdown)

    def request(self, name, status, value=None, *, auth=None):
        token = self.gate["token"]
        with contextlib.closing(HTTPConnection("127.0.0.1", self.server.server_port, timeout=4)) as client:
            client.request("GET" if value is None else "POST", "/" + name,
                           body=None if value is None else json.dumps(value),
                           headers={"Authorization": "Bearer " + (token if auth is None else auth)})
            response = client.getresponse()
            self.assertEqual(response.status, status)
            data = response.read()
            self.assertNotIn(token.encode(), data)
            return data

    def test_control_data_is_read_only_for_invited_peer(self):
        self.gate["state"]["config"] = {"dummy": 1}
        self.request("config", 404, auth="bad")
        self.request("config", 404, False)
        self.assertEqual(json.loads(self.request("config", 200)), {"dummy": 1})
        self.request("finish", 204)
        self.request("other", 404)
        self.request("hello", 404)

    def test_endpoint_cannot_be_redirected(self):
        peer = {"ip": "201::1", "pin": "b" * 64}
        for change in ({"ip": "127.0.0.1"}, {"unexpected": True}, {"pin": "invalid"}):
            self.request("hello", 400, dict(peer, **change))
        self.request("hello", 200, peer)
        self.request("hello", 409, dict(peer, ip="201::2"))
        self.assertEqual(self.gate["state"]["hello"], peer)

    def test_receipt_binds_to_padded_encrypted_size(self):
        for size,expected in ((32*1024**2+1,8405676),(64*1024**2+1,16811352)):
            self.gate["state"]["config"]={"ids":list(range(10)),"size":size}
            for wrong in (True,0,expected-1,expected+1,size):
                self.request("shard",400,{"lane":2,"bytes":wrong})
            self.request("shard",200,{"lane":2,"bytes":expected})
            self.gate["state"].pop("shard")
        self.request("stored",400,{"lane":2,"bytes":16811352})
        self.gate["state"].pop("config")
        self.request("shard",400,{"lane":2,"bytes":16811352})

    def test_six_roles_have_separate_receipts(self):
        for lane in (-1,6,True):
            self.request("shard",400,{"lane":lane,"bytes":42})
        self.request("shard",200,{"lane":5,"bytes":42})
        self.request("shard",409,{"lane":1,"bytes":42})
        self.request("stored",400,{"lane":5,"bytes":42})

    def test_stop_delay_is_an_authenticated_bounded_integer(self):
        self.request("stopped",404,42,auth="bad")
        for value in (True,False,-1,5001,0.5,"42",{"delay":42}):
            self.request("stopped",400,value)
        self.request("stopped",200,0)
        self.request("stopped",200,0)
        self.request("stopped",409,1)

    def test_pause_is_controller_only(self):
        for i in ("1","2"):
            for name in ("pause","resume"):
                self.request(name+i,404,True)
                self.request(name+i,204)
            for name in ("paused","back"):
                self.request(name+i,404,True,auth="bad")
                self.request(name+i,400,1)
                self.request(name+i,200,True)
        self.request("paused3",404,True)

    def test_receipts_are_bounded_and_retries_idempotent(self):
        self.request("ready", 400, "1")
        self.request("ready", 200, True)
        self.request("ready", 200, True)
        self.request("stored", 400, {"lane": 3, "bytes": 42})
        self.request("stored", 400, {"lane": 1, "bytes": 2**31})
        self.request("stored", 400, "x" * 1025)
        self.request("closed", 200, True)


if __name__ == "__main__":
    unittest.main()
