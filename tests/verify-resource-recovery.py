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
    sensors=[]
    with tempfile.TemporaryDirectory(dir="/dev/shm") as folder:
        root=Path(folder)
        zone=root/"thermal"/"thermal_zone0"
        zone.mkdir(parents=True)
        (zone/"type").write_text("cpu-thermal")
        for total,free,temp,cores in [(8192,3600,65,4),(8192,600,65,4),(8192,180,65,4),
            (8192,3600,65,4),(8192,3600,82,4),(8192,3600,91,4),(8192,3600,84,4),
            (8192,3600,69,4),(4096,2200,69,4),(8192,3600,69,2)]:
            (zone/"temp").write_text(str(temp*1000))
            (root/"meminfo").write_text(f"MemTotal: {total*1024} kB\nMemAvailable: {free*1024} kB\n")
            guard.metrics(*net.memory_state(root/"meminfo"),net.temperature(root),cores)
            r=guard.report()
            assert (r["ram"],r["available"],r["temp"])==(total,free,temp)
            sensors.append([r["limit"],r["hold"],r["flags"]])
        assert sensors==[[0,False,[]],[512,False,["memory"]],[512,True,["memory"]],[0,False,[]],
                         [512,False,["heat"]],[512,True,["heat"]],[512,True,["heat"]],[0,False,[]],
                         [512,False,["eco"]],[512,False,["eco"]]]
        # Отдельный каталог на временном томе, без данных рабочего профиля.
        original=net.STATE
        try:
            net.STATE=root/"quota"
            key="3"*64
            with net.policy_lock():
                net.monthly(net.STATE,key,change=dict(mode="auto",limitMiB=1))
            for upload in (True,False,True,False):
                await net.TransferWindow(key).debit(256*1024,upload)
            try:await net.TransferWindow(key).debit(1,False)
            except ValueError:pass
            else:raise AssertionError("Допущен лишний байт")
            receipt=net.window_budget(net.STATE,key)
            assert receipt["sent"]==receipt["received"]==512*1024 and receipt["blocked"]
        finally:net.STATE=original
    return dict(localPipe=[weak,strong],batteryFixture=charge,sensorFixture=sensors,quota=receipt)

def budget_worker(root,key,barrier,upload):
    barrier.wait(timeout=5)
    for _ in range(8):
        try:net.window_budget(root,key,(upload,65536))
        except ValueError as exc:
            if "месячного остатка" not in str(exc):raise

def concurrent_budget():
    import multiprocessing
    from unittest.mock import patch
    ctx=multiprocessing.get_context("fork")
    with tempfile.TemporaryDirectory(dir="/dev/shm") as folder:
        root=Path(folder)
        key="4"*64
        with net.policy_lock(root):
            net.monthly(root,key,change=dict(mode="eco",limitMiB=1))
        barrier=ctx.Barrier(4)
        workers=[ctx.Process(target=budget_worker,args=(root,key,barrier,bool(i%2))) for i in range(4)]
        for proc in workers:proc.start()
        for proc in workers:
            proc.join(7)
            if proc.is_alive():
                proc.terminate()
                proc.join()
            assert proc.exitcode==0
        row=net.window_budget(root,key)
        assert row["blocked"] and row["received"]+row["sent"]==1048576 and row["serial"]==17
        # Сдвиг месяца только внутри процесса проверки.
        with patch.object(net.time,"strftime",return_value="9999-12"):
            fresh=net.window_budget(root,key)
            assert fresh["received"]==fresh["sent"]==0 and not fresh["blocked"]
            assert fresh["limitMiB"]==1 and fresh["mode"]=="eco"
            net.window_budget(root,key,(False,37))
        assert net.window_budget(root,key)["received"]==37
        return dict(workers=4,requested=32,accepted=row["serial"]-1,bytes=row["sent"]+row["received"],
                    nextMonth=True,rollbackProtected=True)

if __name__=="__main__":
    race=concurrent_budget()
    print(json.dumps(dict(asyncio.run(asyncio.wait_for(check(),12)),concurrentBudget=race)))
