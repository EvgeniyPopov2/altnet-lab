"""Общий реестр имён, проверка ответов и транспорт установленного клиента Ubuntu."""
import asyncio
import base64
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import sys
import time

from cryptography import x509
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(HERE))

N, Q = 6, 4
AUTO = "altnet-name-authority-v3+jws"
REQUEST = "altnet-name-request-v3+jws"
ROTATED = "altnet-name-witness-v3+jws"
CLAIM = "altnet-name-request-v2+jws"
VOTE = "altnet-name-witness-v2+jws"
WINDOW = 900
LIMIT = 32768


def check(ok):
    if not ok:
        raise ValueError("Некорректная запись общего реестра")


def text(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True)


def distinct(pairs):
    result = dict(pairs)
    check(len(pairs) == len(result))
    return result


def parse(raw):
    check(len(raw) <= LIMIT)
    return json.loads(raw, object_pairs_hook=distinct)


def fields(obj, *keys):
    check(type(obj) is dict and obj.keys() == set(keys))


def encode(raw):
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode(s):
    check(isinstance(s, str) and re.fullmatch(r"[a-zA-Z0-9_-]+", s))
    data = base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    check(encode(data) == s)
    return data


def hashed(s):
    return hashlib.sha256(s.encode("ascii")).hexdigest()


def is_hash(s):
    return isinstance(s, str) and re.fullmatch("[0-9a-f]{64}", s)


def name_hash(name):
    check(isinstance(name, str) and re.fullmatch("[a-z][a-z0-9_-]{2,31}", name))
    return hashed("altnet-mail-name-v2/" + name)


def signed(key, kind, value):
    body = encode(text(dict(alg="EdDSA", typ=kind)).encode()) + "." + encode(text(value).encode())
    return body + "." + encode(key.sign(body.encode()))


def opened(token, kind, role, keys=None):
    check(type(token) is str and len(token) < 1600)
    header, body, signature = token.split(".")
    check(parse(decode(header)) == dict(alg="EdDSA", typ=kind))
    v = parse(decode(body))
    key = v[role]
    check(keys is None or key in keys)
    Ed25519PublicKey.from_public_bytes(decode(key)).verify(decode(signature), (header+"."+body).encode())
    return v


class Network:
    def __init__(self, config):
        self.rotating = config.get("version") == 3
        fields(config, "version", "members", *(["period"] if self.rotating else []))
        self.period = config.get("period", 0)
        check(type(config["version"]) is int and config["version"] in (2, 3))
        if self.rotating:
            check(type(self.period) is int and self.period in (60, 86400))
        self.size, self.q = (8, 5) if self.rotating else (N, Q)
        self.vote_type = ROTATED if self.rotating else VOTE
        rows = config["members"]
        check(type(rows) is list and len(rows) == self.size)
        self.members = {}
        pins = set()
        for row in rows:
            fields(row, "key", "tls", "host", "port", "onion")
            check(len(decode(row["key"])) == 32 and row["key"] not in self.members)
            host = row["host"]
            check(type(host) is str and "%" not in host and ipaddress.IPv6Address(host) in ipaddress.IPv6Network("200::/8"))
            check(str(ipaddress.IPv6Address(host)) == host)
            check(type(row["port"]) is int and 1024 <= row["port"] < 65535)
            check(re.fullmatch(r"[a-z2-7]{56}\.onion", row["onion"]))
            cert = decode(row["tls"])
            x509.load_der_x509_certificate(cert)
            check(cert not in pins)
            pins.add(cert)
            self.members[row["key"]] = row
        check(len({(r["host"], r["port"]) for r in rows}) == self.size)
        check(len({r["onion"] for r in rows}) == self.size)
        self.keys = sorted(self.members)
        identity = (["altnet-global-names-v3", self.period, self.keys] if self.rotating
                    else ["altnet-global-names-v2", self.keys])
        self.root = hashed(text(identity))
        self.anchors = "".join(ssl.DER_cert_to_PEM_cert(c) for c in pins)

    def epoch(self, now):
        return now // self.period if self.rotating else 0

    def active(self, key, epoch):
        # На каждом шаге один другой ключ переходит в режим чтения и синхронизации.
        return key in self.members and (not self.rotating or self.keys[epoch % self.size] != key)

    def context(self, path=None, server=False):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_3
        ctx.load_verify_locations(cadata=self.anchors)
        if path:
            ctx.load_cert_chain(path/"cert.pem", path/"tls.pem")
        if server:
            ctx.verify_mode = ssl.CERT_OPTIONAL
        else:
            ctx.check_hostname = False  # Ниже обязательна точная сверка DER конкретного узла.
            ctx.verify_mode = ssl.CERT_REQUIRED
        return ctx

    def ballot(self, token):
        v = opened(token, self.vote_type, "witness", self.members)
        fields(v, "net", "witness", "name", "owner", "until", "seq", *(["epoch"] if self.rotating else []))
        if self.rotating:
            check(type(v["epoch"]) is int and 0 <= v["epoch"] < 2**53 and self.active(v["witness"], v["epoch"]))
        check(v["net"] == self.root and is_hash(v["name"]) and is_hash(v["owner"]))
        check(type(v["until"]) is int and 0 <= v["until"] < 2**53)
        check(type(v["seq"]) is int and 0 <= v["seq"] < 2**53 and bool(v["seq"]) != bool(v["until"]))
        return v

    def ticket(self, token, now):
        v = opened(token, REQUEST if self.rotating else CLAIM, "device")
        fields(v, "net", "device", "name", "owner", "until", *(["authority"] if self.rotating else []))
        if self.rotating:
            # Ни имя в карточке, ни список устройств, ни второй профиль для допуска не нужны.
            cert = opened(v["authority"], AUTO, "root")
            fields(cert, "root", "device")
            check(cert["device"] == v["device"])
            check(hashed(text(dict(crv="Ed25519", kty="OKP", x=cert["root"]))) == v["owner"])
        check(v["net"] == self.root and is_hash(v["name"]) and is_hash(v["owner"]))
        check(type(v["until"]) is int and now < v["until"] <= now + WINDOW + 60)
        return v

    def attest(self, tokens, claim):
        check(type(tokens) is list and len(tokens) == self.q)
        seen = set()
        for token in tokens:
            v = self.ballot(token)
            check(v["name"] == claim["name"] and v["owner"] == claim["owner"])
            check(v["until"] in (0, claim["until"]) and v["witness"] not in seen)
            seen.add(v["witness"])


class Transport:
    def __init__(self, net, profile, directory=None):
        check(profile in ("anon", "fast"))
        self.net = net
        self.ctx = net.context(directory)
        self.profile = profile
        self.isolation = secrets.token_hex(24).encode()
        self.source = None
        if profile == "fast":
            from contact_air import mesh_address
            self.source = mesh_address()[1]

    async def channel(self, row):
        if self.profile == "anon":
            from onion_proxy import managed_socket, tor_stream
            from mailbox_bridge import direct_allowed
            proxy = managed_socket()
            check(proxy or direct_allowed())
            dial = asyncio.open_unix_connection(str(proxy)) if proxy else asyncio.open_connection("127.0.0.1", 9050)
            _, stream = await tor_stream(row["onion"].encode("ascii"), self.isolation, dial, 443)
            try:
                sock = stream.get_extra_info("socket").dup()
            finally:
                stream.close()
            try:
                return await asyncio.open_connection(sock=sock, ssl=self.ctx, server_hostname="", limit=LIMIT)
            except BaseException:
                sock.close()
                raise
        return await asyncio.open_connection(row["host"], row["port"], family=socket.AF_INET6,
                                             flags=socket.AI_NUMERICHOST, local_addr=(self.source, 0),
                                             ssl=self.ctx, server_hostname="", limit=LIMIT)

    async def fetch(self, row, request):
        reader, writer = await self.channel(row)
        try:
            cert = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
            check(cert == decode(row["tls"]))
            data = text(request).encode()
            check(len(data) < LIMIT)
            writer.write(data + b"\n")
            await writer.drain()
            return parse(await reader.readuntil(b"\n"))
        finally:
            writer.close()

    async def call(self, key, request):
        timeout = 24 if self.profile == "anon" else 4
        return await asyncio.wait_for(self.fetch(self.net.members[key], request), timeout)


async def query(net, transport, name, ticket=None):
    mark = name_hash(name)
    claim = net.ticket(ticket, int(time.time())) if ticket else None
    if claim:
        check(claim["name"] == mark)
    q = net.q
    epoch = net.epoch(int(time.time()))
    # Участники прошлых смен по-прежнему могут сообщить ранее подписанное решение.
    order = sorted(net.keys, key=lambda k: (not net.active(k, epoch), hashed(mark + k)))
    permanent, temporary = {}, {}
    participants, used, denied = set(), set(), set()

    def certificate():
        for votes in permanent.values():
            if len(votes) >= q:
                return list(votes.values())[:q]

    async def ask(key, message, attempt):
        try:
            reply = await attempt.call(key, message)
            fields(reply, "votes", "state")
            check(type(reply["votes"]) is list and len(reply["votes"]) <= q)
            for raw in reply["votes"]:
                v = net.ballot(raw)
                check(v["name"] == mark)
                if v["until"]:
                    check(claim and claim["owner"] == v["owner"] and v["until"] == claim["until"])
                    temporary[v["witness"]] = raw
                else:
                    permanent.setdefault(v["owner"], {})[v["witness"]] = raw
            participants.add(key)
            if reply["state"] == "used":
                used.add(key)
            if reply["state"] == "denied":
                denied.add(key)
            return bool(reply["votes"])
        except Exception:
            return None

    async def collect(request, done):
        # Повторяем один раз только оборванные маршруты. Не продлеваем заявку и
        # не считаем два ответа одного проверяющего разными голосами.
        failed = set()

        async def send(key):
            result = await ask(key, request, transport)
            if result is None:
                failed.add(key)
            return result

        pending = {asyncio.create_task(send(k)) for k in order[:q]}
        spares = order[q:]
        try:
            while pending:
                finished, pending = await asyncio.wait(pending, timeout=1.5 if spares else None,
                                                return_when=asyncio.FIRST_COMPLETED)
                if done():
                    return
                if spares and (not pending or not finished or any(not t.result() for t in finished)):
                    pending.update(asyncio.create_task(send(k)) for k in spares)
                    spares.clear()
            if failed and not done() and len(denied) < q and len(used) < q:
                await asyncio.sleep(0.6)
                attempt = transport
                if isinstance(transport, Transport) and transport.profile == "anon":
                    attempt = Transport(net, "anon")
                pending = {asyncio.create_task(ask(k, request, attempt)) for k in failed}
                end = time.monotonic() + 18
                while pending and time.monotonic() < end:
                    _, pending = await asyncio.wait(pending, timeout=max(0, end-time.monotonic()),
                                                    return_when=asyncio.FIRST_COMPLETED)
                    if done():
                        return
        finally:
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

    def approvals():
        return {**temporary, **permanent.get(claim["owner"], {})} if claim else {}

    await collect(dict(op="request", ticket=ticket) if claim else dict(op="get", name=mark),
                  lambda: certificate() or len(approvals()) >= q)
    if claim and not certificate() and len(approvals()) >= q:
        await collect(dict(op="commit", ticket=ticket, proof=list(approvals().values())[:q]), certificate)
    proof = certificate()
    state = "confirmed" if proof else "used" if len(used) >= q else "denied" if len(denied) >= q else "pending"
    return dict(state=state, votes=proof or [], reached=len(participants), reserves=len(participants.intersection(order[q:])))


def client():
    path = HERE/"name-network.json"
    request = parse(sys.stdin.buffer.read(8193))
    fields(request, "op", "profile", "value")
    check(request["profile"] in ("anon", "fast"))
    if request["op"] == "status" and not path.exists():
        return None
    check(path.is_file() and not path.is_symlink() and path.stat().st_uid == 0 and not path.stat().st_mode & 0o022)
    net = Network(parse(path.read_bytes()))
    if request["op"] == "status":
        return dict(root=net.root, keys=net.keys, **({"period": net.period} if net.rotating else {}))
    check(request["op"] == "registry")
    q = request["value"]
    fields(q, "root", "name", "ticket")
    check(q["root"] == net.root)
    return asyncio.run(query(net, Transport(net, request["profile"]), q["name"], q["ticket"]))


if __name__ == "__main__":
    try:
        print(text(client()))
    except Exception:
        raise SystemExit("Реестр недоступен") from None
