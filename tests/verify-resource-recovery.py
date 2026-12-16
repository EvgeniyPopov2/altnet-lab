"""Запустить на тестовой Ubuntu с установленной сборкой. Трафик остаётся в локальной паре сокетов."""
import asyncio, socket, time, sys, json, tempfile
from pathlib import Path
sys.path.insert(0,"/opt/altnet-browser/Browser/altnet-linux")
import network_store as net
if Path(net.__file__).resolve().parent!=Path("/opt/altnet-browser/Browser/altnet-linux"):
    raise RuntimeError("Нужна установленная тестовая сборка Ubuntu")

async def check():
    guard=net.ResourceGuard()
    async def stream(delay,count):
        a,b=socket.socketpair()
        a.setblocking(False)
        b.setblocking(False)
        reader,writer=await asyncio.open_connection(sock=a)
        data=b"a"*32768
        async def send():
            for _ in range(count):
                await asyncio.sleep(delay)
                await asyncio.get_running_loop().sock_sendall(b,data)
        task=asyncio.create_task(send())
        start=time.monotonic()
        try:
            for _ in range(count):
                assert await guard.read(reader,len(data),False)==data
            await task
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
            writer.close()
            b.close()
            await writer.wait_closed()
        return dict(seconds=round(time.monotonic()-start,3),bytes=count*len(data),mode=guard.report()["link"],cap=guard.report()["limit"])
    weak=await stream(.29,6)
    strong=await stream(.01,32)
    assert weak["mode"]=="slow" and weak["cap"]==256
    assert strong["mode"]=="stable" and strong["cap"]==0
    # Примеряем разряд и подключение питания без записи в системные каталоги.
    charge=[]
    with tempfile.TemporaryDirectory(dir="/dev/shm") as folder:
        root=Path(folder)
        cell=root/"BAT0";cell.mkdir()
        (cell/"type").write_text("Battery")
        for pct,power in [(66,"Discharging"),(20,"Discharging"),(8,"Discharging"),(8,"Charging")]:
            (cell/"capacity").write_text(str(pct))
            (cell/"status").write_text(power)
            guard.update(None,*net.battery_state(root),5000)
            r=guard.report()
            charge.append([r["battery"],r["limit"],r["hold"]])
    assert charge==[[66,0,False],[20,512,False],[8,512,True],[8,0,False]]
    print(json.dumps(dict(localPipe=[weak,strong],batteryFixture=charge)))
if __name__=="__main__":
    asyncio.run(asyncio.wait_for(check(),12))
