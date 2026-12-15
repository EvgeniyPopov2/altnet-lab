"""Сверить интерфейс и составить список файлов для проверок установленной сборки AltNet."""
import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import tarfile
import zipfile


def check_ui(archive, dist, *, linux):
    prefix = 'altnet-workspace-client/'
    names = [name for name in archive.namelist() if name.startswith(prefix)]
    expected = {prefix + f.relative_to(dist).as_posix(): f for f in dist.rglob('*') if f.is_file()}
    if not (dist / 'index.html').is_file() or sorted(expected) != sorted(names):
        raise ValueError('Состав интерфейса отличается от сборки')
    for name, file in expected.items():
        data = file.read_bytes()
        if linux and name == prefix + 'index.html':
            data = data.replace(b'<head>', b'<head><meta name="altnet-native-storage" content="1">', 1)
        if archive.read(name) != data:
            raise ValueError('Отличается ресурс интерфейса ' + name)
    return len(names)


def digest(stream):
    h = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b''):
        h.update(chunk)
    return h.hexdigest()


def manifest(package, dist):
    entries = {}
    with package.open('rb') as raw:
        sha = digest(raw)
        raw.seek(0)
        with tarfile.open(fileobj=raw, mode='r|gz') as archive:
            for member in archive:
                path = PurePosixPath(member.name)
                if (not path.parts or path.parts[0] != 'altnet-browser' or '..' in path.parts
                        or member.mode & 0o6000 or not (member.isdir() or member.isfile())):
                    raise ValueError('Некорректная запись архива')
                if member.isdir():
                    continue
                name = path.relative_to('altnet-browser').as_posix()
                if name in entries or name in ('.', 'BUILD-SHA256'):
                    raise ValueError('Недопустимый путь')
                with archive.extractfile(member) as src:
                    if name == 'Browser/omni.ja':
                        content = src.read()
                        with zipfile.ZipFile(io.BytesIO(content)) as z:
                            check_ui(z, dist, linux=True)
                        entries[name] = hashlib.sha256(content).hexdigest()
                    else:
                        entries[name] = digest(src)
        raw.seek(0)
        if digest(raw) != sha:
            raise ValueError('Архив изменился во время проверки')
    if not {'Browser/omni.ja','Browser/altnet-linux/reputation_mailbox.py','altnet-browser'} <= entries.keys():
        raise ValueError('Отсутствуют файлы клиента')
    return {'package': sha, 'entries': entries}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('package', type=Path)
    parser.add_argument('dist', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    result = manifest(args.package, args.dist)
    with args.output.open('x', encoding='utf-8') as out:
        json.dump(result, out, indent=2)
