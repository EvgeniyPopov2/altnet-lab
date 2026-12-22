"""Вход по приглашению через ограниченный список TLS-пиров быстрого профиля."""
import asyncio
import base64
import ctypes
from contextlib import suppress
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import runpy
import sys
import socket
import stat
import tempfile
import time
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


LOOPBACK = Path("/run/yggdrasil/altnet-loopback.uri")
ENTRIES = Path("/etc/altnet-transport")
PORT = 17907
LIMIT = 4
ONION_ENTRY = Path("/run/altnet-onion-entry/peer")


def onion_host(public):
    checksum = hashlib.sha3_256(b".onion checksum" + public + b"\x03").digest()[:2]
    return base64.b32encode(public + checksum + b"\x03").decode("ascii").lower() + ".onion"


def via_tor(uri):
    return uri.startswith("onion://")


def peer(uri, *, operator=False):
    if not isinstance(uri, str) or len(uri) > 160:
        raise ValueError("Некорректная точка входа.")
    onion = re.fullmatch(r"onion://([a-z2-7]{56})\.onion:17907\?key=([a-f0-9]{64})", uri)
    if onion:
        public = base64.b32decode(onion[1].upper())[:32]
        if onion_host(public) != onion[1] + ".onion":
            raise ValueError("Некорректная контрольная сумма адреса Tor.")
        return uri
    match = re.fullmatch(r"tls://(\[[0-9a-fA-F:]+\]|[0-9.]+):17907\?key=([0-9a-f]{64})", uri)
    if not match:
        raise ValueError("Для входа нужен TLS-пир с закреплённым ключом.")
    address = ipaddress.ip_address(match[1].strip("[]"))
    if operator and any(address in ipaddress.ip_network(cidr) for cidr in
                        ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16","fc00::/7")):
        host = str(address) if address.version == 4 else f"[{address}]"
        return f"tls://{host}:{PORT}?key={match[2]}"
    if (not address.is_global or address.is_reserved or address.is_multicast or
            (address.version == 6 and (address not in ipaddress.ip_network("2000::/3")
                                       or address.sixtofour or address.teredo))):
        raise ValueError("В приглашении допустим только публичный одноадресный IP.")
    host = str(address) if address.version == 4 else f"[{address}]"
    return f"tls://{host}:{PORT}?key={match[2]}"


def local_entry():
    try:
        value = peer(ONION_ENTRY.read_text(encoding="ascii").strip())
        if via_tor(value):
            return value
    except (OSError, ValueError):
        pass
    return None


def entry_generation(uri):
    return hashlib.sha256(uri.encode("ascii")).hexdigest()


def shareable(learned, expected_generation=None):
    local = local_entry()
    if expected_generation is not None and (not local or entry_generation(local) != expected_generation):
        raise ValueError("Точка входа сменилась. Проверьте её состояние и создайте новую ссылку.")
    if local:
        try:
            primary, alternate = ONION_ENTRY.with_name("aliases").read_text(encoding="ascii").splitlines()
            if (primary == local and alternate != local and via_tor(peer(alternate)) and
                    alternate.rsplit("?key=",1)[1] == local.rsplit("?key=",1)[1]):
                return [local, alternate]
        except (OSError, ValueError):
            pass
        return [local]
    values = []
    for name in ("invite-peers.json", "peers.json"):
        if name == "peers.json":
            values.extend(learned)
        try:
            raw = (ENTRIES / name).read_bytes()
            batch = json.loads(raw) if len(raw) <= 4096 else []
            if isinstance(batch, list):
                values.extend(batch[:LIMIT])
        except (OSError, ValueError):
            pass
    result = []
    for entry in values:
        try:
            uri = peer(entry)
        except ValueError:
            continue
        if uri not in result:
            result.append(uri)
    # Одна ссылка задаёт один способ входа, в том числе при повторной передаче.
    return [uri for uri in result if via_tor(uri) == via_tor(result[0])][:LIMIT]


def pack_peers(entries):
    data = bytearray()
    if not 1 <= len(entries) <= LIMIT:
        raise ValueError("Допускается от одной до четырёх точек входа.")
    for entry in entries:
        address = urlsplit(peer(entry))
        if via_tor(entry):
            encoded = b"\x03" + base64.b32decode(address.hostname[:56].upper())[:32]
        else:
            ip = ipaddress.ip_address(address.hostname)
            encoded = bytes([ip.version]) + ip.packed
        data.extend(encoded + bytes.fromhex(address.query[4:]))
    return bytes(data)


def unpack_peers(data, *, onion=False):
    result = []
    while data and len(result) < LIMIT:
        size = ({3: 32} if onion else {4: 4, 6: 16}).get(data[0])
        if not size or len(data) < 33 + size:
            raise ValueError("Повреждён адрес точки входа.")
        if onion:
            endpoint = "onion://" + onion_host(data[1:1 + size])
        else:
            address = ipaddress.ip_address(data[1:1 + size])
            endpoint = "tls://" + (str(address) if size == 4 else f"[{address}]")
        uri = peer(f"{endpoint}:{PORT}?key={data[1+size:33+size].hex()}")
        if uri in result:
            raise ValueError("Повторяющаяся точка входа.")
        result.append(uri)
        data = data[33 + size:]
    if data or not result:
        raise ValueError("Некорректный список точек входа.")
    return result


class Transport:
    def __init__(self):
        self.process = self.directory = None
        self.entries = []
        self.retry = 0
        self.onion = None
        self.proxy_port = None
        self.priming = None
        self.config = None
        self.call_probe = None
        self.call_shared = False
        self.call_retry_at = 0
        self.call_entry = 0
        self.worker_wake_seen = 0
        self.tickets = {}
        self.linker = self.link_credential = self.link_endpoint = None

    @staticmethod
    def transient_identity():
        key = Ed25519PrivateKey.generate()
        seed = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
        public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        return dict(PrivateKey=(seed+public).hex(), PublicKey=public.hex())

    def stage_local_link(self):
        # Yggdrasil 0.4 не добавляет пир через admin. У отдельного резерва
        # один локальный вход, доступный только разовому ключу этого профиля.
        # Оба конца проверяют ключи даже при повторном занятии порта.
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            port = sock.getsockname()[1]
        identity = self.transient_identity()
        self.link_credential = self.transient_identity()
        endpoint = f"tls://127.0.0.1:{port}"
        self.link_endpoint = endpoint+"?key="+identity["PublicKey"]
        self.config.update(identity, Listen=[endpoint], AllowedPublicKeys=[self.link_credential["PublicKey"]])

    async def local_link(self):
        if not self.link_credential or self.onion or self.linker:
            return False
        if LOOPBACK.read_text().strip() != self.local:
            return False
        bridge = Transport()
        bridge.directory = tempfile.TemporaryDirectory(prefix="altnet-local-")
        bridge.local = self.local
        bridge.config = dict(self.link_credential, IfName="none", Listen=[],
            Peers=[self.local,self.link_endpoint], InterfacePeers={}, MulticastInterfaces=[],
            AdminListen="unix://"+bridge.directory.name+"/admin.sock", NodeInfoPrivacy=True)
        self.linker = bridge
        await bridge.launch()
        return True

    async def linked(self, rows):
        if not self.linker:
            return self.match(rows, self.local) is not None
        # Проверяем положение каждого конца. Входящий адрес соединителя
        # имеет динамический локальный порт, обратный проверяется точно.
        if not any(row.get("key")==self.link_credential["PublicKey"] and
                   re.fullmatch(r"(?:tls|tcp)://127\.0\.0\.1:[0-9]+",row.get("remote","")) for row in rows):
            return False
        ends = await self.linker.peers()
        return (self.linker.match(ends,self.local) is not None and
                self.match(ends,self.link_endpoint) is not None)


    def destination(self, uri, *, authenticated=False):
        if uri not in getattr(self, 'operator', ()):
            peer(uri)
        if not via_tor(uri):
            return uri
        # Yggdrasil 0.4 передаёт имя службе SOCKS и включает TLS и проверку ключа.
        isolation = self.onion.user.decode("ascii") + ":x@" if authenticated else ""
        return f"socks://{isolation}127.0.0.1:{self.proxy_port}/" + uri[len("onion://"):]

    async def update(self, entries, *, warm_entry=None, detached=False, managed=False):
        if self.process and self.process.returncode is None and self.entries == entries:
            proxy=self.onion
            if not proxy or not proxy.tickets or not (proxy.renew_cold or (proxy.cold_path and proxy.cold_path.lost_lease())):
                return
            if any(time.monotonic()-stamp<3 for stamp in proxy.last_receive.values()):
                return
            # Re-prime through the regular policy check if a service lease ended
            # while the user remained unlocked and the worker lost its transport.

        if self.priming is not None and self.entries == entries:
            if not self.priming.done():
                return
            task, self.priming = self.priming, None
            self.retry = time.monotonic() + 15
            await task
            await self.launch()
            return
        if entries and entries == self.entries and time.monotonic() < self.retry:
            raise OSError("Идёт повторное подключение быстрого профиля.")
        await self.close()
        if not entries:
            return
        self.entries = entries.copy()
        self.retry = time.monotonic() + 15
        local = LOOPBACK.read_text().strip()
        if not re.fullmatch(r"tls://127\.0\.0\.1:17910\?key=[0-9a-f]{64}", local):
            raise ValueError("Недоступен локальный транспорт быстрого профиля.")
        self.directory = tempfile.TemporaryDirectory(prefix="altnet-invite-")
        if len(entries) > LIMIT or any(via_tor(entry) != via_tor(entries[0]) for entry in entries):
            raise ValueError("Некорректная комбинация точек входа.")
        self.operator = installed_peers() if detached or managed else ()
        for entry in entries:
            if entry not in self.operator:
                peer(entry)
        if via_tor(entries[0]):
            proxy = runpy.run_path(str(Path(__file__).with_name("onion_proxy.py")))
            self.onion = proxy["OnionProxy"](entries)
            self.onion.tickets = self.tickets
            self.proxy_port = await self.onion.start()
        worker_entries = [warm_entry] if warm_entry is not None else entries
        self.local = local
        self.config = dict(IfName="none", Listen=[], Peers=[*(() if detached else (local,)), *(self.destination(e, authenticated=True) for e in worker_entries)], InterfacePeers={},
                      AdminListen="unix://" + self.directory.name + "/admin.sock",
                      MulticastInterfaces=[], NodeInfoPrivacy=True)
        if detached and not self.onion:
            self.stage_local_link()
        if self.onion:
            # The intermediate peer keeps its identity only for this unlocked transport.
            self.config.update(self.transient_identity())
            if warm_entry is None:
                self.priming = asyncio.create_task(self.onion.ready())
            else:
                assert warm_entry in entries
                host = urlsplit(warm_entry).hostname.encode("ascii")
                self.onion.independent(host)
                # Загруженный резервный Tor может долго ждать отдельной точки
                # встречи. Первую попытку сохраняем, вторую изолируем в том же Tor.
                self.priming = self.onion.prepare(host, cold_start=True)
        else:
            await self.launch()

    async def launch(self):
        self.process = await asyncio.create_subprocess_exec(
            sys.executable, "-IB", __file__, "worker", str(os.getpid()),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        self.process.stdin.write(json.dumps(self.config).encode())
        self.process.stdin.close()

    async def discard_call_probe(self):
        if self.call_probe is not None:
            host, task = self.call_probe
            self.call_probe = None
            if self.claimed_by_worker(host, task):
                return
            task.cancel()
            result, = await asyncio.gather(task, return_exceptions=True)
            if isinstance(result, tuple):
                result[1].close()

    def claimed_by_worker(self, host, task):
        if not self.call_shared:
            return False
        self.call_shared = False
        if self.onion.pending.get(host) is not task:
            # The local authenticated SOCKS client took ownership (or the
            # failed request was cleared). Its live stream belongs to the worker.
            return True
        del self.onion.pending[host]
        return False

    async def recover_call(self, waiting, *, paced=False, rearming=False):
        # A dial to the same authorised onion can complete while Yggdrasil 0.4
        # is between its fixed one-minute attempts. Leave every live path in place
        # until Tor has a usable replacement and there is still no incoming traffic.
        now = time.monotonic()
        if (not waiting or not self.onion or not self.process or
                any(now-stamp < 8 for stamp in self.onion.last_receive.values())):
            await self.discard_call_probe()
            return
        if self.call_probe is None:
            if now < self.call_retry_at:
                return
            private=self.onion.cold_path or self.onion
            host = private.lease_host or urlsplit(self.entries[self.call_entry % len(self.entries)]).hostname.encode("ascii")
            self.call_entry += 1
            if paced:
                dial = self.onion.dial_for_room(host)
            else:
                dial = asyncio.wait_for(self.onion.dial(host), 45)
            task = asyncio.create_task(dial)
            # Let the running worker consume this same dial if its own retry
            # arrives first. A successful hand-off preserves its local peering.
            self.call_shared = host not in self.onion.pending
            if self.call_shared:
                self.onion.pending[host] = task
            self.call_probe = host, task
            return
        host, task = self.call_probe
        if not task.done():
            # A TCP connection to the approved guard is only a scheduling hint.
            # Start the local half of the disconnected standby while Tor finishes
            # the onion circuit. A live pinned peer keeps its existing worker.
            hint = self.onion.guard_tcp_returned_at
            if (paced and self.onion.lease_writer is not None and self.call_shared and
                    hint > self.worker_wake_seen and 0 <= now-hint < 3 and
                    self.onion.pending.get(host) is task):
                self.worker_wake_seen = hint
                if not await self.connected() and not task.done() and self.onion.pending.get(host) is task:
                    self.onion.worker_handoff_until = time.monotonic()+5
                    await self.stop_worker(grace=.35)
                    await self.launch()
            return
        if (self.call_shared and self.onion.pending.get(host) is task and
                now < self.onion.worker_handoff_until and not task.cancelled() and task.exception() is None):
            return
        self.call_probe = None
        if self.claimed_by_worker(host, task):
            self.call_retry_at = now + 5
            return
        try:
            reader, writer = task.result()
        except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError):
            self.call_retry_at = now + 2
            return
        if reader.at_eof() or writer.is_closing():
            writer.close()
            self.call_retry_at = now + 2
            return
        transferred = False
        try:
            # During an ongoing conversation the quiet path may have finished
            # its own pinned handshake while the replacement was opening.
            if (rearming or not paced) and await self.connected():
                return
            await self.stop_worker(grace=.35)
            previous = self.onion.pending.pop(host, None)
            if previous is not None:
                previous.cancel()
                result, = await asyncio.gather(previous, return_exceptions=True)
                if isinstance(result, tuple):
                    result[1].close()
            self.onion.pending[host] = task
            transferred = True
            await self.launch()
        finally:
            if not transferred:
                writer.close()
            # A completed SOCKS request can still lead to a silent peering.
            # Once incoming bytes arrive the check above suppresses all probes.
            self.call_retry_at = time.monotonic() + (6 if paced else 25)

    async def read_peers(self):
        if not self.directory:
            return {}
        writer = None
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_unix_connection(self.directory.name + "/admin.sock"), 1)
            writer.write(b'{"request":"getpeers","keepalive":false}\n')
            await writer.drain()
            data = b""
            while len(data) < 32768:
                part = await asyncio.wait_for(reader.read(4096), 1)
                if not part:
                    break
                data += part
                if data.rstrip().endswith(b"}"):
                    try:
                        json.loads(data)
                        break
                    except ValueError:
                        pass
            result = json.loads(data)
            return result.get("response") or {}
        except (OSError, ValueError, KeyError, asyncio.TimeoutError):
            return {}
        finally:
            if writer:
                writer.close()

    async def peers(self):
        rows = (await asyncio.wait_for(self.read_peers(), 2)).get("peers", [])
        return list(rows.values()) if isinstance(rows, dict) else rows

    def match(self, rows, uri):
        remote = (uri if uri in (getattr(self, 'local', None), self.link_endpoint) else self.destination(uri)).split("?")[0]
        return next((row for row in rows if row.get("key") == uri.rsplit("=", 1)[1]
                     and row.get("remote", "").split("?")[0] == remote), None)

    async def connected(self):
        try:
            rows = await self.peers()
            return [uri for uri in self.entries if self.match(rows, uri) is not None]
        except asyncio.TimeoutError:
            return []

    async def stop_worker(self, grace=3):
        if self.process and self.process.returncode is None:
            try:
                self.process.terminate()
                await asyncio.wait_for(self.process.wait(), grace)
            except asyncio.TimeoutError:
                self.process.kill()
                await self.process.wait()
            except ProcessLookupError:
                pass
        self.process = None

    async def close(self):
        await self.discard_call_probe()
        self.call_retry_at = self.call_entry = self.worker_wake_seen = 0
        if self.priming is not None:
            self.priming.cancel()
            await asyncio.gather(self.priming,return_exceptions=True)
            self.priming = None
        self.config = None
        if self.linker:
            await self.linker.close()
            self.linker = None
        self.link_credential = self.link_endpoint = None
        await self.stop_worker()
        if self.onion:
            await self.onion.close()
            self.onion = self.proxy_port = None
        if self.directory:
            self.directory.cleanup()
            self.directory = None
        self.entries = []



def installed_peers(*, distribute=False):
    """Only operator-provisioned pins, never a fetched directory or the invitation export."""
    try:
        parent = ENTRIES.lstat()
        if not stat.S_ISDIR(parent.st_mode) or parent.st_uid or parent.st_mode & 0o022:
            return []
        fd = os.open(ENTRIES / ("contact-peers.json" if distribute else "peers.json"), os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid or info.st_mode & 0o022:
                return []
            raw = source.read(4097)
        values = json.loads(raw) if len(raw) <= 4096 else []
        if not isinstance(values, list) or len(values) > LIMIT:
            return []
        rows = [peer(value, operator=not distribute) for value in values]
        if any(map(via_tor, rows)):
            return []
        return list(dict.fromkeys(rows))
    except (OSError, ValueError, RecursionError, AttributeError):
        return []


def separate(a, b):
    def network(uri):
        ip = ipaddress.ip_address(urlsplit(uri).hostname)
        return ipaddress.ip_network((ip, 24 if ip.version == 4 else 48), strict=False)
    return a.rsplit("=", 1)[1] != b.rsplit("=", 1)[1] and network(a) != network(b)


async def socket_metrics(worker, uri):
    """Linux SRTT for the pinned worker socket only. No extra network probes."""
    if not worker.process or worker.process.returncode is not None:
        return None
    address = urlsplit(uri)
    process = None
    try:
        process = await asyncio.create_subprocess_exec(
            "/usr/bin/ss", "-Hntip", "dst", address.hostname, "dport", "=", str(address.port),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        result, _ = await asyncio.wait_for(process.communicate(), .5)
        for block in re.split(rb"\n(?=\S)", result):
            if ("pid=%d," % worker.process.pid).encode() in block:
                found = re.search(rb"\brtt:(\d+(?:\.\d+)?)/", block)
                if found:
                    # Only use kernel delivery samples which were not paced
                    # by the application. Never treat a link estimate as HD.
                    rate = re.search(rb"\bdelivery_rate (\d+(?:\.\d+)?)([KMGT]?)bps", block)
                    kbps = None
                    if rate and b"app_limited" not in block:
                        kbps = float(rate[1])*1000**(b" KMGT".index(rate[2] or b" ")-1)
                    return max(.1, float(found[1])), kbps
    except (OSError, ValueError, asyncio.TimeoutError):
        pass
    finally:
        if process and process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()
    return None


class DirectPath:
    def __init__(self, uri):
        self.uri, self.worker = uri, Transport()
        self.started = time.monotonic()
        self.online = self.attached = self.bootstrap = False
        self.cancel_link = False
        self.failures = self.local_misses = 0
        self.rtt = self.rate = self.handshake = self.previous = None
        self.next_rtt = self.rate_at = 0

    def observe(self, row, now):
        data = sum(int(row.get(field, 0)) for field in ("bytes_recvd", "bytes_sent"))
        if self.previous:
            elapsed, size = now-self.previous[0], data-self.previous[1]
            # Idle keep-alives tell us nothing about available throughput.
            if size >= 16384 and elapsed > .05:
                rate = 8*size/elapsed/1000
                self.rate = rate if self.rate is None else .7*self.rate+.3*rate
                self.rate_at = now
        if now-self.rate_at > 45:
            self.rate = None
        self.previous = (now, data)

    def cost(self):
        # Milliseconds for a representative video burst, with a neutral
        # prior when the route has never carried application data.
        latency = self.rtt if self.rtt is not None else min(600, self.handshake or 300)
        return latency + 256000/max(64, self.rate or 2000)

    async def sample(self):
        try:
            rows = await self.worker.peers()
        except asyncio.TimeoutError:
            rows = []
        row = self.worker.match(rows, self.uri)
        now = time.monotonic()
        self.online = row is not None
        self.attached = self.online and await self.worker.linked(rows)
        self.local_misses = 0 if self.attached else self.local_misses+1
        if not self.online:
            self.failures += 1
            self.previous = None
            return
        self.failures = 0
        if self.handshake is None:
            self.handshake = (now-self.started)*1000
        self.observe(row, now)
        if now >= self.next_rtt:
            self.next_rtt = now+12
            metrics = await socket_metrics(self.worker, self.uri)
            if metrics:
                sample, rate = metrics
                if rate and self.rate is None:
                    self.rate, self.rate_at = rate, now
                self.rtt = sample if self.rtt is None else .65*self.rtt+.35*sample

    async def attach(self):
        if self.bootstrap:
            # One invitation pin: both ends already belong to this worker.
            return self.attached
        if self.online and self.worker.link_credential and not self.worker.linker:
            # При отказе основного входа оставляем уже проверенный внешний
            # сеанс в работе. Подключение двух локальных концов не требует WAN.
            try:
                if await self.worker.local_link():
                    for _ in range(18):
                        await asyncio.sleep(.035)
                        if self.cancel_link:
                            return False
                        rows = await self.worker.peers()
                        if (self.worker.match(rows,self.uri) and await self.worker.linked(rows)
                                and not self.cancel_link):
                            self.attached = True
                            self.local_misses = self.failures = 0
                            return True
            except (OSError,asyncio.TimeoutError):
                pass
            if self.worker.linker:
                await self.worker.linker.close()
                self.worker.linker = None
        if self.cancel_link:
            return False
        # Ubuntu Yggdrasil 0.4 has a read-only admin socket. Keep the
        # authenticated standby and the old primary until both pins of a
        # new linked worker are confirmed. Never change system peers.
        linked = Transport()
        try:
            await linked.update([self.uri], managed=True)
            # A second TCP+TLS handshake may take longer than the original
            # standby probe. Bound the wait and interrupt it on policy change.
            deadline = time.monotonic()+10
            while time.monotonic() < deadline:
                await asyncio.sleep(.1)
                if self.cancel_link:
                    return False
                rows = await linked.peers()
                if not self.cancel_link and linked.match(rows, self.uri) and linked.match(rows, linked.local):
                    self.worker, linked = linked, self.worker
                    self.previous = None
                    self.attached = self.online = True
                    self.local_misses = 0
                    self.next_rtt = 0
                    return True
            return False
        finally:
            await linked.close()


class FastPool:
    """Only the chosen ephemeral worker has a link to this device's Yggdrasil."""
    def __init__(self, entries):
        self.entries = tuple(entries)
        self.paths, self.cooldown = {}, {}
        self.guard = asyncio.Lock()
        self.active = self.job = None
        self.generation = self.switched = self.wins = 0
        self.busy = False
        self.returned_at = 0.
        self.challenger = None

    def report(self):
        active = self.active
        online = [p for p in self.paths.values() if p.online]
        ready = bool(active and active.attached)
        spare = ready and any(p is not active and separate(active.uri, p.uri) for p in online)
        return dict(total=len(self.entries), online=len(online), ready=ready, backup=spare,
                    shared=ready and not spare and len(online)>1,
                    rtt=max(1, round(active.rtt)) if ready and active.rtt else None,
                    kbps=round(active.rate) if ready and active.rate else None)

    async def drop(self, path, failed=True):
        if path is self.active:
            self.active = None
            self.generation += 1
        # При единственном закреплённом входе нет другой точки для
        # перебора. Сохраняем ограничение частоты повторных запусков.
        retry = 4 if path.bootstrap and len(self.entries)==1 else 12
        self.cooldown[path.uri] = time.monotonic() + (retry if failed else 2)
        await path.worker.close()
        self.paths.pop(path.uri, None)

    async def step(self):
        now = time.monotonic()
        first = next(iter(self.paths), self.entries[0])
        candidates = sorted(self.entries, key=lambda uri:0 if uri == first else 1 if separate(first, uri) else 2)
        for uri in candidates:
            if len(self.paths) >= 2:
                break
            if uri in self.paths or now < self.cooldown.get(uri, 0):
                continue
            if self.paths and next(iter(self.paths)).split('?key=')[1] == uri.split('?key=')[1]:
                continue
            path = self.paths[uri] = DirectPath(uri)
            try:
                # With no alternative there is no selection race. Start the
                # only pinned path linked, but report it only after BOTH
                # local and remote identities have been seen together.
                path.bootstrap = len(self.entries) == 1
                if path.bootstrap:
                    await path.worker.update([uri], managed=True)
                else:
                    await path.worker.update([uri], detached=True)
            except (OSError, ValueError):
                await self.drop(path)
        # One unavailable local admin socket cannot block sampling the other.
        await asyncio.gather(*(p.sample() for p in self.paths.values()))
        candidates = sorted((p for p in self.paths.values() if p.online and p is not self.active
                             and (not p.bootstrap or p.attached)),
                            key=lambda p:p.cost())
        old = self.active
        if candidates:
            best = candidates[0]
            better = bool(old and old.attached and not self.busy and now-self.switched > 30
                          and best.rtt and old.rtt and best.cost() < .65*old.cost())
            self.wins = (self.wins+1 if self.challenger is best else 1) if better else 0
            self.challenger = best
            if not old or old.failures >= 2 or old.local_misses >= 2 or self.wins >= 4:
                # A switch for a small improvement must not interrupt
                # media which started while the new worker was starting.
                if await best.attach():
                    if better and self.busy:
                        await self.drop(best, failed=False)
                        return
                    self.active, self.switched, self.wins = best, now, 0
                    self.generation += 1
                    if old:
                        if not old.attached and self.busy:
                            self.returned_at = time.monotonic()
                        await self.drop(old, failed=not old.online)
                else:
                    await self.drop(best)
        else:
            self.wins = 0
        for path in list(self.paths.values()):
            if path.bootstrap and path is not self.active and not path.attached:
                # Первая привязка требует установления сразу двух соединений.
                # Не обрываем медленное TLS-согласование каждые 12 секунд.
                if now-path.started > 30:
                    await self.drop(path)
            elif path is self.active and path.online and not path.attached and path.local_misses >= 2:
                if not await path.attach():
                    await self.drop(path)
            elif not path.online and path.failures>=3:
                # Новый резерв может ещё согласовывать ключи, когда основной
                # уже работает. Пауза не относится к обнаружению его отказа.
                limit=30 if path.handshake is None and path is not self.active else 8
                if now-path.started>limit:
                    await self.drop(path)

    async def replace(self, entries):
        for uri, path in self.paths.items():
            if uri not in entries:
                path.cancel_link = True
        async with self.guard:
            self.entries = tuple(entries)
            self.challenger, self.wins = None, 0
            for uri, path in list(self.paths.items()):
                if uri not in self.entries or (path.bootstrap and path is not self.active and len(entries)>1):
                    await self.drop(path, failed=False)
                else:
                    path.cancel_link = False
            self.cooldown = {u:t for u,t in self.cooldown.items() if u in self.entries}

    async def run(self):
        while True:
            try:
                async with self.guard:
                    await self.step()
            except (OSError, ValueError, asyncio.TimeoutError):
                await asyncio.sleep(1)
            await asyncio.sleep(.2 if self.busy and self.paths else 1 if self.active else .25 if self.paths else 2)

    async def close(self):
        if self.job:
            self.job.cancel()
            await asyncio.gather(self.job, return_exceptions=True)
        await asyncio.gather(*(p.worker.close() for p in self.paths.values()))
        self.paths.clear()
        self.active = None


class CallRoutes:
    """Резерв одного принятого звонка. Профиль владеет обоими маршрутами."""

    def __init__(self):
        self.fast = None
        self.current = Transport()
        self.reserve = None
        self.warm_after = 0
        self.verify_after = 0
        self.last_entry = None
        self.engaged = False
        self.waiting_since = None
        self.restoring_saved = False
        self.rearming_primary = False
        self.pinned_received = 0

    async def remember(self, entry):
        path=self.current.onion
        if path and via_tor(entry) and entry in self.current.entries and not path.cold_path:
            return await path.remember(urlsplit(entry).hostname.encode("ascii"))

    async def restore_saved(self):
        if self.fast:
            return bool(await self.connected())
        if not self.current.onion or not self.current.process:
            return False
        self.restoring_saved = True
        connected = bool(await self.current.connected())
        await self.current.recover_call(not connected, paced=True)
        return connected

    async def release_reserve(self):
        reserve, self.reserve = self.reserve, None
        self.engaged = False
        self.pinned_received = 0
        if reserve:
            await reserve.close()

    async def update(self, entries):
        # Up to four local and four learned candidates, still at most two external peers.
        direct = bool(entries and not via_tor(entries[0]))
        if len(entries) > (2*LIMIT if direct else LIMIT) or len(set(map(via_tor, entries))) > 1:
            raise ValueError("Разные способы входа нельзя объединять.")
        if self.fast and direct and not self.fast.job.done():
            if self.fast.entries != tuple(entries):
                operator = installed_peers()
                pins = list(dict.fromkeys(uri if uri in operator else peer(uri) for uri in entries))
                await self.fast.replace(pins)
            return
        if self.fast:
            await self.fast.close()
            self.fast = None
        if entries and not via_tor(entries[0]):
            if not self.fast:
                operator = installed_peers()
                pins = list(dict.fromkeys(uri if uri in operator else peer(uri) for uri in entries))
                await self.release_reserve()
                await self.current.close()
                self.fast = FastPool(pins)
                self.fast.job = asyncio.create_task(self.fast.run())
            return
        if entries != self.current.entries:
            await self.release_reserve()
            self.warm_after = 0
            self.last_entry = None
        await self.current.update(entries)

    async def connected(self):
        if self.fast:
            path = self.fast.active
            return [path.uri] if path and path.attached else []
        return await self.current.connected()

    def last_guard_return(self):
        paths=[route.onion for route in (self.current,self.reserve) if route and route.onion]
        return max((proxy.guard_tcp_returned_at for path in paths for proxy in (path,path.cold_path) if proxy),default=0)

    def last_incoming(self):
        return max((stamp for path in (self.current, self.reserve) if path and path.onion
                    for stamp in path.onion.last_receive.values()), default=0)

    async def recover_call(self, waiting, connected=False):
        now = time.monotonic()
        if waiting or connected:
            self.restoring_saved = False
        if not waiting:
            self.waiting_since = None
        elif self.waiting_since is None:
            self.waiting_since = now
        if not (waiting or connected) or not self.current.onion:
            await self.release_reserve()
            if not self.restoring_saved:
                await self.current.discard_call_probe()
            if self.current.onion:
                self.current.onion.clear_standby()
            self.warm_after = 0
            self.last_entry = None
            return
        if self.current.onion.cold_path:
            self.current.onion.cold_path.interruption(waiting)
        if not self.engaged:
            await self.current.recover_call(waiting)
        if self.reserve is None:
            if now >= self.warm_after:
                self.warm_after = now + 3
                active = await self.current.connected()
                if active:
                    self.last_entry = active[0]
                if self.last_entry in self.current.entries:
                    self.reserve = Transport()
                    try:
                        await self.reserve.update(self.current.entries, warm_entry=self.last_entry)
                    except (OSError, ValueError):
                        await self.release_reserve()
            return
        spare = self.reserve
        if not self.engaged:
            task = spare.priming
            if not task.done():
                return
            if task.cancelled() or task.exception() is not None or task.result()[0].at_eof():
                await self.release_reserve()
                self.warm_after = now + 5
                return
            # Finish the pinned Yggdrasil handshake while the accepted call is
            # healthy, so two independent paths can carry the room after a cut.
            try:
                await spare.update(self.current.entries)
            except (OSError, ValueError):
                await self.release_reserve()
                self.warm_after = now + 5
                return
            self.engaged = True
            self.verify_after = 0
            return
        if now < self.verify_after:
            return
        self.verify_after = now + .5
        primary, matched = await asyncio.gather(self.current.connected(), spare.connected())
        # Сам TCP до guard ещё не означает, что Yggdrasil принял ключ пира.
        self.pinned_received = max((path.onion.received_on(urlsplit(uri).hostname.encode("ascii"))
                                    for path, entries in ((self.current,primary),(spare,matched))
                                    for uri in entries if waiting and path.onion and via_tor(uri)), default=0)
        if matched:
            self.last_entry = matched[0]
        if primary and connected and spare.onion and spare.onion.lost_lease():
            await self.release_reserve()
            self.warm_after = now + 3
            return
        if spare.onion:
            # A pinned worker can already be receiving traffic while the media
            # session is negotiating. Leave that recovered Tor connection alone.
            name=urlsplit(self.last_entry).hostname if matched else None
            host=name.encode("ascii") if name else None
            received=spare.onion.received_on(host) if host and waiting else 0
            live=host and self.waiting_since is not None and received>0 and received>=self.waiting_since and now-received<4
            spare.onion.interruption(waiting and not live)
            spare.onion.standby_wake = spare.onion.guard_reachable if waiting and spare.onion.lease_writer is not None else None
            self.current.onion.standby_wake = (spare.onion.guard_reachable
                                              if waiting and spare.onion.lease_writer is not None else None)
            if waiting and host and self.waiting_since is not None:
                cutoff=min(self.waiting_since,now-8)
                for entry in primary:
                    # Разные onion-адреса могут вести к одному закреплённому ключу.
                    if entry.rsplit("?key=",1)[-1]!=self.last_entry.rsplit("?key=",1)[-1]:
                        continue
                    other=urlsplit(entry).hostname.encode("ascii")
                    if live:
                        self.current.onion.retire_stale(other,cutoff)
                    else:
                        stamp=self.current.onion.received_on(other)
                        if stamp>0 and stamp>=self.waiting_since and now-stamp<4:
                            spare.onion.retire_stale(host,cutoff)
        if connected and matched and not primary and spare.onion.lease_writer is None:
            # Звук уже вернулся через резерв. Сохраняем его, а прежний
            # основной пир ремонтируем на месте, пока разговор продолжается.
            self.current, self.reserve = spare, self.current
            self.current.onion.clear_standby()
            spare, primary, matched = self.reserve, matched, []
        # Если закреплённый пир исчез на обоих путях, используем обе уже
        # разрешённые цепочки. У живого основного пира сохраняем его соединение.
        if matched and not primary and (connected or waiting):
            # The independent worker remains scoped to the room. Re-arm the
            # original route while audio is flowing through the other worker.
            if not self.rearming_primary:
                self.current.call_retry_at = 0
            self.rearming_primary = True
            await self.current.recover_call(True, paced=True, rearming=connected)
        elif waiting and not primary and not matched:
            await self.current.recover_call(True, paced=True)
        else:
            await self.current.recover_call(waiting and not primary)
        if spare.process is None or isinstance(spare.process.returncode, int):
            await self.release_reserve()
            self.warm_after = 0
            return
        if connected and not waiting and matched:
            spare.onion.warm_standby(urlsplit(matched[0]).hostname.encode("ascii"))
        if primary:
            self.rearming_primary = False
            if connected:
                self.current.onion.warm_standby(urlsplit(primary[0]).hostname.encode("ascii"))
        await spare.recover_call(waiting or not matched, paced=True, rearming=connected and not matched)

    async def close(self):
        if self.fast:
            await self.fast.close()
            self.fast = None
        await self.release_reserve()
        await self.current.close()


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "worker":
    # Завершить пир вместе с процессом профиля, в том числе после аварии клиента.
    import signal
    if ctypes.CDLL(None).prctl(1, signal.SIGTERM, 0, 0, 0) or os.getppid() != int(sys.argv[2]):
        raise SystemExit(1)
    os.execv("/usr/sbin/yggdrasil", ["yggdrasil", "-useconf", "-loglevel", "error"])
