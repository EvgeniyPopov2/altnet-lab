"""Disposable wire worker for the three-node reputation delivery test."""
import asyncio
import base64
import json
import os
from pathlib import Path
import runpy
import socket
import ssl
import subprocess
import sys
import time
from types import SimpleNamespace

root = Path(sys.argv[1])
api = runpy.run_path(str(root / "contact_sync.py"))
Sync, Mailbox, Delivery = api["Sync"], api["Mailbox"], api["ReputationDelivery"]
cfg = json.loads(sys.stdin.readline())
PORT = cfg["port"]
Sync.exchange.__globals__["PORT"] = PORT
address = cfg["address"]
certificate = subprocess.check_output(["openssl", "x509", "-in", str(root/"cert"), "-outform", "DER"])
certificate_b64 = base64.b64encode(certificate).decode()


class Lobby:
    def __init__(self):
        self.me = {"device":cfg["device"], "address":address, "certificate":certificate_b64}
        self.room = None
    def bound(self, destination, port, listener=False):
        sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((address, port if listener else 0))
        sock.setblocking(False)
        return sock
    def wake_delivery(self, _): pass


class Network:
    api = {"ERRORS":(Exception,)}
    def outgoing(self, _): return {}
    def receive(self, *_): pass


class Meeting:
    batch = 32
    def offers(self, *_): return [], {}
    def match(self, *_): return []
    def learn(self, *_): pass


def emit(value):
    print(json.dumps(value), flush=True)


async def main():
    lobby = Lobby()
    sync = Sync(lobby)
    sync.mail = Mailbox(root/"test-mail.sqlite", bytes.fromhex(cfg["storage"]))
    sync.reputation = Delivery(sync)
    sync.own = "alt://contact/v1/fixture"
    sync.own_hash = __import__("hashlib").sha256(sync.own.encode()).hexdigest()
    sync.network = Network()
    sync.meeting = Meeting()
    sync.in_tags = {}
    sync.auth = {}
    for row in cfg["peers"]:
        key = bytes.fromhex(row["key"])
        p = {"id":row["id"], "dev":row["device"], "key":key, "route":(row["address"],row["pin"]),
             "auth":api["b64"](api["mac"](key,"peer:"+row["device"])),
             "tx":api["b64"](api["mac"](key,"out:"+row["device"])),
             "rx":api["b64"](api["mac"](key,"in:"+row["device"])),
             "next":0, "delay":2, "last":0, "failed":False}
        sync.peers[p["dev"]] = p
        sync.auth[p["auth"]] = p
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version=context.maximum_version=ssl.TLSVersion.TLSv1_3
    context.load_cert_chain(root/"cert",root/"key")
    sync.server = await asyncio.start_server(sync.receive, sock=lobby.bound(None, PORT, True),
                                             ssl=context, ssl_handshake_timeout=4)
    emit({"ready":True})
    try:
        while True:
            line=await asyncio.to_thread(sys.stdin.readline)
            if not line: break
            command=json.loads(line)
            try:
                action=command["action"]
                if action=="queue":
                    result=sync.reputation.queue(command["contact"],command["token"])
                elif action=="exchange":
                    peer=sync.peers[command["device"]]
                    sync.active.add(peer["dev"])
                    await sync.exchange(peer)
                    result={"failed":peer["failed"],"outgoing":sync.reputation.outgoing(peer)}
                elif action=="next":
                    result=sync.reputation.next()
                elif action=="ack":
                    sync.reputation.acknowledge(command["sender"],command["device"],command["id"])
                    result=True
                elif action=="discard":
                    sync.reputation.acknowledge(command["sender"],command["device"],command["id"],discard=True)
                    result=True
                elif action=="status":
                    result=sync.reputation.status(command["contact"],command["id"])
                elif action=="tamper":
                    peer=sync.peers[command["device"]]
                    try:
                        sync.reputation.receive(peer,{"rep1":{"id":"a"*64,"token":"alt://reputation/v1/fake"}})
                    except ValueError:
                        result=True
                    else:
                        result=False
                elif action=="stop":
                    emit({"value":True})
                    break
                else: raise ValueError("unknown command")
                emit({"value":result})
            except Exception as error:
                emit({"error":type(error).__name__})
    finally:
        sync.server.close()
        await sync.server.wait_closed()
        for task in list(sync.receivers):
            task.cancel()
        await asyncio.gather(*sync.receivers,return_exceptions=True)
        sync.mail.db.close()


asyncio.run(main())
