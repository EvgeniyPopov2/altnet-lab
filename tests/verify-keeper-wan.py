"""Координатор одноразового испытания. Запускается только на стенде с известными ключами ВМ."""
from contextlib import ExitStack
import importlib.util
import json
from pathlib import Path
import re
import runpy
import shlex
import time

HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location("six",HERE/"verify-attachment-six.py")
six=importlib.util.module_from_spec(spec)
spec.loader.exec_module(six)


class Gate:
    def __init__(self,stack,client,slot,code,*,extended=False,large=False,live=False,peers=False):
        uri=six.run(client,"cat /run/yggdrasil/altnet-loopback.uri")
        key=re.fullmatch(r"tls://127\.0\.0\.1:17910\?key=([a-f0-9]{64})",uri)
        assert key
        source=(HERE/"keeper-wan-gate.py").read_text("utf-8")
        assert not large or extended
        duration=5400 if large else 2520 if extended else 1830
        self.i,self.o,_=client.exec_command(f"sudo -n -u debian-tor timeout {duration} python3 -IBu -c "+shlex.quote(source)+(" peers" if peers else " live" if live else ""),timeout=30)
        stack.callback(self.close)
        self.invite=dict(json.loads(self.o.readline()),key=key[1],code=code,n=slot)
    def exchange(self,slot,**request):
        self.i.write(json.dumps(dict(request,slot=slot))+"\n")
        self.i.flush()
        return json.loads(self.o.readline())
    def close(self):
        self.i.close()
        self.o.channel.shutdown_write()
        self.o.read()
        assert self.o.channel.recv_exit_status()==0


def verify(directory,delivery,size=8400001):
    """delivery открывает два защищённых задания, проверяет их состояние и отзывает приглашения."""
    assert __debug__ and 8*1024**2<=size<=16*1024**2
    assert not (directory/"wan.json").exists()
    six.prepare(directory)
    code=runpy.run_path(str(HERE/"keeper-wan-ubuntu.py"))["modules"]()
    def trial(apps,request,event,ids,pairs,hosts,size):
        with ExitStack() as stack:
            gates={n:Gate(stack,apps[vm].c,n,code) for n,vm in ((4,1),(5,3))}
            spares={n:Gate(stack,apps[3 if n==4 else 1].c,n,code) for n in gates}
            def offer(n,slot,data):
                for gate in (gates[n],spares[n]):gate.exchange(slot,value=data)
            for n,g in gates.items():
                # Второй путь к той же группе не является ещё одним хранилищем.
                g.invite["backup"]=spares[n].invite
                offer(n,"config",dict(ids=ids,size=size))
            status=stack.enter_context(delivery({k:g.invite for k,g in gates.items()}))
            event("started",True)
            def wait(n,slot,limit=300):
                deadline=time.monotonic()+limit
                check=time.monotonic()
                while time.monotonic()<deadline:
                    value=gates[n].exchange(slot) or spares[n].exchange(slot)
                    if value is not None:return value
                    if time.monotonic()>=check:
                        status()
                        check=time.monotonic()+12
                    time.sleep(2)
                raise TimeoutError((n,slot))
            hello={}
            for n in gates:
                hello[n]=wait(n,"hello",480)
                event("runnerJoined",n)
            assert len({r["ip"] for r in hello.values()}|{a.address for a in apps.values()})==5
            assert len({r["pin"] for r in hello.values()}|{a.reply["pin"] for a in apps.values()})==5
            event("distinctEndpoints",5)
            routes=[[apps[n].address,apps[n].reply["pin"],apps[n].reply["ports"][str(i)]]
                    if n in apps else [hello[n]["ip"],hello[n]["pin"],17908+i] for i,n in enumerate(hosts)]
            for n in (*apps,*gates):
                link=dict(pairs={k:pairs[k] for k,h in enumerate(hosts) if h==n},routes=routes)
                if n in apps:assert request(n,cmd="link",**link)
                else:offer(n,"link",link)
            for n in gates:
                assert wait(n,"ready") is True
                event("runnerReady",n)
            event("authenticated",True)
            assert request(3,cmd="permit")
            choice=request(1,cmd="place")
            picks=choice["selected"]
            assert sorted(hosts[k] for k in picks)==[3,4,5]
            assert sorted(hosts[k] for k in choice["strict"])==[3,4,5] and choice["refused"]
            event("placement",choice)
            for n in apps:assert request(n,cmd="members",picks=picks)
            blocks=request(1,cmd="send")["blocks"]
            event("encrypted",blocks)
            [local]=[k for k in picks if k<2]
            parts={3:request(3,cmd="deposit",k=local)}
            for n in gates:
                # Отправитель обслуживает одну выдачу, без взаимного вытеснения запросов.
                offer(n,"take",picks)
                parts[n]=wait(n,"stored",290)
                event("runnerStored",dict(node=n,**parts[n]))
            assert all(p["bytes"]==blocks*98312 and hosts[picks[p["lane"]]]==n for n,p in parts.items())
            event("stored",parts)
            assert request(1,cmd="finish") and apps[1].output.channel.recv_exit_status()==0
            assert request(3,cmd="stop",roles=[0,1])==[0,1]
            event("senderAndLocalKeepersOffline",True)
            def recover(offline,expected):
                row=request(2,cmd="pair",offline=offline)
                assert sorted(hosts[k] for k in row["providers"].values())==expected
                assert row["bytes"]==size and row["blocks"]==blocks and row["sha256"] and row["gcm"] and row["verifiedHeader"]
                return row
            event("cloudOnly",recover([0,1],[4,5]))
            event("repair",request(3,cmd="restore-wan",k=local))
            offer(4,"finish",True)
            assert wait(4,"closed",90) is True
            event("firstCloudOffline",True)
            event("localAndCloud",recover([2,3],[3,5]))
            offer(5,"finish",True)
            assert wait(5,"closed",90) is True
            for n in (2,3):assert request(n,cmd="finish")
            event("runnersDetached",True)
        event("gatesClosed",True)
    six.step(size,"wan",[],False,wan=trial)
