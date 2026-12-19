"""Изолированное основание для анонимной репутации через Tor.

Владелец обязан предоставить
независимо проверенные персональные сертификаты обоих анонимных устройств,
onion-адрес адресата и проверку текущих подписанных карточек. Устройство не
должно выдавать адрес или сертификат через быстрый профиль. Приёмник отвечает
успехом только после callback, который проверяет подпись и атомарно сохраняет
документ; сам транспорт подписи AltNet не проверяет.
"""
import asyncio
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import struct
import time

from contact_sync import Mailbox
from site_onion import onion_address

MAX_TOKEN = 60000
MAX_FRAME = 65536
# SQLite signed INTEGER maximum: outbound messages have no automatic expiry.
# The fixed queue limit bounds storage; callers must surface a full queue.
PERSIST_UNTIL = (1 << 63) - 1
PROTOCOL = 'altnet-anon-reputation/1'
SHOWCASE = 'altnet-anon-showcase/1'
REPLICAS = 'altnet-anon-showcase/2'
DISTRIBUTION = 'altnet-anon-showcase/3'
STANDBY = 'altnet-anon-showcase/4'
STRIPES = 'altnet-anon-showcase/5'
HEALING = 'altnet-anon-showcase/6'
BALANCE = 'altnet-anon-showcase/7'
NEIGHBORS = 'altnet-anon-showcase/8'
FOLLOW = 'altnet-anon-showcase/9'
PROGRESSIVE = 'altnet-anon-showcase/10'
STREAMS = 'altnet-anon-showcase/11'
RECEIPTS = 'altnet-anon-showcase/12'
ATTACHMENTS = 'altnet-anon-showcase/13'
SERIES = 'altnet-anon-reputation/2'
DUPLEX = 'altnet-anon-reputation/3'
MAX_SERIES = 4
IDLE_SECONDS = 15
SOCKS_MAGIC = b'<torS0X>0'
ID = re.compile(r'^[a-f0-9]{64}$')


def allowed_proxies():
    if os.name == 'nt':
        return ()
    # Совпадает с путями Tor и управляемой службы мостов приложения.
    return (Path('/run/tor/socks'), Path('/run/user') / str(os.getuid()) / 'altnet-bridges/socks')


def _check(test):
    if not test:
        raise ValueError('Недопустимый анонимный обмен')


def _token(token):
    # V2 передаётся только целым графом: принимающий callback обязан проверить
    # каждую подпись и карточку и сохранить всю историю до подтверждения.
    # Отдельное событие v2 не содержит необходимых родителей и запрещено.
    _check(isinstance(token, str) and re.fullmatch(
        r'alt://(?:reputation/v1|reputation-graph/v2|community/v1)/[A-Za-z0-9_-]+', token) is not None)
    encoded = token.encode('utf-8')
    _check(0 < len(encoded) <= MAX_TOKEN)
    return hashlib.sha256(encoded).hexdigest()


class Outbox:
    """Зашифрованная очередь; удаление разрешено только после проверенного ACK.

    Идентификатор получателя в открытом виде на диске не хранится. Путь и ключ
    должны относиться только к анонимному профилю и исчезать из памяти при его
    блокировке. Размер очереди ограничен, переполнение выдаёт ошибку; до
    успешного подтверждения или явной отмены сообщения не истекают.
    """
    def __init__(self, path, key):
        _check(isinstance(key, bytes) and len(key) == 32)
        self.mail = Mailbox(path, key)

    def close(self):
        self.mail.db.close()

    def queue(self, recipient, token, *, now=None):
        _check(isinstance(recipient, str) and ID.fullmatch(recipient))
        ident = _token(token)
        now = int(time.time()) if now is None else now
        _check(type(now) is int and now >= 0)
        self.mail.put('anon-rep-out', '', recipient + ':' + ident,
                      {'recipient': recipient, 'id': ident, 'token': token}, PERSIST_UNTIL, quota=128)
        return ident

    def pending(self, recipient):
        _check(isinstance(recipient, str) and ID.fullmatch(recipient))
        rows = [value for _, _, value in self.mail.rows('anon-rep-out') if value.get('recipient') == recipient]
        for row in rows:
            _check(set(row) == {'recipient', 'id', 'token'} and row['id'] == _token(row['token']))
        return rows

    def acknowledged(self, recipient, ident):
        _check(isinstance(recipient, str) and ID.fullmatch(recipient) and isinstance(ident, str) and ID.fullmatch(ident))
        self.mail.remove('anon-rep-out', recipient + ':' + ident)

    def cancel(self, recipient, ident):
        """Удаляет ожидающую запись; отправленные байты отозвать нельзя."""
        self.acknowledged(recipient, ident)


def _context(ctx, server):
    _check(isinstance(ctx, ssl.SSLContext) and ctx.verify_mode == ssl.CERT_REQUIRED and
           ctx.minimum_version == ssl.TLSVersion.TLSv1_3 and ctx.maximum_version == ssl.TLSVersion.TLSv1_3)
    _check(ctx.protocol == (ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT))
    if not server:
        # Обычный hostname сертификата намеренно не используется: сравнение
        # полного DER выполняется сразу после TLS и до любых данных приложения.
        _check(not ctx.check_hostname)


def _pin(writer, expected_der, *, series=False, duplex=False, showcase=False):
    _check(isinstance(expected_der, bytes) and 128 <= len(expected_der) <= 8192)
    tls = writer.get_extra_info('ssl_object')
    peer = tls.getpeercert(binary_form=True) if tls else None
    _check(peer is not None and hmac.compare_digest(peer, expected_der) and tls.version() == 'TLSv1.3')
    protocol = tls.selected_alpn_protocol()
    _check(protocol == PROTOCOL or (series and protocol == SERIES) or (duplex and protocol == DUPLEX)
           or (showcase and protocol in (SHOWCASE, REPLICAS, DISTRIBUTION, STANDBY, STRIPES, HEALING, BALANCE, NEIGHBORS, FOLLOW, PROGRESSIVE, STREAMS, RECEIPTS, ATTACHMENTS)))
    return protocol


async def _write(writer, value):
    data = json.dumps(value, ensure_ascii=True, separators=(',', ':')).encode('ascii')
    _check(len(data) <= MAX_FRAME)
    writer.write(struct.pack('!I', len(data)) + data)
    await asyncio.wait_for(writer.drain(), 10)


async def _read(reader, *, header_timeout=20):
    size = struct.unpack('!I', await asyncio.wait_for(reader.readexactly(4), header_timeout))[0]
    _check(1 <= size <= MAX_FRAME)
    raw = await asyncio.wait_for(reader.readexactly(size), 20)
    def pairs(items):
        result = {}
        for key, value in items:
            _check(key not in result)
            result[key] = value
        return result
    return json.loads(raw.decode('ascii'), object_pairs_hook=pairs)


class RouteUnavailable(ValueError):
    """Tor ответил, но путь к узлу сейчас не установлен."""


async def tor_socket(proxy, host):
    """SOCKS5 через локальный сокет Tor. Разрешение имени только внутри Tor.

    Нет DNS, TCP-подключений к адресу назначения и обходного маршрута.
    `proxy` — владелец выделенной Tor-сессии либо разрешённый Unix-сокет
    прежнего экспериментального теста. Для клиентской авторизации нельзя
    менять состояние системного Tor; она требует выделенного владельца.
    Каждый вызов имеет новый параметр изоляции потока.
    """
    from anonymous_tor_session import PrivateTorSession
    host = onion_address(host)
    # Не принимать подкласс: он может подменить socks/ready и направить поток
    # к чужому Unix-сокету под видом принадлежащей приложению сессии.
    owned = proxy if type(proxy) is PrivateTorSession else None
    raw = sock = None
    if os.name == 'nt':
        _check(owned is not None)
        # Один дескриптор от проверки владельца до TLS. Закрытие транспорта
        # Proactor после dup() может закрыть обе стороны соединения.
        loop = asyncio.get_running_loop()
        raw = owned.connect()
        async def send(data):
            await loop.sock_sendall(raw, data)
        async def read(n):
            data = bytearray()
            while len(data) < n:
                part = await loop.sock_recv(raw, n-len(data))
                _check(bool(part))
                data.extend(part)
            return bytes(data)
    elif owned:
        path = owned.socks
    else:
        # Подкласс Path также может подменить сравнение или преобразование в
        # строку; разрешены только конкретные штатные объекты pathlib.
        _check(type(proxy) is type(Path()) and proxy in allowed_proxies())
        path = proxy
    if os.name != 'nt':
        reader, writer = await asyncio.wait_for(asyncio.open_unix_connection(str(path)), 10)
        read = reader.readexactly
        async def send(data):
            writer.write(data)
            await writer.drain()
    try:
        if raw is not None:
            raw.setblocking(False)
        _check(owned is None or owned.ready())
        await asyncio.wait_for(send(b'\x05\x01\x02'), 10)
        _check(await asyncio.wait_for(read(2), 10) == b'\x05\x02')
        isolation = secrets.token_hex(32).encode('ascii')
        await asyncio.wait_for(send(b'\x01' + bytes([len(SOCKS_MAGIC)]) + SOCKS_MAGIC + bytes([len(isolation)]) + isolation), 10)
        _check(await asyncio.wait_for(read(2), 10) == b'\x01\x00')
        name = host.encode('ascii')
        await asyncio.wait_for(send(b'\x05\x01\x00\x03' + bytes([len(name)]) + name + (443).to_bytes(2, 'big')), 10)
        reply = await asyncio.wait_for(read(4), 60)
        if (reply[0] == 5 and reply[1] in (3, 4, 5, 6) and reply[2] == 0 and reply[3] in (1, 3, 4)):
            raise RouteUnavailable()
        _check(reply[:3] == b'\x05\x00\x00' and reply[3] in (1, 3, 4))
        length = (await asyncio.wait_for(read(1), 10))[0] if reply[3] == 3 else (4 if reply[3] == 1 else 16)
        _check(length > 0)
        await asyncio.wait_for(read(length + 2), 10)
        _check(owned is None or owned.ready())
        if raw is not None:
            sock, raw = raw, None
            return sock
        sock = writer.get_extra_info('socket').dup()
        sock.setblocking(False)
        return sock
    finally:
        if raw is not None:
            raw.close()
        elif os.name != 'nt':
            writer.close()
            try:
                await writer.wait_closed()
            except BaseException:
                if sock is not None:
                    sock.close()
                raise


class RouteSignal:
    """Разрешение занять свободное место только для текущего поиска."""
    def __init__(self, slots, current, *, repeat=False):
        self.slots = slots
        self.current = current
        self.ready = asyncio.Event()
        self.refreshed = False
        self.received = False
        self.used = False
        self.won = False
        self.followup = RouteSignal(slots, current) if repeat else None

    def __call__(self):
        return self.slots if self.refreshed and self.current() else None


async def recipient_socket(proxy, host, current, spare=None, *, delay=22):
    """Запасная попытка только до TLS, через тот же Tor и в пределах общей очереди."""
    if spare is None:
        return await tor_socket(proxy, host)
    opened = []
    keep = slot = None

    async def connect():
        _check(current())
        sock = await tor_socket(proxy, host)
        opened.append(sock)
        return sock

    primary = asyncio.create_task(connect())
    tasks = [primary]
    signal = spare if isinstance(spare, RouteSignal) else None
    wake = asyncio.create_task(signal.ready.wait() if signal else asyncio.sleep(delay))
    sources = {}
    try:
        try:
            while current() and not opened:
                running = [task for task in tasks if not task.done()]
                if not running:
                    break
                if len(running) == 1 and slot is not None:
                    slot.release()
                    slot = None
                done, _ = await asyncio.wait(running + ([wake] if wake else []),
                                             return_when=asyncio.FIRST_COMPLETED)
                if opened or not current():
                    break
                if wake not in done:
                    continue
                wake = None
                pool = (signal if signal else spare)()
                running = [task for task in tasks if not task.done()]
                if not running:
                    break
                if pool is None:
                    continue
                if len(running) == 2:
                    # Один повтор на этапе поиска. Никогда не закрываем основной
                    # запрос и не запускаем третий, пока не закончился запасной.
                    previous = running[-1]
                    previous.cancel()
                    await asyncio.gather(previous, return_exceptions=True)
                    if opened or not current():
                        break
                if slot is not None or not pool.locked():
                    if slot is None:
                        await pool.acquire()
                        slot = pool
                    task = asyncio.create_task(connect())
                    tasks.append(task)
                    if signal:
                        signal.used = True
                        sources[task] = signal
                if signal and signal.followup:
                    signal = signal.followup
                    wake = asyncio.create_task(signal.ready.wait())
        finally:
            cleanup = tasks + ([wake] if wake else [])
            for task in cleanup:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*cleanup, return_exceptions=True)
        _check(current())
        if not opened:
            tasks[0].result()  # Обе попытки завершились ошибкой.
            raise OSError()
        keep = opened[0]
        for task, source in sources.items():
            if not task.cancelled() and task.exception() is None and task.result() is keep:
                source.won = True
        return keep
    finally:
        if slot is not None:
            slot.release()
        for sock in opened:
            if sock is not keep:
                sock.close()


class _DuplexStream:
    """Один читатель TLS для встречных документов и квитанций одного контакта."""
    def __init__(self, channel, reader, writer, incoming):
        self.channel, self.reader, self.writer = channel, reader, writer
        self.incoming = incoming
        self.sent = self.received = 0
        self.closed = self.saving = False
        self.pending = self.timer = None
        self.expires = 0
        self.task = asyncio.create_task(self.listen())

    def current(self):
        return not self.closed and self.channel.binding[4]()

    def verify(self):
        _check(self.current() and not self.writer.is_closing())
        _check(_pin(self.writer, self.channel.binding[3], duplex=True) == DUPLEX)

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.timer:
            self.timer.cancel()
        if self.channel.streams.get(self.incoming) is self:
            del self.channel.streams[self.incoming]
        if self.pending and not self.pending[2].done():
            self.pending[2].set_result(False)
        self.writer.close()

    def idle_timer(self):
        if self.timer:
            self.timer.cancel()
            self.timer = None
        if self.closed or self.saving or self.pending:
            return
        if max(self.sent, self.received) >= MAX_SERIES:
            self.close()
            return
        self.expires = time.monotonic() + IDLE_SECONDS
        self.timer = asyncio.get_running_loop().call_later(IDLE_SECONDS, self.close)

    def reusable(self):
        if self.closed or self.pending or self.saving or not (self.sent or self.received):
            return False
        if (time.monotonic() >= self.expires or self.writer.is_closing()
                or self.reader.at_eof() or self.reader.exception()):
            self.close()
            return False
        return True

    async def send(self, ident, token):
        self.verify()
        _check(not self.pending and self.sent < MAX_SERIES and (not self.incoming or self.received))
        nonce = secrets.token_hex(16)
        ack = asyncio.get_running_loop().create_future()
        self.pending = ident, nonce, ack
        self.idle_timer()
        try:
            await _write(self.writer, {'id': ident, 'ref': nonce, 'token': token})
            _check(await asyncio.wait_for(ack, 20))
            self.sent += 1
        except BaseException:
            self.close()
            raise
        finally:
            self.pending = None
            self.idle_timer()

    async def listen(self):
        try:
            while self.current():
                # Отсчёт ожидания квитанции начинается при отправке, которая
                # может произойти в самом конце разрешённого простоя.
                frame = await _read(self.reader, header_timeout=IDLE_SECONDS+20)
                self.verify()
                _check(isinstance(frame, dict))
                if 'status' in frame:
                    _check(self.pending is not None)
                    ident, nonce, ack = self.pending
                    _check(not ack.done() and frame == {'id': ident, 'ref': nonce, 'status': 'saved'})
                    ack.set_result(True)
                    continue
                # На исходящем потоке сначала требуется ответ на первую отправку.
                _check(self.incoming or self.sent or (self.pending and self.pending[2].done()
                                                       and self.pending[2].result()))
                _check(self.received < MAX_SERIES and set(frame) == {'id','ref','token'}
                       and isinstance(frame['ref'],str) and re.fullmatch('[a-f0-9]{32}',frame['ref'])
                       and frame['id'] == _token(frame['token']))
                self.saving = True
                self.idle_timer()
                _check(await self.channel.save_verified(frame['id'],frame['token']) is True)
                self.verify()
                await _write(self.writer, {'id':frame['id'], 'ref':frame['ref'], 'status':'saved'})
                self.received += 1
                self.saving = False
                self.idle_timer()
        except (ValueError, OSError, RuntimeError, asyncio.TimeoutError, asyncio.IncompleteReadError):
            pass
        finally:
            self.close()


class DeliveryChannel:
    """Короткая серия для одного адресата. Нет фоновых пакетов и возобновления TLS."""
    def __init__(self, binding=None, save_verified=None):
        self.pending = self.timer = None
        self.binding, self.save_verified = binding, save_verified
        self.streams = {}

    def attach(self, reader, writer, incoming):
        # При одновременном наборе допустимы только один входящий и один
        # исходящий поток этой пары. Новый поток не вытесняет ожидаемую квитанцию.
        _check(incoming not in self.streams and self.binding and callable(self.save_verified))
        stream = _DuplexStream(self, reader, writer, incoming)
        self.streams[incoming] = stream
        return stream

    def close(self):
        for stream in tuple(self.streams.values()):
            stream.close()
        self.close_series()

    def close_series(self):
        if self.timer:
            self.timer.cancel()
            self.timer = None
        if self.pending:
            self.pending[2].close()
            self.pending = None

    def take(self, binding):
        if self.pending:
            previous, reader, writer, count, expires = self.pending
            if (binding == previous and time.monotonic() < expires and
                    not reader.at_eof() and not reader.exception() and not writer.is_closing()):
                self.pending = None
                self.close_series()
                return reader, writer, count
            self.close_series()
        return None

    def keep(self, binding, reader, writer, count):
        self.close_series()
        self.pending = binding, reader, writer, count, time.monotonic()+IDLE_SECONDS
        self.timer = asyncio.get_running_loop().call_later(IDLE_SECONDS, self.close_series)


async def send_one(proxy, host, context, recipient_cert, token, *, current, progress=None, spare=None, channel=None):
    """Передаёт один документ только при действующем разрешении владельца."""
    _context(context, False)
    ident = _token(token)
    from anonymous_tor_session import PrivateTorSession
    def active():
        return callable(current) and current() and (type(proxy) is not PrivateTorSession or proxy.ready())
    _check(active())
    if progress:
        progress('route')
    binding = (proxy, host, context, recipient_cert, current)
    duplex = channel is not None and channel.binding is not None
    if duplex:
        _check(channel.binding == binding and callable(channel.save_verified))
        for stream in tuple(channel.streams.values()):
            if stream.reusable():
                if progress:
                    progress('receipt')
                await stream.send(ident, token)
                _check(active())
                if progress:
                    progress('reused')
                return ident
    reusable = channel.take(binding) if channel else None
    sock = writer = None
    count = 0
    try:
        if reusable:
            reader, writer, count = reusable
        else:
            # Поздно найденный маршрут получает полный срок для TLS и квитанции.
            sock = await asyncio.wait_for(recipient_socket(proxy, host, active, spare), 85)
        if progress:
            progress('secure')
        if not reusable:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(sock=sock, ssl=context, server_hostname=''), 30)
            sock = None
        protocol = _pin(writer, recipient_cert, series=channel is not None, duplex=duplex)
        series = protocol == SERIES
        _check(not reusable or series)
        _check(active())
        if progress:
            progress('receipt')
        if protocol == DUPLEX:
            stream = channel.attach(reader, writer, False)
            writer = None
            await stream.send(ident, token)
            _check(active())
            return ident
        await _write(writer, {'id': ident, 'token': token})
        response = await _read(reader)
        _check(active() and response == {'id': ident, 'status': 'saved'})
        if series and count+1 < MAX_SERIES:
            channel.keep(binding, reader, writer, count+1)
            writer = None
        if reusable and progress:
            progress('reused')
        return ident
    finally:
        if writer:
            writer.close()
            # После проверенной квитанции медленное закрытие TLS не отменяет запись.
            try:
                await asyncio.wait_for(writer.wait_closed(), 2)
            except (OSError, asyncio.TimeoutError):
                writer.transport.abort()
        elif sock is not None:
            sock.close()


async def receive_one(reader, writer, sender_cert, *, current, save_verified, channel=None, showcase=None):
    """Использовать только с персональным onion-listener и взаимным TLS 1.3.

    save_verified должен проверить anon-карточку и подпись оценки, устойчиво
    сохранить результат и вернуть True. При ошибке подтверждение не уходит.
    """
    try:
        _check(callable(current) and current() and callable(save_verified))
        protocol = _pin(writer, sender_cert, series=True, duplex=channel is not None, showcase=showcase is not None)
        if protocol in (SHOWCASE, REPLICAS, DISTRIBUTION, STANDBY, STRIPES, HEALING, BALANCE, NEIGHBORS, FOLLOW, PROGRESSIVE, STREAMS, RECEIPTS, ATTACHMENTS):
            await showcase(reader, writer, protocol)
            return
        if protocol == DUPLEX:
            _check(channel.binding[3:] == (sender_cert,current) and channel.save_verified is save_verified)
            await channel.attach(reader, writer, True).task
            return
        for _ in range(MAX_SERIES if protocol == SERIES else 1):
            _check(current())
            message = await _read(reader)
            _check(isinstance(message, dict) and set(message) == {'id', 'token'} and
                   isinstance(message['id'], str) and ID.fullmatch(message['id']) and
                   message['id'] == _token(message['token']))
            _check(current() and await save_verified(message['id'], message['token']) is True and current())
            await _write(writer, {'id': message['id'], 'status': 'saved'})
    finally:
        writer.close()
        await writer.wait_closed()


async def serve_onion_listener(listener, context, sender_cert, *, current, save_verified, channel=None, showcase=None):
    """Принимает только локальный сокет, уже выданный onion-брокером.

    Закрытие возвращённого сервера при блокировке профиля обязательно; функция
    не публикует onion и не создаёт слушатель на сетевом интерфейсе.
    """
    _context(context, True)
    _check(isinstance(listener, socket.socket) and listener.family == socket.AF_INET and
           listener.type & socket.SOCK_STREAM and listener.getsockname()[0] == '127.0.0.1' and
           callable(current) and current() and callable(save_verified))
    listener.setblocking(False)
    async def connected(reader, writer):
        try:
            await receive_one(reader, writer, sender_cert, current=current, save_verified=save_verified,
                              channel=channel, showcase=showcase)
        except Exception:
            # Не выводить адреса, сертификаты и содержимое документов в журналы.
            pass
    return await asyncio.start_server(connected, sock=listener, ssl=context, ssl_handshake_timeout=15)


async def flush_one(box, recipient, proxy, host, context, recipient_cert, *, current):
    """Повторяет одну ожидающую отправку; при отказе очередь не меняется."""
    rows = box.pending(recipient)
    if not rows:
        return None
    row = rows[-1]
    ident = await send_one(proxy, host, context, recipient_cert, row['token'], current=current)
    _check(current() and ident == row['id'])
    box.acknowledged(recipient, ident)
    return ident
