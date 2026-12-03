"""Offline-only deterministic test addon builder; never installs or enables it."""
import argparse
import ast
import base64
import csv
import gzip
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import stat
import tarfile
import zipfile

HERE = Path(__file__).absolute().parent
P = HERE.parent
PILOT = P / 'air-noise-strong-pilot'
PREP_SHA = 'bdd4510d6ff1e7f2bfc33b88069c29193f8952f0d4a1c04662e9d3ff02022050'
UPSTREAM_SHA = '19bcdf86a90d8b7aa1f1c4c279ff88dd7ad18b4115c4d358075d45b9818f733e'
MODULES = ('air_strong.py', 'air_noise_worker.py', 'air_dpdf.py', 'air_noise_ceiling.py', 'air_dpdf_ceiling.py')
MAX_BYTES = 160 * 1024 * 1024
MAX_FILES = 4000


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


def overlay_voice(original, hook):
    text = original.decode('utf-8')
    newline = '\r\n' if '\r\n' in text else '\n'
    call = '        if strong_factory is None:' + newline + '            strong_factory = _optional_strong_factory()' + newline
    anchor = '        self.strong_factory = strong_factory'
    if text.count(anchor) != 1 or text.count('class Session:') != 1:
        raise ValueError('voice anchor')
    result = text.replace('class Session:', hook.replace('\n', newline) + newline + 'class Session:', 1).replace(anchor, call + anchor, 1)
    # Exact inverse guards all existing runtime behavior from accidental edits.
    reverse = result.replace(hook.replace('\n', newline) + newline, '', 1).replace(call, '', 1)
    if reverse != text:
        raise ValueError('voice scope')
    ast.parse(result, feature_version=(3, 10))
    return result.encode('utf-8')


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


def build(output):
    output = Path(output)
    if output.exists():
        raise FileExistsError('exclusive output required')
    prep = json.loads(pinned(PILOT / 'preparation.json', PREP_SHA))
    inputs = PILOT / 'candidate/tests/qa-strong-inputs/fixtures'
    upstream = json.loads(pinned(inputs / 'air-noise-dpdfnet-upstream.json', UPSTREAM_SHA))
    payload = {}
    audit = []
    for row in upstream['wheels']:
        raw = pinned(P / 'air-noise-runtime/verified-wheels' / row['name'], row['sha256'], row['bytes'])
        files = wheel_members(raw)
        for name, data in files.items():
            key = 'runtime/' + name
            if key in payload:
                raise ValueError('cross wheel collision')
            payload[key] = data
        licenses = sorted(n for n in files if PurePosixPath(n).name.lower().startswith(('license', 'copying', 'thirdpartynotice')))
        metadata = next(n for n in files if n.endswith('.dist-info/METADATA'))
        audit.append(dict(distribution=row['distribution'], version=row['version'], wheelSha256=row['sha256'],
                          bytes=row['bytes'], unpackedBytes=sum(map(len, files.values())), files=len(files),
                          recordVerified=True, licenseFiles=licenses, metadataPath='runtime/' + metadata,
                          inertPthFiles=[n for n in files if n.endswith('.pth')],
                          dataFilesRetained=[n for n in files if '.data/' in n]))
    model = upstream['model']
    payload['dpdfnet2_48khz_hr.onnx'] = pinned(P / 'air-noise-dpdfnet/verified-model/dpdfnet2_48khz_hr.onnx', model['sha256'], model['bytes'])
    for name in MODULES:
        key = 'tests/fixtures/strong-pilot/' + name
        row = prep['files'][key]
        payload[name] = pinned(PILOT / 'candidate' / key, row['sha256'], row['bytes'])
    for name in ('LICENSE', 'model-card.md'):
        key = 'tests/qa-strong-inputs/fixtures/licenses/' + name
        row = prep['files'][key]
        payload['licenses/DPDFNet-' + name] = pinned(PILOT / 'candidate' / key, row['sha256'], row['bytes'])
    # FlatBuffers source and METADATA state Apache-2.0 but the wheel omits
    # the separate license text. Retain its exact notices and supply the
    # already-verified Apache-2.0 text; no claim that this came from that wheel.
    payload['licenses/Apache-2.0.txt'] = payload['licenses/DPDFNet-LICENSE']
    license_audit = dict(schema='altnet-strong-license-inventory-v1', wheels=audit,
                         flatbuffers=dict(wheelHasSeparateLicense=False, declared='Apache 2.0',
                                          sourceCopyrightRetained=True, supplementalText='licenses/Apache-2.0.txt',
                                          supplementalSource='verified DPDFNet Apache-2.0 LICENSE'),
                         modelRevision=model['revision'], modelLicense='licenses/DPDFNet-LICENSE',
                         note='Inventory and retained upstream notices; not a legal opinion. No code download at runtime.')
    payload['licenses/inventory.json'] = canonical(license_audit)
    if len(payload) > MAX_FILES or sum(map(len, payload.values())) > MAX_BYTES:
        raise ValueError('package quota')
    inventory = {name: dict(sha256=sha(data), bytes=len(data)) for name, data in sorted(payload.items())}
    manifest = dict(schema='altnet-strong-test-addon-v1', nativeReady=False, productAccepted=False,
                    pending='Exact frozen pilot native proof and isolated Ubuntu addon integration proof',
                    baseCommit=prep['baseCommit'], pilotPreparationSha256=PREP_SHA,
                    voicePilotSha256=prep['files']['tests/fixtures/strong-pilot/voice_transport.py']['sha256'],
                    platform=dict(os='Ubuntu 22.04', python='CPython 3.10', architecture='x86_64'),
                    files=inventory, upstreamManifestSha256=UPSTREAM_SHA,
                    activation='Strong preset only; RNNoise when addon unavailable; child never downloads',
                    transition='Fresh ordinary modes unchanged; armed pipeline retains common60ms axis until newepoch.')
    manifest_raw = canonical(manifest)
    loader = (HERE / 'templates/loader.py').read_text(encoding='utf-8').replace('__MANIFEST_SHA__', sha(manifest_raw)).encode()
    hook = (HERE / 'templates/voice_hook.py').read_text(encoding='utf-8').replace('__LOADER_SHA__', sha(loader))
    row = prep['files']['tests/fixtures/strong-pilot/voice_transport.py']
    original = pinned(PILOT / 'candidate/tests/fixtures/strong-pilot/voice_transport.py', row['sha256'], row['bytes'])
    voice = overlay_voice(original, hook)
    archive_files = {'air-strong-test/' + n: b for n, b in payload.items()}
    archive_files.update({'air-strong-test/manifest.json': manifest_raw, 'air_strong_loader.py': loader, 'voice_transport.py': voice})
    output.mkdir(parents=True)
    (output / 'manifest.json').write_bytes(manifest_raw)
    (output / 'license-inventory.json').write_bytes(canonical(license_audit))
    (output / 'air_strong_loader.py').write_bytes(loader)
    (output / 'voice_transport.py').write_bytes(voice)
    archive = output / 'altnet-strong-test-ubuntu22.04-py310-x86_64.tar.gz'
    deterministic_archive(archive_files, archive)
    # Read back every archive member; no extracted code is executed.
    seen = set()
    with tarfile.open(archive, 'r:gz') as tar:
        for item in tar:
            if item.isdir():
                continue
            if not item.isfile() or item.name in seen or item.uid != 0 or item.gid != 0 or item.mode != 0o644 or item.mtime != 0:
                raise ValueError('archive metadata')
            data = tar.extractfile(item).read()
            if data != archive_files[item.name]:
                raise ValueError('archive bytes')
            seen.add(item.name)
    if seen != set(archive_files):
        raise ValueError('archive inventory')
    receipt = dict(schema='altnet-strong-addon-build-v1', archive=archive.name,
                   archiveSha256=sha(archive.read_bytes()), archiveBytes=archive.stat().st_size,
                   expandedBytes=sum(map(len, archive_files.values())), fileCount=len(archive_files),
                   manifestSha256=sha(manifest_raw), loaderSha256=sha(loader), voiceSha256=sha(voice),
                   pilotPreparationSha256=PREP_SHA, nativeReady=False, productAccepted=False,
                   allWheelRecordsVerified=True, archiveAllBytesVerified=True, licensesRetained=True,
                   runtimeExecuted=False, installed=False,
                   tools={n: sha((HERE / n).read_bytes()) for n in ('build.py', 'templates/loader.py', 'templates/voice_hook.py')})
    (output / 'build-receipt.json').write_bytes(canonical(receipt))
    return receipt


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    print(json.dumps(build(args.output), indent=2))
