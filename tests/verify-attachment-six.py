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
def step(size,name,lost,reserve,keeper=False,rotated=False):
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
            if n!=3:
                tar=out/'node-v24.13.0-linux-x64.tar.xz'
                sf.put(str(tar),at+"/node.tar.xz")
                h=hashlib.sha256(tar.read_bytes()).hexdigest()
                assert run(c,f'cd {at} && test "$(sha256sum node.tar.xz|cut -d" " -f1)" = {h} && tar -xJf node.tar.xz --strip-components=2 node-v24.13.0-linux-x64/bin/node && ./node --version',timeout=120)=='v24.13.0'
        a.input,a.output,a.error=c.exec_command("cd "+at+" && TMPDIR="+at+" HOME="+at+" timeout 1800 python3 -IBu worker.py",timeout=600)
        info=dict(n=n,address=address,size=size,sha=sha,ids=ids,keeper=keeper)
        if n!=3:info['crypto']=dict(secret=people[n-1]['secret'],me=people[n-1]['endpoint'],peer=people[2-n]['endpoint'])
        a.reply=request(n,**info)
        a.address=address
    try:
        with concurrent.futures.ThreadPoolExecutor(3) as pool:list(pool.map(start,(1,2,3)))
        routes=[[apps[n].address,apps[n].reply['pin'],apps[n].reply['ports'][str(i)]] for i,n in enumerate(hosts)]
        for n in (1,2,3):
            assert request(n,cmd="link",pairs={k:pairs[k] for k,h in enumerate(hosts) if h==n},routes=routes)
        event("ready",True)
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

if __name__=="__main__":
    if not __debug__:raise SystemExit("Требуются проверки assert")
    rotated=sys.argv[-1:]==["--keeper-rotate"]
    reserve=sys.argv[-1:]==["--reserve"]
    keeper=rotated or sys.argv[-1:]==["--keeper"]
    if reserve or keeper:sys.argv.pop()
    if len(sys.argv)!=5:raise SystemExit("Укажите каталог сборки, число байт и два различных номера от 0 до 5")
    out=Path(sys.argv[1]).resolve(strict=True)
    size=int(sys.argv[2])
    lost=list(map(int,sys.argv[3:]))
    assert len(set(lost))==2 and all(k in range(6) for k in lost)
    assert 8*1024**2<=size<=(30*1024**2 if reserve or keeper else 3*1024**3)
    if keeper:assert lost==[0,1] and (out/"isolated-keeper-lab").is_file()
    name="six-"+str(size)+"-"+"".join(map(str,lost))+("-reserve" if reserve else "-keeper" if keeper else "")
    assert not (out/(name+".json")).exists()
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
            'export const workspaceRecords=()=>globalThis.labRecords;export const accountService={fileContact:(...a)=>globalThis.labAccount.fileContact(...a),getSnapshot:()=>globalThis.labAccount.getSnapshot()};'}));
        }}]}).then(bundle=>process.stdout.write(bundle.outputFiles[0].contents));
    """],cwd=repo/'ui/altnet-ui')
    (out/"codec.cjs").write_bytes(code)
    step(size,name,lost,reserve,keeper,rotated)
