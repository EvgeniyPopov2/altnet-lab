"""Проверка изолированной службы Ubuntu с настоящим Tor и временным разрешением."""
import asyncio
from contextlib import suppress
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch


async def check(installation, root):
    sys.path.insert(0,str(installation/'Browser/altnet-linux'))
    import bridge_runtime as runtime
    import mailbox_bridge as mailbox
    from bridge_manager import Manager

    runtime.STATE=mailbox.STATE=root/'state'
    runtime.ENABLE=runtime.STATE/'enabled'
    runtime.RUNTIME=root/'run'
    mailbox.CONTROL=runtime.RUNTIME/'control'
    runtime.STATE.mkdir(mode=0o700)
    runtime.atomic_json(runtime.ENABLE,True)
    instances=[]
    def create(*args,**kwargs):
        manager=Manager(*args,**kwargs)
        instances.append(manager)
        return manager

    def seconds(start):
        return round(time.monotonic()-start,2)

    async def connected(previous=None):
        deadline=time.monotonic()+240
        while time.monotonic()<deadline:
            if service.done():
                await service
                raise RuntimeError('Служба остановилась')
            if instances and mailbox.CONTROL.is_socket():
                manager=instances[0]
                active=manager.active
                if active and active is not previous and manager.active_port and not manager.misses:
                    lease=await asyncio.to_thread(mailbox.BridgeLease)
                    if manager.active is active and lease.current():
                        return active,lease
                    lease.close()
            await asyncio.sleep(.2)
        raise TimeoutError('Нет подтверждённого маршрута')

    begin=time.monotonic()
    result={}
    with patch.object(runtime,'Manager',create):
        service=asyncio.create_task(runtime.serve())
        lease=renewed=None
        try:
            first,lease=await connected()
            assert len(instances)==1
            manager=instances[0]
            assert first.directory.resolve().parent==runtime.STATE and manager.mailbox_readers==1
            result['first']=seconds(begin)
            print(json.dumps(result),flush=True)

            def unavailable():
                with manager.lock:
                    assert manager.active is first and manager.active_port and not manager.misses
                    for _ in range(2):
                        manager.route_result(first,manager.active_port,'unreachable')
                    assert not manager.queued and not manager.candidate and manager.checks['deferred']
            # Имитируются лишь два отрицательных результата HTTPS-проверки.
            await asyncio.to_thread(unavailable)
            assert lease.current()
            result['exitFailureKeptLease']=True

            # Удерживаем блокировку дольше срока разрешения, пока идёт опрос статуса.
            entered=asyncio.Event()
            loop=asyncio.get_running_loop()
            def slow_manager():
                with manager.lock:
                    loop.call_soon_threadsafe(entered.set)
                    time.sleep(5)
            slow=asyncio.create_task(asyncio.to_thread(slow_manager))
            await asyncio.wait_for(entered.wait(),10)
            async def status():
                with suppress(TimeoutError):
                    await asyncio.to_thread(runtime.rpc,'status')
            request=asyncio.create_task(status())
            # Как и наблюдатель PrivateTorSession, считываем отметки через 200 мс.
            while not slow.done():
                await asyncio.sleep(.2)
                assert lease.current()
            await request
            await slow
            assert manager.active is first and first.process.poll() is None and lease.current()
            result['slowStatusKeptLease']=True
            print(json.dumps(result),flush=True)

            # Только собственный дочерний процесс в новом каталоге в /dev/shm.
            cfg=Path(first.process.args[-1]).resolve(strict=True)
            assert cfg==first.directory/'torrc' and cfg.parent.parent==root/'state'
            assert first.process.args[:2]==['/usr/bin/tor','-f'] and manager.active is first
            outage=time.monotonic()
            first.process.terminate()
            await asyncio.to_thread(first.process.wait,8)
            while lease.current() and seconds(outage)<6:
                await asyncio.sleep(.05)
            assert not lease.current() and not mailbox.direct_allowed()
            result['revoked']=seconds(outage)
            print(json.dumps(result),flush=True)
            other,renewed=await connected(first)
            assert other.directory!=first.directory and renewed.current() and not lease.current()
            assert manager.health.ready and manager.health.bridges_enabled and manager.health.established
            assert not mailbox.direct_allowed() and manager.checks['process']>=1
            result.update(recovered=seconds(outage),checks=manager.checks.copy(),accepted=True)
        finally:
            if lease:lease.close()
            if renewed:renewed.close()
            service.cancel()
            with suppress(asyncio.CancelledError):
                await service
    assert not list(runtime.STATE.glob('session-*')) and not mailbox.CONTROL.exists()
    return result


if __name__=='__main__':
    if not __debug__ or os.getuid()==0 or not sys.platform.startswith('linux'):
        raise RuntimeError('Нужен обычный пользователь Ubuntu и включённые проверки')
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix='alt-bridge-qa-',dir='/dev/shm') as name:
        root=Path(name).resolve(strict=True)
        assert root.parent==Path('/dev/shm')
        os.environ['HOME']=os.environ['TMPDIR']=name
        result=asyncio.run(check(Path(sys.argv[1]).resolve(strict=True),root))
    print(json.dumps(result),flush=True)
