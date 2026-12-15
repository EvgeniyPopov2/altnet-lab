"""Создать одну одноразовую mTLS-пару только в собственном root-owned tmpfs QA-каталоге."""
import base64
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import pwd
import re
import stat
import sys

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.x509.oid import ExtendedKeyUsageOID,NameOID


def main():
    if len(sys.argv)!=2 or os.geteuid()!=0:raise ValueError('invalid QA request')
    root=Path(sys.argv[1])
    if not re.fullmatch(r'/dev/shm/altnet-gecko-child-qa\.[A-Za-z0-9]{8}',str(root)) or root.is_symlink():raise ValueError('invalid QA path')
    info=root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid!=0 or stat.S_IMODE(info.st_mode)&0o022:raise ValueError('invalid QA directory')
    certfile=root/'fixture-cert.pem';keyfile=root/'fixture-key.pem'
    key=ed25519.Ed25519PrivateKey.generate();name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'Disposable AltNet QA pre-provisioned peer')])
    now=datetime.now(timezone.utc)
    cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=1))
          .not_valid_after(now+timedelta(days=1)).add_extension(x509.BasicConstraints(ca=False,path_length=None),critical=True)
          .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH,ExtendedKeyUsageOID.SERVER_AUTH]),critical=False)
          .sign(key,algorithm=None))
    pem=cert.public_bytes(serialization.Encoding.PEM)
    secret=key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption())
    created=[]
    try:
        for path,data,mode in ((certfile,pem,0o644),(keyfile,secret,0o640)):
            flags=os.O_CREAT|os.O_EXCL|os.O_WRONLY|getattr(os,'O_NOFOLLOW',0)
            fd=os.open(path,flags,mode);created.append(path)
            with os.fdopen(fd,'wb') as stream:stream.write(data);stream.flush()
            os.chown(path,0,pwd.getpwnam('vagrant').pw_gid);os.chmod(path,mode)
    except BaseException:
        for path in reversed(created):
            try:path.unlink()
            except OSError:pass
        raise
    # Only public DER is sent to the test harness; never print the secret.
    print(json.dumps({'certificate':base64.urlsafe_b64encode(cert.public_bytes(serialization.Encoding.DER)).rstrip(b'=').decode('ascii')}))


if __name__=='__main__':main()
