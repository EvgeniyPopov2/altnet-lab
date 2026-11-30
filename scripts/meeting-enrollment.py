"""Настройка издателя, зеркала и регистрации в частной сети AltNet."""
import argparse
import fcntl
import grp
import json
import os
from pathlib import Path
import runpy
import tempfile

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

module=Path(__file__).resolve().with_name("meeting_catalog.py")
if not module.is_file():
    module=Path(__file__).resolve().parents[1]/"browser/tor-browser/linux/meeting_catalog.py"
api=runpy.run_path(str(module))
host=Path("/etc/altnet-meeting-catalog/host.json")
member=api["NETWORK"]


def write(path,value,group=None):
    path.parent.mkdir(exist_ok=True,parents=True,mode=0o755 if group else 0o700)
    fd,name=tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,"w") as out:
            if group:
                os.fchown(fd,0,grp.getgrnam(group).gr_gid)
                os.fchmod(fd,0o640)
            json.dump(value,out)
            out.flush()
            os.fsync(fd)
        os.replace(name,path)
    finally:Path(name).unlink(missing_ok=True)


def main(args):
    if args.op=="publish":
        rows=json.loads(args.registry.read_bytes())
        api["entries"](rows)
        mirrors=api["mirrors"](args.mirrors)
        if host.exists():
            config=json.loads(host.read_bytes())
            if config["role"]!="publisher":raise ValueError("Узел уже настроен как зеркало")
        else:
            seed=os.urandom(32)
            public=Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)
            config=dict(role="publisher",seed=seed.hex(),issuer=public.hex(),readKey=os.urandom(32).hex())
        write(host,dict(config,services=rows))
        write(args.enrollment,dict(issuer=config["issuer"],readKey=config["readKey"],mirrors=mirrors))
    elif args.op=="mirror":
        issuer=api["key"](args.issuer).hex()
        if host.exists():
            old=json.loads(host.read_bytes())
            if old["role"]!="mirror" or old["issuer"]!=issuer:raise ValueError("Узел уже зарегистрирован в другой роли или сети")
        write(host,dict(role="mirror",issuer=issuer,upstream=api["mirrors"](args.upstream)))
    else:
        raw=json.loads(args.file.read_bytes())
        config=dict(issuer=api["key"](raw["issuer"]).hex(),readKey=api["key"](raw["readKey"]).hex(),mirrors=api["mirrors"](raw["mirrors"]))
        if member.exists() and json.loads(member.read_bytes())["issuer"]!=config["issuer"]:
            raise ValueError("Клиент уже зарегистрирован в другой сети")
        write(member,config,args.group)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="op",required=True)
    pub=sub.add_parser("publish")
    pub.add_argument("registry",type=Path)
    pub.add_argument("enrollment",type=Path)
    pub.add_argument("mirrors",nargs="+")
    mirror=sub.add_parser("mirror")
    mirror.add_argument("issuer")
    mirror.add_argument("upstream",nargs="+")
    join=sub.add_parser("join")
    join.add_argument("file",type=Path)
    join.add_argument("--group",required=True)
    args=p.parse_args()
    if os.geteuid()!=0:p.error("Нужны права администратора")
    with Path("/run/lock/altnet-meeting-enrollment.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        main(args)
