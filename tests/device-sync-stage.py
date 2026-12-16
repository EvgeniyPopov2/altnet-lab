"""Run current native clients with disposable profiles and isolated mounts only."""
import json
from pathlib import Path
import runpy
import shlex
import time

tests=Path(__file__).resolve().parent
tools=runpy.run_path(str(tests/"verify-policy-panel-node2.py"))
qa=tools["qa"]
mesh=runpy.run_path(str(tests/"verify-identity-mesh.py"))

def bundle(dist):
    files=tools["build"](dist.resolve())
    for name in ("ubuntu-identity-guest.py","ubuntu-voice-room.py"):
        files[name]=(tests/name).read_bytes()
    for name in ("contact_air.py","contact_sync.py"):
        files[name]=(tests.parent/"browser/tor-browser/linux"/name).read_bytes()
    return files

class DeviceEndpoint(mesh["Endpoint"]):
    stage=None
    def launch(self,files,*,installed=None,showcase_port=None,private_publisher=False):
        if installed is not None:
            assert set(files)=={"ubuntu-workspace.py","ubuntu-password-driver.py","tor-native-ui.py","ubuntu-identity-guest.py","ubuntu-voice-room.py"}
            qa["verify_installation"](self.ssh,installed)
        self.stage=qa["Stage"](self.name,self.ssh,files)
        d=self.stage.directory
        base="/opt/altnet-browser/Browser/"
        mounts=[
            "mount -t tmpfs -o mode=1777,size=560m tmpfs /tmp",
            "mount -t tmpfs -o mode=0755,size=64k tmpfs /etc/altnet-browser",
            "install -o vagrant -g vagrant -d -m 0700 /tmp/home /tmp/user",
        ]
        if private_publisher:
            # Метаданные тестового издателя только в tmpfs. Здесь нет службы Tor и статического пира.
            assert installed and self.name=="node1" and showcase_port is None
            setup="""import base64,hashlib,secrets
from pathlib import Path
key=secrets.token_bytes(32)
check=hashlib.sha3_256(b'.onion checksum'+key+bytes([3])).digest()[:2]
host=base64.b32encode(key+check+bytes([3])).decode().lower()+'.onion'
with Path('/etc/altnet-browser/publisher.onion').open('x') as out:out.write(host)
"""
            mounts.append("python3 -IB -c "+shlex.quote(setup))
        if showcase_port is not None:
            # Only the disposable node2 client sees the temporary publisher.
            # Preserve the configured peer, source address and Yggdrasil interface.
            assert installed and self.name=="node2" and showcase_port==17938
            make_route="""import json
from pathlib import Path
config=json.loads(Path('/etc/altnet-browser/mesh.json').read_bytes())
Path('/tmp/qa-mesh').write_text(json.dumps({**config,'port':17938}))
"""
            mounts.insert(1,"python3 -IB -c "+shlex.quote(make_route))
            mounts.append("install -m 0644 /tmp/qa-mesh /etc/altnet-browser/mesh.json")
        for name in (() if installed is not None else ("omni.ja","contact_air.py","contact_sync.py")):
            dst=base+("" if name=="omni.ja" else "altnet-linux/")+name
            mounts+=["mount --bind "+shlex.quote(d+"/"+name)+" "+dst,"mount -o remount,bind,ro "+dst]
        mounts.append('exec runuser -u vagrant -- env HOME=/tmp/home XDG_RUNTIME_DIR=/tmp/user TMPDIR=/tmp "$@"')
        args=["sudo","-n","unshare","--mount","--propagation","private","sh","-ec","; ".join(mounts),"device-qa",
              "timeout","1600","dbus-run-session","--","xvfb-run","-a","-s","-screen 0 1440x1000x24 -nolisten tcp",
              "python3","-B","-u",d+"/ubuntu-identity-guest.py",self.name,"/tmp/user/profile",
              "--browser","/opt/altnet-browser/altnet-browser","--contact-air","--device-qa"]
        if showcase_port is not None:args.append("--showcase-site")
        if private_publisher:args.append("--private-publisher")
        self.stdin,self.stdout,self.stderr=self.ssh.exec_command(shlex.join(args),timeout=280)
        raw=self.stdout.readline()
        if not raw or json.loads(raw).get("ready")!=self.name:
            raise RuntimeError(self.name+" startup "+self.stderr.read().decode(errors="replace")[-950:])
        self.started=True
        print(self.name,"готов к проверке",flush=True)

    def close(self):
        try:
            if self.stdin:
                self.stdin.channel.shutdown_write()
                end=time.monotonic()+80
                while not self.stdin.channel.exit_status_ready() and time.monotonic()<end:
                    time.sleep(.25)
                if not self.stdin.channel.exit_status_ready():
                    raise RuntimeError(self.name+" QA session still active")
            if self.stage:
                qa["assert_no_stage_processes"](self.ssh,[self.stage.directory])
                self.stage.cleanup()
                print(self.name,"временные файлы удалены",flush=True)
        finally:
            self.ssh.close()
