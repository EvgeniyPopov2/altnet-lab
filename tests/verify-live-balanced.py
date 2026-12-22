"""Пять ролей на трёх ВМ. Два изолированных зрителя Yggdrasil, без выхода через Tor."""
from contextlib import ExitStack, closing
import json
from pathlib import Path
import re
import runpy
import time

wan=runpy.run_path(str(Path(__file__).with_name("verify-live-wan.py")))
lab,run,check=wan["lab"],wan["run"],wan["check_reply"]

# Привилегии требуются для создания TUN только внутри нового сетевого
# пространства. Единственный выход оттуда подключается к локальному
# закреплённому пиру. Файлы клиента и декодеры читаются после сброса прав.
isolate=r'''
import ctypes,json,os,re,socket,subprocess,sys,threading,time
from pathlib import Path
os.umask(0o077)
uid,gid=int(os.environ["SUDO_UID"]),int(os.environ["SUDO_GID"])
assert uid>0 and gid>0 and os.geteuid()==0
dest=Path("/run/yggdrasil/altnet-loopback.uri").read_text().strip()
pin=re.fullmatch(r"tls://127\.0\.0\.1:17910\?key=([0-9a-f]{64})",dest)
assert pin
outside=socket.socket()
libc=ctypes.CDLL(None,use_errno=True)
assert libc.unshare(0x40000000)==0
subprocess.run(["/usr/sbin/ip","link","set","lo","up"],check=True)
# У обоих зрителей 55 мс на каждое направление. На интерфейсах ВМ
# и у трёх работающих служб Yggdrasil ничего не меняется.
subprocess.run(["/usr/sbin/tc","qdisc","add","dev","lo","root","netem","delay","55ms"],check=True)
inside=socket.create_server(("127.0.0.1",0))
ygg="/usr/sbin/yggdrasil"
conf=json.loads(subprocess.check_output([ygg,"-genconf","-json"],stderr=subprocess.DEVNULL))
conf.update(IfName="tun0",AdminListen="none",Listen=[],MulticastInterfaces=[],InterfacePeers={},
            NodeInfoPrivacy=True,IfMTU=1400,Peers=["tls://127.0.0.1:%d?key=%s"%(inside.getsockname()[1],pin[1])])
def terminate_with_parent():
    if libc.prctl(1,9,0,0,0)!=0 or os.getppid()==1:os._exit(1)
proc=subprocess.Popen([ygg,"-useconf"],stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,
                      stderr=subprocess.DEVNULL,preexec_fn=terminate_with_parent,cwd="/")
proc.stdin.write(json.dumps(conf).encode())
proc.stdin.close()
del conf
# Привилегированный процесс только дожидается выхода участника и
# завершает собственный Yggdrasil. При exec с файловыми capabilities
# ядро может сбросить сигнал смерти родителя.
child=os.fork()
if child:
    inside.close()
    outside.close()
    try:
        _,status=os.waitpid(child,0)
    finally:
        proc.terminate()
        try:proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    os._exit(0 if status==0 else 1)
os.setgroups([])
os.setresgid(gid,gid,gid)
os.setresuid(uid,uid,uid)
assert os.geteuid()==uid and os.getegid()==gid
outside.settimeout(8)
outside.connect(("127.0.0.1",17910))
outside.settimeout(None)
inside.settimeout(12)
wire,_=inside.accept()
inside.close()
def pump(src,dst):
    try:
        while packet:=src.recv(65536):
            dst.sendall(packet)
    finally:
        dst.shutdown(socket.SHUT_WR)
for pair in ((outside,wire),(wire,outside)):
    threading.Thread(target=pump,args=pair,daemon=True).start()
for i in range(60):
    if Path("/sys/class/net/tun0").is_dir():
        net=json.loads(subprocess.check_output(["/usr/sbin/ip","-6","-j","address","show","dev","tun0"]))
        if any(a["scope"]=="global" and not a.get("tentative") for a in net[0]["addr_info"]):break
    time.sleep(.25)
else:raise TimeoutError()
'''

def verify(folder,manifest,ssh,delay_ms=55):
    assert __debug__ and type(delay_ms) is int and 0<=delay_ms<=150
    assert not (folder/"balanced-local.json").exists()
    with ExitStack() as stack:
        agents=[]
        group=[]
        for i,n in enumerate([1,2,3,2,3]):
            c=stack.enter_context(closing(ssh(n)))
            assert run(c,"hostname;cat /opt/altnet-browser/BUILD-SHA256").splitlines()==["node"+str(n),manifest["package"]]
            home=run(c,"umask 077; mktemp -d /dev/shm/altnet-names.XXXXXXXX")
            assert re.fullmatch('/dev/shm/altnet-names[.][a-zA-Z0-9]{8}',home)
            stack.callback(lab["cleanup"],c,home)
            script=(isolate.replace('"55ms"',f'"{delay_ms}ms"') if i>=3 else "")+wan["source"]
            a=lab["Agent"](stack,c,home,script,privileged=i>=3)
            group.append(check(a.call("init",role=["Host","Relay","Relay","Viewer","Viewer"][i])))
            agents.append(a)
        for k in ("id","address","device","certificate"):
            assert len({v[k] for v in group})==5
        print("five identities",flush=True)
        for i,a in enumerate(agents):
            loaded=check(a.call("start",group=group if i<3 else group[:3]))
            assert loaded==[manifest["entries"]["Browser/altnet-linux/"+f] for f in ("air_relay.py","air_live.py")]
        print("all started",flush=True)
        # Два этапа подготовки и 4 ступени качества могут занять больше
        # 18 с. Сохраняем полную трассу первых секунд, без выбора удачного окна.
        time.sleep(30)
        before=check(agents[0].call("tree",direct=False))
        for a in agents[3:]:a.send(dict(op="screen",seconds=30))
        reports=[check(a.read()) for a in agents[3:]]
        after=check(agents[0].call("tree",direct=False))
        for index,a in enumerate(agents,1):
            trace=check(a.call("trace"))
            (folder/f"node{index}.json").write_text(json.dumps(trace))
        for a in agents[1:3]:
            assert check(a.call("sealed"))
        print(reports,flush=True)
        stable=all(wan["viewer"]["stable_hd"](r) for r in reports)
        result=dict(package=manifest["package"],synthetic=True,overlay="Yggdrasil",entry="local",
                    delayMsPerDirection=delay_ms,relayOnly=True,before=before,after=after,reports=reports,stableHD=stable)
    (folder/"balanced-local.json").write_text(json.dumps(result,indent=2))
    print("steady HD",stable)
    assert stable, "HD or audio continuity below target"
