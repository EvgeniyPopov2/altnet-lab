"""Проверка wheel RECORD и воспроизводимый архив; только локальные входы."""
import base64,csv,gzip,hashlib,io,json,stat,tarfile,zipfile
from pathlib import Path,PurePosixPath
MAX_BYTES=160*1024*1024
MAX_FILES=4000

def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(data):
    return (json.dumps(data, sort_keys=True, indent=2, ensure_ascii=True, allow_nan=False) + '\n').encode()


def pinned(path, digest, size=None):
    raw = Path(path).read_bytes()
    if sha(raw) != digest or (size is not None and len(raw) != size):
        raise ValueError('input digest: ' + Path(path).name)
    return raw


def member(name):
    p = PurePosixPath(name)
    if not name or p.is_absolute() or '..' in p.parts or '\\' in name or ':' in name or str(p) != name.rstrip('/'):
        raise ValueError('unsafe member')
    return str(p)


def wheel_members(raw):
    """Verify all ZIP paths and every RECORD hash before returning any payload."""
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        files = {}
        total = 0
        seen = set()
        for info in z.infolist():
            name = member(info.filename)
            if name in seen:
                raise ValueError('duplicate member')
            seen.add(name)
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode) or (stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR)):
                raise ValueError('special member')
            if info.is_dir():
                continue
            total += info.file_size
            if len(files) >= MAX_FILES or total > MAX_BYTES:
                raise ValueError('wheel quota')
            files[name] = z.read(info)
            if len(files[name]) != info.file_size:
                raise ValueError('member length')
        records = [n for n in files if n.endswith('.dist-info/RECORD')]
        if len(records) != 1:
            raise ValueError('RECORD count')
        rows = list(csv.reader(io.StringIO(files[records[0]].decode('utf-8'))))
        if any(len(r) != 3 for r in rows) or len({r[0] for r in rows}) != len(rows) or {r[0] for r in rows} != set(files):
            raise ValueError('RECORD inventory')
        for name, digest, size in rows:
            if name == records[0]:
                if digest or size:
                    raise ValueError('RECORD self')
                continue
            expected = 'sha256=' + base64.urlsafe_b64encode(hashlib.sha256(files[name]).digest()).rstrip(b'=').decode()
            if digest != expected or str(len(files[name])) != size:
                raise ValueError('RECORD hash')
        return files


def deterministic_archive(files, destination):
    """One exclusive output, stable gzip/PAX metadata and sorted file order."""
    with Path(destination).open('xb') as raw:
        with gzip.GzipFile(filename='', mode='wb', fileobj=raw, mtime=0, compresslevel=9) as gz:
            with tarfile.open(fileobj=gz, mode='w', format=tarfile.PAX_FORMAT) as tar:
                directories = set()
                for name in files:
                    p = PurePosixPath(name)
                    directories.update(str(d) for d in p.parents if str(d) != '.')
                for name in sorted(directories):
                    info = tarfile.TarInfo(name)
                    info.type = tarfile.DIRTYPE
                    info.mode = 0o755
                    info.mtime = 0
                    tar.addfile(info)
                for name, data in sorted(files.items()):
                    member(name)
                    info = tarfile.TarInfo(name)
                    info.size = len(data)
                    info.mode = 0o644
                    info.mtime = 0
                    tar.addfile(info, io.BytesIO(data))

