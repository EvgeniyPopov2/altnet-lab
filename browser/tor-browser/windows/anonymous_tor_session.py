"""Владение отдельным Tor на Windows. Внешние соединения разрешены только через мосты."""
from contextlib import contextmanager
import os
from pathlib import Path
import re
import select
import shutil
import socket
import subprocess
import tempfile
import threading
import time

import win32api
import win32event
import win32job
import win32process
import windows_mail
from bridge_tor import command
from windows_mail import LOOPBACK, owns_connection, private_dir

TOR = Path(__file__).resolve().parent/'tor.exe'


class PrivateTorSession:
    def __init__(self, *, mode, current, policy_current, bridge=None):
        from mailbox_bridge import BridgeLease
        if not ((mode=='offline' and bridge is None) or (mode=='bridge' and type(bridge) is BridgeLease)):
            raise ValueError('Недопустимый режим Tor')
        self._stop = threading.Event()
        self._guard = threading.RLock()
        self._active = lambda: (not self._stop.is_set() and current() and policy_current(mode)
                                and (not bridge or bridge.current()))
        if not self._active():
            raise ValueError('Доступ закрыт')
        self._proc = self._job = self._owner = None
        self._port = self._socks = None
        self._root = private_dir(Path(tempfile.gettempdir()))
        self._identity = self._root.stat()
        try:
            self._spawn(bridge)
            self._start(bridge)
            self._watcher = threading.Thread(target=self._watch,name='altnet-tor-watch',daemon=True)
            self._watcher.start()
        except BaseException:
            self.terminate()
            raise

    def _spawn(self, bridge):
        root = self._root
        def file(name):
            path = (root/name).as_posix()
            if any(c in path for c in '"\n\r'):
                raise OSError()
            return '"'+path+'"'
        (root/'data').mkdir()
        (root/'defaults').touch()
        lines = ['ClientOnly 1','AvoidDiskWrites 1','SafeLogging 1','Log err stderr',
                 'DataDirectory '+file('data'),'ControlPort 127.0.0.1:auto',
                 'ControlPortWriteToFile '+file('control'),'CookieAuthentication 1',
                 'CookieAuthFile '+file('cookie'),'DisableNetwork 1',
                 '__OwningControllerProcess '+str(os.getpid()),
                 'SocksPort 127.0.0.1:auto IsolateSOCKSAuth OnionTrafficOnly ExtendedErrors' if bridge else 'SocksPort 0']
        if bridge:
            lines.extend(bridge.config())
            bridge.seed_directory(root/'data',self._active)
        (root/'torrc').write_text('\n'.join(lines)+'\n',encoding='utf-8')
        job = self._job = win32job.CreateJobObject(None,'')
        kind = win32job.JobObjectExtendedLimitInformation
        limits = win32job.QueryInformationJobObject(job,kind)
        limits['BasicLimitInformation']['LimitFlags'] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(job,kind,limits)
        env = {k:os.environ[k] for k in ('SystemRoot','WINDIR') if k in os.environ}
        env.update({k:str(root) for k in ('TEMP','TMP','HOME','USERPROFILE','APPDATA','LOCALAPPDATA')})
        env['PATH']=str(Path(env['SystemRoot'])/'System32')
        args = [str(TOR),'--defaults-torrc',str(root/'defaults'),'-f',str(root/'torrc')]
        # До помещения в Job процесс не выполняет ни одной инструкции.
        proc,thread,pid,_ = win32process.CreateProcess(str(TOR),subprocess.list2cmdline(args),None,None,False,
            win32process.CREATE_NO_WINDOW|4|0x400,env,str(TOR.parent),win32process.STARTUPINFO())
        self._proc,self._pid=proc,pid
        try:
            win32job.AssignProcessToJobObject(job,proc)
            win32process.ResumeThread(thread)
        except BaseException:
            win32api.TerminateProcess(proc,1)
            raise
        finally:
            thread.Close()

    def _live(self):
        return self._proc is not None and win32event.WaitForSingleObject(self._proc,0)==258

    def connect(self, *, control=False):
        with self._guard:
            port = self._port if control else self._socks
            if not port or not self._active() or not self._live():
                raise OSError('Закрытая сессия Tor')
            sock = socket.socket(socket.AF_INET,socket.SOCK_STREAM)
            try:
                sock.settimeout(4)
                sock.connect((LOOPBACK,port))
                if not owns_connection(sock,self._pid) or not self._live() or not self._active():
                    raise OSError('Не подтверждён владелец порта Tor')
                return sock
            except BaseException:
                sock.close()
                raise

    @contextmanager
    def controller(self):
        with self.connect(control=True) as sock, sock.makefile('rwb',buffering=0) as stream:
            cookie = (self._root/'cookie').read_bytes()
            if len(cookie)!=32:
                raise ValueError('Неверный cookie Tor')
            command(stream,b'AUTHENTICATE '+cookie.hex().encode('ascii'))
            if not self._active():
                raise OSError('Сеанс закрыт')
            yield sock,stream

    def _start(self, bridge):
        until = time.monotonic()+8
        while self._live() and self._active() and time.monotonic()<until:
            try:
                endpoint = (self._root/'control').read_text(encoding='ascii').strip()
                match = re.fullmatch(r'PORT=127\.0\.0\.1:(\d{1,5})',endpoint)
                if match and (self._root/'cookie').stat().st_size==32:
                    self._port = int(match[1])
                    break
            except FileNotFoundError:
                pass
            time.sleep(.04)
        if not self._port:
            raise OSError('Tor не открыл управление')
        owner = self.controller()
        control,stream = owner.__enter__()
        self._owner = (owner,control)
        command(stream,b'TAKEOWNERSHIP')
        conf = command(stream,b'GETCONF UseBridges DisableNetwork').splitlines()
        if b'DisableNetwork=1' not in conf or not self._active():
            raise ValueError('Tor не подтвердил отключение сети')
        if bridge:
            lines = command(stream,b'GETCONF Bridge').splitlines()
            if (b'UseBridges=1' not in conf or not bridge.current() or
                sorted(lines)!=sorted(b'Bridge='+line.encode('ascii') for line in bridge._lines)):
                raise ValueError('Tor не подтвердил мосты')
            command(stream,b'SETCONF DisableNetwork=0')
            while time.monotonic()<until and self._active():
                reply = command(stream,b'GETINFO net/listeners/socks').splitlines()
                match = re.fullmatch(rb'net/listeners/socks="127\.0\.0\.1:(\d{1,5})"',reply[0])
                if match:
                    self._socks = int(match[1])
                    return
                time.sleep(.05)
            raise OSError('Закрыт локальный SOCKS')

    def ready(self):
        with self._guard:
            return self._owner is not None and self._live() and self._active()

    def _watch(self):
        try:
            while not self._stop.wait(.2):
                with self._guard:
                    if not self.ready() or select.select([self._owner[1]],[],[],0)[0]:
                        return
        finally:
            self.terminate()

    def terminate(self):
        self._stop.set()
        with self._guard:
            if self._owner:
                owner,_ = self._owner
                self._owner = None
                owner.__exit__(None,None,None)
            if self._job:
                self._job.Close()
                self._job = None
            if self._proc:
                if win32event.WaitForSingleObject(self._proc,3000)!=0:
                    raise RuntimeError('Tor не завершён')
                self._proc.Close()
                self._proc = None
            if not self._root.exists():
                return
            for attempt in range(20):
                if not (self._root.parent==Path(tempfile.gettempdir()).resolve()
                        and self._root.name.startswith('altnet-mail-') and not self._root.is_junction()
                        and os.path.samestat(self._identity,self._root.lstat())):
                    raise RuntimeError('Изменился каталог сеанса')
                try:
                    shutil.rmtree(self._root)
                    return
                except OSError:
                    if attempt==19:
                        raise
                    time.sleep(.05)
