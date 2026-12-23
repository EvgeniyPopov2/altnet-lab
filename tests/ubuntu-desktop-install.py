"""Проверка двух подписанных сборок в отдельном пространстве монтирования Ubuntu."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

base = Path(__file__).resolve().parent
app = Path("/opt/altnet-browser")
control = app / "altnet-setup"
sketch = """
import json, runpy
from pathlib import Path
def upgrade():
    print('READY',flush=True)
    assert input()=='DONE'
audit=runpy.run_path('/tmp/cases/ubuntu-client-audit.py')
result=audit['test'](Path('/tmp/home'),between_sessions=upgrade)
print('RESULT',json.dumps(result),flush=True)
"""


def digest(path):
    with path.open('rb') as stream:
        h = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
        return h.hexdigest()


def command(*args, fail=False):
    p = subprocess.run(args, timeout=180, capture_output=True, text=True)
    if (p.returncode == 0) == fail:
        raise RuntimeError(str(args[1:]) + " " + str(p.returncode) + p.stderr[-500:])
    return p.stdout


def record(user):
    return {f.relative_to(user).as_posix(): digest(f) for f in user.rglob("*")
            if f.is_file() and not f.is_symlink()}


def replace_tail(setup, tail):
    with setup.open("r+b") as output:
        output.seek(-len(tail), 2)
        output.write(tail)


def test(setup, expected, previous):
    # Вызов только из одноразового пространства. Не трогаем установленный пакет.
    assert os.geteuid() == 0 and not app.exists() and not setup.exists()
    for mount in ["/opt", "/tmp", "/usr/local/share/applications"]:
        assert command("findmnt", "-n", "-o", "FSTYPE", "--mountpoint", mount).strip() == "tmpfs"
    cases = Path("/tmp/cases")
    cases.mkdir()
    for name in ["ubuntu-client-audit.py", "ubuntu-workspace.py", "ubuntu-password-driver.py", "tor-native-ui.py"]:
        shutil.copyfile(base / name, cases / name)
    shutil.copyfile(base / "setup.run", setup)
    assert digest(setup) == expected
    if base.parent == Path("/dev/shm") and base.name.startswith("altnet-setup."):
        (base / "setup.run").unlink()
    setup.chmod(0o700)
    before = (base / "earlier").read_bytes()
    with setup.open("rb") as stream:
        stream.seek(-len(before), 2)
        final = stream.read()
    replace_tail(setup, before)
    assert digest(setup) == previous
    command(setup, "verify")
    command(setup, "--reuse-network")
    initial = command(control, "check")
    print("first", initial.strip(), flush=True)
    replace_tail(setup, final)
    assert digest(setup) == expected
    env = ["env", "HOME=/tmp/home", "XDG_RUNTIME_DIR=/tmp/user", "TMPDIR=/tmp"]
    runner = ["unshare", "--net", "sh", "-ec", 'ip link set lo up;exec "$@"', "qa",
              "runuser", "-u", "vagrant", "--", *env, "timeout", "440", "dbus-run-session", "--",
              "xvfb-run", "-a", "-s", "-screen 0 1440x1000x24 -nolisten tcp", "python3", "-IBu", "-c", sketch]
    with subprocess.Popen(runner, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
        result = None
        updated = False
        for line in proc.stdout:
            print(line.rstrip(), flush=True)
            if line.strip() == "READY":
                assert not updated
                home = Path("/tmp/home/appdata/altnet")
                saved = record(home)
                assert saved
                command(setup, "--reuse-network")
                assert initial != command(control, "check")
                assert saved == record(home)
                print("upgrade", len(saved), flush=True)
                replace_tail(setup, before)
                command(setup, "--reuse-network", fail=True)
                replace_tail(setup, final)
                command(control, "check")
                broken = app / "altnet-logo.png"
                broken.write_bytes(b"corrupted")
                command(control, "check", fail=True)
                command(setup, "--reuse-network")
                command(control, "check")
                assert saved == record(home)
                # На стенде код и резервная сборка находятся в ОЗУ. До второго
                # запуска освобождаем одноразовый пакет и повреждённое дерево.
                assert digest(setup) == expected
                setup.unlink()
                bad, = Path("/opt/.altnet-desktop").glob("stage-*/old")
                assert bad.resolve() == bad and (bad / "altnet-logo.png").read_bytes() == b"corrupted"
                shutil.rmtree(bad)
                print("repair and downgrade rejection", flush=True)
                updated = True
                proc.stdin.write("DONE\n")
                proc.stdin.flush()
            if line.startswith("RESULT "):
                result = json.loads(line[7:])
        assert proc.wait(45) == 0 and result and updated
    print("INSTALL_PASS", json.dumps(dict(result, profileFiles=len(saved), upgrade=True, repair=True, rejectDowngrade=True)))


if __name__ == "__main__":
    # Установщик читается с диска как при обычной установке. Дома пользователей
    # не затрагиваются. Это важно на машинах с 2 ГБ без раздела подкачки.
    with tempfile.TemporaryDirectory(prefix="altnet-setup-", dir="/var/tmp") as tmp:
        test(Path(tmp) / "test.run", *sys.argv[1:])
