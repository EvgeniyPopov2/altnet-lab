"""Локальные каналы доставки AltNet для Windows. Адреса и пароли не журналируются."""
import asyncio
import ctypes
import os
from pathlib import Path
import secrets
import socket
import struct
import threading

import pywintypes
import win32api
import win32file
import win32pipe
import win32security

LOOPBACK = '127.0.0.1'


def private_access():
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), 8)
    try:
        user = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
    finally:
        token.Close()
    sid = win32security.ConvertSidToStringSid(user)
    attrs = win32security.SECURITY_ATTRIBUTES()
    attrs.bInheritHandle = False
    attrs.SECURITY_DESCRIPTOR = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        'D:P(A;OICI;FA;;;'+sid+')(A;OICI;FA;;;SY)',1)
    return attrs


def private_dir(parent):
    path = parent.resolve(strict=True)/('altnet-mail-'+secrets.token_hex(16))
    win32file.CreateDirectory(str(path),private_access())
    if path.resolve(strict=True) != path or path.is_junction() or path.is_symlink():
        raise OSError('Недопустимый рабочий каталог')
    return path


def owns_connection(sock, pid):
    """Сверить обратную сторону уже подключённого TCP-сокета до передачи данных."""
    src, local = sock.getsockname()
    dst, remote = sock.getpeername()
    if src != LOOPBACK or dst != LOOPBACK or sock.family != socket.AF_INET:
        return False
    query = ctypes.WinDLL('iphlpapi',winmode=0x800).GetExtendedTcpTable
    size = ctypes.c_ulong()
    if query(None,ctypes.byref(size),False,socket.AF_INET,5,0) != 122:
        return False
    for _ in range(4):
        if not 4 <= size.value <= 32*1024*1024:
            return False
        buf = ctypes.create_string_buffer(size.value)
        code = query(buf,ctypes.byref(size),False,socket.AF_INET,5,0)
        if code != 122:
            break
    if code:
        return False
    count, = struct.unpack_from('<I',buf)
    if 4 + count*24 > len(buf):
        return False
    addr = int.from_bytes(socket.inet_aton(LOOPBACK),'little')
    for index in range(count):
        state,ip,port,other,peer,owner = struct.unpack_from('<6I',buf,4+24*index)
        if (state==5 and ip==other==addr and socket.ntohs(port & 65535)==remote
                and socket.ntohs(peer & 65535)==local and owner==pid):
            return True
    return False


def load_chain(context, cert, key):
    """OpenSSL читает сертификат и ключ из одноразовых локальных каналов того же процесса."""
    handles = []
    workers = []
    finished = threading.Event()
    supplied = []
    def provide(handle, data):
        try:
            while not finished.is_set():
                try:
                    win32pipe.ConnectNamedPipe(handle,None)
                except pywintypes.error as exc:
                    if exc.winerror == 536:  # ERROR_PIPE_LISTENING
                        finished.wait(.002)
                        continue
                    if exc.winerror != 535:
                        return
                if win32pipe.GetNamedPipeClientProcessId(handle) != os.getpid():
                    return
                if win32file.WriteFile(handle,data) == (0,len(data)):
                    supplied.append(True)
                return
        finally:
            handle.Close()
    try:
        names = []
        for data in (cert,key):
            name = '\\\\.\\pipe\\altnet-tls-'+secrets.token_hex(20)
            # Первый экземпляр, только запись, локальные клиенты, без наследования.
            handle = win32pipe.CreateNamedPipe(name,0x80002,0x9,1,8192,0,5000,private_access())
            handles.append(handle)
            names.append(name)
            worker = threading.Thread(target=provide,args=(handle,data),daemon=True)
            worker.start()
            workers.append(worker)
        context.load_cert_chain(*names)
    finally:
        finished.set()
        for worker in workers:
            worker.join(2)
        for handle in handles[len(workers):]:
            handle.Close()
    if len(supplied)!=2:
        raise OSError('Ключ TLS не принят')


class ParentPipe:
    """Gecko передаёт обычный дескриптор stdin без флага OVERLAPPED."""
    def __init__(self, reader):
        import msvcrt
        msvcrt.setmode(0,os.O_BINARY)
        msvcrt.setmode(1,os.O_BINARY)
        self.closed = threading.Event()
        self.revoked = threading.Event()
        loop = asyncio.get_running_loop()
        def deliver(block):
            if self.closed.is_set():
                return
            if block:
                reader.feed_data(block)
            else:
                reader.feed_eof()
        def pump():
            pending=0
            try:
                while not self.closed.is_set():
                    try:
                        block = os.read(0,65536)
                    except OSError:
                        block = b''
                    if self.closed.is_set() or loop.is_closed():
                        break
                    # Отзыв разрешения не должен ждать обработчика сети.
                    # При блокировке родитель закрывает ввод сразу за stop.
                    if not block:
                        self.revoked.set()
                    pending+=len(block)
                    if pending>4*1024*1024+65536:
                        self.revoked.set()
                        loop.call_soon_threadsafe(deliver,b'')
                        break
                    if b'\n' in block:
                        pending=len(block)-1-block.rfind(b'\n')
                    loop.call_soon_threadsafe(deliver,block)
                    if not block:
                        break
            finally:
                self.revoked.set()
        threading.Thread(target=pump,daemon=True,name='altnet-parent').start()

    def close(self):
        self.revoked.set()
        self.closed.set()
