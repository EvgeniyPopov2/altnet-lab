"""Добровольные полные копии между проверенными контактами быстрого профиля."""
import asyncio
import base64
import hashlib
import errno
import os
import re
import secrets
import stat
import time

import network_store as store
from replica_car import DirectDemand, SendPressure, MAX_CAR, needs_relief, verify, selection, select_car, checked_slice, combine_selected
from site_onion import site_cid

FRESH=150
CHUNK=192*1024
DIGEST=re.compile(r"[a-f0-9]{64}")


_INTERRUPTED=object()


def interrupted_read(error,query):
    # Только обрыв чтения. Ошибка проверки TLS, политики или диска не
    # является поводом для автоматического повтора операции.
    return (isinstance(query,dict) and "part" in query and query.get("mode") in (None,"forward")
            and (isinstance(error,(ConnectionError,asyncio.TimeoutError,asyncio.IncompleteReadError))
                 or isinstance(error,OSError) and error.errno in
                 (errno.ENETDOWN,errno.ENETUNREACH,errno.EHOSTUNREACH)))


def tag(salt,cid):
    return hashlib.sha256(("altnet-fast-copy-v1:"+salt+":"+cid).encode("ascii")).hexdigest()


def checked_site(cid):
    if not isinstance(cid,str) or not re.fullmatch("b[a-z2-7]{58}",cid):raise ValueError()
    if base64.b32decode(site_cid(cid)[1:].upper()+"======")[1]!=0x71:raise ValueError()
    return cid


def parse_offer(value):
    if not isinstance(value,dict) or not set(value)<= {"site","bytes","salt","tags","relief"}:raise ValueError()
    if "site" in value or "bytes" in value:
        checked_site(value.get("site"))
        if type(value.get("bytes")) is not int or not 0<value["bytes"]<=MAX_CAR:raise ValueError()
    if any(k in value for k in ("salt","tags","relief")):
        tags=value.get("tags")
        if (not isinstance(tags,list) or not 1<=len(tags)<=store.MAX_PINS or
            not isinstance(value.get("salt"),str) or not re.fullmatch("[a-f0-9]{32}",value["salt"]) or
            any(not isinstance(t,str) or not DIGEST.fullmatch(t) for t in tags) or
            ("relief" in value and value["relief"] is not True)):raise ValueError()
    return value


def has_copy(value,cid):
    return "tags" in value and tag(value["salt"],cid) in value["tags"]


def parse_neighbor(value,public):
    if not isinstance(value,dict) or not set(value)<={"assist","accept","ask","found","offer","size"}:raise ValueError()
    for flag in ("assist","accept"):
        if flag in value and value[flag] is not True:raise ValueError()
    if "ask" in value and checked_site(value["ask"])!=public.get("site"):raise ValueError()
    for key in ("found","offer"):
        if key in value and (not value.get("assist") or not has_copy(public,checked_site(value[key]))):raise ValueError()
    if ("offer" in value)!=("size" in value):raise ValueError()
    if "size" in value and (type(value["size"]) is not int or not 0<value["size"]<=MAX_CAR):raise ValueError()
    return value


def active(issuer,items):
    folder=store.STATE.parent/"published-car"
    if not items or not store.consent(issuer)["distribute"] or (folder/"paused").exists():return None
    try:
        if folder.resolve()!=folder:return None
        with os.fdopen(os.open(folder/"current",os.O_RDONLY|os.O_NONBLOCK|store.NOFOLLOW),"rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):return None
            cid,mode=f.read(256).decode("ascii").split()
        if mode!="both" or cid not in items:return None
        path=folder/(checked_site(cid)+".car")
        info=path.lstat()
        if stat.S_ISREG(info.st_mode) and info.st_nlink==1 and 0<info.st_size<=MAX_CAR:
            return cid,info.st_size,path
    except (OSError,ValueError):pass
    return None


def enabled(issuer):
    return not (store.STATE.parent/"published-car"/"paused").exists() and store.consent(issuer)["automatic"]


def local_state(issuer,items):
    publication=active(issuer,items)
    pins=[]
    online=False
    pressure=False
    if enabled(issuer):
        cfg=store.fast_policy(issuer,store.settings())
        if cfg:
            with store.store(cfg) as fd:
                space=store.capacity(fd,cfg)
                online=True
                entries=sorted(os.listdir(fd))
                pressure=needs_relief(cfg,space["used"],space["free"],len(entries))
                for name in entries:
                    if not re.fullmatch("b[a-z2-7]{58}\\.car",name):continue
                    try:pins.append(checked_site(name[:-4]))
                    except ValueError:continue
                    if len(pins)>=store.MAX_PINS:break
    return publication,pins,pressure,online,store.consent(issuer)


class FastCopies:
    def __init__(self,sync,sites):
        self.sync=sync
        self.owner=sync.me["id"]
        self.sites=sites
        self.mine=sites.get(self.owner,[])
        self.publication=None
        self.pins=[]
        self.pressure=False
        self.offers={}
        self.neighbors={}
        self.plan={}
        self.plan_due=0
        self.rights={}
        self.online=False
        self.assignment=None
        self.assigned_until=0
        self.attempts={}
        self.helper=None
        self.helper_until=0
        self.helper_attempts={}
        self.confirmed=False
        self.via_stored=0
        self.dual_reads=0
        self.parallel_blocks=self.reassigned=0
        self.last_split=(0,0)
        self.last_recovery=None
        self.slots={}
        self.demand=DirectDemand()
        self.outgoing=SendPressure()
        self.slow_until={}
        self.rates={}
        self.samples=self.choices=0
        self.last_choice=(0,0)
        self.refresh_lock=asyncio.Lock()
        self.tried={}
        self.sending=False
        self.download=None
        self.refresh_at=0
        self.stored=0
        self.received=0
        self.incomingBytes=0
        self.outgoingBytes=0
        self.window=store.TransferWindow(self.owner)
        self.priority=False
        from keeper_client import Publisher
        self.keeper=Publisher(self)
        self.file_jobs={}
        self.last_read={}
        self.closed=False
        self.route_ok=True

    def idle(self):
        if self.closed or self.priority or self.sync.lobby.room or getattr(getattr(self.sync.lobby,"live",None),"active",None) or not self.route_ok:return False
        self.route_ok=self.sync.lobby.route_current()
        return self.route_ok

    def live(self):
        now=time.monotonic()
        return [(self.sync.peers[d],offer) for d,(expires,offer) in self.offers.items()
                if expires>now and d in self.sync.peers]

    def peer_rows(self):
        return [(p,row,self.neighbors.get(p["dev"],{})) for p,row in self.live() if not p.get("own")]

    def grant_valid(self,origin,cid):
        p=self.sync.peers.get(origin)
        expiry,row=self.offers.get(origin,(0,{}))
        return bool(p and not p.get("own") and expiry>time.monotonic() and row.get("site")==cid
                    and cid in self.sites.get(p["id"],[]) and self.neighbors.get(origin,{}).get("ask")==cid)

    def plan_neighbors(self):
        # За пределы первой пары не передаём карточки, адреса и идентификаторы владельцев.
        rows=self.peer_rows()
        next_plan={}
        rights=self.rights
        flags={}
        if rights.get("accept") and self.online and not self.pressure:flags["accept"]=True
        if rights.get("assist") and self.online:flags["assist"]=True
        if flags:
            for dev,p in self.sync.peers.items():
                if not p.get("own"):next_plan[dev]=dict(flags)
        def add(peer,**fields):
            next_plan.setdefault(peer["dev"],{}).update(fields)
        self.confirmed=False
        now=time.monotonic()
        selected=None
        if self.publication and rights.get("extend"):
            cid=self.publication[0]
            direct=self.holders()
            if len(direct)-sum(direct.values())<2:
                candidates={p["dev"]:(p,near) for p,row,near in rows if near.get("assist") and has_copy(row,cid)}
                if candidates:
                    # Если первый помощник не нашёл добровольца, даём шанс другому.
                    dev=self.helper[1] if self.helper and self.helper[0]==cid else None
                    if dev in candidates and candidates[dev][1].get("found")==cid:
                        self.confirmed=True
                        self.helper_until=now+180
                    elif dev not in candidates or now>=self.helper_until:
                        dev=min(candidates,key=lambda key:(self.helper_attempts.get(key,0),key))
                        self.helper_attempts[dev]=now
                        self.helper_until=now+180
                    selected=(cid,dev)
                    add(candidates[dev][0],ask=cid)
        self.helper=selected
        # Не больше одного активного назначения на посредника. Уже готовые копии
        # подтверждаем по свежим объявлениям, не продлевая запрос на передачу.
        choices=[]
        if flags.get("assist"):
            willing=[(p,r) for p,r,n in rows if n.get("accept") and not r.get("relief")]
            willing.sort(key=lambda pair:(self.attempts.get(pair[0]["dev"],0),pair[0]["dev"]))
            for author,row,near in rows:
                cid=near.get("ask")
                if not cid or cid not in self.pins or not self.grant_valid(author["dev"],cid):continue
                eligible=[(p,r) for p,r in willing if p["id"]!=author["id"] and r.get("site")!=cid]
                if any("tags" in r and has_copy(r,cid) for _,r in eligible):
                    add(author,found=cid)
                    continue
                if eligible:
                    first=eligible[0][0]["dev"]
                    if self.assignment and self.assignment[:2]==(author["dev"],cid) and now<self.assigned_until:
                        prior=self.assignment[2]
                        if any(p["dev"]==prior for p,_ in eligible):first=prior
                    choices.append((author["dev"],cid,first))
        if self.assignment not in choices or now>=self.assigned_until:
            self.assignment=None
            if choices:
                self.assignment=min(choices,key=lambda pair:(self.attempts.get(pair[2],0),pair))
                self.assigned_until=now+180
                self.attempts[self.assignment[2]]=now
        if self.assignment:
            origin,cid,dst=self.assignment
            add(self.sync.peers[dst],offer=cid,size=self.offers[origin][1]["bytes"])
        for dev in self.plan.keys()|next_plan.keys():
            if self.plan.get(dev)!=next_plan.get(dev):
                p=self.sync.peers.get(dev)
                if p and not p.get("failed"):p["next"]=0
        self.plan=next_plan
        self.plan_due=now+5

    def neighbor_payload(self,p,public):
        if p.get("own") or not self.plan.get(p["dev"]):return {}
        rights=store.consent(self.owner)
        if (store.STATE.parent/"published-car"/"paused").exists():return {}
        row=self.plan[p["dev"]].copy()
        if not rights["assist"]:
            for key in ("assist","found","offer","size"):row.pop(key,None)
        if not rights["accept"]:row.pop("accept",None)
        if not rights["extend"]:row.pop("ask",None)
        if "offer" in row and not self.can_forward(p,row["offer"]):
            row.pop("offer")
            row.pop("size")
        return parse_neighbor(row,public or {})

    def can_forward(self,p,cid):
        if not self.assignment or time.monotonic()>=self.assigned_until:return False
        origin,item,target=self.assignment
        expires,_=self.offers.get(target,(0,{}))
        return bool(cid==item and target==p["dev"] and expires>time.monotonic()
                    and self.neighbors.get(target,{}).get("accept") and cid in self.pins
                    and self.grant_valid(origin,cid) and store.consent(self.owner)["assist"] and enabled(self.owner))

    def via_source(self,dev,cid):
        expiry,row=self.offers.get(dev,(0,{}))
        near=self.neighbors.get(dev,{})
        return (expiry>time.monotonic() and near.get("offer")==cid and has_copy(row,cid)
                and store.consent(self.owner)["accept"] and enabled(self.owner))

    def holders(self):
        # Один владелец, даже если его сайт доступен с двух устройств.
        owners={}
        if self.publication:
            for p,row in self.live():
                if has_copy(row,self.publication[0]):
                    owners[p["id"]]=owners.get(p["id"],True) and bool(row.get("relief"))
        return owners

    def reserve(self,p,cid):
        now=time.monotonic()
        owners=self.holders()
        self.slots={who:t for who,t in self.slots.items() if t>now and who not in owners}
        if p["id"] in owners or p["id"] in self.slots:return False
        target=self.demand.target(cid,now)
        # Только одна страховочная копия сверх текущей цели.
        count=len(owners)+len(self.slots)
        if count>=target+1 or count-sum(owners.values())>=target:return False
        self.slots[p["id"]]=now+180
        return True

    def announce(self):
        row={}
        if self.publication and active(self.owner,self.mine)==self.publication:
            row.update(site=self.publication[0],bytes=self.publication[1])
        if self.pins and enabled(self.owner):
            salt=secrets.token_hex(16)
            row.update(salt=salt,tags=sorted(tag(salt,cid) for cid in self.pins))
            if self.pressure or self.outgoing.active(time.monotonic()):row["relief"]=True
        return row

    def observe(self,p,raw,neighbor=None):
        if p.get("own"):return
        try:value=parse_offer(raw)
        except (TypeError,ValueError):value={}
        try:near=parse_neighbor(neighbor,value)
        except (TypeError,ValueError):near={}
        self.neighbors[p["dev"]]=near
        self.plan_due=0
        if value or near:self.offers[p["dev"]]=(time.monotonic()+FRESH,value)
        else:
            self.offers.pop(p["dev"],None)
            self.rates.pop(p["dev"],None)
        if self.publication and has_copy(value,self.publication[0]):self.slots.pop(p["id"],None)

    def report(self):
        owners=self.holders()
        job=self.download
        target=self.demand.target(self.publication[0],time.monotonic()) if self.publication else 2
        return dict(copies=len(owners),target=target,relief=sum(owners.values()),published=bool(self.publication),
                    stored=self.stored,received=self.received,indirect=self.confirmed,
                    speedSamples=self.samples,speedChoices=self.choices,
                    chosenKiBps=self.last_choice[0],alternativeKiBps=self.last_choice[1],
                    incomingBytes=self.incomingBytes,outgoingBytes=self.outgoingBytes,
                    resources=self.window.resources.report() if self.window.resources.ready else None,
                    viaStored=self.via_stored,dualReads=self.dual_reads,assisting=self.assignment is not None,
                    parallelBlocks=self.parallel_blocks,lastSplit=self.last_split,reassignedBlocks=self.reassigned,
                    lastRecovery=self.last_recovery,
                    pending=job["id"] if job and job["auto"] and job.get("data") else None)

    async def refresh(self,source=None):
        async with self.refresh_lock:
            await self._refresh(source)

    async def _refresh(self,source):
        try:current,pins,pressure,self.online,self.rights=await asyncio.to_thread(local_state,self.owner,self.mine)
        except (OSError,ValueError,TypeError,KeyError):
            current,pins,pressure,self.online,self.rights=None,[],False,False,{}
        if current!=self.publication:
            self.slots.clear()
            self.demand.reset()
        if (current,pins,pressure)!=(self.publication,self.pins,self.pressure):
            for p in self.sync.peers.values():
                if p.get("own"):continue
                p["copy_version"]=p.get("copy_version",0)+1
                if not p.get("failed"):p["next"]=-1 if p["dev"]==source else 0
            wake=getattr(self.sync,"copy_wake",None)
            if wake:wake.set()
        self.publication,self.pins,self.pressure=current,pins,pressure
        self.refresh_at=time.monotonic()+8
        self.plan_due=0

    async def tick(self):
        await self.window.probe()
        self.keeper.tick()
        if self.refresh_at<=time.monotonic():await self.refresh()
        now=time.monotonic()
        job=self.download
        if job and (job["until"]<=now or not self.idle() or (job["auto"] and not self.window.allows())):
            self.discard(job)
        if self.plan_due<=now:self.plan_neighbors()
        if self.download or self.pressure or not self.idle() or not self.window.allows():return
        for p,row in self.live():
            cid=row.get("site")
            if not cid or not p.get("route") or cid not in self.sites.get(p["id"],[]):continue
            if cid in self.pins or self.tried.get(p["dev"],0)>now:continue
            self.tried[p["dev"]]=now+25
            if await asyncio.to_thread(store.accepts,store.STATE,cid,row["bytes"],issuer=self.owner):
                if not self.download and self.idle():self.start(cid,[p],row["bytes"])
                return

        if not self.rights.get("accept"):return
        for p,row,near in self.peer_rows():
            cid=near.get("offer")
            stamp=("via",p["dev"])
            if not cid or not p.get("route") or cid in self.pins or self.tried.get(stamp,0)>now:continue
            if not self.via_source(p["dev"],cid):continue
            self.tried[stamp]=now+25
            if await asyncio.to_thread(store.accepts,store.STATE,cid,near["size"],issuer=self.owner):
                if not self.download and self.idle():self.start(cid,[p],near["size"],via=True)
                return

    def start(self,cid,peers,size=None,via=False,select=None):
        job=dict(id=secrets.token_hex(16),cid=cid,auto=size is not None,via=via,select=select,until=time.monotonic()+110)
        self.download=job
        job["task"]=asyncio.create_task(self.pull(job,peers,size))
        return job["id"]

    def discard(self,job):
        if self.download is job:self.download=None
        task=job["task"]
        if not task.done() and task is not asyncio.current_task():task.cancel()

    def rate(self,p,now):
        item=self.rates.get(p["dev"])
        if item and item[:2]==(p["id"],p.get("route")) and now<item[2]:return item[3]
        self.rates.pop(p["dev"],None)
        return 0

    def measured(self,p,route,size,elapsed):
        # Только полезная проверенная передача с учётом времени установки TLS.
        now=time.monotonic()
        if (size<65536 or not 0<elapsed<=120 or not route or p.get("route")!=route or
                self.sync.peers.get(p["dev"]) is not p or self.offers.get(p["dev"],(0,))[0]<=now):return
        previous=self.rate(p,now)
        speed=size/(1024*elapsed)
        if previous:speed=0.6*speed+0.4*previous
        self.rates[p["dev"]]=(p["id"],route,now+90,speed)
        self.samples+=1

    def prefer_speed(self,peers,now):
        # Знакомимся со вторым владельцем на обычном чтении. Не шлём пробных запросов.
        owners={}
        for p in peers:
            dev=p["dev"]
            if self.slow_until.get(dev,0)>now or self.offers[dev][1].get("relief") or p.get("failed"):continue
            speed=self.rate(p,now)
            if p["id"] not in owners or owners[p["id"]][0]<speed:owners[p["id"]]=(speed,p)
        if len(owners)<2:return None
        ranked=sorted(owners.values(),key=lambda row:-row[0])
        best,p=ranked[0]
        other,q=ranked[1]
        if not best:return None
        if not other:p=q
        elif best<1.25*other:
            # При близких скоростях сохраняем чередование, исключая явное отставание.
            p=next(x for speed,x in owners.values() if speed*1.25>=best)
        peers.remove(p)
        peers.insert(0,p)
        if other and best>=1.25*other:return p["dev"],round(best),round(other)

    def lookup(self,cid,select=None):
        if select is not None:selection(select)
        if not self.idle():return None
        checked_site(cid)
        if cid in self.pins and store.available(cid):return None
        now=time.monotonic()
        def priority(row):
            dev=row[0]["dev"]
            return self.slow_until.get(dev,0)>now, bool(row[1].get("relief")), self.last_read.get(dev,0)
        peers=[p for p,v in sorted(self.live(),key=priority)
               if p.get("route") and (has_copy(v,cid) or
               (v.get("site")==cid and cid in self.sites.get(p["id"],[])))]
        if not peers:return None
        if self.download:
            if not self.download["auto"]:return None
            self.discard(self.download)
        choice=self.prefer_speed(peers,now) if select!="start" else None
        key=self.start(cid,peers[:4],select=select)
        self.download["choice"]=choice
        return key

    async def dual_pull(self,job,peers):
        ids=job["select"]
        if not isinstance(ids,list) or len(ids)<2 or job["auto"]:return False
        selection(ids)
        active=[]
        def ready(peer):
            expiry,row=self.offers.get(peer["dev"],(0,{}))
            return (self.idle() and self.download is job and expiry>time.monotonic() and
                    self.sync.peers.get(peer["dev"]) is peer and peer.get("route") and
                    not peer.get("own") and not peer.get("failed") and not row.get("relief") and
                    has_copy(row,job["cid"]) and self.slow_until.get(peer["dev"],0)<=time.monotonic())
        for p in peers:
            if ready(p) and (not active or active[0]["id"]!=p["id"]):active.append(p)
            if len(active)==2:break
        if not active:return False
        # Для одного старого клиента сохраняем обычную передачу. Поддержку
        # выборки запоминаем только для ранее проверенного TLS-маршрута.
        if len(active)==1 and (len(ids)<8 or active[0].get("slice_route")!=active[0]["route"]):return False
        now=time.monotonic()
        speeds=[self.rate(p,now) for p in active]
        if len(ids)==2 and min(speeds)>0 and max(speeds)>=2*min(speeds):return False

        queue=list(ids)
        pieces={}
        header=None
        completed={}
        owners={p["id"] for p in active}
        devices={p["dev"] for p in active}
        failed=set()
        requested=reassigned=discarded=retained=0
        routes={p["dev"]:p["route"] for p in active}
        initial=len(active)
        def running():
            return self.idle() and self.download is job and time.monotonic()<job["until"]
        def replace(i):
            # Заново читаем локальные объявления. Никаких запросов с CID
            # для поиска. Одно устройство и один владелец участвуют лишь раз.
            if not queue or not running() or len(owners)>=4:return False
            now=time.monotonic()
            candidates=[p for p,_ in self.live() if p["id"] not in owners
                        and p["dev"] not in devices and ready(p)]
            if not candidates:return False
            p=max(candidates,key=lambda peer:self.rate(peer,now))
            owners.add(p["id"])
            devices.add(p["dev"])
            routes[p["dev"]]=p["route"]
            active[i]=p
            return True

        async def receive(i):
            nonlocal header,reassigned,requested,discarded,retained
            while queue and running():
                peer=active[i]
                dev=peer["dev"]
                route=routes[dev]
                def permitted():
                    return running() and ready(peer) and peer.get("route")==route
                if dev in failed or not permitted():
                    failed.add(dev)
                    if replace(i):continue
                    return
                now=time.monotonic()
                own=self.rate(peer,now)
                other=self.rate(active[1-i],now) if len(active)==2 else 0
                batch=1 if len(ids)<8 else 2
                if own and other and own>=1.25*other:batch*=2
                if completed.get(dev) and len(ids)>=16:batch*=2
                if len(active)==1 or active[1-i]["dev"] in failed:batch=8
                n=min(8,batch,len(queue))
                if not requested and len(active)==2:n=min(n,len(ids)-1)
                part=queue[:n]
                del queue[:n]
                if not pieces.keys().isdisjoint(part):raise ValueError()
                requested+=n
                received=0
                def progress(size):
                    nonlocal received
                    received+=size
                self.last_read[dev]=now
                try:
                    data=await asyncio.wait_for(self.sync.fetch_copy(peer,job["cid"],None,
                        select=part,setup_timeout=8,permitted=permitted,progress=progress),35)
                    elapsed=time.monotonic()-now
                    prefix,blocks=await asyncio.to_thread(checked_slice,data,job["cid"],part)
                    if not permitted() or (header is not None and header!=prefix):raise ValueError()
                except (OSError,ValueError,TypeError,KeyError,asyncio.IncompleteReadError,asyncio.TimeoutError):
                    if not running():return
                    if permitted():self.slow_until[dev]=time.monotonic()+90
                    failed.add(dev)
                    queue[:0]=part
                    retained=max(retained,len(pieces))
                    reassigned+=len(part)
                    discarded+=received
                    if replace(i):continue
                    return
                header=prefix
                pieces.update(blocks)
                completed[dev]=completed.get(dev,0)+len(part)
                self.measured(peer,route,sum(map(len,blocks.values())),elapsed)
        # Источник может оборваться после того, как второй разобрал очередь.
        # Повторно назначаем только порции, для которых запрос уже завершён.
        await asyncio.gather(*(receive(i) for i in range(len(active))))
        if queue and running():
            for i,p in enumerate(active):
                if p["dev"] not in failed:await receive(i)
                if not queue:break
        if queue or not running():return True
        data=await asyncio.to_thread(combine_selected,header,pieces,job["cid"],ids)
        if not running():return True
        job.update(data=data,source=next(iter(completed)))
        if len(completed)>1:
            self.dual_reads+=1
            self.parallel_blocks+=len(ids)
            self.last_split=tuple(completed.values())
        self.reassigned+=reassigned
        if reassigned:
            self.last_recovery=dict(blocks=len(ids),requested=requested,reassigned=reassigned,
                retained=retained,discardedBytes=discarded,replacements=len(owners)-initial)
        return True

    async def pull(self,job,peers,size):
        try:
            try:
                if await self.dual_pull(job,peers):return
            except (OSError,ValueError,TypeError,KeyError,asyncio.IncompleteReadError,asyncio.TimeoutError):
                return
            for i,p in enumerate(peers):
                if not self.idle() or self.download is not job:return
                if not job["auto"]:
                    expiry,row=self.offers.get(p["dev"],(0,{}))
                    if (expiry<=time.monotonic() or self.sync.peers.get(p["dev"]) is not p or not p.get("route")
                            or not (has_copy(row,job["cid"]) or (row.get("site")==job["cid"]
                                    and job["cid"] in self.sites.get(p["id"],[])))):continue
                self.last_read[p["dev"]]=time.monotonic()
                try:
                    if job["via"] and not self.via_source(p["dev"],job["cid"]):return
                    options={"via":True} if job["via"] else {}
                    if job.get("select") is not None:options["select"]=job["select"]
                    if not job["auto"] and i+1<len(peers):options["setup_timeout"]=8
                    route=p.get("route")
                    started=time.monotonic()
                    data=await asyncio.wait_for(self.sync.fetch_copy(p,job["cid"],size,**options),85)
                    elapsed=time.monotonic()-started
                    if isinstance(job["select"],list):
                        data=await asyncio.to_thread(select_car,data,job["cid"],job["select"])
                    else:await asyncio.to_thread(verify,data,job["cid"])
                except (OSError,KeyError,ValueError,TypeError,asyncio.IncompleteReadError,asyncio.TimeoutError):
                    if not job["auto"]:self.slow_until[p["dev"]]=time.monotonic()+90
                    continue
                self.slow_until.pop(p["dev"],None)
                if self.idle() and self.download is job:
                    if not job["auto"] and job["select"]!="start":
                        self.measured(p,route,len(data),elapsed)
                        choice=job.get("choice")
                        if choice and choice[0]==p["dev"] and route==p.get("route"):
                            self.choices+=1
                            self.last_choice=choice[1:]
                    job.update(data=data,source=p["dev"])
                return
        finally:
            if not job.get("data") and self.download is job:self.download=None

    async def command(self,arg):
        op=arg["op"]
        if op=="attachment":
            # Личный запрос использует уже проверенную пару, не поиск копий по сети.
            if not self.idle() or not self.window.allows():return {}
            peer=self.sync.peers.get(arg["device"])
            if not peer or peer.get("own") or peer["id"]!=arg["issuer"]:return {}
            # Обновление списка не должно блокировать подтверждение или скачивание.
            # На одном устройстве запросы идут по очереди, чужой билет не принимается.
            for ticket,(task,deadline,dev,_,_) in list(self.file_jobs.items()):
                if deadline<time.monotonic():
                    task.cancel()
                    del self.file_jobs[ticket]
            if "ticket" in arg:
                ticket=arg["ticket"]
                job=self.file_jobs.get(ticket)
                if not job or job[2]!=peer["dev"]:return {}
                if not job[0].done():return {"waiting":True}
                data=job[0].result()
                if data is _INTERRUPTED:
                    del self.file_jobs[ticket]
                    return {"interrupted":True}
                offset=arg.get("offset",0)
                if not data or type(offset) is not int or not 0<=offset<len(data):
                    del self.file_jobs[ticket]
                    return {}
                piece=data[offset:offset+CHUNK+16]
                more=offset+len(piece)<len(data)
                if not more:del self.file_jobs[ticket]
                return {"chunk":base64.urlsafe_b64encode(piece).decode().rstrip("="),"more":more}
            query=arg["query"]
            listing=query=={"mode":"index"}
            # Четвёртое место только для четырёх небольших оглавлений
            # разных владельцев. Смешанная очередь и чтение не расширяются.
            if len(self.file_jobs)>=3:
                owners={v[4] for v in self.file_jobs.values()}
                if (len(self.file_jobs)!=3 or not listing or None in owners or
                        len(owners)!=3 or peer["id"] in owners):return {}
            if listing:query={"mode":"index"}
            lock=next((v[3] for v in self.file_jobs.values() if v[2]==peer["dev"]),None) or asyncio.Lock()
            async def fetch():
                async with lock:
                    if not self.idle() or not self.window.allows() or self.sync.peers.get(peer["dev"]) is not peer:return None
                    from keeper_client import retrieve
                    data=await retrieve(self,peer,query)
                    if listing and len(data)>CHUNK+16:return None
                    return data
            async def pull():
                try:
                    return await asyncio.wait_for(fetch(),45)
                except (OSError,asyncio.TimeoutError,asyncio.IncompleteReadError) as error:
                    if interrupted_read(error,query) and self.sync.peers.get(peer["dev"]) is peer and self.idle() and self.window.allows():
                        return _INTERRUPTED
                    return None
                except Exception:
                    return None
            ticket=secrets.token_hex(16)
            self.file_jobs[ticket]=(asyncio.create_task(pull()),time.monotonic()+55,peer["dev"],lock,peer["id"] if listing else None)
            return {"ticket":ticket}
        if op=="priority":
            if type(arg.get("busy")) is not bool:raise ValueError()
            self.priority=arg["busy"]
            if self.priority and self.download:self.discard(self.download)
            return True
        if op=="refresh":
            self.refresh_at=0
            return {}
        if op=="lookup":return {"id":self.lookup(arg["cid"],arg.get("select"))}
        job=self.download
        if not job or arg.get("id")!=job["id"] or not self.idle():return {}
        if op=="drop":
            self.discard(job)
            return {}
        if not job.get("data"):return {"waiting":True}
        data=job["data"]
        cid=job["cid"]
        if op=="chunk":
            offset=arg["offset"]
            if type(offset) is not int or not 0<=offset<len(data):raise ValueError()
            return dict(size=len(data),cid=cid,chunk=base64.urlsafe_b64encode(data[offset:offset+CHUNK]).decode().rstrip("="))
        if op=="commit" and job["auto"] and arg.get("cid")==cid:
            # Команду выдаёт только нативная проверка всего архива и страниц.
            source=self.offers.get(job["source"])
            if job["via"]:
                if not self.via_source(job["source"],cid) or self.neighbors[job["source"]]["size"]!=len(data):raise ValueError()
            elif not source or source[0]<=time.monotonic() or source[1].get("site")!=cid:raise ValueError()
            await asyncio.to_thread(store.pin,cid,data,state=store.STATE,automatic=True,issuer=self.owner,via=job["via"])
            if job["via"]:self.via_stored+=1
            self.stored+=1
            self.received+=len(data)
            self.refresh_at=0
            self.discard(job)
            await self.refresh(job["source"])
            return {"stored":True}
        raise ValueError()

    def source(self,cid,automatic):
        plan=active(self.owner,self.mine)
        if plan and plan[0]==cid:
            with os.fdopen(os.open(plan[2],os.O_RDONLY|store.NOFOLLOW|os.O_NONBLOCK),"rb") as f:
                if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):raise ValueError()
                data=f.read(MAX_CAR+1)
            if len(data)!=plan[1]:raise ValueError()
            verify(data,cid)
            return data,plan
        if automatic or not enabled(self.owner) or cid not in self.pins:raise ValueError()
        return store.read(cid),None

    def current(self,cid,plan):
        if plan:return active(self.owner,self.mine)==plan
        return enabled(self.owner) and store.available(cid)

    async def send(self,p,request,writer):
        await self.window.require_budget(upload=True)
        if self.sending or p.get("own") or not self.idle() or not self.window.allows(True):raise ValueError()
        if isinstance(request,dict) and set(request)=={"attachment"}:
            import attachment_store
            self.sending=True
            try:
                peer=attachment_store.peer_key(p["id"],p["dev"])
                data=await asyncio.to_thread(attachment_store.serve,"fast",self.owner,peer,request["attachment"])
                if not self.idle():raise ValueError()
                await self.sync.write(writer,{"bytes":len(data)})
                for offset in range(0,len(data),CHUNK):
                    part=data[offset:offset+CHUNK]
                    await self.window.resources.pace(len(part),True)
                    await self.window.debit(len(part),True)
                    if not self.idle() or not self.window.allows(True):raise ValueError()
                    writer.write(part)
                    await asyncio.wait_for(writer.drain(),8)
                    self.outgoingBytes+=len(part)
                return
            finally:self.sending=False
        if not isinstance(request,dict) or set(request) not in ({"cid","auto"},{"cid","auto","via"},{"cid","auto","select"}):raise ValueError()
        if type(request["auto"]) is not bool or ("via" in request and request["via"] is not True):raise ValueError()
        cid=checked_site(request["cid"])
        if "select" in request:
            if request["auto"]:raise ValueError()
            selection(request["select"])
        via=request.get("via",False)
        if via:
            if not request["auto"] or not self.can_forward(p,cid):raise ValueError()
        elif request["auto"] and (not self.publication or self.publication[0]!=cid or not self.reserve(p,cid)):raise ValueError()
        self.sending=True
        try:
            if via:
                data,plan=await asyncio.to_thread(store.read,cid),None
                if not self.can_forward(p,cid):raise ValueError()
            else:data,plan=await asyncio.to_thread(self.source,cid,request["auto"])
            if "select" in request:
                data=await asyncio.to_thread(select_car,data,cid,request["select"])
                if not self.idle() or not self.current(cid,plan):raise ValueError()
            started=time.monotonic()
            await self.sync.write(writer,{"bytes":len(data)})
            for offset in range(0,len(data),CHUNK):
                if not self.idle() or not await asyncio.to_thread(self.current,cid,plan):raise ValueError()
                if via and not self.can_forward(p,cid):raise ValueError()
                if not self.window.allows(True):raise ValueError()
                part=data[offset:offset+CHUNK]
                await self.window.resources.pace(len(part),True)
                if not self.idle() or not self.window.allows(True):raise ValueError()
                await self.window.debit(len(part),True)
                if not self.idle() or not self.window.allows(True):raise ValueError()
                writer.write(part)
                await asyncio.wait_for(writer.drain(),8)
                self.outgoingBytes+=len(part)
            if not request["auto"] and not plan and self.idle() and self.current(cid,plan):
                now=time.monotonic()
                self.outgoing.completed(p["id"],now-started,now)
            if not request["auto"] and request.get("select","start")=="start" and plan and self.publication==plan and self.idle() and self.current(cid,plan):
                self.demand.completed(cid,p["id"],time.monotonic())
        finally:self.sending=False

    async def close(self):
        self.closed=True
        await self.keeper.close()
        jobs=[v[0] for v in self.file_jobs.values()]
        self.file_jobs.clear()
        for task in jobs:task.cancel()
        if jobs:await asyncio.gather(*jobs,return_exceptions=True)
        self.rates.clear()
        if self.download:
            job=self.download
            self.discard(job)
            await asyncio.gather(job["task"],return_exceptions=True)
