"""Локальное разрешение на мост для отдельного Tor анонимной репутации."""
import asyncio
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import stat
import struct
import tempfile
import threading
import time

from bridge_tor import BootstrapProgress, inspect

STATE = Path.home()/'.local/share/altnet/bridge-client'
CONTROL = Path('/run/user')/str(os.getuid())/'altnet-bridges/control' if hasattr(os,'getuid') else None
BUNDLED = Path(__file__).resolve().parent.parent/'TorBrowser/Tor/PluggableTransports/lyrebird'
SESSION = re.compile(r'session-[a-zA-Z0-9_-]{8}')


def direct_allowed():
    if CONTROL is None:
        return False
    for path in (STATE/'enabled', CONTROL):
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        except OSError:
            return False
        return False
    return True


def _check(ok):
    if not ok:
        raise ValueError('Нет подтверждённого моста для почтового ящика')


def _digest(lines):
    return hashlib.sha256('\n'.join(lines).encode('ascii')).hexdigest()


def _selected(manager, instance, epoch):
    if (manager.stop.is_set() or manager.paused or manager.epoch != epoch or not instance
            or manager.active is not instance or not manager.active_port or manager.misses
            or instance.process.poll() is not None or not manager.health.ready):
        return ()
    return tuple(i for i, line in enumerate(instance.lines) if line.split()[2].upper() in manager.health.hops)


async def watch(manager, reader, writer):
    """Только идентификатор сеанса и номера проверенных строк. Ни ключей, ни строк мостов."""
    # Согласуем начало со сменой маршрута. Ожидание занятого диспетчера
    # не должно остановить отметки уже подключённых клиентов.
    deadline = time.monotonic() + 2
    while not manager.lock.acquire(blocking=False):
        if time.monotonic() >= deadline:
            return
        await asyncio.sleep(.05)
    try:
        instance, epoch = manager.active, manager.epoch
        slots = _selected(manager, instance, epoch)
        if not slots:
            return
        manager.mailbox_readers += 1
    finally:
        manager.lock.release()
    try:
        await _watch_selected(manager, reader, writer, instance, epoch, slots)
    finally:
        # Все подписки меняются в одном цикле asyncio, без ожидания ввода-вывода.
        manager.mailbox_readers -= 1


async def _watch_selected(manager, reader, writer, instance, epoch, slots):
    lines = [instance.lines[i] for i in slots]
    header = dict(session=instance.directory.name, slots=slots, digest=_digest(lines))
    writer.write(json.dumps(header).encode('ascii') + b'\n')
    await writer.drain()
    heartbeat = time.monotonic() + 1
    # Новые подтверждённые мосты не прерывают работающий сеанс.
    # Потеря хотя бы одного из выданных мостов отзывает разрешение.
    while set(slots).issubset(_selected(manager, instance, epoch)):
        try:
            await asyncio.wait_for(reader.read(1), .2)
            return
        except asyncio.TimeoutError:
            if time.monotonic() >= heartbeat:
                writer.write(b'.')
                await asyncio.wait_for(writer.drain(), 1)
                heartbeat = time.monotonic() + 1


def _read_private(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, 'rb') as f:
        meta = os.fstat(fd)
        _check(stat.S_ISREG(meta.st_mode) and meta.st_uid == os.getuid() and meta.st_nlink == 1
               and not meta.st_mode & 0o077 and meta.st_size <= limit)
        data = f.read(limit+1)
        _check(len(data) == meta.st_size)
        return data


def _directory(path):
    meta = path.lstat()
    _check(stat.S_ISDIR(meta.st_mode) and meta.st_uid == os.getuid() and not meta.st_mode & 0o077)


# В копию попадают только данные публичного каталога. Не переносить state,
# сведения о входных узлах, ключи, настройки, cookie или описания onion-служб.
_PUBLIC_FILES = (('cached-certs',1), ('cached-microdesc-consensus',8),
                 ('cached-microdescs',16), ('cached-microdescs.new',8))
_MIB = 1024**2
_HEAD = struct.Struct('!4sQ4I32s')
_UNAVAILABLE = (OSError, ValueError, OverflowError, RuntimeError, struct.error)


def _valid_directory(parts, now):
    _check(parts[0] and parts[1] and (parts[2] or parts[3]))
    for data, (_, limit) in zip(parts, _PUBLIC_FILES):
        _check(len(data) <= limit*_MIB)
    def stamp(field):
        hit = re.search(rb'(?m)^'+field+rb' ([0-9-]{10} [0-9:]{8})$', parts[1][:4096])
        _check(hit)
        return datetime.strptime(hit[1].decode('ascii'), '%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc).timestamp()
    _check(stamp(b'valid-after') <= now < stamp(b'valid-until'))


class DirectDirectory:
    """Один снимок в tmpfs для Tor без моста. Ошибка не меняет сетевую политику."""
    def __init__(self, allowed):
        self.allowed = allowed
        self.restored = False
        self.attempted = False

    def _path(self):
        _check(self.allowed() and direct_allowed())
        home = Path.home().resolve(strict=True)
        runtime = Path('/run/user')/str(os.getuid())
        if home.is_relative_to('/dev/shm'):
            runtime = home
        _check(runtime.resolve(strict=True) == runtime)
        _directory(runtime)
        # Не создавать постоянный кэш при нестандартной разметке /run.
        mount = str(runtime)
        while not os.path.ismount(mount):
            mount = os.path.dirname(mount)
        with open('/proc/self/mountinfo', 'rb') as f:
            _check(any(line.split()[4] == os.fsencode(mount) and b' - tmpfs ' in line for line in f))
        return runtime/'altnet-mail-directory-v1.bin'

    def restore(self, target):
        created = []
        try:
            path = self._path()
            _directory(target)
            blob = _read_private(path, _HEAD.size+33*_MIB)
            magic, saved, *sizes, digest = _HEAD.unpack_from(blob)
            now = int(time.time())
            _check(magic == b'AMD1' and 0 <= now-saved < 10800 and _HEAD.size+sum(sizes) == len(blob))
            data = memoryview(blob)[_HEAD.size:]
            _check(hashlib.sha256(data).digest() == digest)
            parts = []
            offset = 0
            for size, (_, limit) in zip(sizes, _PUBLIC_FILES):
                _check(size <= limit*_MIB)
                parts.append(bytes(data[offset:offset+size]))
                offset += size
            _valid_directory(parts, now)
            # Сам Tor проверяет подписи и применимость данных перед подключением.
            for part, (name, _) in zip(parts, _PUBLIC_FILES):
                if part:
                    _check(self.allowed() and direct_allowed())
                    dest = target/name
                    fd = os.open(dest, os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_CLOEXEC, 0o600)
                    created.append(dest)
                    with os.fdopen(fd, 'wb') as f:
                        f.write(part)
            self.restored = True
        except _UNAVAILABLE:
            for dest in created:
                dest.unlink(missing_ok=True)
        return self.restored

    def publish(self, source):
        # Только после подтверждения цепочки. Не продлеваем срок старой копии.
        if self.attempted or self.restored:
            return False
        self.attempted = True
        tmp = None
        try:
            path = self._path()
            _directory(source)
            parts = []
            digest = hashlib.sha256()
            for name, limit in _PUBLIC_FILES:
                try:
                    part = _read_private(source/name, limit*_MIB)
                except FileNotFoundError:
                    part = b''
                parts.append(part)
                digest.update(part)
            now = int(time.time())
            _valid_directory(parts, now)
            header = _HEAD.pack(b'AMD1', now, *(len(p) for p in parts), digest.digest())
            # Не вытеснять рабочую сессию из tmpfs при нехватке памяти.
            space = os.statvfs(path.parent)
            _check(space.f_bavail*space.f_frsize >= 32*_MIB+sum(map(len, parts)))
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.altnet-public-', delete=False) as f:
                tmp = Path(f.name)
                f.write(header)
                for part in parts:
                    f.write(part)
            try:
                meta = path.lstat()
                _check(stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1 and
                       meta.st_uid == os.getuid() and not meta.st_mode & 0o077)
                with path.open('rb') as old:
                    _check(old.read(4) == b'AMD1')
            except FileNotFoundError:
                pass
            _check(self._path() == path)
            os.replace(tmp, path)
            tmp = None
            return True
        except _UNAVAILABLE:
            return False
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)


def _identity(path):
    meta = path.lstat()
    _check(meta.st_uid == os.getuid())
    return meta.st_dev, meta.st_ino, meta.st_ctime_ns


def _load(header):
    _check(isinstance(header, dict) and set(header)=={'session','slots','digest'}
           and isinstance(header['session'], str) and SESSION.fullmatch(header['session']))
    slots = header['slots']
    _check(isinstance(slots, list) and 1 <= len(slots) <= 16 and
           all(type(i) is int and 0 <= i < 256 for i in slots) and slots == sorted(set(slots)))
    directory = STATE/header['session']
    _directory(directory)
    content = _read_private(directory/'torrc', 256*1024).decode('ascii')
    values = [line[7:] for line in content.split('\n') if line.startswith('Bridge ')]
    _check(slots[-1] < len(values))
    lines = [values[i] for i in slots]
    _check(header['digest'] == _digest(lines))
    from bridge_manager import manual_bridge
    for line in lines:
        _check(0 < len(line) <= 4096 and line.isascii() and line.isprintable()
               and not any(c in line for c in ('"', "'", '\\', '#')))
        if line.startswith('snowflake '):
            # Менеджер берёт Snowflake только из подписанного каталога.
            _check(re.fullmatch(r'snowflake [^ ]+ [a-fA-F0-9]{40} .+', line))
        else:
            _check(manual_bridge(line) == line)
    return tuple(lines)


def _plugin(transports):
    candidate = BUNDLED
    if not os.access(candidate, os.X_OK):
        if transports == ['obfs4']:
            candidate = Path('/usr/bin/obfs4proxy')
        elif transports == ['snowflake']:
            candidate = Path('/usr/bin/snowflake-client')
        else:
            raise ValueError('Нет транспорта Tor')
    path = candidate.resolve(strict=True)
    meta = path.stat()
    _check(meta.st_uid == 0 and stat.S_ISREG(meta.st_mode) and not meta.st_mode & 0o022 and
           os.access(path, os.X_OK) and re.fullmatch(r'/[a-zA-Z0-9_./-]+', str(path)))
    return path


class BridgeLease:
    def __init__(self):
        _check(CONTROL is not None)
        _directory(STATE)
        _directory(CONTROL.parent)
        _check(stat.S_ISSOCK(CONTROL.lstat().st_mode))
        self._identity = (_identity(STATE/'enabled'), _identity(CONTROL))
        _check(_read_private(STATE/'enabled', 128).strip() == b'true')
        self._lock = threading.Lock()
        self._boot = BootstrapProgress()
        self._sock = socket.socket(socket.AF_UNIX)
        try:
            self._sock.settimeout(3)
            self._sock.connect(str(CONTROL))
            _check(struct.unpack('3i',self._sock.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1]==os.getuid())
            self._sock.sendall(b'["mailbox-watch",null]\n')
            with self._sock.makefile('rb', buffering=0) as stream:
                raw = stream.readline(1025)
            _check(raw.endswith(b'\n') and len(raw)<=1024)
            header = json.loads(raw)
            self._lines = _load(header)
            self._directory = STATE/header['session']
            self._sock.setblocking(False)
            self._until = time.monotonic()+4
            _check(self.current())
        except BaseException:
            self.close()
            raise

    def close(self):
        with self._lock:
            self._sock.close()
            self._lines = ()
            self._until = 0

    def current(self):
        with self._lock:
            try:
                now = time.monotonic()
                if now >= self._until or self._identity != (_identity(STATE/'enabled'), _identity(CONTROL)):
                    self._until = 0
                    return False
                # До истечения разрешения служба успевает прислать не более четырёх отметок.
                for _ in range(5):
                    data = self._sock.recv(8)
                    if not data or len(data)>4 or data != b'.'*len(data):
                        self._until = 0
                        return False
                    self._until = now+4
                self._until = 0
                return False
            except BlockingIOError:
                return True
            except OSError:
                self._until = 0
                return False

    def config(self):
        _check(self.current() and self._lines)
        kinds = list(dict.fromkeys(line.split()[0] for line in self._lines))
        plugin = _plugin(kinds)
        return ['UseBridges 1', 'ClientTransportPlugin '+','.join(kinds)+' exec '+str(plugin),
                *['Bridge '+line for line in self._lines]]

    def seed_directory(self, target):
        """Одноразовая копия данных публичного каталога. У каждого Tor свой каталог и свои ключи."""
        _check(self.current())
        self._boot = BootstrapProgress()
        source = self._directory/'data'
        try:
            _directory(self._directory)
            _directory(source)
        except (OSError,ValueError):
            return
        # Не копируем state, адреса служб, ключи, настройки и данные транспортов.
        # Tor сам проверяет актуальность каталога. При отсутствии файлов
        # остаётся штатная загрузка через тот же мост.
        for name,limit in _PUBLIC_FILES:
            try:
                data = _read_private(source/name,limit*1024*1024)
            except (OSError,ValueError):
                continue
            _check(self.current())
            fd = os.open(target/name,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_CLOEXEC,0o600)
            with os.fdopen(fd,'wb') as out:
                out.write(data)

    def confirmed(self, stream):
        health = inspect(stream)
        self._boot.observe(health, time.monotonic())
        if not (health.bridges_enabled and health.established and health.ready and self.current()):
            return None
        return next((line.split()[0] for line in self._lines if line.split()[2].upper() in health.hops), None)

    def bootstrap_stalled(self):
        return self._boot.stalled and self.current()
