"""Обязательные мосты Tor в автономной и привязанной сборках Windows."""
import hashlib
import json
from pathlib import Path
import re
import threading
import time

from bridge_tor import BootstrapProgress, inspect
from mail_directory import profile_cache

ROOT = Path(__file__).resolve().parent


def direct_allowed():
    return False


class BridgeLease:
    def __init__(self):
        self._closed = threading.Event()
        self._client = None
        self._cache = None
        self._until = float('inf')
        source = json.loads((ROOT/'catalog.json').read_text(encoding='ascii'))
        self._lines = tuple(source['bridges']+source['snowflake'])
        if not self._lines or not all(isinstance(line,str) and line.isascii() and line.isprintable()
                and re.fullmatch(r'(?:obfs4|snowflake) \S+ [A-Fa-f0-9]{40} .{1,4096}',line)
                and not any(c in line for c in ('"', "'", '\\', '#')) for line in self._lines):
            raise ValueError('Не удалось прочитать подписанный каталог')
        # При привязке рабочего окна к установленному клиенту обязательны
        # его согласие и активные входы. Пропажа клиента запрещает обмен.
        if source['client'] is not None:
            import attach_windows
            binding = source['client']
            target = Path(binding['command'])
            if hashlib.sha256(target.read_bytes()).hexdigest()!=binding['sha256']:
                raise ValueError('Изменился исполняемый файл службы')
            attach_windows.ROOT = Path(binding['root'])
            self._prefs = attach_windows.ROOT/'state/connection.json'
            self._client = attach_windows.Client(executable=target)
            try:
                self._selected = self._read()
                self._lines = tuple(s for s in self._lines if s.split()[2].upper() in self._selected)
                if not self._lines:
                    raise ValueError('Нет подтверждённых публичных мостов')
                self._until = time.monotonic()+4
                threading.Thread(target=self._watch,daemon=True,name='altnet-bridge-watch').start()
            except BaseException:
                self._client.close()
                raise

    def _read(self):
        if not self._client.status()['torConnected']:
            raise ValueError('Мосты приостановлены')
        state = json.loads(self._prefs.read_text(encoding='utf-8'))
        if state.get('paused') or not state.get('lastGood'):
            raise ValueError('Нет подтверждённых мостов')
        return frozenset(state['lastGood'])

    def _watch(self):
        try:
            while not self._closed.wait(.5) and self.current():
                if self._read()!=self._selected or not self.current():
                    break
                self._until = time.monotonic()+4
        except Exception:
            pass
        finally:
            self._closed.set()
            self._client.close()

    def current(self):
        return not self._closed.is_set() and time.monotonic()<self._until

    def close(self):
        self._closed.set()

    def seed_directory(self, directory, active):
        # Отдельный каталог для каждого запуска. Только разрешённые публичные данные.
        self._boot = BootstrapProgress()
        source=hashlib.sha256('\n'.join(self._lines).encode('ascii')).hexdigest()
        self._cache=profile_cache(source,active)
        if self._cache:
            self._directory=directory
            self._cache.restore(directory)

    def config(self):
        if not self.current():
            raise ValueError('Нет разрешения на подключение')
        kinds = ','.join(dict.fromkeys(line.split()[0] for line in self._lines))
        return ['UseBridges 1','ClientTransportPlugin '+kinds+' exec ./lyrebird.exe',
                *('Bridge '+line for line in self._lines)]

    def confirmed(self, stream):
        health = inspect(stream)
        self._boot.observe(health, time.monotonic())
        if not (self.current() and health.ready and health.bridges_enabled and health.established):
            return None
        kind=next((s.split()[0] for s in self._lines if s.split()[2].upper() in health.hops),None)
        if kind and self._cache:
            self._cache.publish(self._directory)
        return kind if self.current() else None

    def bootstrap_stalled(self):
        return self._boot.stalled and self.current()
