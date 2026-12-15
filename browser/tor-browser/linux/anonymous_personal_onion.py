"""Экспериментальный владелец персональной onion-службы.

Модуль не запускает Tor, не меняет его настройки и не подключён к клиенту.
Вызывающая сторона обязана предоставить аутентифицированное соединение с Tor,
зашифрованное атомарное хранилище для приватного ключа и механизм остановки
активных клиентских соединений. Один экземпляр предназначен одной паре устройств.
"""
import base64
from contextlib import ExitStack
import hmac
import re
import select
import socket
import threading

from bridge_tor import command
from site_onion import onion_address

KEY=re.compile(rb'ED25519-V3:([A-Za-z0-9+/]{86}==)\Z')
AUTH=re.compile(rb'[A-Z2-7]{52}\Z')


def _check(ok):
    if not ok:raise ValueError('Недопустимый персональный onion')


def _private(key):
    _check(isinstance(key,bytes))
    match=KEY.fullmatch(key);_check(match)
    try:raw=base64.b64decode(match.group(1),validate=True)
    except ValueError:raise ValueError('Недопустимый персональный onion') from None
    _check(len(raw)==64 and base64.b64encode(raw)==match.group(1))
    return key


def _public(key):
    _check(isinstance(key,bytes) and AUTH.fullmatch(key))
    try:raw=base64.b32decode(key+b'====')
    except ValueError:raise ValueError('Недопустимый ключ авторизации Tor') from None
    _check(len(raw)==32 and any(raw) and base64.b32encode(raw).rstrip(b'=')==key)
    return key


def _offline_key(controller, client_public, private_key=None):
    """Generate/import on a dedicated Tor whose network is disabled.

    Tor computes the address from the key; no custom key format is generated.
    Closing the short-lived control connection removes this unpublished onion.
    The caller must own this process and ensure it cannot change configuration.
    """
    auth=_public(client_public)
    key=b'NEW:ED25519-V3' if private_key is None else _private(private_key)
    with controller() as (_,stream):
        config=command(stream,b'GETCONF DisableNetwork').splitlines()
        _check(b'DisableNetwork=1' in config)
        reply=command(stream,b' '.join([b'ADD_ONION',key,b'Flags=V3Auth',
                                       b'ClientAuthV3='+auth,b'Port=443,127.0.0.1:9'])).splitlines()
        address=next((line[10:].decode('ascii')+'.onion' for line in reply if line.startswith(b'ServiceID=')),None)
        if private_key is None:
            key=next((line[11:] for line in reply if line.startswith(b'PrivateKey=')),None)
        _check(address is not None and onion_address(address)==address)
        return address,_private(key)


class PersonalOnion:
    """Владелец control-соединения и listener; без Detach и глобальных изменений.

    persist получает (host, key, client_public) и обязан вернуть True только
    после аутентифицированного шифрования и атомарной фиксации. Повторный запуск
    обязательно сверяет host с ранее сохранённым. on_close обязан закрывать уже
    принятые соединения приложения, поскольку DEL_ONION сам их не закрывает.
    Callback может быть вызван из фонового потока и обязан учитывать это.
    При блокировке профиля интегратор обязан синхронно вызвать close();
    опрос current() является дополнительной защитой, а не мгновенной блокировкой.
    """
    def __init__(self, controller, client_public, persist, current, on_close, *, offline_controller, private_key=None, expected_host=None):
        try:
            self._initialise(controller,client_public,persist,current,on_close,offline_controller=offline_controller,
                             private_key=private_key,expected_host=expected_host)
        except Exception:
            # Callbacks and controller exits must not put secret values in logs.
            raise ValueError('Не удалось запустить персональную onion-службу') from None

    def _initialise(self, controller, client_public, persist, current, on_close, *, offline_controller, private_key=None, expected_host=None):
        _check(callable(controller) and callable(persist) and callable(current) and callable(on_close))
        auth=_public(client_public)
        _check(current())
        _check(callable(offline_controller))
        if private_key is not None:
            key=_private(private_key)
            _check(isinstance(expected_host,str) and onion_address(expected_host)==expected_host)
            offline_host,_=_offline_key(offline_controller,auth,key)
            _check(hmac.compare_digest(offline_host,expected_host))
        else:
            _check(expected_host is None)
            expected_host,key=_offline_key(offline_controller,auth)
        # Persist before allowing any network-enabled Tor to publish the onion.
        _check(current() and persist(expected_host,key,auth) is True and current())
        self._closed=threading.Event();self._guard=threading.RLock();self._on_close=on_close
        self._stack=ExitStack();self._thread=None;self.host=None;self.listener=None
        try:
            listener=self._stack.enter_context(socket.socket(socket.AF_INET,socket.SOCK_STREAM))
            listener.bind(('127.0.0.1',0));listener.listen(8)
            control,stream=self._stack.enter_context(controller())
            self.listener=listener;self._control=control
            port=str(listener.getsockname()[1]).encode('ascii')
            _check(current())
            reply=command(stream,b' '.join([b'ADD_ONION',key,b'Flags=V3Auth',b'MaxStreams=8',
                                            b'ClientAuthV3='+auth,b'Port=443,127.0.0.1:'+port])).splitlines()
            address=next((line[10:].decode('ascii')+'.onion' for line in reply if line.startswith(b'ServiceID=')),None)
            _check(address is not None and onion_address(address)==address)
            _check(hmac.compare_digest(address,expected_host))
            _check(current())
            self.host=address
            self._thread=threading.Thread(target=self._watch,args=(current,),daemon=True,name='altnet-personal-onion')
            self._thread.start()
        except BaseException:
            self._closed.set();self._stack.close()
            raise

    def _watch(self,current):
        try:
            while not self._closed.wait(.2):
                if not current():break
                # This dedicated control connection has no subscribed events.
                # Readability means Tor closed it; fail closed if uncertain.
                if select.select([self._control],[],[],0)[0]:break
        except Exception:
            pass
        self.close()

    def close(self):
        with self._guard:
            if self._closed.is_set():return
            self._closed.set()
            # Close the Tor control and local listener before calling external
            # application code; a stuck callback cannot keep the service open.
            try:
                self._stack.close()
            except Exception:
                # ExitStack attempts all exits even if one of them raises.
                pass
        try:
            self._on_close()
        except Exception:
            # Do not leak potentially sensitive exception text from a watcher.
            pass

    @property
    def closed(self):
        with self._guard:return self._closed.is_set()
