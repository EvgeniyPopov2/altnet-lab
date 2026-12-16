"""Добровольные копии в закрытом каталоге профиля Gecko на локальном томе Windows."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import sys
import time

import pywintypes
import win32file
from windows_mail import private_access
from replica_car import verify, part_name, stored_item, for_storage, unpack_pair, GROUPS, suggested_mib, needs_relief
from site_onion import MAX_CAR, site_cid

MIB = 1024**2
MAX_PINS = 256


def require(ok):
    if not ok:
        raise ValueError("Хранилище недоступно")


def directory(path):
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and not info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
            and path.resolve(strict=True) == path)


def tor_state(namespace):
    require(isinstance(namespace, str) and re.fullmatch('[a-f0-9]{64}', namespace))
    root = Path(os.environ.get("ALTNET_REPLICA_PROFILE", ""))
    require(root.is_absolute() and re.fullmatch('[a-zA-Z]:', root.drive)
            and win32file.GetDriveType(root.anchor) == win32file.DRIVE_FIXED)
    directory(root)
    return root / ("altnet-copies-" + namespace)


def read_file(path, limit):
    info = file_info(path)
    require(0 < info.st_size <= limit)
    with path.open('rb') as src:
        require(os.path.samestat(info, os.fstat(src.fileno())))
        data = src.read(limit+1)
    require(len(data) == info.st_size)
    return data


def file_info(path):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and not info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    return info


@contextmanager
def writing(state):
    try:
        win32file.CreateDirectory(str(state), private_access())
    except pywintypes.error as exc:
        if exc.winerror != 183:
            raise OSError() from exc
    directory(state)
    # Отдельные процессы панели и приёма используют одну блокировку без наследования.
    deadline = time.monotonic()+5
    while True:
        try:
            lock = win32file.CreateFile(str(state/"write.lock"), win32file.GENERIC_WRITE, 0,
                private_access(), win32file.OPEN_ALWAYS, win32file.FILE_FLAG_OPEN_REPARSE_POINT, None)
            break
        except pywintypes.error as exc:
            if exc.winerror != 32 or time.monotonic() > deadline:
                raise OSError() from exc
            time.sleep(.04)
    try:
        file_info(state/"write.lock")
        for path in state.iterdir():
            if re.fullmatch(r"\.pending-[0-9a-f]{24}",path.name):
                file_info(path)
                path.unlink()
        yield
    finally:
        lock.Close()


def store(path, data):
    tmp = path.parent/(".pending-"+secrets.token_hex(12))
    with tmp.open("xb") as f:
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def settings(state):
    try:
        directory(state)
        cfg = json.loads(read_file(state/"policy.json", 2048))
    except FileNotFoundError:
        return dict(quota=0, reserve=512*MIB, automatic=False)
    require(isinstance(cfg, dict) and set(cfg) in ({"quota","reserve","automatic"},{"quota","reserve","automatic","repair"},
            {"quota","reserve","automatic","repair","balance"},
            {"quota","reserve","automatic","repair","balance","assist","accept"})
            and all(type(cfg.get(k,False)) is bool for k in ("balance","assist","accept"))
            and type(cfg.get("repair",False)) is bool
            and type(cfg["automatic"]) is bool and all(type(cfg[k]) is int and
            0 <= cfg[k] <= 8388608*MIB for k in ("quota","reserve")))
    return cfg


def tor_status(state):
    cfg = settings(state)
    items = []
    if os.path.lexists(state):
        directory(state)
        for f in sorted(state.iterdir()):
            if f.suffix.lower() not in (".car",".p0",".p1",".p2"):
                continue
            size = file_info(f).st_size
            item = stored_item(f.name,size)
            require(item and 0 < size <= MAX_CAR and len(items) < MAX_PINS)
            items.append(item)
    used = sum(it["bytes"] for it in items)
    free = shutil.disk_usage(state.parent).free
    if not cfg["quota"]:
        cfg["suggestedMiB"]=suggested_mib(free,cfg["reserve"],used)
    return dict(**cfg, online=True, distribute=False, items=items, used=used, free=free,
                relief=needs_relief(cfg,used,free,len(items)),
                additional=max(0, min(cfg["quota"]-used, free-cfg["reserve"])))


def exclusion(state,cid):
    return state/("removed-"+hashlib.sha256(site_cid(cid).encode("ascii")).hexdigest())


def fits(status,size):
    return type(size) is int and 0 < size <= min(MAX_CAR,status["additional"]) and len(status["items"]) < MAX_PINS


def existing(state,cid):
    matches=[state/part_name(cid,g) for g in (None,*GROUPS) if os.path.lexists(state/part_name(cid,g))]
    require(len(matches)<=1)
    return matches[0] if matches else None


def accepts(state,cid,size):
    if not settings(state)["automatic"] or os.path.lexists(exclusion(state,cid)):
        return False
    status=tor_status(state)
    return not status["relief"] and not existing(state,cid) and fits(status,size)


def available(cid,*,state,group=None):
    return bool(settings(state)["quota"] and file_info(state/part_name(cid,group)).st_size)


def read(cid,*,state,group=None):
    require(available(cid,state=state,group=group))
    data = read_file(state/part_name(cid,group),MAX_CAR)
    if group is None:verify(data,cid)
    else:unpack_pair(data,cid,group)
    return data


def tor_control(command,stream):
    state = tor_state(command["namespace"])
    op = command["op"]
    if op == "status":
        return tor_status(state)
    require(op in ("configure","pin","mirror","unpin"))
    if op != "configure":
        cid = site_cid(command["cid"])
        group = command.get("group")
        require(group is None or op == "mirror")
        path = state/part_name(cid,group)
        if op != "unpin":
            data = for_storage(stream.read(MAX_CAR+1),cid,group,op=="mirror",
                               command.get("packed"),command.get("repair",False))
    with writing(state):
        if op == "configure":
            quota,reserve = command["quota"],command["reserve"]
            auto = command.get("automatic",False)
            repair = command.get("repair",False)
            balance=command.get("balance",False)
            assist,accept=command.get("assist",False),command.get("accept",False)
            require(type(assist) is bool and type(accept) is bool and command.get("extend",False) is False)
            require(type(balance) is bool and type(repair) is bool and type(auto) is bool and command.get("distribute",False) is False
                    and all(type(v) is int and 0 <= v <= 8388608 for v in (quota,reserve)))
            cfg = dict(quota=quota*MIB,reserve=reserve*MIB,automatic=auto and quota>0,
                       repair=auto and quota>0 and repair,balance=auto and quota>0 and balance,
                       assist=auto and quota>0 and assist,accept=auto and quota>0 and accept)
            store(state/"policy.json",json.dumps(cfg).encode("ascii"))
        elif op == "unpin":
            path = existing(state,cid)
            require(path)
            file_info(path)
            store(exclusion(state,cid),b'1')
            path.unlink()
        else:
            status = tor_status(state)
            require(status["quota"] and (op != "mirror" or status["automatic"] and not status["relief"]
                    and not os.path.lexists(exclusion(state,cid))))
            require(not command.get("repair") or status.get("repair") is True)
            if command.get("via"):
                require(op=="mirror" and group is None and not command.get("repair") and status.get("accept") is True)
            require(existing(state,cid) in (None,path))
            if os.path.lexists(path):
                read(cid,state=state,group=group)
            else:
                require(fits(status,len(data)))
                store(path,data)
        return tor_status(state)


if __name__ == "__main__":
    try:
        request = json.loads(sys.stdin.buffer.readline(1024))
        if sys.argv[1:] == ["tor-read"] and request["op"] == "local":
            sys.stdout.buffer.write(read(request["cid"],state=tor_state(request["namespace"])))
        elif sys.argv[1:] == ["tor"]:
            print(json.dumps(tor_control(request,sys.stdin.buffer)))
        else:
            sys.exit(1)
    except (OSError,ValueError,TypeError,KeyError,pywintypes.error):
        sys.exit(1)
