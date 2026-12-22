"""Временный вход лаборатории. Один приглашённый клиент, без доступа к файлам профиля."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import base64
import hmac
import ipaddress
import json
from pathlib import Path
import re
import runpy
import secrets
import socket
import sys
import threading
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding,PrivateFormat,PublicFormat,NoEncryption

OUT={"config","link","take","finish","pause1","pause2","resume1","resume2"}
IN={"stopped","poolReady","joined","rebuilt","hello","ready","stored","shard","closed","paused1","paused2","back1","back2"}
state={}
lock=threading.Condition()
token=secrets.token_urlsafe(32)


def valid(slot,value):
    if slot=="confirm":
        return isinstance(value,str) and bool(re.fullmatch(r"[a-f0-9]{64}",value))
    if slot=="media":
        return (type(value) is dict and set(value)=={"audio","video","paused","width","height","stages","hd"}
                and type(value["stages"]) is list and len(value["stages"])==14
                and all(type(t) is int and 0<=t<300000 for t in value["stages"])
                and all(type(value[k]) is list and len(value[k])==6 and
                        all(type(t) is int and 0<=t<300000 for t in value[k]) for k in ("audio","video"))
                and type(value["hd"]) is list and len(value["hd"])==8
                and all(type(t) is int and 0<=t<300000 for t in value["hd"])
                and all(type(value[k]) is int for k in ("width","height"))
                and (value["width"],value["height"])==(1280,720)
                and type(value["paused"]) is int and value["paused"] in (0,1))
    if slot=="timing":
        return (type(value) is dict and set(value)=={"switchMs","echoMs","bytes","resumed"}
                and all(type(t) is int and 0<t<300000 for t in value.values()))
    if slot=="livePeer":
        return (isinstance(value,dict) and set(value)=={"id","device","name","address","certificate"}
                and value["name"]=="Viewer" and "%" not in value["address"]
                and ipaddress.ip_address(value["address"]) in ipaddress.IPv6Network("200::/8")
                and all(re.fullmatch("[a-f0-9]{64}",value[k]) for k in ("id","device"))
                and 128<=len(base64.b64decode(value["certificate"],validate=True))<=1400)
    if slot=="balance":
        return (isinstance(value,dict) and set(value)=={"before","steady","switches","gapAudio","gapVideo","rx","tx","opus","missing"}
                and all(isinstance(value[k],list) and len(value[k])==7
                        and all(type(v) is int and 0<=v<=100000 for v in value[k]) for k in ("before","steady"))
                and all(type(value[k]) is int and 0<=value[k]<2**40
                        for k in ("switches","gapAudio","gapVideo","rx","tx","opus","missing")))
    if slot=="liveReport":
        return (isinstance(value,dict) and set(value)=={"before","after","switches","gapAudio","gapVideo","rx","tx","backHD","playout","parallel","videoSplit"}
                and isinstance(value["videoSplit"],list) and len(value["videoSplit"]) in (0,12)
                and bool(value["parallel"])==bool(value["videoSplit"])
                and all(type(v) is int and 0<=v<2**40 for v in value["videoSplit"])
                and isinstance(value["parallel"],list) and len(value["parallel"]) in (0,10)
                and all(type(v) is int and 0<=v<2**40 for v in value["parallel"])
                and isinstance(value["playout"],list) and len(value["playout"]) in (9,12)
                and all(type(v) is int and 0<=v<=1000000 for v in value["playout"])
                and all(0<v<=cap for v,cap in zip(value["playout"][9:],(1500,16384,256*1024)))
                and all(isinstance(value[k],list) and len(value[k])==7
                        and all(type(v) is int and 0<=v<=100000 for v in value[k]) for k in ("before","after"))
                and all(type(value[k]) is int and 0<=value[k]<2**40
                        for k in ("switches","gapAudio","gapVideo","rx","tx","backHD")))
    if slot=="stopped":
        return type(value) is int and 0<=value<=5000
    if slot=="hello":
        return (set(value)=={"ip","pin"} and "%" not in value["ip"] and
                ipaddress.IPv6Address(value["ip"]) in ipaddress.IPv6Network("200::/8")
                and re.fullmatch("[0-9a-f]{64}",value["pin"]))
    if slot in ("stored","shard"):
        if (not isinstance(value,dict) or set(value)!={"lane","bytes"} or type(value["bytes"]) is not int
                or type(value["lane"]) is not int or value["lane"] not in range(6 if slot=="shard" else 3)):
            return False
        config=state.get("config",{})
        size=config.get("size")
        # Подтверждение относится к дополненной полосе шифротекста.
        # Сам файл через HTTP не проходит, размер запроса ограничен 1024 байтами.
        if slot=="shard" and len(config.get("ids",[]))==10 and size in (32*1024**2+1,64*1024**2+1):
            part=192*1024
            return value["bytes"]==((size+part-1)//part)*((part+16)//4)
        return 0<value["bytes"]<16*1024**2
    return value is True


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def setup(self):
        super().setup()
        self.connection.settimeout(12)
    def slot(self,allowed):
        key=self.path.removeprefix("/")
        if key in allowed and hmac.compare_digest(self.headers.get("Authorization",""),"Bearer "+token):
            return key
        self.send_error(404)
    def reply(self,status,data=b""):
        self.send_response(status)
        self.send_header("Content-Length",str(len(data)))
        self.end_headers()
        if data:self.wfile.write(data)
    def do_GET(self):
        key=self.slot(OUT)
        if key:
            with lock:
                # На шести машинах короткий опрос создавал сотни лишних
                # потоков Tor, пока шла передача. Будим сразу по готовности.
                if key not in state and len(state.get("config",{}).get("ids",[])) in (10,11):
                    lock.wait_for(lambda:key in state,timeout=7)
                data=state.get(key)
            self.reply(204 if data is None else 200,b"" if data is None else json.dumps(data).encode())
    def do_POST(self):
        key=self.slot(IN)
        if not key:return
        try:
            n=int(self.headers["Content-Length"])
            if not 0<n<=(3072 if key=="livePeer" else 1024):raise ValueError()
            value=json.loads(self.rfile.read(n))
            if not valid(key,value):raise ValueError()
        except (ValueError,TypeError,KeyError):
            return self.reply(400)
        with lock:
            if key in state and value!=state[key]:return self.reply(409)
            state[key]=value
        self.reply(200,b"true")


class PeerLink:
    """Только для проверки отказа. Закрывается отдельный вход этого прогона."""
    def __init__(self):
        self.server = socket.create_server(("127.0.0.1", 0))
        self.clients = set()
        self.stopped = threading.Event()
        self.lock = threading.Condition()
        self.sending = 0
        self.up = self.down = 0
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self):
        while not self.stopped.is_set():
            try:
                client, _ = self.server.accept()
            except OSError:
                return
            with self.lock:
                if self.stopped.is_set() or len(self.clients) >= 8:
                    client.close()
                    continue
                try:
                    remote = socket.create_connection(("127.0.0.1", 17910), timeout=3)
                except OSError:
                    client.close()
                    continue
                remote.settimeout(None)
                self.clients.add((client, remote))
            for upload in (True, False):
                threading.Thread(target=self.pump, args=(client,remote,upload), daemon=True).start()

    def pump(self, client, remote, upload):
        a,b = (client, remote) if upload else (remote, client)
        try:
            while data := a.recv(65536):
                with self.lock:
                    if self.stopped.is_set():
                        return
                    self.sending += 1
                try:
                    b.sendall(data)
                    with self.lock:
                        if upload:self.up += len(data)
                        else:self.down += len(data)
                finally:
                    with self.lock:
                        self.sending -= 1
                        self.lock.notify_all()
        except OSError:
            pass
        finally:
            with self.lock:
                self.clients.discard((client,remote))
                self.close_pair((client,remote))

    @staticmethod
    def close_pair(pair):
        for sock in pair:
            try:sock.shutdown(socket.SHUT_RDWR)
            except OSError:pass
            sock.close()

    def report(self, cut):
        with self.lock:
            if cut:
                self.stopped.set()
                self.server.close()
                for pair in self.clients:self.close_pair(pair)
                self.clients.clear()
                # shutdown прерывает отправки. Фиксируем все уже переданные
                # байты до выдачи итоговых счётчиков, включая последний пакет.
                if not self.lock.wait_for(lambda: not self.sending, timeout=2):
                    raise TimeoutError("peer cutoff")
            return dict(up=self.up,down=self.down,open=len(self.clients),cut=self.stopped.is_set())


def main(live=False, peers=False):
    global OUT,IN
    assert __debug__
    relay = None
    if peers:
        OUT={"config","link","finish","measured"}
        IN={"confirm","ready","timing","closed","media"}
        relay=PeerLink()
    elif live:
        OUT={"config","link","go","finish","together","sample","cutComplete"}
        IN={"livePeer","connected","probe","paired","survived","ready","liveReport","balance","closed"}
    tor=runpy.run_path("/opt/altnet-browser/Browser/altnet-linux/bridge_tor.py")["command"]
    key=X25519PrivateKey.generate()
    def b32(data):return base64.b32encode(data).rstrip(b"=")
    public=b32(key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw))
    with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server,socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(12)
        sock.connect("/run/tor/control")
        with sock.makefile("rwb",buffering=0) as stream:
            tor(stream,b"AUTHENTICATE "+Path("/run/tor/control.authcookie").read_bytes().hex().encode())
            assert b"status/circuit-established=1" in tor(stream,b"GETINFO status/circuit-established")
            entry=b"ADD_ONION NEW:ED25519-V3 Flags=DiscardPK,V3Auth MaxStreams=12 ClientAuthV3="+public
            port=relay.server.getsockname()[1] if peers else 17910
            ports=f" Port=80,127.0.0.1:{server.server_port} Port=17907,127.0.0.1:{port}".encode()
            reply=tor(stream,entry+ports)
            match=re.search(rb"(?m)^ServiceID=([a-z2-7]{56})$",reply)
            assert match
            threading.Thread(target=server.serve_forever,daemon=True).start()
            # Только закрытый канал SSH организатора. Не сохранять и не журналировать.
            print(json.dumps(dict(onion=match[1].decode()+".onion",token=token,
                  auth=b32(key.private_bytes(Encoding.Raw,PrivateFormat.Raw,NoEncryption())).decode())),flush=True)
            for line in sys.stdin:
                request=json.loads(line)
                slot=request["slot"]
                # Управление доступно только по SSH оператора, не по HTTP.
                if peers and slot in ("statistics","disable"):
                    print(json.dumps(relay.report(slot=="disable")),flush=True)
                    continue
                assert slot in OUT|IN
                with lock:
                    if "value" in request:
                        assert slot in OUT and slot not in state
                        state[slot]=request["value"]
                        lock.notify_all()
                    print(json.dumps(state.get(slot)),flush=True)
            if relay:relay.report(True)
            server.shutdown()


if __name__=="__main__":main(live=sys.argv[1:]==["live"],peers=sys.argv[1:]==["peers"])
