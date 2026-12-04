"""Установка только optional subtree; обычные файлы приложения не перезаписываются."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import stat
import tarfile
import tempfile

HERE=Path(__file__).absolute().parent
sha=lambda raw:hashlib.sha256(raw).hexdigest()


def trusted_directory(path):
    path=Path(path).absolute()
    if '..' in path.parts:raise ValueError('parent traversal')
    for entry in (*reversed(path.parents),path):
        info=entry.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid!=0 or info.st_mode&0o022:
            raise ValueError('untrusted application directory')
    return path


def trusted_core(path,digest,limit=1024*1024):
    info=path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid!=0 or info.st_mode&0o022 or info.st_size>limit:
        raise ValueError('untrusted application file')
    descriptor=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC)
    with os.fdopen(descriptor,'rb') as stream:
        opened=os.fstat(stream.fileno())
        if (opened.st_dev,opened.st_ino)!=(info.st_dev,info.st_ino):raise ValueError('changed file')
        raw=stream.read(limit+1)
    if sha(raw)!=digest:raise ValueError('application source does not match optional package')


def payload(folder):
    checked,receipt,files=runpy.run_path(str(HERE/'verify.py'))['verified_payload'](folder)
    expected={'manifestSha256':B['MANIFEST_SHA'],'voiceSha256':B['VOICE_SHA'],'loaderSha256':B['LOADER_SHA'],
              'payloadInventorySha256':B['INVENTORY_SHA']}
    if any(receipt.get(key)!=value for key,value in expected.items()):raise ValueError('unreviewed package')
    return {name[len('air-strong-test/'):]:data for name,data in files.items() if name.startswith('air-strong-test/')},receipt


def install(folder,app,execute=False):
    if os.name!='posix':raise ValueError('Linux installation only')
    app=trusted_directory(app)
    trusted_core(app/'voice_transport.py',B['VOICE_SHA'])
    trusted_core(app/'air_strong_loader.py',B['LOADER_SHA'])
    target=app/'air-strong-test'
    if os.path.lexists(target):raise FileExistsError('optional component already exists')
    files,receipt=payload(Path(folder))
    report=dict(schema='altnet-strong-optional-install-v1',dryRun=not execute,installed=False,
        archiveSha256=receipt['archiveSha256'],manifestSha256=B['MANIFEST_SHA'],
        files=len(files),expandedBytes=sum(map(len,files.values())),coreFilesChanged=False,
        productAccepted=False)
    if not execute:return report
    if os.geteuid()!=0:raise PermissionError('root installation required')
    # An incomplete staging directory remains private for review on failure.
    # No recursive removal, replacement of old addon, chmod of shared parents,
    # or rewriting of a hard-linked application file is performed.
    stage=Path(tempfile.mkdtemp(prefix='.air-strong-new-',dir=app))
    for name,data in sorted(files.items()):
        path=stage/name
        path.parent.mkdir(parents=True,exist_ok=True,mode=0o755)
        fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o644)
        with os.fdopen(fd,'wb') as stream:
            stream.write(data);stream.flush();os.fsync(stream.fileno())
        os.chmod(path,0o644)
    trusted_directory(app)
    trusted_core(app/'voice_transport.py',B['VOICE_SHA'])
    trusted_core(app/'air_strong_loader.py',B['LOADER_SHA'])
    if os.path.lexists(target):raise FileExistsError('optional component appeared')
    for name,data in files.items():trusted_core(stage/name,sha(data),len(data))
    for path in stage.rglob('*'):
        if path.is_dir():os.chmod(path,0o755)
    os.chmod(stage,0o755)
    # Linux renameat2 RENAME_NOREPLACE prevents even an empty destination race.
    import ctypes
    libc=ctypes.CDLL(None,use_errno=True)
    rename=libc.renameat2
    rename.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
    rename.restype=ctypes.c_int
    if rename(-100,os.fsencode(stage),-100,os.fsencode(target),1)!=0:
        raise OSError(ctypes.get_errno(),'atomic optional install failed')
    report.update(dryRun=False,installed=True)
    return report


def trusted_tools():
    trusted_directory(HERE)
    for name in ('install.py','build.py','archive.py','verify.py'):
        info=(HERE/name).lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=0 or info.st_mode&0o022:
            raise ValueError('installer must be in a trusted root-owned source tree')


# CLI refuses writable tool trees BEFORE executing adjacent Python modules.
# An administrator must still verify the installer itself before invoking sudo.
if __name__=='__main__':trusted_tools()
B=runpy.run_path(str(HERE/'build.py'))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package',type=Path,required=True)
    parser.add_argument('--app',type=Path,required=True)
    parser.add_argument('--execute',action='store_true')
    args=parser.parse_args()
    print(json.dumps(install(args.package,args.app,args.execute),indent=2))
