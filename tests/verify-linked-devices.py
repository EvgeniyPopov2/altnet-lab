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
import hashlib,base64,shutil
import attachment_store as store
from pathlib import Path
from contextlib import closing
store.ROOT=Path.cwd()/"opaque"
def route(q,listen):
 host,remote=ygg(q["local"]),ygg(q["peer"])
 with socket.socket(socket.AF_INET6,socket.SOCK_STREAM) as server:
  server.settimeout(65)
  server.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
  server.bind((host,17938 if listen else 0))
  if listen:
   server.listen(1)
   print(17938,flush=True)
   conn,addr=server.accept()
   assert addr[0]==remote
  else:
   server.connect((remote,17938))
   conn=server.dup()
  conn.settimeout(80)
  return conn
def distribute(q,client):
 # Synthetic fixture, two surviving data lanes of three. Never store both on one VM.
 f=q["file"]
 i=f["id"]
 size=f["size"]
 count=(size+store.CHUNK-17)//(store.CHUNK-16)
 lane=q["lane"]
 assert lane in (0,1) and 2**31<size<2**31+2**16
 assert shutil.disk_usage(".").free>1350*1024**2
 owner=str(lane+5)*64
 source=store.peer_key(q["owner"],q["source"])
 target=store.peer_key(f["target"],f["dev"])
 ttl=int(time.time())+600
 width=store.width_of(3)
 with closing(store.database("fast",owner)) as db,route(q,lane==1) as conn,conn.makefile("rb") as stream:
  digest=hashlib.sha256(f["header"].encode())
  other=digest.copy()
  parity=digest.copy()
  with db:
   db.execute("INSERT INTO copies VALUES(?,?,?,?,?,?,?,0)",(i,source,target,f["header"],ttl,width*count,""))
   for pos in range(0,count,8):
    n=min(8,count-pos)
    if lane:
     packed=stream.read(n*width)
     assert len(packed)==n*width
    else:
     reply=client(dict(op="generate",pos=pos))
     assert reply["ok"]
     buf=base64.b64decode(reply["data"],validate=True)
     pieces=[store.split_block(buf[j*store.CHUNK:(j+1)*store.CHUNK]) for j in range(n)]
     packed=b"".join(row[0] for row in pieces)
     rest=b"".join(row[1] for row in pieces)
     other.update(rest)
     parity.update(b"".join(row[2] for row in pieces))
     conn.sendall(rest)
    digest.update(packed)
    for j in range(n):
     piece=packed[j*width:(j+1)*width]
     db.execute("INSERT INTO sealed VALUES(?,?,?)",(i,pos+j,piece))
     db.execute("INSERT INTO checksums VALUES(?,?,?)",(i,pos+j,hashlib.sha256(piece).digest()))
   if not lane:conn.sendall(digest.digest()+other.digest()+parity.digest())
   hashes=[digest.hexdigest(),other.hexdigest(),parity.hexdigest()] if not lane else [stream.read(32).hex() for _ in range(3)]
   assert all(len(h)==64 for h in hashes) and hashes[lane]==digest.hexdigest()
   assert db.execute("SELECT COUNT(*) FROM sealed WHERE id=?",(i,)).fetchone()[0]==count
   db.execute("UPDATE copies SET digest=?,complete=1 WHERE id=?",(digest.hexdigest(),i))
   # Only the read path is exercised, no repair plan or third holder is installed.
   db.execute("INSERT INTO tickets(id,source,record,lane,expires) VALUES(?,?,?,?,?)",
    (i,source,json.dumps({"plan":{"hashes":hashes}}),lane,ttl))
 return dict(ok=True,data=width*count)
def fetch(q,client):
 f=q["file"]
 who=store.peer_key(q["owner"],q["reader"])
 if q["op"]=="serveRange":
  def load(ask,peer=who):
   return store.serve("fast",str(q["lane"]+5)*64,peer,ask)
  with route(q,True) as conn:
   ask=json.loads(conn.makefile("rb").readline(2048))
   assert ask["id"]==f["id"] and ask["part"]==q["pos"]
   lookup={k:v for k,v in ask.items() if k!="part"}
   assert json.loads(load(lookup))==dict(lane=q["lane"],lanes=3)
   for invalid,peer in ((ask,"9"*64),(dict(ask,id="9"*64),who),(dict(ask,mode="index"),who)):
    try:load(invalid,peer)
    except ValueError:pass
    else:raise AssertionError()
   data=load(ask)
   assert len(data)==store.width_of(3)
   conn.sendall(data)
  return dict(ok=True,data=True)
 grant=client(dict(op="readGrant",id=f["id"]))
 assert grant["ok"]
 ask=dict(mode="forward",id=f["id"],part=q["pos"],grant=grant["data"])
 halves=[]
 for peer in q["hosts"]:
  with route(dict(q,peer=peer),False) as conn:
   conn.sendall(json.dumps(ask).encode()+b"\n")
   part=conn.makefile("rb").read(store.width_of(3))
   assert len(part)==store.width_of(3)
   halves.append(base64.b64encode(part).decode())
 return client(dict(op="consume",id=f["id"],pos=q["pos"],a=halves[0],b=halves[1]))
def video(q,client):
 import struct
 f=q["file"]
 i=f["id"]
 total=(f["size"]+196607)//196608
 wire=f["size"]+16*total
 assert wire<20*1024**2
 base=dict(id=i,issuer=q["owner"],device=q["source"],profile="fast",owner="6"*64)
 if q["op"]=="deposit":
  with route(q,False) as conn:
   for pos in range(0,total,8):
    result=client(dict(op="generate",pos=pos))
    assert result["ok"]
    conn.sendall(base64.b64decode(result["data"],validate=True))
  return dict(ok=True,data=wire)
 if q["op"]=="keep":
  with route(q,True) as conn:
   received=conn.makefile("rb").read(wire)
   assert len(received)==wire
  digest=hashlib.sha256(f["header"].encode()+received).hexdigest()
  assert store.local(dict(base,action="keep",target=store.peer_key(f["target"],f["dev"]),until=int(time.time())+600,
                          header=f["header"],size=wire,digest=digest),b"")==b"0"
  for pos in range(0,total,8):
   assert store.local(dict(base,action="seal",part=pos),received[store.CHUNK*pos:store.CHUNK*(pos+8)])==b"ok"
  return dict(ok=True,data=wire)
 if q["op"]=="serveVideo":
  peer=store.peer_key(q["owner"],q["reader"])
  with route(q,True) as conn,conn.makefile("rb") as stream:
   for _ in range(total+1):
    raw=stream.readline(2048)
    if not raw:break
    ask=json.loads(raw)
    assert ask["id"]==i and ask["mode"]=="forward" and "grant" in ask
    part=store.serve("fast",base["owner"],peer,ask)
    conn.sendall(part)
  return dict(ok=True,data=True)
 grant=client(dict(op="readGrant",id=i))
 assert grant["ok"]
 pos=0
 seen=[]
 with route(q,False) as conn,conn.makefile("rb") as stream:
  while True:
   assert 0<=pos<total and pos not in seen
   seen.append(pos)
   conn.sendall(json.dumps(dict(mode="forward",id=i,part=pos,grant=grant["data"])).encode()+b"\n")
   block=stream.read(min(store.CHUNK,wire-pos*store.CHUNK))
   result=client(dict(op="videoBlock",id=i,pos=pos,block=base64.b64encode(block).decode()))
   assert result["ok"]
   if "next" not in result["data"]:break
   pos=result["data"]["next"]
 assert len(seen)<total
 checked=[]
 path='/opt/altnet-browser/Browser/altnet-linux/document_cdr.py'
 with subprocess.Popen([sys.executable,"-IBu",path,"--stream"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
      env={**os.environ,"HOME":os.getcwd(),"TMPDIR":os.getcwd()}) as p:
  def step(data,payload=b""):
   p.stdin.write(json.dumps(data).encode()+b"\n"+payload)
   p.stdin.flush()
   binary,n=struct.unpack(">BI",p.stdout.read(5))
   buf=p.stdout.read(n)
   return buf if binary else json.loads(buf)
  try:
   assert step(dict(kind="clip",receive=False,size=1))["ok"]
   for index,encoded in enumerate(result["data"]["checked"]):
    chunk=base64.b64decode(encoded)
    assert len(chunk)<8*196608 and step(dict(n=len(chunk)),chunk)["ok"]
    if q.get("mode")=="mkv" and index==1:
     length=step(dict(phase="poll",text=True))["size"]
     data=step(dict(phase="read"))
     assert len(data)==length and "Эфир AltNet" in data.decode() and b"<i>" not in data
     checked.append(dict(subtitles=True))
     continue
    length=step(dict(phase="poll"))["size"]
    data=step(dict(phase="read"))
    assert len(data)==length and data.startswith(b"\x1aE\xdf\xa3")
    decoded=subprocess.check_output(["ffprobe","-v","error","-count_frames","-show_entries",
         "stream=codec_type,width,height,nb_read_frames","-of","json","pipe:0"],input=data,timeout=30)
    frames={s["codec_type"]:int(s["nb_read_frames"]) for s in json.loads(decoded)["streams"]}
    assert frames["audio"]>0
    if q.get("mode")=="mp3":assert "video" not in frames
    else:assert frames["video"]>0
    if q.get("mode")=="mkv":
     rows=json.loads(decoded)["streams"]
     assert rows[0]["width"]==3840 and rows[0]["height"]==2160 and len(rows)==3
     assert all(x["codec_type"]=="audio" and int(x["nb_read_frames"])>0 for x in rows[1:])
     frames.update(height=2160,width=3840,audioTracks=2)
    checked.append(frames)
  finally:p.terminate()
 assert len(checked)==2 and not store.ROOT.exists()
 return dict(ok=True,data=dict(ranges=seen,total=total,decoded=checked))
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
  elif op in ("deposit","keep","serveVideo","play"):result=video(q,client)
  elif op=="split":result=distribute(q,client)
  elif op in ("serveRange","getRange"):result=fetch(q,client)
  else:result=client(q)
  print(json.dumps(result),flush=True)
 proc.stdin.close()
 assert proc.wait(timeout=15)==0
"""

def check_cinema(cmd,transfer):
    for i in range(3):
        assert cmd(i,"cinemaOn",enabled=i!=2)
    assert cmd(0,"cinemaWatch",at=47)
    for j in (1,2):
        transfer(0,j)
        transfer(j,0)
        transfer(0,j)
    assert cmd(1,"cinemaRead",reopen=True)==[47]
    assert cmd(2,"cinemaRead")==[]
    assert cmd(2,"cinemaOn",enabled=True)
    transfer(2,0)
    transfer(0,2)
    assert cmd(2,"cinemaRead",reopen=True)==[47]
    assert cmd(2,"cinemaWatch",at=12)
    transfer(2,0)
    assert cmd(0,"cinemaRead")==[12]
    assert cmd(2,"cinemaWatch",at=None)
    transfer(2,0)
    assert cmd(0,"cinemaRead")==[]
    for i in range(3):
        assert cmd(i,"cinemaOn",enabled=False)
        assert cmd(i,"cinemaRead")==[]
    empty=["",0,0,False]
    assert cmd(0,"journal",seed=True,stars=5)==["Test list",1,5,True]
    for i in (0,1):
        cmd(i,"journal",enabled=True)
    for j in (1,2):
        transfer(0,j)
        transfer(j,0)
        transfer(0,j)
    assert cmd(1,"journal",reopen=True)==["Test list",1,5,False]
    assert cmd(2,"journal")==empty
    cmd(2,"journal",enabled=True)
    transfer(2,0)
    transfer(0,2)
    assert cmd(2,"journal",reopen=True)==["Test list",1,5,False]
    assert cmd(1,"journal",rename=True,stars=4)==["Weekend",1,4,False]
    transfer(1,0)
    transfer(1,2)
    transfer(2,1)
    transfer(1,2)
    assert cmd(0,"journal")==["Weekend",1,4,True]
    assert cmd(2,"journal")==["Weekend",1,4,False]
    assert cmd(2,"journal",remove=True,stars=0)==empty
    for j in (0,1):
        transfer(2,j)
        assert cmd(j,"journal",reopen=True)==empty
    return dict(resumeSeconds=47,consentRequired=True,reopen=True,seekBackSeconds=12,forgotten=True,
                journal=dict(initialImport=True,privateTextExcluded=True,renamed=True,ratingChanged=True,removed=True))


def main(out,big=False,video=False,mode="test",cinema=False):
    assert mode in ("test","mkv","mp3")
    assert not (big and video) and not (cinema and (big or video))
    manifest=json.loads((out/"manifest.json").read_text())
    report=out/("cinema-ygg.json" if cinema else mode+"-ygg.json" if mode!="test" else "video-ygg.json" if video else "linked-ygg.json")
    assert __debug__ and not report.exists()
    with tempfile.TemporaryDirectory(dir=out) as d:
        path=Path(d)
        (path/"node-v24.13.0-linux-x64.tar.xz").hardlink_to(out/"node-v24.13.0-linux-x64.tar.xz")
        test["lab"]["prepare"](path)
    checks={}
    with ExitStack() as stack:
        nodes=(1,2,3)
        connections=[stack.enter_context(closing(test["ssh"](i))) for i in nodes]
        check_hosts=runpy.run_path(str(Path(__file__).with_name("story-lab-hosts.py")))["check_story_hosts"]
        check_hosts(run,nodes,connections,manifest["package"])
        homes=[]
        ips=[]
        for c in connections:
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
        if cinema:
            checks["cinema"]=check_cinema(cmd,transfer)
        else:
            for i in range(3):assert cmd(i,"write")
            if video:
                movie=out/{"test":"fixture/test.film","mkv":"media-fixture1/mkv.film","mp3":"media-fixture3/mp3.film"}[mode]
                assert movie.is_file() and not movie.is_symlink() and movie.stat().st_size<16*1024**2
                with connections[0].open_sftp() as files:files.put(str(movie),homes[0]+"/test.film")
            if big or video:obj=cmd(0,"prepare",video=video)
            for _ in range(5):
                for i,j in [(0,1),(1,0),(0,2),(2,0),(1,2),(2,1)]:transfer(i,j)
            for i in range(3):assert cmd(i,"restart",big=big or video,video=video)==identity[i]
            checks["threeWayChatMailDraftSettingsAndSignIns"]=True
            checks["unlockAndIsolation"]=True
            checks["allThreePinWrongCorrectFullLock"]=True
            checks["allThreeChannelsTwoPartsDigestFailClosed"]=True
            if video:
                data=dict(file=obj,owner=identity[0]["id"],source=identity[0]["device"],reader=identity[2]["device"])
                agents[1].send(dict(op="keep",local=ips[1],peer=ips[0],**data))
                assert agents[1].read()==17938
                size=cmd(0,"deposit",local=ips[0],peer=ips[1],**data)
                assert size==expect(agents[1].read(),1,"keep")
                agents[1].send(dict(op="serveVideo",local=ips[1],peer=ips[2],**data))
                assert agents[1].read()==17938
                checks["video"]=cmd(2,"play",local=ips[2],peer=ips[1],mode=mode,**data)
                assert expect(agents[1].read(),1,"serveVideo")
                print("Checked video",checks["video"],flush=True)
            for i,agent in enumerate(agents):agent.send(dict(op="scan",index=i+1))
            for i,agent in enumerate(agents):assert expect(agent.read(),i,"scan")
            checks["installedCdrAndClamAVAllThree"]=True
            checks["personalShelfThreeWayAfterLockAndScan"]=True
            if big:
                print("Preparing two surviving lanes",flush=True)
                data=dict(file=obj,owner=identity[0]["id"],source=identity[0]["device"],reader=identity[2]["device"])
                for agent in agents:agent.stdout.channel.settimeout(650)
                agents[1].send(dict(op="split",lane=1,local=ips[1],peer=ips[0],**data))
                assert agents[1].read()==17938
                size=cmd(0,"split",lane=0,local=ips[0],peer=ips[1],**data)
                assert size==expect(agents[1].read(),1,"split") and size>1024**3
                checks["bytesPerSurvivingHolder"]=size
                checks["encryptedSourceBytes"]=obj["size"]
                print("Both lanes stored",size,flush=True)
                last=(obj["size"]-1)//196608
                blocks=[]
                for pos in (0,last,last//2,1):
                    for i in (0,1):
                        agents[i].send(dict(op="serveRange",lane=i,local=ips[i],peer=ips[2],pos=pos,**data))
                        assert agents[i].read()==17938
                    read=cmd(2,"getRange",local=ips[2],hosts=ips[:2],pos=pos,**data)
                    assert read==min(196608,obj["size"]-pos*196608)
                    for i in (0,1):assert expect(agents[i].read(),i,"serveRange")
                    blocks.append([pos,read])
                checks["verifiedRandomAccess"]=blocks
                checks["wrongReaderIdEnumerationAndTamperingRejected"]=True
            for i in range(3):assert cmd(i,"albumEnable")
            for _ in range(6):
                for i,j in [(0,1),(1,0),(0,2),(2,0),(1,2),(2,1)]:transfer(i,j)
            for i,agent in enumerate(agents):agent.send(dict(op="albumScan",index=i+1))
            for i,agent in enumerate(agents):assert expect(agent.read(),i,"albumScan")
            checks["pinnedArchivesAfterLockIsolatedAndScanned"]=True
            assert cmd(0,"albumRemove")
            for i in (1,2):
                transfer(0,i)
                assert cmd(i,"albumGone",by=identity[0]["device"])
            checks["archiveRemovedOnTwoMirrors"]=True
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
                                      synthetic=True,vmByParticipant=nodes,checks=checks),indent=2))
    print(checks)

if __name__=="__main__":
    mode=next((x for x in ("mkv","mp3") if "--"+x in sys.argv[2:]),"test")
    main(Path(sys.argv[1]).resolve(strict=True),"--large" in sys.argv[2:],mode!="test" or "--video" in sys.argv[2:],mode,"--cinema" in sys.argv[2:])
