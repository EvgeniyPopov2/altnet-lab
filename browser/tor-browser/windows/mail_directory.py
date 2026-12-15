"""Короткоживущая копия публичного каталога. Допуск в сеть всегда проверяется заново."""
import hashlib
import os
from pathlib import Path
import re
import secrets
import stat
import struct
import time
from datetime import datetime, timezone

import pywintypes
import win32crypt
import win32file
from windows_mail import private_access

FILES = (('cached-certs',1),('cached-microdesc-consensus',8),
         ('cached-microdescs',16),('cached-microdescs.new',8))
NAME = 'altnet-tor-directory-v1.bin'
MIB = 1024**2
HEADER = struct.Struct('!4sQ4I')
MAX_SIZE = 34*MIB
# Повреждение, блокировка файла или запрет DPAPI не отменяют штатный запуск Tor.
UNAVAILABLE = (OSError,ValueError,OverflowError,pywintypes.error,struct.error)


def _require(ok):
    if not ok:
        raise ValueError('Копия каталога недоступна')


def _read(path,limit):
    s=path.lstat()
    _require(stat.S_ISREG(s.st_mode) and not s.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
             and s.st_nlink==1 and s.st_size<=limit)
    with path.open('rb') as f:
        _require(os.path.samestat(s,os.fstat(f.fileno())))
        data=f.read(limit+1)
    _require(len(data)==s.st_size)
    return data


def _valid(parts,now):
    _require(parts[0] and parts[1] and (parts[2] or parts[3]))
    for part,(_,limit) in zip(parts,FILES):
        _require(len(part)<=limit*MIB)
    # Дополнительное ограничение времени. Подписи, актуальность и пригодность
    # микродескрипторов при запуске проверяет сам Tor.
    header=parts[1][:4096]
    def timestamp(name):
        match=re.search(rb'(?m)^'+name+rb' ([0-9-]{10} [0-9:]{8})$',header)
        _require(match)
        return datetime.strptime(match[1].decode('ascii'),'%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc).timestamp()
    _require(timestamp(b'valid-after')<=now<timestamp(b'valid-until'))


class PublicDirectory:
    def __init__(self,profile,source,allowed):
        p=Path(profile)
        _require(p.is_absolute() and re.fullmatch('[a-zA-Z]:',p.drive)
                 and win32file.GetDriveType(p.anchor)==win32file.DRIVE_FIXED and p.is_dir()
                 and p.resolve(strict=True)==p and not p.is_junction() and not p.is_symlink())
        self.path=p/NAME
        self.entropy=hashlib.sha256((str(self.path).casefold()+'|'+source).encode('utf-8')).digest()
        self.allowed=allowed
        self.restored=False
        self.saved=False
        self._consensus=None

    def restore(self,target):
        created=[]
        try:
            _require(self.allowed())
            blob=_read(self.path,MAX_SIZE)
            data=win32crypt.CryptUnprotectData(blob,self.entropy,None,None,1)[1]
            magic,created_at,*sizes=HEADER.unpack_from(data)
            now=int(time.time())
            _require(magic==b'AND1' and 0<=now-created_at<3*3600 and sum(sizes)+HEADER.size==len(data))
            offset=HEADER.size
            parts=[]
            for size in sizes:
                parts.append(data[offset:offset+size])
                offset+=size
            _valid(parts,now)
            for (name,_),part in zip(FILES,parts):
                if part:
                    _require(self.allowed())
                    with (target/name).open('xb') as f:
                        created.append(target/name)
                        f.write(part)
            self.restored=True
            self._consensus=hashlib.sha256(parts[1]).digest()
        except UNAVAILABLE:
            for path in created:
                path.unlink(missing_ok=True)
        return self.restored

    def publish(self,directory):
        if self.saved:
            return
        try:
            _require(self.allowed())
            parts=[]
            for name,limit in FILES:
                try:
                    parts.append(_read(directory/name,limit*MIB))
                except FileNotFoundError:
                    parts.append(b'')
                if name=='cached-microdesc-consensus' and self._consensus==hashlib.sha256(parts[-1]).digest():
                    # Каталог прежний. Не перезаписываем мегабайты при каждой оценке.
                    return
            now=int(time.time())
            _valid(parts,now)
            head=HEADER.pack(b'AND1',now,*(len(part) for part in parts))
            blob=win32crypt.CryptProtectData(head+b''.join(parts),None,self.entropy,None,None,1)
            _require(len(blob)<=MAX_SIZE and self.allowed())
            tmp=self.path.with_name(NAME+'.'+secrets.token_hex(12)+'.tmp')
            handle=win32file.CreateFile(str(tmp),win32file.GENERIC_WRITE,0,private_access(),
                                        win32file.CREATE_NEW,win32file.FILE_ATTRIBUTE_NORMAL,None)
            try:
                try:
                    code,written=win32file.WriteFile(handle,blob)
                    _require(not code and written==len(blob))
                finally:
                    handle.Close()
                _require(self.allowed())
                os.replace(tmp,self.path)
                self.saved=True
            finally:
                tmp.unlink(missing_ok=True)
        except UNAVAILABLE:
            pass


def profile_cache(catalog,allowed):
    try:
        path=os.environ.get('ALTNET_MAIL_CACHE_PROFILE')
        if path and allowed():
            return PublicDirectory(path,catalog,allowed)
    except UNAVAILABLE:
        pass
    return None
