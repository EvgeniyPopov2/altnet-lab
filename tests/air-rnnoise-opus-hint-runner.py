"""Bounded preparation/child for the RNNoise-only codec comparison."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
MAX_SECONDS = 600
MAX_ARTIFACT = 128 << 20
MAX_LOG = 1 << 20


def require(value, message):
    if not value:
        raise ValueError(message)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dump(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False)+'\n', encoding='utf8')


def download(row, dest, deadline):
    approved = {'raw.githubusercontent.com', 'files.pythonhosted.org'}
    def safe(url):
        p = urlparse(url)
        return p.scheme == 'https' and p.hostname in approved and not p.username and not p.password
    require(safe(row['url']) and type(row['bytes']) is int and 0 < row['bytes'] < 32 << 20,
            'Unapproved public input')
    require(not dest.exists(), 'Refuse download overwrite')
    count = 0
    digest = hashlib.sha256()
    with urllib.request.urlopen(row['url'], timeout=30) as reply, dest.open('xb') as out:
        require(safe(reply.url), 'Unexpected redirect')
        while True:
            require(time.monotonic() < deadline, 'Download deadline')
            data = reply.read(1 << 20)
            if not data:
                break
            count += len(data)
            require(count <= row['bytes'], 'Download size exceeds pin')
            out.write(data)
            digest.update(data)
    require(count == row['bytes'] and digest.hexdigest() == row['sha256'], 'Input hash mismatch')


def prepare(work, deadline):
    require(not work.exists(), 'Private work must be new')
    work.mkdir(mode=0o700)
    pins = json.loads((HERE/'fixtures/air-rnnoise-opus-pins.json').read_bytes())
    for path, row in pins['inheritedFiles'].items():
        require(sha(HERE.parent/path) == row['sha256'], 'Inherited source differs')
    source = HERE.parent/pins['fixtureVoicePath']
    require(sha(source) == pins['installedVoiceSha256'], 'Installed source fixture differs')
    (work/'native/rnnoise').mkdir(parents=True, mode=0o700)
    shutil.copyfile(source, work/'native/voice_transport.py')
    boxed = HERE.parent/pins['rnnoisePath']
    require(sha(boxed) == pins['rnnoiseSha256'] and boxed.stat().st_size == pins['rnnoiseBytes'],
            'Installed boxed RNNoise differs')
    shutil.copyfile(boxed, work/'native/rnnoise/librnnoise.so')
    shutil.copyfile(boxed.with_name('COPYING'), work/'native/rnnoise/COPYING')
    manifest = json.loads((HERE/'fixtures/air-noise-manifest.json').read_bytes())
    (work/'keyboards').mkdir(mode=0o700)
    sizes = {'Typing_1.wav': 6792768, 'Typing_2.wav': 6725000}
    require({r['name'] for r in manifest['recordedKeyboards']} == set(sizes), 'Unexpected keyboards')
    for row in manifest['recordedKeyboards']:
        download({**row, 'bytes': sizes[row['name']]}, work/'keyboards'/row['name'], deadline)
    for name, digest in manifest['speech'].items():
        require(Path(name).name == name and sha(Path('/usr/share/sounds/alsa')/name) == digest,
                'Public speech fixture differs')
    upstream = json.loads((HERE/'fixtures/air-noise-dpdfnet-upstream.json').read_bytes())
    numpy = [r for r in upstream['wheels'] if r['name'].startswith('numpy-1.26.4-')]
    require(len(numpy) == 1, 'Expected one pinned NumPy wheel')
    wheel = work/numpy[0]['name']
    download(numpy[0], wheel, deadline)
    subprocess.run([sys.executable, '-m', 'venv', '--system-site-packages', str(work/'venv')],
                   check=True, timeout=60)
    python = work/'venv/bin/python'
    subprocess.run([str(python), '-m', 'pip', 'install', '--no-deps', '--no-index',
                    '--disable-pip-version-check', str(wheel)], check=True, timeout=60)
    (work/'original-namespace').write_text(os.readlink('/proc/self/ns/net'), encoding='ascii')
    return python, {'nativePins': pins, 'downloadedModel': False, 'downloadedOrt': False,
                    'downloadedWheels': [numpy[0]['name']], 'keyboardSha256':
                    {r['name']: r['sha256'] for r in manifest['recordedKeyboards']}}


def run_child(command, output, timeout):
    import resource
    def limits():
        resource.setrlimit(resource.RLIMIT_AS, (5 << 30, 5 << 30))
        resource.setrlimit(resource.RLIMIT_CPU, (MAX_SECONDS, MAX_SECONDS+5))
        resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_ARTIFACT, MAX_ARTIFACT))
    start = time.monotonic()
    paths = [output/'stdout.txt', output/'stderr.txt']
    with paths[0].open('xb') as stdout, paths[1].open('xb') as stderr:
        child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                                 start_new_session=True, preexec_fn=limits)
        reason = None
        try:
            while child.poll() is None:
                if time.monotonic()-start > timeout:
                    reason = 'deadline'
                    break
                if max(p.stat().st_size for p in paths) > MAX_LOG:
                    reason = 'log-quota'
                    break
                time.sleep(.25)
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGTERM)
                try:
                    child.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait(timeout=3)
    return {'exitCode': child.returncode, 'terminationReason': reason,
            'wallSeconds': time.monotonic()-start}


def complete(result, child):
    shard = result.get('shardIndex')
    if type(shard) is not int or not 0 <= shard < 7:
        return False
    ids = list(range(8*shard, 8*shard+8))
    if not (child.get('exitCode') == 0 and child.get('terminationReason') is None
        and result.get('status') == 'measured' and result.get('diagnosticValid') is True
        and result.get('accepted') is False and result.get('criterionChange') is False
        and result.get('networkIsolated') is True and result.get('modelDownloaded') is False
        and result.get('caseIds') == ids and [r.get('case') for r in result.get('cases', [])] == ids
        and result.get('originalParityRenders') == result.get('inputPreParityRenders') == 32
        and result.get('originalParityRecordsPreAndPost') == 32*1808*2):
        return False
    for row in result['cases']:
        if row.get('mode') != ('balanced' if row['case'] % 2 == 0 else 'strong'):
            return False
        if [r.get('hint') for r in row.get('runs', [])] != ['auto', 'music-hint']:
            return False
        for branch in ('clean-opus', 'noisy-off', 'clean-filter', 'filtered'):
            parity = row.get('branchParity', {}).get(branch, {})
            if parity.get('originalInterleavedEqualsBuffered') is not True:
                return False
            if parity.get('preBytes') != 3471360 or parity.get('postBytes') != 3471360:
                return False
            left, right = [r.get('transport', {}).get(branch, {}) for r in row['runs']]
            if left.get('preOpus') != right.get('preOpus'):
                return False
            if parity.get('repeatedPostSha256') != left.get('postOpus', {}).get('sha256'):
                return False
            for index, value in enumerate((left, right)):
                if value.get('codecReadback') != {'bitrate': 20000, 'constrainedVbr': 1,
                                                 'signal': -1000 if index == 0 else 3002}:
                    return False
                if value.get('records') != 1808 or value.get('recordSamples') != 960 or value.get('packetLimit') != 64:
                    return False
                largest = value.get('maximumPacketBytes')
                if type(largest) is not int or not 0 < largest <= 64:
                    return False
                if sum(value.get('packetModes', {}).values()) != 1808:
                    return False
                if not all(value.get(k, {}).get('samples') == 1735680 for k in ('preOpus', 'postOpus')):
                    return False
    return True


def main(work, artifact, shard):
    require(type(shard) is int and 0 <= shard < 7, 'Expected shard 0..6')
    require(not artifact.exists(), 'Refuse artifact overwrite')
    artifact.mkdir(mode=0o700)
    begin = time.monotonic()
    receipt = {'status': 'preparing', 'diagnosticValid': False, 'accepted': False,
               'qaSourceCommit': os.environ['GITHUB_SHA'], 'shardIndex': shard}
    try:
        python, proof = prepare(work, begin+240)
        receipt['preparation'] = proof
        command = ['unshare', '--user', '--map-root-user', '--net', '--', str(python), '-IB',
                   str(HERE/'air-rnnoise-opus-hint.py'), str(work), str(shard), str(artifact/'data')]
        child = receipt['child'] = run_child(command, artifact, max(1, MAX_SECONDS-(time.monotonic()-begin)))
        path = artifact/'data/result.json'
        require(path.is_file() and path.stat().st_size < 16 << 20, 'Native result missing')
        result = json.loads(path.read_bytes())
        require(complete(result, child), 'Incomplete native proof')
        receipt.update(status='measured', diagnosticValid=True)
    except BaseException as error:
        receipt.update(status='failed', errorType=type(error).__name__, error=str(error)[:300])
        raise
    finally:
        rows = [p for p in artifact.rglob('*') if p.is_file()]
        size = sum(p.stat().st_size for p in rows)
        receipt['artifactBytes'] = size
        receipt['artifactFiles'] = len(rows)+1
        receipt['artifactWithinBudget'] = size < MAX_ARTIFACT-16384 and len(rows) < 127
        if not receipt['artifactWithinBudget']:
            receipt.update(status='failed', diagnosticValid=False)
            # Keep bounded rejection only; no oversized artifact masquerading as PASS.
            for path in rows:
                path.unlink()
        receipt['wallSeconds'] = time.monotonic()-begin
        dump(artifact/'run.json', receipt)
    require(receipt['diagnosticValid'], 'Diagnostic incomplete')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--artifact', type=Path, required=True)
    parser.add_argument('--shard', type=int, required=True)
    args = parser.parse_args()
    main(args.work.resolve(), args.artifact.resolve(), args.shard)
