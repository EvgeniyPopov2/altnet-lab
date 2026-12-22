"""Перенос синтетических имён в изолированных профилях. Для выделенных ВМ AltNet."""
from pathlib import Path
import concurrent.futures
import hashlib
import io
import json
import runpy
import subprocess
import sys
import tempfile
import time

repo = Path(__file__).resolve().parents[1]
test = runpy.run_path(str(repo/"tests/verify-network-names.py"))
run, step = test["run"], test["step"]

# Закрытые данные теста живут только в памяти и передаются через закреплённый SSH.
# В реестр поступают подписанные открытые сообщения одного профиля.
device = test["intro"] + r"""
import secrets,subprocess
from network_names import *
base=parse(Path("network.json").read_bytes())
net=Network(base)
for line in sys.stdin:
 q=json.loads(line)
 mode,name,profile=q["op"],q["name"],q["profile"]
 if mode=="identity":
  payload=dict(net=net.root,name=name,profile=profile,kit=q.get("kit"),previous=q.get("previous"))
  proc=subprocess.run(["./node","codec.cjs"],input=text(payload).encode(),
                      stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=60)
  assert proc.returncode==0
  result=json.loads(proc.stdout)
 elif mode=="name":
  r=asyncio.run(query(net,Transport(net,profile),name,q.get("ticket")))
  result=[net.ballot(t)["owner"] for t in r["votes"]]
 else:
  assert mode=="verify"
  req=q.get("proof") or dict(owner=q["owner"],nonce=secrets.token_hex(32),chain=[],authorization=None)
  r=asyncio.run(control_lookup(net,Transport(net,profile),name,req))
  fresh={}
  for token in r["controls"]:
   k=opened(token,CONTROL,"witness",net.keys)["witness"]
   fresh[k]=control_vote(net,k,name_hash(name),req,token)
  assert not fresh or len(fresh)==5 and len(set(fresh.values()))==1
  result=next(iter(fresh.values()))[0] if fresh else None
 print(text(result),flush=True)
"""


def prepare_clients(out,connections,homes,entry='mail-recovery-codec.mjs'):
    tar=out/"node-v24.13.0-linux-x64.tar.xz"
    # prepare() уже сверил этот же файл со штатным хешем Node.
    digest=hashlib.sha256(tar.read_bytes()).hexdigest()
    code=subprocess.check_output(["node","-e","""
      const plugins=process.argv[1]==='../../tests/linked-devices-codec.mjs'?[{name:'fixture-records',setup(build){
        build.onResolve({filter:/nativeWorkspaceRecords$/},()=>({path:'bridge',namespace:'lab'}));
        build.onLoad({filter:/.*/,namespace:'lab'},()=>({contents:'export const workspaceRecords=()=>globalThis.window?.altNetRecords;'}));
      }}]:[];
      require('esbuild').build({entryPoints:[process.argv[1]],
          bundle:true,format:'cjs',platform:'node',write:false,plugins})
          .then(b=>process.stdout.write(b.outputFiles[0].contents));
    ""","../../tests/"+entry],cwd=repo/"ui/altnet-ui")
    def prepare(pair):
        c,home=pair
        with c.open_sftp() as files:
            files.put(str(tar),home+"/node.tar.xz")
            files.putfo(io.BytesIO(code),home+"/codec.cjs",file_size=len(code))
        assert run(c,f'cd {home} && test "$(sha256sum node.tar.xz|cut -d" " -f1)" = {digest} && '
                   'tar -xJf node.tar.xz --strip-components=2 node-v24.13.0-linux-x64/bin/node && '
                   './node --version',timeout=120)=="v24.13.0"
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        list(pool.map(prepare,zip(connections,homes)))


def scenario(out, stack, connections, homes, services, result, config):
    prepare_clients(out,connections,homes)
    users=[test["Agent"](stack,c,h,device) for c,h in zip(connections,homes)]
    tasks=[("fast","arctic",1)]
    if not fast_ui:
        tasks.append(("anon","borealis",0))
    for profile,name,target in tasks:
        def call(i,op,**args):
            return users[i].call(op,name=name,profile=profile,**args)
        def wait(i,op,expected,**args):
            for _ in range(3 if profile=="anon" else 5):
                if call(i,op,**args)==expected:
                    return
                step(f"{profile} {op} waiting for quorum")
                time.sleep(3)
            raise AssertionError((profile,op,i+1))
        first=call(0,"identity")
        owner=first["owner"]
        wait(0,"name",[owner]*5,ticket=first["ticket"])
        step(profile+" name confirmed")
        if profile=="fast":
            wait(target,"verify","",owner=owner)
        def restore(i,old):
            new=call(i,"identity",kit=old["kit"],previous=old["card"])
            assert new["owner"]==owner and new["writer"]!=old["writer"]
            return new
        # Каждый запуск кодека открывает чистую установку. Для Tor клиентская
        # авторизация временных onion выдана только первой ВМ.
        current=restore(target,first)
        wait(target,"verify",current["writer"],owner=owner,proof=current["proof"])
        step(profile+" replacement has five signatures")
        wait(0,"verify",current["writer"],owner=owner)
        assert current["writer"]!=first["writer"]
        wait(target,"name",[owner]*5)
        step(profile+" same owner and replacement key confirmed")
        result[profile]=dict(ownerPreserved=True,oldDevicesRevoked=True,reopened=True,
                             wrongCodeRejected=True,freshVotes=5)
        if profile=="fast":
            # Второй перенос на третью ВМ с последним комплектом, затем повтор старых запросов.
            other=restore(2,first)
            assert call(2,"verify",owner=owner,proof=other["proof"]) is None
            wait(2,"verify",current["writer"],owner=owner)
            latest=restore(2,current)
            wait(2,"verify",latest["writer"],owner=owner,proof=latest["proof"])
            assert call(1,"verify",owner=owner,proof=current["proof"]) is None
            for i in range(3):
                wait(i,"name",[owner]*5)
                wait(i,"verify",latest["writer"],owner=owner)
            result[profile].update(staleBackupRejected=True,previousGrantRejected=True,
                                   transfers=2,devicesSeeingLatest=3)
            step("stale kit and replay rejected on distinct machines")
            test["native"](out,connections[1],config,None,result,restore_kit=latest["kit"])
            writer=call(2,"verify",owner=owner)
            assert writer and writer not in (first["writer"],current["writer"],latest["writer"])
            assert call(2,"verify",owner=owner,proof=latest["proof"]) is None
            for i in range(3):
                wait(i,"verify",writer,owner=owner)
            result[profile].update(transfers=3,nativeKeySeenByPeer=True)
            step("native transfer and restart confirmed by peer")
            # Сведения о завершённом маршруте сохраняются и при сбое следующего.
            if not fast_ui:
                (out.parent/"network-fast-completed.json").write_text(json.dumps(result,indent=2))
        else:
            assert first["owner"]!=fast_owner
            result[profile].update(isolated=True,localFreshInstall=True)
        if profile=="fast":
            fast_owner=owner
    for _ in range(20):
        if all(all(v==len(tasks) for v in a.call("status")) for a in services):
            break
        time.sleep(2)
    else:
        raise AssertionError("replication incomplete")
    return result


if __name__=="__main__":
    fast_ui=sys.argv[2:]==["--fast-ui"]
    if not __debug__ or not fast_ui and len(sys.argv)!=2:
        raise SystemExit("Нужен каталог сборки стенда")
    dest=Path(sys.argv[1]).resolve(strict=True)
    sha=json.loads((dest/"manifest.json").read_text())["package"]
    with tempfile.TemporaryDirectory(dir=dest) as folder:
        path=Path(folder)
        node="node-v24.13.0-linux-x64.tar.xz"
        (path/node).hardlink_to(dest/node)
        test["lab"]["prepare"](path)
        report=test["trial"](path,sha,False,True,recovery=scenario)
    (dest/("network-fast-ui.json" if fast_ui else "network-recovery.json")).write_text(json.dumps(report,indent=2))
    print("ok")
