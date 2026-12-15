"""Только QA: заранее создать onion и TLS-пару в изолированном tmpfs.

Запускается локальным root-контроллером теста, никогда продуктом. Строка JSON
с единственным authPublic поступает по stdin, публичные host/serverDER — по
закрытому stdout контроллера. Закрытые ключи не попадают в argv или вывод.
Системная Tor-служба не используется; собственный Tor работает с DisableNetwork.
"""
import base64
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import pwd
import re
import stat
import sys
import time

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

sys.path.insert(0,str(Path(__file__).resolve().parent))
from anonymous_tor_session import PrivateTorSession
from anonymous_personal_onion import _offline_key

_DIRECTORY=re.compile(r'/dev/shm/altnet-gecko-child-qa\.[A-Za-z0-9]{8}\Z')
_AUTH=re.compile(r'[A-Z2-7]{52}\Z')
_MAX_REQUEST=256


def unique_pairs(items):
    result={}
    for key,value in items:
        if key in result:raise ValueError('duplicate key')
        result[key]=value
    return result


def parse_request(raw):
    if not isinstance(raw,bytes) or not raw.endswith(b'\n') or len(raw)>_MAX_REQUEST:raise ValueError('invalid request')
    value=json.loads(raw.decode('ascii'),object_pairs_hook=unique_pairs)
    if not isinstance(value,dict) or set(value)!={'authPublic'}:raise ValueError('invalid request')
    public=value['authPublic']
    if not isinstance(public,str) or not _AUTH.fullmatch(public):raise ValueError('invalid public key')
    try:decoded=base64.b32decode(public+'====')
    except ValueError:raise ValueError('invalid public key') from None
    if len(decoded)!=32 or not any(decoded) or base64.b32encode(decoded).rstrip(b'=').decode('ascii')!=public:
        raise ValueError('invalid public key')
    return public.encode('ascii')


def make_tls_certificate():
    key=ed25519.Ed25519PrivateKey.generate()
    name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'Disposable AltNet QA receiver')])
    now=datetime.now(timezone.utc)
    cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=1))
          .not_valid_after(now+timedelta(days=1)).add_extension(x509.BasicConstraints(ca=False,path_length=None),critical=True)
          .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH,ExtendedKeyUsageOID.SERVER_AUTH]),critical=False)
          .sign(key,algorithm=None))
    return (cert.public_bytes(serialization.Encoding.PEM),
            key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()),
            cert.public_bytes(serialization.Encoding.DER))


def ensure_tmpfs():
    info=os.stat('/dev/shm',follow_symlinks=False)
    if not stat.S_ISDIR(info.st_mode):raise ValueError('temporary storage unavailable')
    device=f'{os.major(info.st_dev)}:{os.minor(info.st_dev)}'
    with open('/proc/self/mountinfo',encoding='utf-8') as stream:
        for line in stream:
            parts=line.rstrip('\n').split(' - ',1)
            if len(parts)!=2:continue
            left=parts[0].split();right=parts[1].split()
            if len(left)>4 and right and left[4]=='/dev/shm' and left[2]==device and right[0]=='tmpfs':return
    raise ValueError('temporary storage is not tmpfs')


def offline_onion(auth_public):
    session=PrivateTorSession(mode='offline',current=lambda:True,policy_current=lambda mode:mode=='offline')
    try:
        deadline=time.monotonic()+30
        while not session.ready():
            if time.monotonic()>=deadline:raise TimeoutError('offline Tor unavailable')
            time.sleep(.1)
        host,secret=_offline_key(session.controller,auth_public)
        return host,secret
    finally:
        session.terminate()
        if session._proc is not None and session._proc.poll() is None:raise RuntimeError('offline Tor not stopped')
        if session._root.exists():raise RuntimeError('offline Tor directory retained')


def write_fixtures(directory,entries,group):
    """Создаёт только новые проверенные файлы; при ошибке убирает только свои."""
    descriptor=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    created=[]
    try:
        actual=os.fstat(descriptor);tmpfs=os.stat('/dev/shm',follow_symlinks=False)
        if not stat.S_ISDIR(actual.st_mode) or actual.st_uid!=0 or stat.S_IMODE(actual.st_mode)&0o022 or actual.st_dev!=tmpfs.st_dev:
            raise ValueError('invalid directory')
        for name,data,mode in entries:
            if not isinstance(data,bytes) or not data or len(data)>8192:raise ValueError('invalid fixture')
            fd=os.open(name,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,mode,dir_fd=descriptor)
            current=os.fstat(fd);created.append((name,current.st_dev,current.st_ino))
            with os.fdopen(fd,'wb') as stream:
                stream.write(data);stream.flush()
                os.fchown(stream.fileno(),0,group);os.fchmod(stream.fileno(),mode)
        return tuple(created)
    except BaseException:
        for name,device,inode in reversed(created):
            try:
                info=os.stat(name,dir_fd=descriptor,follow_symlinks=False)
                if stat.S_ISREG(info.st_mode) and info.st_dev==device and info.st_ino==inode:
                    os.unlink(name,dir_fd=descriptor)
            except OSError:pass
        raise
    finally:os.close(descriptor)


def remove_created(directory,records):
    descriptor=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        actual=os.fstat(descriptor);tmpfs=os.stat('/dev/shm',follow_symlinks=False)
        if not stat.S_ISDIR(actual.st_mode) or actual.st_uid!=0 or stat.S_IMODE(actual.st_mode)&0o022 or actual.st_dev!=tmpfs.st_dev:
            raise ValueError('invalid directory')
        for name,device,inode in reversed(records):
            try:
                info=os.stat(name,dir_fd=descriptor,follow_symlinks=False)
                if stat.S_ISREG(info.st_mode) and info.st_dev==device and info.st_ino==inode:
                    os.unlink(name,dir_fd=descriptor)
            except OSError:pass
    finally:os.close(descriptor)


def main():
    if len(sys.argv)!=2 or os.geteuid()!=0 or not _DIRECTORY.fullmatch(sys.argv[1]):raise ValueError('invalid QA request')
    root=Path(sys.argv[1])
    info=root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid!=0 or stat.S_IMODE(info.st_mode)&0o022 or root.is_symlink():
        raise ValueError('invalid QA directory')
    ensure_tmpfs()
    public=parse_request(sys.stdin.buffer.readline(_MAX_REQUEST+1))
    cert,key,der=make_tls_certificate()
    host,onion_key=offline_onion(public)
    group=pwd.getpwnam('vagrant').pw_gid
    records=write_fixtures(root,[('fixture-server-cert.pem',cert,0o644),('fixture-server-key.pem',key,0o640),
        ('fixture-onion-key',onion_key,0o640),('fixture-onion-host',host.encode('ascii'),0o640),
        ('fixture-clientauth-public',public,0o644)],group)
    # host is sensitive test routing metadata; output belongs to the closed QA
    # control pipe, never a log. The secret onion/TLS keys are never emitted.
    try:
        sys.stdout.write(json.dumps({'host':host,'serverDER':base64.urlsafe_b64encode(der).rstrip(b'=').decode('ascii')},separators=(',',':'))+'\n')
        sys.stdout.flush()
    except BaseException:
        remove_created(root,records);raise


if __name__=='__main__':
    try:main()
    except Exception:
        print('offline QA preparation failed',file=sys.stderr)
        sys.exit(1)
