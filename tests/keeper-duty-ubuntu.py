"""Внешний хранитель без клиента и ключей переписки. Только для одноразовой Ubuntu."""
import asyncio
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

HERE=Path(__file__).resolve().parent
SVC="altnet-keeper"


def run(*cmd,payload=None):
    return subprocess.check_output(cmd,input=payload,text=True,timeout=60,stderr=subprocess.DEVNULL).strip()


async def serve(root,ip,slot,count):
    assert not Path("/usr/local/lib/altnet-keeper").exists()
    assert not Path("/opt/altnet-browser").exists()
    package=root/"keeper.tar.gz"
    run(sys.executable,"-IB",str(HERE.parent/"scripts/build-keeper.py"),str(package))
    run("tar","-xzf",str(package),"-C",str(root))
    run("sudo","-n","sh",str(root/SVC/"install-keeper.sh"))
    def instance():
        return int(run("systemctl","show",SVC,"-p","MainPID","--value"))
    def command(op,**kw):
        return json.loads(run("sudo","-n","-u",SVC,"python3","-IB","-c",
                 (HERE/"keeper-duty-local.py").read_text(),payload=json.dumps(dict(op=op,**kw))))
    try:
        pid=instance()
        assert pid>1
        sha=hashlib.sha256((root/SVC/"keeper_service.py").read_bytes()).hexdigest()
        endpoint=command("hello",sha=sha)
        assert endpoint["ip"]==ip and await slot("hello",endpoint)
        link=await slot("link")
        assert command("enroll",request=link) and await slot("ready",True)
        print("AltNet QA standalone service ready without a client",flush=True)
        order=await slot("take",timeout=600)
        deadline=time.monotonic()+450
        while time.monotonic()<deadline:
            row=command("status",id=order["id"],lane=order["lane"])
            if row["ready"]:break
            await asyncio.sleep(2)
        else:raise TimeoutError()
        assert row["digest"]==order["digest"] and count("rx")>=row["bytes"]
        assert await slot("stored",dict(lane=order["lane"],bytes=row["bytes"]))
        print("AltNet QA encrypted share verified, bytes",row["bytes"],flush=True)
        assert await slot("finish",timeout=1050)
        final=command("status",id=order["id"],lane=order["lane"])
        assert instance()==pid and final["ready"] and final["digest"]==row["digest"]
        assert final["tx"]-row["tx"]>=row["bytes"]*2 and count("tx")>=row["bytes"]*2
        print("AltNet QA repair and full read served by the same service",flush=True)
    finally:
        run("sudo","-n","systemctl","stop",SVC)
    assert instance()==0
