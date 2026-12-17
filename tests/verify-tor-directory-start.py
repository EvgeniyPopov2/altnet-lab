"""Явная сетевая проверка установленной Ubuntu-сборки в одноразовом домашнем каталоге."""
import asyncio
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time


async def run(build):
    base = Path('/opt/altnet-browser')
    if not re.fullmatch('[a-f0-9]{64}', build) or (base/'BUILD-SHA256').read_text().strip() != build:
        raise RuntimeError('Ожидалась другая сборка')
    sys.path.insert(0, str(base/'Browser/altnet-linux'))
    import reputation_mailbox as mail
    import mailbox_bridge as policy
    # Разрешение берём из реального окружения до создания временного HOME.
    if not policy.direct_allowed():
        raise RuntimeError('Проверка требует разрешённого Tor без моста')
    timings = []
    with tempfile.TemporaryDirectory(prefix='altnet-test-circuit.', dir='/dev/shm') as folder:
        os.environ['HOME'] = folder
        path = Path(folder)/'altnet-mail-directory-v1.bin'
        for expected in (False, True):
            started = time.monotonic()
            with ExitStack() as stack:
                tor, _ = await mail.start_network(stack, policy.direct_allowed, None)
                assert tor._public_directory and tor._public_directory.restored == expected
                established = await mail.circuit(tor, policy.direct_allowed)
                seconds = round(time.monotonic()-started, 2)
                assert established and path.is_file() and path.stat().st_mode & 0o777 == 0o600
                if not expected:
                    stamp = path.stat().st_mtime_ns
                assert stamp == path.stat().st_mtime_ns
                timings.append(dict(seconds=seconds, restored=expected, bytes=path.stat().st_size))
                tmp = tor._root
            assert not tmp.exists()
        assert list(Path(folder).iterdir()) == [path]
    assert not Path(folder).exists()
    print(json.dumps(timings))


if __name__ == '__main__':
    if not __debug__ or len(sys.argv) != 3 or sys.argv[1] != '--live' or os.getuid() == 0:
        raise SystemExit('Запуск от обычного пользователя с --live и SHA-256 установленной сборки')
    asyncio.run(run(sys.argv[2]))
