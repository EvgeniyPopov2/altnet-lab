"""Three Ubuntu clients: identity persistence, authenticated contact calls, and signed device revocation."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime, timezone
import json
import hmac
import hashlib
from pathlib import Path
import re
import runpy
import secrets
import shlex
import socket
import time
import paramiko

voice = runpy.run_path(str(Path(__file__).with_name("verify-voice-pair.py")))


class PinnedSSH:
    """Use exactly the configured host key and private key, without agent/key discovery."""
    def __init__(self, config, via=None):
        host,port=config["host"],config["port"]
        known=paramiko.HostKeys(config["knownHosts"]).lookup(host if port==22 else f"[{host}]:{port}")
        if not known:
            raise ValueError("No pinned SSH host key")
        if via:
            hop=(config["privateHost"],config.get("privatePort",22))
            sock=via.open_channel("direct-tcpip",hop,("127.0.0.1",0),timeout=12)
        else:
            sock=socket.create_connection((host,port),12)
        self.transport=paramiko.Transport(sock)
        try:
            algorithms=self.transport.get_security_options()
            algorithms.key_types=tuple(t for t in algorithms.key_types if t in known)
            self.transport.start_client(timeout=30)
            actual=self.transport.get_remote_server_key()
            if actual.get_name() not in known or not hmac.compare_digest(known[actual.get_name()].asbytes(),actual.asbytes()):
                raise ValueError("SSH host key changed")
            self.transport.auth_timeout=config["authTimeout"]
            self.transport.auth_publickey(config["user"],paramiko.PKey.from_path(config["identity"]))
        except BaseException:
            self.transport.close()
            raise

    def get_transport(self):
        return self.transport

    def exec_command(self, command, timeout=60):
        ch=self.transport.open_session(timeout=timeout)
        ch.settimeout(timeout)
        ch.exec_command(command)
        return ch.makefile_stdin("wb"),ch.makefile("r"),ch.makefile_stderr("r")

    def open_sftp(self):
        return self.transport.open_sftp_client()

    def close(self):
        self.transport.close()


class Endpoint(voice["Endpoint"]):
    def __init__(self, name, config, via=None):
        self.name=name
        self.ssh=PinnedSSH(config,via)
        self.started=False
        self.stdin=None

    def start(self, browser, contact_air=False, network_namespace=None, meeting_directory=False, meeting_network=False, network_fixture=None, invite_transport=False, overlay=None):
        _, stdout, _ = self.ssh.exec_command("umask 077 && mktemp -d /tmp/altnet-identity-qa.XXXXXXXX")
        self.temp = stdout.read().decode().strip()
        if not re.fullmatch(r"/tmp/altnet-identity-qa\.[A-Za-z0-9]{8}", self.temp):
            raise RuntimeError("Unexpected scratch path")
        enrollment="/etc/altnet-browser/meeting-network.json"
        with self.ssh.open_sftp() as sftp:
            if network_fixture is not None:
                assert contact_air and meeting_network and network_namespace
                enrollment=self.temp+"/meeting-network.json"
                with sftp.open(enrollment,"w") as f:
                    f.chmod(0o600)
                    f.write(json.dumps(network_fixture).encode())
            for name in ["ubuntu-identity-guest.py","ubuntu-voice-room.py","ubuntu-workspace.py","tor-native-ui.py"]:
                sftp.put(str(Path(__file__).with_name(name)), self.temp+"/"+name)
        args=["dbus-run-session","--","xvfb-run","-a","-s","-screen 0 1440x1000x24 -nolisten tcp",
              "python3","-B","-u",self.temp+"/ubuntu-identity-guest.py",self.name,self.temp+"/audio","--browser",browser]
        mounts=[]
        if overlay is not None:
            if network_namespace or browser != "/opt/altnet-browser/altnet-browser":
                raise ValueError("Unexpected identity overlay configuration")
            directory=overlay["directory"]
            hashes=overlay["sha256"]
            targets={"omni.ja":"/opt/altnet-browser/Browser/omni.ja",
                     "contact_air.py":"/opt/altnet-browser/Browser/altnet-linux/contact_air.py",
                     "contact_sync.py":"/opt/altnet-browser/Browser/altnet-linux/contact_sync.py"}
            if not re.fullmatch(r"/dev/shm/altnet-reputation-qa\.[A-Za-z0-9]{8}",directory) or set(hashes)!=set(targets):
                raise ValueError("Unexpected identity overlay")
            mounts.extend(["test -d "+shlex.quote(directory),"test ! -L "+shlex.quote(directory)])
            for name,destination in targets.items():
                digest=hashes[name]
                if not re.fullmatch(r"[a-f0-9]{64}",digest):
                    raise ValueError("Unexpected overlay hash")
                source=directory+"/"+name
                mounts.extend(["test -f "+shlex.quote(source),
                    "test ! -L "+shlex.quote(source),
                    "test \"$(sha256sum "+shlex.quote(source)+" | cut -d' ' -f1)\" = "+shlex.quote(digest),
                    "mount --bind "+shlex.quote(source)+" "+shlex.quote(destination),
                    "mount -o remount,bind,ro "+shlex.quote(destination)])
        if contact_air:
            # Hide the static lab roster, remote pins and pair routes only inside this QA namespace.
            isolate = "mount -t tmpfs -o mode=0755,size=64k tmpfs /etc/altnet-browser; "
            if meeting_directory or meeting_network:
                filename="meeting-network.json" if meeting_network else "meeting.json"
                source=enrollment if meeting_network else "/etc/altnet-browser/"+filename
                isolate = "exec 3<"+shlex.quote(source)+"; " + isolate + f"install -g vagrant -m 0640 /proc/self/fd/3 /etc/altnet-browser/{filename}; exec 3<&-; "
                args.append("--meeting-network" if meeting_network else "--meeting-directory")
            if invite_transport:
                assert network_namespace and re.fullmatch(r"am[0-9a-f]{8}",network_namespace)
                isolate += (f"mount --bind /run/{network_namespace}/distribution /etc/altnet-transport; "
                            f"mount --bind /run/{network_namespace}/loop.uri /run/yggdrasil/altnet-loopback.uri; ")
            mounts.append(isolate.rstrip("; "))
            args.append("--contact-air")
        if mounts:
            mounts.append('exec runuser -u vagrant -- "$@"')
            args=["sudo","-n","unshare","--mount","--propagation","private","sh","-ec",
                  "; ".join(mounts),"identity-qa",*args]
        if network_namespace:
            if not contact_air or not re.fullmatch(r"am[0-9a-f]{8}",network_namespace):raise ValueError("Unexpected test network")
            args=["sudo","-n","ip","netns","exec",network_namespace,*args]
        self.stdin,self.stdout,self.stderr=self.ssh.exec_command(shlex.join(args),timeout=300)
        line=self.stdout.readline()
        if not line or json.loads(line).get("ready")!=self.name:
            raise RuntimeError(self.name+" startup: "+self.stderr.read().decode(errors="replace")[-1000:])
        self.started=True

    def phase(self, expected):
        deadline=time.monotonic()+30
        while time.monotonic()<deadline:
            state=self.cmd("state")
            if state["phase"]==expected:
                return state
            if state["phase"]=="error":
                raise RuntimeError(self.name+" "+str(state["text"])[:250])
            time.sleep(.23)
        raise RuntimeError(self.name+" did not reach "+expected+": "+str(state.get("text",""))[:280])

    def close(self):
        if not self.stdin:
            self.ssh.close()
            return
        exited=False
        try:
            # A delayed reply to the preceding action can still be queued. EOF stops the
            # guest loop after that action; it unwinds its browser, display and Pulse processes.
            self.stdin.channel.shutdown_write()
            end=time.monotonic()+60
            while not self.stdin.channel.exit_status_ready() and time.monotonic()<end:
                time.sleep(.15)
            exited=self.stdin.channel.exit_status_ready()
        finally:
            if exited and re.fullmatch(r"/tmp/altnet-identity-qa\.[A-Za-z0-9]{8}",self.temp):
                # Delete only this finished harness's 0700 disposable directory.
                _, out, _ = self.ssh.exec_command("rm -rf -- "+shlex.quote(self.temp))
                out.channel.recv_exit_status()
            elif not exited:
                print(self.name,"guest did not exit in time; leaving its private QA directory",self.temp,flush=True)
            self.ssh.close()


def parallel(functions):
    with ThreadPoolExecutor(max_workers=len(functions)) as pool:
        return [f.result() for f in [pool.submit(op) for op in functions]]


def provision(endpoint, name, password):
    return endpoint.cmd("register",name="Гость "+name,callsign="Гость "+name,fastName=name,fastCallsign="Эфир "+name,
                        deviceName="Станция "+endpoint.name,password=password)


def measure(sender,receiver,name,out):
    expected="Hz440" if sender.name=="node1" else "Hz880"
    other="Hz880" if expected=="Hz440" else "Hz440"
    receiver.cmd("record"); sender.cmd("play")
    heard=receiver.wait(lambda s:voice["speaking"](s,"remote") and not voice["speaking"](s,"local"))
    assert next(p for p in heard["people"] if p["id"]=="remote")["name"]==name
    receiver.cmd("screen")
    receiver.copy("contact.png",out/(receiver.name+"-hears-"+sender.name+".png"))
    time.sleep(3)
    data=receiver.cmd("measure")
    sender.cmd("stop")
    assert data[expected]>800 and data[expected]>5*data[other],data
    return data


def verify_call(a,b,id1,id2,name1,name2,out):
    assert all(parallel([lambda:a.cmd("open_contact",id=id2),lambda:b.cmd("open_contact",id=id1)]))
    b.cmd("call",button="listen")
    a.cmd("call",button="dial")
    b.phase("incoming")
    a.phase("ringing")
    assert not any(parallel([lambda:a.cmd("has_capture"),lambda:b.cmd("has_capture")]))
    b.cmd("call",button="accept")
    parallel([lambda:a.phase("connected"),lambda:b.phase("connected")])
    routes={e.name:e.cmd("route") for e in (a,b)}
    measurements=[measure(a,b,name1,out),measure(b,a,name2,out)]
    a.cmd("call",button="leave")
    b.wait(lambda s:s.get("phase") in ("idle","error") and not any(p["speaking"] for p in s["people"]))
    print("PASS two authenticated devices, consent before capture, duplex speech on Yggdrasil",flush=True)
    return routes,measurements


def run(args):
    config=json.loads(args.connections.read_text(encoding="utf-8-sig"))
    args.out.mkdir(parents=True,exist_ok=False)
    with ExitStack() as stack:
        def connect(n,via=None):
            for attempt in range(3):
                try:
                    e=Endpoint(n,{"authTimeout":160,"bannerTimeout":60,**config[n]},via)
                    stack.callback(e.close)
                    e.ssh.get_transport().set_keepalive(15)
                    print(n,"pinned SSH connected",flush=True)
                    return e
                except paramiko.AuthenticationException as exc:
                    if attempt==2 or not any(part in str(exc).lower() for part in ("timeout","shut down","eof")):
                        raise
                    print(n,"guest timed out before authenticating; retrying its pinned connection",flush=True)
                    time.sleep(2)
        # Capture only the public request and its independently displayed digest. The private
        # pending envelope and the third device's password never leave its disposable session.
        p1,p2,p3=[secrets.token_urlsafe(20) for _ in range(3)]
        a=connect("node1")
        c=None
        if args.node3_public:
            checkpoint=json.loads(args.node3_public.read_text(encoding="utf-8"))
            assert set(checkpoint)=={"node","request","code"} and checkpoint["node"]=="node3"
            req={"request":checkpoint["request"],"code":checkpoint["code"]}
        else:
            c=connect("node3",a.ssh.get_transport() if config["node3"].get("privateHost") else None)
            c.start(args.browser)
            req=c.cmd("enroll_request",deviceName="Спутник node3",password=p3)
        assert set(req)=={"request","code"} and hashlib.sha256(req["request"].encode()).hexdigest()==req["code"]
        (args.out/"node3-request.json").write_text(json.dumps({"node":"node3",**req}),encoding="utf-8")
        print("node3 public enrollment request and independently observed fingerprint checkpointed",flush=True)
        b=connect("node2")
        parallel([lambda:a.start(args.browser),lambda:b.start(args.browser)])
        name1,name2="Маяк","Стриж"
        id1,id2=parallel([lambda:provision(a,name1,p1),lambda:provision(b,name2,p2)])
        assert id1!=id2 and all(re.fullmatch(r"[0-9a-f]{64}",v) for v in (id1,id2))
        parallel([lambda:a.cmd("restart"),lambda:b.cmd("restart")])
        assert parallel([lambda:a.cmd("unlock",password=p1),lambda:b.cmd("unlock",password=p2)])==[id1,id2]
        print("PASS native signup, restart and password unlock on both VMs",flush=True)
        # Identities above come independently from each source's account display over its pinned management session.
        # Both clients first reject a mismatched value, then accept the separately supplied full fingerprint.
        t1,t2=parallel([lambda:a.cmd("export"),lambda:b.cmd("export")])
        assert all(parallel([lambda:a.cmd("trust",token=t2,expected=id2,wrong=id1),lambda:b.cmd("trust",token=t1,expected=id1,wrong=id2)]))
        routes,measurements=({},[]) if args.pairing_only else verify_call(a,b,id1,id2,name1,name2,args.out)
        response=a.cmd("approve",request=req["request"],code=req["code"])
        print("node1 approved the independently matched pairing code",flush=True)
        # A signed authorization is already available to contacts while the new endpoint imports it.
        # The release gate tests both the authority's view and the independently opened secondary.
        device,=[d for d in a.cmd("devices") if not d["own"]]
        assert not device["revoked"]
        with_device=a.cmd("export")
        assert b.cmd("trust",token=with_device,expected=id1,wrong=id2)
        print("node2 received the signed updated device list",flush=True)
        assert any("Спутник node3" in d and "Подписанное устройство" in d for d in b.cmd("peer_devices",id=id1))
        a.cmd("revoke",id=device["id"])
        revoked=a.cmd("export")
        assert b.cmd("trust",token=revoked,expected=id1,wrong=id2)
        assert any("Спутник node3" in d and "Отозвано" in d for d in b.cmd("peer_devices",id=id1))
        rejection=b.cmd("refuse_stale",token=with_device,expected=id1)
        assert "истори" in rejection,rejection
        print("PASS secondary authorized, device revoked, stale card rejected by the other peer",flush=True)
        # A secondary that received its response offline may initially see the older list.
        # The other participant has already rejected that obsolete authorization.
        report={"utc":datetime.now(timezone.utc).isoformat(),"browser":args.browser,"participants":3,
                "restarted":["node1","node2"],"fingerprintMismatchRejected":True,"consentBeforeCapture":bool(measurements),
                "routes":routes,"nativeAudio":measurements,"source":"private PulseAudio, synthetic speech and frequency markers",
                "registeredContacts":[name1,name2],"enrolledRevoked":"node3","staleUpdateRejected":True}
        (args.out/"result.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        if c:
            secondary=c.cmd("finish",response=response,fingerprint=id1,password=p3)
            assert secondary["fingerprint"]==id1
            assert any(d["own"] and d["id"]==device["id"] for d in secondary["devices"])
            print("node3 opened its enrolled identity with independent device keys",flush=True)
            before = {p:c.cmd("persona",profile=p) for p in ("anon","fast")}
            c.cmd("restart")
            assert c.cmd("reject_password",password=secrets.token_urlsafe(24))
            assert c.cmd("unlock",password=p3)==id1
            assert any(d["own"] and d["id"]==device["id"] for d in c.cmd("devices"))
            after = {p:c.cmd("persona",profile=p) for p in before}
            for p in before:
                assert before[p]["pid"] != after[p]["pid"]
                for key in ("profile","name","fingerprint","device"):
                    assert before[p][key] == after[p][key], (p, key)
            report["node3Identity"] = {"before":before,"after":after,"wrongPasswordRejected":True}
            print("PASS secondary reopens local data without regaining trust at the peer",flush=True)
            report["restarted"].append("node3")
            (args.out/"result.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("connections",type=Path,help="Pinned SSH config per node (host, port, user, identity, knownHosts)")
    p.add_argument("out",type=Path)
    p.add_argument("--browser",default="/opt/altnet-identity-qa-20261126/altnet-browser")
    p.add_argument("--pairing-only",action="store_true",help="Exercise identity, enrollment and revocation without occupying the voice route")
    p.add_argument("--node3-public",type=Path,help="Reuse a public enrollment checkpoint issued by this guest UI in a prior run")
    run(p.parse_args())

