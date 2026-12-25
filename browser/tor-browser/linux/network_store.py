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
import time

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from site_onion import MAX_CAR, site_cid
from replica_car import verify, part_name, stored_item, for_storage, unpack_pair, GROUPS, suggested_mib, needs_relief

STATE=Path.home()/".local/share/altnet/replica-policy"
GIB=2**30
MIB=2**20
MAX_PINS=256
NOFOLLOW=os.O_NOFOLLOW
DIRECTORY=os.O_RDONLY|os.O_DIRECTORY|NOFOLLOW


@contextmanager
def policy_lock(state=None):
    state=state or STATE
    state.mkdir(mode=0o700,parents=True,exist_ok=True)
    if state.resolve(strict=True)!=state or state.stat().st_uid!=os.getuid():
        raise ValueError("Небезопасный каталог политики")
    with os.fdopen(os.open(state/"lock",os.O_CREAT|os.O_RDWR|NOFOLLOW,0o600),"r+b") as f:
        fcntl.flock(f,fcntl.LOCK_EX)
        yield


def settings(state=None):
    directory=state or STATE
    try:
        with os.fdopen(os.open(directory/"policy.json",os.O_RDONLY|NOFOLLOW|os.O_NONBLOCK),"rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):raise ValueError()
            cfg=json.loads(f.read(16384))
        if state and state!=STATE and (cfg["parent"]!=str(state) or Path(cfg["path"]).parent!=state or
                      not re.fullmatch(r"altnet-replicas-[0-9a-f]{24}",Path(cfg["path"]).name)):
            raise ValueError()
        return cfg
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


def save_policy(state,cfg,name="policy.json"):
    with tempfile.NamedTemporaryFile(mode="w",dir=state,delete=False) as f:
        tmp=Path(f.name)
        try:
            json.dump(cfg,f);f.flush();os.fsync(f.fileno())
        except BaseException:
            tmp.unlink(missing_ok=True);raise
    try:
        os.replace(tmp,state/name)
        fd=os.open(state,DIRECTORY)
        try:os.fsync(fd)
        finally:os.close(fd)
    finally:tmp.unlink(missing_ok=True)


def configure(directory,quota,reserve,*,state=None,automatic=None,distribute=None,striped=None,repair=None,balance=None,
              extend=None,assist=None,accept=None):
    if any(type(n) is not int or not 0<=n<2**63 for n in (quota,reserve)):
        raise ValueError("Проверьте квоту и резерв")
    if any(v is not None and type(v) is not bool for v in (automatic,distribute,striped,repair,balance,extend,assist,accept)):
        raise ValueError()
    with policy_lock(state):
        cfg=settings(state)
        path=Path(directory)
        if state and path!=state:raise ValueError()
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
        if state:
            if automatic is not None:cfg["automatic"]=automatic
            if distribute is not None:cfg["distribute"]=distribute
            if striped is not None:cfg["striped"]=striped
            if repair is not None:cfg["repair"]=repair
            if not quota:cfg["automatic"]=False
            if balance is not None:cfg["balance"]=balance
            for name,value in (("extend",extend),("assist",assist),("accept",accept)):
                if value is not None:cfg[name]=value
            if not cfg.get("distribute") or cfg.get("striped"):cfg["extend"]=False
            if not cfg.get("automatic"):
                cfg["assist"]=cfg["accept"]=False
                cfg["repair"]=False
                cfg["balance"]=False
        if not state and not quota and (STATE/"contacts.json").exists():
            # Изменение квоты хранителя не выключает публикацию автора.
            with os.fdopen(os.open(STATE/"contacts.json",os.O_RDONLY|NOFOLLOW),"rb") as f:
                rights=json.loads(f.read(512))
            rights.update(automatic=False,assist=False,accept=False)
            save_policy(STATE,rights,"contacts.json")
        save_policy(state or STATE,cfg)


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


def exclusion(state,cid):
    return state/("removed-"+hashlib.sha256(site_cid(cid).encode("ascii")).hexdigest())


def allowed(state,cfg,cid):
    return bool(cfg and cfg["quota"] and cfg.get("automatic") is True
                and not os.path.lexists(exclusion(state,cid)))


def existing(entries,cid):
    matches=[part_name(cid,g) for g in (None,*GROUPS) if part_name(cid,g) in entries]
    if len(matches)>1:raise ValueError()
    return matches[0] if matches else None


def consent(issuer):
    # Разрешения быстрого профиля привязаны к владельцу. Рабочие ключи сюда не попадают.
    if not isinstance(issuer,str) or not re.fullmatch("[0-9a-f]{64}",issuer):raise ValueError()
    token=hashlib.sha256(issuer.encode("ascii")).hexdigest()
    result=dict(automatic=False,distribute=False,extend=False,assist=False,accept=False)
    try:
        with os.fdopen(os.open(STATE/"contacts.json",os.O_RDONLY|NOFOLLOW|os.O_NONBLOCK),"rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):raise ValueError()
            value=json.loads(f.read(512))
        if isinstance(value,dict) and value.get("owner")==token:
            result.update({key:value.get(key) is True for key in result})
            if not result["automatic"]:result.update(assist=False,accept=False)
            if not result["distribute"]:result["extend"]=False
    except FileNotFoundError:pass
    return dict(result,owner=token)


def set_consent(issuer,automatic,distribute,*,extend=False,assist=False,accept=False):
    if any(type(x) is not bool for x in (automatic,distribute,extend,assist,accept)):raise ValueError()
    if (extend and not distribute) or ((assist or accept) and not automatic):raise ValueError()
    with policy_lock():
        opts=consent(issuer)
        if automatic and not (settings() or {}).get("quota"):raise ValueError()
        opts.update(automatic=automatic,distribute=distribute,extend=extend,assist=assist,accept=accept)
        save_policy(STATE,opts,"contacts.json")


def fast_policy(issuer,cfg):
    if not cfg or not cfg["quota"] or not consent(issuer)["automatic"]:return None
    return dict(cfg,automatic=True,balance=True)


def fast_remove(cid):
    cid=site_cid(cid)
    with policy_lock(),store(settings()) as fd:
        name=cid+".car"
        os.stat(name,dir_fd=fd,follow_symlinks=False)
        # Отказ от CID сохраняется до ручного закрепления и переживает перезапуск.
        marker=exclusion(STATE,cid)
        try:os.close(os.open(marker,os.O_CREAT|os.O_EXCL|os.O_WRONLY|NOFOLLOW,0o600))
        except FileExistsError:pass
        os.unlink(name,dir_fd=fd)
        os.fsync(fd)


def accepts(state,cid,size,*,issuer=None):
    cfg=settings(state)
    if issuer is not None:
        if state!=STATE:raise ValueError()
        cfg=fast_policy(issuer,cfg)
    if type(size) is not int or not 0<size<=MAX_CAR or not allowed(state,cfg,cid):return False
    with store(cfg) as fd:
        entries=os.listdir(fd)
        space=capacity(fd,cfg)
        return (not existing(entries,cid) and len(entries)<MAX_PINS and size<=space["additional"]
                and not needs_relief(cfg,space["used"],space["free"],len(entries)))


def pin(cid,data,*,state=None,automatic=False,group=None,packed=None,repair=False,issuer=None,via=False,film_parts=None):
    data=for_storage(data,cid,group,automatic,packed,repair)
    name=part_name(cid,group)
    with policy_lock(state):
        cfg=settings(state)
        if not cfg or not cfg["quota"]:raise ValueError("Выделите место для публичных реплик")
        if via:
            permitted=consent(issuer)["accept"] if issuer else (
                state and state!=STATE and cfg.get("accept") is True)
            if not permitted or not automatic or group is not None or repair:
                raise ValueError("Приём через знакомых отключён")
        if issuer is not None:
            if state!=STATE or not automatic or group is not None:raise ValueError()
            cfg=fast_policy(issuer,cfg)
        if automatic and (not state or not allowed(state,cfg,cid)):raise ValueError("Автоприём отключён")
        if repair and cfg.get("repair") is not True:raise ValueError("Восстановление отключено")
        with store(cfg) as fd:
            # Повторно проверяем тома под той же блокировкой, что и запись оглавления.
            if film_parts is not None:
                if automatic or group is not None or not isinstance(film_parts,list) or not 1<=len(film_parts)<=130:
                    raise ValueError()
                for part in film_parts:read(part,state=state)
            if existing(os.listdir(fd),cid) not in (None,name):raise ValueError()
            for entry in os.listdir(fd):
                if re.fullmatch(r"\.pending-[0-9a-f]{24}",entry):os.unlink(entry,dir_fd=fd)
            try:
                prior=os.open(name,os.O_RDONLY|os.O_NONBLOCK|NOFOLLOW,dir_fd=fd)
            except FileNotFoundError:prior=None
            if prior is not None:
                with os.fdopen(prior,"rb") as f:
                    if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):raise ValueError("Ожидался обычный файл CAR")
                    prior_data=f.read(MAX_CAR+1)
                    if group is None:verify(prior_data,cid)
                    else:unpack_pair(prior_data,cid,group)
                return
            if state and len(os.listdir(fd))>=MAX_PINS:raise ValueError("Достигнут предел числа копий")
            space=capacity(fd,cfg)
            if automatic and needs_relief(cfg,space["used"],space["free"],len(os.listdir(fd))):
                raise ValueError("Автоприём приостановлен")
            if len(data)>space["additional"]:raise ValueError("Квота исчерпана или достигнут резерв тома")
            # Единственный писатель держит локальную блокировку до атомарного появления файла.
            tmp=".pending-"+secrets.token_hex(12)
            try:
                with os.fdopen(os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|NOFOLLOW,0o600,dir_fd=fd),"wb") as f:
                    f.write(data);f.flush();os.fsync(f.fileno())
                os.replace(tmp,name,src_dir_fd=fd,dst_dir_fd=fd)
                if state is None:exclusion(STATE,cid).unlink(missing_ok=True)
                os.fsync(fd)
            finally:
                try:os.unlink(tmp,dir_fd=fd)
                except FileNotFoundError:pass


def read(cid,*,state=None,group=None):
    site_cid(cid)
    cfg=settings(state)
    if not cfg or not cfg["quota"]:raise FileNotFoundError()
    with store(cfg) as fd:
        with os.fdopen(os.open(part_name(cid,group),os.O_RDONLY|os.O_NONBLOCK|NOFOLLOW,dir_fd=fd),"rb") as f:
            s=os.fstat(f.fileno())
            if not stat.S_ISREG(s.st_mode) or s.st_nlink!=1:raise ValueError("Ожидался обычный файл CAR")
            data=f.read(MAX_CAR+1)
    if group is None:verify(data,cid)
    else:unpack_pair(data,cid,group)
    return data


def available(cid,*,state=None,group=None):
    cfg=settings(state)
    if not cfg or not cfg["quota"]:return False
    with store(cfg) as fd:
        try:s=os.stat(part_name(cid,group),dir_fd=fd,follow_symlinks=False)
        except FileNotFoundError:return False
        return stat.S_ISREG(s.st_mode) and s.st_nlink==1


def status():
    cfg=settings()
    if not cfg:return {"quota":0,"used":0,"additional":0}
    try:
        with store(cfg) as fd:
            # Статистика быстрого профиля отдельно от добровольных копий Tor.
            space=capacity(fd,cfg)
            items=[]
            for name in os.listdir(fd):
                if not re.fullmatch(r"b[a-z2-7]{58}\.car",name):continue
                info=os.stat(name,dir_fd=fd,follow_symlinks=False)
                if info.st_nlink!=1 or not stat.S_ISREG(info.st_mode):raise ValueError()
                items.append(stored_item(name,info.st_size))
            items.sort(key=lambda i:(-i["bytes"],i["cid"]))
            return dict(**space,directory=cfg["parent"],online=True,count=len(items),items=items[:64])
    except (OSError,ValueError):
        return {"quota":cfg["quota"],"reserve":cfg["reserve"],"directory":cfg["parent"],
                "used":None,"additional":0,"online":False}


def tor_state(namespace):
    # Область выбирает разблокированный нативный профиль, а не страница сайта.
    if not isinstance(namespace,str) or not re.fullmatch("[a-f0-9]{64}",namespace):
        raise ValueError()
    path=STATE.parent/"tor-replicas"/namespace
    if path.resolve()!=path:raise ValueError()
    return path


def tor_status(state):
    cfg=settings(state)
    if not cfg:
        folder=next((p for p in (state,*state.parents) if p.exists()),None)
        try:
            fs=os.statvfs(folder)
            free=fs.f_bavail*fs.f_frsize
            suggested=suggested_mib(free,512*MIB)
        except (OSError,TypeError):
            free=None
            suggested=0
        return dict(quota=0,reserve=512*MIB,used=0,free=free,additional=0,online=free is not None,items=[],
                    suggestedMiB=suggested,automatic=False,distribute=False)
    flags={name:cfg.get(name) is True for name in
           ("automatic","distribute","balance","repair","striped","extend","assist","accept")}
    try:
        with store(cfg) as fd:
            usage=capacity(fd,cfg)
            items=[]
            for name in sorted(os.listdir(fd)):
                if not name.endswith((".car",".p0",".p1",".p2")):continue
                s=os.stat(name,dir_fd=fd,follow_symlinks=False)
                if s.st_nlink!=1 or not stat.S_ISREG(s.st_mode) or not 0<s.st_size<=MAX_CAR:
                    raise ValueError()
                items.append(stored_item(name,s.st_size))
                if len(items)>MAX_PINS:raise ValueError()
            if not cfg["quota"]:
                usage["suggestedMiB"]=suggested_mib(usage["free"],cfg["reserve"],usage["used"])
            return dict(**usage,**flags,online=True,items=items,
                        relief=needs_relief(cfg,usage["used"],usage["free"],len(items)))
    except (OSError,ValueError):
        return dict(quota=cfg["quota"],reserve=cfg["reserve"],used=None,additional=0,online=False,items=[],**flags)


def distributable(state):
    """Строго текущий публичный сайт AltNet. Подписанную подборку сверяет владелец сеанса."""
    cfg=settings(state)
    if not cfg or cfg.get("distribute") is not True:return None
    root=STATE.parent/"published-car"
    active=root/"current"
    if root.resolve()!=root or (root/"paused").exists():return None
    try:
        with os.fdopen(os.open(active,os.O_RDONLY|NOFOLLOW|os.O_NONBLOCK),"rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):return None
            cid,mode=f.read(256).decode("ascii").split()
        if mode not in ("tor","both"):return None
        if base64.b32decode(site_cid(cid)[1:].upper()+"======")[1]!=0x71:return None
        info=(root/(cid+".car")).lstat()
        if stat.S_ISREG(info.st_mode) and info.st_nlink==1 and 0<info.st_size<=MAX_CAR:
            plan={"cid":cid,"bytes":info.st_size}
            if cfg.get("striped") is True:plan["striped"]=True
            return plan
    except (OSError,ValueError):
        return None


def tor_control(command,stream):
    state=tor_state(command["namespace"])
    op=command["op"]
    if op=="configure":
        quota,reserve=command["quota"],command["reserve"]
        if not all(type(v) is int and 0<=v<=8388608 for v in (quota,reserve)):raise ValueError()
        configure(state,quota*MIB,reserve*MIB,state=state,automatic=command.get("automatic"),
                  distribute=command.get("distribute"),striped=command.get("striped"),repair=command.get("repair"),balance=command.get("balance"),
                  extend=command.get("extend"),assist=command.get("assist"),accept=command.get("accept"))
    elif op in ("pin","mirror"):
        pin(command["cid"],stream.read(MAX_CAR+1),state=state,automatic=op=="mirror",group=command.get("group"),
            packed=command.get("packed"),repair=command.get("repair",False),via=command.get("via",False))
    elif op=="unpin":
        cid=site_cid(command["cid"])
        with policy_lock(state):
            cfg=settings(state)
            with store(cfg) as fd:
                # Удалённый вручную сайт не должен вернуться при следующем
                # опросе или по завершении уже начатой фоновой загрузки.
                name=existing(os.listdir(fd),cid)
                if not name:raise FileNotFoundError()
                os.stat(name,dir_fd=fd,follow_symlinks=False)
                try:
                    marker=os.open(exclusion(state,cid),os.O_CREAT|os.O_EXCL|os.O_WRONLY|NOFOLLOW,0o600)
                    os.close(marker)
                    directory=os.open(state,DIRECTORY)
                    try:os.fsync(directory)
                    finally:os.close(directory)
                except FileExistsError:pass
                os.unlink(name,dir_fd=fd)
                os.fsync(fd)
    elif op!="status":raise ValueError()
    status=tor_status(state)
    if status["distribute"]:status["publication"]=distributable(state)
    return status


# Вне каталога раздачи. Только после явного закрепления в панели.
# До восьми небольших оглавлений на владельца. Пути исходных файлов не записываются.
def check_schedule(value):
    if not isinstance(value,dict) or set(value)!={"enabled","days","start","end","sharingPaused"}:
        raise ValueError()
    if any(type(value[k]) is not bool for k in ("enabled","sharingPaused")):raise ValueError()
    if any(type(value[k]) is not int or not 0<=value[k]<1440 for k in ("start","end")):raise ValueError()
    if type(value["days"]) is not int or not 1<=value["days"]<=127:raise ValueError()
    return value


def schedule_name(token):
    if not isinstance(token,str) or not re.fullmatch("[a-f0-9]{64}",token):raise ValueError()
    return "hours-"+hashlib.sha256(token.encode("ascii")).hexdigest()+".json"


def read_schedule(directory,token):
    try:
        with os.fdopen(os.open(directory/schedule_name(token),os.O_RDONLY|NOFOLLOW|os.O_NONBLOCK),"rb") as f:
            s=os.fstat(f.fileno())
            if not stat.S_ISREG(s.st_mode) or s.st_nlink!=1 or s.st_uid!=os.getuid() or s.st_size>1024:raise ValueError()
            return check_schedule(json.loads(f.read(1024)))
    except FileNotFoundError:return None


def in_window(rule,now=None):
    if not rule or not rule["enabled"]:return True
    # Единые часы UTC для Gecko и обоих процессов, включая переход через полночь.
    t=time.gmtime(now)
    day=t.tm_wday
    minute=t.tm_hour*60+t.tm_min
    start,end=rule["start"],rule["end"]
    if start<end and not start<=minute<end:return False
    if start>end:
        if end<=minute<start:return False
        if minute<end:day=(day-1)%7
    return bool(rule["days"] & (1<<day))


def cpu_ticks(path=Path("/proc/stat")):
    with path.open(encoding="ascii") as source:
        values=source.readline(512).split()
    if not values or values[0]!="cpu" or len(values)<5:raise ValueError()
    # guest и guest_nice уже входят в user и nice. Ожидание ввода не занимает ядро.
    counters=list(map(int,values[1:9]))
    return sum(counters),sum(counters[3:5])


def battery_state(root=Path("/sys/class/power_supply")):
    cells=[]
    for device in root.iterdir():
        try:
            if (device/"type").read_text().strip()!="Battery":continue
            if (device/"scope").is_file() and (device/"scope").read_text().strip()=="Device":continue
            if (device/"present").is_file() and (device/"present").read_text().strip()=="0":continue
            level=int((device/"capacity").read_text())
            state=(device/"status").read_text().strip()
            if 0<=level<=100:cells.append((level,state))
        except (OSError,ValueError):continue
    draining=[level for level,state in cells if state=="Discharging"]
    if draining:return min(draining),True
    if not cells:return None,None
    return min(level for level,_ in cells),False if all(s in ("Charging","Full","Not charging") for _,s in cells) else None


def cgroup_memory(total,available,membership=Path("/proc/self/cgroup"),root=Path("/sys/fs/cgroup")):
    """Учитываем собственный лимит и общую память родительских служб cgroup v2."""
    try:
        with membership.open(encoding="utf-8",errors="surrogateescape") as f:
            entry=next((line[3:].rstrip("\n") for line in f if line.startswith("0::")),None)
    except OSError:
        return total,available
    if not entry or not entry.startswith("/") or ".." in entry.split("/"):
        return total,available
    group=root/entry.lstrip("/")
    while True:
        try:
            used=int((group/"memory.current").read_text(encoding="ascii"))
            if used<0:raise ValueError()
        except (OSError,ValueError):
            used=None
        if used is not None:
            for field in ("memory.max","memory.high"):
                try:
                    value=(group/field).read_text(encoding="ascii").strip()
                    if value=="max":continue
                    cap=int(value)
                    if cap<0:continue
                except (OSError,ValueError):
                    continue
                total=min(total,max(1,cap//MIB))
                available=min(available,max(0,cap-used)//MIB)
        if group==root:break
        group=group.parent
    return total,available


def memory_state(path=None):
    running=path is None
    if running:path=Path("/proc/meminfo")
    with path.open(encoding="ascii") as f:
        values={}
        for line in f:
            parts=line.split()
            if len(parts)==3 and parts[0] in ("MemTotal:","MemAvailable:") and parts[2]=="kB":
                values[parts[0]]=int(parts[1])
            if len(values)==2:break
    total=values.get("MemTotal:",0)
    available=values.get("MemAvailable:",-1)
    if not 0<=available<=total or total<1024:raise ValueError()
    host=total//1024,available//1024
    return cgroup_memory(*host) if running else host


def temperature(root=Path("/sys/class")):
    # Только известные датчики процессора и SoC. ACPI и накопители не
    # подменяют температуру процессора. Отсутствие датчика не равно нулю.
    sensors=[]
    for device in (root/"thermal").glob("thermal_zone*"):
        try:kind=(device/"type").read_text().strip().lower()
        except (OSError,ValueError):continue
        if kind in ("x86_pkg_temp","cpu-thermal","cpu_thermal","soc_thermal","soc-thermal","cpu","cpu-therm"):
            sensors.append(device/"temp")
    for device in (root/"hwmon").glob("hwmon*"):
        try:kind=(device/"name").read_text().strip().lower()
        except (OSError,ValueError):continue
        if kind in ("coretemp","k10temp","zenpower","cpu_thermal","soc_thermal"):
            sensors.extend(device.glob("temp*_input"))
    readings=[]
    for sensor in sensors:
        try:
            raw=int(sensor.read_text())
            if 1000<=raw<=125000:readings.append(raw)
        except (OSError,ValueError):continue
    return round(max(readings)/1000,1) if readings else None


def budget_key(token):
    return "monthly-"+schedule_name(token)[6:]


def budget_settings(limit,mode):
    if type(limit) is not int or not 0<=limit<=8388608 or mode not in ("auto","eco","normal"):
        raise ValueError()


def monthly(directory,token,*,change=None,charge=None):
    """Вызывается под policy_lock. По одному атомарному файлу на область профиля."""
    key=budget_key(token)
    month=time.strftime("%Y-%m",time.gmtime())
    try:
        with os.fdopen(os.open(directory/key,os.O_RDONLY|NOFOLLOW|os.O_NONBLOCK),"rb") as f:
            s=os.fstat(f.fileno())
            if not stat.S_ISREG(s.st_mode) or s.st_nlink!=1 or s.st_uid!=os.getuid() or s.st_size>1024:raise ValueError()
            row=json.loads(f.read(1024))
        if not isinstance(row,dict) or set(row)-{"receiveMiB","sendMiB"}!={"month","limitMiB","mode","received","sent","blocked","serial"}:
            raise ValueError()
        budget_settings(row["limitMiB"],row["mode"])
        for field in ("receiveMiB","sendMiB"):budget_settings(row.get(field,0),row["mode"])
        if (type(row["blocked"]) is not bool or not isinstance(row["month"],str) or
            not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])",row["month"]) or
            any(type(row[k]) is not int or not 0<=row[k]<2**53 for k in ("sent","received","serial"))):
            raise ValueError()
    except FileNotFoundError:
        row=dict(month=month,limitMiB=0,mode="auto",received=0,sent=0,blocked=False,serial=0)
    # Перевод часов назад не даёт второй бюджет за уже прошедший месяц.
    dirty=month>row["month"]
    if dirty:row.update(month=month,received=0,sent=0,blocked=False)
    used=row["sent"]+row["received"]
    if change is not None:
        if not isinstance(change,dict) or set(change)-{"receiveMiB","sendMiB"}!={"limitMiB","mode"}:raise ValueError()
        cap,mode=change["limitMiB"],change["mode"]
        budget_settings(cap,mode)
        for field in ("receiveMiB","sendMiB"):
            if field in change:
                budget_settings(change[field],mode)
                if change[field]:row[field]=change[field]
                else:row.pop(field,None)
        row.update(limitMiB=cap,mode=mode,blocked=bool(cap and
                   (used>=cap*MIB or (row["blocked"] and cap==row["limitMiB"]))))
        dirty=True
    if charge is not None:
        upload,size=charge
        if type(size) is not int or not 0<size<=256*1024 or type(upload) is not bool:raise ValueError()
        direction=row.get("sendMiB" if upload else "receiveMiB",0)*MIB
        if direction and row["sent" if upload else "received"]+size>direction:
            raise ValueError("Исчерпан лимит передачи в этом направлении")
        cap=row["limitMiB"]*MIB
        if cap and (row["blocked"] or used+size>cap):
            if not row["blocked"]:
                row["blocked"]=True
                row["serial"]+=1
                save_policy(directory,row,key)
            raise ValueError("Недостаточно месячного остатка для блока")
        row["sent" if upload else "received"]+=size
        row["blocked"]=bool(cap and used+size==cap)
        dirty=True
    if dirty:
        row["serial"]+=1
        save_policy(directory,row,key)
    return row


def window_budget(directory,token,charge=None):
    with policy_lock(directory):return monthly(directory,token,charge=charge)


def extra_sample():
    try:total,available=memory_state()
    except (OSError,ValueError):total=available=None
    try:temp=temperature()
    except (OSError,ValueError):temp=None
    try:cores=len(os.sched_getaffinity(0))
    except (AttributeError,OSError):cores=os.cpu_count()
    return total,available,temp,cores


def resource_sample(directory):
    try:ticks=cpu_ticks()
    except (OSError,ValueError):ticks=None
    try:battery,draining=battery_state()
    except OSError:battery,draining=None,None
    try:
        # Не обходим каталог с копиями. Учитываем и том клиента, и выбранный диск.
        fs=os.statvfs(Path.home())
        free=fs.f_bavail*fs.f_frsize
        cfg=settings(directory)
        if cfg and cfg["quota"]:
            with store(cfg) as fd:
                fs=os.fstatvfs(fd)
                free=min(free,fs.f_bavail*fs.f_frsize-cfg["reserve"])
        headroom=max(0,free//MIB)
    except (OSError,ValueError,TypeError,KeyError):headroom=None
    return ticks,battery,draining,headroom,extra_sample()


class ResourceGuard:
    """Локальное состояние одного сеанса. В сеть и на диск измерения не попадают."""
    def __init__(self):
        self.ticks=self.cpu=self.battery=self.draining=self.free=None
        self.hot=self.critical=self.low=self.empty=self.tight=self.full=False
        self.high=self.peak=self.cool=0
        self.next_sample=0
        self.ready=False
        self.link="unknown"
        self.last_link=None
        self.slow=self.healthy=0
        self.next_chunk={}
        self.budget=None
        self.metrics(None,None,None,None)

    async def refresh(self,directory):
        import asyncio
        now=time.monotonic()
        if now<self.next_sample:return False
        self.next_sample=now+5
        self.update(*await asyncio.to_thread(resource_sample,directory))
        return True

    def metrics(self,total,available,temp,cores):
        self.ram,self.available,self.temp,self.cores=total,available,temp,cores
        self.weak=bool((total and total<=4096) or (cores and cores<=2))
        if total and available is not None:
            self.tight_ram=available<=max(768 if self.tight_ram else 512,total*(.16 if self.tight_ram else .10))
            # Порог возобновления должен быть достижим и при малой квоте службы.
            pause=min(192,total*.40)
            resume=min(384,total*.70)
            self.empty_ram=available<=max(resume if self.empty_ram else pause,total*(.08 if self.empty_ram else .04))
        else:self.tight_ram=self.empty_ram=False
        self.warm=temp is not None and temp>=(72 if self.warm else 80)
        self.overheat=temp is not None and temp>=(82 if self.overheat else 90)

    def apply_budget(self,row):
        if self.budget is None or self.budget["serial"]<=row["serial"]:self.budget=row

    def economical(self):
        mode=self.budget["mode"] if self.budget else "auto"
        return mode=="eco" or (mode=="auto" and self.weak)

    def update(self,ticks,battery,draining,free,extra=None):
        if extra is not None:self.metrics(*extra)
        prev,self.ticks=self.ticks,ticks
        self.cpu=None
        if prev and ticks:
            total,idle=ticks[0]-prev[0],ticks[1]-prev[1]
            if total>0 and 0<=idle<=total:self.cpu=round(100*(total-idle)/total)
        if self.cpu is None:
            self.high=self.peak=self.cool=0
            self.critical=self.hot=False
        else:
            self.high=self.high+1 if self.cpu>=85 else 0
            self.peak=self.peak+1 if self.cpu>=96 else 0
            self.cool=self.cool+1 if self.cpu<=65 else 0
            if self.high>=2:self.hot=True
            if self.peak>=2:self.critical=True
            if self.cpu<85:self.critical=False
            if self.cool>=2:self.hot=False
        self.battery,self.draining=battery,draining
        self.low=bool(draining and battery is not None and battery<=(30 if self.low else 25))
        self.empty=bool(draining and battery is not None and battery<=(15 if self.empty else 10))
        self.free=free
        self.tight=free is not None and free<=(384 if self.tight else 256)
        self.full=free is not None and free<=(160 if self.full else 96)
        self.ready=True

    def quality(self,now):
        if self.last_link is not None and now-self.last_link>45:
            self.slow=self.healthy=0
            self.link="unknown"
        return self.link

    def observe(self,size,elapsed,failed=False):
        now=time.monotonic()
        self.quality(now)
        if not failed and size<32768:return
        self.last_link=now
        if failed or elapsed>=3 or elapsed*192*1024>size:
            self.healthy=0
            self.slow+=1
            if failed or elapsed>=3 or self.slow>=2:self.link="slow"
        elif elapsed*320*1024<=size:
            self.slow=0
            self.healthy+=size
            if self.healthy>=512*1024:self.link="stable"

    def report(self):
        link=self.quality(time.monotonic())
        flags=[k for k,v in (("cpu",self.hot),("battery",self.low),("disk",self.tight),("link",link=="slow")) if v]
        if self.tight_ram:flags.append("memory")
        if self.warm:flags.append("heat")
        limit=256 if link=="slow" or len(flags)>1 else 512 if self.low or self.tight or self.warm or self.tight_ram else 1024 if self.hot else 0
        if self.economical():
            flags.append("eco")
            limit=min(limit or 512,512)
        return dict(cpu=self.cpu,battery=self.battery,draining=self.draining,free=self.free,
                    ram=self.ram,available=self.available,temp=self.temp,cores=self.cores,weak=self.weak,budget=self.budget,
                    link=link,flags=flags,limit=limit,hold=self.empty or self.critical or self.empty_ram or self.overheat,full=self.full)

    async def pace(self,size,upload):
        # Один бюджет на направление в профиле. У крупных CAR есть срок
        # передачи, поэтому мелкие запросы очереди ограничиваются отдельно.
        import asyncio
        limit=self.report()["limit"]
        if not limit or (upload and self.tight and not (self.low or self.hot or self.link=="slow" or self.warm or self.tight_ram or self.economical())):
            self.next_chunk.pop(upload,None)
            return
        now=time.monotonic()
        start=max(now,self.next_chunk.get(upload,0))
        self.next_chunk[upload]=start+size/((1024 if self.economical() else 1536)*1024)
        if start>now:await asyncio.sleep(start-now)

    async def read(self,reader,count,background):
        if background:await self.pace(count,False)
        start=time.monotonic()
        try:data=await reader.readexactly(count)
        except (OSError,EOFError):
            self.observe(0,0,True)
            raise
        self.observe(len(data),time.monotonic()-start)
        return data


class TransferWindow:
    """Решение на уровне полезной нагрузки. Сигнализация и обмен карточками продолжаются."""
    def __init__(self,token,anonymous=False):
        self.token=token
        self.anonymous=anonymous
        self.resources=ResourceGuard()
        self.until=0
        self.rule=None
        self.valid=False

    def directory(self):
        return tor_state(self.token) if self.anonymous else STATE

    async def probe(self):
        import asyncio
        directory=self.directory()
        if not await self.resources.refresh(directory):return False
        try:self.resources.apply_budget(await asyncio.to_thread(window_budget,directory,self.token))
        except (OSError,ValueError,TypeError):
            # Сбой чтения бюджета не останавливает доставку сообщений.
            # Каждый блок проходит независимую проверку перед передачей.
            pass
        return True

    async def require_budget(self,upload=False):
        # Не просим соседа начать выдачу, если остаток уже исчерпан.
        # Окончательная проверка и резерв под блокировкой идут в debit.
        import asyncio
        row=await asyncio.to_thread(window_budget,self.directory(),self.token)
        self.resources.apply_budget(row)
        if row["blocked"]:raise ValueError("Исчерпан месячный лимит")
        cap=row.get("sendMiB" if upload else "receiveMiB",0)
        if cap and row["sent" if upload else "received"]>=cap*MIB:
            raise ValueError("Исчерпан лимит передачи в этом направлении")

    async def debit(self,size,upload):
        import asyncio
        row=await asyncio.to_thread(window_budget,self.directory(),self.token,(upload,size))
        self.resources.apply_budget(row)

    def allows(self,upload=False):
        guard=self.resources
        # Этот метод вызывается и ПОСЛЕ резервирования. Бюджет проверяют
        # require_budget и debit, иначе последняя оплаченная порция пропадёт.
        if guard.empty or guard.critical or guard.empty_ram or guard.overheat or (not upload and guard.full):return False
        now=time.monotonic()
        if now>=self.until:
            self.until=now+0.5
            try:
                directory=tor_state(self.token) if self.anonymous else STATE
                self.rule=read_schedule(directory,self.token)
                self.valid=True
            except (OSError,ValueError,TypeError):
                self.valid=False
        return self.valid and in_window(self.rule) and not (upload and self.rule and self.rule["sharingPaused"])


def movie_job(command, stream):
    op=command['op']
    token=command['namespace']
    if not isinstance(token,str) or not re.fullmatch('[a-f0-9]{64}',token):raise ValueError()
    profile=command["profile"]
    if profile not in ("anon","fast"):raise ValueError()
    state=tor_state(token) if profile=="anon" else None
    directory=state or STATE
    prefix="movie-"+hashlib.sha256(token.encode('ascii')).hexdigest()+"-"
    def key(cid):
        if not isinstance(cid,str) or not re.fullmatch("b[a-z2-7]{58}",cid):raise ValueError()
        return site_cid(cid)
    def jobfile(root):
        return directory/(prefix+key(root)+".json")
    def load(root):
        with os.fdopen(os.open(jobfile(root),os.O_RDONLY|NOFOLLOW|os.O_NONBLOCK),"rb") as f:
            s=os.fstat(f.fileno())
            if not stat.S_ISREG(s.st_mode) or s.st_nlink!=1 or s.st_uid!=os.getuid() or s.st_size>2*MIB:raise ValueError()
            job=json.loads(f.read(2*MIB))
        if job["root"]!=root or type(job["remote"]) is not bool:raise ValueError()
        parts=job["parts"]
        if not isinstance(parts,list) or not 1<=len(parts)<=130 or len(set(map(key,parts)))!=len(parts) or root in parts:
            raise ValueError()
        return job
    def journal():
        return sorted(p.name[len(prefix):-5] for p in directory.iterdir()
                      if re.fullmatch(prefix+r"b[a-z2-7]{58}\.json",p.name))
    # Отсутствие явной записи о согласии всегда означает ручной режим.
    # Очередь, лимит и пауза сохраняются одной атомарной заменой.
    qname=prefix+"queue.json"
    def queue():
        try:
            with os.fdopen(os.open(directory/qname,os.O_RDONLY|NOFOLLOW|os.O_NONBLOCK),"rb") as f:
                s=os.fstat(f.fileno())
                if not stat.S_ISREG(s.st_mode) or s.st_nlink!=1 or s.st_uid!=os.getuid() or s.st_size>65536:raise ValueError()
                data=json.loads(f.read(65536))
        except FileNotFoundError:
            return dict(paused=False,limit=0,items=[])
        if (type(data["paused"]) is not bool or type(data["limit"]) is not int or
                data["limit"] not in (0,64,128,256,512,1024,2048,4096,8192) or
                not isinstance(data["items"],list) or len(data["items"])>8):raise ValueError()
        roots=set()
        for item in data["items"]:
            cid=key(item["root"])
            if cid in roots or type(item["paused"]) is not bool:raise ValueError()
            roots.add(cid)
        return data
    def enabled(root):
        data=queue()
        return (not data["paused"] and in_window(read_schedule(directory,token)) and
                any(i["root"]==root and not i["paused"] for i in data["items"]))
    with policy_lock(state):
        if op in ("film-queue","film-control","film-site-done","film-schedule","film-budget"):
            q=queue()
            if op=="film-schedule":
                setting=check_schedule(command["schedule"])
                save_policy(directory,setting,schedule_name(token))
            items=q["items"]
            if op=="film-site-done":
                root=key(command["cid"])
                item=next((x for x in items if x["root"]==root),None)
                if not item or not item.get("stage") or item["stage"]!=command["stage"]:raise ValueError()
                items.remove(item)
                save_policy(directory,q,qname)
                return True
            if op=="film-control":
                action=command["action"]
                if action=="limit":
                    limit=command["limit"]
                    if type(limit) is not int or limit not in (0,64,128,256,512,1024,2048,4096,8192):raise ValueError()
                    q["limit"]=limit
                elif action=="site":
                    root=key(command["cid"])
                    existing=journal()
                    if (len(existing)+sum("stage" in i for i in items)>=8 or
                            len(items)>=8 or root in existing or any(x["root"]==root for x in items)):raise ValueError()
                    items.append(dict(root=root,paused=False,title="Сайт для чтения",stage=secrets.token_hex(16)))
                elif action in ("pause-all","run-all"):
                    q["paused"]=action=="pause-all"
                else:
                    root=key(command["cid"])
                    item=next((x for x in items if x["root"]==root),None)
                    if not item:raise ValueError()
                    if action=="first":
                        items.remove(item)
                        items.insert(0,item)
                    elif action in ("pause","run"):
                        item["paused"]=action=="pause"
                    else:raise ValueError()
                save_policy(directory,q,qname)
            q["budget"]=monthly(directory,token,change=command["budget"] if op=="film-budget" else None)
            setting=read_schedule(directory,token)
            if setting is not None:q["schedule"]=setting
            for item in items:
                if item.get("stage"):
                    item.update(present=0,count=0,done=0,total=0)
                    continue
                try:
                    job=load(item["root"])
                    if not job["remote"] or len(job["parts"])!=len(item["sizes"]):raise ValueError()
                    present=[available(cid,state=state) for cid in job["parts"]]
                    item["present"]=sum(present)
                    item["done"]=sum(n for n,ok in zip(item["sizes"],present) if ok)
                    item["total"]=sum(item.pop("sizes"))
                    item["count"]=len(present)
                except (KeyError,ValueError,TypeError,OSError):
                    item.pop("sizes",None)
                    item.update(damaged=True,present=0,done=0,total=0,count=0)
            return q
        if op=="film-list":
            rows=[]
            for root in journal()[:8]:
                try:
                    job=load(root)
                    present=sum(available(cid,state=state) for cid in job["parts"])
                    rows.append(dict(root=root,remote=job["remote"],present=present,total=len(job["parts"])))
                except (KeyError,ValueError,TypeError,OSError):
                    rows.append(dict(root=root,damaged=True))
            return rows
        root=key(command["cid"])
        if op=="film-forget":
            q=queue()
            remaining=[i for i in q["items"] if i["root"]!=root]
            if len(remaining)!=len(q["items"]):
                save_policy(directory,dict(q,items=remaining),qname)
            jobfile(root).unlink(missing_ok=True)
            return True
        cfg=settings(state)
        if not cfg or not cfg["quota"]:raise ValueError()
        if op=="film-read":
            job=load(root)
            if not job["remote"] or (command.get("automatic") and not enabled(root)):raise ValueError()
            data=base64.b64decode(job['index'],validate=True)
            verify(data,root)
            return data
        if op!="film-plan":raise ValueError()
        parts=command["parts"]
        remote=command["remote"]
        if type(remote) is not bool or not isinstance(parts,list) or not 1<=len(parts)<=130 or len(set(map(key,parts)))!=len(parts) or root in parts:
            raise ValueError()
        data=stream.read(MIB+1)
        if len(data)>MIB:raise ValueError()
        verify(data,root)
        jobs=journal()
        if root not in jobs and len(jobs)+sum("stage" in i for i in queue()["items"])>=8:raise ValueError()
        automatic=command.get("automatic",False)
        enqueue=command.get("enqueue",False)
        q=queue()
        managed=any(i["root"]==root for i in q["items"])
        if automatic:
            prior=load(root)
            if (not remote or not enabled(root) or not prior["remote"] or parts!=prior["parts"] or
                    base64.b64decode(prior["index"],validate=True)!=data):raise ValueError()
        elif managed:raise ValueError()
        if enqueue:
            sizes=command["sizes"]
            title=command["title"]
            if (not remote or automatic or len(q["items"])>=8 or not isinstance(title,str) or len(title)>120 or
                    not isinstance(sizes,list) or len(sizes)!=len(parts) or
                    any(type(n) is not int or not 1<=n<=8*MIB for n in sizes) or sum(sizes)>GIB):raise ValueError()
            if root in jobs and not load(root)["remote"]:raise ValueError()
            q["items"].append(dict(root=root,paused=False,title=title,sizes=sizes))
        missing=[]
        for cid in parts:
            try:read(cid,state=state)
            except FileNotFoundError:missing.append(cid)
        if not automatic:
            save_policy(directory,dict(root=root,parts=parts,remote=remote,index=base64.b64encode(data).decode('ascii')),
                        jobfile(root).name)
            if enqueue:save_policy(directory,q,qname)
        return missing


if __name__=="__main__" and sys.argv[1:]==["film"]:
    try:
        os.umask(0o077)
        command=json.loads(sys.stdin.buffer.readline(16384))
        if command["op"]=="film-commit":
            state=tor_state(command["namespace"]) if command["profile"]=="anon" else None
            if command["profile"] not in ("fast","anon"):raise ValueError()
            pin(command["cid"],sys.stdin.buffer.read(MIB+1),state=state,film_parts=command["parts"])
            result=movie_job(dict(command,op="film-forget"),sys.stdin.buffer)
        else:
            result=movie_job(command,sys.stdin.buffer)
        if isinstance(result,bytes):sys.stdout.buffer.write(result)
        else:print(json.dumps(result))
    except (OSError,ValueError,TypeError,KeyError):
        sys.exit(1)
elif __name__=="__main__" and sys.argv[1:]==["tor-read"]:
    try:
        command=json.loads(sys.stdin.buffer.readline(1024))
        sys.stdout.buffer.write(read(command["cid"],state=tor_state(command["namespace"])))
    except (OSError,ValueError,TypeError,KeyError):sys.exit(1)
elif __name__=="__main__" and sys.argv[1:]==["tor"]:
    try:
        os.umask(0o077)
        request=json.loads(sys.stdin.buffer.readline(1024))
        try:
            print(json.dumps(tor_control(request,sys.stdin.buffer)))
        except OSError:
            # Временная ошибка ввода-вывода. Отказ политики или проверки CAR
            # остаётся окончательным. Каждый повтор заново берёт блокировку.
            sys.exit(75 if isinstance(request,dict) and request.get("op")=="mirror" else 1)
    except (OSError,ValueError,TypeError,KeyError):
        sys.exit(1)
elif __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--account",action="store_true")
    sub=ap.add_subparsers(dest="op",required=True)
    config=sub.add_parser("configure")
    config.add_argument("directory",type=Path)
    config.add_argument("--quota-gib",required=True,type=int)
    config.add_argument("--reserve-gib",required=True,type=int)
    sub.add_parser("status")
    contacts=sub.add_parser("contacts")
    contacts.add_argument("--automatic",action="store_true")
    contacts.add_argument("--distribute",action="store_true")
    for option in ("extend","assist","accept"):contacts.add_argument("--"+option,action="store_true")
    put=sub.add_parser("pin");put.add_argument("cid")
    remove=sub.add_parser("unpin");remove.add_argument("cid")
    args=ap.parse_args()
    issuer=sys.stdin.buffer.readline(66).decode("ascii").strip() if args.account else None
    if args.op=="contacts":
        set_consent(issuer,args.automatic,args.distribute,extend=args.extend,assist=args.assist,accept=args.accept)
    elif args.op=="configure":configure(args.directory,args.quota_gib*GIB,args.reserve_gib*GIB)
    elif args.op=="pin":pin(args.cid,sys.stdin.buffer.read(MAX_CAR+1))
    elif args.op=="unpin":fast_remove(args.cid)
    result=status()
    if issuer:
        opts=consent(issuer)
        result["contacts"]={k:opts[k] for k in ("automatic","distribute","extend","assist","accept")}
        if opts["automatic"] and result.get("online"):
            result["relief"]=needs_relief(dict(result,automatic=True,balance=True),result["used"],result["free"],result["count"])
    print(json.dumps(result))
