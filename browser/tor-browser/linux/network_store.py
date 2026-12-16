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


class TransferWindow:
    """Решение на уровне полезной нагрузки. Сигнализация и обмен карточками продолжаются."""
    def __init__(self,token,anonymous=False):
        self.token=token
        self.anonymous=anonymous
        self.until=0
        self.rule=None
        self.valid=False

    def allows(self,upload=False):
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
        if op in ("film-queue","film-control","film-site-done","film-schedule"):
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
        print(json.dumps(tor_control(json.loads(sys.stdin.buffer.readline(1024)),sys.stdin.buffer)))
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
