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
        forecast=six and link.pop("testForecast",False) is True
        refill=six and link.pop("testRefill",False) is True
        assert command("enroll",request=link,six=six,refill=refill)
        if six and lane==0 and not forecast and not refill:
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
        if forecast and lane in (1,5):
            # Временные Ubuntu. Отключаем только установленную здесь службу.
            # Контрольный канал и Tor продолжают работать, база сохраняется.
            for index in ("1","2"):
                assert await slot("pause"+index,timeout=1090) is True
                run("sudo","-n","systemctl","stop",SVC)
                assert instance()==0
                assert await slot("paused"+index,True)
                assert await slot("resume"+index,timeout=210) is True
                run("sudo","-n","systemctl","start",SVC)
                pid=instance()
                assert pid>1 and command("status",id=order["id"],lane=lane,six=True)["digest"]==row["digest"]
                assert await slot("back"+index,True)
                print("AltNet QA storage pause and return",index,flush=True)
        finish=await slot("finish",timeout=2110 if six else 1050)
        assert finish is True or (six and finish=="disconnect" and lane!=0)
        final=command("status",id=order["id"],lane=order["lane"],six=six)
        assert instance()==pid and final["ready"] and final["digest"]==row["digest"]
        if finish is True:
            required=row["bytes"]*(1 if forecast or refill else 2)
            assert final["tx"]-row["tx"]>=required and count("tx")>=required
            print("AltNet QA original share read" if forecast or refill else
                  "AltNet QA repair and full read served by the same service",flush=True)
        else:
            if forecast:
                assert lane in (1,5) and final["tx"]-row["tx"]>=row["bytes"]
                print("AltNet QA preventive share sent before loss",flush=True)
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
