"""Exercise the actual contact-sync TLS protocol on three isolated Yggdrasil endpoints."""
import base64
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import runpy
import secrets
import shlex
import sys

import paramiko

HERE=Path(__file__).resolve().parent
REPO=HERE.parent


class Node:
    def __init__(self, ssh, name, testid):
        self.ssh,self.name=ssh,name
        self.root="/dev/shm/altnet-reputation-"+testid+"-"+name
        assert self.root.startswith("/dev/shm/altnet-reputation-") and ".." not in self.root
        self.proc=None
        self.sftp=paramiko.SFTPClient.from_transport(ssh.transport)
        self.sftp.mkdir(self.root,mode=0o700)
        for src,target in ((REPO/"browser/tor-browser/linux/contact_sync.py","contact_sync.py"),
                           (HERE/"reputation-wire-worker.py","worker.py")):
            self.sftp.put(str(src),self.root+"/"+target)
            self.sftp.chmod(self.root+"/"+target,0o600)
        argv=["openssl","req","-x509","-newkey","rsa:2048","-nodes","-subj","/CN=altnet-test",
              "-keyout",self.root+"/key","-out",self.root+"/cert","-days","1"]
        self.command(argv)
        cert=self.command(["openssl","x509","-in",self.root+"/cert","-outform","DER"],binary=True)
        self.pin=hashlib.sha256(cert).hexdigest()
        data=json.loads(self.command(["ip","-j","-6","addr","show","dev","tun0"]))
        addresses=[a["local"] for device in data for a in device["addr_info"]
                   if ipaddress.IPv6Address(a["local"]) in ipaddress.IPv6Network("200::/8")]
        assert len(addresses)==1
        self.address=addresses[0]
        self.storage=secrets.token_hex(32)
        self.device=secrets.token_hex(32)
        self.identity=secrets.token_hex(32)

    def command(self, args, binary=False):
        _,out,err=self.ssh.exec_command(shlex.join(args),timeout=30)
        result=out.read()
        errors=err.read()
        if out.channel.recv_exit_status():
            raise RuntimeError(self.name+" "+errors.decode(errors="replace")[-800:])
        return result if binary else result.decode()

    def snapshot(self):
        source = """import hashlib,json,os,pathlib,subprocess
p=pathlib.Path('/home/vagrant/.local/share/altnet')
h=hashlib.sha256(); count=0
if p.exists():
 for root,dirs,files in os.walk(p,followlinks=False):
  dirs.sort(); files.sort()
  for name in files:
   f=pathlib.Path(root)/name
   h.update(str(f.relative_to(p)).encode())
   if f.is_symlink(): h.update(os.readlink(f).encode())
   elif f.is_file(): h.update(hashlib.sha256(f.read_bytes()).digest());count+=1
units={}
for unit in ('tor@default.service','yggdrasil.service'):
 units[unit]=subprocess.check_output(['systemctl','show',unit,'-p','ActiveState','-p','MainPID'],text=True)
print(json.dumps({'profile':h.hexdigest(),'files':count,'units':units,'boot':pathlib.Path('/proc/sys/kernel/random/boot_id').read_text()}))
"""
        return json.loads(self.command(["python3","-B","-c",source]))

    def start(self, port, peers):
        assert self.proc is None
        config=dict(port=port,address=self.address,device=self.device,storage=self.storage,peers=peers)
        inp,out,err=self.ssh.exec_command(shlex.join(["python3","-B","-u",self.root+"/worker.py",self.root]),timeout=35)
        inp.write(json.dumps(config)+"\n")
        inp.flush()
        line=out.readline()
        if not line:
            raise RuntimeError(self.name+" startup "+err.read(2000).decode(errors="replace"))
        assert json.loads(line)=={"ready":True}
        self.proc=(inp,out,err)

    def call(self, action, **data):
        inp,out,err=self.proc
        inp.write(json.dumps({"action":action,**data})+"\n")
        inp.flush()
        line=out.readline()
        if not line:
            raise RuntimeError(self.name+" stopped "+err.read(2000).decode(errors="replace"))
        result=json.loads(line)
        if "error" in result: raise RuntimeError(self.name+" "+str(result))
        return result["value"]

    def stop(self):
        if self.proc:
            assert self.call("stop") is True
            inp,out,err=self.proc
            inp.channel.shutdown_write()
            code=out.channel.recv_exit_status()
            errors=err.read()
            self.proc=None
            if code: raise RuntimeError(self.name+" cleanup "+errors.decode(errors="replace")[-800:])

    def cleanup(self):
        self.stop()
        # This path was created by this run under the RAM filesystem.
        clean=("import pathlib,shutil,sys; p=pathlib.Path(sys.argv[1]); "
               "assert p.parent==pathlib.Path('/dev/shm') and p.name.startswith('altnet-reputation-') "
               "and not p.is_symlink(); shutil.rmtree(p)")
        self.command(["python3","-B","-c",clean,self.root])
        self.command(["python3","-B","-c","import pathlib,sys; assert not pathlib.Path(sys.argv[1]).exists()",self.root])
        self.sftp.close()


def main():
    if not os.environ.get("ALTNET_QA_CONNECTIONS"):
        raise SystemExit("Set ALTNET_QA_CONNECTIONS to the private lab connection file outside the repository")
    cfg=json.loads(Path(os.environ["ALTNET_QA_CONNECTIONS"]).read_text(encoding="utf-8-sig"))
    helper=runpy.run_path(str(HERE/"verify-identity-mesh.py"))
    assert set(cfg)>={"node1","node2","node3"}
    ident=secrets.token_hex(8)
    # Existing AltNet mesh ingress allows this port; do not alter firewall rules.
    port=17938
    nodes=[]
    result=None
    try:
        for name in ("node1","node2","node3"):
            conn={**cfg[name],"authTimeout":40}
            assert conn["host"]=="127.0.0.1" and conn["user"]=="vagrant"
            ssh=helper["PinnedSSH"](conn)
            nodes.append(Node(ssh,name,ident))
        for node in nodes:
            assert not node.command(["ss","-H","-lnt","sport = :17938"]).strip(), "Test port is in use"
        baseline={node.name:node.snapshot() for node in nodes}
        a,b,c=nodes
        keys={(a.name,b.name):secrets.token_hex(32),(a.name,c.name):secrets.token_hex(32),
              (b.name,c.name):secrets.token_hex(32)}
        def peers(node,wrong=None):
            return [dict(id=other.identity,device=other.device,address=other.address,pin=other.pin,
                         key=secrets.token_hex(32) if other is wrong else keys[tuple(sorted((node.name,other.name)))])
                    for other in nodes if other is not node]
        a.start(port,peers(a))
        c.start(port,peers(c,wrong=a))
        fake="alt://reputation/v1/synthetic-untrusted"
        c.call("queue",contact=a.identity,token=fake)
        assert c.call("exchange",device=a.device)["failed"] is True
        assert a.call("next") is None
        c.stop()
        c.start(port,peers(c))
        first="alt://reputation/v1/synthetic-one"
        first_id=a.call("queue",contact=b.identity,token=first)
        assert a.call("exchange",device=b.device)["failed"] is True
        b.start(port,peers(b))
        attempt=a.call("exchange",device=b.device)
        assert attempt["failed"] is False
        item=b.call("next")
        assert item==dict(id=first_id,sender=a.identity,device=a.device,token=first)
        b.stop()
        b.start(port,peers(b))
        assert b.call("next")==item
        assert b.call("tamper",device=a.device) is True
        assert b.call("ack",sender=a.identity,device=a.device,id=first_id)
        assert b.call("exchange",device=a.device)["failed"] is False
        assert a.call("status",contact=b.identity,id=first_id)==[dict(device=b.device,state="accepted")]
        assert a.call("exchange",device=b.device)["failed"] is False
        assert b.call("next") is None
        second="alt://reputation/v1/synthetic-two"
        second_id=b.call("queue",contact=c.identity,token=second)
        assert b.call("exchange",device=c.device)["failed"] is False
        item=c.call("next")
        assert item==dict(id=second_id,sender=b.identity,device=b.device,token=second)
        assert c.call("discard",sender=b.identity,device=b.device,id=second_id)
        assert c.call("exchange",device=b.device)["failed"] is False
        assert b.call("status",contact=c.identity,id=second_id)==[dict(device=c.device,state="rejected")]
        assert c.call("next") is None
        result={"nodes":3,"network":"Yggdrasil","actualTls13":True,"offlineRetry":True,
             "restartRetainsInbox":True,"recipientAck":True,"negativeAck":True,
             "badPeerKeyRejected":True,"tamperedHashRejected":True,"syntheticDocuments":True,
             "jsSignatureOrUiTested":False,"liveUserProfilesUsed":False,
             "actualContactSyncHandshake":True,"discoveryAndMeetingStubbed":True,
             "portExistingFirewallAllowed":True,"globalServicesChanged":False,
             "contactSyncSha256":hashlib.sha256((REPO/"browser/tor-browser/linux/contact_sync.py").read_bytes()).hexdigest(),
             "workerSha256":hashlib.sha256((HERE/"reputation-wire-worker.py").read_bytes()).hexdigest()}
    finally:
        errors=[]
        for node in reversed(nodes):
            try:
                node.cleanup()
                if result is not None and node.snapshot()!=baseline[node.name]:
                    raise RuntimeError("Profile, services or boot changed")
            except Exception as error: errors.append(node.name+":"+str(error))
            finally: node.ssh.close()
        if errors: raise RuntimeError("Temporary test cleanup failed: "+repr(errors))
    result["testDirectoriesRemoved"]=True
    result["profileServicesAndBootPreserved"]=True
    report=Path("H:/CodexData/Projects/Altnet 2.0/reputation-network-check")
    report.mkdir(exist_ok=True)
    with (report/("wire-"+ident+".json")).open("x",encoding="utf-8") as file:
        json.dump(result,file,indent=2)
    print(json.dumps(result),flush=True)


if __name__=="__main__":
    main()
