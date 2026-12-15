"""Изолированное управление клиентскими ключами onion v3.

Не подключено к приложению. owner обязан владеть отдельным процессом Tor и
реализовывать controller() и terminate(); системный Tor передавать нельзя.
Удаление неуспешной аренды завершает весь принадлежащий owner процесс.
"""
import base64
from contextlib import contextmanager
import re
import threading

from site_onion import onion_address

_HOST = re.compile(r'^[a-z2-7]{56}\.onion$')


def _reply(stream, request, accepted):
    # Не записывать команду и ответ в журналы: команда содержит ключ.
    stream.write(request + b'\r\n')
    line = stream.readline(4097)
    if not line or len(line) > 4096 or not line.endswith(b'\r\n'):
        raise RuntimeError('Tor не подтвердил операцию')
    code = line[:3]
    if len(line) < 6 or line[3:4] != b' ' or code not in accepted:
        raise RuntimeError('Tor отклонил операцию')


class TorClientAuthLeases:
    """Временные ключи только для отдельно принадлежащей Tor-сессии.

    Пользователь профиля обязан синхронно вызвать close при блокировке.
    Конфликтующий ключ того же onion отклоняется, замена без удаления не
    допускается. Этот класс не создаёт Tor и не проверяет сетевую политику.
    owner.terminate обязан ограниченно по времени завершать только свой
    процесс и разрывать все его соединения, включая ожидающий controller().
    Аренда сама не сериализует блокировку с дальнейшей отправкой: владелец
    обязан запрещать новые потоки после terminate, а отправитель — проверять
    общий gate перед данными. Пока этот контракт не доказан, не подключать.
    """
    def __init__(self, owner):
        if not callable(getattr(owner, 'controller', None)) or not callable(getattr(owner, 'terminate', None)):
            raise ValueError('Требуется отдельная Tor-сессия')
        self._owner = owner
        self._lock = threading.RLock()
        self._io = threading.Lock()
        self._termination = threading.Lock()
        self._active = {}
        self._closed = False
        self._terminated = False

    @contextmanager
    def lease(self, host, secret):
        if not isinstance(host, str) or not _HOST.fullmatch(host) or onion_address(host) != host:
            raise ValueError('Недопустимый onion-адрес')
        if not isinstance(secret, bytes) or len(secret) != 32 or not any(secret):
            raise ValueError('Недопустимый ключ авторизации')
        # Не хранить секрет в реестре: только hash нужен для сравнения аренды.
        import hashlib
        fingerprint = hashlib.sha256(secret).digest()
        with self._io:
            with self._lock:
                if self._closed:
                    raise RuntimeError('Сессия Tor закрыта')
                current = self._active.get(host)
                if current:
                    if current[0] != fingerprint:
                        raise ValueError('Для адреса уже используется другой ключ')
                    self._active[host] = (fingerprint, current[1] + 1)
            if not current:
                try:
                    with self._owner.controller() as (_, stream):
                        _reply(stream, b'ONION_CLIENT_AUTH_ADD ' + host[:-6].encode('ascii') +
                               b' x25519:' + base64.b64encode(secret), {b'250', b'252'})
                except Exception:
                    self.close()
                    raise RuntimeError('Не удалось установить авторизацию Tor') from None
                with self._lock:
                    if self._closed:
                        raise RuntimeError('Сессия Tor закрыта')
                    self._active[host] = (fingerprint, 1)
        try:
            yield
        finally:
            with self._io:
                with self._lock:
                    current = None if self._closed else self._active.get(host)
                    if current and current[1] > 1:
                        self._active[host] = (fingerprint, current[1] - 1)
                if current and current[1] == 1:
                    try:
                        with self._owner.controller() as (_, stream):
                            _reply(stream, b'ONION_CLIENT_AUTH_REMOVE ' + host[:-6].encode('ascii'), {b'250'})
                        with self._lock:
                            self._active.pop(host, None)
                    except Exception:
                        self.close()
                        raise RuntimeError('Не удалось удалить авторизацию Tor') from None

    def close(self):
        # Не ждать блокирующий ADD/REMOVE: terminate должен прервать их.
        with self._lock:
            self._closed = True
            self._active.clear()
        with self._termination:
            if self._terminated:
                return
            # Уничтожение отдельного процесса устраняет все его аренды даже
            # при сбое Tor-контроллера. Оно не должно затрагивать системный Tor.
            try:
                self._owner.terminate()
            except Exception:
                raise RuntimeError('Не удалось завершить отдельную Tor-сессию') from None
            self._terminated = True
