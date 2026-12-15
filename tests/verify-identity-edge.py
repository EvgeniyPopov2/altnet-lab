"""Two installed Ubuntu clients and an ephemeral Edge device from the same release. No voice session."""
import argparse
from contextlib import ExitStack
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import re
import runpy
import secrets
import subprocess
import tarfile
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
mesh = runpy.run_path(str(ROOT/"tests/verify-identity-mesh.py"))
parallel = mesh["parallel"]


def extract_ui(archive, target):
    with tarfile.open(archive, "r:gz") as outer:
        raw = outer.extractfile("altnet-browser/Browser/omni.ja").read()
    with zipfile.ZipFile(io.BytesIO(raw)) as bundle:
        for name in bundle.namelist():
            prefix = "altnet-workspace-client/"
            if not name.startswith(prefix):
                continue
            rel = name[len(prefix):]
            if not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_./-]*",rel) or ".." in rel or "//" in rel:
                raise ValueError("Unexpected client asset path")
            file = target/rel
            file.parent.mkdir(parents=True,exist_ok=True)
            file.write_bytes(bundle.read(name))
    assert (target/"index.html").is_file()


def receipt(proc):
    line = proc.stdout.readline()
    if not line:
        raise RuntimeError("Edge closed before completion")
    data = json.loads(line)
    if "error" in data:
        raise RuntimeError("Edge could not complete stage: "+data["error"])
    return data


def run(args):
    browser = "/opt/altnet-browser/altnet-browser"
    config = json.loads(args.connections.read_text(encoding="utf-8-sig"))
    with args.archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    with ExitStack() as stack:
        scratch = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="altnet-edge-enrollment-",
                                                                       dir=args.temp)))
        extract_ui(args.archive,scratch)
        ui = ROOT/"ui/altnet-ui"
        edge = subprocess.Popen(["node","tests/edge-enrollment-peer.mjs",str(scratch)],cwd=ui,stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,encoding="utf-8")
        def end_edge():
            try:
                if edge.poll() is None:
                    edge.stdin.write('{"op":"exit"}\n');edge.stdin.flush()
            except (OSError, ValueError):
                pass
            finally:
                try: edge.wait(10)
                except subprocess.TimeoutExpired: edge.kill(); edge.wait(10)
        stack.callback(end_edge)
        public = receipt(edge)
        assert set(public)=={"request","code"} and hashlib.sha256(public["request"].encode()).hexdigest()==public["code"]
        print("PASS isolated Edge produced the enrollment request and displayed an independent code",flush=True)
        def connect(name):
            e = mesh["Endpoint"](name,{"authTimeout":100,**config[name]})
            stack.callback(e.close)
            e.ssh.get_transport().set_keepalive(15)
            _,out,_ = e.ssh.exec_command("cat /opt/altnet-browser/BUILD-SHA256")
            assert out.read().decode().strip()==digest
            return e
        a=connect("node1");b=connect("node2")
        parallel([lambda:a.start(browser),lambda:b.start(browser)])
        p1,p2 = secrets.token_urlsafe(24),secrets.token_urlsafe(24)
        id1,id2=parallel([lambda:mesh["provision"](a,"Маяк",p1),lambda:mesh["provision"](b,"Стриж",p2)])
        assert id1!=id2
        original=a.cmd("export")
        assert b.cmd("trust",token=original,expected=id1,wrong=id2)
        print("PASS node2 trusted the original node1 card after checking its fingerprint",flush=True)
        response=a.cmd("approve",request=public["request"],code=public["code"])
        edge.stdin.write(json.dumps({"op":"finish","response":response,"fingerprint":id1})+"\n");edge.stdin.flush()
        result=receipt(edge)
        assert result=={"ok":True,"deviceIsOwn":True,"secondary":True}, "Edge did not verify the approved device"
        print("PASS node1 approved the request; Edge verified the node1 fingerprint and opened as the secondary",flush=True)
        device,=[d for d in a.cmd("devices") if not d["own"]]
        assert not device["revoked"]
        added=a.cmd("export")
        assert b.cmd("trust",token=added,expected=id1,wrong=id2)
        entries=b.cmd("peer_devices",id=id1)
        assert any("Спутник Edge" in text and "Подписанное устройство" in text for text in entries)
        a.cmd("revoke",id=device["id"])
        revoked=a.cmd("export")
        assert b.cmd("trust",token=revoked,expected=id1,wrong=id2)
        assert any("Спутник Edge" in text and "Отозвано" in text for text in b.cmd("peer_devices",id=id1))
        print("PASS node2 displayed both the approved and revoked Edge device from the signed updates",flush=True)
        rejection=b.cmd("refuse_stale",token=added,expected=id1)
        assert "истори" in rejection
        b.cmd("restart")
        assert b.cmd("unlock",password=p2)==id2
        assert any("Спутник Edge" in text and "Отозвано" in text for text in b.cmd("peer_devices",id=id1))
        assert "истори" in b.cmd("refuse_stale",token=added,expected=id1)
        print("PASS node2 denied the stale signed card both before and after restarting its isolated client",flush=True)
        report={"utc":datetime.now(timezone.utc).isoformat(),"release_sha256":digest,
                "owner":{"node":"node1","client":browser,"name":"Маяк"},
                "recipient":{"node":"node2","client":browser,"name":"Стриж"},
                "additional_device":{"client":"Microsoft Edge (Chromium)","name":"Спутник Edge","isolated_context":True,
                                     "assets_from_verified_ubuntu_archive":True,"verified_owner_and_imported_signed_response":True},
                "contact_fingerprint_verified":True,"signed_device_added":True,"signed_revocation_displayed":True,
                "stale_card_rejected":True,"revocation_survived_restart":True,"stale_card_rejected_after_restart":True,
                "voice_route_used":False,"node3_used":False}
        with args.report.open("x",encoding="utf-8") as file:
            json.dump(report,file,ensure_ascii=False,indent=2)


if __name__ == "__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    for name in ["connections","archive","report","temp"]: cli.add_argument(name,type=Path)
    run(cli.parse_args())
