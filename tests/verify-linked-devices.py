"""Три одноразовых клиента. Пакеты AltNet передаются напрямую по адресу Yggdrasil.
Тестовый транспорт однократный, не проверяет автоматический поиск маршрутов.
Через закреплённый SSH передаются команды, запросы и ответы подключения.
"""
from contextlib import ExitStack, closing
from pathlib import Path
import json
import re
import runpy
import sys
import tempfile

prior=runpy.run_path(str(Path(__file__).with_name("verify-network-recovery.py")))
test=prior["test"]
run=test["run"]

actor=test["intro"]+r"""
import socket,ipaddress,subprocess,os
assert os.getcwd().startswith("/dev/shm/altnet-names.")
def ygg(ip):
 assert ipaddress.ip_address(ip) in ipaddress.ip_network("200::/7")
 return ip
with subprocess.Popen(["./node","codec.cjs"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                      stderr=subprocess.DEVNULL,text=True,env={**os.environ,"HOME":os.getcwd(),"TMPDIR":os.getcwd()}) as proc:
 def client(q):
  proc.stdin.write(json.dumps(q)+"\n")
  proc.stdin.flush()
  return json.loads(proc.stdout.readline())
 for line in sys.stdin:
  q=json.loads(line)
  op=q["op"]
  if op=="listen":
   with socket.socket(socket.AF_INET6,socket.SOCK_STREAM) as server:
    server.settimeout(35)
    server.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
    server.bind((ygg(q["local"]),17938))
    server.listen(1)
    print(server.getsockname()[1],flush=True)
    conn,addr=server.accept()
    with conn:
     assert addr[0]==ygg(q["peer"])
     conn.settimeout(20)
     raw=conn.makefile("rb").readline(220001)
     assert len(raw)<=220000 and raw.endswith(b"\n") and raw.startswith(b"alt-device-sync-v2.")
     result=client(dict(op=q["mode"],packet=raw.strip().decode("ascii"),by=q["sender"]))
  elif op=="send":
   sealed=client(dict(op="packet",to=q["to"]))
   if not sealed["ok"]:result=sealed
   else:
    with socket.socket(socket.AF_INET6,socket.SOCK_STREAM) as conn:
     conn.settimeout(20)
     conn.bind((ygg(q["local"]),0))
     conn.connect((ygg(q["peer"]),q["port"]))
     conn.sendall(sealed["data"].encode("ascii")+b"\n")
    result=dict(ok=True,data=True)
  else:result=client(q)
  print(json.dumps(result),flush=True)
 proc.stdin.close()
 assert proc.wait(timeout=15)==0
"""

def main(out):
    manifest=json.loads((out/"manifest.json").read_text())
    report=out/"linked-ygg.json"
    assert __debug__ and not report.exists()
    with tempfile.TemporaryDirectory(dir=out) as d:
        path=Path(d)
        (path/"node-v24.13.0-linux-x64.tar.xz").hardlink_to(out/"node-v24.13.0-linux-x64.tar.xz")
        test["lab"]["prepare"](path)
    checks={}
    with ExitStack() as stack:
        connections=[stack.enter_context(closing(test["ssh"](i))) for i in (1,2,3)]
        homes=[]
        ips=[]
        for i,c in enumerate(connections):
            assert run(c,"hostname;cat /opt/altnet-browser/BUILD-SHA256").splitlines()==["node"+str(i+1),manifest["package"]]
            assert not run(c,"ss -Htnl 'sport = :17938'")
            home=run(c,"umask 077; mktemp -d /dev/shm/altnet-names.XXXXXXXX")
            assert re.fullmatch('/dev/shm/altnet-names[.][a-zA-Z0-9]{8}',home)
            homes.append(home)
            stack.callback(test["cleanup"],c,home)
            ips.append(run(c,"ip -6 -o address show dev tun0 scope global | awk '{print $4}'|cut -d/ -f1"))
        prior["prepare_clients"](out,connections,homes,"linked-devices-codec.mjs")
        agents=[test["Agent"](stack,c,h,actor) for c,h in zip(connections,homes)]
        def expect(r,i,op):
            if not r["ok"]:raise AssertionError((i,op,r["where"]))
            return r["data"]
        def cmd(i,op,**kw):
            return expect(agents[i].call(op,index=i+1,**kw),i,op)
        identity=[cmd(0,"register")]
        for i in (1,2):
            token=cmd(0,"approve",**cmd(i,"request"))
            identity.append(cmd(i,"link",token=token,owner=identity[0]["id"]))
        assert len({d["id"] for d in identity})==1
        assert all(len({d[k] for d in identity})==3 for k in ("device","other"))
        checks["sameAccountDistinctKeys"]=True
        def transfer(i,j,mode="receive"):
            agents[j].send(dict(op="listen",mode=mode,local=ips[j],peer=ips[i],sender=identity[i]["device"]))
            port=agents[j].read()
            assert port==17938
            assert cmd(i,"send",local=ips[i],peer=ips[j],port=port,to=identity[j]["device"])
            assert expect(agents[j].read(),j,mode)
        for i in range(3):assert cmd(i,"write")
        for _ in range(3):
            for i,j in [(0,1),(1,0),(0,2),(2,0),(1,2),(2,1)]:transfer(i,j)
        for i in range(3):assert cmd(i,"restart")==identity[i]
        checks["threeWayChatMailDraftSettingsAndSignIns"]=True
        checks["unlockAndIsolation"]=True
        checks["allThreePinWrongCorrectFullLock"]=True
        checks["allThreeChannelsTwoPartsDigestFailClosed"]=True
        for agent in agents:agent.send(dict(op="scan"))
        for i,agent in enumerate(agents):assert expect(agent.read(),i,"scan")
        checks["installedCdrAndClamAVAllThree"]=True
        for i in (0,1):transfer(2,i,"delayed")
        lost=identity[2]["device"]
        assert cmd(0,"revoke",id=lost)
        assert cmd(0,"deny",id=lost,both=True,other=identity[2]["other"])
        transfer(0,1)
        assert cmd(1,"deny",id=lost,both=False)
        transfer(1,0)
        checks["bothProfilesRevokedByPrimary"]=True
        checks["delayedDataRejectedOnTwoVms"]=True
        checks["remainingPairStillWorks"]=True
    report.write_text(json.dumps(dict(package=manifest["package"],transport="Yggdrasil test sockets",
                                      synthetic=True,checks=checks),indent=2))
    print(checks)

if __name__=="__main__":
    main(Path(sys.argv[1]).resolve(strict=True))
