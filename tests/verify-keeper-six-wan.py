"""Шесть внешних служб и два пустых резерва. Только выделенный стенд."""
from contextlib import ExitStack,closing
import hashlib
import json
from pathlib import Path
import re
import runpy
import secrets
import time

HERE=Path(__file__).resolve().parent
duty=runpy.run_path(str(HERE/"verify-keeper-duty.py"))
wan,six=duty["wan"],duty["six"]
local,quiet,worker=duty["local"],duty["quiet"],duty["worker"]
WIDTH=49156
LANES=range(6)


def exercise_pool(apps,directory,config,uid,hashes,offer,wait_all,closed,event,status,pid,instances):
    width=98312
    client=apps[1]
    first,second=apps[2],apps[3]
    assert all(v is True for v in wait_all((3,4,5),"poolReady",150).values())
    assert local(first,"standby",id=uid)["refill"] is None
    assert local(second,"standby",id=uid)["refill"]==0
    event("queueAndPoolEmpty")
    def disconnect(j):
        offer(j,"finish","disconnect")
        assert wait_all([j],"closed",120)[j] is True
        closed()
        event("lost",j)
    def restored(host,j,lane):
        started=time.monotonic()
        deadline=started+540
        previous=-1
        noticed=started_repair=False
        check=time.monotonic()
        while time.monotonic()<deadline:
            row=local(host,"status",id=uid,lane=lane)
            if not noticed and row.get("suspect")==lane:
                event("suspected",lane)
                noticed=True
            if not started_repair and (row.get("repairing") or row["ready"]):
                event("repairStarted",lane)
                started_repair=True
            if previous!=row["blocks"]:
                assert previous<row["blocks"]<=43
                previous=row["blocks"]
                # Дополнительное окно только за сохранённые блоки. Бездействие
                # и повторные подключения не продлевают проверку.
                if previous:
                    deadline=min(started+720,max(deadline,time.monotonic()+180))
                event("progress",dict(lane=lane,blocks=previous))
            if row["ready"]:
                assert row["digest"]==hashes[lane] and row["blocks"]==43 and row["bytes"]==43*width
                assert pid(host)==instances[j]
                closed()
                event("restored",dict(lane=lane,verified=True,sameProcess=True))
                return
            if time.monotonic()>check:
                status()
                closed()
                check=time.monotonic()+30
            time.sleep(3)
        raise TimeoutError("repair")
    disconnect(1)
    restored(first,8,1)
    deadline=time.monotonic()+150
    while local(second,"standby",id=uid)["refill"]!=1:
        if time.monotonic()>=deadline:raise TimeoutError("refill")
        time.sleep(3)
    event("lastStandby")
    disconnect(0)
    restored(second,9,0)
    assert wait_all([5],"joined",380)[5] is True
    assert local(second,"pool",id=uid)["chosen"]
    closed()
    event("selected",5)
    disconnect(2)
    assert wait_all([5],"rebuilt",560)[5] is True
    closed()
    event("poolRepaired")
    with worker(client,directory,dict(config(2),read=[5,9],order=uid)) as (_,receive):
        row=receive()
    result=row["download"]
    assert sorted(result["providers"].values())==[5,9]
    assert result["bytes"]==8400001 and result["blocks"]==43
    assert result["verifiedHeader"] and result["gcm"] and result["sha256"]
    event("onlyReplacements",row)
    for j in (3,4,5):offer(j,"finish",True)
    assert all(x is True for x in wait_all((3,4,5),"closed",150).values())


def verify(directory,delivery,*,anticipate=False,refill=False,pool=False,large=False,compare=False,adaptive=False,reading=False,pipeline=False,video=False):
    if video:
        assert not any((anticipate,refill,pool,large,compare,adaptive,reading,pipeline))
    assert not pipeline or reading
    assert not reading or adaptive
    assert not adaptive or (large and not compare)
    assert not compare or large
    assert sum((anticipate,refill,pool,large))<=1
    assert __debug__ and (directory/"isolated-keeper-lab").is_file()
    if video:reading=True
    file=directory/"duty.json"
    assert not file.exists()
    six.prepare(directory)
    size=(64 if adaptive and not pipeline else 32)*1024**2+1 if large else 8400001
    blocks=1+(size-1)//(4*WIDTH-16)
    if large:assert blocks==(342 if adaptive and not pipeline else 171)
    package=json.loads((directory/"manifest.json").read_text("utf-8"))
    sha=package["entries"]["Browser/altnet-linux/keeper_service.py"]
    assert hashlib.sha256((HERE.parent/"browser/tor-browser/linux/keeper_service.py").read_bytes().replace(b"\r\n",b"\n")).hexdigest()==sha
    report=dict(bytes=size,blocks=blocks,large=large,ubuntu=package["package"],service=sha,events=[],synthetic=True)
    start=time.monotonic()
    def event(key,value=True):
        row=dict(event=key,seconds=round(time.monotonic()-start,2),data=value)
        print(row,flush=True)
        report["events"].append(row)
        file.write_text(json.dumps(report,indent=2))
    guest=runpy.run_path(str(HERE/"keeper-wan-ubuntu.py"))
    people=[six.identity() for _ in range(2)]
    ids=[secrets.token_hex(32) for i in LANES]+[p["endpoint"]["device"] for p in people]+[secrets.token_hex(32) for _ in (8,9)]
    if refill:ids.append(secrets.token_hex(32))
    pairs={k:{} for k in range(len(ids))}
    for k in pairs:
        for j in range(k):
            pairs[k][j]=pairs[j][k]=secrets.token_hex(32)
    with ExitStack() as hosts:
        apps={n:hosts.enter_context(closing(six.ssh(n))) for n in (1,2,3)}
        reserves={8:apps[2],9:apps[3]}
        if refill:reserves[10]=apps[1]
        def pid(c):return int(six.run(c,"systemctl show -p MainPID --value altnet-keeper"))
        def closed():
            for c in apps.values():quiet(c)
        for c in apps.values():
            c.get_transport().set_keepalive(10)
            assert six.run(c,"cat /opt/altnet-browser/BUILD-SHA256")==package["package"]
            if large:assert int(six.run(c,"df -PB1 /dev/shm|tail -1").split()[3])>size*4+450*1024**2
        closed()
        instances={j:pid(c) for j,c in reserves.items()}
        assert min(instances.values())>1
        hello={j:local(c,"hello",sha=sha) for j,c in reserves.items()}
        initial={j:local(c,"stats") for j,c in reserves.items()}
        with ExitStack() as stack:
            gates={j:[wan["Gate"](stack,apps[n],j+4,guest["modules"](),extended=True,large=large) for n in ((1,2) if j%2==0 else (2,1))]
                   for j in LANES}
            def offer(j,slot,value):
                for gate in gates[j]:gate.exchange(slot,value=value)
            for j,(first,backup) in gates.items():
                first.invite.update(backup=backup.invite,duty=True,six=True)
                offer(j,"config",dict(ids=ids,size=size))
            status=stack.enter_context(delivery({j+4:g[0].invite for j,g in gates.items()}))
            event("started")
            def wait_all(roles,slot,limit):
                results={}
                deadline=time.monotonic()+limit
                check=time.monotonic()
                while time.monotonic()<deadline:
                    for j in roles:
                        if j in results:continue
                        for gate in gates[j]:
                            row=gate.exchange(slot)
                            if row is not None:
                                results[j]=row
                                event(slot,j)
                                break
                    if len(results)==len(roles):return results
                    if time.monotonic()>=check:
                        status()
                        check=time.monotonic()+15
                    time.sleep(2)
                raise TimeoutError((slot,sorted(set(roles)-results.keys())))
            hello.update(wait_all(LANES,"hello",530))
            address=six.run(apps[1],"ip -6 -o addr show tun0 scope global|awk '{print $4}'|cut -d/ -f1")
            assert len({v["ip"] for v in hello.values()}|{address})==9
            assert len({v["pin"] for v in hello.values()})==len(hello)
            if refill:assert hello[10]["ip"]==address
            until=int(time.time())+(5200 if large else 2250)
            cards={k:dict(address=v["ip"],pin=v["pin"],until=until,inbox=True) for k,v in hello.items()}
            def config(n):
                return dict(sha=package["package"],size=size,n=n,wan=True,six=True,video=video,large=large,address=address,refill=refill or pool,pool=pool,
                            ids=ids,pairs=pairs if n==1 else {7:pairs[7]},dest=cards,until=until,
                            crypto=dict(secret=people[n-1]["secret"],me=people[n-1]["endpoint"],peer=people[2-n]["endpoint"]))
            # На node1 запускаются последовательно два разных временных профиля.
            with worker(apps[1],directory,dict(config(1),anticipate=anticipate,readOnlyTest=reading)) as (send,receive):
                plans=receive()["enroll"]
                def revoke(c,owner):
                    assert local(c,"cleanup",owner=owner)
                for j,c in reserves.items():
                    req=plans[str(j)]
                    # У роли 0 два тестовых адреса с одним сертификатом. Первый
                    # отвечает на опросы, затем разрывает запрос порции.
                    [peer]=[p for p in req["peers"] if p["peer"]==plans["0"]["owner"]]
                    [route]=peer["routes"]
                    assert route==[cards[0]["address"],cards[0]["pin"],17923]
                    if not anticipate and not refill and not pool and not reading:peer["routes"].insert(0,route[:2]+[17908])
                    stack.callback(revoke,c,req["owner"])
                    assert local(c,"enroll",request=req,six=True,refill=refill)
                for j in LANES:offer(j,"link",dict(plans[str(j)],testForecast=anticipate,testRefill=refill,testPool=pool,testReading=reading,**({"testVideo":True} if video else {})))
                assert all(x is True for x in wait_all(LANES,"ready",450).values())
                event("delegated")
                send(send=True)
                placement=receive()
                assert placement["reachable"]
                if anticipate:event("placement",placement["balance"])
                event("routesReady")
                msg=receive()
                uid=msg["order"]
                assert re.fullmatch("[a-f0-9]{64}",uid)
                hashes=msg["digests"]
                primary=range(3) if pool else LANES
                assert len(set(hashes[:len(primary)]))==len(primary)
                for j in LANES:offer(j,"take",dict(id=uid,lane=j,digest=hashes[j%len(primary)]))
                times={}
                for _ in primary:
                    row=receive()
                    j=row["upload"]
                    assert j in primary and j not in times
                    times[j]=row["elapsed"]
                    event("upload",row)
                if anticipate:event("rebalance",receive()["measured"])
                for j,row in wait_all(primary,"shard",220).items():
                    assert row==dict(lane=j,bytes=blocks*(98312 if pool else WIDTH))
                send(activate=True)
                if refill:handoff=receive()["handoff"]
                sent=receive()["sent"]
                assert sent>=6*blocks*WIDTH
                event("stored",sent)
            if refill:
                # У службы приём привязан к tun0. Для последнего поручения
                # меняем адрес временного отправителя, без переноса файла.
                cfg=dict(config(1),address=hello[8]["ip"],handoff=handoff,
                         dest={10:cards[10]},pairs={6:{10:pairs[6][10]}})
                del cfg["crypto"]
                with worker(apps[2],directory,cfg) as (_,receive):
                    assert receive()==dict(assigned=True)
                assert local(apps[1],"standby",id=uid)["refill"]==0
                event("queuedWithoutBlocks")
            closed()
            event("allClientsExited")
            if video:
                totals={j:0 for j in LANES}
                for host in (2,3):
                    closed()
                    event("watching",host)
                    with worker(apps[host],directory,dict(config(2),address=hello[host+6]["ip"],
                                read=list(LANES),order=uid,schedule="film",cold=True)) as (_,receive):
                        row=receive()
                    result=row["download"]
                    assert result["total"]==43 and result["read"]<43 and row["peak"]==2
                    assert result["cold"] and result["indexPeak"]==4 and not result["cached"] and not result["backgroundSeconds"]
                    assert result["verifiedHeader"] and result["gcm"] and result["verifiedClips"]
                    assert [f["start"] for f in result["frames"]]==[0,8,16,32,8,16]
                    assert result["frames"][0]["blocks"]<4 and result["frames"][-1]["blocks"]<43
                    parts={int(k):v for k,v in row["blocksByRole"].items()}
                    assert sorted(parts)==list(LANES) and sum(x>0 for x in parts.values())>=4
                    assert sum(parts.values())%4==0 and 4*result["read"]<=sum(parts.values())<4*blocks
                    for j,n in parts.items():
                        assert type(n) is int and 0<=n<=blocks
                        totals[j]+=n
                    event("played"+str(host),row)
                for j in LANES:offer(j,"finish",dict(readBlocks=totals[j]))
                assert all(x is True for x in wait_all(LANES,"closed",420).values())
                stack.close()
                event("gatesClosed")
                closed()
                for j,c in reserves.items():assert local(c,"hello",sha=sha)==hello[j]
                report["accepted"]=True
                event("cleaned")
                return
            if reading:
                # Отдельный сценарий загрузки. Автор завершил работу, пустые
                # резервы не активированы. Один получатель восстанавливает
                # обрыв при ровно четырёх ролях, другой выбирает из шести.
                totals={j:0 for j in LANES}
                cases=[(2,[0,1,4,5],"adaptive"),(3,list(LANES),"routes")]
                if pipeline:
                    # Одинаковые файл и шесть служб, разные чистые профили.
                    # Чередование снимает преимущество первого запуска.
                    cases=[(n,list(LANES),s) for n,s in ((2,"routes"),(2,"pipeline"),(3,"pipeline"),(3,"routes"))]
                for host,roles,schedule in cases:
                    closed()
                    event("reading",dict(host=host,schedule=schedule) if pipeline else host)
                    with worker(apps[host],directory,dict(config(2),address=hello[host+6]["ip"],
                                read=roles,order=uid,schedule=schedule)) as (_,receive):
                        row=receive()
                    result=row["download"]
                    assert row["schedule"]==schedule and row["peak"]==2
                    assert result["bytes"]==size and result["blocks"]==blocks
                    assert result["verifiedHeader"] and result["gcm"] and result["sha256"]
                    assert sorted(result["providers"].values())==roles
                    spans=result["spans"]
                    assert sum(spans)==blocks and all(1<=n<=8 for n in spans)
                    if schedule=="adaptive":
                        r=result["resume"]
                        assert r["prefix"]==8192 and r["seconds"]>0 and r["repeats"]>0
                        assert r["unique"]==4*len(spans)
                        assert row["requests"]==4+r["unique"]+r["repeats"]
                        assert r["block"] in {sum(spans[:i]) for i in range(1,len(spans))}
                    else:assert row["requests"]==6+4*len(spans)+row["failures"]
                    parts={int(k):v for k,v in row["blocksByRole"].items()}
                    assert sorted(parts)==roles and sum(parts.values())==blocks*4
                    # В отдельном чтении резерв может не понадобиться.
                    # Каждый из шести должен отдать данные за весь прогон.
                    assert sum(n>0 for n in parts.values())>=4
                    for j,n in parts.items():
                        assert type(n) is int and 0<=n<=blocks
                        totals[j]+=n
                    if pipeline:
                        assert (row["overlapSeconds"]>0)==(schedule=="pipeline")
                        assert (row["overlapCount"]>0)==(schedule=="pipeline")
                    event("received"+str(host)+(schedule if pipeline else ""),row)
                assert min(totals.values())>0 and sum(totals.values())==len(cases)*4*blocks
                for j in LANES:offer(j,"finish",dict(readBlocks=totals[j]))
                assert all(x is True for x in wait_all(LANES,"closed",420).values())
                stack.close()
                event("gatesClosed")
                closed()
                for j,c in reserves.items():assert local(c,"hello",sha=sha)==hello[j]
                report["accepted"]=True
                event("cleaned")
                return
            if pool:
                exercise_pool(apps,directory,config,uid,hashes,offer,wait_all,closed,event,status,pid,instances)
                stack.close()
                event("gatesClosed")
                closed()
                for j,c in reserves.items():assert local(c,"hello",sha=sha)==hello[j]
                report["accepted"]=True
                event("cleaned")
                return
            baseline={j:local(c,"standby",id=uid)["rx"] for j,c in reserves.items()}
            event("emptyReserves",len(baseline))
            # Два самых медленных узла, кроме контрольного порта роли 0.
            lost=[1,5] if anticipate or refill else sorted(sorted(range(1,6),key=times.get)[-2:])
            live=sorted(set(LANES)-set(lost))
            def disconnect(roles,failed=False):
                if failed and large:
                    assert len(roles)==2 and len(set(roles))==2 and 0 not in roles
                    target=time.time_ns()//1_000_000+45000
                    for j in roles:offer(j,"finish",target)
                    delays=wait_all(roles,"stopped",130)
                    assert all(type(v) is int and 0<=v<=5000 for v in delays.values())
                    skew=max(delays.values())-min(delays.values())
                    event("stopOffsetsMs",dict(byLane=delays,skew=skew))
                    assert skew<=2000
                else:
                    for j in roles:offer(j,"finish","disconnect" if failed else True)
                assert all(x is True for x in wait_all(roles,"closed",150).values())
            if anticipate:
                def observe(expected,timeout):
                    limit=time.monotonic()+timeout
                    while time.monotonic()<limit:
                        samples=[local(c,"sample",id=uid) for c in reserves.values()]
                        assert all(not x["blocks"] and not x["preventive"] for x in samples)
                        if all(x["observed"]==expected for x in samples):
                            closed()
                            event("observed",expected)
                            return
                        time.sleep(2)
                    raise TimeoutError("forecast sample")
                def toggle(command,ack):
                    for j in lost:offer(j,command,True)
                    assert all(x is True for x in wait_all(lost,ack,90).values())
                observe(-1,205)
                for index in ("1","2"):
                    toggle("pause"+index,"paused"+index)
                    observe(lost,145)
                    toggle("resume"+index,"back"+index)
                    if index=="1":observe(-1,170)
                event("bothReturned",lost)
            else:
                event("disconnecting",lost)
                disconnect(lost,True)
                closed()
                event("twoOffline",lost)
            previous={}
            ready={}
            noticed=set()
            repairing=set()
            deadline=time.monotonic()+(2300 if large else 1120)
            check=time.monotonic()
            while time.monotonic()<deadline:
                for j,c in reserves.items():
                    if j==10 and len(lost)==2:continue
                    if j in ready:continue
                    lane=lost[j-8]
                    row=local(c,"status",id=uid,lane=lane,six=True)
                    if large:
                        if j not in noticed and row.get("suspect")==lane:
                            event("suspected",lane)
                            noticed.add(j)
                        if j not in repairing and (row.get("repairing") or row["ready"]):
                            event("repairStarted",lane)
                            repairing.add(j)
                        assert previous.get(j,0)<=row["blocks"]<=blocks
                    if previous.get(j)!=row["blocks"]:
                        previous[j]=row["blocks"]
                        event("blocks",dict(reserve=j,lane=lane,blocks=row["blocks"]))
                    if not row["ready"]:continue
                    assert row["digest"]==hashes[lane] and row["blocks"]==blocks and row["bytes"]==blocks*WIDTH
                    assert pid(c)==instances[j]
                    if anticipate:
                        assert local(c,"sample",id=uid)["preventive"]
                        assert blocks*WIDTH<=row["rx"]-baseline[j]<4*blocks*WIDTH
                    else:assert row["rx"]-baseline[j]>=4*blocks*WIDTH
                    stats=local(c,"stats")
                    switches=stats["switches"]-initial[j]["switches"]
                    ready[j]=dict(lane=lane,sameProcess=True,digest=True,received=row["rx"]-baseline[j],
                                  switches=switches,alternateProbes=stats["probes"]-initial[j]["probes"])
                    event("restored",ready[j])
                if refill and len(ready)==2 and len(lost)==2:
                    standby=local(apps[1],"standby",id=uid)
                    if standby["refill"]==1:
                        closed()
                        event("refilledWithoutBlocks",dict(ready=2,standby=1))
                        lost=lost+[3]
                        live.remove(3)
                        disconnect([3],True)
                        event("thirdOffline",3)
                if len(ready)==len(reserves):break
                if time.monotonic()>=check:
                    closed()
                    status()
                    check=time.monotonic()+30
                time.sleep(3)
            else:raise TimeoutError("service recovery")
            closed()
            assert sorted(r["lane"] for r in ready.values())==sorted(lost)
            if anticipate:
                event("bothProtected",ready)
                event("disconnecting",lost)
                disconnect(lost,True)
                closed()
                event("twoOffline",lost)
            else:
                if not refill:assert sum(r["switches"] for r in ready.values())>=1
                event("autonomousRepair",ready)
            def read(name,roles,host=1,schedule=None):
                source=address if host==1 else hello[host+6]["ip"]
                with worker(apps[host],directory,dict(config(2),address=source,read=roles,order=uid,lost=lost,schedule=schedule)) as (_,receive):
                    row=receive()
                result=row["download"]
                assert sorted(result["providers"].values())==sorted(roles) and len(roles)==4
                assert result["bytes"]==size and result["blocks"]==blocks
                assert result["verifiedHeader"] and result["gcm"] and result["sha256"]
                if schedule:
                    assert row["schedule"]==schedule and row["peak"]==2
                    if adaptive:
                        r=result["resume"]
                        assert r["prefix"]==8192 and r["seconds"]>0 and r["repeats"]>0
                        spans=result["spans"]
                        assert sum(spans)==blocks and all(1<=n<=8 for n in spans)
                        assert r["unique"]==4*len(spans)
                        assert row["requests"]==4+r["unique"]+r["repeats"]
                        assert r["block"] in {sum(spans[:i]) for i in range(1,len(spans))}
                    else:assert row["requests"]==4+4*((blocks+7)//8)
                event(name,row)
            if refill:
                read("afterThirdLoss",live+[10],2)
                read("bothRebuilt",live[:2]+[8,9])
                disconnect(live)
            else:
                # Поменять порядок запусков, чтобы первым на маршруте
                # оказывался то новый, то прежний алгоритм. Профили чистые.
                if compare:read("fixedFour",live,schedule="fixed")
                read("originalFour",live,schedule="adaptive" if adaptive else "sliding" if compare else None)
                disconnect(live[2:])
                event("fourOriginalsOffline",sorted(lost+live[2:]))
                read("bothRebuilt",live[:2]+[8,9],schedule="adaptive" if adaptive else "sliding" if compare else None)
                if compare:read("fixedRebuilt",live[:2]+[8,9],schedule="fixed")
                disconnect(live[:2])
        event("gatesClosed")
        closed()
        for j,c in reserves.items():assert local(c,"hello",sha=sha)==hello[j]
        report["accepted"]=True
        event("cleaned")
