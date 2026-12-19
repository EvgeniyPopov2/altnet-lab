"""Временные отправитель и получатель. Между отправкой и чтением оба процесса завершаются."""
import asyncio
import base64
import contextvars
import weakref
import json
from pathlib import Path
import runpy
import sys
import time
import traceback
from types import SimpleNamespace

lab=runpy.run_path(str(Path.cwd()/"worker.py"))
import keeper_client as kc
import contact_sync as sync
from fast_replicas import FastCopies

def reply(**data):
    print(json.dumps(data),flush=True)


async def main():
    cfg=json.loads(sys.stdin.readline())
    a=lab["Run"](cfg)
    [k]=a.roles
    assert k in (6,7)
    six=cfg.get("six") is True
    resilient=cfg.get("refill") or cfg.get("large") or cfg.get("video")
    helpers=[0,1,2,3,4,5,8,9] if six else [0,2,4]
    pool=cfg.get("pool") is True
    if pool:helpers=[0,1,2,8,9,3,4,5]
    elif cfg.get("refill"):helpers.append(10)
    a.members=[a.tags[j] for j in helpers]
    me=dict(id=a.ids[k],device=a.ids[k],certificate=a.certificate)
    c=sync.Sync(SimpleNamespace(me=me,room=False,route_current=lambda:True,bound=a.bound))
    c.copies=FastCopies(c,{})
    cards={a.ids[int(i)]:v for i,v in cfg["dest"].items()}
    def lookup(slot,dev):
        assert slot==kc.SLOT
        return cards.get(dev)
    c.mail=SimpleNamespace(get=lookup)
    def peers(j):
        return {a.ids[int(n)]:dict(id=a.ids[int(n)],dev=a.ids[int(n)],own=False,
                route=None,key=bytes.fromhex(pair)) for n,pair in cfg["pairs"][str(j)].items()}
    c.peers=peers(k)
    dials=0
    dial=c.open_peer
    async def open_peer(chosen):
        nonlocal dials
        dials+=1
        assert chosen[2]==kc.PORT
        reader,writer=await dial(chosen)
        reader.test_writer=weakref.ref(writer)
        return reader,writer
    c.open_peer=open_peer
    active=peak=requests=retries=0
    indexes=index_peak=0
    schedule=cfg.get("schedule")
    if schedule=="film":assert cfg.get("video") and six and k==7 and a.size==8400001
    elif schedule:assert six and cfg.get("large") and k==7 and schedule in ("sliding","fixed","adaptive","routes","pipeline")
    reused_indices=0
    reused_primes=0
    if schedule=="film":
        release=c.release_stream
        def observed(slot):
            nonlocal reused_indices,reused_primes
            result=release(slot)
            if result and slot[3]=="index":reused_indices+=1
            if result and slot[3]=="primeIndex":reused_primes+=1
            return result
        c.release_stream=observed
    current=contextvars.ContextVar("current",default=None)
    cut={}
    failures=[]
    complete=set()
    delivered=[]
    if schedule=="adaptive":
        # Только TLS-поток тестового получателя, после заголовка и первых
        # 8 КиБ настоящего тела. Другие соединения и сеть хоста не меняем.
        resources=c.copies.window.resources
        read=resources.read
        async def fault(reader,count,background):
            key=current.get()
            if key and key[0]==0 and key[1]>=a.total//4 and not cut and count>8192:
                prefix=await read(reader,8192,background)
                assert len(prefix)==8192
                cut.update(key=key,prefix=len(prefix),at=time.monotonic())
                writer=reader.test_writer()
                writer.transport.abort()
                assert writer.is_closing()
                # Не подставляем ошибку транспортного уровня. Обычное чтение
                # должно само увидеть EOF или сброс на прерванном сокете.
                suffix=await read(reader,count-len(prefix),background)
                if count==key[2]*49156:
                    # Весь короткий ответ уже был в буфере, это не потеря.
                    cut.clear()
                return prefix+suffix
            return await read(reader,count,background)
        resources.read=fault

    # Измеряем пересечение времени жизни реальных билетов чтения.
    started={}
    overlap=[]
    async def client_read(j,q):
        # Тот же диспетчер билетов и лимитов, что у WorkspaceRecords.
        # Без циклов повтора тестового транспорта.
        listing=schedule=="film" and q in ({"mode":"index"},{"mode":"primeIndex"})
        key=(j,-1,0) if listing else (j,q["part"],q["span"])
        assert schedule=="film" or key not in complete
        arg=dict(op="attachment",issuer=a.ids[j],device=a.ids[j])
        token=current.set(key)
        try:
            ticket=(await c.copies.command(dict(arg,query=q)))["ticket"]
        finally:current.reset(token)
        assert all(k[0]!=j for k in started)
        started[key]=time.monotonic()
        try:return await await_ticket(key,arg,ticket)
        finally:
            start=started.pop(key)
            for other,since in started.items():
                if key[1]!=other[1]:overlap.append(time.monotonic()-max(start,since))

    async def await_ticket(key,arg,ticket):
        data=bytearray()
        while True:
            if not data:await asyncio.sleep(.12)
            result=await c.copies.command(dict(arg,ticket=ticket,offset=len(data)))
            if result.get("waiting"):continue
            if schedule=="film" and not key[2] and (not result or result.get("interrupted")):
                assert not data
                return None
            if result.get("interrupted"):
                assert not data
                failures.append(key)
                return None
            data.extend(base64.urlsafe_b64decode(result["chunk"]+"==="))
            if not result["more"]:
                complete.add(key)
                if schedule=="film" and key[2]:delivered.append(key)
                if key==cut.get("key"):cut["resumed"]=round(time.monotonic()-cut["at"],3)
                return bytes(data)
    async def get(who,j,**q):
        nonlocal active,peak,requests,indexes,index_peak
        requests+=1
        if schedule=="film" and q=={"mode":"index"}:
            indexes+=1
            index_peak=max(index_peak,indexes)
            assert indexes+active<=(2 if active else 4)
            try:return await transfer(who,j,**q)
            finally:indexes-=1
        active+=1
        peak=max(peak,active)
        if schedule:assert active+indexes<=2
        try:return await transfer(who,j,**q)
        finally:active-=1
    async def transfer(who,j,**q):
        nonlocal retries
        assert who==k
        if "span" in q:q["batch"]=1
        # Для просмотра даже список проходит через установленный FastCopies.
        # Недоступный источник не должен задерживать поиск других на 180 с.
        if schedule=="film" and q=={"mode":"primeIndex"}:
            return await client_read(j,q) or b"0"
        if schedule=="film" and q=={"mode":"index"}:return await client_read(j,q)
        if schedule in ("adaptive","routes","pipeline","film") and q.get("mode")=="forward":return await client_read(j,q)
        attempts=24 if resilient else 7
        deadline=time.monotonic()+180
        for seq in range(attempts):
            try:return await kc.retrieve(c.copies,c.peers[a.ids[j]],q)
            except kc.ERRORS:
                if seq+1==attempts or (resilient and time.monotonic()>=deadline):raise
                retries+=1
                await asyncio.sleep(min(6,seq+2) if resilient else 2)
    a.get=get
    try:
        if cfg.get("handoff"):
            # Второй исходящий адрес тестового отправителя. Нет ключей файла.
            job=cfg["handoff"]
            assert k==6 and cfg["refill"] and kc.is_reserve(job) and job["plan"]["lane"]==8
            cap=json.loads(await get(6,10,mode="reserveCapacity",target=a.tags[7]))
            assert cap["refill"] and cap["spare6"]*1024**2>=job["size"]
            assert await kc.push(c.copies,c.peers[a.ids[10]],cards[a.ids[10]],job)
            reply(assigned=True)
        elif k==6:
            plans={}
            for j in helpers:
                proxy=SimpleNamespace(sync=SimpleNamespace(self_device=a.ids[j],peers=peers(j),mail=c.mail),owner=a.ids[j])
                plans[j],_=kc.inbox_request(proxy,cards[a.ids[j]],a.tags,cfg["until"])
            reply(enroll=plans)
            assert json.loads(await asyncio.to_thread(sys.stdin.readline))=={"send":True}
            # Готовность канала управления ещё не означает, что есть путь к хранилищу.
            rooms={}
            async def probe(j):
                deadline=time.monotonic()+210
                while True:
                    try:
                        data=await kc.retrieve(c.copies,c.peers[a.ids[j]],dict(mode="reserveCapacity",target=a.tags[7]))
                    except kc.ERRORS:
                        if time.monotonic()>=deadline:raise
                        await asyncio.sleep(4)
                        continue
                    cap=json.loads(data)
                    assert cap["room"]>0 and cap["autonomous"]
                    if cfg.get("refill"):assert cap["refill"]
                    if pool:assert cap["pool"] and cap["spare3"]>=5
                    rooms[j]=cap
                    return
            await asyncio.gather(*(probe(j) for j in (helpers[:8] if six else [2,4])))
            if cfg.get("anticipate"):
                def balance():
                    proc=lab["codec"](dict(action="balance",size=a.wire,ids=a.ids,rows=rooms))
                    plan=json.loads(proc.stdout.read())
                    assert not proc.wait(timeout=20)
                    return plan
                plan=balance()
                # Номера ролей для измерения риска должны совпадать во всех запусках.
                assert sorted(plan["initial"][:6])+sorted(plan["initial"][6:])==helpers
                a.members=[a.tags[j] for j in sorted(plan["initial"][:6])+sorted(plan["initial"][6:])]
                reply(reachable=True,balance=plan)
            else:reply(reachable=True)
            item=a.send()
            tasks=dict(kc.scheduled(a.ids[k],set(a.members)))
            assert len(tasks)==len(helpers) and item["blocks"]==a.total
            reply(order=item["id"],digests=[tasks[t]["digest"] for t in a.members])
            async def push(j):
                job=tasks[a.tags[j]]
                # При смене пути Tor повторяем вход по тому же поручению.
                # Получатель возвращает позицию последнего принятого блока.
                attempts=36 if resilient else 10
                deadline=time.monotonic()+(1150 if cfg.get("large") else 460)
                for seq in range(attempts):
                    try:
                        if await kc.push(c.copies,c.peers[a.ids[j]],cards[a.ids[j]],job):return
                    except kc.ERRORS:
                        if seq+1==attempts or (resilient and time.monotonic()>=deadline):raise
                        await asyncio.sleep(min(8,seq+2) if resilient else 2)
                raise TimeoutError()
            if six:
                # Поручения выдаются только после подтверждения всех шести
                # загрузок, чтобы первичную рассылку не считать отказом.
                gate=asyncio.Semaphore(2)
                async def upload(j):
                    async with gate:
                        start=time.monotonic()
                        await push(j)
                        speed={}
                        if cfg.get("anticipate"):
                            speed["confirmedKiB"]=c.copies.keeper.speed(kc.address(cards[a.ids[j]]))
                            assert speed["confirmedKiB"]
                            rooms[j]["localKiB"]=speed["confirmedKiB"]
                        reply(upload=j,elapsed=round(time.monotonic()-start,2),**speed)
                await asyncio.gather(*(upload(j) for j in range(3 if pool else 6)))
                if cfg.get("anticipate"):reply(measured=balance())
                assert json.loads(await asyncio.to_thread(sys.stdin.readline))=={"activate":True}
                if not cfg.get("readOnlyTest"):await asyncio.gather(push(8),push(9))
                if pool:await asyncio.gather(*(push(j) for j in (3,4,5)))
                elif cfg.get("refill"):reply(handoff=tasks[a.tags[10]])
            else:
                await push(0)
                await asyncio.gather(push(2),push(4))
            reply(sent=c.copies.outgoingBytes)
        else:
            if cfg.get("fresh"):
                # Контрольный прогон. Закрываем каждый поток после чтения,
                # не затрагивая проверку сертификатов, роли или лимиты.
                c.save_stream=lambda slot,reader,writer,left:writer.close()
            before=time.monotonic()
            if schedule=="film":
                result=await a.watch(cfg["order"],None,{j:j for j in cfg["read"]},cold=cfg.get("cold",False))
                assert peak==2 and not active and not started and not indexes
                assert index_peak==result["indexPeak"]
                counts={j:sum(span for slot,_,span in delivered if slot==j) for j in cfg["read"]}
                assert requests==result["primes"]+result["indices"]+len(delivered)+len(failures)
                assert reused_primes<=result["prepared"]<=2
                reply(download=result,peak=peak,requests=requests,failures=len(failures),blocksByRole=counts,
                      reusedIndices=reused_indices,reusedPrimes=reused_primes,dials=dials,seconds=round(time.monotonic()-before,2),
                      indexSeconds=result["indexSeconds"])
                return
            if six:
                providers={}
                async def read_index(j):
                    assert j in helpers
                    [row]=json.loads(await get(7,j,mode="index"))
                    return row
                if schedule in ("sliding","adaptive","routes","pipeline"):
                    slots=asyncio.Semaphore(2)
                    async def limited(j):
                        async with slots:return await read_index(j)
                    rows=await asyncio.gather(*(limited(j) for j in cfg["read"]))
                else:rows=[await read_index(j) for j in cfg["read"]]
                indexed=time.monotonic()
                for j,row in zip(cfg["read"],rows):
                    lane=row["lane"]
                    assert row["lanes"]==(3 if pool else 6) and lane not in providers and row["id"]==cfg["order"]
                    if pool:assert lane=={8:1,9:0,5:2}[j]
                    else:assert lane==(j if j<6 else cfg["lost"][j-8])
                    if providers:assert header==row["header"]
                    else:header=row["header"]
                    providers[lane]=j
                assert len(providers)==(2 if pool else 6 if schedule in ("routes","pipeline") else 4)
                result=await a.download(cfg["order"],header,providers,3 if pool else 6,schedule)
            else:result=await a.pair(cfg["offline"])
            assert c.copies.incomingBytes>=a.total*196624
            stats={}
            if schedule:
                assert not active and peak==2
                if schedule in ("routes","pipeline"):
                    assert not started
                    if schedule=="pipeline":assert overlap and sum(overlap)>0
                    else:assert not overlap
                    stats.update(overlapCount=len(overlap),overlapSeconds=round(sum(overlap),3))
                    assert len(complete)==4*len(result["spans"])
                    # У каждой порции ровно четыре разные роли. После
                    # обрыва состав следующей четвёрки может измениться.
                    segments={}
                    for lane,part,span in complete:
                        assert lane in cfg["read"]
                        segments.setdefault((part,span),set()).add(lane)
                    pos=0
                    for span in result["spans"]:
                        assert len(segments.pop((pos,span)))==4
                        pos+=span
                    assert pos==a.total and not segments
                    assert requests==6+len(complete)+len(failures)
                    stats["failures"]=len(failures)
                elif schedule=="adaptive":
                    spans=result["spans"]
                    assert sum(spans)==a.total and len(complete)==4*len(spans)
                    assert cut["key"] in failures and cut["key"] in complete and "resumed" in cut
                    assert requests==4+len(complete)+len(failures)
                    assert all(key in complete for key in failures)
                    result["resume"]=dict(block=cut["key"][1],span=cut["key"][2],prefix=cut["prefix"],
                                          seconds=cut["resumed"],repeats=len(failures),unique=len(complete))
                else:assert requests==4+4*((a.total+7)//8)
                if schedule in ("adaptive","routes","pipeline"):
                    # Только номера ролей и объём успешных чтений, без адресов.
                    blocks={j:sum(span for slot,_,span in complete if slot==j) for j in cfg["read"]}
                    assert sum(blocks.values())==a.total*4
                    stats["blocksByRole"]=blocks
                stats.update(schedule=schedule,peak=peak,requests=requests,retries=retries,
                           indexSeconds=round(indexed-before,2),bodySeconds=round(time.monotonic()-indexed,2))
            reply(download=result,dials=dials,seconds=round(time.monotonic()-before,2),**stats)
    finally:
        c.mail=None
        await c.close()


if __name__=="__main__":
    try:asyncio.run(main())
    except Exception as e:
        reply(failed=type(e).__name__,where=[[Path(f.filename).name,f.lineno] for f in traceback.extract_tb(e.__traceback__)[-7:]])
        sys.exit(1)
