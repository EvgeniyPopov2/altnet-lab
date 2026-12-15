"""Добровольные реплики публичных CAR. Квота защищает все записи одного узла AltNet."""
import argparse
import base64
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import tempfile

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from site_onion import MAX_CAR, site_cid

STATE=Path.home()/".local/share/altnet/replica-policy"
GIB=2**30
NOFOLLOW=os.O_NOFOLLOW
DIRECTORY=os.O_RDONLY|os.O_DIRECTORY|NOFOLLOW


def varint(buf,pos):
    number=0
    for i in range(5):
        if pos>=len(buf):break
        byte=buf[pos];pos+=1
        number|=(byte&127)<<(7*i)
        if byte<128:
            if i and not byte:break
            return number,pos
    raise ValueError("Некорректная длина записи CAR")


def verify(data,cid):
    cid=site_cid(cid)
    root=base64.b32decode(cid[1:].upper()+"="*(-len(cid[1:])%8))
    header=b"\xa2\x65roots\x81\xd8\x2a\x58\x25\x00"+root+b"\x67version\x01"
    size,pos=varint(data,0)
    if not 0<len(data)<=MAX_CAR or size!=len(header) or data[pos:pos+size]!=header:
        raise ValueError("Корневой CID или заголовок CAR не совпал")
    pos+=size
    seen=set()
    while pos<len(data):
        size,pos=varint(data,pos)
        end=pos+size
        if size<34 or end>len(data) or len(seen)>=65536:raise ValueError("Повреждён блок CAR")
        if data[pos:pos+2]==b"\x12\x20":
            block=data[pos:pos+34]
        else:
            block=data[pos:pos+36]
            if len(block)!=36 or block[0]!=1 or block[1] not in (0x55,0x70,0x71) or block[2:4]!=b"\x12\x20":
                raise ValueError("Неподдерживаемая версия CID")
        if size<len(block) or block in seen or hashlib.sha256(memoryview(data)[pos+len(block):end]).digest()!=block[-32:]:
            raise ValueError("Содержимое блока не соответствует CID")
        seen.add(block)
        pos=end
    if root not in seen:raise ValueError("Корневой блок отсутствует")


@contextmanager
def policy_lock():
    STATE.mkdir(mode=0o700,parents=True,exist_ok=True)
    with (STATE/"lock").open("a+b") as f:
        fcntl.flock(f,fcntl.LOCK_EX)
        yield


def settings():
    try:return json.loads((STATE/"policy.json").read_text())
    except FileNotFoundError:return None


@contextmanager
def store(cfg):
    fd=os.open(cfg["path"],DIRECTORY)
    try:
        s=os.fstat(fd)
        if (s.st_dev,s.st_ino)!=(cfg["device"],cfg["inode"]):
            raise ValueError("Выбранный том отключён или заменён")
        yield fd
    finally:os.close(fd)


def configure(directory,quota,reserve):
    if any(type(n) is not int or not 0<=n<2**63 for n in (quota,reserve)):
        raise ValueError("Проверьте квоту и резерв")
    with policy_lock():
        cfg=settings()
        path=Path(directory)
        if not path.is_absolute():raise ValueError("Нужен абсолютный путь")
        if (quota or not cfg) and path.resolve(strict=True)!=path:raise ValueError("Нужен доступный путь без ссылок")
        if cfg:
            if str(path)!=cfg["parent"]:raise ValueError("Политика привязана к существующему тому")
            if quota:
                with store(cfg):pass
        else:
            parent=os.open(path,DIRECTORY)
            try:
                name="altnet-replicas-"+secrets.token_hex(12)
                os.mkdir(name,mode=0o700,dir_fd=parent)
                s=os.stat(name,dir_fd=parent,follow_symlinks=False)
            finally:os.close(parent)
            cfg=dict(parent=str(path),path=str(path/name),device=s.st_dev,inode=s.st_ino)
        cfg.update(quota=quota,reserve=reserve)
        with tempfile.NamedTemporaryFile(mode="w",dir=STATE,delete=False) as f:
            tmp=Path(f.name)
            try:
                json.dump(cfg,f);f.flush();os.fsync(f.fileno())
            except BaseException:
                tmp.unlink(missing_ok=True);raise
        try:os.replace(tmp,STATE/"policy.json")
        finally:tmp.unlink(missing_ok=True)


def capacity(fd,cfg):
    used=0
    for name in os.listdir(fd):
        s=os.stat(name,dir_fd=fd,follow_symlinks=False)
        if not stat.S_ISREG(s.st_mode):raise ValueError("Хранилище содержит недопустимый объект")
        used+=s.st_size
    v=os.fstatvfs(fd)
    free=v.f_bavail*v.f_frsize
    return dict(used=used,quota=cfg["quota"],reserve=cfg["reserve"],free=free,
                additional=max(0,min(cfg["quota"]-used,free-cfg["reserve"])))


def pin(cid,data):
    verify(data,cid)
    with policy_lock():
        cfg=settings()
        if not cfg or not cfg["quota"]:raise ValueError("Выделите место для публичных реплик")
        with store(cfg) as fd:
            name=cid+".car"
            for entry in os.listdir(fd):
                if re.fullmatch(r"\.pending-[0-9a-f]{24}",entry):os.unlink(entry,dir_fd=fd)
            try:
                prior=os.open(name,os.O_RDONLY|os.O_NONBLOCK|NOFOLLOW,dir_fd=fd)
            except FileNotFoundError:prior=None
            if prior is not None:
                with os.fdopen(prior,"rb") as f:
                    if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):raise ValueError("Ожидался обычный файл CAR")
                    verify(f.read(MAX_CAR+1),cid)
                return
            if len(data)>capacity(fd,cfg)["additional"]:raise ValueError("Квота исчерпана или достигнут резерв тома")
            # Единственный писатель держит локальную блокировку до атомарного появления файла.
            tmp=".pending-"+secrets.token_hex(12)
            try:
                with os.fdopen(os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|NOFOLLOW,0o600,dir_fd=fd),"wb") as f:
                    f.write(data);f.flush();os.fsync(f.fileno())
                os.replace(tmp,name,src_dir_fd=fd,dst_dir_fd=fd)
                os.fsync(fd)
            finally:
                try:os.unlink(tmp,dir_fd=fd)
                except FileNotFoundError:pass


def read(cid):
    site_cid(cid)
    cfg=settings()
    if not cfg or not cfg["quota"]:raise FileNotFoundError()
    with store(cfg) as fd:
        with os.fdopen(os.open(cid+".car",os.O_RDONLY|os.O_NONBLOCK|NOFOLLOW,dir_fd=fd),"rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):raise ValueError("Ожидался обычный файл CAR")
            data=f.read(MAX_CAR+1)
    verify(data,cid)
    return data


def available(cid):
    cfg=settings()
    if not cfg or not cfg["quota"]:return False
    with store(cfg) as fd:
        return stat.S_ISREG(os.stat(site_cid(cid)+".car",dir_fd=fd,follow_symlinks=False).st_mode)


def status():
    cfg=settings()
    if not cfg:return {"quota":0,"used":0,"additional":0}
    try:
        with store(cfg) as fd:return {**capacity(fd,cfg),"directory":cfg["parent"],"online":True}
    except (OSError,ValueError):
        return {"quota":cfg["quota"],"reserve":cfg["reserve"],"directory":cfg["parent"],
                "used":None,"additional":0,"online":False}


if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    sub=ap.add_subparsers(dest="op",required=True)
    config=sub.add_parser("configure")
    config.add_argument("directory",type=Path)
    config.add_argument("--quota-gib",required=True,type=int)
    config.add_argument("--reserve-gib",required=True,type=int)
    sub.add_parser("status")
    put=sub.add_parser("pin");put.add_argument("cid")
    remove=sub.add_parser("unpin");remove.add_argument("cid")
    args=ap.parse_args()
    if args.op=="configure":configure(args.directory,args.quota_gib*GIB,args.reserve_gib*GIB)
    elif args.op=="pin":pin(args.cid,sys.stdin.buffer.read(MAX_CAR+1))
    elif args.op=="unpin":
        with policy_lock(),store(settings()) as fd:os.unlink(site_cid(args.cid)+".car",dir_fd=fd)
    print(json.dumps(status()))

