"""Owned immutable QA app; no operation runs on import. Linux root CLI only.

Only baseline regular files and directories are admitted. A copied baseline
file is never opened for writing or chmodded: overlay replaces its directory
entry with a new inode. This changes link counts/ctime, not baseline content,
owner, permissions or mtime. Removal first verifies both complete inventories.
"""
from pathlib import Path, PurePosixPath
import argparse
import hashlib
import io
import json
import os
import re
import shutil
import stat
import sys
import tarfile

NATIVE = 'Browser/altnet-linux/'
VOICE = NATIVE + 'voice_transport.py'
BASE_VOICE = '190ecad2237d4cedbc4d3949c3aa62042b72393c73a5eac8b55b44963a4a3dec'
MARKER = '.strong-stage-owner.json'
MAX_ADDON = 160 << 20
MAX_FILES = 4000


def require(value, message):
    if not value:
        raise ValueError(message)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def rel(name):
    p = PurePosixPath(name)
    require(isinstance(name, str) and name and str(p) == name and not p.is_absolute()
            and '..' not in p.parts and '\\' not in name and ':' not in name, 'Unsafe relative name')
    return name


def checked_read(path, maximum, expected=None):
    before = path.lstat()
    require(stat.S_ISREG(before.st_mode) and before.st_size <= maximum, 'Unexpected regular file')
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    with os.fdopen(fd, 'rb') as stream:
        opened = os.fstat(stream.fileno())
        require((opened.st_dev, opened.st_ino) == (before.st_dev, before.st_ino), 'File identity changed')
        raw = stream.read(maximum + 1)
        after = os.fstat(stream.fileno())
    require(len(raw) == before.st_size and
            (after.st_size, after.st_mtime_ns, after.st_ctime_ns) ==
            (opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns), 'File changed during read')
    require(expected is None or digest(raw) == expected, 'File digest differs')
    return raw


def baseline_map(members, archive_digest):
    require(isinstance(archive_digest, str) and re.fullmatch('[a-f0-9]{64}', archive_digest),
            'Installed build marker pin missing')
    require(len(members) == 308, 'Expected complete baseline inventory')
    files, dirs = {}, {''}
    seen = set()
    for row in members:
        m = row['metadata']; name = m['name'].removesuffix('/')
        require(name not in seen and (name == 'altnet-browser' or name.startswith('altnet-browser/')), 'Baseline member differs')
        seen.add(name)
        name = name.removeprefix('altnet-browser').removeprefix('/')
        if name:
            rel(name)
            # Tar extraction also creates implicit parents absent from its
            # entry list. Admit exactly that closure, as the audited installer.
            dirs.update(str(parent) for parent in PurePosixPath(name).parents if str(parent) != '.')
        if m['type'] == '5':
            require(row['sha256'] is None, 'Directory digest unexpected')
            dirs.add(name)
        else:
            require(m['type'] == '0' and type(m['size']) is int and m['size'] >= 0
                    and re.fullmatch('[a-f0-9]{64}', row['sha256']), 'Unsupported baseline member')
            files[name] = dict(bytes=m['size'], sha256=row['sha256'])
    require(files.get(VOICE, {}).get('sha256') == BASE_VOICE, 'Addon baseline voice differs')
    require('BUILD-SHA256' not in files, 'Archive unexpectedly owns installer marker')
    marker = (archive_digest + '\n').encode('ascii')
    files['BUILD-SHA256'] = dict(bytes=len(marker), sha256=digest(marker))
    return files, dirs


def tree(root, expected, dirs, *, allow_marker=False, root_owned=True):
    actual, found_dirs = {}, {''}
    st = root.lstat()
    require(stat.S_ISDIR(st.st_mode) and not root.is_symlink(), 'App root differs')
    require((not root_owned or st.st_uid == st.st_gid == 0) and not st.st_mode & 0o022,
            'Writable or foreign application root')
    for folder, subdirs, names in os.walk(root, followlinks=False):
        for name in subdirs + names:
            p = Path(folder) / name
            n = p.relative_to(root).as_posix(); s = p.lstat()
            require((not root_owned or (s.st_uid == s.st_gid == 0)) and not s.st_mode & 0o022,
                    'Writable or foreign application inode')
            if stat.S_ISDIR(s.st_mode):
                found_dirs.add(n)
            else:
                require(stat.S_ISREG(s.st_mode), 'Unexpected application type')
                if allow_marker and n == MARKER:
                    continue
                require(n in expected, 'Foreign application file')
                raw = checked_read(p, expected[n]['bytes'], expected[n]['sha256'])
                actual[n] = dict(bytes=len(raw), sha256=digest(raw), mode=stat.S_IMODE(s.st_mode),
                                 uid=s.st_uid, gid=s.st_gid, mtimeNs=s.st_mtime_ns)
    require(set(actual) == set(expected) and found_dirs == dirs, 'Incomplete application inventory')
    return actual


def replace_inode(path, data, mode=0o644):
    """New inode is mandatory even if destination is an existing hardlink."""
    temp = path.with_name(path.name + '.strong-new')
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), mode)
    try:
        with os.fdopen(fd, 'wb') as stream:
            if hasattr(os, 'fchmod'):
                os.fchmod(stream.fileno(), mode)  # Only the new inode, independent of umask.
            else:  # Windows-only local hardlink regression; worker CLI requires Linux.
                os.chmod(temp, mode)
            stream.write(data); stream.flush(); os.fsync(stream.fileno())
        old_inode = path.stat().st_ino if path.exists() else None
        os.replace(temp, path)
        require(old_inode is None or path.stat().st_ino != old_inode, 'Overlay reused baseline inode')
    finally:
        if temp.exists():
            temp.unlink()


def addon_payload(archive, proof):
    require(proof.get('archiveAllBytesVerified') is True and proof.get('licensesRetained') is True,
            'Addon archive verification missing')
    require(type(proof.get('expandedBytes')) is int and 0 < proof['expandedBytes'] <= MAX_ADDON,
            'Addon size bound differs')
    raw = checked_read(archive, 64 << 20, proof['archiveSha256'])
    payload = {}; directories=set(); seen=set()
    # Parse the very bytes whose digest was verified, never reopen an upload.
    with tarfile.open(fileobj=io.BytesIO(raw), mode='r:gz') as bundle:
        for m in bundle:
            n = rel(m.name)
            require(n not in seen and m.uid == m.gid == 0
                    and (n in ('voice_transport.py', 'air_strong_loader.py', 'air-strong-test') or n.startswith('air-strong-test/')),
                    'Unexpected addon metadata/member')
            seen.add(n)
            require(len(seen)<=MAX_FILES+512,'Addon total entry quota')
            if m.isdir():
                require(m.mode==0o755 and m.size==0,'Unexpected addon directory metadata')
                directories.add(n)
                continue
            require(m.isfile() and m.mode==0o644,'Unexpected addon file metadata')
            require(0 <= m.size <= MAX_ADDON and len(payload) < MAX_FILES and
                    sum(map(len, payload.values())) + m.size <= MAX_ADDON, 'Addon quota exceeded')
            payload[n] = bundle.extractfile(m).read(m.size + 1)
            require(len(payload[n]) == m.size, 'Truncated addon')
    require(len(payload) == proof['fileCount'] and sum(map(len, payload.values())) == proof['expandedBytes'],
            'Addon inventory differs')
    parents={str(p) for name in payload for p in PurePosixPath(name).parents if str(p)!='.'}
    require(directories==parents,'Foreign or missing addon directory')
    require(digest(payload['voice_transport.py']) == proof['voiceSha256'] and
            digest(payload['air_strong_loader.py']) == proof['loaderSha256'] and
            digest(payload['air-strong-test/manifest.json']) == proof['manifestSha256'], 'Addon bindings differ')
    manifest = json.loads(payload['air-strong-test/manifest.json'])
    require(manifest['nativeReady'] is proof['nativeReady'], 'Activation differs')
    return payload


def trusted_parent(path):
    for node in (path, *path.parents):
        value = node.lstat()
        require(stat.S_ISDIR(value.st_mode) and value.st_uid == value.st_gid == 0
                and not value.st_mode & 0o022 and not node.is_symlink(), 'Untrusted parent directory')


def owned_paths(cfg):
    require(os.geteuid() == 0 and sys.platform == 'linux', 'Linux root worker required')
    require(re.fullmatch('[a-f0-9]{16}', cfg['nonce']), 'Stage owner differs')
    # Hosted Ubuntu may have a non-root-owned /opt. Never repair its global
    # permissions: select one explicit trusted existing parent in the binding.
    require(cfg.get('stageParent') in ('/opt', '/usr/lib'), 'Unexpected stage parent')
    stage = Path(cfg['stageParent']) / ('altnet-strong-wan.' + cfg['nonce'])
    trusted_parent(stage.parent)
    if cfg.get('baselineMode') == 'installed':
        require(cfg['stageParent'] == '/opt', 'Installed baseline requires trusted /opt')
        base = Path('/opt/altnet-browser')
        require(base.lstat().st_dev == stage.parent.stat().st_dev, 'Hardlink device differs')
    else:
        require(cfg.get('baselineMode') == 'archive' and cfg['stageParent'] == '/usr/lib',
                'Unexpected baseline selection')
        base = stage.with_name('altnet-strong-base.' + cfg['nonce'])
    require(cfg['addonNativeVerified'] is True and cfg['baseInstallVerified'] is True
            and re.fullmatch('[a-f0-9]{64}', cfg['addonNativeReceiptSha256']), 'Native/install gate closed')
    return base, stage


def mkdir_public(path):
    path.mkdir(mode=0o755)
    os.chmod(path, 0o755)  # Owned new directory, never a baseline inode.


def archive_baseline(cfg, base):
    """Fresh hosted runner: exact archive into protected /usr/lib, never /opt."""
    require(cfg['baselineMode'] == 'archive' and not base.exists(), 'Preserve prior protected baseline')
    files, dirs = baseline_map(cfg['baseMembers'], cfg['baseArchiveSha256'])
    archive = Path(cfg['baseArchive'])
    before = archive.lstat()
    require(stat.S_ISREG(before.st_mode) and before.st_size <= 512 << 20, 'Baseline archive type/quota')
    fd = os.open(archive, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, 'rb') as stream:
        opened = os.fstat(stream.fileno())
        require((opened.st_dev,opened.st_ino)==(before.st_dev,before.st_ino), 'Baseline archive moved')
        value=hashlib.sha256()
        while raw:=stream.read(1 << 20):
            value.update(raw)
        require(value.hexdigest()==cfg['baseArchiveSha256'], 'Baseline archive differs')
        stream.seek(0)
        require(shutil.disk_usage(base.parent).free >= sum(r['bytes'] for r in files.values()) + cfg['requiredStageFreeBytes'],
                'Insufficient protected baseline space')
        mkdir_public(base)
        ownership=dict(configSha256=digest(canonical(cfg)), device=base.stat().st_dev, inode=base.stat().st_ino,
            bootId=Path('/proc/sys/kernel/random/boot_id').read_text().strip())
        replace_inode(base/MARKER,canonical(ownership),0o600)
        for name in sorted(dirs-{''},key=lambda n:(len(PurePosixPath(n).parts),n)):
            mkdir_public(base/name)
        expected={r['metadata']['name'].removesuffix('/'):r for r in cfg['baseMembers']}
        seen=set()
        with tarfile.open(fileobj=stream,mode='r:gz') as bundle:
            for m in bundle:
                name=m.name.removesuffix('/')
                require(name in expected and name not in seen,'Unexpected baseline member')
                seen.add(name); row=expected[name]; meta=row['metadata']
                require(m.uid==m.gid==0 and m.mode==meta['mode'] and m.size==meta['size']
                        and m.type.decode()==meta['type'],'Baseline metadata differs')
                relative=name.removeprefix('altnet-browser').removeprefix('/')
                if m.isdir():
                    continue
                require(m.isfile() and relative in files and m.size <= 256 << 20,'Unsupported baseline inode')
                data=bundle.extractfile(m).read(m.size+1)
                require(len(data)==m.size and digest(data)==row['sha256'],'Baseline file differs')
                # Same effective a+rX,go-w permissions as the shipping installer.
                mode=(m.mode | 0o444 | (0o111 if m.mode & 0o111 else 0)) & ~0o022
                replace_inode(base/relative,data,mode)
        require(seen==set(expected),'Incomplete baseline archive')
        after=os.fstat(stream.fileno())
        require((opened.st_size,opened.st_mtime_ns,opened.st_ctime_ns)==
                (after.st_size,after.st_mtime_ns,after.st_ctime_ns),'Baseline archive changed during extraction')
    replace_inode(base/'BUILD-SHA256',(cfg['baseArchiveSha256']+'\n').encode())
    tree(base,files,dirs,allow_marker=True)


def baseline_tree(cfg, base, files, dirs):
    if cfg['baselineMode']=='archive':
        ownership=json.loads(checked_read(base/MARKER,4096))
        s=base.lstat()
        require(ownership['configSha256']==digest(canonical(cfg))
                and (ownership['device'],ownership['inode'])==(s.st_dev,s.st_ino)
                and ownership['bootId']==Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
                'Protected baseline ownership changed')
    return tree(base,files,dirs,allow_marker=cfg['baselineMode']=='archive')


def expected_stage(files, dirs, payload):
    expected = dict(files); folders = set(dirs)
    for n, data in payload.items():
        target = NATIVE + n
        require(target not in files or target == VOICE, 'Only baseline voice may be replaced')
        expected[target] = dict(bytes=len(data), sha256=digest(data))
        parent = PurePosixPath(target).parent
        while str(parent) != '.':
            folders.add(str(parent)); parent = parent.parent
    return expected, folders


def create(cfg):
    base, stage = owned_paths(cfg)
    require(not stage.exists(), 'Preserve existing stage')
    files, dirs = baseline_map(cfg['baseMembers'], cfg['baseArchiveSha256'])
    if cfg['baselineMode']=='archive':
        archive_baseline(cfg,base)
    before = baseline_tree(cfg, base, files, dirs)
    payload = addon_payload(Path(cfg['addonArchive']), cfg['addon'])
    expected, folders = expected_stage(files, dirs, payload)
    minimum = (cfg['addon']['archiveBytes'] + cfg['addon']['expandedBytes'] +
               cfg['addon']['fileCount'] * 4095 + (80 << 20))
    require(type(cfg['requiredStageFreeBytes']) is int and cfg['requiredStageFreeBytes'] >= minimum
            and shutil.disk_usage(stage.parent).free >= cfg['requiredStageFreeBytes'], 'Insufficient stage space')
    mkdir_public(stage)
    marker = dict(schema='altnet-strong-stage-owner-v1', nonce=cfg['nonce'],
                  configSha256=digest(canonical(cfg)),
                  bootId=Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
                  device=stage.stat().st_dev, inode=stage.stat().st_ino, baseBefore=before)
    # Write ownership first; a partial stage is retained, never silently deleted.
    with (stage / MARKER).open('xb') as f:
        f.write(canonical(marker))
    os.chmod(stage / MARKER, 0o600)
    for name in sorted(folders - {''}, key=lambda n: (len(PurePosixPath(n).parts), n)):
        mkdir_public(stage / name)
    for name in files:
        os.link(base / name, stage / name, follow_symlinks=False)
    for name, data in payload.items():
        replace_inode(stage / NATIVE / name, data)
    tree(stage, expected, folders, allow_marker=True)
    require(os.stat(stage/'altnet-browser').st_mode & 0o111, 'Stage browser not executable')
    require(baseline_tree(cfg, base, files, dirs) == before, 'Baseline application changed')
    return dict(ready=True, stagePath=str(stage), stageBrowser=str(stage / 'altnet-browser'),
                baseUnchanged=True, hardlinkClone=True, replacementNewInode=True,
                addonSha256=cfg['addon']['archiveSha256'], baselineMode=cfg['baselineMode'], productInstalled=False)


def assert_unreferenced(root):
    value = str(root)
    def owned(s):
        return s == value or s.startswith(value + '/') or s.startswith(value + ' (deleted)')
    def unescape(s):
        return re.sub(r'\\([0-7]{3})', lambda m: chr(int(m.group(1), 8)), s)
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit():
            continue
        try:
            for row in (proc / 'mountinfo').read_text().splitlines():
                f = row.split()
                require(not any(owned(unescape(s)) for s in (f[3], f[4])), 'Stage still mounted')
            if int(proc.name) == os.getpid():
                continue
            require(not any(owned(s.decode(errors='replace')) for s in (proc / 'cmdline').read_bytes().split(b'\0')),
                    'Stage process remains active')
            for p in (proc / 'cwd', proc / 'root', proc / 'exe', *(proc / 'fd').iterdir()):
                try:
                    require(not owned(os.readlink(p)), 'Stage remains referenced')
                except FileNotFoundError:
                    pass
            require(not any(owned(unescape(line.split(maxsplit=5)[-1])) for line in (proc / 'maps').read_text().splitlines()),
                    'Stage mapping remains active')
        except (FileNotFoundError, ProcessLookupError):
            continue


def inspect_stage(cfg):
    base, stage = owned_paths(cfg)
    files, dirs = baseline_map(cfg['baseMembers'], cfg['baseArchiveSha256'])
    payload = addon_payload(Path(cfg['addonArchive']), cfg['addon'])
    expected, folders = expected_stage(files, dirs, payload)
    info = stage.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022, 'Owned stage changed')
    marker = json.loads(checked_read(stage / MARKER, 256 << 10))
    require(marker['configSha256'] == digest(canonical(cfg)) and marker['nonce'] == cfg['nonce']
            and (marker['device'], marker['inode']) == (info.st_dev, info.st_ino)
            and marker['bootId'] == Path('/proc/sys/kernel/random/boot_id').read_text().strip(), 'Stage ownership differs')
    tree(stage, expected, folders, allow_marker=True)
    require(baseline_tree(cfg, base, files, dirs) == marker['baseBefore'], 'Baseline changed; retain stage')
    return base, stage, files, dirs, marker, info


def inspect(cfg):
    _, stage, _, _, _, _ = inspect_stage(cfg)
    return dict(ready=True, stagePath=str(stage), stageBrowser=str(stage / 'altnet-browser'),
                baseUnchanged=True, addonSha256=cfg['addon']['archiveSha256'], productInstalled=False)


def remove(cfg):
    base, stage, files, dirs, marker, info = inspect_stage(cfg)
    assert_unreferenced(stage)
    require(shutil.rmtree.avoids_symlink_attacks, 'FD-based removal unavailable')
    require((stage.lstat().st_dev, stage.lstat().st_ino) == (info.st_dev, info.st_ino), 'Stage moved')
    shutil.rmtree(stage)
    require(not stage.exists() and baseline_tree(cfg, base, files, dirs) == marker['baseBefore'], 'Removal verification failed')
    if cfg['baselineMode']=='archive':
        assert_unreferenced(base)
        shutil.rmtree(base)
        require(not base.exists(),'Protected baseline remains')
    return dict(removed=True, baseUnchanged=True, noProcessOrMountReferences=True,
                protectedBaselineRemoved=cfg['baselineMode']=='archive')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=('create', 'inspect', 'remove'))
    p.add_argument('--config', required=True, type=Path)
    p.add_argument('--config-sha256', required=True)
    args = p.parse_args()
    cfg = json.loads(checked_read(args.config, 1 << 20, args.config_sha256))
    print(json.dumps({'create': create, 'inspect': inspect, 'remove': remove}[args.action](cfg)))
