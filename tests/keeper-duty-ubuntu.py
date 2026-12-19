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


async def pool_role(lane,slot,command,instance,count):
    order=await slot("take",timeout=600)
    assert order["lane"]==lane
    i=order["id"]
    def sample():return command("pool",id=i)
    expected=43*98312
    deadline=time.monotonic()+870
    if lane<3:
        while time.monotonic()<deadline:
            row=command("status",id=i,lane=lane)
            if row["ready"]:break
            await asyncio.sleep(2)
        else:raise TimeoutError()
        assert row["bytes"]==expected and row["digest"]==order["digest"] and count("rx")>=expected
        assert await slot("shard",dict(lane=lane,bytes=expected))
        print("AltNet QA pool primary verified",flush=True)
        assert await slot("finish",timeout=2090)=="disconnect"
        return
    while time.monotonic()<deadline:
        state=sample()
        if state["permit"]:break
        await asyncio.sleep(2)
    else:raise TimeoutError()
    assert not state["reserved"] and not state["blocks"]
    if lane in (3,4):
        # Временные Ubuntu GitHub после выдачи разрешения. Проверяем
        # изменение квоты диска и остатка трафика по отдельности.
        limits=Path("/etc/altnet-keeper/limits")
        assert run("sudo","-n","cat",str(limits))=="QUOTA_MIB=1024\nBUDGET_MIB=4096"
        values="QUOTA_MIB=1\nBUDGET_MIB=4096\n" if lane==3 else "QUOTA_MIB=1024\nBUDGET_MIB=4\n"
        run("sudo","-n","tee",str(limits),payload=values)
        run("sudo","-n","systemctl","restart",SVC)
        assert instance()>1 and sample()["permit"]
    pid=instance()
    assert await slot("poolReady",True)
    if lane==5:
        deadline=time.monotonic()+1640
        while time.monotonic()<deadline:
            state=sample()
            if state["joined"]:break
            await asyncio.sleep(3)
        else:raise TimeoutError()
        assert state["reserved"]==1 and state["blocks"]==0
        print("AltNet QA pool elected after exhaustion",flush=True)
        assert await slot("joined",True)
        while time.monotonic()<deadline:
            row=command("status",id=i,lane=2)
            if row["ready"]:break
            await asyncio.sleep(3)
        else:raise TimeoutError()
        assert row["bytes"]==expected and row["digest"]==order["digest"]
        assert row["rx"]>=expected*2
        assert await slot("rebuilt",True)
        assert await slot("finish",timeout=620) is True
        assert sample()["sent"]-row["tx"]>=expected
        print("AltNet QA pool verified and served rebuilt share",flush=True)
    else:
        baseline=sample()["sent"]
        assert await slot("finish",timeout=2110) is True
        last=sample()
        assert last["permit"] and not last["reserved"] and not last["blocks"] and last["sent"]>baseline
        print("AltNet QA pool declined by "+("disk" if lane==3 else "traffic"),flush=True)
    assert instance()==pid


async def serve(root,ip,slot,count,*,six=False,lane=None,large=False):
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
        pool=six and link.pop("testPool",False) is True
        forecast=six and link.pop("testForecast",False) is True
        refill=six and link.pop("testRefill",False) is True
        reading=six and link.pop("testReading",False) is True
        video=six and link.pop("testVideo",False) is True
        if video:assert reading and not (pool or forecast or refill or large)
        if reading:assert large or video
        if large:assert six and not (pool or forecast or refill)
        assert command("enroll",request=link,six=six,refill=refill)
        if pool:
            assert await slot("ready",True)
            await pool_role(lane,slot,command,instance,count)
            return
        if six and lane==0 and not forecast and not refill and not reading:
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
        deadline=time.monotonic()+(2160 if large else 1200 if video else 880 if six else 600)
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
        finish=await slot("finish",timeout=5080 if large else 2110 if six else 1050)
        # Общий момент остановки для двух независимых машин. В протоколе
        # остаётся лишь отклонение от заданного времени в миллисекундах.
        scheduled=None
        if reading:
            assert type(finish) is dict and set(finish)=={"readBlocks"}
            read_blocks=finish["readBlocks"]
            assert type(read_blocks) is int and (0 if video else 1)<=read_blocks<=(4 if row["bytes"]==8405676 else 2)*(row["bytes"]//49156)
            if video:assert row["bytes"]==43*49156
            finish=True
        elif large and type(finish) is int:
            assert lane!=0 and 0<finish-time.time_ns()//1_000_000<=60000
            scheduled=finish
            finish="disconnect"
        elif large:assert finish is True
        assert finish is True or (six and finish=="disconnect" and lane!=0)
        final=command("status",id=order["id"],lane=order["lane"],six=six)
        assert instance()==pid and final["ready"] and final["digest"]==row["digest"]
        if finish is True:
            required=read_blocks*49156 if reading else row["bytes"]*(1 if forecast or refill else 2)
            assert final["tx"]-row["tx"]>=required and count("tx")>=required
            print("AltNet QA served verified download blocks "+str(read_blocks) if reading else
                  "AltNet QA original share read" if forecast or refill else
                  "AltNet QA repair and full read served by the same service",flush=True)
        else:
            if forecast:
                assert lane in (1,5) and final["tx"]-row["tx"]>=row["bytes"]
                print("AltNet QA preventive share sent before loss",flush=True)
            if scheduled is not None:
                pause=scheduled/1000-time.time()
                assert 0<pause<=60
                await asyncio.sleep(pause)
            print("AltNet QA confirmed loss of a primary keeper",flush=True)
    finally:
        if fault:
            try:result,_=fault.communicate(timeout=10)
            finally:run("sudo","-n","systemctl","stop",SVC)
        else:run("sudo","-n","systemctl","stop",SVC)
        assert instance()==0
    if scheduled is not None:
        delay=time.time_ns()//1_000_000-scheduled
        assert 0<=delay<=5000 and await slot("stopped",delay)
        print("AltNet QA scheduled stop confirmed",flush=True)
    if fault:
        assert fault.returncode==0 and int(result.strip())>0
        print("AltNet QA interrupted authenticated share after probe",flush=True)
