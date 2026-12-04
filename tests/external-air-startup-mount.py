"""QA only: three exact read-only QA overlays in an already private mount namespace."""
import hashlib
import json
import os
from pathlib import Path
import pwd
import shutil
import stat
import subprocess
import sys
import tempfile

HERE=Path(__file__).resolve().parent
BASE=Path('/opt/altnet-browser/Browser/altnet-linux')
ORIGINAL={'air_tracks.py': 'c1eaa42fa8aad1fa089fc25aa440166cd310907985b2c0cb05763ae77809b8d3', 'contact_air.py': '73e951764106252260b90de4e7de89cc0be372637601c8c44c4e584cee1408c3', 'air_audio_trace.py': 'a7ab20c19246206f893855a201cbe89875a5da87c3ee8da6971ca4688be91e6e'}
OVERLAY={'air_tracks.py': '3dc0f4c0ac781bb8535f47683c5a4ee561295e76ebcefabfafd1f8f72793d02b', 'contact_air.py': '7f76dc56a602b86ab4bda6e77b998b035467c3f34c69e68162b49a9213bc45a7', 'air_audio_trace.py': '42f91e9204e213941e2f295b26a0c20f768a51c4a5be78c80fc626055d334734'}

def require(value):
    if not value:raise ValueError('Private startup overlay invariant failed')

def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()

def regular(path,uid,mode=None):
    s=path.lstat()
    require(stat.S_ISREG(s.st_mode) and s.st_uid==uid and s.st_nlink>=1 and (mode is None or s.st_nlink==1) and not path.is_symlink()
        and (stat.S_IMODE(s.st_mode)==mode if mode is not None else not s.st_mode&0o022)
        and 0<s.st_size<=1024*1024)
    return s

def validate(root,uid):
    require(os.geteuid()==0 and type(uid) is int and 1000<=uid<=65534)
    require(os.readlink('/proc/self/ns/mnt')!=os.readlink('/proc/1/ns/mnt'))
    require(root.is_absolute() and root.resolve()==root and not root.is_symlink())
    s=root.lstat();require(stat.S_ISDIR(s.st_mode) and s.st_uid==uid and stat.S_IMODE(s.st_mode)==0o700)
    require(set(OVERLAY)==set(ORIGINAL)=={'air_tracks.py','contact_air.py','air_audio_trace.py'})
    payloads={}
    for name in ORIGINAL:
        target=BASE/name;source=root/('startup-'+name)
        regular(target,0);regular(source,uid,0o400)
        require(digest(target)==ORIGINAL[name])
        fd=os.open(source,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        try:
            before=os.fstat(fd)
            require(stat.S_ISREG(before.st_mode) and before.st_uid==uid and before.st_nlink==1
                and stat.S_IMODE(before.st_mode)==0o400 and 0<before.st_size<=1024*1024)
            with os.fdopen(fd,'rb',closefd=False) as stream:payload=stream.read(1024*1024+1)
            after=os.fstat(fd)
            require((before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns)==
                (after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns)
                and len(payload)==before.st_size and hashlib.sha256(payload).hexdigest()==OVERLAY[name])
            payloads[name]=payload
        finally:os.close(fd)
    return payloads

def private_sources(root,uid,payloads):
    directory=root/'startup-private'
    info=directory.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid==uid and stat.S_IMODE(info.st_mode)==0o700
        and not directory.is_symlink() and not list(directory.iterdir()) and sum(map(len,payloads.values()))<768*1024)
    subprocess.run(['mount','-t','tmpfs','-o','size=1048576,mode=0700,uid=0,gid=0,nodev,nosuid,noexec',
        'tmpfs',str(directory)],check=True,timeout=10)
    fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        mounted=os.fstat(fd)
        require(stat.S_ISDIR(mounted.st_mode) and mounted.st_uid==0 and stat.S_IMODE(mounted.st_mode)==0o700
            and mounted.st_dev!=info.st_dev)
        for name,payload in payloads.items():
            child=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o444,dir_fd=fd)
            with os.fdopen(child,'wb') as stream:
                os.fchmod(stream.fileno(),0o444);stream.write(payload);stream.flush()
                check=os.fstat(stream.fileno());require(check.st_uid==0 and check.st_nlink==1)
    finally:os.close(fd)
    subprocess.run(['mount','-o','remount,ro,nodev,nosuid,noexec',str(directory)],check=True,timeout=10)
    result={name:directory/name for name in payloads}
    for name,path in result.items():
        require(digest(path)==OVERLAY[name] and stat.S_IMODE(path.stat().st_mode)==0o444)
    return result

def mount(root,uid):
    payloads=validate(root,uid)
    sources=private_sources(root,uid,payloads)
    for name in ORIGINAL:
        source=sources[name];target=BASE/name
        subprocess.run(['mount','--bind',str(source),str(target)],check=True,timeout=10)
        subprocess.run(['mount','-o','remount,bind,ro',str(target)],check=True,timeout=10)
        a,b=source.stat(),target.stat()
        require((a.st_dev,a.st_ino)==(b.st_dev,b.st_ino) and digest(target)==OVERLAY[name])
        entries=[r.split() for r in Path('/proc/self/mountinfo').read_text().splitlines()]
        matches=[r for r in entries if r[4]==str(target)]
        require(len(matches)==1 and 'ro' in matches[0][5].split(','))
    return {'schema':'altnet-startup-private-overlay-v1','diagnosticOnly':True,
        'privateNamespace':True,'readOnly':True,'rootOwnedPrivateTmpfs':True,'tmpfsLimitBytes':1048576,
        'original':ORIGINAL,'observed':OVERLAY}


def no_other_namespace_processes():
    own=os.readlink('/proc/self/ns/mnt')
    for path in Path('/proc').iterdir():
        if not path.name.isdecimal() or int(path.name)==os.getpid():continue
        try:link=os.readlink(path/'ns/mnt')
        except (FileNotFoundError,ProcessLookupError):continue
        require(link!=own)

def run_child(root,uid):
    receipt=mount(root,uid);code=1
    os.environ["ALTNET_STARTUP_OVERLAY"]="1"
    report=Path(os.environ['ALTNET_QA_RESULT']).absolute().with_suffix('.startup-runtime.json')
    require(report.parent==Path.cwd().resolve() and not report.exists() and not report.is_symlink())
    try:
        user=pwd.getpwuid(uid).pw_name
        code=subprocess.run(['runuser','-u',user,'--','/usr/bin/python3','-IBu',str(HERE/'external-air-duplex.py'),'call']).returncode
        return code
    finally:
        receipt['childExit']=code
        try:
            no_other_namespace_processes()
            for name in reversed(tuple(ORIGINAL)):
                target=BASE/name
                require(digest(target)==OVERLAY[name])
                subprocess.run(['umount','--',str(target)],check=True,timeout=10)
                regular(target,0);require(digest(target)==ORIGINAL[name])
            subprocess.run(['umount','--',str(root/'startup-private')],check=True,timeout=10)
            info=(root/'startup-private').lstat()
            require(info.st_uid==uid and stat.S_IMODE(info.st_mode)==0o700 and not list((root/'startup-private').iterdir()))
            receipt['namespaceCleanup']=True
        except Exception:
            receipt['namespaceCleanup']=False
            raise
        finally:
            fd=os.open(report,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            with os.fdopen(fd,'w') as stream:
                os.fchown(stream.fileno(),uid,pwd.getpwuid(uid).pw_gid)
                json.dump(receipt,stream);stream.write('\n')

def runner():
    require(os.geteuid()!=0 and set(OVERLAY)==set(ORIGINAL))
    root=Path(tempfile.mkdtemp(prefix='air-camera-startup-'));os.chmod(root,0o700)
    identity=root.stat()
    (root/'startup-private').mkdir(mode=0o700)
    for name,d in OVERLAY.items():
        source=HERE/'fixtures/camera-startup'/name
        require(not source.is_symlink() and digest(source)==d)
        target=root/('startup-'+name)
        with target.open('xb') as f:f.write(source.read_bytes())
        os.chmod(target,0o400)
    # No credentials in argv; only the already authorized transfer remains in
    # the child's private environment, exactly as in the original call step.
    try:
        script=Path(__file__).resolve().read_bytes()
        require(0<len(script)<=1024*1024)
        frozen='__file__='+repr(str(Path(__file__).resolve()))+'\n'+script.decode('utf-8')
        code=subprocess.run(['sudo','-n','--preserve-env=QA_TRANSFER,ALTNET_QA_RESULT,GITHUB_ACTIONS,RUNNER_ENVIRONMENT,RUNNER_TEMP',
            'unshare','--mount','--propagation','private','/usr/bin/python3','-IB',
            '-c',frozen,'child',str(root),str(os.getuid())]).returncode
        receipt=Path(os.environ['ALTNET_QA_RESULT']).absolute().with_suffix('.startup-runtime.json')
        require(receipt.is_file() and not receipt.is_symlink())
        value=json.loads(receipt.read_bytes())
        require(value.get('namespaceCleanup') is True and value.get('original')==ORIGINAL and value.get('observed')==OVERLAY)
        # A confirmed no-other-process namespace check preceded unmount. Delete
        # only our three regular source files and exact original temporary inode.
        require((root.stat().st_dev,root.stat().st_ino)==(identity.st_dev,identity.st_ino)
            and root.parent==Path(tempfile.gettempdir()).resolve()
            and set(p.name for p in root.iterdir())=={'startup-'+n for n in OVERLAY}|{'startup-private'})
        for name,d in OVERLAY.items():
            p=root/('startup-'+name);regular(p,os.geteuid(),0o400);require(digest(p)==d);p.unlink()
        (root/'startup-private').rmdir()
        root.rmdir()
        return code
    except Exception:
        # Unknown child status or absent receipt: retain the tiny owned files.
        # They are not confused with successful cleanup or deleted blindly.
        raise

if __name__=='__main__':
    if sys.argv[1:] == ['runner']:raise SystemExit(runner())
    require(len(sys.argv)==4 and sys.argv[1] in ('mount','child'))
    root=Path(sys.argv[2]);uid=int(sys.argv[3])
    if sys.argv[1]=='mount':mount(root,uid)
    else:raise SystemExit(run_child(root,uid))
