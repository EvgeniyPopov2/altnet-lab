"""Проверка срыва старта одного изолированного Tor. Системные службы не затрагиваются."""
import asyncio
from contextlib import ExitStack
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import time
from unittest.mock import patch
import zipfile


async def run(browser):
    helper = runpy.run_path(str(Path(__file__).with_name('verify-windows-mailbox.py')))
    qa = helper['qa']
    exe = browser.resolve(strict=True)
    assert __debug__ and sys.platform == 'win32' and exe.name == 'firefox.exe'
    assert exe.is_relative_to(qa['QA'].resolve(strict=True))
    assert exe.parents[1].name.startswith('altnet-bundled-workspace-')
    assert Path(tempfile.gettempdir()).drive.upper() == 'H:'
    # Между перезапусками у теста профилей нет живых процессов, но ещё
    # действует проверка эксклюзивного владения сборкой и временной папкой.
    if helper['owned'](exe) or any(Path(tempfile.gettempdir()).glob('alt-win-qa-*')):
        raise SystemExit('Дождитесь завершения теста профилей или оценок.')
    folder = exe.parent/'altnet-mail'
    with zipfile.ZipFile(exe.parent/'omni.ja') as z:
        assert 'altnet-native/installed.json' not in z.namelist()
        manifest = json.loads(z.read('altnet-native/mail.json'))
    assert {p.relative_to(folder).as_posix():qa['sha'](p)
            for p in folder.rglob('*') if p.is_file()} == manifest
    assert json.loads((folder/'catalog.json').read_text(encoding='ascii'))['client'] is None
    os.environ.pop('ALTNET_MAIL_CACHE_PROFILE',None)
    sys.path.insert(0,str(folder))
    import reputation_mailbox as mail
    import mailbox_bridge as bridges
    assert all(Path(m.__file__).parent == folder for m in (mail,bridges,mail.platform_tor))
    assert not bridges.direct_allowed()
    start = mail.started
    sessions = []
    elapsed = []
    begin = time.monotonic()

    def closed(tor):
        return tor._proc is None and not tor._root.exists()

    async def interrupted(stack, mode, current, bridge):
        assert mode == 'bridge' and current() and len(sessions) < 2
        assert all(closed(t) for t in sessions)
        tor = await start(stack,mode,current,bridge)
        sessions.append(tor)
        with tor.controller() as (_, stream):
            assert b'UseBridges=1' in mail.command(stream,b'GETCONF UseBridges').splitlines()
            if len(sessions)==1:
                # Контроллер только что созданного тестового процесса.
                mail.command(stream,b'SETCONF DisableNetwork=1')
                assert b'DisableNetwork=1' in mail.command(stream,b'GETCONF DisableNetwork').splitlines()
        elapsed.append(round(time.monotonic()-begin,2))
        return tor

    with ExitStack() as stack, patch.object(mail,'started',interrupted):
        lease = bridges.BridgeLease()
        stack.callback(lease.close)
        tor, kind = await mail.start_network(stack,lease.current,lease)
        assert len(sessions)==2 and sessions[-1] is tor and tor.ready()
        assert kind in ('obfs4','snowflake') and 45 <= elapsed[1] < 95
        ready = round(time.monotonic()-begin,2)
    assert all(closed(t) for t in sessions)
    return dict(testOnly=True,accepted=True,handler=manifest['reputation_mailbox.py'],
                bridgeModule=manifest['mailbox_bridge.py'],networkPausedFirst=True,
                starts=elapsed,ready=ready,transport=kind,clean=True)


if __name__ == '__main__':
    if not __debug__ or len(sys.argv)!=3 or Path(sys.argv[2]).resolve().drive.upper()!='H:' or Path(sys.argv[2]).exists():
        raise SystemExit(2)
    result = asyncio.run(run(Path(sys.argv[1])))
    with Path(sys.argv[2]).open('x',encoding='utf-8') as out:
        json.dump(result,out,indent=2)
    print(result)
