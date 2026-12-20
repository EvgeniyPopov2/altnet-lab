"""Общий реестр на трёх ВМ. Только для выделенного стенда с закреплёнными SSH-ключами."""
from contextlib import ExitStack, closing
from pathlib import Path
import json
import re
import runpy
import shlex
import sys
import tempfile
import time

repo = Path(__file__).resolve().parents[1]
lab = runpy.run_path(str(repo/"tests/verify-attachment-six.py"))
ssh, run = lab["ssh"], lab["run"]
base = "/opt/altnet-browser/Browser/altnet-linux"
intro = f"import sys,os,json,time;sys.path.insert(0,{base!r});os.umask(0o077)\n"

# Один случайный клиент авторизации, только на node1. Личные ключи не запрашиваем.
# Управляющее соединение держит временные onion без Detach. При закрытии они исчезают.
control = intro + r"""
import base64,socket,select
from pathlib import Path
from bridge_tor import command
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from cryptography.hazmat.primitives import serialization as s
def send(v):print(json.dumps(v),flush=True)
sock=socket.socket(socket.AF_UNIX)
sock.settimeout(8)
sock.connect('/run/tor/control')
stream=sock.makefile('rwb',buffering=0)
command(stream,b'AUTHENTICATE '+Path('/run/tor/control.authcookie').read_bytes().hex().encode())
key=X25519PrivateKey.generate()
send(base64.b32encode(key.public_key().public_bytes(s.Encoding.Raw,s.PublicFormat.Raw)).decode().rstrip('='))
public=json.loads(sys.stdin.readline()).encode()
assert __import__('re').fullmatch(b'[A-Z2-7]{52}',public)
hosts=[]
for port in ports:
 reply=command(stream,b'ADD_ONION NEW:ED25519-V3 Flags=V3Auth,DiscardPK MaxStreams=8 ClientAuthV3='+public+b' Port=443,127.0.0.1:'+str(port).encode())
 hosts.append(next(line[10:].decode()+'.onion' for line in reply.splitlines() if line.startswith(b'ServiceID=')))
send(hosts)
added=[]
try:
 for host in json.loads(sys.stdin.readline()):
  assert __import__('re').fullmatch(r'[a-z2-7]{56}\.onion',host)
  name=host[:-6].encode()
  secret=key.private_bytes(s.Encoding.Raw,s.PrivateFormat.Raw,s.NoEncryption())
  stream.write(b'ONION_CLIENT_AUTH_ADD '+name+b' x25519:'+base64.b64encode(secret)+b'\r\n')
  assert stream.readline(4096)[:3] in (b'250',b'252')
  added.append(name)
 send(True)
 if select.select([sys.stdin],[],[],1800)[0]:sys.stdin.readline()
finally:
 for name in added:command(stream,b'ONION_CLIENT_AUTH_REMOVE '+name)
 stream.close()
 sock.close()
"""

supervisor = intro + r"""
import subprocess,select
from pathlib import Path
from name_witness import Witness, grant, Network, parse
from contact_air import mesh_address
import network_names as names
root=Path.cwd()
conf=root/'network.json'
def send(v):print(json.dumps(v),flush=True)
def script(k,op):
 cfg=root/str(k)/'approved.json'
 return ['python3','-IB',str(Path(names.__file__).with_name('name_witness.py')),op,str(root/str(k)),'--network',str(cfg if cfg.is_file() else conf)]
def start(k):
 p=subprocess.Popen(script(k,'serve'),stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL)
 active[k]=p
def stop(k):
 p=active.pop(k)
 assert p.poll() is None
 p.terminate()
 p.wait(8)
active={}
send([dict(**json.loads(subprocess.check_output(script(k,'init'))),host=mesh_address()[1],port=ports[k]) for k in range(count)])
config=json.loads(sys.stdin.readline())
future=config.pop("future",None)
conf.write_text(json.dumps(config))
net=Network(parse(conf.read_bytes()))
if hidden and future:
 approved=dict(config,candidates=config["candidates"]+[future])
 (root/"3"/"approved.json").write_text(json.dumps(approved))
if hidden:
 limited=dict(version=3,period=60,members=list(net.members.values())[:8])
 for k in range(hidden):
  (root/str(k)/"approved.json").write_text(json.dumps(limited))
try:
 for k in range(initial):start(k)
 send(net.root)
 while select.select([sys.stdin],[],[],1800)[0]:
  line=sys.stdin.readline()
  if not line:break
  q=json.loads(line)
  op=q['op']
  if op=='done':break
  if op=='grant':
   for k in range(count):grant(root/str(k),net,q['owner'],q['device'],int(time.time()))
  elif op=='sponsor':
   assert hidden and 3 in active
   stop(3)
   (root/"3"/'approved.json').write_text(json.dumps(dict(q["release"],candidates=q["pool"])))
   start(3)
  elif op=='late':
   k=q.get("seat",count-1)
   assert future and initial<=k<count and k not in active
   (root/str(k)/'approved.json').write_text(json.dumps(dict(q["release"],candidates=[q.get("row",future)])))
   start(k)
   for _ in range(100):
    if (root/str(k)/'replica.sqlite').exists():break
    assert active[k].poll() is None
    time.sleep(.1)
  elif op=='export':
   send(json.loads(subprocess.check_output(script(q["seat"],'export'))))
   continue
  elif op=='pool':
   rows={k:json.loads(subprocess.check_output(script(k,'status'))) for k in active}
   for k,proc in active.items():
    # После подтверждённого вывода обе задачи службы штатно завершаются.
    # Читаем защищённый журнал и разрешаем только такой выход с кодом 0.
    rc=proc.poll()
    if rc is not None:
     assert rc==0,(k,rc)
     rows[k]=json.loads(subprocess.check_output(script(k,'status')))
     assert rows[k]["retired"] and not rows[k]["voting"],k
     rows[k]["retiredExit"]=True
   send(rows)
   continue
  elif op=='resume':
   assert q["seat"] not in active
   start(q["seat"])
  elif op=='pause':
   stop(q["seat"])
  elif op=='recover':
   k=q["seat"]
   assert k not in active
   index=root/str(k)/'replica.sqlite'
   assert index.is_file()
   index.rename(index.with_suffix('.before'))
   start(k)
  elif op=='stop':
   for k in range(count):stop(k)
  elif op=='restore':
   assert not active
   # Модель утраты двух индексов, подписывающие журналы не трогаем.
   for k in range(count):
    index=root/str(k)/'replica.sqlite'
    assert index.is_file()
    index.rename(index.with_suffix('.before'))
    start(k)
  elif op=='status':
   for p in active.values():assert p.poll() is None
   send([json.loads(subprocess.check_output(script(k,'status')))['confirmed'] for k in active])
   continue
  else:raise ValueError()
  send(True)
finally:
 for p in active.values():
  if p.poll() is None:p.terminate()
  p.wait(8)
"""

# Синтетическое устройство создаётся на ВМ. Секреты не передаются координатору.
client = intro + r"""
from network_names import *
from name_witness import public
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
def send(v):print(text(v),flush=True)
base=parse(Path("network.json").read_bytes())
original=[r["key"] for r in base["members"]]
seeds=base.pop("candidates",[])
net=Network(base)
key=Ed25519PrivateKey.generate()
root=Ed25519PrivateKey.generate()
owner=hashed(text(dict(crv="Ed25519",kty="OKP",x=public(root))))
auth=signed(root,AUTO,dict(root=public(root),device=public(key)))
send(dict(owner=owner,device=public(key)))
for line in sys.stdin:
 q=json.loads(line)
 if q["op"]=="done":break
 if q['op']=='clock':send(int(time.time()));continue
 if q["op"]=="save":
  Path("verified.json").write_text(text(net.trail()))
  send(len(net.steps));continue
 if q["op"]=="restore":
  net=client_network(base,parse(Path("verified.json").read_bytes()))
  send(len(net.steps));continue
 if q["op"]=="load":
  net=client_network(q["config"])
  send(len(net.steps));continue
 if q["op"]=="measure":
  # Один и тот же закреплённый адрес, чистое состояние и проверка от корня
  # в каждом прогоне. Считаем байты сообщений с разделителем до TLS.
  row=q["row"]
  assert row in seeds
  class Meter(Transport):
   requests=sent=received=0
   async def fetch(self, target, job):
    assert job["op"]=="entrances" and target==row
    self.requests+=1
    self.sent+=len(text(job))+1
    result=await super().fetch(target,job)
    self.received+=len(text(result))+1
    return result
  async def measure():
   start=time.perf_counter()
   clean=Network(dict(base,candidates=[row]))
   route=Meter(clean,q["profile"])
   route.compact=q["compact"]
   await refresh_entries(clean,route)
   elapsed=round((time.perf_counter()-start)*1000,2)
   ready=clean.view==q["head"] and len(clean.steps)==13 and row["key"] in clean.keys
   if ready and q["profile"]=="fast":
    answer=await query(clean,Transport(clean,"fast"),"evgeniy")
    assert len(answer["votes"])==5 and all(clean.ballot(v)["owner"]==q["owner"] for v in answer["votes"])
   return dict(ms=elapsed,compact=route.compact,requests=route.requests,sent=route.sent,
               received=route.received,ready=ready,remote=row["host"]!=route.source)
  send(asyncio.run(measure()))
  continue
 if q["op"]=="seed":
  net=Network(dict(base,candidates=seeds if len(seeds)>12 else seeds[:1]))
  asyncio.run(refresh_entries(net,Transport(net,q["profile"])))
  assert len(net.steps)==8
 if q["op"]=="probe":
  async def probe():
   t=Transport(net,q["profile"])
   async def call(k):
    try:
     message=dict(op="get",name=name_hash("evgeniy"))
     if net.steps:message["view"]=net.view
     answer=await t.call(k,message)
     return answer["state"]
    except Exception as e:
     return [type(e).__name__,getattr(e,"errno",None),getattr(e,"verify_message",None)]
   return await asyncio.gather(*(call(k) for k in net.keys))
  send(asyncio.run(probe()))
  continue
 name=q['name']
 body=dict(net=net.root,owner=owner,device=public(key),name=name_hash(name),until=int(time.time())+WINDOW)
 if net.rotating:body["authority"]=auth
 token=signed(key,REQUEST if net.rotating else CLAIM,body) if q["op"]=="register" else None
 result=asyncio.run(query(net,Transport(net,q["profile"]),name,token))
 votes=[net.ballot(t) for t in result.pop("votes")]
 result.pop("trail",None)
 send(dict(**result,depth=len(net.steps),indices=[original.index(v["witness"]) for v in votes if v["witness"] in original],
           newVotes=sum(v["witness"] not in original for v in votes),owners=list(set(v["owner"] for v in votes)),votes=len(votes),
           epochs=[v.get("epoch",0) for v in votes]))
"""

class Agent:
    def __init__(self, stack, c, home, script, privileged=False):
        self.stdin,self.stdout,self.stderr = c.exec_command("cd "+home+" && "+("sudo -n " if privileged else "")+
            "python3 -IBu -c "+shlex.quote(script),timeout=150)
        stack.callback(self.close)
    def send(self,data):
        self.stdin.write((json.dumps(data)+"\n").encode())
        self.stdin.flush()
    def read(self):
        raw=self.stdout.readline()
        if not raw:
            lines=self.stderr.read().decode(errors="replace").splitlines()
            raise RuntimeError("agent stopped", [s.strip()[:95] for s in lines if s.lstrip().startswith("File ")][-4:],
                               lines[-1].split(":")[0][:36] if lines else "EOF")
        return json.loads(raw)
    def call(self,op,**kw):
        self.send(dict(op=op,**kw))
        return self.read()
    def close(self):
        self.stdin.channel.shutdown_write()
        rc=self.stdout.channel.recv_exit_status()
        if rc:print("agent exit",rc,flush=True)


def cleanup(c,home):
    lab["py"](c, f"""from pathlib import Path
import os,shutil
p=Path({home!r})
assert p.resolve(strict=True)==p and p.parent==Path('/dev/shm') and p.name.startswith('altnet-names.')
assert p.stat().st_uid==os.getuid() and not p.stat().st_mode&0o077
shutil.rmtree(p)""")


def step(msg):
    print(msg,flush=True)


def extend_history(services,users,extra,future,published,new,wait_for,submit,before,fresh,result):
    """Пять дополнительных служб вступают после полной замены восьмёрки."""
    from network_names import client_network
    for i in (1,2):
        assert services[i].call("sponsor",release=published,pool=list(extra.values())+[future])
    for (i,k),row in extra.items():
        assert services[i].call("late",seat=k,row=row,release=published)
    wait_for(lambda data: all(s["changes"]==8 and s["confirmed"]==2 for s in data.values())
             and all(data[p]["reserves"]==len(extra) for p in new),"second pool",180)
    step("five more candidates synchronized and approved")
    active=set(new).union(extra)
    for number,(i,k) in enumerate([(0,2),(0,3),(0,4),(0,5),(1,4)],9):
        assert services[i].call("pause",seat=k)
        start=time.monotonic()
        active.remove((i,k))
        def ready(data):
            return set(data)==active and all(s["changes"]==number and s["confirmed"]==2 and
                s["archived"]==2 and s["checkpoints"]==number//12 and s["pending"]==number%12
                for s in data.values())
        rows=wait_for(ready,"snapshot "+str(number))
        elapsed=round(time.monotonic()-start,1)
        result["swaps"].append(elapsed)
        assert sum(s["voting"] for s in rows.values())==8
        for name,owner in [("evgeniy",before),("renewed",fresh)]:
            answer=submit(0,name,"get")
            assert answer["votes"]==5 and answer["owners"]==owner["owners"] and answer["depth"]==number
        if number==12:
            assert services[2].call("pause",seat=3)
            assert services[2].call("resume",seat=3)
            assert wait_for(ready,"reopen checkpoint")[(2,3)]["voting"]
            result["restartAtBoundary"]=True
        step(f"replacement {number}/13 verified in {elapsed} s, both owners retained")
    latest=services[1].call("export",seat=3)
    current=client_network(latest)
    assert len(current.checkpoints)==1 and len(current.trail())==1 and len(current.steps)==13
    assert set(row["key"] for row in extra.values())<=set(current.keys)
    assert users[0].call("load",config=latest)==13
    assert submit(1,op="get")["owners"]==before["owners"]
    assert submit(2,"evgeniy")["owners"]==before["owners"]
    assert submit(2,"newname")["state"]=="used"
    result.update(checkpoints=1,pending=1,extraCandidates=len(extra),oldOwnersAfterCheckpoint=2)
    return latest,sorted(active)


def measure_history(users, current, owner, result):
    from statistics import median
    samples = []
    row = current.trail()[-1]["row"]
    for i, user in enumerate(users):
        for run in range(6):
            order = (False, True) if run%2 == 0 else (True, False)
            for compact in order:
                item = user.call("measure", profile="fast", compact=compact, row=row, head=current.view, owner=owner)
                assert item["ready"] and item["requests"]==(1 if compact else 2),item
                samples.append(dict(item, vm=i+1))
                # Пауза между независимыми запусками вне замера. Лимиты службы не меняются.
                time.sleep(.4)
    result["coldSync"] = samples
    for compact in (False, True):
        group = [s for s in samples if s["compact"]==compact and s["remote"]]
        assert len(group)==12
        step(f"cold sync compact={compact}: {median(s['ms'] for s in group)} ms, "
             f"{median(s['sent']+s['received'] for s in group)} application bytes across VMs")
    tor = []
    for compact in (False, True, True, False):
        item=users[0].call("measure", profile="anon", compact=compact, row=row, head=current.view, owner=owner)
        tor.append(item)
    result["onionSync"]=tor
    step(f"Tor cold sync: {sum(item['ready'] for item in tor)}/4 reached verified head")


def archive_turnover(services, users, wait_for, submit, before, fresh, result, config):
    """После восьмой замены ещё пять добровольцев из того же большого резерва."""
    from network_names import client_network
    for number in range(9,14):
        rows = wait_for(lambda data: all(s["confirmed"]==2 for s in data.values()),"replication")
        # Оставляем хотя бы одну службу на каждой ВМ.
        voters = [p for p,s in rows.items() if s["voting"]]
        i,k = max(voters,key=lambda p: sum(q[0]==p[0] for q in rows))
        assert services[i].call("pause",seat=k)
        start = time.monotonic()
        def ready(data):
            return len(data)==22-number and all(s["changes"]==number and s["confirmed"]==2 and
                s["archived"]==2 and s["checkpoints"]==number//12 and s["pending"]==number%12 and
                s["openRows"]==number%12 and not s["obsoleteReserves"] and
                0<s["archiveBytes"]<s["rawBytes"] for s in data.values())
        rows = wait_for(ready,"archive "+str(number),160)
        result["swaps"].append(round(time.monotonic()-start,1))
        assert sum(s["voting"] for s in rows.values())==8
        if number==12:
            host,seat = next(p for p,s in rows.items() if s["voting"])
            assert services[host].call("pause",seat=seat)
            assert services[host].call("recover",seat=seat)
            assert wait_for(ready,"index recovery")[(host,seat)]["voting"]
            result.update(restartAtBoundary=True,indexRebuilt=True)
        for name,owner in [("evgeniy",before),("renewed",fresh)]:
            answer=submit(0,name,"get")
            assert answer["votes"]==5 and answer["owners"]==owner["owners"] and answer["depth"]==number
        step(f"replacement {number}/13, both owners verified from compressed archive")
    assert {i for i,k in rows}=={0,1,2}
    for i in range(3):
        k=next(k for j,k in rows if i==j)
        assert services[i].call("pause",seat=k)
        assert services[i].call("resume",seat=k)
        wait_for(ready,"reopen compressed archive")
    rows=wait_for(lambda data: ready(data) and all(s["reserves"]==1 for s in data.values() if s["voting"]),
                  "last reserve")
    i,k=next(p for p,s in rows.items() if s["voting"])
    latest=services[i].call("export",seat=k)
    current=client_network(latest)
    assert len(current.checkpoints)==1 and len(current.trail())==1 and len(current.steps)==13
    tail=set(sorted(r["key"] for r in config["candidates"])[12:])
    assert any(step["row"]["key"] in tail for step in current.steps.values())
    assert users[0].call("load",config=latest)==13
    assert submit(1,op="get")["owners"]==before["owners"]
    assert submit(2,"evgeniy")["owners"]==before["owners"]
    assert submit(2,"newname")["state"]=="used"
    stats=[{"vm":i+1,"original":s["rawBytes"],"stored":s["archiveBytes"]} for (i,k),s in rows.items()]
    assert all(r["stored"]*2<r["original"] for r in stats)
    result.update(checkpoints=1,pending=1,oldOwnersAfterCheckpoint=2,postRestartNames=2,
                  secondPageVoted=True,restartedVMs=3,archiveSizes=stats,signedExport=True)
    result.update(openRows=1,obsoleteReserves=0)
    step("three services restarted on three VMs, old owner protected, final spare ready")
    measure_history(users,current,before["owners"][0],result)
    return latest


def turnover(out,config,services,users,counts,connections,people,result,submit,ui,extra,future):
    """Два наблюдателя знают адреса добровольцев. Остальные получают их по сети."""
    from network_names import client_network
    genesis=[(i,j) for i in range(3) for j in range((2,3,3)[i])]
    size=len(config["candidates"])
    large=size>12
    late=None if large else (0,counts[0]-1)
    new=[(i,j) for i,count in enumerate(counts) for j in range((2,3,3)[i],count) if (i,j)!=late and (i,j) not in extra]
    def pool():
        for a in services:a.send(dict(op="pool"))
        return {(i,int(k)):s for i,a in enumerate(services) for k,s in a.read().items()}
    def wait_for(check, phase, seconds=120):
        limit=time.monotonic()+seconds
        while time.monotonic()<limit:
            stats=pool()
            if check(stats):return stats
            time.sleep(2)
        raise TimeoutError(phase,[(k,s["changes"],s["reserves"],s["learned"],s["observed"],
                                  s["confirmed"]) for k,s in stats.items()])

    rows=wait_for(lambda data: all(data[pos]["reserves"]==size for pos in genesis),"nomination",190)
    assert all(rows[p]["learned"]==size for p in genesis[2:])
    assert all(not rows[p]["voting"] for p in new)
    result.update(sponsors=2,autoDiscoveries=6,candidates=size)
    step(f"{size} simultaneous standbys confirmed, six services learned all {size}")
    before=submit(1)
    assert before["votes"]==5 and before["owners"]==[people[1]["owner"]]
    wait_for(lambda data: all(s["confirmed"]==1 for s in data.values()),"replication")
    elapsed=[]
    for number,(i,k) in enumerate(genesis,1):
        assert services[i].call("pause",seat=k)
        start=time.monotonic()
        rows=wait_for(lambda data: all(s["changes"]==number and s["confirmed"]==1 for s in data.values()),
                      "swap "+str(number))
        elapsed.append(round(time.monotonic()-start,1))
        assert sum(s["voting"] for s in rows.values())==8
        assert sum(rows[p]["voting"] for p in new)==number
        read=submit(0,op="get")
        assert read["votes"]==5 and read["owners"]==before["owners"]
        if number==1:
            assert submit(1,op="get")["owners"]==before["owners"]
            assert users[1].call("save")==1
        step(f"replacement {number}/8 verified in {elapsed[-1]} s")
    assert set(rows)==set(new)
    result.update(swaps=elapsed,allFoundersOffline=True)
    # Исходные адреса теперь недоступны. Прежняя цепочка содержит только одну замену.
    assert users[1].call("restore")==1
    cached=submit(1,op="get")
    assert cached["owners"]==before["owners"] and cached["depth"]==8
    assert submit(1,"another")["state"]=="used"
    assert submit(2,op="seed")["owners"]==before["owners"]
    assert submit(2,"evgeniy")["owners"]==before["owners"]
    fresh=submit(2,"renewed")
    assert fresh["newVotes"]==5 and fresh["owners"]==[people[2]["owner"]], (
        fresh["state"],fresh["reached"],fresh["depth"],fresh["newVotes"])
    assert submit(0,"renewed","get")["owners"]==fresh["owners"]
    result.update(cachedEntry=True,seedEntry=True,replacementSigned=True,oldOwnerRetained=True,
                  noTakeover=True,onePerProfile=True,newVotes=fresh["newVotes"])
    step("saved route and clean seed worked, five new signatures")
    if large:
        published=archive_turnover(services,users,wait_for,submit,before,fresh,result,config)
        return finish_turnover(out,connections,submit,ui,published,result,before)
    i,k=new[0]
    published=services[i].call("export",seat=k)
    assert published["members"]==sorted(config["members"],key=lambda row:row["key"])
    assert len(published["bootstrap"])==8
    assert set(client_network(published).keys)=={row["key"] for row in config["candidates"]}
    assert users[0].call("load",config=published)==8
    result.update(signedExport=True)
    archived=1
    if extra:
        published,new=extend_history(services,users,extra,future,published,new,wait_for,
                                     submit,before,fresh,result)
        archived=2
    # Новая служба впервые запускается с пустым журналом. Прежних узлов уже нет.
    assert services[0].call("late",release=published)
    def caught_up(rows):
        node=rows[late]
        return (node["changes"]==len(elapsed) and node["archived"]==archived and node["confirmed"]==2
                and all(rows[p]["reserves"]==1 for p in new))
    rows=wait_for(caught_up,"joining without founders",160)
    assert not rows[late]["voting"]
    assert services[0].call("pause",seat=late[1])
    assert services[0].call("resume",seat=late[1])
    wait_for(caught_up,"restart after bootstrap",60)
    result.update(archiveOnEmptyDisk=True,postRestartNames=2,newReserve=True)
    step("new standby restored original and new names, including after restart")
    return finish_turnover(out,connections,submit,ui,published,result,before)


def finish_turnover(out,connections,submit,ui,published,result,before):
    (out/"turnover-core.json").write_text(json.dumps(result,indent=2))
    match=submit(0,op="get",profile="anon")
    assert match["owners"]==before["owners"]
    result.update(sameOwnerViaTor=True)
    step("Tor agrees with Yggdrasil using new endpoints only")
    if ui:
        result["expected"]=before["owners"][0]
        native(out,connections[0],published,None,result)
        read=submit(2,"aurora","get")
        assert read["newVotes"]==5 and read["owners"]==[result.pop("registeredOwner")]
        result["torRegistrationSeenFast"]=True
        step("new registration in Tor UI verified over Yggdrasil")
    return result


def trial(out,sha,ui,rotate,growth=False,renew=False,snapshots=False,archive=False,recovery=None):
    renew = renew or snapshots or archive
    assert not (growth or renew) or rotate
    assert not (growth and renew)
    counts=[8,7,7] if archive else [9,7,6] if snapshots else [7,5,5] if renew else [3,3,4] if growth else [2,3,3] if rotate else [2,2,2]
    # Порт 17923 принадлежит хранилищу. До создания onion-адресов и запуска
    # служб проверяем весь набор, включая поздно вступающих добровольцев.
    ports=[17916,17917,17918,17919,17920,17921,17922,17924,17925]
    if recovery:
        ports=[17920,17921,17922]
    result=dict(package=sha,automatic=rotate,validators=sum(counts))
    with ExitStack() as stack:
        connections=[stack.enter_context(closing(ssh(i))) for i in (1,2,3)]
        homes=[]
        for i,c in enumerate(connections):
            assert run(c,"hostname;cat /opt/altnet-browser/BUILD-SHA256").splitlines()==["node"+str(i+1),sha]
            listening=run(c,"ss -Htnl | awk '{print $4}'")
            used={int(line.rsplit(":",1)[1]) for line in listening.splitlines() if ":" in line}
            overlap=used.intersection(ports[:counts[i]])
            assert not overlap,("Заняты порты стенда",i+1,sorted(overlap))
            home=run(c,"umask 077; mktemp -d /dev/shm/altnet-names.XXXXXXXX")
            assert re.fullmatch('/dev/shm/altnet-names[.][a-zA-Z0-9]{8}',home)
            homes.append(home)
            stack.callback(cleanup,c,home)
        initial=[6,5,5] if renew and not archive else counts
        def agents(source, privileged=False):
            return [Agent(stack,c,h,f"count={count}\nports={ports[:count]!r}\ninitial={initial[i]}\nhidden={3 if renew and i else 0}\n"+source,privileged)
                    for i,(c,h,count) in enumerate(zip(connections,homes,counts))]
        tor=agents(control, True)
        auth=[a.read() for a in tor][0]
        for a in tor:a.send(auth)
        hosts=[host for a in tor for host in a.read()]
        assert len(set(hosts))==sum(counts)
        for i,a in enumerate(tor):
            a.send(hosts if not i else [])
            assert a.read()
        began=time.monotonic()
        step("private onions ready")
        services=agents(supervisor)
        members=[row for a in services for row in a.read()]
        for host,row in zip(hosts,members):row["onion"]=host
        extra={}
        if renew:
            seats=[(i,k) for i,count in enumerate(counts) for k in range(count)]
            by_seat=dict(zip(seats,members))
            future=None if archive else by_seat.pop((0,counts[0]-1))
            extra={p:r for p,r in by_seat.items() if p[1]>=initial[p[0]]}
            members=[r for p,r in by_seat.items() if p not in extra]
            founders,reserve=[],[]
            for (i,k),row in by_seat.items():
                if (i,k) not in extra:
                    (founders if k<(2,3,3)[i] else reserve).append(row)
            members=founders+reserve
        config=dict(version=3,period=60,members=members) if rotate else dict(version=2,members=members)
        if growth or renew:
            config.update(members=members[:8],candidates=members[8:])
        for i,a in enumerate(services):
            # На node2 три проверяющих знают только восемь исходных ключей.
            approved={k:v for k,v in config.items() if not (growth and i==1 and k=="candidates")}
            if renew:approved["future"]=future
            a.send(approved)
        assert len({a.read() for a in services})==1
        time.sleep(10 if renew else 8 if growth else 3)
        assert all(a.call("status")==[0]*count for a,count in zip(services,initial))
        if recovery:
            return recovery(out,stack,connections,homes,services,result,config)
        users=[Agent(stack,c,h,client) for c,h in zip(connections,homes)]
        people=[a.read() for a in users]
        step("validators ready")
        def permit(p):
            assert not rotate
            for a in services:assert a.call("grant",**p)
        def submit(user,name="evgeniy",op="register",profile="fast"):
            return users[user].call(op,name=name,profile=profile)
        if not rotate:
            for _ in range(3):
                rejected=submit(1)
                if rejected["state"]=="denied":break
            assert rejected["state"]=="denied",rejected["reached"]
            permit(people[1])
            permit(people[2])
        sys.path.insert(0,str(repo/"browser/tor-browser/linux"))
        from network_names import Network,hashed,name_hash
        net=Network(config)
        if renew:
            return turnover(out,config,services,users,counts,connections,people,result,submit,ui,extra,future)
        if rotate:
            # Отключаем две действующие службы до заявки. Выбираем их по порядку обращения.
            now=users[1].call("clock")
            if now%60>42:time.sleep(62-now%60)
            epoch=net.epoch(users[1].call("clock"))
            order=sorted(range(8),key=lambda i:(not net.active(members[i]["key"],epoch),
                         hashed(name_hash("evgeniy")+members[i]["key"])))
            both=[]
            for i,count in enumerate(counts):
                both.extend([(i,k) for k in range(count)])
            removed=[both[j] for j in order[:2]]
            for i,k in removed:assert services[i].call("pause",seat=k)
            offline,other=0,1
        else:
            order=sorted(range(6),key=lambda i:hashed(name_hash("evgeniy")+members[i]["key"]))
            offline=next(i for i in (2,1,0) if i*2 in order[:4] and i*2+1 in order[:4])
            other=next(i for i in (1,2) if i!=offline)
            assert services[offline].call("stop")
        step("two witnesses stopped")
        r=submit(1)
        assert r["votes"]==net.q and r["owners"]==[people[1]["owner"]] and r["reserves"]>=2,r["state"]
        result["admission"]=True
        result.update(offline=2,spares=r["reserves"],quorum=r["votes"])
        assert submit(1,"another")["state"]=="used"
        assert submit(2)["owners"]==r["owners"]
        result.update(onePerProfile=True,noTakeover=True)
        if rotate:
            for i,k in removed:assert services[i].call("recover",seat=k)
        else:
            assert services[offline].call("restore")
        deadline=time.monotonic()+110
        while time.monotonic()<deadline:
            time.sleep(4)
            if all(a.call("status")==[1]*count for a,count in zip(services,counts)):break
        else:raise TimeoutError("index rebuild")
        step("two replicas recovered")
        result["recovered"]=True
        # Потеря большинства не должна давать право на новую регистрацию.
        for i in (other,offline):assert services[i].call("stop")
        assert submit(2,"pending")["state"]=="pending"
        assert submit(0,op="get")["owners"]==r["owners"]
        result["minorityReadOnly"]=True
        step("minority read-only")
        for i in (other,offline):assert services[i].call("restore")
        time.sleep(max(5,65-(time.monotonic()-began)))
        if rotate:
            now=users[0].call("clock")
            if net.epoch(now)==epoch:time.sleep(62-now%60)
            # Участник без имени успешно получает его после смены состава.
            fresh=submit(0,"boreal")
            assert fresh["votes"]==net.q and fresh["owners"]==[people[0]["owner"]]
            assert min(fresh["epochs"])>max(r["epochs"]) and min(fresh["epochs"])%8!=epoch%8
            assert submit(2)["owners"]==r["owners"]
            result["rotationPreservedNames"]=True
            step("new validators active, original name retained")
        if growth:
            def details():
                return {(i,int(k)):s for i,a in enumerate(services) for k,s in a.call("pool").items()}

            def wait_pool(check, why, timeout=100):
                limit=time.monotonic()+timeout
                while time.monotonic()<limit:
                    rows=details()
                    if check(rows):return rows
                    time.sleep(2)
                raise TimeoutError(why,rows)

            def stable(rows, num, names):
                return all(s["changes"]==num and s["confirmed"]>=names for s in rows.values())

            states=wait_pool(lambda rows: stable(rows,0,2) and
                             all(rows[pos]["reserves"]==2 for pos in both[:8]),"admission")
            assert all(not states[pos]["voting"] for pos in both[8:])
            result.update(reservesAdmitted=2,noPrematurePromotion=True,learnedWithoutConfig=counts[1])
            step("two candidates admitted after replication")
            # Убираем узел, реально выдавший одно из пяти подтверждений первого имени.
            old=both[r["indices"][0]]
            assert services[old[0]].call("pause",seat=old[1])
            lost=time.monotonic()
            time.sleep(6)
            assert all(not s["changes"] for s in details().values())
            states=wait_pool(lambda rows: stable(rows,1,2),"first replacement")
            result["handoverSeconds"]=round(time.monotonic()-lost,1)
            first,=[pos for pos in both[8:] if states[pos]["voting"]]
            assert sum(s["voting"] for s in states.values())==8
            for name,owner in [("evgeniy",people[1]["owner"]),("boreal",people[0]["owner"])]:
                assert submit(2,name,"get")["owners"]==[owner]
            assert submit(2,"evgeniy")["owners"]==r["owners"]
            assert submit(1,"another")["state"]=="used"
            step("former owners checked while old voter offline")
            # Проверка возврата устаревшего процесса с его исходным журналом.
            assert services[old[0]].call("resume",seat=old[1])
            states=wait_pool(lambda rows: stable(rows,1,2) and rows[old].get("retiredExit"),"stale voter")
            result["retiredExit"]=True
            assert not states[old]["voting"]
            result.update(retiredReadOnly=True,oldBindingsPreserved=True)
            current=sorted((members[both.index(pos)]["key"],pos) for pos,s in states.items() if s["voting"])
            # Для нового имени оставляем ровно пять активных подписантов, включая замену.
            for _ in range(40):
                now=users[2].call("clock")
                if current[(now//60)%8][1]!=first and now%60<45:break
                time.sleep(2)
            else:raise TimeoutError("active candidate")
            pause=[pos for j,(_,pos) in enumerate(current) if j!=(now//60)%8 and pos!=first][:2]
            for i,k in pause:assert services[i].call("pause",seat=k)
            record=submit(2,"glacier")
            assert record["owners"]==[people[2]["owner"]] and record["votes"]==5 and record["newVotes"]==1,record["state"]
            for i,k in pause:assert services[i].call("resume",seat=k)
            result.update(replacementSigned=True)
            step("new voter supplied a necessary fifth signature")
            states=wait_pool(lambda rows: all(s["retired"] or (s["confirmed"]>=3 and
                        (not s["voting"] or s["reserves"]==1)) for s in rows.values()),"refill")
            # Проверяем восстановление защищённых копий при потере служебного индекса.
            i,k=first
            assert services[i].call("pause",seat=k)
            assert services[i].call("recover",seat=k)
            wait_pool(lambda rows: rows[first]["confirmed"]>=3 and rows[first]["changes"]==1,"recovered replacement")
            result.update(replacementRecovered=True,reserveRefilled=True)
            step("replacement restarted with new index")
            # Второй исходный проверяющий исчезает. Теперь замена уже входит в
            # состав, который решает судьбу следующего места.
            second=next(pos for pos in both[:8] if pos!=old)
            assert services[second[0]].call("pause",seat=second[1])
            lost=time.monotonic()
            rows=wait_pool(lambda rows: all(s["retired"] or (s["changes"]==2 and s["confirmed"]>=3)
                                            for s in rows.values()),"second replacement")
            result["nextHandoverSeconds"]=round(time.monotonic()-lost,1)
            assert sum(s["voting"] for s in rows.values())==8 and all(rows[pos]["voting"] for pos in both[8:])
            for name,owner in [("evgeniy",people[1]["owner"]),("boreal",people[0]["owner"]),
                               ("glacier",people[2]["owner"])]:
                match=submit(2,name,"get")
                assert match["owners"]==[owner] and match["votes"]==5
            result.update(changes=2,bindingsAfterSecond=3)
            step("second replacement verified, three original bindings retained")
        for _ in range(3):
            torResult=submit(0,op="get",profile="anon")
            if torResult["owners"]==r["owners"]:break
        else:raise AssertionError("Tor lookup")
        result["sameOwnerViaTor"]=True
        step("Tor and Yggdrasil agree")
        if growth:
            (out/"network-core-growth.json").write_text(json.dumps(result,indent=2))
        if ui:
            # Временные onion-адреса только что созданы. Один найденный адрес достаточен
            # для чтения, но для новой записи нужно дождаться публикации остальных.
            for attempt in range(5):
                probes=submit(0,op="probe",profile="anon")
                ready=sum(item in ("record","unknown") for item in probes)
                reasons=[v[0] for v in probes if isinstance(v,list)]
                failures={k:reasons.count(k) for k in set(reasons)}
                step(f"onion endpoints ready {ready}/{len(net.keys)}, errors {failures}")
                if ready>=net.q+1:break
                if attempt<4:time.sleep(6)
            result["reachableOnions"]=ready
            result["expected"]=r["owners"][0]
            native(out,connections[0],{k:v for k,v in config.items() if k!="candidates"},permit,result)
            check=submit(2,"aurora","get")
            assert check["votes"]==net.q and check["owners"]==[result.pop("registeredOwner")] and check["owners"]!=r["owners"]
            result["torRegistrationSeenFast"]=True
        step("verified")
    return result

def native(out,c,config,permit,result,restore_kit=None,help_request=None,linked_exchange=None):
    # Отдельный каталог для открытого состава конкретного испытания. Не меняем доверие рабочей установки.
    def system(code,timeout=60):
        return run(c,"sudo -n python3 -IB -c "+shlex.quote(intro+code),timeout)
    dst=system("""
import tempfile,shutil
from network_names import *
source=Path('/opt/altnet-browser')
assert source.resolve()==source and source.stat().st_uid==0
config="""+repr(config)+"""
client_network(config)
home=Path(tempfile.mkdtemp(prefix='.altnet-test-names.',dir='/opt'))
app=home/'app'
shutil.copytree(source,app,copy_function=os.link)
with (app/'Browser/altnet-linux/name-network.json').open('x') as f:f.write(text(config))
os.chmod(app/'Browser/altnet-linux/name-network.json',0o644)
os.chmod(home,0o755)
print(home)
""")
    assert re.fullmatch('/opt/[.]altnet-test-names[.][a-zA-Z0-9_]{8}',dst)
    try:
        private=run(c,"umask 077; mktemp -d /dev/shm/altnet-gecko-profile.XXXXXXXX")
        assert re.fullmatch('/dev/shm/altnet-gecko-profile[.][a-zA-Z0-9]{8}',private)
        try:
            guest="ubuntu-mail-recovery-guest.py" if restore_kit or help_request or linked_exchange else "ubuntu-profile-mail-guest.py"
            with c.open_sftp() as sf:
                for script in ('ubuntu-workspace.py','tor-native-ui.py','ubuntu-password-driver.py',guest):
                    sf.put(str(repo/'tests'/script),private+'/'+script)
            cmd=(f"cd {private} && env HOME={private} TMPDIR={private} XDG_CONFIG_HOME={private}/config "
                 f"XDG_CACHE_HOME={private}/cache timeout 440 xvfb-run -a -s '-screen 0 1440x1000x24' "
                 f"python3 -IBu {guest} {private} {dst}/app/altnet-browser --network"
                 +(" --snapshots" if result.get("checkpoints") else " --growth" if result.get("replacementSigned") else ""))
            i,o,e=c.exec_command(cmd,timeout=460)
            def receive():
                raw=o.readline()
                if not raw: raise RuntimeError("no response",o.channel.recv_exit_status())
                data=json.loads(raw)
                if data.get("error"):raise RuntimeError(data["phase"],data["error"],data["frames"],data.get("kind"))
                return data
            def ack(value):
                i.write((value+"\n").encode())
                i.flush()
            if restore_kit or help_request or linked_exchange:
                if linked_exchange:
                    ack(json.dumps({"linked":True}))
                    linked_exchange(receive,ack)
                elif help_request:
                    ack(json.dumps({"contacts":True}))
                    ack(json.dumps(help_request(receive())))
                else:
                    ack(json.dumps(restore_kit))
                status=receive()
                assert len(status)==4 and all(status.values()) and o.channel.recv_exit_status()==0
                result["nativeLinked" if linked_exchange else "nativeRecovery"]=status
                return
            first=receive()
            if result["automatic"]:
                assert first=={"automatic":True}
                ack("automatic")
            else:
                approval=first["grant"]
                result["registeredOwner"]=approval["owner"]
                permit(approval)
                ack("approved")
            step("native admission")
            record=receive()["match"]
            assert record==result.pop("expected")
            ack("match")
            step("native lookup")
            if result.get("replacementSigned"):
                with c.open_sftp() as sf:
                    sf.get(private+"/handover.png",str(out/"handover.png"))
            if result["automatic"]:result["registeredOwner"]=receive()["owner"]
            status=receive()
            assert len(status)==13 and all(status.values()) and o.channel.recv_exit_status()==0
            result["native"]=status
        finally:
            lab["py"](c, f"""from pathlib import Path
import os,shutil
p=Path({private!r})
assert p.resolve(strict=True)==p and p.parent==Path('/dev/shm') and p.name.startswith('altnet-gecko-profile.')
assert p.stat().st_uid==os.getuid() and not p.stat().st_mode&0o077
shutil.rmtree(p)""")
    finally:
        system(f"""from pathlib import Path
import shutil
p=Path({dst!r})
assert p.resolve(strict=True)==p and p.parent==Path('/opt') and p.name.startswith('.altnet-test-names.')
assert p.stat().st_uid==0 and not p.stat().st_mode&0o022 and (p/'app/Browser/altnet-linux/name-network.json').is_file()
shutil.rmtree(p)""")


if __name__=="__main__":
    if not __debug__ or len(sys.argv)<2 or set(sys.argv[2:])-{"--ui","--legacy","--growth","--renew","--snapshots","--archive"}:
        raise SystemExit("Нужен каталог проверки, дополнительно можно указать --ui, --growth, --renew, --snapshots, --archive или --legacy")
    out=Path(sys.argv[1]).resolve(strict=True)
    sha=json.loads((out/"manifest.json").read_text())["package"]
    assert re.fullmatch("[a-f0-9]{64}",sha)
    with tempfile.TemporaryDirectory(dir=out) as folder:
        (Path(folder)/"node-v24.13.0-linux-x64.tar.xz").hardlink_to(out/"node-v24.13.0-linux-x64.tar.xz")
        lab["prepare"](Path(folder))
        report=trial(out,sha,"--ui" in sys.argv,"--legacy" not in sys.argv,"--growth" in sys.argv,"--renew" in sys.argv,"--snapshots" in sys.argv,"--archive" in sys.argv)
    suffix="-archive" if "--archive" in sys.argv else "-snapshots" if "--snapshots" in sys.argv else "-renew" if "--renew" in sys.argv else "-legacy" if "--legacy" in sys.argv else "-growth" if "--growth" in sys.argv else ""
    (out/(("network-ui" if "--ui" in sys.argv else "network")+suffix+".json")).write_text(json.dumps(report,indent=2))
    print("ok")
