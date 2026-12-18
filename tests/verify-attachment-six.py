"""Сетевой тест только в лаборатории. Не изменяет каталоги рабочих профилей."""
import concurrent.futures
import hashlib
import json
import logging
from pathlib import Path
import re
import runpy
import secrets
import shlex
import struct
import subprocess
import sys
import time
from types import SimpleNamespace

repo=Path(__file__).resolve().parents[1]
def ssh(n):
    return client({**configs["node"+str(n)],"authTimeout":50,"bannerTimeout":60})

def run(c,cmd,timeout=60):
    i,o,e=c.exec_command(cmd,timeout=timeout)
    i.close()
    data=o.read()
    if o.channel.recv_exit_status():raise RuntimeError("Ошибка проверки на ВМ")
    return data.decode().strip()

def py(c,script):
    return run(c,"python3 -IB -c "+shlex.quote(script))

def identity():
    a=b'{"action":"identity"}'
    return json.loads(subprocess.check_output(['node',str(out/"codec.cjs")],input=struct.pack('>I',len(a))+a))

# Отдельная временная служба с настоящим обработчиком AltNet.
# На второй ВМ порт тестового клиента освободился после его завершения.
FOURTH=r"""import asyncio,os,socket,ssl,sys,tarfile,tempfile
from pathlib import Path
sys.path.insert(0,"/usr/local/lib/altnet-keeper")
import keeper_service as ks
async def serve(root):
    srv=ks.Server(ks.Vault(root,32,100))
    iface,addr=ks.mesh()
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version=ctx.maximum_version=ssl.TLSVersion.TLSv1_3
    ctx.load_cert_chain(root/"tls.pem",root/"tls.key")
    with socket.socket(socket.AF_INET6,socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET,socket.SO_BINDTODEVICE,iface.encode()+b"\x00")
        s.setsockopt(socket.IPPROTO_IPV6,socket.IPV6_V6ONLY,1)
        s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
        s.bind((addr,17908))
        s.setblocking(False)
        async with await asyncio.start_server(srv.accept,sock=s,ssl=ctx,ssl_handshake_timeout=6) as listener:
            print("ready",flush=True)
            await listener.serve_forever()
os.umask(0o077)
with tempfile.TemporaryDirectory() as tmp:
    files={"tls.pem","tls.key","publisher","vault.sqlite"}
    with tarfile.open(fileobj=sys.stdin.buffer,mode="r|") as tar:
        for member in tar:
            assert member.isfile() and 0<member.size<32*1024**2
            files.remove(member.name)
            (Path(tmp)/member.name).write_bytes(tar.extractfile(member).read())
    assert not files
    asyncio.run(serve(Path(tmp)))
"""


def rebalance_test(apps,request,event,status,item,reopen,forecast,rotated):
    total=item["blocks"]
    assert re.fullmatch("[0-9a-f]{64}",item["id"])
    assert [status(n)["ready"] for n in (1,2,3)]==[1,1,0]
    baseline=status(3)["received"]
    def spare():
        row=status(3)
        assert row["items"]==1 and row["waiting"]==1 and row["reserved"]==total*98312
        # Счётчик месячный и учитывает в том числе короткие ответы на опросы.
        assert not row["ready"]
        assert run(apps[3].c,"sudo -n -u altnet-keeper python3 -IB -c "+shlex.quote(
            "import sqlite3;print(sqlite3.connect('file:/var/lib/altnet-keeper/vault.sqlite?mode=ro',uri=True).execute('SELECT count(*) FROM blocks').fetchone()[0])"))=="0"
        return row
    spare()
    assert request(2,cmd="extra")
    for n in (1,2):
        assert request(n,cmd="finish") and apps[n].output.channel.recv_exit_status()==0
    event("allClientsExited",True)
    unit="altnet-test-fourth-"+secrets.token_hex(6)
    c=apps[2].c
    def digest(n):
        verify="""import hashlib,json,sqlite3
db=sqlite3.connect('file:/var/lib/altnet-keeper/vault.sqlite?mode=ro',uri=True)
[(i,m,pos,ready)]=db.execute('SELECT id,meta,pos,ready FROM objects')
meta=json.loads(m)
assert i==%r and pos==%d and ready and meta['lane']==1
h=hashlib.sha256(meta['header'].encode())
for j,(offset,data) in enumerate(db.execute('SELECT pos,data FROM blocks WHERE id=? ORDER BY pos',(i,))):
    assert j==offset and len(data)==98312
    h.update(data)
assert j+1==pos and h.hexdigest()==meta['digest']
print(h.hexdigest())
"""%(item["id"],total)
        return run(apps[n].c,"sudo -n -u altnet-keeper python3 -IB -c "+shlex.quote(verify))
    def action(n,verb):
        run(apps[n].c,"sudo -n systemctl "+verb+" altnet-keeper")
        assert run(apps[n].c,"systemctl show -p ActiveState --value altnet-keeper")==("inactive" if verb=="stop" else "active")
    def wait_for(check,timeout):
        until=time.monotonic()+timeout
        while time.monotonic()<until:
            v=status(3)
            if check(v):return v
            time.sleep(2)
        raise TimeoutError(("reserve",v))
    cmd=("cd "+apps[2].path+"/fourth && tar -cf - tls.key tls.pem publisher vault.sqlite | "
         "sudo -n systemd-run --quiet --collect --wait --pipe --unit="+unit+
         " -p DynamicUser=yes -p ProtectHome=yes -p PrivateTmp=yes -p NoNewPrivileges=yes"
         " -p CapabilityBoundingSet= -p RuntimeMaxSec=540 /usr/bin/python3 -IBu -c "+shlex.quote(FOURTH))
    try:
        i,o,e=c.exec_command(cmd,timeout=60)
        i.close()
        if o.readline().strip()!="ready":raise RuntimeError(e.read().decode()[-400:])
        original=digest(2)
        event("fourthServiceReady",True)
        if forecast:
            def history():
                script="""import json,sqlite3
db=sqlite3.connect('file:/var/lib/altnet-keeper/vault.sqlite?mode=ro',uri=True)
row=db.execute('SELECT history FROM observations').fetchone()
print(json.dumps([n for _,n in json.loads(row[0])] if row else []))
"""
                return json.loads(run(apps[3].c,"sudo -n -u altnet-keeper python3 -IB -c "+shlex.quote(script)))
            # После запуска четвёртой роли дождаться полноценного наблюдения.
            action(3,"restart")
            wait_for(lambda r:history()[-1:]==[-1],100)
            spare()
            event("healthyBaseline",True)
            for cycle in (1,2):
                action(2,"stop")
                wait_for(lambda r:r["suspect"]==1 and history()[-1:]==[1],110)
                spare()
                action(2,"start")
                t=time.monotonic()
                event("briefLossRecovered",cycle)
                if cycle==1:
                    wait_for(lambda r:r["suspect"]==0 and history()[-3:]==[-1,1,-1],80)
                    spare()
                    event("shortOutageNoTransfer",True)
                    # История остаётся в базе. Таймер длительного отказа сбрасывается.
                    action(3,"restart")
                    assert history()[-3:]==[-1,1,-1]
                    event("observationsSurvivedRestart",True)
                else:
                    before=status(2)["sent"]
            v=wait_for(lambda r:r["ready"]==1 and r["preventive"]==1,140)
            elapsed=round(time.monotonic()-t,2)
            assert v["reserved"]==v["waiting"]==v["copying"]==0 and v["covered"]==1
            assert run(c,"systemctl show -p ActiveState --value altnet-keeper")=="active"
            assert original==digest(3)==digest(2) and len(original)==64
            assert total*98312<=status(2)["sent"]-before<total*98312+1024
            assert total*98312<=v["received"]-baseline<total*98312+1024
            event("copiedBeforeLoss",dict(secondsFromReturn=elapsed,blocks=total,lane=1,sha256Matched=True,
                  received=v["received"]-baseline,originalOnline=True))
            action(2,"stop")
            action(3,"restart")
            assert status(3)["preventive"]==1 and original==digest(3)
            event("originalNowOffline",True)
            if rotated:
                # После раннего переноса оставляем ещё и без третьей
                # исходной роли. Доступны ровно одна исходная часть и резерв.
                run(c,"sudo -n systemctl stop "+unit)
                assert not run(c,"ss -H -ltn 'sport = :17908'")
                assert run(c,"systemctl show -p ActiveState --value altnet-keeper")=="inactive"
                event("twoOriginalsOffline",[1,2])
        else:
            action(2,"stop")
            action(3,"restart")
            wait_for(lambda r:r["suspect"]==1,90)
            spare()
            action(2,"start")
            wait_for(lambda r:r["suspect"]==0,75)
            spare()
            event("shortOutageNoTransfer",True)
            t=time.monotonic()
            action(2,"stop")
            wait_for(lambda r:r["suspect"]==1,100)
            event("longOutageDetected",round(time.monotonic()-t,2))
            spare()
            v=wait_for(lambda r:r["ready"]==1 and r["covered"]==1,180)
            duration=round(time.monotonic()-t,2)
            assert duration>=60 and v["reserved"]==v["waiting"]==0
            assert original==digest(3) and len(original)==64
            assert run(c,"systemctl show -p ActiveState --value altnet-keeper")=="inactive"
            event("autonomousReplacement",dict(seconds=duration,blocks=total,lane=1,sources=[0,2],
                  sha256Matched=True,received=v["received"]-baseline,oldKeeperOffline=True))
        reopen()
        event("recipientReopened",request(2,cmd="recovered"))
        assert request(2,cmd="finish") and apps[2].output.channel.recv_exit_status()==0
        assert run(c,"systemctl show -p ActiveState --value altnet-keeper")=="inactive"
        action(2,"start")
        action(3,"restart")
        v=status(3)
        assert v["covered"]==v["ready"]==v["items"]==1 and original==digest(3)==digest(2)
        event("restartAndReturn",True)
    finally:
        try:action(2,"start")
        finally:run(c,"sudo -n systemctl stop "+unit+" || ! systemctl is-active --quiet "+unit)


def step(size,name,lost,reserve,keeper=False,rotated=False,autonomous=False,three=False,rebalance=False,forecast=False,diverse=False,wan=None):
    st=time.monotonic()
    ids=[secrets.token_hex(32) for i in range(6)]
    people=[identity() for _ in range(2)]
    ids.extend(p['endpoint']['device'] for p in people)
    if reserve:ids.extend(secrets.token_hex(32) for i in range(2))
    pairs=[{} for _ in ids]
    for i in range(len(ids)):
        for j in range(i):
            pairs[i][j]=pairs[j][i]=secrets.token_hex(32)
    sha=json.loads((out/'manifest.json').read_text())['package']
    hosts=[2,2,1,1,3,3,1,2]+([1,2] if reserve else [])
    if wan:hosts=[3,3,4,4,5,5,1,2]
    apps={}
    report=dict(bytes=size,ubuntuSHA256=sha,hosts=hosts,physicalNodes=[2,3,1] if rotated else [1,2,3],synthetic=True,transport='Sync.fetch_copy / FastCopies.send, TLS 1.3, Yggdrasil',events=[])
    def event(kind,data):
        row=dict(event=kind,seconds=round(time.monotonic()-st,2),data=data)
        report['events'].append(row)
        (out/(name+'.json')).write_text(json.dumps(report,indent=2))
        print(row,flush=True)
    def request(n,/,**cmd):
        a=apps[n]
        a.input.write(json.dumps(cmd)+'\n')
        a.input.flush()
        while True:
            line=a.output.readline()
            if not line:raise ValueError((n,"worker closed"))
            row=json.loads(line)
            if 'progress' in row:
                print(n,round(time.monotonic()-st,1),row,flush=True)
                continue
            if 'error' in row:raise ValueError((n,row))
            return row["result"]
    def worker(a):
        at=a.path
        a.input,a.output,a.error=a.c.exec_command("cd "+at+" && TMPDIR="+at+" HOME="+at+" timeout 1800 python3 -IBu worker.py",timeout=600)
    def reopen():
        a=apps[2]
        worker(a)
        assert set(request(2,**a.reader,reopen=True)["ports"])=={"7"}
        assert request(2,cmd="link",pairs={7:pairs[7]},routes=routes)
    def start(n):
        c=ssh(n);c.get_transport().set_keepalive(10)
        at=run(c,'umask 077; mktemp -d /dev/shm/altnet-six.XXXXXXXX')
        assert re.fullmatch(r"/dev/shm/altnet-six\.[a-zA-Z0-9]{8}",at)
        a=apps[n]=SimpleNamespace(c=c,path=at)
        address=run(c,"ip -6 -o addr show tun0 scope global|awk '{print $4}'|cut -d/ -f1")
        ram=int(run(c,"df -B1 --output=avail /dev/shm|tail -1"))
        assert ram>(size*(7 if reserve else 6)//4 if n!=3 else size//2)+450*1024**2
        with c.open_sftp() as sf:
            sf.put(str(repo/"tests/attachment-six-lab.py"),at+"/worker.py")
            if keeper:sf.put(str(repo/"tests/keeper-live.py"),at+"/offline.py")
            sf.put(str(out/"codec.cjs"),at+"/codec.cjs")
            if n!=3 or wan:
                tar=out/'node-v24.13.0-linux-x64.tar.xz'
                sf.put(str(tar),at+"/node.tar.xz")
                h=hashlib.sha256(tar.read_bytes()).hexdigest()
                assert run(c,f'cd {at} && test "$(sha256sum node.tar.xz|cut -d" " -f1)" = {h} && tar -xJf node.tar.xz --strip-components=2 node-v24.13.0-linux-x64/bin/node && ./node --version',timeout=120)=='v24.13.0'
        worker(a)
        info=dict(n=n,address=address,size=size,sha=sha,ids=ids,keeper=keeper,autonomous=autonomous,three=three or diverse or bool(wan),rebalance=rebalance,wan=bool(wan))
        if n!=3:info['crypto']=dict(secret=people[n-1]['secret'],me=people[n-1]['endpoint'],peer=people[2-n]['endpoint'])
        if rebalance and n==2:
            info["mailKey"]=secrets.token_hex(32)
            a.reader=info
        a.reply=request(n,**info)
        a.address=address
    try:
        with concurrent.futures.ThreadPoolExecutor(3) as pool:list(pool.map(start,(1,2,3)))
        if wan:
            wan(apps,request,event,ids,pairs,hosts,size)
            report["accepted"]=True
            return
        routes=[[apps[n].address,apps[n].reply['pin'],apps[n].reply['ports'][str(i)]] for i,n in enumerate(hosts)]
        for n in (1,2,3):
            assert request(n,cmd="link",pairs={k:pairs[k] for k,h in enumerate(hosts) if h==n},routes=routes)
        event("ready",True)
        if diverse:
            for n in (1,2,3):assert request(n,cmd="permit")
            choice=request(1,cmd="place")
            picks=choice["selected"]
            assert sorted(hosts[k] for k in picks)==[1,2,3] and all(0<=k<6 for k in picks)
            event("placement",choice)
            for n in (1,2,3):assert request(n,cmd="members",picks=picks)
            event("encrypted",request(1,cmd="send")["blocks"])
            for k in picks:event("part",request(hosts[k],cmd="deposit",k=k))
            assert request(1,cmd="finish") and apps[1].output.channel.recv_exit_status()==0
            event("lostGroup",dict(senderOffline=True,keepers=lost))
            event("received",request(2,cmd="pair",offline=lost))
            for n in (2,3):assert request(n,cmd="finish")
            report["accepted"]=True
            return
        if autonomous:
            # До генерации файла завершаем процесс обоих хранителей третьей ВМ.
            ctl="sudo -n -u altnet-keeper python3 -IB /usr/local/lib/altnet-keeper/keeper_service.py "
            def status(n):
                return json.loads(run(apps[n].c,ctl+"status"))
            for k in (1,2,5):
                n=hosts[k]
                app=apps[n]
                assert status(n)["items"]==0
                cfg=app.path+"/link"
                grant=json.loads(run(app.c,"umask 077; set -C; "+ctl+"export >"+cfg+" && cat "+cfg))
                with app.c.open_sftp() as sf:sf.remove(cfg)
                event("authorized",request(n,cmd="enroll",k=k,grant=grant))
            for k,others in [(5,[1,2]),(6,[1,5]),(7,[2,5])]:
                assert request(hosts[k],cmd="learn",k=k,other=others)
            assert request(3,cmd="enroll",k=5)["ready"]==0
            assert request(3,cmd="finish") and apps[3].output.channel.recv_exit_status()==0
            assert status(3)["items"]==0
            event("custodianExitedBeforeFile",True)
            event("capacity",request(1,cmd="intake",verify=False))
            item=request(1,cmd="send")
            event("encrypted",item["blocks"])
            for k in ((2,0) if rebalance else (2,) if three else (0,2,3)):event("clientCopy",request(hosts[k],cmd="deposit",k=k))
            assert request(1,cmd="enroll",k=2)["ready"]==1
            event("receivedWhileClosed",request(1,cmd="intake",verify=True))
            if rebalance:
                rebalance_test(apps,request,event,status,item,reopen,forecast,rotated)
                report["accepted"]=True
                return
            assert [status(n)["ready"] for n in (1,2,3)]==[1,1,1]
            assert request(1,cmd="stop",roles=[2,6])
            assert request(2,cmd="stop",roles=[1])
            event("senderOffline",True)
            if three:
                for n in (1,2):
                    assert request(n,cmd="finish") and apps[n].output.channel.recv_exit_status()==0
                event("allClientsExited",True)
            # Удаляем данные только синтетического поручения с проверенным
            # идентификатором в изолированной службе. Не затрагиваем другие записи.
            c=apps[3].c
            assert re.fullmatch("[0-9a-f]{64}",item["id"])
            pid=run(c,"systemctl show -p MainPID --value altnet-keeper")
            if not rotated:run(c,"sudo -n systemctl stop altnet-keeper")
            try:
                script="""import json,sqlite3
db=sqlite3.connect("/var/lib/altnet-keeper/vault.sqlite")
i=%r
[(token,meta,pos,ready)]=db.execute("SELECT id,meta,pos,ready FROM objects").fetchall()
assert token==i and ready==1 and json.loads(meta)["lane"]==%d and pos==%d
with db:
 count=db.execute("DELETE FROM blocks WHERE id=? AND (? OR pos BETWEEN 8 AND 10 OR pos=40)",(i,%d)).rowcount
 assert count==%d
print(count)
"""%(item["id"],2 if three else 5,item["blocks"],int(three),item["blocks"] if three else 4)
                missing=item["blocks"] if three else 4
                assert run(c,"sudo -n -u altnet-keeper python3 -IB -c "+shlex.quote(script))==str(missing)
                event("missingBlocks",missing)
            finally:
                if not rotated:run(c,"sudo -n systemctl start altnet-keeper")
            until=time.monotonic()+145
            while time.monotonic()<until:
                if run(c,"sudo -n -u altnet-keeper python3 -IB -c "+shlex.quote(
                    "import sqlite3;print(sqlite3.connect('file:/var/lib/altnet-keeper/vault.sqlite?mode=ro',uri=True).execute('SELECT count(*) FROM blocks').fetchone()[0])"))==str(item["blocks"]) and status(3)["ready"]==1:break
                time.sleep(2)
            else:raise TimeoutError("Не восстановлены блоки")
            if rotated:
                assert int(pid)>1 and run(c,"systemctl show -p MainPID --value altnet-keeper")==pid
                event("sameServiceProcess",True)
            if three:
                event("autonomousRepair",dict(lane=2,sources=[0,1],restored=missing,verified=True))
            else:
                event("autonomousRepair",dict(lane=5,sources=[0,1,2,3],restored=missing,verified=True))
                event("received",request(2,cmd="receive",offline=[1,4]))
                for n in (1,2):assert request(n,cmd="finish")
            report["accepted"]=True
            return
        event("encrypted",request(1,cmd="send")['blocks'])
        for k in [0,1,2,3,4,5]:event("keeper",request(hosts[k],cmd="deposit",k=k))
        if reserve:
            for k in (8,9):event("standby",request(hosts[k],cmd="standby",k=k))
        event("confirmed",request(1,cmd="proofs"))
        event("senderOffline",request(1,cmd="stop",roles=[6]))
        event("repair",request(1,cmd="repair",k=3))
        for host in sorted({hosts[k] for k in lost}):
            assert request(host,cmd="stop",roles=[k for k in lost if hosts[k]==host])
        event("keepersOffline",lost)
        if keeper:
            # Привязка только на стенде с отдельными пустыми службами.
            # Секреты остаются в приватном tmpfs и памяти контроллера.
            for k,host in [(2,3),(3,1)]:
                app=apps[host]
                ctl="sudo -n -u altnet-keeper python3 -IB /usr/local/lib/altnet-keeper/keeper_service.py "
                assert json.loads(run(app.c,ctl+"status"))["items"]==0
                cfg=app.path+"/link"
                grant=json.loads(run(app.c,"umask 077; set -C; "+ctl+"export >"+cfg+" && cat "+cfg))
                with app.c.open_sftp() as sf:sf.remove(cfg)
                event("standalone",request(1,cmd="publish",k=k,grant=grant))
            event("pinnedRoutes",request(2,cmd="announce"))
            assert request(1,cmd="finish")
            assert apps[1].output.channel.recv_exit_status()==0
            event("publisherExited",True)
            for n in (1,3):
                assert run(apps[n].c,"sudo -n systemctl restart altnet-keeper && sleep 2 && systemctl is-active altnet-keeper")=="active"
            event("servicesRestarted",True)
            event("badPinAndKeyDenied",request(2,cmd="denied"))
        if reserve:
            def check_pair():
                with concurrent.futures.ThreadPoolExecutor(2) as pool:
                    return list(pool.map(lambda k:request(hosts[k],cmd="heal",k=k),(8,9)))
            first=check_pair()
            assert all(p["waiting"] for p in first)
            event("firstProbe",first)
            time.sleep(61)
            picks=check_pair()
            assert sorted(p["chosen"] for p in picks)==sorted(lost)
            event("secondProbe",picks)
            for k in (8,9):
                result=request(hosts[k],cmd="finishRepair",k=k)
                if k==8:
                    assert result==dict(interrupted=True,savedBlocks=8)
                    event("interrupted",result)
                    result=request(hosts[k],cmd="restartRepair",k=k)
                assert result["verified"] and result["lane"]==picks[k-8]["chosen"]
                event("replacement",result)
            more=[j for j in range(6) if j not in lost][:2]
            for host in sorted({hosts[k] for k in more}):
                assert request(host,cmd="stop",roles=[k for k in more if hosts[k]==host])
            lost=lost+more
            event("forceRepairedParts",lost)
        event("received",request(2,cmd="receive",offline=lost))
        for n in apps:
            if not (keeper and n==1):assert request(n,cmd="finish")
        report['accepted']=True
    finally:
        failures=[]
        for n,a in apps.items():
            try:
                if hasattr(a,"input"):
                    a.input.close()
                    a.output.channel.shutdown_write()
                    a.output.channel.settimeout(8)
                    a.output.read()
                py(a.c,"from pathlib import Path\nimport shutil,os\np=Path("+repr(a.path)+")\nassert p.resolve(strict=True)==p and p.parent==Path('/dev/shm') and p.name.startswith('altnet-six.') and p.stat().st_uid==os.getuid()\nshutil.rmtree(p)\nassert not p.exists()")
            except Exception as error:
                failures.append((n,type(error).__name__))
            finally:a.c.close()
        if failures:raise RuntimeError(failures)
        event("cleaned",len(apps))

def prepare(directory,rotated=False):
    global out,client,configs
    out=directory
    tar=out/'node-v24.13.0-linux-x64.tar.xz'
    assert hashlib.sha256(tar.read_bytes()).hexdigest()=="e798599612f4bb71333a3397ab0d095fd62214e115aea45aa858a145fc72d67e"
    logging.getLogger("paramiko").setLevel(logging.CRITICAL)
    qa=runpy.run_path(str(repo/'tests/verify-gecko-tor-signed-reputation-3vm.py'))
    helper=runpy.run_path(str(qa['WORK']/'air-reserve-history/install_release.py'))
    assert qa['sha'](helper["MESH"])==helper["MESH_SHA"]
    client=runpy.run_path(str(helper['MESH']))['PinnedSSH']
    configs=json.loads(helper['CONNECTIONS'].read_text(encoding="utf-8-sig"))
    if rotated:configs={f"node{i}":configs[f"node{i%3+1}"] for i in (1,2,3)}
    code=subprocess.check_output(["node","-e","""
    require('esbuild').build({entryPoints:['../../tests/attachment-six-codec.mjs'],
        bundle:true,format:'cjs',platform:'node',write:false,plugins:[{name:'lab',setup(build){
          build.onResolve({filter:/(accountService|nativeWorkspaceRecords)$/},()=>({path:'bridge',namespace:'lab'}));
          build.onLoad({filter:/.*/,namespace:'lab'},()=>({contents:
            'export const workspaceRecords=()=>globalThis.labRecords;export const accountService={keeperGroups:(...a)=>globalThis.labAccount.keeperGroups(...a),fileContact:(...a)=>globalThis.labAccount.fileContact(...a),getSnapshot:()=>globalThis.labAccount.getSnapshot()};'}));
        }}]}).then(bundle=>process.stdout.write(bundle.outputFiles[0].contents));
    """],cwd=repo/'ui/altnet-ui')
    (out/"codec.cjs").write_bytes(code)

if __name__=="__main__":
    if not __debug__:raise SystemExit("Требуются проверки assert")
    forecast=sys.argv[-1:] in (["--forecast"],["--forecast-rotate"])
    rebalance=forecast or sys.argv[-1:]==["--rebalance"]
    three=rebalance or sys.argv[-1:]==["--all-closed"]
    autonomous=three or sys.argv[-1:] in (["--autonomous"],["--autonomous-rotate"])
    diverse=sys.argv[-1:] in (["--diverse"],["--diverse-rotate"])
    rotated=sys.argv[-1:] in (["--diverse-rotate"],["--keeper-rotate"],["--autonomous-rotate"],["--forecast-rotate"])
    reserve=sys.argv[-1:]==["--reserve"]
    keeper=autonomous or (rotated and not diverse) or sys.argv[-1:]==["--keeper"]
    if reserve or keeper or diverse:sys.argv.pop()
    if len(sys.argv)!=5:raise SystemExit("Укажите каталог сборки, число байт и два различных номера от 0 до 5")
    out=Path(sys.argv[1]).resolve(strict=True)
    size=int(sys.argv[2])
    lost=list(map(int,sys.argv[3:]))
    assert len(set(lost))==2 and all(k in range(6) for k in lost)
    assert 8*1024**2<=size<=(30*1024**2 if reserve or keeper or diverse else 3*1024**3)
    if diverse:assert lost==[2,3]
    if keeper:assert lost==([1,4] if autonomous else [0,1]) and (out/"isolated-keeper-lab").is_file()
    name="six-"+str(size)+"-"+"".join(map(str,lost))+("-diverse" if diverse else "-reserve" if reserve else "-forecast" if forecast else "-rebalance" if rebalance else "-closed" if three else "-autonomous" if autonomous else "-keeper" if keeper else "")
    assert not (out/(name+".json")).exists()
    prepare(out,rotated)
    step(size,name,lost,reserve,keeper,rotated,autonomous,three,rebalance,forecast,diverse)
