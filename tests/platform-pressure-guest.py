"""Нагрузочная проверка хранилища. Запускать только через verify-platform-load.py."""
import asyncio
import errno
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time

MIB = 2 ** 20
BASE = Path("/opt/altnet-browser/Browser/altnet-linux")


def check_environment():
    # До выделения памяти и заполнения диска независимо проверяем оба предела.
    assert __debug__ and os.getuid() != 0 and os.environ["HOME"] == "/dev/shm"
    entry, = [line[3:] for line in Path("/proc/self/cgroup").read_text().splitlines() if line.startswith("0::")]
    assert entry.startswith("/") and ".." not in entry.split("/")
    group = Path("/sys/fs/cgroup") / entry.lstrip("/")
    assert int((group/"memory.max").read_text()) == 512*MIB
    assert (group/"memory.swap.max").read_text().strip() == "0"
    assert any(line.split()[4] == "/mnt" and " - tmpfs " in line
               for line in Path("/proc/self/mountinfo").read_text().splitlines())
    fs = os.statvfs("/mnt")
    assert fs.f_blocks*fs.f_frsize == 12*MIB and fs.f_bavail*fs.f_frsize > 10*MIB
    return group


def allocate(group):
    used = int((group/"memory.current").read_text())
    size = 512*MIB - used - 144*MIB
    assert 180*MIB < size < 370*MIB
    data = bytearray(size)
    for i in range(0, len(data), 4096):
        data[i] = 1
    return data


async def cycle(net, group, state, window, hold):
    async def sample():
        window.resources.next_sample = 0
        assert await window.probe()
        r = window.resources.report()
        return dict(ram=r["ram"], available=r["available"], full=r["full"],
                    memory=window.resources.empty_ram, read=window.allows(), write=window.allows(True),
                    cpu=r["cpu"], critical=window.resources.critical)

    async def after_cpu_recovers():
        # При CPU >=96% в двух замерах подряд должны остановиться оба
        # направления, даже если проверяем только заполнение диска.
        state = await sample()
        waits = 0
        while state["critical"] and waits < 12:
            assert not state["read"] and not state["write"]
            await asyncio.sleep(.25)
            state = await sample()
            waits += 1
        assert not state["critical"], "CPU did not recover"
        return dict(state, cpuWaits=waits)

    start = await after_cpu_recovers()
    assert start["read"] and start["write"]
    data = allocate(group)
    await asyncio.sleep(.2)
    ram = await sample()
    remaining = 512-int((group/"memory.current").read_text())//MIB
    assert 90 <= remaining <= 170
    # Включаем место на изолированном томе. Файлы рабочего пользователя недоступны.
    net.configure(str(state), 8*MIB, 0, state=state)
    before = net.window_budget(state,window.token)
    files = {f.name:hashlib.sha256(f.read_bytes()).digest() for f in state.iterdir() if f.is_file()}
    with tempfile.TemporaryFile(dir="/mnt") as pad:
        try:
            os.posix_fallocate(pad.fileno(),0,os.statvfs("/mnt").f_bavail*os.statvfs("/mnt").f_frsize)
            assert os.statvfs("/mnt").f_bavail == 0
            both = await sample()
            try:
                await window.debit(1024,False)
            except OSError as err:
                assert err.errno == errno.ENOSPC
            else:
                raise AssertionError("Списание на полном томе не отклонено")
            assert net.window_budget(state,window.token) == before
            assert files == {f.name:hashlib.sha256(f.read_bytes()).digest() for f in state.iterdir() if f.is_file()}
            await asyncio.sleep(hold)
            del data
            await asyncio.sleep(.25)
            disk = await after_cpu_recovers()
        finally:
            pad.truncate(0)
    net.configure(str(state), 0, 0, state=state)
    recovered = await after_cpu_recovers()
    await window.debit(1024,False)
    after = net.window_budget(state,window.token)
    assert after["received"] == before["received"]+1024 and after["serial"] == before["serial"]+1
    ok = (ram["ram"] == 512 and ram["memory"] and not ram["read"] and not ram["write"]
          and both["full"] and both["memory"] and not both["read"] and not both["write"]
          and disk["full"] and not disk["memory"] and not disk["read"] and disk["write"]
          and not recovered["full"] and recovered["read"] and recovered["write"])
    return dict(ok=ok, before=start, ram=ram, remainingMiB=remaining, both=both, disk=disk,
                recovered=recovered, enospc=True, unchanged=True, chargedAfterRetry=1024)


def cpu_wait():
    try:
        some = Path("/proc/pressure/cpu").read_text().splitlines()[0]
        return int(some.split("total=")[1])
    except (OSError, ValueError, IndexError):
        return None


async def main():
    if not __debug__:
        raise RuntimeError("Требуются проверки assert")
    group = check_environment()
    sys.path.insert(0,str(BASE))
    import network_store as net
    assert Path(net.__file__).resolve().parent == BASE
    candidate = globals().get("candidate")
    if candidate:
        # Используется тот же модуль с зависимостями установленного клиента.
        # Подмена выполняется только в памяти этого одноразового процесса.
        exec(compile(candidate, "candidate/network_store.py", "exec"), net.__dict__)
    with tempfile.TemporaryDirectory(dir="/mnt") as folder:
        state = net.STATE = Path(folder)
        token = "4"*64
        with net.policy_lock(state):
            net.monthly(state,token,change=dict(mode="auto",limitMiB=2))
        window = net.TransferWindow(token)
        for _ in range(rounds):
            start, waiting = time.monotonic(), cpu_wait()
            result = await cycle(net,group,state,window,hold)
            end = cpu_wait()
            result["durationMs"] = round(1000*(time.monotonic()-start))
            if waiting is not None and end is not None:
                result["cpuSomeMs"] = round((end-waiting)/1000)
            print(json.dumps(result),flush=True)
            await asyncio.sleep(.35)
    events = dict(line.split() for line in (group/"memory.events").read_text().splitlines())
    assert events["oom"] == events["oom_kill"] == "0"


if __name__ == "__main__":
    asyncio.run(main())
