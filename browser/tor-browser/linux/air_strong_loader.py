"""Optional offline Strong test component. No network or import-path discovery."""
import asyncio
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import stat
import struct
import sys

MANIFEST_SHA = '751392095b6ac2925b8adc74bd43d5601101cde470a8760f59131cb548234704'
MAX_BYTES = 160 * 1024 * 1024
MAX_FILES = 4000
ROOT = Path(__file__).absolute().parent / 'air-strong-test'
PYTHON = Path('/usr/bin/python3.10')


def trusted_read(path, limit, *, metadata_only=False):
    """All ancestors and the opened inode must be root-owned and non-writable."""
    path = Path(path).absolute()
    if '..' in path.parts:
        raise ValueError('path')
    for parent in reversed(path.parents):
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError('parent')
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_uid != 0 or before.st_mode & 0o022:
        raise ValueError('file')
    if before.st_size > limit:
        raise ValueError('size')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(fd, 'rb') as stream:
        opened = os.fstat(stream.fileno())
        if (opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns) != (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns):
            raise ValueError('changed')
        if metadata_only:
            return b''
        raw = stream.read(limit + 1)
        after = os.fstat(stream.fileno())
        if len(raw) != before.st_size or (after.st_size, after.st_mtime_ns, after.st_ctime_ns) != (opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns):
            raise ValueError('changed')
    return raw


def supported():
    if (sys.platform != 'linux' or platform.python_implementation() != 'CPython'
            or sys.version_info[:2] != (3, 10) or platform.machine() != 'x86_64'
            or struct.calcsize('P') != 8 or sys.byteorder != 'little'):
        return False
    text = trusted_read(Path('/usr/lib/os-release'), 8192).decode('utf-8')
    values = dict(line.split('=', 1) for line in text.splitlines() if '=' in line)
    return values.get('ID', '').strip('"') == 'ubuntu' and values.get('VERSION_ID', '').strip('"') == '22.04'


def verify_payload(*, parent_only=False):
    raw = trusted_read(ROOT / 'manifest.json', 2 * 1024 * 1024)
    if hashlib.sha256(raw).hexdigest() != MANIFEST_SHA:
        raise ValueError('manifest')
    data = json.loads(raw)
    if data['schema'] != 'altnet-strong-test-addon-v1' or data['nativeReady'] is not True:
        raise ValueError('native-proof-pending')
    files = data['files']
    if not 5 < len(files) <= MAX_FILES or sum(x['bytes'] for x in files.values()) > MAX_BYTES:
        raise ValueError('quota')
    # The event loop reads only two small pure modules. The owned child checks
    # the complete runtime/model before importing any optional native library.
    if parent_only:
        verified = {}
        for name in ('air_strong.py', 'air_noise_worker.py'):
            row = files[name]
            content = trusted_read(ROOT / name, min(row['bytes'], 65536))
            if len(content) != row['bytes'] or hashlib.sha256(content).hexdigest() != row['sha256']:
                raise ValueError('digest')
            verified[name] = content
        return verified
    expected = set(files) | {'manifest.json'}
    actual = set()
    for folder, dirs, names in os.walk(ROOT, followlinks=False):
        for name in dirs:
            info = (Path(folder) / name).lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
                raise ValueError('directory')
        for name in names:
            actual.add((Path(folder) / name).relative_to(ROOT).as_posix())
            if len(actual) > MAX_FILES + 1:
                raise ValueError('quota')
    if actual != expected:
        raise ValueError('inventory')
    verified = {}
    for name, row in files.items():
        rel = PurePosixPath(name)
        if rel.is_absolute() or '..' in rel.parts or '\\' in name or ':' in name or str(rel) != name:
            raise ValueError('member')
        content = trusted_read(ROOT / name, row['bytes'])
        if len(content) != row['bytes'] or hashlib.sha256(content).hexdigest() != row['sha256']:
            raise ValueError('digest')
        if name in ('air_strong.py', 'air_noise_worker.py', 'air_dpdf_ceiling.py'):
            verified[name] = content
    return verified


def namespace(name, raw):
    space = {'__name__': '_altnet_optional_' + name[:-3], '__file__': str(ROOT / name)}
    exec(compile(raw, str(ROOT / name), 'exec'), space)
    return space


def factory():
    """Return a fresh-pipeline factory, or None without importing optional code."""
    try:
        if not supported():
            return None
        verified = verify_payload(parent_only=True)
        trusted_read(PYTHON, 32 * 1024 * 1024, metadata_only=True)
        pipeline = namespace('air_strong.py', verified['air_strong.py'])['StrongPipeline']
        worker = namespace('air_noise_worker.py', verified['air_noise_worker.py'])['NoiseWorker']
        loader = Path(__file__).absolute()
        loader_sha = hashlib.sha256(trusted_read(loader, 65536)).hexdigest()
    except Exception:
        return None
    # -I ignores PYTHON*; -S prevents site/.pth execution. Only verified runtime
    # is appended in the child, after a second complete content/permission check.
    bootstrap = "import hashlib,sys; p=sys.argv[1]; b=open(p,'rb').read(65537); assert len(b)<=65536 and hashlib.sha256(b).hexdigest()==sys.argv[2]; n={'__file__':p,'__name__':'_strong_child'}; exec(compile(b,p,'exec'),n); n['child'](int(sys.argv[3]))"
    command = [str(PYTHON), '-I', '-S', '-B', '-c', bootstrap, str(loader), loader_sha]
    clean_env = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8',
                 'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '1',
                 'MKL_NUM_THREADS': '1', 'NUMEXPR_NUM_THREADS': '1'}

    async def spawn(*args, **kwargs):
        kwargs['env'] = dict(clean_env)
        kwargs['cwd'] = '/'
        return await asyncio.create_subprocess_exec(*args, **kwargs)

    def create(filter_factory):
        return pipeline(filter_factory, worker(command, delay_samples=2880, spawn=spawn))
    return create


def child(parent_pid):
    if not supported() or not sys.flags.isolated or not sys.flags.no_site or not sys.dont_write_bytecode:
        raise SystemExit(2)
    small = verify_payload(parent_only=True)
    # Arm the inherited parent-death contract before scanning the full payload.
    # It checks getppid both before/after prctl, so an already-dead owner fails.
    namespace('air_noise_worker.py', small['air_noise_worker.py'])['parent_lifetime'](parent_pid)
    verified = verify_payload()
    sys.path[:0] = [str(ROOT), str(ROOT / 'runtime')]
    # The frozen entry receives exactly its original argv contract. Model load
    # remains inside its factory, never in the browser's event loop.
    sys.argv[:] = [str(ROOT / 'air_dpdf_ceiling.py'), str(parent_pid)]
    space = {'__name__': '__main__', '__file__': sys.argv[0]}
    exec(compile(verified['air_dpdf_ceiling.py'], sys.argv[0], 'exec'), space)
