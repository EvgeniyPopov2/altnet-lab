"""Перенос 257 тестовых имён с node1 на новые службы node2 и node3 по Yggdrasil."""
import json
import re
import runpy
import sys
import tempfile
from contextlib import ExitStack, closing
from pathlib import Path

harness = runpy.run_path(str(Path(__file__).with_name("verify-network-names.py")))
lab, Agent = harness["lab"], harness["Agent"]

# Отдельные одноразовые ключи. Поля onion нужны формату карточки, соединений
# через них в этом тесте нет. Невостребованные порты удерживаем без listen.
common = harness["intro"] + r"""
import asyncio, socket
from pathlib import Path
from name_witness import Witness, initialize, service_network, serve, snapshot_hash
from network_names import Network, Transport, hashed, text, name_hash, transition, signed, HANDOVER, ROTATED
from contact_air import mesh_address
host=mesh_address()[1]
sockets=[]
def create(i):
 sock=socket.socket(socket.AF_INET6)
 # Порт стенда разрешён для Yggdrasil. После завершения предыдущего
 # прогона могут оставаться закрывающиеся соединения TIME_WAIT.
 if i==8:sock.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
 sock.bind((host,17938 if i==8 else 0))
 sockets.append(sock)
 return dict(**initialize(Path.cwd()/str(i)),host=host,port=sock.getsockname()[1],
             onion="a"*55+chr(97+i)+".onion")
def send(obj):print(text(obj),flush=True)
pairs={name_hash("bulk"+str(i)):hashed("owner"+str(i)) for i in range(257)}
"""

# Формируем воспроизводимую нагрузку в изолированном журнале, без регистрации
# сотен пользователей и без изменения квот установленной службы.
producer = common + r"""
rows=[create(i) for i in range(9)]
send({"ready":True})
external=json.loads(sys.stdin.readline())
config=dict(version=3,period=60,members=rows[:8],candidates=rows[8:]+external)
net=Network(config)
source=Path.cwd()/"8"
with_keys=[Witness(Path.cwd()/str(i),Network(config)) for i in range(8)]
signers={w.key:w.signer for w in with_keys}
for w in with_keys:w.close()
w=Witness(source,net)
for key in net.keys[:5]:
 batch=[]
 for seq,(name,owner) in enumerate(pairs.items(),1):
  value=dict(net=net.view,witness=key,name=name,owner=owner,until=0,seq=seq,epoch=7)
  batch.append([seq,signed(signers[key],ROTATED,value)])
  if len(batch)==12:
   w.absorb(key,batch)
   batch=[]
 if batch:w.absorb(key,batch)
snapshot,records=w.checkpoint()
assert len(records)==len(pairs) and snapshot==snapshot_hash(records)
old=net.keys[-1]
change=transition(net.view,old,rows[-1],snapshot)
signatures=[signed(signers[k],HANDOVER,dict(witness=k,change=change)) for k in net.keys[:5]]
w.install(dict(old=old,row=rows[-1],snapshot=snapshot,signatures=signatures))
w.close()
async def main():
 sockets[-1].close()
 task=asyncio.create_task(serve(source,Network(config)))
 try:
  await asyncio.sleep(.8)
  if task.done():await task
  send(dict(config=net.publication(),peer=rows[-1]["key"]))
  await asyncio.get_running_loop().run_in_executor(None,sys.stdin.readline)
 finally:
  task.cancel()
  await asyncio.gather(task,return_exceptions=True)
asyncio.run(main())
"""

consumer = common + r"""
rows=[create(start+i) for i in range(4)]
send(rows)
class Meter(Transport):
 requests=amount=0
 async def fetch(self,row,request):
  assert request["op"]=="receipts" and row["host"]!=host
  reply=await super().fetch(row,request)
  self.requests+=1
  self.amount+=len(text(request))+len(text(reply))+2
  return reply
async def run(req):
 index=req["index"]
 row=rows[index]
 path=Path.cwd()/str(start+index)
 config=dict(req["config"],candidates=[row])
 net=service_network(config)
 w=Witness(path,net)
 route=Meter(net,"fast",path)
 route.compact=req["compact"]
 try:
  begin=time.perf_counter()
  await w.catch_up(route,req["peer"],net.bootstrap[net.root])
  elapsed=round((time.perf_counter()-begin)*1000,2)
  assert len(w.saved)==257 and all(w.saved[n][0]==owner for n,owner in pairs.items())
 finally:w.close()
 restored=Witness(path,service_network(config))
 try:
  assert restored.net.view==net.view and restored.saved==w.saved
  assert all(len(restored.answer(n))==5 for n in pairs)
 finally:restored.close()
 send(dict(compact=route.compact,ms=elapsed,requests=route.requests,bytes=route.amount,names=257,reopened=True))
for line in sys.stdin:
 asyncio.run(run(json.loads(line)))
"""


def trial(package):
    with ExitStack() as stack:
        agents = []
        for n in (1, 2, 3):
            c = stack.enter_context(closing(harness["ssh"](n)))
            run = harness["run"]
            assert run(c, "hostname; cat /opt/altnet-browser/BUILD-SHA256").splitlines() == ["node"+str(n), package]
            home = run(c, "umask 077; mktemp -d /dev/shm/altnet-names.XXXXXXXX")
            assert re.fullmatch('/dev/shm/altnet-names[.][a-zA-Z0-9]{8}', home)
            stack.callback(harness["cleanup"], c, home)
            code = producer if n == 1 else "start="+str(9+4*(n-2))+"\n"+consumer
            agents.append(Agent(stack, c, home, code))
        source, *peers = agents
        assert source.read() == {"ready": True}
        source.send([row for a in peers for row in a.read()])
        info = source.read()
        samples = []
        for i in range(4):
            for vm, peer in enumerate(peers, 2):
                compact = (i in (1, 2)) == (vm == 2)
                peer.send(dict(info, index=i, compact=compact))
                item = peer.read()
                assert item["names"] == 257 and item["reopened"] and item["compact"] == compact
                assert item["requests"] == (9 if compact else 65)
                samples.append(dict(item, vm=vm))
                print(vm, item, flush=True)
        return samples


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 2:
        raise SystemExit("Нужен каталог проверки трёх ВМ")
    out = Path(sys.argv[1]).resolve(strict=True)
    package = json.loads((out/"manifest.json").read_text())["package"]
    assert re.fullmatch("[a-f0-9]{64}", package)
    with tempfile.TemporaryDirectory(dir=out) as folder:
        node = "node-v24.13.0-linux-x64.tar.xz"
        (Path(folder)/node).hardlink_to(out/node)
        lab["prepare"](Path(folder))
        samples = trial(package)
    (out/"bulk.json").write_text(json.dumps(dict(package=package,samples=samples),indent=2))
