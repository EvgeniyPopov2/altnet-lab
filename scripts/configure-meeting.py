"""Provision a private AltNet fast-profile directory from a trusted administration channel."""
import argparse
import grp
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import ssl
import subprocess
import tempfile
import fcntl


def checked(row):
    if not isinstance(row,dict) or set(row)!={"address","pin","access"}:
        raise ValueError("Некорректное описание службы")
    ip=ipaddress.IPv6Address(row["address"])
    if ip not in ipaddress.IPv6Network("200::/8") or ip.scope_id is not None:
        raise ValueError("Нужен адрес службы Yggdrasil")
    if not all(isinstance(row[k],str) and re.fullmatch("[0-9a-f]{64}",row[k]) for k in ("pin","access")):
        raise ValueError("Некорректный отпечаток или ключ доступа")
    return {**row,"address":str(ip)}


def export(path):
    state=Path("/var/lib/altnet-meeting")
    ip=subprocess.check_output(["/usr/sbin/yggdrasil","-useconffile",str(state/"router.json"),"-address"],text=True).strip()
    cert=ssl.PEM_cert_to_DER_cert((state/"tls/cert.pem").read_text())
    item=checked(dict(address=ip,pin=hashlib.sha256(cert).hexdigest(),access=(state/"tls/access").read_text().strip()))
    fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    with os.fdopen(fd,"w") as output:
        json.dump(item,output)
        output.flush()
        os.fsync(output.fileno())


def install(path,group):
    if path.stat().st_size>8192:
        raise ValueError("Файл слишком велик")
    entry=checked(json.loads(path.read_bytes()))
    gid=grp.getgrnam(group).gr_gid
    dest=Path("/etc/altnet-browser/meeting.json")
    dest.parent.mkdir(exist_ok=True,mode=0o755)
    with (dest.parent/".meeting.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        old=json.loads(dest.read_bytes()) if dest.exists() else []
        if not isinstance(old,list):raise ValueError("Некорректная конфигурация")
        items={row["address"]:row for row in map(checked,old)}
        if entry["address"] in items and items[entry["address"]]!=entry:
            raise ValueError("Ключ действующей службы изменился. Проверьте смену ключа с администратором")
        items[entry["address"]]=entry
        if len(items)>8:raise ValueError("Клиент поддерживает до восьми служб встречи")
        fd,name=tempfile.mkstemp(dir=dest.parent)
        try:
            with os.fdopen(fd,"w") as output:
                os.fchown(fd,0,gid)
                os.fchmod(fd,0o640)
                json.dump(list(items.values()),output)
                output.flush()
                os.fsync(fd)
            os.replace(name,dest)
        finally:
            Path(name).unlink(missing_ok=True)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="op",required=True)
    sub.add_parser("export").add_argument("file",type=Path)
    imp=sub.add_parser("import")
    imp.add_argument("file",type=Path)
    imp.add_argument("--group",required=True,help="Локальная группа пользователей клиента")
    args=p.parse_args()
    if os.geteuid()!=0:p.error("Нужны права администратора Ubuntu")
    if args.op=="export":export(args.file)
    else:install(args.file,args.group)
