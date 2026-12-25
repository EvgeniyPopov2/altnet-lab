"""Проверка почтового конверта на трёх изолированных ВМ уже настроенного стенда AltNet."""
from contextlib import ExitStack, closing
from pathlib import Path
import concurrent.futures
import json
import secrets
import re
import runpy
import shlex
import sys
import time
import subprocess
import tempfile

repo=Path(__file__).resolve().parents[1]
lab=runpy.run_path(str(repo/'tests/verify-attachment-six.py'))
ssh,run=lab["ssh"],lab["run"]

def bundle():
 code=subprocess.check_output(["node","-e","""
 require('esbuild').build({entryPoints:['../../tests/profile-mail-peer.mjs'],bundle:true,format:'cjs',platform:'node',write:false,plugins:[{name:'lab',setup(build){
  build.onResolve({filter:/nativeWorkspaceRecords$/},()=>({path:'bridge',namespace:'lab'}));
  build.onLoad({filter:/.*/,namespace:'lab'},()=>({contents:'export const workspaceRecords=()=>globalThis.labRecords;'}));
 }}]}).then(bundle=>process.stdout.write(bundle.outputFiles[0].contents));
 """],cwd=repo/'ui/altnet-ui')
 return code

def cleanup(c,home):
 # Удаляем только созданный для этого процесса временный каталог.
 lab["py"](c,"""from pathlib import Path
import os,shutil
p=Path("""+repr(home)+""")
assert p.resolve(strict=True)==p and p.parent==Path('/dev/shm') and p.name.startswith('altnet-six.')
assert p.stat().st_uid==os.getuid() and not p.stat().st_mode&0o077
shutil.rmtree(p)""")

def stage(c,home,code,tar):
 with c.open_sftp() as sf:
  for src,dst in [(tar,'node.tar.xz'),(repo/'tests/attachment-six-lab.py','worker.py'),(repo/'tests/profile-mail-lab.py','mail.py')]:
   sf.put(str(src),home+'/'+dst)
  with sf.open(home+'/mail.cjs','wb') as f:f.write(code)
 assert run(c,f'cd {home} && tar -xJf node.tar.xz --strip-components=2 node-v24.13.0-linux-x64/bin/node && ./node --version',120)=='v24.13.0'
 with c.open_sftp() as sf:sf.remove(home+'/node.tar.xz')

def trial(profile,out,sha,tar,code,discover=False,chain=False,delivery=False,registry=False,dialogs=False,media=False,feed=False,series=False,attachments=False):
 if series:feed=True
 if media or feed:dialogs=True
 if dialogs:discover=True
 # Для цепочки без общего контакта нужны четыре независимых хранилища и четыре ключа.
 # У реестра два проверяющих на node2. Все проверяемые сетевые связи идут между разными ВМ.
 chain=chain or delivery or registry
 fast=profile=='fast'
 # У node3 всего 2 ГиБ. Не запускаем рядом с получателем вторую пару процессов Tor.
 nodes=(1,2,2,3,1) if registry else (1,2,1,3,3 if fast else 2) if delivery else (1,2,1,3) if chain else (1,2,3)
 members=range(len(nodes))
 with ExitStack() as stack:
  x=[]
  tasks=[]
  pool=stack.enter_context(concurrent.futures.ThreadPoolExecutor(3))
  for n in nodes:
   c=stack.enter_context(closing(ssh(n)))
   home=run(c,"mktemp -d /dev/shm/altnet-six.XXXXXXXX")
   assert re.fullmatch('/dev/shm/altnet-six[.][a-zA-Z0-9]{8}',home)
   stack.callback(cleanup,c,home)
   tasks.append(pool.submit(stage,c,home,code,tar))
   x.append((c,home))
  for t in tasks:t.result()
  if series:
   check_hosts=runpy.run_path(str(repo/"tests/story-lab-hosts.py"))["check_story_hosts"]
   check_hosts(run,nodes,[c for c,_ in x],sha)
  for n,(c,home) in enumerate(x,1):
   host=run(c,"ip -6 -o addr show tun0 scope global|awk '{print $4}'|cut -d/ -f1") if fast else None
   cmd=f"cd {home} && HOME={home} TMPDIR={home} timeout 900 python3 -IBu mail.py"
   i,o,e=c.exec_command(cmd,timeout=920)
   stack.callback(i.channel.shutdown_write)
   x[n-1]=(i,o,e)
   i.write((json.dumps(dict(n=n-1,profile=profile,sha=sha,address=host,discover=discover,chain=chain,delivery=delivery,registry=registry,dialogs=dialogs,media=media or series,series=series))+'\n').encode());i.flush()
  def send(j,**msg):
   i=x[j][0]
   i.write((json.dumps(msg)+'\n').encode());i.flush()
  def recv(j):
   o=x[j][1]
   line=o.readline()
   if not line:raise ValueError('worker stopped',j,o.channel.recv_exit_status())
   r=json.loads(line)
   if 'error' in r:raise RuntimeError(j,r)
   return r
  info=[recv(i) for i in members]
  print(profile,'cards ready',flush=True)
  people=[r['person'] for r in info]
  pairs=[{} for _ in members]
  edges=[(0,1),(0,2),(0,3),(3,4),(1,4),(2,4)] if registry else [(0,1),(1,2),(2,3),(0,4),(4,2)] if delivery else zip(members,members[1:])
  for i,j in edges:
   pairs[i][j]=pairs[j][i]=secrets.token_hex(32)
  def config(j):
   def neighbors(rows):
    return [None if (chain or discover) and i!=j and i not in pairs[j] else item for i,item in enumerate(rows)]
   send(j,people=people if registry else neighbors(people),pairs=pairs[j],routes=neighbors([r.get('route') for r in info]),
        certs=neighbors([r.get('cert') for r in info]),public=neighbors([r.get('public') for r in info]))
  online=members if discover or chain else (0,1)
  for j in online:config(j)
  hosts=[recv(i)['hosts'] if i in online else {} for i in members]
  if not fast:
   assert [len(h) for h in hosts]==([3,2,2,2,3] if registry else [2,2,3,1,2] if delivery else [1,2,2,1] if chain else [1,2,int(discover)])
   print('onions ready',flush=True)
   time.sleep(35)
  for j in online:
   send(j,hosts=[{str(j):h[str(j)]} if str(j) in h else {} for h in hosts])
   assert recv(j)==dict(ready=True)
  if dialogs or attachments:
   runpy.run_path(str(repo/'tests/platform_gate.py'))['ready']('dialogs' if dialogs else 'mail')
  result={}
  def go(j,action,**kw):
   send(j,action=action,**kw)
   r=recv(j)
   if action=='stop':assert r['stopped'] and x[j][1].channel.recv_exit_status()==0
   elif registry or dialogs:result[str(len(result))]=dict(action=action,participant=j,**r)
   else:result[(action+str(j)) if chain else action]=r
   print(profile,j+1,action,r,flush=True)
  if feed:
   for j in (0,2):go(1,"feedPublish",index=j)
   for j in (0,2):go(j,"feedAnswer",index=1)
   for j in (0,2):go(1,"feedCollect",index=j)
   go(1,"feedRemove",index=0)
   for j in (0,2):go(j,"feedConfirm",index=1)
   go(1,"stop")
   if series:go(2,"feedOffline",index=1)
   for j in (0,2):go(j,"stop")
   for step in (2,3,4,5,7,8):assert "pull" in result[str(step)]["calls"]
   if series:
    assert {"local-music-source","local-music-cut"}.issubset(result["0"]["calls"])
    assert not any(key.startswith("local-") for key in result["3"]["calls"])
    assert result["9"]["action"]=="feedOffline" and all(c.startswith("local-") for c in result["9"]["calls"])
    for step in (2,9):
     row=result[str(step)]
     audio=row["result"]["audio"]
     assert abs(audio["samplesAt24kHz"]-72000)<100
     assert len(audio["hz"])==5 and all(abs(v-660)<10 for v in audio["hz"])
     assert row["result"]["series"] and "local-png" in row["calls"] and "local-voice" in row["calls"]
     assert ("local-circle" in row["calls"])==fast
    assert result["6"]["result"]["archive"]
   with (out/(("series-" if series else "feed-")+profile+".json")).open("x") as f:
    report=dict(profile=profile,transportBuild=sha,trial=result)
    if series:report.update(vmByParticipant=nodes,authorStoppedBeforeReader=True)
    json.dump(report,f,indent=2)
   return
  if media:
   for a,b in [(0,1),(1,2)]:
    go(a,"sendMedia",index=b)
    go(b,"playMedia",index=a)
    delivery_report=result[str(len(result)-1)]
    flags=delivery_report["result"]
    assert flags["speech"] and flags["videoStory" if fast and a==0 else "photoStory"]
    assert flags["animatedPack" if a==0 else "staticPack"] and delivery_report["calls"].count("pull")>=(7 if fast else 6)
    assert flags["sentResponse"]
    go(a,"checkStory",index=b)
    assert result[str(len(result)-1)]["result"]=={"feedback":True,"rotated":True}
    go(b,"checkPrivate",index=a)
    assert result[str(len(result)-1)]["result"]["restricted"]
   for j in members:go(j,"stop")
   with (out/("media-"+profile+".json")).open("x") as f:
    json.dump(dict(profile=profile,transportBuild=sha,trial=result),f,indent=2)
   return
  if dialogs:
   for a,b in [(0,1),(1,2)]:
    go(a,"queue",index=b)
    if fast and a==0:
     send(b,action="pauseDM")
     assert recv(b)==dict(done=True)
     send(a,action="retryDM",index=b)
     assert recv(a)==dict(disconnected=True)
     send(b,action="resumeDM")
     assert recv(b)==dict(done=True)
     retry=recv(a)
     assert retry["result"]["retried"] and retry["calls"][0]=="offline" and retry["calls"][-1]=="list"
     print("Yggdrasil receiver stopped and restarted, automatic retry confirmed",flush=True)
     result[str(len(result))]=dict(action="retryDM",participant=a,**retry)
    else:go(a,"publish",index=b)
    go(b,"acceptDM",index=a)
    go(a,"confirmDM",index=b)
    go(b,"markDM",index=a)
    go(a,"readDM",index=b)
   for j in members:go(j,"stop")
   for step in (2,3,5,8,9,11):assert "pull" in result[str(step)]["calls"]
   with (out/("dialogs-"+profile+".json")).open("x") as f:
    json.dump(dict(profile=profile,transportBuild=sha,retry=retry if fast else None,trial=result),f,indent=2)
   return
  if registry:
   go(3,'claim')
   send(3,action="isolate")
   assert recv(3)==dict(isolated=True)
   try:
    go(0,'claim')
    go(0,'outage')
    assert 'unreachable' in result['2']['calls']
    go(1,'pollName',index=0);go(2,'pollName',index=0)
    go(0,'pollName',index=1,expected='one');go(0,'pollName',index=2,expected='pending')
    go(1,'pollName',index=0);go(2,'pollName',index=0)
    go(0,'pollName',index=1,expected='two');go(0,'pollName',index=2)
    go(0,'checkName')
   finally:
    send(3,action="join")
    assert recv(3)==dict(joined=True)
   go(3,'isolated');go(3,'pollName',index=0);go(3,'checkName')
   go(4,'query');go(3,'pollName',index=4);go(4,'pollName',index=3);go(4,'checkName')
   go(4,'deny');go(1,'pollName',index=4);go(4,'pollName',index=1);go(4,'denied')
   for j in (1,2,3):
    go(j,'allowName');go(j,'pollName',index=4)
   for j in (1,2,3):go(4,'pollName',index=j)
   for j in (1,2,3):go(j,'pollName',index=4)
   for j in (1,2,3):go(4,'pollName',index=j)
   go(4,'ordinary')
   for j in members:go(j,'stop')
   assert all('list' in x['calls'] for x in result.values() if x['action']=='pollName')
   assert sum(x['calls'].count('pull') for x in result.values())>=24
   report=dict(profile=profile,package=sha,vmByParticipant=nodes,quorum=3,witnesses=4,trial=result)
   with (out/('registry-'+profile+'.json')).open('x') as f:json.dump(report,f,indent=2)
   return
  if chain:
   go(0,'ask')
   go(1,'forward')
   go(2,'forward')
   go(3,'answer',expected=people[0]['id'])
   go(2,'return')
   go(1,'return')
   go(0,'accept',expected=people[3]['id'])
   for step in ('forward1','forward2','answer3','return2','return1','accept0'):
    assert {'list','pull'}<=set(result[step]['calls'])
   if delivery:
    go(0,'sendRoute')
    go(1,'relayData',index=0)
    go(1,'stop')
    go(0,'reroute')
    go(4,'relayData',index=0)
    go(2,'relayData',index=4)
    go(3,'receiveRoute')
    go(2,'relayAck',index=3)
    go(4,'relayAck',index=2)
    go(0,'confirmRoute')
    assert 'unreachable' in result['reroute0']['calls']
    for step in ('sendRoute0','receiveRoute3'):assert 'scan' in result[step]['calls']
    for step in ('relayData1','relayData4','relayData2','receiveRoute3','relayAck2','relayAck4','confirmRoute0'):
     assert {'list','pull'}<=set(result[step]['calls'])
   for j in members:
    if not delivery or j!=1:go(j,'stop')
   report=dict(profile=profile,package=sha,vmByParticipant=nodes,chain=True,delivery=delivery,trial=result)
   with (out/(('delivery-' if delivery else 'chain-')+profile+'.json')).open('x') as f:json.dump(report,f,indent=2)
   return
  go(1,'permit')
  if discover:
   go(0,'ask')
   go(1,'relayAsk')
   go(2,'answer',expected=people[0]['id'])
   go(1,'relayAnswer')
   go(0,'accept',expected=people[2]['id'])
   for step in ('relayAsk','answer','relayAnswer','accept'):
    assert 'pull' in result[step]['calls']
  go(0,'send',attachments=attachments)
  go(1,'keep')
  go(0,'proof')
  go(0,'stop')
  if not discover:
   config(2)
   assert recv(2)==dict(hosts={})
   send(2,hosts=hosts)
   assert recv(2)==dict(ready=True)
  go(2,'receive',attachments=attachments)
  go(1,'stop');go(2,'stop')
  if discover:assert result['send']['result']['discovered']
  else:assert all(result['send']['result'][k] for k in ('signedAddress','collisionRejected','pinRestored','staleCardRejected','otherProfileUnchanged'))
  if attachments:
   assert result['receive']['result']['fourAttachments'] is True
  assert result['send']['calls'].count('scan')==(4 if attachments else 1)
  assert result['receive']['calls'].count('scan')==(5 if attachments else 1)
  assert 'pick' in result['keep']['calls'] and 'pull' in result['receive']['calls']
  report=dict(profile=profile,package=sha,vmByParticipant=nodes,authorStoppedBeforeReader=True,discovery=discover,trial=result)
 with (out/(('attachments-' if attachments else 'mail-')+profile+'.json')).open('x') as f:json.dump(report,f,indent=2)

if __name__=="__main__":
 if not __debug__ or len(sys.argv) not in (3,4) or (len(sys.argv)==4 and sys.argv[3] not in ("--discover","--chain","--delivery","--registry","--dialogs","--media","--feed","--series","--attachments")) or sys.argv[2] not in ("anon","fast"):
  raise SystemExit("Укажите каталог с manifest.json, маршрут anon или fast и при необходимости --discover, --chain, --delivery, --registry --dialogs, --media, --feed, --series или --attachments.")
 out=Path(sys.argv[1]).resolve(strict=True)
 profile=sys.argv[2]
 report_prefix='attachments-' if '--attachments' in sys.argv else 'series-' if '--series' in sys.argv else 'feed-' if '--feed' in sys.argv else 'media-' if '--media' in sys.argv else 'dialogs-' if '--dialogs' in sys.argv else 'registry-' if '--registry' in sys.argv else 'delivery-' if '--delivery' in sys.argv else 'chain-' if '--chain' in sys.argv else 'mail-'
 assert not (out/(report_prefix+profile+'.json')).exists()
 sha=json.loads((out/'manifest.json').read_text())['package']
 assert re.fullmatch('[a-f0-9]{64}',sha)
 tar=out/'node-v24.13.0-linux-x64.tar.xz'
 with tempfile.TemporaryDirectory(dir=out) as folder:
  (Path(folder)/tar.name).hardlink_to(tar)
  lab['prepare'](Path(folder))
  trial(profile,out,sha,tar,bundle(),"--discover" in sys.argv,"--chain" in sys.argv,"--delivery" in sys.argv,"--registry" in sys.argv,"--dialogs" in sys.argv,"--media" in sys.argv,"--feed" in sys.argv,"--series" in sys.argv,"--attachments" in sys.argv)
