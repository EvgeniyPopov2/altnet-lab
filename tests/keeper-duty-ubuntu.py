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


async def serve(root,ip,slot,count,*,six=False,lane=None):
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
    fault=None
    try:
        pid=instance()
        assert pid>1
        sha=hashlib.sha256((root/SVC/"keeper_service.py").read_bytes()).hexdigest()
        endpoint=command("hello",sha=sha)
        assert endpoint["ip"]==ip and await slot("hello",endpoint)
        link=await slot("link",timeout=700 if six else 360)
        assert command("enroll",request=link,six=six)
        if six and lane==0:
            # Только в одноразовой Ubuntu. Дополнительный порт имитирует
            # потерю одного из двух согласованных путей к тому же узлу.
            fault=subprocess.Popen(["sudo","-n","-u",SVC,"python3","-IBu","-c",
                   (HERE/"keeper-duty-fault.py").read_text()],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                   stderr=subprocess.DEVNULL,text=True)
            assert fault.stdout.readline().strip()=="ready"
        assert await slot("ready",True)
        print("AltNet QA standalone service ready without a client",flush=True)
        order=await slot("take",timeout=600)
        if six:assert order["lane"]==lane
        deadline=time.monotonic()+(880 if six else 600)
        while time.monotonic()<deadline:
            row=command("status",id=order["id"],lane=order["lane"],six=six)
            if row["ready"]:break
            await asyncio.sleep(2)
        else:raise TimeoutError()
        assert row["digest"]==order["digest"] and count("rx")>=row["bytes"]
        assert await slot("shard" if six else "stored",dict(lane=order["lane"],bytes=row["bytes"]))
        print("AltNet QA encrypted share verified, bytes",row["bytes"],flush=True)
        finish=await slot("finish",timeout=2110 if six else 1050)
        assert finish is True or (six and finish=="disconnect" and lane!=0)
        final=command("status",id=order["id"],lane=order["lane"],six=six)
        assert instance()==pid and final["ready"] and final["digest"]==row["digest"]
        if finish is True:
            assert final["tx"]-row["tx"]>=row["bytes"]*2 and count("tx")>=row["bytes"]*2
            print("AltNet QA repair and full read served by the same service",flush=True)
        else:
            print("AltNet QA confirmed loss of a primary keeper",flush=True)
    finally:
        if fault:
            try:result,_=fault.communicate(timeout=10)
            finally:run("sudo","-n","systemctl","stop",SVC)
        else:run("sudo","-n","systemctl","stop",SVC)
    assert instance()==0
    if fault:
        assert fault.returncode==0 and int(result.strip())>0
        print("AltNet QA interrupted authenticated share after probe",flush=True)
