"""Fresh Actions runner only: verified addon on a separate root-owned app.

The host controller uses the same worker/config contract. Signed URLs stay in
memory; no credential or URL is included in config, stdout or evidence.
"""
from contextlib import contextmanager
from pathlib import Path
import hashlib
import json
import os
import re
import secrets
import subprocess
from urllib.parse import urlparse
from urllib.request import urlopen

HERE = Path(__file__).absolute().parent
MiB = 1024 * 1024


def require(value, message):
    if not value:
        raise ValueError(message)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def binding():
    data = json.loads((HERE / 'strong-stage-binding.json').read_bytes())
    require(data['schema'] == 'altnet-strong-stage-binding-v1' and
            data['nativeAddonVerified'] is True and data['variant'] == 'enabled', 'Addon native gate closed')
    for key in ('addonNativeReceiptSha256', 'baseArchiveSha256', 'workerSha256'):
        require(isinstance(data.get(key), str) and re.fullmatch('[a-f0-9]{64}', data[key]), 'Missing exact binding')
    require(data['addon']['nativeReady'] is True and data['addon']['archiveAllBytesVerified'] is True,
            'Addon not independently verified')
    require(sha((HERE / 'strong-stage-worker.py').read_bytes()) == data['workerSha256'], 'Stage worker differs')
    return data


def configuration(data, archive, nonce, parent):
    addon = data['addon']
    return dict(nonce=nonce, stageParent=parent, baselineMode='installed' if parent == '/opt' else 'archive',
        addonArchive=str(archive), addon=addon,
        addonNativeVerified=data['nativeAddonVerified'], addonNativeReceiptSha256=data['addonNativeReceiptSha256'],
        baseInstallVerified=True, baseMembers=data['baseMembers'], baseArchiveSha256=data['baseArchiveSha256'],
        requiredStageFreeBytes=addon['archiveBytes']+addon['expandedBytes']+addon['fileCount']*4095+80*MiB)


def public_proof(data):
    return dict(schema='altnet-strong-live-stage-v1', variant='enabled',
        baseCommit=data['baseCommit'], baseArchiveSha256=data['baseArchiveSha256'],
        addonArchiveSha256=data['addon']['archiveSha256'], addonNativeReceiptSha256=data['addonNativeReceiptSha256'],
        stageVoiceSha256=data['addon']['voiceSha256'], manifestSha256=data['addon']['manifestSha256'],
        loaderSha256=data['addon']['loaderSha256'], nativeAddonVerified=True, isolatedStageVerified=True)


def workdir():
    require(os.environ.get('GITHUB_ACTIONS') == 'true' and
            os.environ.get('RUNNER_ENVIRONMENT') == 'github-hosted', 'Fresh hosted runner required')
    root = Path(os.environ['RUNNER_TEMP']).absolute()
    require(root.is_dir() and not root.is_symlink(), 'Unexpected runner storage')
    return root / 'altnet-strong-wan-stage'


def worker(action, folder):
    data = binding()
    raw = (folder / 'config.json').read_bytes()
    code = (HERE / 'strong-stage-worker.py').read_bytes()
    require(sha(code) == data['workerSha256'], 'Root worker source changed')
    proc = subprocess.run(['sudo', '-n', '/usr/bin/python3', '-IB', '-c', code.decode('utf-8'),
        action, '--config', str(folder / 'config.json'), '--config-sha256', sha(raw)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180, check=False)
    require(proc.returncode == 0 and len(proc.stdout) <= MiB and len(proc.stderr) <= MiB,
            'Owned stage operation failed')
    result = json.loads(proc.stdout)
    require(result.get('baseUnchanged') is True, 'Baseline stage verification failed')
    return result


def install(cfg, api):
    data = binding()  # Fail before any installation/network if proof is absent.
    require(cfg.get('addonDigest') == data['addon']['archiveSha256'], 'Transfer addon differs')
    parsed = urlparse(cfg['addonAsset'])
    require(parsed.scheme == 'https' and parsed.hostname == 'release-assets.githubusercontent.com'
            and not parsed.username and not parsed.password, 'Unexpected addon transfer host')
    folder = workdir(); require(not folder.exists(), 'Preserve prior stage evidence')
    folder.mkdir(mode=0o700)
    archive = folder / 'addon.tar.gz'
    # The base install is the original exact-archive code; the addon never
    # replaces that tree, nor alters its BUILD marker or application settings.
    api['install_base'](cfg)
    with urlopen(cfg['addonAsset'], timeout=90) as response, archive.open('xb') as output:
        require(urlparse(response.url).hostname == 'release-assets.githubusercontent.com', 'Unexpected redirect')
        digest = hashlib.sha256(); size = 0
        while chunk := response.read(MiB):
            size += len(chunk)
            require(size <= data['addon']['archiveBytes'] <= 64*MiB, 'Addon transfer quota')
            digest.update(chunk); output.write(chunk)
    require(size == data['addon']['archiveBytes'] and digest.hexdigest() == data['addon']['archiveSha256'],
            'Addon transfer integrity failed')
    cfg_stage = configuration(data, archive, secrets.token_hex(8), '/usr/lib')
    cfg_stage['baseArchive'] = str(folder / 'base.tar.gz')
    (folder / 'config.json').write_bytes(canonical(cfg_stage))
    os.chmod(folder / 'config.json', 0o600)
    result = worker('create', folder)
    require(result.get('ready') is True, 'Stage creation incomplete')
    (folder / 'created.json').write_bytes(canonical(result))
    (HERE / 'strong-stage-public.json').write_bytes(canonical(public_proof(data)))
    print(json.dumps(dict(isolatedStageVerified=True, addonArchiveSha256=data['addon']['archiveSha256'],
                         productInstalled=False)), flush=True)


def keep_verified_base(archive):
    """Keep the verified downloaded archive; root never copies writable /opt."""
    data = binding()
    source = Path(archive)
    require(source.stat().st_size <= 512*MiB, 'Baseline archive quota')
    target = workdir() / 'base.tar.gz'
    digest = hashlib.sha256()
    with source.open('rb') as stream, target.open('xb') as output:
        while raw := stream.read(MiB):
            digest.update(raw); output.write(raw)
    require(digest.hexdigest() == data['baseArchiveSha256'], 'Retained baseline differs')
    os.chmod(target, 0o600)


@contextmanager
def guest_driver_tree(guest, original):
    folder = workdir(); result = worker('inspect', folder)
    scope = guest['call'].__globals__
    previous = scope['BROWSER']
    require(previous == '/opt/altnet-browser/altnet-browser', 'Unexpected initial browser')
    scope['BROWSER'] = result['stageBrowser']
    try:
        with original(guest):
            yield
    finally:
        scope['BROWSER'] = previous


def cleanup():
    folder = workdir()
    if not (folder / 'config.json').exists():
        return dict(notStarted=True, stageRemoved=False)
    result = worker('remove', folder)
    require(result.get('removed') is True, 'Stage cleanup incomplete')
    proof = dict(stageRemoved=True, baseUnchanged=True, noProcessOrMountReferences=True,
                 addonArchiveSha256=binding()['addon']['archiveSha256'])
    (Path(os.environ['RUNNER_TEMP']) / 'strong-stage-cleanup.json').write_bytes(canonical(proof))
    return proof


if __name__ == '__main__':
    try:
        print(json.dumps(cleanup()))
    except Exception as error:
        print(json.dumps(dict(stageRemoved=False, failureType=type(error).__name__)))
        raise SystemExit(1) from None
