"""Общий реестр имён, проверка ответов и транспорт установленного клиента Ubuntu."""
import asyncio
import base64
import copy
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
from cryptography.exceptions import InvalidSignature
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
LOCAL_LIMIT = 65536
# Размеры порций независимы от длины истории и числа добровольцев.
CHECKPOINT_SIZE = 12
ROSTER_PAGE = 12
PROBE_WORKERS = 8
HANDOVER = "altnet-name-handover-v1+jws"
PROBE = "altnet-name-probe-v1+jws"
NOMINATION = "altnet-name-reserve-v1+jws"


def check(ok):
    if not ok:
        raise ValueError("Некорректная запись общего реестра")


def text(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True)


def distinct(pairs):
    result = dict(pairs)
    check(len(pairs) == len(result))
    return result


def parse(raw, limit=LIMIT):
    check(len(raw) <= limit)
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
    body = token_body(kind, value)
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


def endpoint(row):
    return hashed(text([row[k] for k in ("key", "tls", "host", "port", "onion")]))


def transition(parent, old, row, snapshot):
    return hashed(text(["altnet-name-handover-v1", parent, old, row["key"], endpoint(row), snapshot]))


def verify_group(kind, change, signatures, keys):
    check(type(signatures) is list and len(signatures) == 5)
    seen = set()
    for token in signatures:
        v = opened(token, kind, "witness", keys)
        check(v == dict(witness=v["witness"], change=change) and v["witness"] not in seen)
        seen.add(v["witness"])


# В серии один раз известны родитель, состав, тип решения и общие поля.
# Убираем только те байты JWS, которые воспроизводятся без изменений.
# Старые подписи с другим порядком полей передаём целиком.
HISTORY_BATCH = 24
RECEIPT_BATCH = 32


def token_body(kind, value):
    return encode(text(dict(alg="EdDSA", typ=kind)).encode()) + "." + encode(text(value).encode())


def signature_part(token, kind, value):
    body, signature = token.rsplit(".", 1)
    return signature if body == token_body(kind, value) else token


def restore_token(part, kind, value):
    check(type(part) is str and len(part) < 1600)
    if "." in part:
        check(part.count(".") == 2)
        return part
    check(len(decode(part)) == 64)
    return token_body(kind, value) + "." + part


def signer_at(keys, index):
    check(type(index) is int and 0 <= index < len(keys))
    return keys[index]


def compact_move(net, view):
    step = net.steps[view]
    old, row, snapshot = step["old"], step["row"], step["snapshot"]
    change = transition(view, old, row, snapshot)
    keys = net.history[view]
    signatures = []
    for token in step["signatures"]:
        key = parse(decode(token.split(".")[1]))["witness"]
        signatures.append([keys.index(key), signature_part(token, HANDOVER, dict(witness=key, change=change))])
    return [keys.index(old), row, snapshot, signatures]


def expand_move(net, packed):
    check(type(packed) is list and len(packed) == 4)
    slot, row, snapshot, parts = packed
    check(type(parts) is list and len(parts) == net.q and len(text(row)) <= 1500)
    old = signer_at(net.keys, slot)
    change = transition(net.view, old, row, snapshot)
    signatures = []
    for pair in parts:
        check(type(pair) is list and len(pair) == 2)
        key = signer_at(net.keys, pair[0])
        token = restore_token(pair[1], HANDOVER, dict(witness=key, change=change))
        check(parse(decode(token.split(".")[1]))["witness"] == key)
        signatures.append(token)
    return dict(old=old, row=row, snapshot=snapshot, signatures=signatures)


def receipt_value(view, key, name, owner, seq, epoch):
    return dict(net=view, witness=key, name=name, owner=owner, until=0, seq=seq, epoch=epoch)


def compact_receipt(net, view, name, owner, proof):
    parts = []
    for token in proof:
        v = parse(decode(token.split(".")[1]))
        key, seq, epoch = v["witness"], v["seq"], v["epoch"]
        value = receipt_value(view, key, name, owner, seq, epoch)
        parts.append([net.history[view].index(key), seq, epoch, signature_part(token, ROTATED, value)])
    return [name, owner, parts]


def expand_receipt(net, view, packed):
    check(type(packed) is list and len(packed) == 3)
    name, owner, parts = packed
    check(is_hash(name) and is_hash(owner) and type(parts) is list and len(parts) == net.q)
    tokens = []
    for part in parts:
        check(type(part) is list and len(part) == 4)
        index, seq, epoch, signature = part
        key = signer_at(net.history[view], index)
        check(type(seq) is int and 0 < seq < 2**53 and type(epoch) is int and 0 <= epoch < 2**53)
        value = receipt_value(view, key, name, owner, seq, epoch)
        token = restore_token(signature, ROTATED, value)
        check(parse(decode(token.split(".")[1])) == value)
        tokens.append(token)
    return tokens


class Network:
    def __init__(self, config):
        self.rotating = config.get("version") == 3
        extra = self.rotating and "candidates" in config
        fields(config, "version", "members", *(["period"] if self.rotating else []),
               *(["candidates"] if extra else []))
        candidates = config.get("candidates", [])
        check(type(candidates) is list)
        self.period = config.get("period", 0)
        check(type(config["version"]) is int and config["version"] in (2, 3))
        if self.rotating:
            check(type(self.period) is int and self.period in (60, 86400))
        self.size, self.q = (8, 5) if self.rotating else (N, Q)
        self.vote_type = ROTATED if self.rotating else VOTE
        rows = config["members"]
        check(type(rows) is list and len(rows) == self.size)
        genesis = sorted(r["key"] for r in rows)
        rows = rows + candidates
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
        check(len({(r["host"], r["port"]) for r in rows}) == len(rows))
        check(len({r["onion"] for r in rows}) == len(rows))
        self.keys = genesis
        for row in candidates:
            check(len(text(row)) <= 1500)
        identity = (["altnet-global-names-v3", self.period, self.keys] if self.rotating
                    else ["altnet-global-names-v2", self.keys])
        self.root = hashed(text(identity))
        self.anchors = "".join(ssl.DER_cert_to_PEM_cert(c) for c in pins)

        self.view = self.root
        self.history = {self.view: self.keys}
        self.steps = {}
        self.retired = set()
        self.seeds = set()
        self.bootstrap = {}
        self.checkpoints = []
        self.pending = []

    def candidates(self):
        return sorted(set(self.members) - set(self.keys) - self.retired - self.seeds)

    def verify_step(self, step):
        fields(step, "old", "row", "snapshot", "signatures")
        old, row, snapshot = step["old"], step["row"], step["snapshot"]
        check(self.rotating and old in self.keys and is_hash(snapshot))
        key = row["key"]
        check(key not in self.keys and key not in self.retired)
        change = transition(self.view, old, row, snapshot)
        if self.view in self.bootstrap:
            pinned = self.bootstrap[self.view]
            check(change == transition(self.view, pinned["old"], pinned["row"], pinned["snapshot"]))
        verify_group(HANDOVER, change, step["signatures"], self.keys)
        self.validate_row(row)
        check(len(text(step)) <= 4800)
        return change

    def validate_row(self, row):
        key = row["key"]
        check(self.rotating and len(text(row)) <= 1500)
        if key in self.members:
            check(self.members[key] == row)
            return
        # Архивные ключи не расходуют места резерва. Их сертификаты и
        # идентификаторы по-прежнему нельзя выдать за новую службу.
        genesis = self.history[self.root]
        Network(dict(version=3, period=self.period, members=[self.members[k] for k in genesis],
                     candidates=[row]))
        for prev in self.members.values():
            check(prev["tls"] != row["tls"] and prev["onion"] != row["onion"])
            check((prev["host"], prev["port"]) != (row["host"], row["port"]))

    def remember(self, row):
        if row["key"] not in self.members:
            self.members[row["key"]] = row
            self.anchors += ssl.DER_cert_to_PEM_cert(decode(row["tls"]))

    def advance(self, step):
        change = self.verify_step(step)
        row = step["row"]
        self.remember(row)
        self.steps[self.view] = step
        self.view = change
        self.retired.add(step["old"])
        self.keys = sorted([k for k in self.keys if k != step["old"]] + [row["key"]])
        self.history[change] = self.keys
        self.seeds.discard(row["key"])
        self.pending.append(dict(old=step["old"], key=row["key"], pin=endpoint(row), row=row,
                                 snapshot=step["snapshot"], signatures=step["signatures"]))
        if len(self.pending) == CHECKPOINT_SIZE:
            # Последнее решение пяти подписантов связывает весь префикс,
            # снимок имён и переход к восьмёрке, вычисленной из этого префикса.
            base = self.checkpoints[-1]["head"] if self.checkpoints else self.root
            self.checkpoints.append(dict(height=len(self.steps), base=base, head=change,
                                         snapshot=step["snapshot"], keys=self.keys, proof=self.pending))
            self.pending = []

    def trail(self):
        return list(self.pending)

    def append_record(self, record):
        fields(record, "old", "key", "pin", "row", "snapshot", "signatures")
        check(record["key"] == record["row"]["key"] and record["pin"] == endpoint(record["row"]))
        self.advance({k: record[k] for k in ("old", "row", "snapshot", "signatures")})

    def read_series(self, trail, checkpoints):
        check(self.rotating and type(trail) is list and len(trail) <= CHECKPOINT_SIZE)
        check(isinstance(checkpoints, (tuple, list)))
        for page in checkpoints:
            check(type(page) is dict and type(page.get("proof")) is list)
            check(type(page.get("height")) is int and len(page["proof"]) == CHECKPOINT_SIZE)
            check(len(text(page)) < LOCAL_LIMIT and page.get("base") == self.view)
            for record in page["proof"]:
                self.append_record(record)
            check(self.checkpoints[-1] == page)
        for record in trail:
            self.append_record(record)

    def resume(self, trail, checkpoints=()):
        # Не доверяем ключам из заголовка снимка. Восстанавливаем их от
        # исходной восьмёрки, независимо сверяя и старую часть истории.
        genesis = self.history[self.root]
        verified = Network(dict(version=3, period=self.period, members=[self.members[k] for k in genesis]))
        verified.read_series(trail, checkpoints)
        check(list(verified.history)[:len(self.history)] == list(self.history)[:len(verified.history)])
        staged = copy.deepcopy(self)
        for step in list(verified.steps.values())[len(self.steps):]:
            staged.advance(step)
        self.__dict__.update(staged.__dict__)

    def publication(self):
        check(self.rotating)
        result = dict(version=3, period=self.period, members=[self.members[k] for k in self.history[self.root]],
                      bootstrap=self.trail())
        if self.checkpoints:
            result.update(checkpoints=self.checkpoints, head=self.view)
        return result

    def epoch(self, now):
        return now // self.period if self.rotating else 0

    def active(self, key, epoch, view=None):
        # На каждом шаге один другой ключ переходит в режим чтения и синхронизации.
        keys = self.history[self.view if view is None else view]
        return key in keys and (not self.rotating or keys[epoch % self.size] != key)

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
        check(v["net"] in self.history)
        if self.rotating:
            check(type(v["epoch"]) is int and 0 <= v["epoch"] < 2**53 and self.active(v["witness"], v["epoch"], v["net"]))
        check(is_hash(v["name"]) and is_hash(v["owner"]))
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
            check(v["net"] == self.view and v["name"] == claim["name"] and v["owner"] == claim["owner"])
            check(v["until"] in (0, claim["until"]) and v["witness"] not in seen)
            seen.add(v["witness"])


class Transport:
    compact = True

    def __init__(self, net, profile, directory=None):
        check(profile in ("anon", "fast"))
        self.net = net
        self.ctx = net.context(directory)
        self.legacy_until = {}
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
        async def send():
            row = self.net.members[key]
            mode = (key, request["op"])
            if (self.compact and request["op"] in ("entrances", "receipts")
                    and time.monotonic() >= self.legacy_until.get(mode, 0)):
                try:
                    return await self.fetch(row, dict(request, compact=1))
                except asyncio.IncompleteReadError as exc:
                    # Прежняя служба закрывает соединение на неизвестном поле.
                    # Повтор идёт тем же профилем к тому же закреплённому узлу.
                    if exc.partial:
                        raise
                    reply = await self.fetch(row, request)
                    # Помним лишь успешный ответ старой формы на этом маршруте.
                    # Не повторяем пробу на каждой странице большого журнала.
                    if ((request["op"] == "receipts" and type(reply) is list) or
                            (request["op"] == "entrances" and type(reply) is dict and set(reply) == {"moves"})):
                        self.legacy_until[mode] = time.monotonic() + 60
                    return reply
            return await self.fetch(row, request)
        return await asyncio.wait_for(send(), timeout)


async def query(net, transport, name, ticket=None, started=None):
    # Привязка маршрута живёт только до завершения одной заявки одного профиля.
    routes = {}
    deadline = (time.monotonic() if started is None else started) + 97
    while True:
        result = await query_view(net, transport, name, ticket, routes, deadline)
        if "move" not in result:
            if net.steps:
                result["trail"] = net.trail()
                if net.checkpoints:
                    result["checkpoints"] = net.checkpoints
            return result
        for step in result["move"]:
            net.advance(step)
            for route in {transport, *routes.values()}:
                if isinstance(route, Transport):
                    route.ctx.load_verify_locations(cadata=decode(step["row"]["tls"]))


async def query_view(net, transport, name, ticket, routes, deadline):
    mark = name_hash(name)
    claim = net.ticket(ticket, int(time.time())) if ticket else None
    if claim:
        check(claim["name"] == mark)
    q = net.q
    epoch = net.epoch(int(time.time()))
    # Участники прошлых смен по-прежнему могут сообщить ранее подписанное решение.
    order = sorted(net.keys, key=lambda k: (not net.active(k, epoch), hashed(mark + k)))
    permanent, temporary, moves = {}, {}, []
    participants, used, denied = set(), set(), set()

    def certificate():
        for votes in permanent.values():
            if len(votes) >= q:
                return list(votes.values())[:q]

    async def ask(key, message, attempt):
        try:
            if net.steps:
                message = dict(message, view=net.view)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            reply = await asyncio.wait_for(attempt.call(key, message), remaining)
            if "moves" in reply or "move" in reply:
                steps = reply["moves"] if "moves" in reply else [reply["move"]]
                check(type(steps) is list and 0 < len(steps) <= CHECKPOINT_SIZE)
                verified = copy.deepcopy(net)
                for step in steps:
                    verified.advance(step)
                routes[key] = attempt
                moves.append(steps)
                return True
            fields(reply, "votes", "state")
            check(type(reply["votes"]) is list and len(reply["votes"]) <= q)
            for raw in reply["votes"]:
                v = net.ballot(raw)
                check(v["name"] == mark)
                if v["until"]:
                    check(v["net"] == net.view and claim and claim["owner"] == v["owner"] and v["until"] == claim["until"])
                    temporary[v["witness"]] = raw
                else:
                    permanent.setdefault((v["net"], v["owner"]), {})[v["witness"]] = raw
            routes[key] = attempt
            participants.add(key)
            if reply["state"] == "used":
                used.add(key)
            if reply["state"] == "denied":
                denied.add(key)
            if claim and reply["state"] == "standby" and net.active(key, epoch):
                return "standby"
            return bool(reply["votes"])
        except Exception:
            return None

    async def collect(request, done):
        # Действующий подписант может ждать первого опроса нового состава.
        # Повторяем ту же заявку по тому же маршруту без продления срока.
        failed, waiting = set(), set()

        async def send(key, retry=None):
            result = await ask(key, request, retry or routes.get(key, transport))
            if result == "standby":
                waiting.add(key)
                return False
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
            anonymous = isinstance(transport, Transport) and transport.profile == "anon"
            for i, delay in enumerate((0.6, 1.2, 2.4)):
                if i and not anonymous:
                    failed.clear()
                if not (failed or waiting) or done() or len(denied) >= q or len(used) >= q or time.monotonic()+delay >= deadline:
                    break
                await asyncio.sleep(delay)
                attempt = Transport(net, "anon") if anonymous and failed else transport
                retry, failed = failed, set()
                ready, waiting = waiting, set()
                pending = {asyncio.create_task(send(k, attempt)) for k in retry}
                pending.update(asyncio.create_task(send(k)) for k in ready)
                while pending:
                    _, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                    if done():
                        return
        finally:
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

    def approvals():
        return {**temporary, **permanent.get((net.view, claim["owner"]), {})} if claim else {}

    await collect(dict(op="request", ticket=ticket) if claim else dict(op="get", name=mark),
                  lambda: moves or certificate() or len(approvals()) >= q)
    if moves:
        return dict(move=moves[0])
    if claim and not certificate() and len(approvals()) >= q:
        await collect(dict(op="commit", ticket=ticket, proof=list(approvals().values())[:q]), lambda: moves or certificate())
        if moves:
            return dict(move=moves[0])
    proof = certificate()
    state = "confirmed" if proof else "used" if len(used) >= q else "denied" if len(denied) >= q else "pending"
    return dict(state=state, votes=proof or [], reached=len(participants), reserves=len(participants.intersection(order[q:])))


def base_config(config):
    return {k: v for k, v in config.items() if k not in ("bootstrap", "checkpoints", "head")}


def read_config(raw):
    # Файл от оператора или из установленной сборки. Сетевой ввод по-прежнему
    # ограничен 32 КиБ. В выпуске ограничена каждая отдельная страница.
    config = json.loads(raw, object_pairs_hook=distinct)
    check(type(config) is dict and type(config.get("checkpoints", [])) is list)
    header = {k: v for k, v in config.items() if k not in ("checkpoints", "candidates")}
    candidates = config.get("candidates", [])
    check(type(candidates) is list and all(len(text(row)) <= 1500 for row in candidates))
    check(len(text(header)) <= LOCAL_LIMIT)
    check(all(len(text(page)) < LOCAL_LIMIT for page in config.get("checkpoints", [])))
    return config


def client_network(config, cached=None, checkpoints=(), origin=None):
    net = Network(base_config(config))
    check(("head" in config) == ("checkpoints" in config))
    installed = config.get("checkpoints", [])
    if "head" in config:
        check("bootstrap" in config and bool(installed))
    if installed:
        net.read_series([], installed)
    if origin is not None:
        # Только локальный выпуск может быть основанием для пропуска страниц.
        # Удалённому узлу и записи из ящика выбирать начальный состав нельзя.
        fields(origin, "height", "head")
        check(installed and cached is not None and type(origin["height"]) is int)
        check(origin["height"] == len(net.steps) and origin["head"] == net.view)
        saved = copy.deepcopy(net)
        saved.read_series(cached, checkpoints)
    if "bootstrap" in config:
        net.read_series(config["bootstrap"], [])
    if "head" in config:
        check(len(net.checkpoints) == len(installed) and config["head"] == net.view)
    if origin is not None:
        common = min(len(net.history), len(saved.history))
        check(list(net.history)[:common] == list(saved.history)[:common])
        return saved if len(saved.steps) > len(net.steps) else net
    if cached is not None:
        net.resume(cached, checkpoints)
    else:
        check(not checkpoints)
    return net


def read_request(stream):
    def line():
        return parse(stream.readline(LOCAL_LIMIT+1), LOCAL_LIMIT)
    request = line()
    count = request.pop("pages", 0)
    check(type(count) is int and 0 <= count < 2**53)
    if count:
        check(request["op"] == "registry" and "checkpoints" not in request["value"])
        request["value"]["checkpoints"] = [line() for _ in range(count)]
    check(not stream.read(1))
    return request


def response_lines(result):
    if result and "checkpoints" in result:
        for page in result["checkpoints"]:
            yield text(dict(checkpoint=page))
        result = {k: v for k, v in result.items() if k != "checkpoints"}
    yield text(result)


async def refresh_entries(net, transport):
    # Резервные точки из проверенного выпуска получают только код состава.
    # Чужие адреса не используются до проверки каждой пятёрки подписей.
    hints = net.candidates()
    if not net.rotating or not hints:
        return
    deadline = time.monotonic() + (20 if transport.profile == "anon" else 6)
    while hints and time.monotonic() < deadline:
        view = net.view
        async def lookup(peer):
            try:
                reply = await transport.call(peer, dict(op="entrances", view=view))
                packed = "series" in reply
                fields(reply, "series" if packed else "moves")
                steps = reply["series" if packed else "moves"]
                check(type(steps) is list and 0 < len(steps) <= (HISTORY_BATCH if packed else CHECKPOINT_SIZE))
                updated = copy.deepcopy(net)
                for step in steps:
                    updated.advance(expand_move(updated, step) if packed else step)
                return updated
            except Exception:
                return None

        queue = iter(hints)

        async def worker():
            for peer in queue:
                if net.view != view:
                    return None
                found = await lookup(peer)
                if found:
                    return found

        tasks = [asyncio.create_task(worker()) for _ in range(min(PROBE_WORKERS, len(hints)))]
        try:
            for task in asyncio.as_completed(tasks, timeout=max(0, deadline-time.monotonic())):
                updated = await task
                if updated:
                    net.__dict__.update(updated.__dict__)
                    break
        except asyncio.TimeoutError:
            pass
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        if net.view == view:
            break
        # Если последняя страница неполная, обычный запрос продолжит цепочку.
        if any(k in net.keys for k in hints):
            break


CONTROL = "altnet-mail-control-v1+jws"
SUCCESSION = "altnet-mail-succession-v1+jws"
AUTHORIZE = "altnet-mail-activate-v1+jws"


def successor(owner, chain):
    # Первый переход разрешает исходный корень профиля. Каждый следующий
    # требует отдельного закрытого ключа из предыдущей резервной копии.
    check(is_hash(owner) and type(chain) is list and 0 < len(chain) <= 63)
    expected, used = None, set()
    for i, token in enumerate(chain, 1):
        check(type(token) is str and len(token) <= 460)
        link = opened(token, SUCCESSION, "key", None if expected is None else [expected])
        fields(link, "i", "key", "writer", "next")
        check(type(link["i"]) is int and link["i"] == i)
        if i == 1:
            check(hashed(text(dict(crv="Ed25519", kty="OKP", x=link["key"]))) == owner)
            used.add(link["key"])
        for x in (link["writer"], link["next"]):
            check(len(decode(x)) == 32 and x not in used)
            used.add(x)
        expected = link["next"]
    return link["writer"]


def control_request(net, name, request):
    fields(request, "owner", "nonce", "chain", "authorization")
    owner, nonce, chain = request["owner"], request["nonce"], request["chain"]
    check(is_hash(name) and is_hash(owner) and is_hash(nonce) and type(chain) is list)
    if not chain:
        check(request["authorization"] is None)
        return
    writer = successor(owner, chain)
    grant = opened(request["authorization"], AUTHORIZE, "writer", [writer])
    check(grant == dict(net=net.root, name=name, owner=owner, writer=writer, nonce=nonce, head=hashed(text(chain))))


def control_vote(net, key, mark, request, token):
    v = opened(token, CONTROL, "witness", [key])
    fields(v, "net", "name", "owner", "nonce", "witness", "writer", "head")
    check(v["net"] == net.view and v["name"] == mark and v["owner"] == request["owner"]
          and v["nonce"] == request["nonce"] and key in net.keys)
    check((v["writer"] == "" and v["head"] == "") or
          (len(decode(v["writer"])) == 32 and is_hash(v["head"])))
    return v["writer"], v["head"]


async def control_lookup(net, transport, name, request):
    mark = name_hash(name)
    control_request(net, mark, request)
    deadline = time.monotonic() + 94
    groups, reached = {}, set()
    # Ни одна старая квитанция не подтверждает, что ключ ещё действует.
    # Опрос всех мест важен и для доставки пропущенных обновлений.
    async def ask(key, route):
        try:
            msg = dict(op="control", view=net.view, name=mark, request=request)
            token = await route.call(key, msg)
            state = control_vote(net, key, mark, request, token)
            groups.setdefault(state, {})[key] = token
            reached.add(key)
        except (ValueError, KeyError, TypeError, InvalidSignature, OSError, asyncio.IncompleteReadError, asyncio.TimeoutError):
            return
    for attempt in range(3 if transport.profile == "anon" else 2):
        if attempt:
            await asyncio.sleep(.6)
        route = Transport(net, "anon") if attempt and transport.profile == "anon" and isinstance(transport, Transport) else transport
        tasks = [asyncio.create_task(ask(k, route)) for k in net.keys if k not in reached]
        try:
            for task in asyncio.as_completed(tasks, timeout=max(0, deadline-time.monotonic())):
                await task
                for votes in groups.values():
                    if len(votes) >= net.q:
                        return dict(controls=list(votes.values())[:net.q])
        except asyncio.TimeoutError:
            break
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    return dict(controls=[])


async def client_lookup(net, profile, name, ticket):
    started = time.monotonic()
    if net.candidates():
        await refresh_entries(net, Transport(net, profile))
    return await query(net, Transport(net, profile), name, ticket, started)


def client():
    path = HERE/"name-network.json"
    request = read_request(sys.stdin.buffer)
    fields(request, "op", "profile", "value")
    check(request["profile"] in ("anon", "fast"))
    if request["op"] == "status" and not path.exists():
        return None
    check(path.is_file() and not path.is_symlink() and path.stat().st_uid == 0 and not path.stat().st_mode & 0o022)
    config = read_config(path.read_bytes())
    if request["op"] == "status":
        net = client_network(config)
        result = dict(root=net.root, keys=net.history[net.root], **({"period": net.period} if net.rotating else {}))
        if config.get("checkpoints"):
            result["checkpoints"] = net.checkpoints
        return result
    check(request["op"] == "registry")
    q = request["value"]
    fields(q, "root", "name", "ticket", *(k for k in ("trail", "checkpoints", "origin", "control") if k in q))
    net = client_network(config, q.get("trail"), q.get("checkpoints", []), q.get("origin"))
    check(q["root"] == net.root)
    if "control" in q:
        check(q["ticket"] is None and net.rotating)
        return asyncio.run(control_lookup(net, Transport(net, request["profile"]), q["name"], q["control"]))
    result = asyncio.run(client_lookup(net, request["profile"], q["name"], q["ticket"]))
    if "origin" in q:
        check(q["origin"] is not None)
        result["origin"] = q["origin"]
        result["checkpoints"] = net.checkpoints[len(config["checkpoints"]):]
    return result


if __name__ == "__main__":
    try:
        for line in response_lines(client()):
            print(line)
    except Exception:
        raise SystemExit("Реестр недоступен") from None
