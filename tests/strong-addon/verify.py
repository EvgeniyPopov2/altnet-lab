"""Read-only offline archive verification against a separately trusted receipt."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path, PurePosixPath
import tarfile


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def verify(folder):
    folder = Path(folder)
    receipt = json.loads((folder / 'build-receipt.json').read_text(encoding='utf-8'))
    if receipt['schema'] != 'altnet-strong-addon-build-v1':
        raise ValueError('receipt schema')
    name = receipt['archive']
    if PurePosixPath(name).name != name or '\\' in name:
        raise ValueError('archive path')
    archive = folder / name
    raw = archive.read_bytes()
    if len(raw) != receipt['archiveBytes'] or len(raw) > 64 * 1024 * 1024 or sha(raw) != receipt['archiveSha256']:
        raise ValueError('archive digest')
    # Explicitly consume gzip EOF/trailer within a bounded expanded stream.
    total = 0
    with gzip.open(archive, 'rb') as stream:
        while True:
            block = stream.read(1024 * 1024)
            if not block:
                break
            total += len(block)
            if total > 176 * 1024 * 1024:
                raise ValueError('expanded quota')
    payload = {}
    all_names = set()
    file_bytes = 0
    with tarfile.open(archive, 'r:gz') as tar:
        for item in tar:
            p = PurePosixPath(item.name)
            if (p.is_absolute() or '..' in p.parts or '\\' in item.name or ':' in item.name
                    or str(p) != item.name or item.name in all_names
                    or item.uid != 0 or item.gid != 0 or item.mtime != 0):
                raise ValueError('member')
            all_names.add(item.name)
            if len(all_names) > 4500:
                raise ValueError('member quota')
            if item.isdir() and item.mode == 0o755:
                continue
            if not item.isfile() or item.mode != 0o644:
                raise ValueError('member type')
            file_bytes += item.size
            if len(payload) >= 4000 or file_bytes > 160 * 1024 * 1024:
                raise ValueError('payload quota')
            payload[item.name] = tar.extractfile(item).read()
    manifest_raw = payload.pop('air-strong-test/manifest.json')
    loader = payload.pop('air_strong_loader.py')
    voice = payload.pop('voice_transport.py')
    if (sha(manifest_raw) != receipt['manifestSha256'] or sha(loader) != receipt['loaderSha256']
            or sha(voice) != receipt['voiceSha256']):
        raise ValueError('binding')
    manifest = json.loads(manifest_raw)
    expected = {'air-strong-test/' + n: r for n, r in manifest['files'].items()}
    if set(expected) != set(payload):
        raise ValueError('inventory')
    for name, row in expected.items():
        if len(payload[name]) != row['bytes'] or sha(payload[name]) != row['sha256']:
            raise ValueError('content')
    if len(payload) + 3 != receipt['fileCount'] or file_bytes != receipt['expandedBytes']:
        raise ValueError('totals')
    license_audit = json.loads(payload['air-strong-test/licenses/inventory.json'])
    for wheel in license_audit['wheels']:
        for name in wheel['licenseFiles']:
            if 'air-strong-test/runtime/' + name not in payload:
                raise ValueError('missing license')
    if len(license_audit['wheels']) != 9 or not payload['air-strong-test/licenses/Apache-2.0.txt']:
        raise ValueError('licenses')
    return dict(verified=True, archiveSha256=receipt['archiveSha256'], files=receipt['fileCount'],
                expandedBytes=file_bytes, allWheelRecordsPreviouslyVerified=receipt['allWheelRecordsVerified'],
                nativeReady=manifest['nativeReady'], productAccepted=manifest['productAccepted'],
                runtimeExecuted=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    print(json.dumps(verify(parser.parse_args().folder), indent=2))
