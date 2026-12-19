"""Личный канал оценок. Ключи и команды передаются только по каналам родителя."""
import asyncio
import base64
import hashlib
from cryptography.exceptions import InvalidSignature
from contextlib import ExitStack, asynccontextmanager
from datetime import datetime, timedelta, timezone
import json
import os
import re
from pathlib import Path
import ssl
import stat
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from replica_car import select_car, selection, slice_limit, DirectDemand, SendPressure, part_name, pair_size, unpack_pair, restore, GROUPS, verify, encode_pair, HEADER
from cryptography import x509
from cryptography.hazmat.primitives import serialization as ser
from cryptography.hazmat.primitives.asymmetric import ed25519, x25519
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from anonymous_personal_onion import PersonalOnion, _offline_key
from anonymous_reputation_transport import PROTOCOL, SERIES, DUPLEX, DeliveryChannel, RouteSignal, RouteUnavailable, send_one, serve_onion_listener, recipient_socket, _token, _pin, _read, _write
from anonymous_tor_credentials import TorClientAuthLeases
from anonymous_tor_session import PrivateTorSession
import anonymous_tor_session as platform_tor
from bridge_tor import command
from site_onion import onion_address, site_cid, MAX_CAR
from anonymous_reputation_transport import ATTACHMENTS, RECEIPTS, SHOWCASE, REPLICAS, DISTRIBUTION, STANDBY, STRIPES, HEALING, BALANCE, NEIGHBORS, FOLLOW, PROGRESSIVE, STREAMS
from mailbox_bridge import BridgeLease, direct_allowed


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def raw(value):
    data = base64.urlsafe_b64decode(value + '=' * (-len(value) % 4))
    if b64(data) != value:
        raise ValueError()
    return data


def auth_key(value):
    return base64.b32encode(raw(value)).rstrip(b'=')


def emit(**event):
    sys.stdout.write(json.dumps(event, separators=(',', ':'), ensure_ascii=True) + '\n')
    sys.stdout.flush()


async def started(stack, mode, current, bridge=None):
    def policy(m):
        if m == 'offline':
            return True
        if bridge is not None:
            return m == 'bridge' and bridge.current()
        return m == 'direct' and direct_allowed()
    tor = PrivateTorSession(mode=mode, current=current, policy_current=policy, bridge=bridge)
    stack.callback(tor.terminate)
    until = time.monotonic() + 25
    while current() and time.monotonic() < until:
        if tor.ready():
            return tor
        await asyncio.sleep(.15)
    if not current():
        return None
    raise RuntimeError()


async def start_network(stack, online, bridge):
    if bridge is None:
        return await started(stack, 'direct', online), None
    stalled = getattr(bridge, 'bootstrap_stalled', None)
    deadline = None
    for attempt in range(2):
        if not online():
            return None, None
        # До повторного запуска закрываем всю предыдущую группу Tor.
        # Разрешение, список мостов и общий срок ожидания остаются прежними.
        with ExitStack() as session:
            tor = await started(session, 'bridge', online, bridge)
            if tor is None:
                return None, None
            if deadline is None:
                began = time.monotonic()
                deadline = began+150
            while online() and tor.ready() and time.monotonic()<deadline:
                with tor.controller() as (_, control_stream):
                    transport = bridge.confirmed(control_stream)
                if transport and online() and tor.ready():
                    stack.enter_context(session.pop_all())
                    return tor, transport
                if stalled and stalled():
                    if not attempt and deadline-time.monotonic() >= 60:
                        break
                    # Оба запуска перестали продвигаться. Освобождаем разрешение
                    # для нового выбора моста. Родитель сохраняет паузу повтора.
                    # Даже при ранних предупреждениях Tor даём паре попыток 90 с.
                    if attempt and time.monotonic()-began >= 90:
                        return None, None
                await asyncio.sleep(.5)
            else:
                return None, None
    return None, None


async def circuit(tor, current):
    # Наличие SOCKS-сокета ещё не означает, что Tor построил цепочку.
    # До этого не занимать обе очереди 60-секундным ожиданием SOCKS.
    deadline = time.monotonic() + 120
    while current() and time.monotonic() < deadline:
        try:
            with tor.controller() as (_, stream):
                reply = command(stream, b'GETINFO status/circuit-established')
                established = b'status/circuit-established=1' in reply.splitlines()
            if established:
                writer = getattr(tor, 'take_directory_writer', lambda: None)()
                if writer:
                    await asyncio.to_thread(writer)
                return current()
        except (ValueError, RuntimeError, OSError):
            pass
        await asyncio.sleep(.5)
    return False


async def generate():
    priv = x25519.X25519PrivateKey.generate()
    pub = b64(priv.public_key().public_bytes(ser.Encoding.Raw, ser.PublicFormat.Raw))
    with ExitStack() as stack:
        tor = await started(stack, 'offline', lambda: True)
        host, key = _offline_key(tor.controller, auth_key(pub))
    tls = ed25519.Ed25519PrivateKey.generate()
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'AltNet')])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(tls.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=5))
            .not_valid_after(now+timedelta(days=29)).add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH, ExtendedKeyUsageOID.CLIENT_AUTH]), False)
            .sign(tls, None))
    emit(host=host, key=key.decode('ascii'), cert=b64(cert.public_bytes(ser.Encoding.DER)),
         tls=b64(tls.private_bytes(ser.Encoding.Raw, ser.PrivateFormat.Raw, ser.NoEncryption())),
         auth=dict(privateKey=b64(priv.private_bytes(ser.Encoding.Raw, ser.PrivateFormat.Raw, ser.NoEncryption())), publicKey=pub))


def contexts(local, peer, *, ratings=False):
    # Для SSLContext.load_cert_chain требуется имя файла. В файловую систему
    # профиля ключ не записывается, оба дескриптора живут только до загрузки.
    tls = ed25519.Ed25519PrivateKey.from_private_bytes(raw(local['tls']))
    key = tls.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption())
    cert = ssl.DER_cert_to_PEM_cert(raw(local['cert'])).encode('ascii')
    with ExitStack() as stack:
        paths = []
        windows = getattr(platform_tor,'windows_mail',None)
        for content in (() if windows else (cert, key)):
            fd = os.memfd_create('altnet-tls', os.MFD_CLOEXEC)
            stack.callback(os.close, fd)
            if os.write(fd, content) != len(content):
                raise OSError()
            paths.append('/proc/self/fd/'+str(fd))
        result = []
        for protocol in (ssl.PROTOCOL_TLS_SERVER, ssl.PROTOCOL_TLS_CLIENT):
            ctx = ssl.SSLContext(protocol)
            ctx.check_hostname = False
            ctx.minimum_version = ctx.maximum_version = ssl.TLSVersion.TLSv1_3
            ctx.verify_mode = ssl.CERT_REQUIRED
            ctx.verify_flags |= getattr(ssl, 'VERIFY_X509_PARTIAL_CHAIN', 0)
            if windows:
                windows.load_chain(ctx,cert,key)
            else:
                ctx.load_cert_chain(*paths)
            ctx.load_verify_locations(cadata=ssl.DER_cert_to_PEM_cert(peer))
            ctx.set_alpn_protocols([DUPLEX,SERIES,PROTOCOL] if ratings else [PROTOCOL])
            result.append(ctx)
        return result


def meeting_certificate(seed, role):
    # Это фиксированный TLS pin внутри пары. Период согласия проверяется
    # отдельно. Удостоверение устройства даёт только подписанный конверт v2.
    key = ed25519.Ed25519PrivateKey.from_private_bytes(raw(seed))
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'AltNet introduction '+role)])
    usage = ExtendedKeyUsageOID.SERVER_AUTH if role == 'server' else ExtendedKeyUsageOID.CLIENT_AUTH
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1 if role == 'server' else 2)
            .not_valid_before(datetime(2025, 1, 1, tzinfo=timezone.utc))
            .not_valid_after(datetime(2055, 1, 1, tzinfo=timezone.utc))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
            .add_extension(x509.ExtendedKeyUsage([usage]), False).sign(key, None))
    return cert.public_bytes(ser.Encoding.DER)


def meeting_context(meet):
    own, other = ('server', 'client') if meet['listen'] else ('client', 'server')
    local = dict(tls=meet[own], cert=b64(meeting_certificate(meet[own], own)))
    peer = meeting_certificate(meet[other], other)
    return contexts(local, peer)[0 if meet['listen'] else 1], peer


def intro_hash(code):
    if not isinstance(code, str) or len(code) > 60000 or not code.startswith('alt-anon-mailbox-intro-v2.'):
        raise ValueError()
    return hashlib.sha256(code.encode('ascii')).hexdigest()


async def exchange_intro(reader, writer, route, peer, current, confirm, finish):
    """Только конверты. Обработчик доставки оценок здесь недоступен."""
    meet = route['meet']
    complete = False
    try:
        _pin(writer, peer)
        if not current():
            return
        own = intro_hash(meet['offer'])
        if not meet['listen']:
            await _write(writer, {'intro': meet['offer']})
        frame = await _read(reader)
        if not current() or not isinstance(frame, dict) or set(frame) != {'intro'}:
            return
        ident = intro_hash(frame['intro'])
        saved = await confirm(route['index'], 'intro', ident, current, token=frame['intro'])
        if not saved or not current():
            return
        if meet['listen']:
            await _write(writer, {'intro': meet['offer']})
            if await _read(reader) == {'received': own} and current():
                receipt = await confirm(route['index'], 'introAck', own, current)
                complete = receipt == 'linked'
        else:
            complete = saved == 'linked'
            await _write(writer, {'received': ident})
    finally:
        writer.close()
        try:
            await asyncio.wait_for(writer.wait_closed(), 2)
        finally:
            if complete:
                finish()


DEVICE_LIMIT = 4 * 1024 * 1024
STARTUP_LIFETIME = 120
STARTUP_DELAY = 26
STARTUP_RETRY = 30


def meeting_endpoint(controller, keys):
    client = x25519.X25519PrivateKey.from_private_bytes(raw(keys['auth']))
    pub = auth_key(b64(client.public_key().public_bytes(ser.Encoding.Raw, ser.PublicFormat.Raw)))
    host, key = _offline_key(controller, pub, keys['key'].encode('ascii'))
    return host, key, pub


class DeviceOpening:
    """Один сеанс пары для двух точек входа. Основная работает независимо от окна."""
    def __init__(self):
        self.deadline = time.monotonic() + STARTUP_LIFETIME
        self.busy = False
        self.using_extra = False
        self.idle = asyncio.Event()
        self.idle.set()
        self.finished = False
        self.extra = ExitStack()

    def available(self):
        return not self.finished and time.monotonic() < self.deadline

    def close(self):
        self.finished = True
        self.extra.close()

    async def receive(self, reader, writer, route, peer, current, confirm, restart, startup):
        if self.busy or not current() or (startup and not self.available()):
            writer.close()
            return
        # Логический клиент посылает первый кадр при любом направлении TLS.
        # Он выбирает один поток сразу. Другая сторона закрепляет его только
        # по первому корректному кадру, чтобы не выбрать разные соединения.
        claimed = False
        def claim():
            nonlocal claimed
            if self.busy or not current() or (startup and not self.available()):
                return False
            claimed = self.busy = True
            self.using_extra = startup
            self.idle.clear()
            return True
        if not route['meet']['listen'] and not claim():
            writer.close()
            return
        async def verified(*args, **kwargs):
            if not claimed and not claim():
                return False
            if not startup and not self.finished:
                self.close()
            return await confirm(*args, **kwargs, startup=startup)
        try:
            await device_exchange(reader, writer, route, peer, current, verified, restart)
        finally:
            if claimed:
                self.busy = self.using_extra = False
                self.idle.set()
                if startup:
                    self.close()


class StartupAttempt:
    """Два шанса обратного подключения независимо от задержки основного."""
    def __init__(self, begin, deadline):
        self.next_try = max(begin + STARTUP_DELAY, time.monotonic() + 5)
        self.deadline = deadline
        self.attempts = 0

    def delay(self):
        now = time.monotonic()
        if self.attempts >= 2 or max(now, self.next_try) >= self.deadline:
            return None
        return max(0, self.next_try - now)

    async def wait(self):
        delay = self.delay()
        if delay is None:
            return False
        await asyncio.sleep(delay)
        if self.delay() is None:
            return False
        self.attempts += 1
        self.next_try = time.monotonic() + STARTUP_RETRY
        return True


async def device_exchange(reader, writer, route, peer, current, confirm, restart):
    """Парный двусторонний канал. Квитанцию выдаём только после фиксации у владельца."""
    async def write_frame(packet, receipt):
        body = packet.encode('ascii') if packet else b''
        if len(body) > DEVICE_LIMIT or not current():
            raise ValueError()
        await _write(writer, {'deviceSync': 1, 'bytes': len(body), 'received': receipt})
        if body:
            writer.write(body)
            await asyncio.wait_for(writer.drain(), 45)
        return hashlib.sha256(body).hexdigest() if body else None

    try:
        _pin(writer, peer)
        client = not route['meet']['listen']
        expected = None
        if client:
            await write_frame(None, None)
        while current():
            frame = await _read(reader)
            if (not isinstance(frame, dict) or set(frame) != {'deviceSync', 'bytes', 'received'}
                    or type(frame['deviceSync']) is not int or frame['deviceSync'] != 1
                    or frame['received'] != expected
                    or type(frame['bytes']) is not int or not 0 <= frame['bytes'] <= DEVICE_LIMIT):
                raise ValueError()
            body = await asyncio.wait_for(reader.readexactly(frame['bytes']), 60)
            if body and not body.startswith(b'alt-device-sync-v2.'):
                raise ValueError()
            if not current():
                return
            result = await confirm(route['index'], 'device', None, current,
                                   token=body.decode('ascii') if body else None, receipt=expected)
            if not result or not current():
                return
            if client and not body and not result['packet']:
                await asyncio.sleep(6)
            expected = await write_frame(result['packet'], hashlib.sha256(body).hexdigest() if body else None)
            if result.get('restart'):
                restart()
                return
    finally:
        writer.close()


async def descriptor_received(sock, address, current):
    """Читаем только события HS_DESC через отдельный локальный сокет Tor."""
    loop = asyncio.get_running_loop()
    buf = bytearray()
    while current():
        chunk = await loop.sock_recv(sock, 4096)
        if not chunk:
            return False
        buf.extend(chunk)
        while b'\r\n' in buf:
            end = buf.index(b'\r\n')
            if end > 2048:
                return False
            fields = buf[:end].split()
            del buf[:end+2]
            if (len(fields) >= 6 and fields[:3] == [b'650', b'HS_DESC', b'RECEIVED']
                    and fields[3] == address and current()):
                return True
        if len(buf) > 2048:
            return False
        await asyncio.sleep(0)
    return False


class RecipientLookup:
    """Запрашивает описание только у собственного Tor, с паузой для каждого адресата."""
    STALL_SECONDS = 10
    EVENT_SECONDS = 8
    EARLY_RETRY_SECONDS = 45
    def __init__(self):
        self.failures = 0
        self.allowed_at = 0
        self.started = False

    def retry(self, tor, host, current, stage):
        if stage != 'route':
            self.failures = 0
            return
        self.failures += 1
        if self.failures >= 2:
            self.refresh(tor, host, current)

    async def stalled(self, tor, host, current, signal):
        # Если пауза истекает внутри очередной попытки, разрешаем обновление
        # в этот момент. Не откладываем его до следующего таймаута SOCKS.
        await asyncio.sleep(max(self.STALL_SECONDS, self.allowed_at-time.monotonic()))
        if not current() or time.monotonic() < self.allowed_at:
            return
        with ExitStack() as stack:
            # Не смешиваем асинхронные события с ответами HSFETCH, созданием
            # служб и контролем их закрытия. Содержимое описаний не запрашиваем.
            try:
                sock, events = stack.enter_context(tor.controller())
                if sock is not None:
                    command(events, b'SETEVENTS HS_DESC')
                    sock.setblocking(False)
            except (ValueError, RuntimeError, OSError):
                sock = None
            if not self.refresh(tor, host, current):
                return
            signal.refreshed = True
            deadline = time.monotonic()+self.EVENT_SECONDS
            if sock is not None and current():
                address = onion_address(host)[:-6].encode('ascii')
                try:
                    signal.received = await asyncio.wait_for(
                        descriptor_received(sock, address, current), self.EVENT_SECONDS)
                except (OSError, RuntimeError, ValueError, asyncio.TimeoutError):
                    pass
        if not signal.received:
            await asyncio.sleep(max(0, deadline-time.monotonic()))
        if current():
            signal.ready.set()

    @asynccontextmanager
    async def pending(self, tor, host, current, slots=None, *, repeat=False):
        signal = RouteSignal(slots, current, repeat=repeat and not self.started)
        async def watch():
            await self.stalled(tor, host, current, signal)
            # Не пропускаем уже разрешённое второе обновление, если оба
            # запроса SOCKS ещё ждут. Пауза общая для всего маршрута.
            if signal.followup and signal.refreshed and current():
                await self.stalled(tor, host, current, signal.followup)
        timer = asyncio.create_task(watch())
        try:
            yield signal
        finally:
            timer.cancel()
            await asyncio.gather(timer, return_exceptions=True)

    def refresh(self, tor, host, current):
        if time.monotonic() < self.allowed_at or not current():
            return
        address = onion_address(host)[:-6].encode('ascii')
        # Первая проверка может опередить публикацию адреса после входа.
        # Только один ранний повтор на маршрут, затем обычные три минуты.
        self.allowed_at = time.monotonic() + (180 if self.started else self.EARLY_RETRY_SECONDS)
        self.started = True
        try:
            with tor.controller() as (_, stream):
                if current():
                    command(stream, b'HSFETCH ' + address)
                    return True
        except (ValueError, RuntimeError, OSError):
            pass


class DeliveryTiming:
    """Локальные суммы по заданию до получения квитанции, без адресов и времени входа."""
    def __init__(self):
        self.stage = None
        self.seconds = dict(route=0., secure=0., receipt=0.)
        self.counts = dict(attempts=0, refreshes=0, spares=0, renewals=0, renewalWins=0)

    def progress(self, stage):
        now = time.monotonic()
        if self.stage in self.seconds:
            self.seconds[self.stage] += now - self.changed
        self.changed, self.stage = now, stage

    def finish(self, signal):
        self.progress(None)
        self.counts['attempts'] += 1
        for item in (signal, signal.followup):
            if item:
                self.counts['refreshes'] += int(item.refreshed)
                self.counts['spares'] += int(item.used)
        if signal.followup:
            self.counts['renewals'] += int(signal.followup.used)
            self.counts['renewalWins'] += int(signal.followup.won)

    def snapshot(self):
        return dict(self.counts, **{name+'Ms':round(value*1000) for name,value in self.seconds.items()})


def enqueue_rating(command, lanes):
    """Родитель может добавить один проверенный документ, но не изменить адрес или ключи."""
    if set(command) != {'enqueue', 'index'} or type(command['index']) is not int:
        raise ValueError()
    lane = lanes.get(command['index'])
    job = command['enqueue']
    if (lane is None or not isinstance(job, dict) or set(job) != {'token', 'hash'}
            or not isinstance(job['token'], str) or not job['token'].startswith(('alt://reputation-graph/v2/', 'alt://community/v1/'))
            or _token(job['token']) != job['hash']):
        raise ValueError()
    queue, current = lane
    if not current() or queue.full():
        raise ValueError()
    queue.put_nowait([job])


CARD_LIMIT = 1024 * 1024
SITE_CHUNK = 32768


def active_publication(cid, items):
    # Не раздавать кэш просмотра, предыдущие публикации и файлы быстрого профиля.
    if sys.platform != "linux" or site_cid(cid) not in items:
        raise ValueError()
    root = Path.home() / ".local/share/altnet/published-car"
    active = root / "current"
    if (root.is_symlink() or active.is_symlink() or (root / "paused").exists() or
            active.read_text("ascii").split() not in ([cid, "tor"], [cid, "both"])):
        raise ValueError()
    return root / (cid + ".car")


def publication_offer(local):
    """Предлагать только активный выпуск, который владелец добавил в карточку."""
    if sys.platform != "linux" or not local.get("scope"):
        return None
    import network_store
    plan = network_store.distributable(network_store.tor_state(local["scope"]))
    return plan if plan and plan["cid"] in local["items"] else None


def matches_copy(offer, cid):
    if not offer:
        return False
    tag = hashlib.sha256(("altnet-replica-v1:"+offer["salt"]+":"+cid).encode("ascii")).hexdigest()
    return tag in offer["tags"]


def part_tag(salt,cid,group):
    return hashlib.sha256(f"altnet-stripe-v1:{group}:{salt}:{cid}".encode("ascii")).hexdigest()


def manifest(cid,group,size,digest):
    # Назначение действительно только для этой пары. Не выдаём хранителям
    # постоянный ключ аккаунта или список других контактов издателя.
    part_name(cid,group)
    pair_size(size)
    if group is None or len(digest)!=32:raise ValueError()
    return b"AltNet CAR 4+2 v1\0"+cid.encode("ascii")+bytes([group])+size.to_bytes(4,"big")+digest


def compact_manifest(cid,group,size,digest):
    return b"AltNet compact pair v1\0"+manifest(cid,group,size,digest)


def make_compact(stream,cid,group,size):
    data=stream.read(MAX_CAR+1)
    if len(data)!=size:raise ValueError()
    verify(data,cid)
    return encode_pair(data,cid,group)


def check_manifest(message,peer,cid,size,digest,*,compact=False):
    if (not isinstance(message,dict) or set(message)!={"group","signature"}
            or not isinstance(message["signature"],str) or len(message["signature"])!=86):
        raise ValueError()
    body=(compact_manifest if compact else manifest)(cid,message["group"],size,digest)
    key=x509.load_der_x509_certificate(peer).public_key()
    if not isinstance(key,ed25519.Ed25519PublicKey):raise ValueError()
    try:
        key.verify(raw(message["signature"]),body)
    except InvalidSignature as exc:
        raise ValueError() from exc
    return message["group"]


def repair_status(local):
    if not local.get("scope") or sys.platform not in ("linux","win32"):return None
    store=replica_store()
    state=store.tor_state(local["scope"])
    cfg=store.settings(state)
    if not cfg or cfg.get("repair") is not True or not cfg.get("automatic"):return None
    status=store.tor_status(state)
    if status.get("repair") and status["online"] and status["quota"] and status["automatic"]:
        return status


def check_hint(value):
    if value is None:return
    if (not isinstance(value,dict) or set(value)!={"cid","group","bytes"}
            or value["group"] is None or type(value["bytes"]) is not int
            or not HEADER<value["bytes"]<=pair_size(MAX_CAR) or (value["bytes"]-HEADER)%2):
        raise ValueError()
    part_name(value["cid"],value["group"])


class RepairPool:
    """Наблюдения только за своими парами. После перезапуска отсчитываем паузу заново."""
    GRACE=180
    FRESH=150

    def __init__(self):
        self.items={}
        self.contacts={}

    def observe(self,peer,offer,status):
        if not status:
            self.items.clear()
            self.contacts.clear()
            return
        now=time.monotonic()
        self.contacts[peer]=now
        active={}
        for row in status["items"]:
            if "group" not in row:continue
            cid,group=row["cid"],row["group"]
            rec=self.items.get(cid)
            if not rec or rec["group"]!=group:
                rec=dict(group=group,since=now,seen={},lease=None)
            active[cid]=rec
            # Пустой ответ отзывает последнее объявление, но не ускоряет
            # восстановление после краткого отключения.
            if offer:
                for g in GROUPS:
                    if g!=group and part_tag(offer["salt"],cid,g) in offer["tags"]:
                        rec["seen"][g]=(now,peer)
                        break
        self.items=active

    def suggest(self,peer,status):
        now=time.monotonic()
        if not status or now-self.contacts.get(peer,float("-inf"))>=self.FRESH:return
        for row in status["items"]:
            cid=row["cid"]
            rec=self.items.get(cid)
            if not rec or rec["group"]!=row.get("group"):continue
            local=rec["group"]
            live=[g for g,(ts,_) in rec["seen"].items() if now-ts<self.FRESH]
            # Из двух оставшихся хранителей предлагает замену только младшая пара.
            if len(live)!=1 or local>=live[0]:
                if len(live)==2:rec["lease"]=None
                continue
            missing=3-local-live[0]
            last=rec["seen"].get(missing,(rec["since"],None))[0]
            if now-last<self.GRACE:continue
            if any(owner[0]==peer[0] and now-ts<self.GRACE for ts,owner in rec["seen"].values()):continue
            lease=rec["lease"]
            if lease and lease[0]==missing:
                _,who,until=lease
                if now<until and who!=peer:continue
                if now>=until and who==peer and now<until+self.FRESH:continue
            if not lease or lease[0]!=missing or now>=lease[2]:
                rec["lease"]=(missing,peer,now+self.GRACE)
            return dict(cid=cid,group=missing,bytes=row["bytes"])


def neighbor_policy(local):
    """Отдельные разрешения владельца. Отсутствие настройки всегда означает отказ."""
    if sys.platform not in ("linux","win32") or not local.get("scope"):return {}
    try:
        store=replica_store()
        cfg=store.settings(store.tor_state(local["scope"])) or {}
        keeper=cfg.get("automatic") is True and bool(cfg.get("quota"))
        return dict(assist=keeper and cfg.get("assist") is True,
                    accept=keeper and cfg.get("accept") is True,
                    extend=cfg.get("distribute") is True and not cfg.get("striped") and cfg.get("extend") is True)
    except (OSError,ValueError,TypeError,KeyError):
        return {}


def check_recommendation(value,roles,seed,offer):
    if (not isinstance(value,dict) or set(value)!={"ask","suggest","held"}
            or type(value["ask"]) is not bool):raise ValueError()
    if value["ask"] and (not roles["assist"] or not seed or seed.get("striped")):raise ValueError()
    if value["held"] is not None:site_cid(value["held"])
    item=value["suggest"]
    if item is not None:
        if (not roles["accept"] or not isinstance(item,dict) or set(item)!={"cid","bytes"}
                or type(item["bytes"]) is not int or not 0<item["bytes"]<=MAX_CAR
                or not matches_copy(offer,site_cid(item["cid"]))):raise ValueError()


class Neighbors:
    """Один посредник, один получатель. Все связи исчезают при закрытии сеанса."""
    FRESH=150
    LEASE=180

    def __init__(self):
        self.helping={}
        self.chosen=None
        self.confirmed=None
        self.waiting={}
        self.candidates={}
        self.quick_polls=6

    def choose(self,peer,plan,slots):
        now=time.monotonic()
        cid=plan["cid"]
        self.candidates[peer]=(cid,now+self.FRESH)
        stable=[who for who,(key,_,until,relief) in slots.items() if key==cid and until>now and not relief]
        if len(stable)>=2:
            self.chosen=self.confirmed=None
            return False
        # При двух устройствах одного контакта обращаемся только к назначенному.
        if peer[0] in stable and slots[peer[0]][1]!=peer[1]:return False
        if stable and peer[0] not in stable:return False
        if self.chosen and self.chosen[0]==cid:
            _,other,until=self.chosen
            if now<until:return other==peer
            if other==peer and now<until+self.FRESH and any(
                    candidate!=peer and key==cid and deadline>now and (not stable or candidate[0] in stable)
                    for candidate,(key,deadline) in self.candidates.items()):return False
        self.chosen=(cid,peer,now+self.LEASE)
        self.confirmed=None
        return True

    def observe(self,peer,value,seed,signed,offer,rights,current):
        now=time.monotonic()
        # Ответ об отключении, смена выпуска или обновление старого клиента
        # немедленно снимают предыдущее разрешение этой пары.
        prior=self.helping.pop(peer,None)
        self.waiting.pop(peer,None)
        if not rights.get("assist"):self.helping.clear()
        if rights.get("assist") and value and value["ask"] and seed and seed["cid"] in signed:
            if not prior or prior["item"]!=seed or prior["until"]<=now:
                prior=dict(item=seed,target=None,held=0)
            prior.update(until=now+self.FRESH,current=current)
            self.helping[peer]=prior
        for row in self.helping.values():
            if row["target"]==peer:
                held=offer and not offer.get("relief") and matches_copy(offer,row["item"]["cid"])
                row["held"]=now+self.FRESH if held else 0
                if held:row["lease"]=now+self.LEASE
        if rights.get("accept") and value and value["suggest"]:
            self.waiting[peer]=(value["suggest"],now+self.FRESH)
        if self.chosen and self.chosen[1]==peer:
            cid,_,until=self.chosen
            self.confirmed=None
            if (rights.get("extend") and until>now and value and value["held"]==cid
                    and matches_copy(offer,cid)):
                self.chosen=(cid,peer,now+self.LEASE)
                self.confirmed=cid
        return self.confirmed if self.chosen and self.chosen[1]==peer else None

    def permitted(self,peer,cid,size):
        entry=self.waiting.get(peer)
        return bool(entry and entry[0]==dict(cid=cid,bytes=size) and entry[1]>time.monotonic())

    def ready(self):
        now=time.monotonic()
        for source,row in list(self.helping.items()):
            if row["until"]<=now or not row["current"]():
                del self.helping[source]
                continue
            yield source,row

    def reply(self,peer,roles,plan,tags,rights,slots):
        now=time.monotonic()
        result=dict(ask=False,suggest=None,held=None)
        if roles["assist"] and rights.get("extend") and plan and not plan.get("striped"):
            result["ask"]=self.choose(peer,plan,slots)
        elif self.chosen and self.chosen[1]==peer:
            self.candidates.pop(peer,None)
            self.chosen=self.confirmed=None
        if not rights.get("assist"):
            self.helping.clear()
            return result
        for source,row in self.ready():
            item=row["item"]
            if not matches_copy(tags,item["cid"]):continue
            if source==peer:
                if row["held"]>now:result["held"]=item["cid"]
                continue
            if source[0]==peer[0]:continue
            if not roles["accept"]:
                if row["target"]==peer:row.update(target=None,held=0)
                continue
            if result["suggest"] or row["held"]>now:continue
            if row["target"] is not None:
                if row["lease"]>now and row["target"]!=peer:continue
                if row["lease"]<=now and row["target"]==peer and now<row["lease"]+self.FRESH:continue
            if row["target"]!=peer or row["lease"]<=now:
                row.update(target=peer,lease=now+self.LEASE,held=0)
            result["suggest"]=item
        return result

    def serving(self,peer,cid):
        return any(row["target"]==peer and row["item"]["cid"]==cid and row["lease"]>time.monotonic()
                   for _,row in self.ready())


class Distribution:
    """Два владельца, при спросе три. Ещё одно место только для подстраховки."""
    TTL = 180

    def __init__(self):
        self.slots = {}
        self.parts = {}
        self.pool = RepairPool()
        self.neighbors = Neighbors()
        self.demand = DirectDemand()
        self.outgoing = SendPressure()
        self.spare = None
        self.recheck_budget = 6
        self.first_seen = {}

    def next_poll(self,index,volunteer,offer,hint):
        # У нового добровольца пока нет пар. Сближаем несколько проверок
        # с концом ожидания замены. Бюджет общий для всех его контактов.
        if not (volunteer and offer and not hint and self.recheck_budget):return 60
        now=time.monotonic()
        age=now-self.first_seen.setdefault(index,now)
        if not 75<=age<=240:return 60
        self.recheck_budget-=1
        return 20

    def assign(self,owner,device,cid,offer=None):
        now=time.monotonic()
        self.parts={key:value for key,value in self.parts.items()
                    if value[0]==cid and now<value[2]}
        if offer is not None:
            for group in GROUPS:
                if part_tag(offer["salt"],cid,group) in offer["tags"]:
                    self.parts[owner]=(cid,device,now+self.TTL,group,offer.get("relief") is True)
                    break
            return
        if owner in self.parts:return None
        used={row[3] for row in self.parts.values()}
        stable={row[3] for row in self.parts.values() if not row[4]}
        # Сначала недостающая пара, затем одна страховочная. Уже выданное
        # назначение занимает место до подтверждения либо истечения срока.
        for group in GROUPS:
            if group not in used:
                self.parts[owner]=(cid,device,now+self.TTL,group,False)
                return group
        if len(self.parts)==len(GROUPS):
            for group in GROUPS:
                if group not in stable:
                    self.parts[owner]=(cid,device,now+self.TTL,group,False)
                    return group
        return None

    def standby(self, owner, device, cid):
        # Один запасной получатель на выпуск. Не выдаём ему список остальных.
        now = time.monotonic()
        self.prune(cid, now)
        if len(self.slots) < self.demand.target(cid,now) or owner in self.slots:
            return False
        if self.spare and self.spare[:2] != (owner, device):
            return False
        self.spare = (owner, device, cid, now+self.TTL)
        return True

    def prune(self, cid, now):
        self.slots = {owner: row for owner, row in self.slots.items()
                      if row[0] == cid and now < row[2]}
        if self.spare:
            owner, _, prior, until = self.spare
            if owner in self.slots or prior != cid or now >= until:
                self.spare = None

    def reserve(self, owner, device, cid):
        now = time.monotonic()
        self.prune(cid, now)
        # Не исключаем старый источник. Даже при нескольких просьбах
        # на выпуск выдаётся максимум одно дополнительное назначение.
        stable = sum(not row[3] for row in self.slots.values())
        target = self.demand.target(cid,now)
        if owner in self.slots or stable >= target or len(self.slots) >= target+1:
            return False
        self.slots[owner] = (cid, device, now+self.TTL, False)
        if self.spare and self.spare[0]==owner:self.spare=None
        return True

    def observe(self, owner, device, cid, offer):
        # Подтверждение приходит от самого хранителя при очередном опросе.
        # Неуспешная передача или отключение освобождает место по таймауту.
        if matches_copy(offer, cid):
            now = time.monotonic()
            self.prune(cid, now)
            self.slots[owner] = (cid, device, now+self.TTL, offer.get("relief") is True)


def replica_store():
    if sys.platform == "win32":
        import windows_replicas as store
    else:
        import network_store as store
    return store


def replica_tags(local, striped=False, balance=False, congested=False):
    # Список содержит только закреплённые сайты. Новая соль для каждого
    # ответа. Зная конкретный CID, получатель может проверить его наличие.
    if sys.platform not in ("linux","win32") or not local.get("scope"):
        return None
    network_store = replica_store()
    state = network_store.tor_state(local["scope"])
    status = network_store.tor_status(state)
    if not status["quota"] or not status["items"]:
        return None
    salt = os.urandom(16).hex()
    tags=[]
    for entry in status["items"]:
        if "group" in entry:
            if striped:tags.append(part_tag(salt,entry["cid"],entry["group"]))
        else:
            tags.append(hashlib.sha256(("altnet-replica-v1:"+salt+":"+entry["cid"]).encode("ascii")).hexdigest())
    if not tags:return None
    offer={"salt":salt,"tags":sorted(tags)}
    # Только просьба подстраховать. Квота, пути и объём диска остаются локально.
    if balance and (status.get("relief") is True or
                    (congested and status.get("balance") is True and status.get("automatic") is True)):
        offer["relief"]=True
    return offer


def check_tags(offer, balance=False):
    if offer is None:
        return
    if not isinstance(offer, dict) or not (set(offer)=={"salt","tags"} or
            balance and set(offer)=={"salt","tags","relief"} and offer["relief"] is True):
        raise ValueError()
    tags = offer["tags"]
    if (not isinstance(offer["salt"], str) or not re.fullmatch("[0-9a-f]{32}", offer["salt"]) or
            not isinstance(tags, list) or not 1 <= len(tags) <= 256 or
            not all(isinstance(t, str) and re.fullmatch("[0-9a-f]{64}", t) for t in tags) or
            len(set(tags)) != len(tags)):
        raise ValueError()


class PublicationTraffic:
    """Один разблокированный профиль на процесс. Счётчики остаются в памяти."""
    def __init__(self):
        self.window=None
        self.priority=False
        self.pending=None
        self.incoming=self.outgoing=0

    def allowed(self,upload=False):
        return not self.priority and (self.window is None or self.window.allows(upload))

    def count(self,incoming=0,outgoing=0):
        if self.window is None:return
        self.incoming+=incoming
        self.outgoing+=outgoing
        if not self.pending:self.pending=asyncio.get_running_loop().call_later(.4,self.flush)

    def flush(self):
        self.pending=None
        emit(type="traffic",incoming=self.incoming,outgoing=self.outgoing)
        self.incoming=self.outgoing=0

    async def reserve(self,offset,remaining,upload):
        # Одна запись на группу из восьми блоков Tor, включая неполный хвост.
        group=8*SITE_CHUNK
        if self.window and offset%group==0:
            await self.window.debit(min(group,remaining),upload)

    async def read(self,reader,count,background):
        if self.window is None:return await asyncio.wait_for(reader.readexactly(count),20)
        return await asyncio.wait_for(self.window.resources.read(reader,count,background),20)

    async def write(self,writer,data):
        if self.window:await self.window.resources.pace(len(data),True)
        if not self.allowed(True):raise ValueError()
        writer.write(data)
        await asyncio.wait_for(writer.drain(),15)
        self.count(outgoing=len(data))


traffic=PublicationTraffic()


async def serve_copy(writer, local, cid, current, group=None, *, offset=0, select=None):
    if sys.platform not in ("linux","win32") or not local.get("scope") or not current():
        raise ValueError()
    network_store = replica_store()
    state = network_store.tor_state(local["scope"])
    # Проверяем хеши до отправки первого байта. Удаление закрепления и
    # выключение квоты действуют и во время уже открытой передачи.
    args = {"state":state} if group is None else {"state":state,"group":group}
    data = await asyncio.to_thread(network_store.read, cid, **args)
    if not current() or not network_store.available(cid, **args):
        raise ValueError()
    if select is not None:
        if group is not None or offset:raise ValueError()
        data=await asyncio.to_thread(select_car,data,cid,select)
        if not current() or not network_store.available(cid, **args):raise ValueError()
    if type(offset) is not int or not 0<=offset<len(data) or offset%SITE_CHUNK:raise ValueError()
    started=time.monotonic()
    await _write(writer, {"size":len(data),"offset":offset} if offset else {"size":len(data)})
    for start in range(offset, len(data), SITE_CHUNK):
        if not current() or not network_store.available(cid, **args):
            raise ValueError()
        await traffic.reserve(start-offset,len(data)-start,True)
        await traffic.write(writer,data[start:start+SITE_CHUNK])
    return time.monotonic()-started


def attachment_list(q):
    return isinstance(q,dict) and (q=={"mode":"index"} or (q=={"list":True} and q["list"] is True)
            or (set(q)=={"mode","origin"} and q["mode"]=="forward"))


def attachment_scope(q,data):
    if not attachment_list(q) or not 0<len(data)<=192*1024+16:return None
    rows=json.loads(data)
    if not isinstance(rows,list) or not 0<len(rows)<=32:return None
    if not all(isinstance(row,dict) and isinstance(row.get("id"),str)
               and re.fullmatch("[a-f0-9]{64}",row["id"]) for row in rows):return None
    return (q.get("mode"),q.get("origin"),frozenset(row["id"] for row in rows))


def attachment_match(scope,q):
    if not scope or not isinstance(q,dict) or type(q.get("part")) is not int:return False
    if not isinstance(q.get("id"),str) or q["id"] not in scope[2]:return False
    fields=set(q)-{"span"}
    if scope[0] is None:return fields=={"id","part"}
    return (fields=={"mode","id","origin","part"} and q["mode"]=="forward"
            and (scope[0]=="index" or q["origin"]==scope[1]))


async def serve_attachment(reader,writer,request,local,current,sends,peer,warm):
    import attachment_store
    for attempt in range(2):
        if (sys.platform!="linux" or not peer or sends.locked() or not current()
                or not traffic.allowed(True)):raise ValueError()
        async with sends:
            if traffic.window:await traffic.window.require_budget(upload=True)
            data=await asyncio.to_thread(attachment_store.serve,"anon",local["scope"],peer,request)
            if not current():raise ValueError()
            await _write(writer,{"size":len(data)})
            for offset in range(0,len(data),SITE_CHUNK):
                if not current() or not traffic.allowed(True):raise ValueError()
                await traffic.reserve(offset,len(data)-offset,True)
                await traffic.write(writer,data[offset:offset+SITE_CHUNK])
        # Не держим место отправителя, пока собеседник выбирает видео.
        scope=attachment_scope(request,data) if warm and not attempt else None
        if not scope:return
        try:next_query=await _read(reader,header_timeout=25)
        except (asyncio.IncompleteReadError,asyncio.TimeoutError):return
        if not isinstance(next_query,dict) or set(next_query)!={"attachment"}:raise ValueError()
        request=next_query["attachment"]
        if not attachment_match(scope,request):raise ValueError()


async def serve_showcase(reader, writer, local, current, sends, copies=False, distribution=None, peer=None, standby=False, signer=None, healing=False, balance=False, neighbors=False, follow=False, progressive=False, streams=False, receipt=None, request_card=False, attachment_peer=None, warm=False):
    request = await _read(reader)
    if not current() or not isinstance(request, dict):
        raise ValueError()
    if set(request)=={"attachment"}:
        return await serve_attachment(reader,writer,request["attachment"],local,current,sends,attachment_peer,warm)
    roles=None
    if neighbors and distribution is not None and "card" in request and "roles" in request:
        roles=request.pop("roles")
        if (not isinstance(roles,dict) or set(roles)!={"assist","accept"}
                or not all(type(v) is bool for v in roles.values())):raise ValueError()
    wants=healing and set(request)=={"card","volunteer"} and request["volunteer"] is True
    if set(request) == {"card"} or wants:
        data = local["token"].encode("ascii")
        if not 0 < len(data) <= CARD_LIMIT:
            raise ValueError()
        same = request["card"] == hashlib.sha256(data).hexdigest()
        header = {"size": 0 if same else len(data)}
        if wants:
            header["repair"]=None
            if distribution is not None:
                try:
                    status=await asyncio.to_thread(repair_status,local)
                    header["repair"]=distribution.pool.suggest(peer,status)
                except (ValueError,OSError,KeyError,TypeError):
                    pass
        if copies:
            try:
                busy=bool(balance and distribution and distribution.outgoing.active(time.monotonic()))
                header["copies"] = await asyncio.to_thread(replica_tags, local, True, balance, busy) if signer else await asyncio.to_thread(replica_tags, local)
            except (OSError, ValueError, KeyError, TypeError):
                header["copies"] = None
        if distribution is not None:
            try:
                header["seed"] = await asyncio.to_thread(publication_offer, local)
                if not signer and (header["seed"] or {}).get("striped"):
                    header["seed"] = None
            except (OSError, ValueError, KeyError, TypeError):
                header["seed"] = None
        if roles is not None:
            header["neighbor"]=distribution.neighbors.reply(peer,roles,header["seed"],header.get("copies"),
                                                             neighbor_policy(local),distribution.slots)
        if not current():
            raise ValueError()
        await _write(writer, header)
        if not same and current():
            writer.write(data)
            await asyncio.wait_for(writer.drain(), 15)
        # Только первое объявление версии 9. Допускаем одно последующее
        # чтение в том же TLS, без резервирования слота передачи на время ожидания.
        if not follow or request["card"] is not None or not current():
            return
        try:
            request = await asyncio.wait_for(_read(reader), 7)
        except (asyncio.IncompleteReadError,asyncio.TimeoutError):
            return
        if not current() or not isinstance(request,dict) or set(request)-({"select"} if progressive else set()) not in ({"cid"},{"replica"}):
            raise ValueError()
    # В v11 у хранителя можно сменить том. Роль неизменна, каждый запрос
    # проходит все проверки доступа, наличия и квоты в serve_payload.
    # Ожидание прокрутки не занимает слот отправки.
    for turn in range(32):
        select=None
        if progressive and "select" in request:
            select=request.pop("select")
            if set(request) not in ({"cid"},{"replica"}):raise ValueError()
            selection(select)
        if not current():raise ValueError()
        ask=bool(receipt and request_card and set(request) in ({"mirror"},{"stripe"}))
        delivered=await serve_payload(request,writer,local,current,sends,copies,distribution,peer,standby,signer,healing,balance,neighbors,select,ask)
        if not current():return
        if select is None or turn==31:
            # В asyncio 3.10 ранний close_notify может оборвать resume_reading,
            # пока получатель дочитывает хвост CAR с ограничением скорости.
            # Слот sends уже свободен. Закрытие потока не подтверждает запись.
            if delivered and receipt:
                # Только v12 и успешная передача по запросу размещения.
                # Получатель отвечает после проверки и устойчивой записи.
                try:
                    # drain() отражает буфер локального Tor. Медленный получатель
                    # может ещё дочитывать мегабайты. Срок записи (13 с) отсчитывает
                    # сам хранитель после последнего байта. Общая граница — 110 с.
                    offer=await asyncio.wait_for(_read(reader,header_timeout=65),70)
                    if not isinstance(offer,dict) or not current():raise ValueError()
                    token=None
                    if ask:
                        size=offer.pop("cardBytes",None)
                        if type(size) is not int or not 0<size<=CARD_LIMIT:raise ValueError()
                        token=await asyncio.wait_for(reader.readexactly(size),12)
                    if current() and await receipt(*delivered,offer,token):return
                except (ValueError,TypeError,KeyError,OSError,asyncio.TimeoutError,asyncio.IncompleteReadError):
                    pass
            elif reader is not None:
                try:await asyncio.wait_for(reader.read(1),8)
                except (asyncio.TimeoutError,ConnectionError):pass
            return delivered
        try:
            more=await asyncio.wait_for(_read(reader),18 if streams else 9)
        except (asyncio.IncompleteReadError,asyncio.TimeoutError):
            return
        if (not isinstance(more,dict) or set(more)!=set(request)|{"select"} or
                (not (streams and 'replica' in request) and any(more[k]!=v for k,v in request.items()))):raise ValueError()
        request=more


async def serve_payload(request,writer,local,current,sends,copies,distribution,peer,standby,signer,healing,balance,neighbors,select,ask=False):
    if traffic.window:await traffic.window.require_budget(upload=True)
    if not traffic.allowed(True):raise ValueError()
    if neighbors and distribution is not None and set(request) in ({"via"},{"via","offset"}) and not sends.locked():
        cid=site_cid(request["via"])
        offset=request.get("offset",0)
        if "offset" in request and (type(offset) is not int or not 0<offset<MAX_CAR or offset%SITE_CHUNK):
            raise ValueError()
        def allowed():
            return current() and neighbor_policy(local).get("assist") and distribution.neighbors.serving(peer,cid)
        async with sends:
            await serve_copy(writer,local,cid,allowed,offset=offset)
        return
    if copies and set(request) == {"replica"} and not sends.locked():
        async with sends:
            elapsed=await serve_copy(writer, local, site_cid(request["replica"]), current, select=select)
            if distribution and peer and balance and current():
                distribution.outgoing.completed(peer[0],elapsed,time.monotonic())
        return
    if signer and copies and set(request)=={"part","group"} and not sends.locked():
        cid,group=site_cid(request["part"]),request["group"]
        if group is None:raise ValueError()
        part_name(cid,group)
        async with sends:
            await serve_copy(writer,local,cid,current,group)
        return
    stripe = signer and distribution is not None and set(request)=={"stripe"}
    mirror = stripe or (distribution is not None and set(request) == {"mirror"})
    if (not mirror and set(request) != {"cid"}) or sends.locked():
        raise ValueError()
    cid = site_cid(request["stripe" if stripe else "mirror" if mirror else "cid"])
    async with sends:
        path = active_publication(cid, local["items"])
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_CAR:
                raise ValueError()
            if mirror:
                plan = {"cid": cid, "bytes": info.st_size}
                if stripe:plan["striped"]=True
                if publication_offer(local) != plan or not current():
                    await _write(writer, {"size": 0})
                    return
                if stripe:
                    group=distribution.assign(*peer,cid)
                    if group is None:
                        await _write(writer,{"size":0})
                        return
                    digest=hashlib.sha256()
                elif not distribution.reserve(*peer, cid):
                    grant = standby and distribution.standby(*peer, cid)
                    await _write(writer, {"size": 0, "standby": True} if grant else {"size": 0})
                    return
            if stripe and healing:
                pair=await asyncio.to_thread(make_compact,stream,cid,group,info.st_size)
                if not current() or publication_offer(local)!=plan:raise ValueError()
                key=ed25519.Ed25519PrivateKey.from_private_bytes(raw(signer))
                sig=key.sign(compact_manifest(cid,group,info.st_size,hashlib.sha256(pair).digest()))
                await _write(writer,{"size":len(pair),**({"sendCard":True} if ask else {})})
                for pos in range(0,len(pair),SITE_CHUNK):
                    if not current() or publication_offer(local)!=plan:raise ValueError()
                    await traffic.reserve(pos,len(pair)-pos,True)
                    await traffic.write(writer,pair[pos:pos+SITE_CHUNK])
                if not current() or publication_offer(local)!=plan:raise ValueError()
                await _write(writer,{"group":group,"signature":b64(sig)})
                return cid,group
            source=stream
            if select is not None:
                import io
                data=await asyncio.to_thread(stream.read,info.st_size)
                if len(data)!=info.st_size:raise ValueError()
                subset=await asyncio.to_thread(select_car,data,cid,select)
                if not current() or active_publication(cid,local["items"])!=path:raise ValueError()
                source=io.BytesIO(subset)
                remaining=len(subset)
            else:
                remaining=info.st_size
            await _write(writer, {"size": remaining,**({"sendCard":True} if ask else {})})
            payload_size=remaining
            while remaining:
                if (not current() or active_publication(cid, local["items"]) != path or
                        (mirror and publication_offer(local) != plan)):
                    raise ValueError()
                data = source.read(min(SITE_CHUNK, remaining))
                if len(data)!=min(SITE_CHUNK,remaining):
                    raise ValueError()
                await traffic.reserve(payload_size-remaining,remaining,True)
                remaining -= len(data)
                if stripe:digest.update(data)
                await traffic.write(writer,data)
            if not mirror and select in (None,"start") and distribution and peer and current():
                # Один просмотр или старт страницы. Дочерние блоки не считаем.
                # Служебные запросы копий, частей и докачки сюда не попадают.
                active=publication_offer(local)
                if active=={"cid":cid,"bytes":info.st_size}:
                    now=time.monotonic()
                    distribution.demand.completed(cid,peer[0],now)
                    remaining=distribution.demand.remaining(cid,now)
                    if remaining:
                        emit(type="demand",cid=cid,seconds=int(remaining))
            if stripe:
                if not current() or publication_offer(local)!=plan:raise ValueError()
                key=ed25519.Ed25519PrivateKey.from_private_bytes(raw(signer))
                sig=key.sign(manifest(cid,group,info.st_size,digest.digest()))
                await _write(writer,{"group":group,"signature":b64(sig)})
            if mirror:return cid,group if stripe else None


_prepared_attachments=set()


class Showcase:
    """Отдельный ALPN поверх того же приватного onion и взаимной проверки пары."""
    def __init__(self, tor, auth, route, peer, context, current, spares=None, distribution=None):
        self.tor, self.auth, self.route = tor, auth, route
        self.peer, self.context, self.current = peer, context, current
        self.index = route["index"]
        self.distribution = distribution
        self.hint = None
        self.neighbor = None
        self.signed = ()
        self.new_volunteer = False
        self.lookup = RecipientLookup()
        self.lookup.STALL_SECONDS = 4
        self.lookup.EVENT_SECONDS = 3
        self.latest_offer = None
        self.offer_until = 0
        self.spares = spares
        self.offer_channel = None
        self.refresh_requested = asyncio.Event()
        self.refresh_allowed = 0
        self.first_inventory = True
        self.receipt = self.receipt_timer = None
        self.post_commit = None
        self.receipt_version = 0
        self.card_verified = False
        self.selective = False
        self.full_refresh = False

    def drop_commit(self):
        if self.post_commit:
            _,writer,timer,_=self.post_commit
            self.post_commit=None
            timer.cancel()
            writer.close()

    def hold_commit(self,cid,writer,send_card=False):
        self.drop_commit()
        timer=asyncio.get_running_loop().call_later(13,self.drop_commit)
        self.post_commit=(cid,writer,timer,send_card)

    async def committed(self,cid):
        # Вход только из нативного обработчика после saveMirror. Не открываем
        # новое соединение. Метки берём из текущего состояния хранилища.
        slot=self.post_commit
        if not slot or slot[0]!=cid:return
        try:
            if not self.current() or traffic.priority:return
            busy=self.distribution and self.distribution.outgoing.active(time.monotonic())
            offer=await asyncio.to_thread(replica_tags,self.route["showcase"],True,True,busy)
            if (self.post_commit is slot and self.current() and not traffic.priority and offer):
                card=self.route["showcase"]["token"].encode("ascii") if slot[3] else None
                if card:
                    if len(card)>CARD_LIMIT:return
                    offer=dict(offer,cardBytes=len(card))
                await asyncio.wait_for(_write(slot[1],offer),2)
                if card and self.current() and self.post_commit is slot:
                    slot[1].write(card)
                    await asyncio.wait_for(slot[1].drain(),2)
        except (ValueError,TypeError,KeyError,RuntimeError,OSError,asyncio.TimeoutError):
            pass
        finally:
            if self.post_commit is slot:self.drop_commit()

    async def verify_receipt(self,confirm,cid,group,offer,token):
        # При первой встрече входящее соединение иногда опережает исходящий
        # запрос карточки. До проверки подписи в нативном профиле копию не считаем.
        check_tags(offer,True)
        if not self.card_verified:
            if not token or not self.current():return False
            ident=hashlib.sha256(token).hexdigest()
            if not await confirm(self.index,"showcase",ident,self.current,token=token.decode("ascii")):return False
            self.card_verified=True
        return self.accept_receipt(cid,group,offer)

    def accept_receipt(self,cid,group,offer):
        check_tags(offer,True)
        if not offer or not self.current() or not self.distribution:return False
        plan=publication_offer(self.route["showcase"])
        if not plan or plan["cid"]!=cid or bool(plan.get("striped"))!=(group is not None):return False
        if group is None:
            if not matches_copy(offer,cid):return False
        elif part_tag(offer["salt"],cid,group) not in offer["tags"]:return False
        self.receipt_version+=1
        self.latest_offer=offer
        self.offer_until=time.monotonic()+150
        self.update_distribution(offer,None)
        self.cancel_receipt()
        emit(type="replicas",index=self.index,offer=offer,committed=True,selective=True)
        return True

    def cancel_receipt(self):
        if self.receipt_timer:self.receipt_timer.cancel()
        self.receipt=self.receipt_timer=None

    def expect_copy(self,cid,group):
        # Передача не доказывает запись. Запрашиваем обычную подписанную
        # карточку той же пары без передачи CID и без параллельного опроса.
        if self.receipt==(cid,group) or not self.current():return
        self.cancel_receipt()
        self.receipt=(cid,group)
        self.receipt_timer=asyncio.get_running_loop().call_later(1.25,self.check_receipt,(6,12))

    def check_receipt(self,delays):
        if not self.receipt:return
        cid,group=self.receipt
        try:
            plan=publication_offer(self.route["showcase"]) if self.current() else None
        except (ValueError,TypeError,KeyError,OSError):
            plan=None
        if not plan or plan["cid"]!=cid or bool(plan.get("striped"))!=(group is not None):
            self.cancel_receipt()
            return
        if not traffic.priority:self.refresh_requested.set()
        if delays:
            self.receipt_timer=asyncio.get_running_loop().call_later(delays[0],self.check_receipt,delays[1:])
        else:self.cancel_receipt()

    def refresh_offers(self):
        now=time.monotonic()
        if self.current() and now>=self.refresh_allowed:
            self.refresh_allowed=now+30
            self.full_refresh=True
            if self.first_inventory and not self.lookup.started:
                # При явном открытии второй запрос описания должен поместиться
                # в первые 38 с SOCKS, даже если хранитель публикует адрес заново.
                # Затем действуют штатные 180 с. Запасной слот один на все пары.
                self.lookup.EARLY_RETRY_SECONDS = 12
                self.lookup.STALL_SECONDS = 2
                self.lookup.EVENT_SECONDS = 1.5
            self.refresh_requested.set()

    async def wait_for_refresh(self, interval):
        try:
            await asyncio.wait_for(self.refresh_requested.wait(), interval)
        except asyncio.TimeoutError:
            pass
        if not self.refresh_requested.is_set():
            return False
        self.refresh_requested.clear()
        full,self.full_refresh=self.full_refresh,False
        return full

    def drop_offer_channel(self):
        _prepared_attachments.discard(self)
        if self.offer_channel:
            _,writer,_,_,timer=self.offer_channel
            self.offer_channel=None
            timer.cancel()
            writer.close()

    def retain_offer_channel(self,reader,writer,offer,seconds=3):
        self.drop_offer_channel()
        timer=asyncio.get_running_loop().call_later(seconds,self.drop_offer_channel)
        self.offer_channel=(reader,writer,offer,time.monotonic()+seconds,timer)

    def take_offer_channel(self,query):
        if not self.offer_channel:return None
        reader,writer,offer,until,timer=self.offer_channel
        if not self.current() or time.monotonic()>=until or writer.is_closing() or reader.at_eof():
            self.drop_offer_channel()
            return None
        if self in _prepared_attachments:
            if set(query)!={"attachment"} or not attachment_match(offer,query["attachment"]):return None
            if not traffic.allowed() or not self.route.get("attachmentPeer"):return None
            _prepared_attachments.discard(self)
        elif set(query)-{"select"} not in ({"cid"},{"replica"}):return None
        elif isinstance(offer,tuple):
            if "select" not in query or offer[0] not in query:return None
            if query[offer[0]]!=offer[1]:
                if (offer[0]!="replica" or len(offer)<3 or not offer[2]
                        or not matches_copy(self.latest_offer,query["replica"])):return None
        elif "cid" in query:
            if query["cid"] not in self.signed:return None
        elif not matches_copy(offer,query["replica"]):return None
        self.offer_channel=None
        timer.cancel()
        return reader,writer

    async def attachment(self,lookup,query):
        if not self.route.get("attachmentPeer") or not traffic.allowed():raise ValueError()
        prepare=[]
        async with self.request({"attachment":query},(192*1024+16)*8,prepare=prepare) as (reader,size,_,_seed):
            left=size
            listing=bytearray() if attachment_list(query) and size<=192*1024+16 else None
            while left:
                if not traffic.allowed() or not self.current():raise ValueError()
                await traffic.reserve(size-left,left,False)
                data=await traffic.read(reader,min(left,SITE_CHUNK),False)
                if not data or not self.current():raise ValueError()
                traffic.count(incoming=len(data))
                left-=len(data)
                if listing is not None:listing.extend(data)
                emit(type="site",lookup=lookup,index=self.index,size=size,chunk=b64(data))
            if listing:prepare.append(attachment_scope(query,listing))

    def range_allowed(self,cid):
        return (self.current() and self.card_verified and time.monotonic()<self.offer_until and
                matches_copy(self.latest_offer,cid) and not self.latest_offer.get("relief") and not traffic.priority)

    @asynccontextmanager
    async def request(self, query, limit, *, parts_only=False, prepare=None):
        if "card" not in query and traffic.window:await traffic.window.require_budget()
        r = self.route
        if not self.current() or not await circuit(self.tor, self.current):
            raise ValueError()
        with self.auth.lease(r["host"], raw(r["auth"])):
            cached=self.take_offer_channel(query)
            if cached:
                reader,writer=cached
            else:
                # На холодном старте описание адреса может ещё не быть опубликовано.
                # Обновляем его через тот же Tor, с общим лимитом запасных запросов.
                urgent = self.first_inventory and self.refresh_requested.is_set() and "card" in query
                async with self.lookup.pending(self.tor, r["host"], self.current, self.spares, repeat=urgent) as spare:
                    sock = await asyncio.wait_for(recipient_socket(self.tor, r["host"], self.current, spare), 38)
                try:
                    if not self.current():
                        raise ValueError()
                    reader, writer = await asyncio.wait_for(asyncio.open_connection(
                        sock=sock, ssl=self.context, server_hostname=""), 15)
                except BaseException:
                    sock.close()
                    raise
            retained=False
            try:
                protocol = _pin(writer, self.peer, showcase=True)
                warm=protocol==ATTACHMENTS
                if cached and "attachment" in query and not warm:raise ValueError()
                receipts=warm or protocol==RECEIPTS
                if receipts:protocol=STREAMS
                if cached and protocol not in (FOLLOW,PROGRESSIVE,STREAMS):raise ValueError()
                if (protocol not in (SHOWCASE, REPLICAS, DISTRIBUTION, STANDBY, STRIPES, HEALING, BALANCE, NEIGHBORS, FOLLOW, PROGRESSIVE, STREAMS) or not self.current() or
                        (("stripe" in query or "part" in query) and protocol not in (STRIPES, HEALING, BALANCE, NEIGHBORS, FOLLOW, PROGRESSIVE, STREAMS)) or
                        ("via" in query and protocol not in (NEIGHBORS,FOLLOW,PROGRESSIVE,STREAMS)) or
                        ("replica" in query and protocol == SHOWCASE) or
                        ("mirror" in query and protocol not in (DISTRIBUTION, STANDBY, STRIPES, HEALING, BALANCE, NEIGHBORS, FOLLOW, PROGRESSIVE, STREAMS))):
                    raise ValueError()
                if "card" in query:
                    self.hint=None
                    self.neighbor=None
                    if protocol in (NEIGHBORS,FOLLOW,PROGRESSIVE,STREAMS) and self.distribution and "group" in r:
                        rights=neighbor_policy(r["showcase"])
                        query=dict(query,roles={k:bool(rights.get(k)) for k in ("assist","accept")})
                    self.new_volunteer=False
                    if protocol in (HEALING, BALANCE, NEIGHBORS, FOLLOW, PROGRESSIVE, STREAMS) and query["card"] and self.distribution is not None:
                        status=await asyncio.to_thread(repair_status,r["showcase"])
                        if status and not status.get("relief") and status["additional"]>HEADER and len(status["items"])<256:
                            query=dict(query,volunteer=True)
                            self.new_volunteer=not status["items"]
                if not self.current():raise ValueError()
                if parts_only:
                    # Проверка после установки TLS и до отправки CID. Полный архив
                    # от старого клиента не должен загружаться на каждый фрагмент.
                    if (protocol not in (PROGRESSIVE,STREAMS) or
                            set(query)!={"replica","select"} or not isinstance(query["select"],list) or
                            not self.range_allowed(query["replica"])):raise ValueError()
                if "select" in query and protocol not in (PROGRESSIVE,STREAMS):
                    query={k:v for k,v in query.items() if k!="select"}
                await _write(writer, query)
                header = await _read(reader)
                if (protocol in (STANDBY, STRIPES, HEALING, BALANCE, NEIGHBORS, FOLLOW, PROGRESSIVE, STREAMS) and "mirror" in query and isinstance(header, dict)
                        and set(header) == {"size", "standby"} and header["standby"] is True
                        and type(header["size"]) is int and header["size"] == 0):
                    yield reader, 0, None, "standby"
                    return
                fields = {"size"}
                send_card=bool(receipts and ("mirror" in query or "stripe" in query) and
                               isinstance(header,dict) and header.get("sendCard") is True)
                if send_card:fields.add("sendCard")
                if "offset" in query:
                    if (not isinstance(header,dict) or type(header.get("offset")) is not int
                            or header["offset"]!=query["offset"]):raise ValueError()
                    fields.add("offset")
                if "roles" in query:fields.add("neighbor")
                if "volunteer" in query:
                    fields.add("repair")
                if "card" in query and protocol != SHOWCASE:
                    fields.add("copies")
                    if protocol in (DISTRIBUTION, STANDBY, STRIPES, HEALING, BALANCE, NEIGHBORS, FOLLOW, PROGRESSIVE, STREAMS):
                        fields.add("seed")
                if (not self.current() or not isinstance(header, dict) or set(header) != fields or
                        type(header["size"]) is not int or not 0 <= header["size"] <= limit):
                    raise ValueError()
                check_tags(header.get("copies"),protocol in (BALANCE, NEIGHBORS, FOLLOW, PROGRESSIVE, STREAMS))
                if "volunteer" in query:
                    check_hint(header["repair"])
                    self.hint=header["repair"]
                seed = header.get("seed")
                if seed is not None:
                    striped = protocol in (STRIPES, HEALING, BALANCE, NEIGHBORS, FOLLOW, PROGRESSIVE, STREAMS) and isinstance(seed,dict) and seed.get("striped") is True
                    expected = {"cid","bytes","striped"} if striped else {"cid","bytes"}
                    if (not isinstance(seed, dict) or set(seed) != expected or
                            type(seed["bytes"]) is not int or not 0 < seed["bytes"] <= MAX_CAR):
                        raise ValueError()
                    site_cid(seed["cid"])
                if "roles" in query:
                    check_recommendation(header["neighbor"],query["roles"],seed,header["copies"])
                    self.neighbor=header["neighbor"]
                if protocol in (HEALING, BALANCE, NEIGHBORS, FOLLOW, PROGRESSIVE, STREAMS) and "stripe" in query:seed="compact"
                if "card" in query:self.selective=protocol in (PROGRESSIVE,STREAMS)
                yield reader, header["size"], header.get("copies"), "reused" if cached else seed
                # До выхода из yield получатель проверил подпись карточки.
                # Не сохраняем канал при ошибке, отзыве или пустом предложении.
                if (warm and prepare and prepare[0] and self.current() and traffic.allowed()
                        and (self in _prepared_attachments or len(_prepared_attachments)<4)):
                    self.retain_offer_channel(reader,writer,prepare[0],15)
                    _prepared_attachments.add(self)
                    retained=True
                elif (protocol in (FOLLOW,PROGRESSIVE,STREAMS) and "card" in query and query["card"] is None
                        and (self.signed or header.get("copies")) and self.current()):
                    self.retain_offer_channel(reader,writer,header.get("copies"),5 if protocol==STREAMS else 3)
                    retained=True
                elif receipts and header["size"] and ("mirror" in query or "stripe" in query) and self.current():
                    self.hold_commit(query.get("mirror") or query["stripe"],writer,send_card)
                    retained=True
                elif "select" in query and self.current():
                    role="cid" if "cid" in query else "replica"
                    self.retain_offer_channel(reader,writer,(role,query[role],protocol==STREAMS),12 if protocol==STREAMS else 3)
                    retained=True
            finally:
                if not retained:writer.close()

    def update_distribution(self, offer, seed):
        if sys.platform not in ("linux","win32") or self.distribution is None:
            return None
        local = self.route["showcase"]
        try:
            self.distribution.pool.observe((self.route["group"],self.index),offer,repair_status(local))
            plan = publication_offer(local)
            if plan:
                if plan.get("striped"):
                    if offer:self.distribution.assign(self.route["group"],self.index,plan["cid"],offer)
                else:
                    self.distribution.observe(self.route["group"], self.index, plan["cid"], offer)
            if self.receipt and plan and plan["cid"]==self.receipt[0] and offer:
                cid,group=self.receipt
                if (matches_copy(offer,cid) if group is None else part_tag(offer["salt"],cid,group) in offer["tags"]):
                    self.cancel_receipt()
            if seed and local.get("scope"):
                network_store = replica_store()
                state = network_store.tor_state(local["scope"])
                if network_store.accepts(state, seed["cid"], pair_size(seed["bytes"]) if seed.get("striped") else seed["bytes"]):
                    return seed
        except (ValueError, KeyError, TypeError, OSError):
            pass
        return None

    async def poll(self, confirm, slots):
        known = None
        delay = 5
        while self.current():
            try:
                async with slots:
                    version=self.receipt_version
                    async with self.request({"card": known}, CARD_LIMIT) as (reader, size, offer, seed):
                        if not size and not known:
                            raise ValueError()
                        if size:
                            data = await asyncio.wait_for(reader.readexactly(size), 25)
                            ident = hashlib.sha256(data).hexdigest()
                            if not await confirm(self.index, "showcase", ident, self.current,
                                                 token=data.decode("ascii")):
                                raise ValueError()
                            known = ident
                            self.card_verified=True
                        if not self.current():return
                        # Опрос мог начаться до получения подтверждения в другом потоке.
                        if version!=self.receipt_version:continue
                        self.latest_offer=offer
                        self.offer_until=time.monotonic()+150 if offer else 0
                        direct=self.update_distribution(offer,seed)
                        held=None
                        suggested=None
                        if self.distribution and "group" in self.route:
                            local=self.route["showcase"]
                            rights=neighbor_policy(local)
                            held=self.distribution.neighbors.observe((self.route["group"],self.index),
                                self.neighbor,seed,self.signed,offer,rights,self.current)
                            if self.neighbor and rights.get("accept"):
                                suggested=self.neighbor["suggest"]
                        emit(type="replicas", index=self.index, offer=offer,repair=self.hint,selective=self.selective,
                             indirect=held,recommendation=suggested)
                        if direct:
                            emit(type="seed", index=self.index, **direct)
                        elif suggested:
                            store=replica_store()
                            if store.accepts(store.tor_state(local["scope"]),suggested["cid"],suggested["bytes"]):
                                emit(type="seed",index=self.index,via=True,**suggested)
                if self.first_inventory:
                    # Запрос, пришедший во время подключения, уже обслужен.
                    # Не открываем вторую цепочку сразу после успешного ответа.
                    self.first_inventory=False
                    self.full_refresh=False
                    self.refresh_requested.clear()
                    self.lookup.EARLY_RETRY_SECONDS=RecipientLookup.EARLY_RETRY_SECONDS
                    self.lookup.STALL_SECONDS=4
                    self.lookup.EVENT_SECONDS=3
                delay = 5
                interval=self.distribution.next_poll(self.index,self.new_volunteer,offer,self.hint) if self.distribution else 60
                if self.distribution and self.neighbor:
                    pool=self.distribution.neighbors
                    # Ограниченный бюджет на весь сеанс, даже если контактов много.
                    if pool.quick_polls and (self.neighbor["ask"] or
                            pool.chosen and pool.chosen[1][1]==self.index and not held):
                        pool.quick_polls-=1
                        interval=min(interval,20)
                if await self.wait_for_refresh(interval):
                    # Полная карточка заново проверяется. После неё можно сразу
                    # запросить оглавление в том же защищённом соединении.
                    known=None
            except (OSError, ValueError, RuntimeError, asyncio.IncompleteReadError, asyncio.TimeoutError):
                # Отзыв разрешения закрывает Tor. Освобождение клиентского ключа
                # может заменить CancelledError ошибкой уже закрытого контроллера.
                if not self.current():
                    return
                # Первое открытие не должно застревать в паузе после ошибки.
                # Прерываем только ожидание, не запускаем второй опрос той же пары.
                if await self.wait_for_refresh(delay):
                    known=None
                    delay=5
                else:
                    delay = min(90, delay * 2)

    async def fetch_recommended(self,lookup,cid,size):
        # Частичный файл остаётся только в памяти нативного сборщика до общей
        # проверки CAR. При разрыве просим остаток у той же проверенной пары.
        local=self.route["showcase"]
        store=replica_store()
        state=store.tor_state(local["scope"])
        peer=(self.route["group"],self.index)
        def allowed():
            return (traffic.allowed() and self.current() and neighbor_policy(local).get("accept") and self.distribution
                    and self.distribution.neighbors.permitted(peer,cid,size))
        offset=0
        for attempt in range(3):
            if not allowed() or not store.accepts(state,cid,size):raise ValueError()
            query={"via":cid}
            if offset:query["offset"]=offset
            try:
                async with self.request(query,size) as (reader,total,_,_seed):
                    if total!=size or not allowed():raise ValueError()
                    initial=offset
                    while offset<size:
                        await traffic.reserve(offset-initial,size-offset,False)
                        count=min(size-offset,SITE_CHUNK)
                        data=await traffic.read(reader,count,True)
                        traffic.count(incoming=len(data))
                        if not allowed() or len(data)!=count:raise ValueError()
                        emit(type="site",lookup=lookup,index=self.index,size=size,chunk=b64(data))
                        offset+=count
                    return
            except (RouteUnavailable,ConnectionError,asyncio.IncompleteReadError,asyncio.TimeoutError) as error:
                # После ошибки проверки, отмены или отказа до первого блока повтор
                # в рамках данного назначения запрещён. Нового маршрута не ищем.
                if (isinstance(error,ssl.SSLError) or not 0<offset<size or attempt==2 or not allowed()):
                    raise
                await asyncio.sleep(1+attempt)

    async def fetch(self, lookup, cid, replica=False, mirror=None, striped=False, via=False, select=None, parts_only=False):
        if parts_only and (not replica or not isinstance(select,list)):raise ValueError()
        if select is not None:
            if mirror is not None or via or striped:raise ValueError()
            selection(select)
        if via:
            if not replica or striped or type(mirror) is not int or not 0<mirror<=MAX_CAR:
                raise ValueError()
            return await self.fetch_recommended(lookup,site_cid(cid),mirror)
        if striped and (replica or mirror is None):raise ValueError()
        if mirror is not None:
            if sys.platform not in ("linux","win32") or type(mirror) is not int:
                raise ValueError()
            network_store = replica_store()
            state = network_store.tor_state(self.route["showcase"]["scope"])
            if not network_store.accepts(state, cid, pair_size(mirror) if striped else mirror):
                raise ValueError()
        if striped:digest=hashlib.sha256()
        op = "stripe" if striped else "replica" if replica else "mirror" if mirror is not None else "cid"
        query={op:site_cid(cid)}
        if select is not None:query["select"]=select
        limit=slice_limit(len(select)) if parts_only else MAX_CAR
        channel=self.request(query,limit,parts_only=True) if parts_only else self.request(query,limit)
        async with channel as (reader, size, _, _seed):
            if _seed == "standby" and not replica and mirror is not None and self.current():
                emit(type="site", lookup=lookup, index=self.index, standby=True)
                return
            compact=striped and _seed=="compact"
            expected=pair_size(mirror) if compact else mirror
            if not size or (expected is not None and size != expected):
                raise ValueError()
            left = size
            while left:
                if traffic.priority or (mirror is not None and not traffic.allowed()):raise ValueError()
                if parts_only and not self.range_allowed(cid):raise ValueError()
                await traffic.reserve(size-left,left,False)
                data = await traffic.read(reader,min(left,SITE_CHUNK),mirror is not None)
                traffic.count(incoming=len(data))
                if not self.current():
                    raise ValueError()
                left -= len(data)
                if striped:digest.update(data)
                emit(type="site", lookup=lookup, index=self.index, size=size, chunk=b64(data))
            if _seed=="reused":return {"reused":True}
            if striped:
                group=check_manifest(await _read(reader),self.peer,cid,mirror,digest.digest(),compact=compact)
                return {"group":group,"packed":digest.hexdigest()} if compact else {"group":group}

    async def fetch_pair(self,cid,group,expected=None):
        async with self.request({"part":cid,"group":group},pair_size(MAX_CAR)) as (reader,size,_,_seed):
            if not size or (expected is not None and size!=expected):raise ValueError()
            data=bytearray()
            while len(data)<size:
                if not self.current():raise ValueError()
                if traffic.priority or (expected is not None and not traffic.allowed()):raise ValueError()
                await traffic.reserve(len(data),size-len(data),False)
                part=await traffic.read(reader,min(SITE_CHUNK,size-len(data)),expected is not None)
                traffic.count(incoming=len(part))
                data.extend(part)
            return await asyncio.to_thread(unpack_pair,data,cid,group)


async def recover(lookup,primary,catalogs,cid,locations,repair=None):
    """Только контакты, чьи карточки и метки уже сверил разблокированный клиент."""
    if not isinstance(locations,list) or not 1<=len(locations)<=3:raise ValueError()
    local=primary.route["showcase"]
    store=replica_store()
    state=store.tor_state(local["scope"])
    expected=None
    if repair is not None:
        check_hint(repair)
        expected=repair["bytes"]
        if (repair["cid"]!=cid or len(locations)!=2 or not repair_status(local)
                or not store.accepts(state,cid,expected)):raise ValueError()
    found=[]
    for group in (() if repair else GROUPS):
        try:
            data=await asyncio.to_thread(store.read,cid,state=state,group=group)
            head,parts=await asyncio.to_thread(unpack_pair,data,cid,group)
            found.append((head,parts,lambda g=group:store.available(cid,state=state,group=g)))
            break
        except (OSError,ValueError):
            continue
    wanted={}
    for index,group in locations:
        part_name(cid,group)
        route=catalogs.get(index)
        if (group is None or group in wanted or not route or not route.current()
                or route.route["showcase"]["scope"]!=local["scope"]):raise ValueError()
        wanted[group]=route
    if repair:
        if (repair["group"] in wanted or len({r.route["group"] for r in wanted.values()})!=2
                or primary is not wanted[min(wanted)]):raise ValueError()
    local_groups={k//2 for _,parts,_ in found for k in parts}
    if len(set(wanted)|local_groups)<2:raise ValueError()
    for group in local_groups:wanted.pop(group,None)
    limit=asyncio.Semaphore(2)

    received=0
    retry=asyncio.Event()
    async def take(group,route,backup):
        nonlocal received
        # Не загружаем третью пару, пока две выбранные отвечают вовремя.
        if backup:
            try:await asyncio.wait_for(retry.wait(),12)
            except asyncio.TimeoutError:pass
        async with limit:
            head,parts=await route.fetch_pair(cid,group,expected)
            received+=HEADER+sum(map(len,parts.values()))
            return head,parts,route.current

    tasks=[asyncio.create_task(take(g,r,i+len(found)>=2)) for i,(g,r) in enumerate(wanted.items())]
    try:
        for answer in asyncio.as_completed(tasks):
            try:
                head,parts,active=await answer
            except (OSError,ValueError,RuntimeError,asyncio.TimeoutError,asyncio.IncompleteReadError):
                retry.set()
                continue
            for other,previous,live in found:
                if head!=other or not parts.keys().isdisjoint(previous):continue
                try:
                    if not live() or not active():continue
                    car=await asyncio.to_thread(restore,head,{**previous,**parts},cid)
                except (ValueError,OSError):
                    continue
                if repair and (not repair_status(local) or not store.accepts(state,cid,expected)):raise ValueError()
                for pos in range(0,len(car),SITE_CHUNK):
                    if not primary.current() or not active() or not live():raise ValueError()
                    emit(type="site",lookup=lookup,index=primary.index,size=len(car),chunk=b64(car[pos:pos+SITE_CHUNK]))
                    if not pos%(SITE_CHUNK*8):await asyncio.sleep(0)
                return {"repairBytes":received} if repair else None
            if found:retry.set()
            found.append((head,parts,active))
        raise ValueError()
    finally:
        for task in tasks:task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)


def retryable_read(error, job):
    # Только чтение сайта или блока вложения. Сертификат, отказ, некорректный ответ,
    # фоновые записи и восстановление частей не перезапускаем.
    if "attachment" in job:
        query=job["attachment"]
        if not isinstance(query,dict) or "part" not in query or query.get("mode") not in (None,"forward"):return False
    return ("parts" not in job and "mirror" not in job and
            not isinstance(error, ssl.SSLError) and
            isinstance(error, (RouteUnavailable, ConnectionError, asyncio.IncompleteReadError, asyncio.TimeoutError)))


async def serve():
    inbox = asyncio.StreamReader(limit=DEVICE_LIMIT+1024)
    loop = asyncio.get_running_loop()
    loop.set_exception_handler(lambda *_: None)
    if hasattr(platform_tor,'windows_mail'):
        pipe = platform_tor.windows_mail.ParentPipe(inbox)
        revoked = pipe.revoked
    else:
        pipe, _ = await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(inbox), sys.stdin.buffer)
        revoked = None
    line = await asyncio.wait_for(inbox.readline(), 10)
    if not line:
        pipe.close()
        return
    routes = json.loads(line)
    began = time.monotonic()
    if not isinstance(routes, list) or not 1 <= len(routes) <= 64:
        raise ValueError()
    shared = None
    for r in routes:
        if r.get("showcase") is True:
            if not shared:
                raise ValueError()
            r["showcase"] = shared
        elif isinstance(r.get("showcase"), dict):
            shared = r["showcase"]
    if sys.platform=="linux" and shared and shared.get("scope"):
        traffic.window=replica_store().TransferWindow(shared["scope"],anonymous=True)
    stop = asyncio.Event()
    listening = asyncio.Event()
    gate = asyncio.Lock()
    reply = None
    sequence = 0
    awaiting = None
    pending_listeners = {}
    lanes = {}
    catalogs = {}
    downloads = {}
    polls = asyncio.Semaphore(2)
    spares = asyncio.Semaphore(1)
    sends = asyncio.Semaphore(2)
    distribution = Distribution()

    async def download(key, catalog, job):
        success = False
        group = None
        try:
            if "attachment" in job:
                await asyncio.wait_for(catalog.attachment(key,job["attachment"]),70)
                success=catalog.current()
                return
            cid = site_cid(job["cid"])
            if traffic.priority or (("repair" in job or "mirror" in job) and not traffic.allowed()):raise ValueError()
            if "parts" in job:
                group=await asyncio.wait_for(recover(key,catalog,catalogs,cid,job["parts"],job.get("repair")),105)
            else:
                group = await asyncio.wait_for(catalog.fetch(key,cid,job.get("replica") is True,
                    job.get("mirror"),job.get("striped") is True,job.get("via") is True,job.get("select"),job.get("partsOnly") is True),
                    175 if job.get("via") is True else 105)
            success = catalog.current()
        except (OSError, ValueError, RuntimeError, asyncio.IncompleteReadError, asyncio.TimeoutError) as error:
            if traffic.window and isinstance(error,(OSError,asyncio.TimeoutError,RouteUnavailable)):
                traffic.window.resources.observe(0,0,True)
            if retryable_read(error, job) and catalog.current():
                group = {"retryable": True}
        finally:
            downloads.pop(key, None)
            if not stop.is_set():
                emit(type="site", lookup=key, index=catalog.index, end=success, **(group or {}))

    async def commands(reader):
        try:
            while line := await reader.readline():
                data = json.loads(line)
                if data == {'stop': True}:
                    return
                if set(data)=={"voicePriority"} and type(data["voicePriority"]) is bool:
                    traffic.priority=data["voicePriority"]
                    if traffic.priority:
                        for task in list(downloads.values()):task.cancel()
                    continue
                if "copyStored" in data:
                    index=data["copyStored"]
                    if set(data)!={"copyStored","cid"} or type(index) is not int:return
                    if listening.is_set() and index in catalogs:
                        await catalogs[index].committed(site_cid(data["cid"]))
                    continue
                if 'refreshOffers' in data:
                    indexes=data["refreshOffers"]
                    if (set(data)!={"refreshOffers"} or not isinstance(indexes,list) or
                            not 1<=len(indexes)<=2 or any(type(i) is not int for i in indexes)):
                        return
                    if listening.is_set():
                        for index in indexes:
                            if index in catalogs:catalogs[index].refresh_offers()
                    continue
                if 'lookup' in data:
                    key = data['lookup']
                    if type(key) is not int or not listening.is_set():
                        return
                    if set(data) == {'lookup', 'cancel'} and data['cancel'] is True:
                        if key in downloads:
                            downloads[key].cancel()
                        continue
                    if key in downloads or len(downloads) >= 2 or data.get('index') not in catalogs:
                        return
                    downloads[key] = asyncio.create_task(download(key, catalogs[data['index']], data))
                    continue
                if 'enqueue' in data:
                    if not listening.is_set():
                        return
                    enqueue_rating(data, lanes)
                    continue
                if reply is None or reply.done() or data.get('seq') != sequence:
                    return
                if awaiting and awaiting[1]=='showcase':
                    catalog=catalogs[awaiting[0]]
                    items=data.get("verified",[]) if data.get("ok") is True else []
                    if not isinstance(items,list) or len(items)>256:return
                    for contact in catalogs.values():
                        if contact is catalog or ("group" in catalog.route and
                                contact.route.get("group")==catalog.route["group"]):
                            contact.signed=tuple(site_cid(cid) for cid in items)
                            distribution.neighbors.helping.pop((contact.route.get("group"),contact.index),None)
                if awaiting and awaiting[1] == 'device':
                    if data.get('restart') and data.get('ok') is not True:
                        stop.set()
                    reply.set_result(data if data.get('ok') is True else False)
                    continue
                if 'route' in data:
                    update = data['route']
                    if (not data.get('ok') or not data.get('linked') or
                            awaiting != (update['index'], 'intro') or update['jobs']):
                        return
                    route = next(r for r in routes if r['index'] == update['index'])
                    if 'host' in route or 'meet' not in route or update['expires'] > route['expires']:
                        return
                    route.update(update)
                    await start_route(route)
                    emit(type='active', index=route['index'])
                reply.set_result(data.get('ok') is True and ('linked' if data.get('linked') is True else True))
        finally:
            stop.set()

    async def confirm(index, kind, ident, current, **data):
        nonlocal reply, sequence, awaiting
        await listening.wait()
        async with gate:
            if not current():
                return False
            sequence += 1
            awaiting = (index, kind)
            reply = loop.create_future()
            try:
                emit(type=kind, index=index, seq=sequence, hash=ident, **data)
                result = await asyncio.wait_for(reply, 60 if kind == 'device' else 15)
                if result and current() and kind in ('saved', 'incoming') and index in pending_listeners:
                    pending_listeners[index]()
                return result if current() else False
            except asyncio.TimeoutError:
                stop.set()
                return False
            finally:
                reply = None
                awaiting = None

    tasks = [asyncio.create_task(commands(inbox))]
    servers = []
    with ExitStack() as stack:
        try:
            bridge = None
            transport = None
            if not direct_allowed():
                try:
                    bridge = BridgeLease()
                    stack.callback(bridge.close)
                except (ValueError, OSError, TypeError, ImportError):
                    emit(type='policy')
                    return
                emit(type='bridge')
            def online():
                return (not stop.is_set() and (revoked is None or not revoked.is_set())
                        and (bridge.current() if bridge is not None else direct_allowed()))
            monitor = await started(stack, 'offline', online)
            if monitor is None:
                return
            tor, transport = await start_network(stack, online, bridge)
            if tor is None:
                if bridge and online():
                    emit(type='policy')
                return
            auth = TorClientAuthLeases(tor)
            stack.callback(auth.close)
            semaphore = asyncio.Semaphore(2)

            async def outgoing(r, ctx, peer, current, queue, channel):
                lookup = RecipientLookup()
                while current():
                    jobs = await queue.get()
                    if not await circuit(tor, current):
                        stop.set()
                        return
                    with auth.lease(r['host'], raw(r['auth'])):
                        await drain(r, ctx, peer, current, jobs, channel, lookup)

            async def drain(r, ctx, peer, current, jobs, channel, lookup):
                delay = 2
                stage = 'route'
                timings = {}
                def progress(value):
                    nonlocal stage
                    stage = value
                    timing.progress(value)
                pending = list(jobs)
                while current() and pending:
                    job = pending.pop(0)
                    if _token(job['token']) != job['hash']:
                        stop.set()
                        return
                    try:
                        async with semaphore:
                            if not current():
                                return
                            timing = timings.setdefault(job['hash'], DeliveryTiming())
                            progress('route')
                            async with lookup.pending(tor, r['host'], lambda: stage == 'route' and current(),
                                                      semaphore, repeat=True) as spare:
                                try:
                                    ident = await send_one(tor, r['host'], ctx, peer,
                                        job['token'], current=current, progress=progress, spare=spare, channel=channel)
                                finally:
                                    timing.finish(spare)
                            reused = stage == 'reused'
                            stage = 'local'
                            attempts = (spare, spare.followup) if spare.followup else (spare,)
                        if ident == job['hash'] and await confirm(r['index'], 'saved', ident, current,
                                reused=reused, timing=timing.snapshot(), refreshed=spare.refreshed,
                                descriptor=any(s.received for s in attempts), parallel=any(s.used for s in attempts),
                                recovered=any(s.won for s in attempts)):
                            timings.pop(job['hash'], None)
                            lookup.failures = 0
                            delay = 2
                            continue
                    except (TimeoutError, asyncio.TimeoutError, OSError, ValueError, RuntimeError, asyncio.IncompleteReadError):
                        pass
                    channel.close()
                    pending.append(job)
                    if current():
                        emit(type='retry', index=r['index'], reason=stage, hash=job['hash'])
                        lookup.retry(tor, r['host'], current, stage)
                        await asyncio.sleep(delay)
                        delay = min(delay*2, 30)

            async def dial(r, keys, host, ctx, peer, current, opening=None, reverse=False):
                if not await circuit(tor, current):
                    if not reverse:
                        stop.set()
                    return
                delay = 3
                lookup = RecipientLookup()
                attempts = StartupAttempt(began, opening.deadline) if reverse else None
                def seeking():
                    return current() and (not opening or not opening.busy) and (
                        not reverse or opening.available())
                if reverse:
                    await listening.wait()
                with auth.lease(host, raw(keys['auth'])):
                    while current():
                        if reverse:
                            if not opening.available() or not await attempts.wait() or not seeking():
                                return
                        elif opening:
                            await opening.idle.wait()
                        stage = 'route'
                        try:
                            async with semaphore:
                                if not seeking():
                                    if reverse:
                                        return
                                    continue
                                if reverse:
                                    emit(type='deviceProbe', index=r['index'], attempt=attempts.attempts)
                                    # Только подготовка маршрута. Медленный запрос не
                                    # должен занять всё время временной службы.
                                    sock = await asyncio.wait_for(recipient_socket(tor, host, seeking), 28)
                                else:
                                    async with lookup.pending(tor, host, seeking, semaphore) as spare:
                                        # Пока работает обратный путь, на основном
                                        # не делаем ещё одну параллельную попытку.
                                        allow = None if opening and opening.available() else spare
                                        sock = await asyncio.wait_for(recipient_socket(tor, host, seeking, allow), 70)
                                stage = 'secure'
                                try:
                                    if not seeking():
                                        sock.close()
                                        continue
                                    reader, writer = await asyncio.wait_for(asyncio.open_connection(
                                        sock=sock, ssl=ctx, server_hostname=''), 15)
                                except BaseException:
                                    sock.close()
                                    raise
                            stage = 'receipt'
                            delay = 3
                            if opening:
                                await opening.receive(reader, writer, r, peer, current, confirm, stop.set, reverse)
                            else:
                                await exchange_intro(reader, writer, r, peer, current, confirm,
                                                     lambda: r.pop('meet', None))
                        except (TimeoutError, asyncio.TimeoutError, OSError, ValueError, RuntimeError, asyncio.IncompleteReadError):
                            pass
                        if not reverse and seeking():
                            lookup.retry(tor, host, seeking, stage)
                            await asyncio.sleep(delay)
                            delay = min(delay*2, 15 if opening else 60)

            async def start_meeting(r):
                meet = r['meet']
                opening = DeviceOpening() if r.get('deviceSync') else None
                if opening:
                    stack.callback(opening.close)
                else:
                    intro_hash(meet['offer'])
                def current():
                    return 'meet' in r and online() and time.time() < r['expires'] and tor.ready()
                def closed():
                    if 'meet' in r:
                        loop.call_soon_threadsafe(stop.set)

                async def start(keys, endpoint, reverse):
                    ctx, peer = meeting_context(keys)
                    host, key, pub = endpoint
                    if not keys['listen']:
                        tasks.append(asyncio.create_task(dial(r, keys, host, ctx, peer, current, opening, reverse)))
                        return
                    owner = opening.extra if reverse else stack
                    service = PersonalOnion(tor.controller, pub, lambda h,k,a:(h,k,a)==endpoint,
                        current, (lambda:loop.call_soon_threadsafe(opening.close)) if reverse else closed,
                        offline_controller=monitor.controller, private_key=key, expected_host=host)
                    owner.callback(service.close)
                    def finish():
                        pending_listeners.pop(r['index'], None)
                        r.pop('meet', None)
                        server.close()
                        service.close()
                    async def accept(reader, writer):
                        try:
                            if not current():
                                writer.close()
                                return
                            if opening:
                                await opening.receive(reader, writer, r, peer, current, confirm, stop.set, reverse)
                            else:
                                await exchange_intro(reader, writer, r, peer, current, confirm, finish)
                        except (TimeoutError, asyncio.TimeoutError, OSError, ValueError, RuntimeError, asyncio.IncompleteReadError):
                            pass
                    server = await asyncio.start_server(accept, sock=service.listener.dup(),
                        ssl=ctx, ssl_handshake_timeout=15, backlog=2 if reverse else 4)
                    owner.callback(server.close)
                    if reverse:
                        def expire():
                            server.close()
                            if not opening.using_extra:
                                opening.close()
                        owner.callback(loop.call_later(max(0,opening.deadline-time.monotonic()), expire).cancel)
                        if opening.finished:
                            opening.close()
                    else:
                        if not opening:
                            pending_listeners[r['index']] = finish
                        servers.append(server)

                main = meeting_endpoint(monitor.controller, meet)
                await start(meet, main, False)
                if opening and 'startup' in meet:
                    keys = dict(meet['startup'], listen=not meet['listen'])
                    other = meeting_endpoint(monitor.controller, keys)
                    if other[0]==main[0] or other[2]==main[2] or keys['server']==meet['server'] or keys['client']==meet['client']:
                        raise ValueError()
                    try:
                        await start(keys, other, True)
                    except (ValueError, RuntimeError, OSError):
                        opening.close()
                elif opening:
                    opening.close()

            async def start_route(r):
                peer = raw(r['cert'])
                local = r['local']
                srv, client = contexts(local, peer, ratings=True)
                def current():
                    return online() and time.time() < r['expires'] and tor.ready()
                if not current():
                    raise RuntimeError()
                service = PersonalOnion(tor.controller, auth_key(local['auth']),
                    lambda h, k, a: h == local['host'] and k.decode('ascii') == local['key'] and a == auth_key(local['auth']),
                    current, lambda: loop.call_soon_threadsafe(stop.set), offline_controller=monitor.controller,
                    private_key=local['key'].encode('ascii'), expected_host=local['host'])
                stack.callback(service.close)
                async def save(ident, token):
                    return await confirm(r['index'], 'incoming', ident, current, token=token)
                channel = DeliveryChannel((tor, r['host'], client, peer, current), save)
                stack.callback(channel.close)
                share = None
                if r.get('showcase'):
                    srv.set_alpn_protocols([ATTACHMENTS, RECEIPTS, STREAMS, PROGRESSIVE, FOLLOW, NEIGHBORS, BALANCE, HEALING, STRIPES, STANDBY, DISTRIBUTION, REPLICAS, SHOWCASE, DUPLEX, SERIES, PROTOCOL])
                    _, ctx = contexts(local, peer)
                    ctx.set_alpn_protocols([ATTACHMENTS, RECEIPTS, STREAMS, PROGRESSIVE, FOLLOW, NEIGHBORS, BALANCE, HEALING, STRIPES, STANDBY, DISTRIBUTION, REPLICAS, SHOWCASE])
                    catalog = Showcase(tor, auth, r, peer, ctx, current, spares, distribution)
                    stack.callback(catalog.drop_offer_channel)
                    stack.callback(catalog.cancel_receipt)
                    stack.callback(catalog.drop_commit)
                    catalogs[r['index']] = catalog
                    tasks.append(asyncio.create_task(catalog.poll(confirm, polls)))
                    async def share(reader, writer, protocol):
                        receipt=None
                        warm=protocol==ATTACHMENTS
                        if warm or protocol==RECEIPTS:
                            protocol=STREAMS
                            async def receipt(cid,group,offer,token):
                                return await catalog.verify_receipt(confirm,cid,group,offer,token)
                        planner = distribution if protocol in (DISTRIBUTION, STANDBY, STRIPES, HEALING, BALANCE, NEIGHBORS, FOLLOW, PROGRESSIVE, STREAMS) and 'group' in r else None
                        delivered=await asyncio.wait_for(serve_showcase(reader, writer, r['showcase'], current, sends,
                            protocol != SHOWCASE, planner, (r.get('group'), r['index']), protocol in (STANDBY, STRIPES, HEALING, BALANCE, NEIGHBORS, FOLLOW, PROGRESSIVE, STREAMS),
                            local['tls'] if protocol in (STRIPES, HEALING, BALANCE, NEIGHBORS, FOLLOW, PROGRESSIVE, STREAMS) else None, protocol in (HEALING, BALANCE, NEIGHBORS, FOLLOW, PROGRESSIVE, STREAMS), protocol in (BALANCE, NEIGHBORS, FOLLOW, PROGRESSIVE, STREAMS), protocol in (NEIGHBORS,FOLLOW,PROGRESSIVE,STREAMS), protocol in (FOLLOW,PROGRESSIVE,STREAMS), protocol in (PROGRESSIVE,STREAMS), protocol==STREAMS,receipt,not catalog.card_verified,r.get("attachmentPeer"),warm), 110)
                        if delivered and planner and current():catalog.expect_copy(*delivered)
                servers.append(await serve_onion_listener(service.listener.dup(), srv, peer, current=current,
                                                           save_verified=save, channel=channel, showcase=share))
                queue = asyncio.Queue(maxsize=1)
                if r['index'] in lanes:
                    raise ValueError()
                lanes[r['index']] = (queue, current)
                if r['jobs']:
                    queue.put_nowait(r['jobs'])
                tasks.append(asyncio.create_task(outgoing(r, client, peer, current, queue, channel)))

            for route in routes:
                if 'host' in route:
                    await start_route(route)
                if 'meet' in route:
                    await start_meeting(route)
            emit(type='listening', transport=transport)
            listening.set()
            if traffic.window:
                async def monitor_resources():
                    while not stop.is_set():
                        if await traffic.window.probe():
                            emit(type="resources",data=traffic.window.resources.report())
                        await asyncio.sleep(5)
                tasks.append(asyncio.create_task(monitor_resources()))
            while online() and tor.ready():
                if any(time.time() >= r['expires'] for r in routes):
                    break
                if any(t.done() and not t.cancelled() and t.exception() for t in tasks):
                    break
                await asyncio.sleep(.2)
        except (OSError,ValueError):
            # Владелец мог закрыть ввод, пока Tor ещё запускался. В этом
            # случае дождёмся освобождения ресурсов в ExitStack. Ошибка
            # самой очистки по-прежнему завершит процесс с ненулевым кодом.
            if revoked is None or not revoked.is_set():
                raise
        finally:
            if bridge and not stop.is_set() and not bridge.current():
                emit(type='policy')
            stop.set()
            listening.set()
            for s in servers:
                s.close()
            tasks.extend(downloads.values())
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            pipe.close()
    emit(type='closed')


if __name__ == '__main__':
    os.umask(0o077)
    try:
        if sys.argv[1:] == ['create']:
            asyncio.run(generate())
        elif sys.argv[1:] == ['serve']:
            asyncio.run(serve())
        else:
            raise ValueError()
    except Exception:
        sys.exit(1)
