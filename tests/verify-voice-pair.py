"""Exercise the native AltNet clients over their configured mesh; SSH only drives the test UI."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex
import time
import paramiko


class Endpoint:
    def __init__(self, name, config):
        self.name = name
        self.ssh = paramiko.SSHClient()
        self.ssh.load_host_keys(config["knownHosts"])
        self.ssh.connect(config["host"], port=config["port"], username=config["user"], key_filename=config["identity"],
                         look_for_keys=False, allow_agent=False, timeout=10, auth_timeout=config.get("authTimeout",30),
                         banner_timeout=config.get("bannerTimeout",30))
        self.started = False
        self.stdin = None

    def start(self, browser):
        _,stdout,_ = self.ssh.exec_command("mktemp -d /tmp/altnet-voice-test.XXXXXXXX")
        self.temp = stdout.read().decode().strip()
        if not self.temp.startswith("/tmp/altnet-voice-test.") or not self.temp.split(".")[-1].isalnum():
            raise RuntimeError("Unexpected scratch path")
        with self.ssh.open_sftp() as sftp:
            for name in ["ubuntu-voice-room.py","tor-native-ui.py","ubuntu-workspace.py"]:
                sftp.put(str(Path(__file__).with_name(name)), self.temp+"/"+name)
        args = ["dbus-run-session","--","xvfb-run","-a","-s","-screen 0 1400x1000x24 -nolisten tcp","python3","-u",
                self.temp+"/ubuntu-voice-room.py",self.name,self.temp+"/audio","--browser",browser]
        self.stdin, self.stdout, self.stderr = self.ssh.exec_command(shlex.join(args),timeout=90)
        first = self.stdout.readline()
        while first and not first.lstrip().startswith("{"):
            print(self.name, first.strip(), flush=True)
            first = self.stdout.readline()
        if not first or json.loads(first).get("ready") != self.name:
            _,diag,_=self.ssh.exec_command("cat "+shlex.quote(self.temp+"/audio/reason.txt"))
            raise RuntimeError(self.name+" startup: "+diag.read().decode(errors="replace")[-1500:]+" "+self.stderr.read().decode(errors="replace")[-1500:])
        self.started = True

    def cmd(self, op, **data):
        self.stdin.write(json.dumps(dict(op=op,**data))+"\n")
        self.stdin.flush()
        reply = json.loads(self.stdout.readline())
        if "error" in reply:
            raise RuntimeError(self.name+" "+op+": "+reply["error"])
        return reply["ok"]

    def wait(self, predicate):
        end = time.monotonic()+16
        while time.monotonic() < end:
            state = self.cmd("state")
            if predicate(state):
                return state
            if state.get("phase") == "error":
                raise RuntimeError(self.name+" "+state.get("text",""))
            time.sleep(.12)
        raise RuntimeError(self.name+" unexpected state: "+str(state))

    def copy(self, filename, dest):
        with self.ssh.open_sftp() as sftp:
            sftp.get(self.temp+"/audio/"+filename,str(dest))

    def close(self):
        try:
            if self.started:
                self.cmd("exit")
            if self.stdin:
                self.stdin.channel.shutdown_write()
                self.stdin.channel.recv_exit_status()
        finally:
            self.ssh.close()


def speaking(state, part):
    return any(p["id"] == part and p["speaking"] for p in state["people"])


def direction(tx, rx, out):
    expected = "Hz440" if tx.name == "node1" else "Hz880"
    other = "Hz880" if expected == "Hz440" else "Hz440"
    rx.cmd("record")
    tx.cmd("play")
    tx.wait(lambda s: speaking(s,"local") and not speaking(s,"remote"))
    remote = rx.wait(lambda s: speaking(s,"remote") and not speaking(s,"local"))
    assert next(p["name"] for p in remote["people"] if p["id"]=="remote") == tx.name
    rx.cmd("screen")
    rx.copy("speaker.png",out/(rx.name+"-hears-"+tx.name+".png"))
    time.sleep(5)
    measured = rx.cmd("measure",label="incoming")
    assert measured[expected]>800 and measured[expected]>5*measured[other], measured
    rx.copy("incoming.wav",out/(tx.name+"-to-"+rx.name+".wav"))
    print(tx.name,"->",rx.name,measured,flush=True)
    tx.cmd("mute")
    rx.wait(lambda s: s.get("phase")=="connected" and not speaking(s,"remote"))
    time.sleep(.5)
    rx.cmd("record")
    time.sleep(1.5)
    muted = rx.cmd("measure",label="muted")
    assert muted["samples"]>8000 and max(muted["Hz440"],muted["Hz880"])<80,muted
    tx.cmd("stop")
    tx.cmd("unmute")
    return {"sender":tx.name,"receiver":rx.name,"received":measured,"muted":muted}


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("connections",type=Path,help="JSON: node1/node2, each with host, port, user, identity, knownHosts")
    ap.add_argument("out",type=Path)
    ap.add_argument("--browser",default="/opt/altnet-browser/altnet-browser")
    args=ap.parse_args()
    args.out.mkdir(parents=True,exist_ok=False)
    config=json.loads(args.connections.read_text(encoding="utf-8-sig"))
    endpoints=[]
    try:
        for name in ("node1","node2"):
            endpoints.append(Endpoint(name,config[name]))
        with ThreadPoolExecutor(2) as pool:
            for result in list(pool.submit(e.start,args.browser) for e in endpoints):
                result.result()
        a,b=endpoints
        b.cmd("disconnect_test_mic")
        a.cmd("join")
        a.wait(lambda s:s.get("phase")=="waiting")
        b.cmd("join")
        failed=b.wait(lambda s:s.get("phase")=="error")
        assert "Микрофон недоступен" in failed["text"] and not any(p["speaking"] for p in failed["people"]),failed
        a.wait(lambda s:s.get("phase")=="error")
        b.cmd("screen")
        b.copy("speaker.png",args.out/"node2-mic-unavailable.png")
        b.cmd("restore_test_mic")
        a.cmd("retry")
        a.wait(lambda s:s.get("phase")=="waiting")
        b.cmd("retry")
        for e in endpoints:
            e.wait(lambda s:s.get("phase")=="connected" and len(s["people"])==2)
        routes={e.name:e.cmd("route") for e in endpoints}
        report=[direction(a,b,args.out),direction(b,a,args.out)]
        a.cmd("play")
        b.cmd("play")
        for e in endpoints:
            e.wait(lambda s:speaking(s,"local") and speaking(s,"remote"))
        a.cmd("leave")
        end=time.monotonic()+12
        while time.monotonic()<end:
            state=b.cmd("state")
            if state.get("phase") in ("error","idle") and not any(p["speaking"] for p in state["people"]): break
            time.sleep(.2)
        else: raise AssertionError("Другой узел не завершил сеанс")
        (args.out/"result.json").write_text(json.dumps({"openedFromHome":True,"missingMicrophone":True,"retryAfterReconnect":True,
                                           "routes":routes,"directions":report,"simultaneous":True,"hangup":True},
                                           indent=2,ensure_ascii=False))
        print("PASS: received speech, both directions, mute, simultaneous speakers and remote hangup",flush=True)
    finally:
        for e in endpoints:
            e.close()


if __name__=="__main__":
    main()
