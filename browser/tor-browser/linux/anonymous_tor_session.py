"""Выделенный процесс Tor. Системный Tor и служба выбора мостов не получают
ключи почтового ящика. Владелец синхронно вызывает terminate() при блокировке.
"""
from contextlib import contextmanager
import os
from pathlib import Path
import select
import shutil
import socket
import stat
import subprocess
import tempfile
import threading
import time

from bridge_tor import command

_CONTROL_START_DEADLINE = 20


class PrivateTorSession:
    """Владеет ровно одним процессом Tor, control и SOCKS в приватном tmpfs.

    offline создаёт локальные ключи без сети. direct требует разрешения
    владельца. bridge требует непрерывного разрешения от менеджера мостов.
    """
    def __init__(self, *, mode, current, policy_current, tor='/usr/bin/tor', bridge=None):
        if mode not in ('offline','direct','bridge') or not callable(current) or not callable(policy_current):
            raise ValueError('Неподдерживаемая политика отдельного Tor')
        if mode == 'bridge':
            from mailbox_bridge import BridgeLease
            if type(bridge) is not BridgeLease or not bridge.current():
                raise ValueError('Служба не подтвердила мост')
        elif bridge is not None:
            raise ValueError('Нельзя изменить режим моста')
        if tor != '/usr/bin/tor' or not Path(tor).is_file() or not os.access(tor, os.X_OK):
            raise ValueError('Не найден системный исполняемый Tor')
        if not current() or not policy_current(mode):
            raise ValueError('Профиль или политика Tor недоступны')
        parent = Path('/dev/shm')
        if not parent.is_dir() or parent.is_symlink():
            raise ValueError('Нет временного защищённого хранилища')
        self._root = Path(tempfile.mkdtemp(prefix='altnet-private-tor-', dir=parent))
        os.chmod(self._root, 0o700)
        self._guard = threading.RLock()
        self._closed = False
        self._terminated = False
        self._current = current
        self._policy_current = policy_current
        self._mode = mode
        self._bridge = bridge
        self._public_directory = None
        self._proc = None
        self._watcher = None
        self._ownership = None
        self._owned = threading.Event()
        self._control_deadline = time.monotonic() + _CONTROL_START_DEADLINE
        try:
            data = self._root / 'data'
            data.mkdir(mode=0o700)
            self._socks = self._root / 'socks'
            self._control = self._root / 'control'
            self._cookie = self._root / 'cookie'
            config = self._root / 'torrc'
            lines = ['ClientOnly 1', 'SafeLogging 1', 'AvoidDiskWrites 1', 'Log err stderr',
                     'DataDirectory ' + str(data),
                     'SocksPort unix:' + str(self._socks) + ' IsolateSOCKSAuth OnionTrafficOnly ExtendedErrors',
                     'ControlSocket ' + str(self._control), 'CookieAuthentication 1',
                     'CookieAuthFile ' + str(self._cookie),
                     'DisableNetwork ' + ('0' if mode == 'direct' else '1'),
                     '__OwningControllerProcess ' + str(os.getpid())]
            if bridge:
                lines.extend(bridge.config())
                bridge.seed_directory(data)
            elif mode == 'direct':
                # Никогда не загружаем этот снимок в offline или в Tor с мостом.
                try:
                    from mailbox_bridge import DirectDirectory
                except ImportError:
                    pass  # Минимальная автономная поставка без кэша.
                else:
                    self._public_directory = DirectDirectory(self._active)
                    self._public_directory.restore(data)
                if not self._active():
                    raise ValueError('Политика Tor изменилась')
            fd = os.open(config, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, 'w', encoding='ascii') as out:
                out.write('\n'.join(lines) + '\n')
            if not self._active():
                raise ValueError('Профиль или политика Tor изменились')
            self._proc = subprocess.Popen([tor, '--defaults-torrc', '/dev/null', '-f', str(config)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env={'PATH':'/usr/bin:/bin', 'HOME':str(self._root), 'TMPDIR':str(self._root), 'LANG':'C'},
                close_fds=True)
            self._watcher = threading.Thread(target=self._watch, daemon=True, name='altnet-private-tor')
            self._watcher.start()
        except BaseException:
            self.terminate()
            raise RuntimeError('Не удалось создать отдельную сессию Tor') from None

    def take_directory_writer(self):
        # Один писатель на весь сеанс, независимо от количества адресатов.
        with self._guard:
            copy, self._public_directory = self._public_directory, None
        if copy and not copy.restored:
            return lambda: copy.publish(self._root/'data')

    def _active(self):
        try:
            return bool(self._current()) and bool(self._policy_current(self._mode)) and (
                self._bridge is None or self._bridge.current())
        except Exception:
            return False

    def _watch(self):
        # Любой неожиданный выход наблюдателя должен закрыть принадлежащий Tor.
        # Иначе процесс остался бы работающим без контроля политики профиля.
        try:
            self._watch_loop()
        except BaseException:
            pass
        finally:
            try:
                self.terminate()
            except Exception:
                pass

    def _watch_loop(self):
        while True:
            with self._guard:
                if self._closed:
                    return
                proc = self._proc
            if proc is None or proc.poll() is not None or not self._active():
                try:
                    self.terminate()
                except Exception:
                    pass
                return
            if not self._owned.is_set():
                if time.monotonic() >= self._control_deadline:
                    return
                try:
                    # Отдельный постоянный control владеет только этим Tor.
                    # При потере процесса-владельца сокет закроется ядром ОС.
                    control = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    control.settimeout(4)
                    control.connect(str(self._control))
                    stream = control.makefile('rwb', buffering=0)
                    cookie = self._cookie.read_bytes()
                    if len(cookie) != 32:
                        raise ValueError('Некорректная сессия Tor')
                    command(stream, b'AUTHENTICATE ' + cookie.hex().encode('ascii'))
                    command(stream, b'TAKEOWNERSHIP')
                    if self._bridge:
                        # Запуск с выключенной сетью. Сначала Tor должен
                        # подтвердить обязательное использование мостов.
                        conf = command(stream, b'GETCONF UseBridges DisableNetwork').splitlines()
                        if b'UseBridges=1' not in conf or b'DisableNetwork=1' not in conf or not self._active():
                            stream.close()
                            control.close()
                            return
                        command(stream, b'SETCONF DisableNetwork=0')
                    with self._guard:
                        if self._closed:
                            stream.close(); control.close()
                            return
                        self._ownership = (control, stream)
                        self._owned.set()
                except (OSError, RuntimeError, ValueError):
                    try:
                        stream.close()
                    except (NameError, UnboundLocalError, OSError):
                        pass
                    try:
                        control.close()
                    except (NameError, UnboundLocalError, OSError):
                        pass
            else:
                with self._guard:
                    owned = self._ownership
                if not owned:
                    continue
                try:
                    if select.select([owned[0]], [], [], 0)[0]:
                        self.terminate()
                        return
                except (OSError, ValueError):
                    try:
                        self.terminate()
                    except Exception:
                        pass
                    return
            time.sleep(.2)

    def ready(self):
        with self._guard:
            if self._closed or not self._owned.is_set() or self._proc is None or self._proc.poll() is not None:
                return False
        if not self._active():
            self.terminate()
            return False
        try:
            directory = self._root.lstat()
            control = self._control.lstat()
            cookie = self._cookie.lstat()
            ready = (stat.S_ISDIR(directory.st_mode) and directory.st_uid == os.getuid() and
                    stat.S_IMODE(directory.st_mode) == 0o700 and
                    stat.S_ISSOCK(control.st_mode) and
                    stat.S_ISREG(cookie.st_mode) and cookie.st_uid == os.getuid() and cookie.st_size == 32)
            return ready and (self._mode == 'offline' or stat.S_ISSOCK(self._socks.lstat().st_mode))
        except OSError:
            return False

    @property
    def socks(self):
        if self._mode == 'offline' or not self.ready():
            raise RuntimeError('Отдельная сессия Tor недоступна')
        return self._socks

    @contextmanager
    def controller(self):
        if not self.ready():
            raise RuntimeError('Отдельная сессия Tor недоступна')
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as control:
            control.settimeout(4)
            control.connect(str(self._control))
            with control.makefile('rwb', buffering=0) as stream:
                cookie = self._cookie.read_bytes()
                if len(cookie) != 32 or not self.ready():
                    raise RuntimeError('Отдельная сессия Tor закрыта')
                command(stream, b'AUTHENTICATE ' + cookie.hex().encode('ascii'))
                if not self.ready():
                    raise RuntimeError('Отдельная сессия Tor закрыта')
                yield control, stream

    def terminate(self):
        with self._guard:
            self._closed = True
            if self._terminated:
                return
            proc = self._proc
            self._owned.clear()
            owned, self._ownership = self._ownership, None
            if owned:
                try:
                    owned[0].shutdown(socket.SHUT_RDWR)
                except Exception:
                    pass
                try:
                    owned[1].close()
                except Exception:
                    pass
                try:
                    owned[0].close()
                except Exception:
                    pass
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                except ProcessLookupError:
                    pass
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3)
            # Удаляем только собственный каталог, полученный mkdtemp в tmpfs.
            root = self._root
            if root.parent != Path('/dev/shm') or not root.name.startswith('altnet-private-tor-') or root.is_symlink():
                raise RuntimeError('Недопустимый каталог отдельного Tor')
            if root.exists():
                shutil.rmtree(root)
            self._terminated = True
