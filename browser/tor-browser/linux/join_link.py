"""Single-use rendezvous on the fast interface. Only a confirmed request gets membership."""
import asyncio
import base64
import hashlib
import hmac
import ipaddress
import json
import re
import runpy
import secrets
import ssl
import time
from collections import Counter
from contextlib import suppress
from pathlib import Path

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

PORT = 17909
PREFIX = "alt://join/v1/"
V2 = "alt://join/v2/"
V3 = "alt://join/v3/"
DOMAIN = b"AltNet signed entry peers v2\0"
ONION_DOMAIN = b"AltNet signed onion entry peers v3\0"
bootstrap = runpy.run_path(str(Path(__file__).with_name("invite_transport.py")))
CACHE = "join-transport-peers"
GRANTS = "join-onion-consent"
TTL = 900
HOST, GUEST = "join-link-out", "join-link-in"


def check(ok):
    if not ok:
        raise ValueError("Приглашение больше недоступно. Попросите новую ссылку.")


def pack(raw):
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode(link):
    check(isinstance(link, str) and re.fullmatch(r"alt://join/(?:v1/[A-Za-z0-9_-]{160}|v[23]/[A-Za-z0-9_-]{260,1400})", link))
    token = link[len(PREFIX):]
    raw = base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
    check(pack(raw) == token)
    entries = []
    if link.startswith((V2, V3)):
        onion = link.startswith(V3)
        size = int.from_bytes(raw[120:122], "big")
        check(0 < size <= 600 and 122 + size + 64 < len(raw))
        der = raw[122:122+size]
        check(hmac.compare_digest(hashlib.sha256(der).digest(), raw[16:48]))
        pub = x509.load_der_x509_certificate(der).public_key()
        check(isinstance(pub, Ed25519PublicKey))
        try:
            pub.verify(raw[-64:], (ONION_DOMAIN if onion else DOMAIN) + raw[:-64])
        except InvalidSignature as exc:
            raise ValueError("Подпись точек входа не совпала.") from exc
        entries = bootstrap["unpack_peers"](raw[122+size:-64], onion=onion)
        raw = raw[:120]
    address = ipaddress.IPv6Address(raw[:16])
    expiry = int.from_bytes(raw[-8:], "big")
    check(address in ipaddress.IPv6Network("200::/8") and time.time() < expiry <= time.time()+TTL+60)
    return str(address), raw[16:48].hex(), raw[48:80].hex(), raw[80:112], expiry, entries


def digest(value):
    return hashlib.sha256(value).hexdigest()


def transcript(challenge, secret, card):
    return b"AltNet link proof v1\0" + challenge + secret + hashlib.sha256(card.encode()).digest()


def code(secret, pin):
    value = hmac.digest(secret, b"AltNet link confirmation v1\0"+bytes.fromhex(pin), "sha256")
    return "%06d" % (int.from_bytes(value[:4], "big") % 1000000)


class EntryExchange:
    """Short-lived recommendations over the authenticated fast contact channel."""

    SLOT = "fast-entry-v1"
    SETTING = "fast-entry-policy"
    DOMAIN = b"AltNet fast entry recommendation v1\0"
    LIFETIME = 6 * 3600
    REFRESH = 600
    HOPS = 2

    def __init__(self, links):
        self.links = links
        self.sync = links.sync
        self.mail = links.mail
        setting = self.mail.get(self.SETTING, "current") or {}
        self.disabled = setting.get("disabled", 0)
        self.local = []
        self.refresh_at = 0
        self.sent = {}
        self.sources = {}
        self.selected = {}
        self.pending = 0
        # The mailbox is per fast profile. Recheck signatures against the
        # current card even after a restart or a replacement of the device.
        for p in getattr(self.sync, "peers", {}).values():
            if self.contact(p):
                with suppress(ValueError, TypeError, KeyError, InvalidSignature):
                    record = self.mail.get(self.SLOT, p["dev"])
                    if record:
                        self.verify(p, record, int(time.time()))
                        self.sources[p["dev"]] = record

    def contact(self, p):
        if (p.get("own") or p.get("entryTrust") not in ("trusted", "verified")
                or self.sync.peers.get(p["dev"]) is not p or p["id"] == self.sync.me["id"]):
            return None
        card = self.links.lobby.known.get(p["id"])
        return card if card and card[0]["device"] == p["dev"] else None

    def set_enabled(self, enabled):
        check(type(enabled) is bool and not self.links.lobby.room and self.direct())
        if enabled == (not self.disabled):
            return
        disabled = 0 if enabled else int(time.time())
        with self.mail.transaction():
            self.mail.remove(self.SETTING, "current")
            self.mail.put(self.SETTING, "", "current", {"disabled":disabled}, 2**62, 1)
            if disabled:
                self.mail.clear_slot(self.SLOT)
        self.disabled = disabled
        self.sources.clear()
        self.sent.clear()
        self.selected.clear()
        self.pending = self.refresh_at = self.links.next_restore = 0
        self.local.clear()
        for p in self.sync.peers.values():
            if self.contact(p):
                p["next"] = 0
        self.sync.copy_wake.set()

    def enabled(self):
        return not self.disabled and self.direct()

    def direct(self):
        if self.links.transport.current.onion:
            return False
        for slot in (CACHE, GUEST):
            saved = self.mail.get(slot, "current") or {}
            if any(map(bootstrap["via_tor"], saved.get("entries", ()))):
                return False
        return True

    @classmethod
    def message(cls, sender, target, record):
        value = [sender["id"], sender["device"], target["id"], target["device"],
                 record["v"], record["issued"], record["entries"]]
        return cls.DOMAIN + json.dumps(value, separators=(",", ":")).encode("ascii")

    def verify(self, p, record, now):
        card = self.contact(p)
        check(card and type(record) is dict and set(record) == {"v", "issued", "entries", "signature"})
        issued, rows, sig = record["issued"], record["entries"], record["signature"]
        check(type(record["v"]) is int and record["v"] == 1 and type(issued) is int
              and max(p.get("since", 0), now-self.LIFETIME) <= issued <= now+60
              and type(rows) is list and len(rows) <= bootstrap["LIMIT"]
              and type(sig) is str and re.fullmatch("[0-9a-f]{128}", sig))
        hosts, pins = set(), set()
        for row in rows:
            check(type(row) is list and len(row) == 3)
            uri, until, depth = row
            check(type(uri) is str and uri.startswith("tls://") and bootstrap["peer"](uri) == uri
                  and type(until) is int and issued < until <= issued+self.LIFETIME
                  and type(depth) is int and 0 <= depth <= self.HOPS)
            host, pin = uri.split("?key=")
            check(host not in hosts and pin not in pins)
            hosts.add(host)
            pins.add(pin)
        key = x509.load_der_x509_certificate(card[1]).public_key()
        check(isinstance(key, Ed25519PublicKey))
        key.verify(bytes.fromhex(sig), self.message(card[0], self.sync.me, record))

    def receive(self, p, record):
        if not self.enabled():
            return
        now = int(time.time())
        old = self.sources.get(p["dev"])
        if old is not None and record == old:
            return  # Already authenticated, no deadline or storage change.
        self.verify(p, record, now)
        if old:
            delta = record["issued"] - old["issued"]
            # Always allow withdrawals, including partial ones. Coalesce
            # additions from a rapidly changing source for one sync period.
            previous = {u for u, _, _ in old["entries"]}
            current = {u for u, _, _ in record["entries"]}
            if delta <= 0 or (delta < 30 and not current < previous):
                return
        # A signed empty snapshot is a withdrawal. Keep its high-water mark
        # longer than any replayable recommendation, including clock skew.
        with self.mail.transaction():
            self.mail.remove(self.SLOT, p["dev"])
            self.mail.put(self.SLOT, "", p["dev"], record, now+2*self.LIFETIME)
        self.sources[p["dev"]] = record
        self.links.next_restore = 0

    def qualified(self, fixed, *, relay=False):
        if not self.sources or not self.enabled():
            return {}, 0
        now = int(time.time())
        votes = {}
        for dev, record in self.sources.items():
            p = self.sync.peers.get(dev)
            if (not p or not self.contact(p) or record["issued"] < p.get("since", 0)
                    or record["issued"] > now+60):
                continue
            for uri, until, depth in record["entries"]:
                if until > now:
                    votes.setdefault(uri, {})[p["id"]] = (p["entryTrust"] == "trusted", until, depth)

        # A recommendation cannot replace a local pin. Do not resolve
        # conflicting qualifying host/key bindings by arrival order.
        protected = [uri.split("?key=") for uri in fixed]
        eligible, pending = {}, 0
        for uri, sources in votes.items():
            host, pin = uri.split("?key=")
            # If a learned public address is also locally configured, the
            # independent signed lease still permits onward recommendation.
            if uri in fixed and not relay:
                continue
            if any((h == host) != (k == pin) for h, k in protected):
                continue
            if len(sources) >= 2 or any(v[0] for v in sources.values()):
                eligible[uri] = sources
            else:
                pending += 1
        bindings = [uri.split("?key=") for uri in eligible]
        hosts, pins = Counter(h for h, _ in bindings), Counter(k for _, k in bindings)
        pool = self.links.transport.fast
        active = pool.paths if pool else {}
        qualified = {}
        for uri in sorted(eligible, key=lambda u: (u not in active, -len(eligible[u]), u)):
            host, pin = uri.split("?key=")
            if hosts[host] > 1 or pins[pin] > 1:
                pending += 1
            elif len(qualified) < bootstrap["LIMIT"]:
                qualified[uri] = eligible[uri]
        return qualified, pending

    def candidates(self, fixed):
        self.selected, self.pending = self.qualified(fixed)
        return list(self.selected)

    def offer(self, p):
        card = self.contact(p)
        if not card or not self.direct():
            return None
        now = int(time.time())
        # For one lease period after opting out, publish only a withdrawal.
        if self.disabled and now >= self.disabled+self.LIFETIME:
            return None
        if not self.disabled and time.monotonic() >= self.refresh_at:
            self.local = bootstrap["installed_peers"](distribute=True)
            self.refresh_at = time.monotonic()+30
        # Only the operator's separate opt-in list can originate a lease.
        # Neither system peers nor invitations are implicitly publishable.
        entries = [(uri, 0, 0) for uri in self.local]
        pool = self.links.transport.fast
        if pool and not self.disabled:
            approved, _ = self.qualified([*self.links.saved, *self.links.operator], relay=True)
            for uri, sources in approved.items():
                path = pool.paths.get(uri)
                if p["id"] in sources or not path or not path.online:
                    continue
                until = min(v[1] for v in sources.values())
                depth = max(v[2] for v in sources.values())
                if depth < self.HOPS and until > now:
                    entries.append((uri, until, depth+1))
        rows = []
        for uri, until, depth in entries:
            host, pin = uri.split("?key=")
            if any(row[0].startswith(host+"?") or row[0].endswith("="+pin) for row in rows):
                continue
            rows.append([uri, until or now+self.LIFETIME, depth])
            if len(rows) == bootstrap["LIMIT"]:
                break
        old = self.sent.get(p["dev"])
        if old and now-old["issued"] < self.REFRESH and (
                [(u,d) for u,_,d in rows] == [(u,d) for u,_,d in old["entries"]]
                and all(previous[1] > now and previous[1] <= row[1]
                        for previous, row in zip(old["entries"], rows))):
            return old
        # Avoid signing two different snapshots with the same timestamp.
        if old and now <= old["issued"]:
            return None
        record = dict(v=1, issued=now, entries=rows)
        record["signature"] = self.links.key.sign(self.message(self.sync.me, card[0], record)).hex()
        self.sent[p["dev"]] = record
        return record


class Links:
    transport_api = bootstrap

    def __init__(self, sync, read, write):
        self.sync = sync
        self.lobby = sync.lobby
        self.mail = sync.mail
        self.read, self.write = read, write
        self.server = self.job = None
        self.clients = set()
        self.transport = bootstrap["CallRoutes"]()
        stored=self.mail.get(CACHE,"current") or {}
        self.saved=tuple(self.permitted(stored.get("entries",())))
        self.operator = []
        self.next_discovery = 0
        self.ticket_check=0
        self.load_tickets(stored)
        self.next_restore = 0
        self.check_peers_at = 0
        self.route_probe = ((), 0, False)
        self.next_try = 0
        self.retry_delay = 2
        self.join_epoch = None
        self.key = serialization.load_pem_private_key((self.lobby.pair/"key").read_bytes(), password=None)
        self.recommendations = EntryExchange(self)

    def permitted(self, entries):
        grants = (self.mail.get(GRANTS,"current") or {}).get("entries", ())
        return [e for e in entries if not bootstrap["via_tor"](e) or e in grants]

    def grant(self, entries):
        previous = (self.mail.get(GRANTS,"current") or {}).get("entries", [])
        self.save(GRANTS,dict(entries=list(dict.fromkeys([*entries,*previous]))[:8],until=2**62))

    async def mixed_permission(self, enable):
        check(type(enable) is bool and not self.lobby.room)
        stored = self.mail.get(CACHE,"current") or {}
        guest = self.mail.get(GUEST,"current") or {}
        if enable:
            self.grant([e for e in [*guest.get("entries",()),*stored.get("entries",())] if bootstrap["via_tor"](e)])
        else:
            self.mail.remove(GRANTS,"current")
            if self.job:
                self.job.cancel()
                await asyncio.gather(self.job,return_exceptions=True)
                self.job=None
            await self.transport.update([])
        self.saved=tuple(self.permitted(stored.get("entries",())))
        self.load_tickets(stored)
        self.route_probe=((),0,False)
        self.next_restore=0

    def load_tickets(self, stored):
        from urllib.parse import urlsplit
        tickets=stored.get("tickets",{})
        self.transport.current.tickets={urlsplit(e).hostname.encode("ascii"):token
            for e,token in tickets.items() if e in self.saved and bootstrap["via_tor"](e)
            and isinstance(token,str) and re.fullmatch(r"[A-Za-z0-9_=-]{80,8192}",token)}

    async def remember_routes(self, verified):
        now=time.monotonic()
        if now<self.ticket_check:
            return
        self.ticket_check=now+45
        for entry in verified:
            if entry not in self.saved or not bootstrap["via_tor"](entry):
                continue
            try:
                token=await self.transport.remember(entry)
            except (OSError,asyncio.TimeoutError):
                continue
            if token:
                stored=self.mail.get(CACHE,"current") or {}
                if entry not in stored.get("entries",[]):
                    return
                tickets={**stored.get("tickets",{}),entry:token}
                stored=dict(stored,tickets=tickets,until=2**62)
                self.save(CACHE,stored)
                self.load_tickets(stored)
                self.ticket_check=now+3600
                return

    def save(self, slot, item):
        with self.mail.transaction():
            self.mail.remove(slot, "current")
            self.mail.put(slot, "", "current", item, item["until"], 1)

    def offer(self):
        network = self.sync.network
        catalog = network.catalog()
        if not catalog or catalog.until <= time.time():
            raise ValueError("Для приглашения нужен действующий каталог вашей сети.")
        row = self.mail.db.execute("SELECT packet FROM directory_catalog WHERE issuer=? AND rev=?",
                                   (catalog.public, catalog.rev)).fetchone()
        check(row)
        return dict(config=dict(issuer=catalog.public.hex(), readKey=catalog.read_key.hex(), mirrors=catalog.mirrors),
                    packet=pack(row[0]))

    async def listen(self):
        if self.server or not self.mail.get(HOST, "current"):
            return
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ctx.maximum_version = ssl.TLSVersion.TLSv1_3
        ctx.num_tickets = 0
        ctx.load_cert_chain(self.lobby.pair/"cert", self.lobby.pair/"key")
        sock = self.lobby.bound(None, PORT, True)
        try:
            self.server = await asyncio.start_server(self.handle, sock=sock, ssl=ctx, ssl_handshake_timeout=7, backlog=8)
        except BaseException:
            sock.close()
            raise

    async def refresh_peers(self, stored):
        matched = await self.transport.connected()
        current = self.mail.get(CACHE, "current") or {}
        if current != stored:
            return current
        known = [uri for uri in matched if uri in stored.get("entries", [])]
        if known:
            verified = list(dict.fromkeys([*known, *stored.get("verified", [])]))[:4]
            if verified != stored.get("verified", []):
                stored = dict(stored, verified=verified)
                self.save(CACHE, dict(stored, until=2**62))
        if known:
            await self.remember_routes(known)
        return self.mail.get(CACHE,"current") or stored

    def direct_entries(self, entries):
        # A saved onion route (including revoked grants) must never be
        # converted into a public dial on error or at the next unlock.
        if any(map(bootstrap["via_tor"], entries)):
            return list(entries)
        if time.monotonic() >= self.next_discovery:
            self.operator = bootstrap["installed_peers"]()
            self.next_discovery = time.monotonic()+30
        fixed = list(dict.fromkeys([*entries, *self.operator]))[:bootstrap["LIMIT"]]
        learned = self.recommendations.candidates([*entries, *self.operator]) if hasattr(self, "recommendations") else []
        return fixed + learned

    async def restore_transport(self, *, pending_call=False):
        """Продвигаем сохранённое подключение и при закрытой панели контактов."""
        now = time.monotonic()
        if now < self.next_restore or (self.lobby.room and not pending_call):
            return
        self.next_restore = now + .75
        guest = self.mail.get(GUEST, "current")
        if guest and not guest.get("joined"):
            self.next_restore = now+3
            return
        stored = (self.mail.get(CACHE, "current") or {}).get("entries", [])
        if any(bootstrap["via_tor"](e) for e in stored):
            entries = [e for e in self.saved if bootstrap["via_tor"](e)]
        else:
            entries = self.direct_entries(self.saved)
        try:
            await self.transport.update(entries)
            if not entries:
                self.next_restore = now+8
                return
            if await self.transport.restore_saved():
                if now >= self.ticket_check and any(bootstrap["via_tor"](entry) for entry in self.saved):
                    await self.remember_routes(await self.transport.connected())
                self.next_restore = now + 8
                return True
        except (OSError, ValueError):
            self.next_restore = now + 2

    async def create(self, generation=None):
        if generation and (Path.home()/".local/share/altnet/bridge-client/enabled").is_file():
            raise ValueError("Входящая точка требует отдельного системного Tor.")
        self.offer()
        until = int(time.time())+TTL
        secret = secrets.token_bytes(32)
        raw = (ipaddress.IPv6Address(self.sync.me["address"]).packed + bytes.fromhex(self.sync.local_pin)
               + bytes.fromhex(self.sync.me["id"]) + secret + until.to_bytes(8, "big"))
        learned = await self.refresh_peers(self.mail.get(CACHE, "current") or {})
        entries = bootstrap["shareable"](self.permitted(learned.get("verified", [])), generation)
        if generation is None and any(bootstrap["via_tor"](e) for e in entries):
            entries=[]
        link = PREFIX + pack(raw)
        if entries:
            der = base64.b64decode(self.sync.me["certificate"], validate=True)
            check(len(der) <= 600 and digest(der) == self.sync.local_pin)
            body = raw + len(der).to_bytes(2, "big") + der + bootstrap["pack_peers"](entries)
            onion = bootstrap["via_tor"](entries[0])
            link = (V3 if onion else V2) + pack(body + self.key.sign((ONION_DOMAIN if onion else DOMAIN) + body))
        self.save(HOST, dict(until=until, token=digest(secret)))
        await self.listen()
        return dict(link=link, until=until)

    def redeem(self, link, allow_mixed=False):
        _, pin, owner, secret, until, entries = decode(link)
        check(owner != self.sync.me["id"] and pin != self.sync.local_pin)
        check(type(allow_mixed) is bool)
        if any(bootstrap["via_tor"](e) for e in entries):
            if not allow_mixed:
                raise ValueError("Для этого приглашения разрешите вход в Yggdrasil через Tor.")
            self.grant(entries)
        prior = self.mail.get(GUEST, "current")
        if not prior or prior.get("link") != link:
            self.save(GUEST, dict(link=link, until=until, entries=entries, code=code(secret, self.sync.local_pin)))
        self.next_try = 0
        self.retry_delay = 2
        self.join_epoch = None

    async def handle(self, reader, writer):
        task = asyncio.current_task()
        try:
            if len(self.clients) >= 8:
                return
            self.clients.add(task)
            await asyncio.wait_for(self.serve(reader, writer), 8)
        except (OSError, ValueError, TypeError, KeyError, InvalidSignature, asyncio.IncompleteReadError, asyncio.TimeoutError):
            pass
        finally:
            self.clients.discard(task)
            writer.close()

    async def serve(self, reader, writer):
        challenge = secrets.token_bytes(32)
        await self.write(writer, dict(challenge=challenge.hex()))
        req = await self.read(reader)
        secret = bytes.fromhex(req["token"])
        item = self.mail.get(HOST, "current")
        check(item and len(secret)==32 and hmac.compare_digest(item["token"], digest(secret)))
        card, der = req["card"], base64.b64decode(req["cert"], validate=True)
        check(isinstance(card,str) and card.startswith("alt://contact/v1/") and len(card)<=150000 and len(der)<=1400)
        pub = x509.load_der_x509_certificate(der).public_key()
        check(isinstance(pub, Ed25519PublicKey))
        pub.verify(bytes.fromhex(req["signature"]), transcript(challenge, secret, card))
        pin = digest(der)
        candidate = dict(card=card, pin=pin, address=str(ipaddress.IPv6Address(writer.get_extra_info("peername")[0])))
        if "candidate" not in item:
            item.update(candidate=candidate, code=code(secret, pin))
            self.save(HOST, item)
        # The first device binds the invitation. Retries must come from this exact claimant.
        check(item["candidate"]==candidate)
        owner = item.get("approved")
        peer = self.lobby.known.get(owner)
        if peer and digest(peer[1])==pin and peer[0]["address"]==candidate["address"]:
            await self.write(writer, dict(card=self.sync.own, **self.offer()))
        else:
            await self.write(writer, dict(wait=True))

    async def exchange(self, item):
        address, pin, owner, secret, _, _ = decode(item["link"])
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE  # Explicit certificate pin before sending any identity or capability.
        ctx.minimum_version = ctx.maximum_version = ssl.TLSVersion.TLSv1_3
        sock = self.lobby.bound(address, PORT)
        writer = None
        try:
            await asyncio.get_running_loop().sock_connect(sock,(address, PORT))
            reader, writer = await asyncio.open_connection(sock=sock, ssl=ctx, server_hostname="", ssl_handshake_timeout=7 if item.get("entries") and not any(bootstrap["via_tor"](e) for e in item["entries"]) else 4)
            der = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
            check(hmac.compare_digest(pin, digest(der)))
            challenge = bytes.fromhex((await self.read(reader))["challenge"])
            check(len(challenge)==32)
            signature = self.key.sign(transcript(challenge, secret, self.sync.own)).hex()
            await self.write(writer, dict(token=secret.hex(), card=self.sync.own, cert=self.sync.me["certificate"], signature=signature))
            reply = await self.read(reader)
            if reply==dict(wait=True):
                self.retry_delay=3
                return
            check(isinstance(reply["card"],str) and len(reply["card"])<=150000)
            self.validate(reply)
            current = self.mail.get(GUEST, "current")
            if current and current.get("link")==item["link"]:
                self.save(GUEST, dict(**item, candidate=dict(card=reply["card"], pin=pin, address=address, owner=owner),
                                      network=dict(config=reply["config"], packet=reply["packet"])))
        finally:
            if writer:
                writer.close()
            else:
                sock.close()

    def validate(self, offer):
        api = self.sync.network.api
        cfg = offer["config"]
        check(isinstance(cfg,dict) and set(cfg)=={"issuer","readKey","mirrors"})
        api["mirrors"](cfg["mirrors"])
        check(isinstance(offer["packet"],str) and len(offer["packet"])<=24576)
        packet = base64.b64decode(offer["packet"]+"="*(-len(offer["packet"])%4), altchars=b"-_", validate=True)
        api["verify"](packet, api["key"](cfg["issuer"]), int(time.time()), api["key"](cfg["readKey"]))
        prior = self.sync.network.catalog()
        if prior and (prior.public.hex()!=cfg["issuer"] or prior.read_key.hex()!=cfg["readKey"]):
            raise ValueError("Это устройство уже подключено к другой сети.")
        return packet

    def can_fetch(self, guest, transport_error):
        # Для прямого приглашения ждём обе сверенные привязки. Задержка
        # старого маршрута не переносится на новый подтверждённый путь.
        entries=guest.get("entries")
        if entries and not any(bootstrap["via_tor"](uri) for uri in entries):
            pool=self.transport.fast
            if (transport_error or not pool or not pool.active or not pool.active.attached
                    or pool.active.uri not in entries):
                return False
            epoch=(pool,pool.generation)
            if epoch!=self.join_epoch:
                self.join_epoch=epoch
                self.next_try=0
                self.retry_delay=2
        return time.monotonic()>=self.next_try

    async def fetch(self, item):
        try:
            direct=bool(item.get("entries")) and not any(bootstrap["via_tor"](uri) for uri in item["entries"])
            await asyncio.wait_for(self.exchange(item),16 if direct else 9)
        except (OSError,asyncio.IncompleteReadError,asyncio.TimeoutError):
            self.retry_delay=min(6 if direct else 30,self.retry_delay*2)
        except (ValueError, KeyError, TypeError, InvalidSignature):
            self.retry_delay=min(30,self.retry_delay*2)
        finally:
            self.next_try=time.monotonic()+self.retry_delay

    def approve(self, pin, owner):
        item = self.mail.get(HOST,"current")
        check(item and item.get("candidate",{}).get("pin")==pin and re.fullmatch("[0-9a-f]{64}",owner))
        item["approved"] = owner
        self.save(HOST,item)

    def cancel(self, side):
        check(side in ("host","guest"))
        self.mail.remove(HOST if side=="host" else GUEST,"current")

    async def status(self):
        await self.restore_transport()
        host = self.mail.get(HOST,"current")
        if not host and self.server:
            self.server.close()
            await self.server.wait_closed()
            self.server=None
        guest = self.mail.get(GUEST,"current")
        stored = self.mail.get(CACHE, "current") or {}
        entries = list(dict.fromkeys([*(guest or {}).get("entries", []), *stored.get("entries", [])]))
        mixed = [e for e in entries if bootstrap["via_tor"](e)]
        permitted = self.permitted(entries)
        guest_blocked = bool(guest and any(e not in permitted for e in guest.get("entries", [])))
        onion = bool(entries and bootstrap["via_tor"](entries[0]))
        entries = [] if guest_blocked else [uri for uri in permitted if bootstrap["via_tor"](uri) == onion][:4]
        if not onion and not (guest or {}).get("entries"):
            entries = self.direct_entries(entries)
        transport_error = False
        try:
            await self.transport.update(entries)
        except (OSError, ValueError):
            transport_error = True
        if stored and time.monotonic() >= self.check_peers_at:
            self.check_peers_at = time.monotonic() + 30
            await self.refresh_peers(stored)
        status={"mixedAccess": "allowed" if self.permitted(mixed) else "blocked"} if mixed else {}
        if self.transport.fast:
            status["peers"] = self.transport.fast.report()
        if (not onion and not (guest or {}).get("entries") and hasattr(self, "recommendations")
                and self.recommendations.direct()):
            rec = self.recommendations
            status["recommendations"] = dict(enabled=not rec.disabled, accepted=len(rec.selected), pending=rec.pending)
        if entries and bootstrap["via_tor"](entries[0]):
            status["entryRoute"] = "tor"
            wanted = tuple(entries)
            prior, deadline, connected = self.route_probe
            if wanted != prior or time.monotonic() >= deadline:
                connected = bool(await self.transport.connected())
                self.route_probe = (wanted, time.monotonic()+2, connected)
            status["entryConnected"] = connected and not transport_error
        else:
            self.route_probe = ((), 0, False)
        if host and host.get("candidate") and (not host.get("approved") or host["approved"] not in self.lobby.known):
            status["request"]=dict(**host["candidate"],code=host["code"])
        if not guest or guest_blocked:
            return status
        if guest.get("joined"):
            status["joined"]=guest["joined"]
        elif "candidate" in guest:
            candidate=guest["candidate"]
            peer=self.lobby.known.get(candidate["owner"])
            if peer and digest(peer[1])==candidate["pin"] and peer[0]["address"]==candidate["address"]:
                offer=guest["network"]
                packet=self.validate(offer)
                verified = await self.transport.connected() if entries else []
                if self.mail.get(GUEST, "current") != guest:
                    return status
                with self.mail.transaction():
                    if not self.sync.network.catalog():
                        self.mail.put("network-member","","current",offer["config"],2**62,1)
                    self.sync.network.catalog().accept(packet)
                    if guest.get("entries"):
                        self.mail.remove(CACHE, "current")
                        self.mail.put(CACHE, "", "current", dict(entries=entries, verified=verified), 2**62, 1)
                    self.mail.remove(GUEST,"current")
                    self.mail.put(GUEST,"","current",dict(joined=candidate["owner"],until=guest["until"]),guest["until"],1)
                if guest.get("entries"):
                    self.saved = tuple(entries)
                    self.ticket_check=0
                    await self.remember_routes(verified)
                await self.sync.refresh_directory()
                status["joined"]=candidate["owner"]
            else:
                status["ready"]=candidate
        else:
            status["waiting"]=guest["code"]
            if transport_error:
                status["transportError"] = True
            if (not self.job or self.job.done()) and self.can_fetch(guest,transport_error):
                self.next_try=time.monotonic()+3
                self.job=asyncio.create_task(self.fetch(guest))
        return status

    async def close(self):
        if self.server:
            self.server.close()
            await self.server.wait_closed()
        tasks=list(self.clients)
        if self.job:
            tasks.append(self.job)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        await self.transport.close()
