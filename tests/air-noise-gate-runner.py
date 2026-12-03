"""Диагностический hard-gate pilot; без SSH, профилей или real-time служб.

Скачиваются только проверенные публичные исходники/модель/клавиатура.
Baseline — точные небольшие Git blobs, а не архив приложения или данные ВМ.
"""
from pathlib import Path, PurePosixPath
import argparse
import ctypes
import hashlib
import json
import math
import os
import signal
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request

HERE = Path(__file__).resolve().parent
TOOLCHAIN = '1.79.0'
MAX_SECONDS = 1050  # ещё 150 секунд остаются job на выгрузку, не на DSP
LOG_LIMIT = 4 << 20
ARTIFACT_LIMIT = 128 << 20
SOURCE_ROOT = 'DeepFilterNet-978576aa8400552a4ce9730838c635aa30db5e61'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def require(value, message):
    if not value:
        raise ValueError(message)


def dump(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + '\n', encoding='utf-8', newline='\n')


def download(row, destination, deadline):
    require(row['url'].startswith(('https://raw.githubusercontent.com/', 'https://codeload.github.com/')),
        'Non-approved upstream URL')
    require(not destination.exists(), 'Refuse download overwrite')
    maximum = row.get('bytes', 12 << 20)
    require(type(maximum) is int and 0 < maximum <= 110 << 20, 'Download quota differs')
    count = 0
    digest = hashlib.sha256()
    with urllib.request.urlopen(row['url'], timeout=30) as reply, destination.open('xb') as out:
        require(reply.url.startswith(('https://raw.githubusercontent.com/', 'https://codeload.github.com/')),
            'Unexpected download redirect')
        while True:
            require(time.monotonic() < deadline, 'Download deadline reached')
            data = reply.read(1 << 20)
            if not data:
                break
            count += len(data)
            require(count <= maximum, 'Download exceeds quota')
            digest.update(data)
            out.write(data)
    require(digest.hexdigest() == row['sha256'], 'Official input SHA differs')
    if 'bytes' in row:
        require(count == row['bytes'], 'Official input size differs')


def extract_source(archive, directory):
    """Ни extractall, ни создание ссылок: единственный известный README alias копируется."""
    require(not directory.exists(), 'Source directory already exists')
    with tarfile.open(archive, 'r:gz') as tar:
        members = tar.getmembers()
        require(len(members) == 185, 'Source inventory differs')
        total, names, aliases = 0, set(), []
        for member in members:
            name = PurePosixPath(member.name)
            require(not name.is_absolute() and '..' not in name.parts and name.parts[0] == SOURCE_ROOT
                and '\\' not in member.name and ':' not in member.name,
                'Unsafe upstream path')
            relative = PurePosixPath(*name.parts[1:])
            require(str(relative) not in names, 'Duplicate source path')
            names.add(str(relative))
            if member.issym():
                require(str(relative) == 'DeepFilterNet/README.md' and member.linkname == '../README.md',
                    'Unexpected upstream symlink')
                aliases.append(relative)
            else:
                require(member.isdir() or member.isfile(), 'Unsupported upstream member')
            total += member.size
        require(total == 108256255 and len(aliases) == 1, 'Expanded source inventory differs')
        directory.mkdir(mode=0o700)
        for member in members:
            relative = PurePosixPath(*PurePosixPath(member.name).parts[1:])
            out = directory.joinpath(*relative.parts)
            if member.isdir():
                out.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                out.parent.mkdir(parents=True, exist_ok=True)
                with tar.extractfile(member) as source, out.open('xb') as target:
                    shutil.copyfileobj(source, target)
                require(out.stat().st_size == member.size, 'Incomplete source extraction')
        for relative in aliases:
            shutil.copyfile(directory / 'README.md', directory.joinpath(*relative.parts))


def patch_manifest(source, expected):
    manifest = source / 'libDF/Cargo.toml'
    require(sha(manifest) == expected, 'Original Cargo manifest differs')
    raw = manifest.read_bytes()
    anchor = b'[lib]\nname = "df"\npath = "src/lib.rs"\n'
    require(raw.count(anchor) == 1 and b'crate-type' not in raw, 'Unexpected library manifest')
    changed = raw.replace(anchor, anchor + b'crate-type = ["cdylib"]\n')
    manifest.write_bytes(changed)
    return {'originalSha256': expected, 'compiledManifestSha256': sha(manifest),
        'change': 'Only add crate-type=[cdylib]; no Rust DSP or Cargo.lock change'}


def child(command, *, cwd, env, output, label, timeout, deadline, memory_limit=False):
    """Только собственная группа процессов, с сохранением ограниченных stdout/stderr."""
    timeout = min(timeout, deadline - time.monotonic())
    require(timeout > 0, 'Experiment deadline reached')
    stdout, stderr = output / (label + '.stdout.log'), output / (label + '.stderr.log')
    began = time.monotonic()
    def limits():
        import resource
        resource.setrlimit(resource.RLIMIT_CPU, (math.ceil(timeout) + 5, math.ceil(timeout) + 10))
        if memory_limit:
            resource.setrlimit(resource.RLIMIT_AS, (5 << 30, 5 << 30))
    with stdout.open('xb') as out, stderr.open('xb') as err:
        process = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
            stdout=out, stderr=err, start_new_session=True, preexec_fn=limits)
        reason = None
        try:
            while process.poll() is None:
                if time.monotonic() - began > timeout:
                    reason = 'deadline'
                    break
                if max(stdout.stat().st_size, stderr.stat().st_size) > LOG_LIMIT:
                    reason = 'log-quota'
                    break
                time.sleep(.25)
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=3)
    if max(stdout.stat().st_size, stderr.stat().st_size) > LOG_LIMIT:
        reason = 'log-quota'
    return {'exitCode': process.returncode, 'terminationReason': reason,
        'wallSeconds': time.monotonic() - began,
        'logs': {p.name: {'bytes': p.stat().st_size, 'sha256': sha(p)} for p in (stdout, stderr)}}


def git_baseline(repository, work, manifest):
    proof = {}
    for path, row in manifest['baselineFiles'].items():
        result = subprocess.run(['git', '-C', str(repository), 'show', manifest['baselineCommit'] + ':' + path],
            stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=15)
        require(len(result.stdout) < 3 << 20 and hashlib.sha256(result.stdout).hexdigest() == row['sha256'],
            'Pinned baseline Git blob differs')
        target = work / row['destination']
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as out:
            out.write(result.stdout)
        proof[path] = {'sha256': row['sha256'], 'bytes': len(result.stdout)}
    return proof


def system_inventory():
    """Те же system библиотеки у обоих backend; без hostname или конфигурации сети."""
    opus = Path('/usr/lib/x86_64-linux-gnu/libopus.so.0').resolve(strict=True)
    library = ctypes.CDLL(str(opus))
    library.opus_get_version_string.restype = ctypes.c_char_p
    library.opus_get_version_string.argtypes = []
    result = {'opus': {'sha256': sha(opus),
        'version': library.opus_get_version_string().decode('ascii')}, 'python': sys.version.split()[0]}
    for name in ('ffmpeg', 'gcc'):
        completed = subprocess.run([name, '-version' if name == 'ffmpeg' else '--version'],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=5, check=True)
        require(len(completed.stdout) < 32768, 'Unexpected tool version output')
        result[name] = completed.stdout.decode('utf-8').splitlines()[0]
    import numpy
    result['numpy'] = numpy.__version__
    return result


VARIANTS = ('upstream', 'min-db-only', 'energy-only', 'both')
TRACT_SHA = 'ad809ddb10e489990e572a8e97d79394df762c6f9c16a8defc9484d03c94426b'


def patch_gate_variant(source, variant):
    require(variant in VARIANTS, 'Unknown gate variant')
    path = source / 'libDF/src/tract.rs'
    require(sha(path) == TRACT_SHA, 'Original tract source differs')
    raw, changed = path.read_bytes(), path.read_bytes()
    replacements = []
    if variant in ('min-db-only', 'both'):
        replacements.append((b'min_db_thresh: -10.,', b'min_db_thresh: -100.,'))
    if variant in ('energy-only', 'both'):
        replacements.append((b'if rms < 1e-7 {', b'if false && rms < 1e-7 {'))
    for old, new in replacements:
        require(changed.count(old) == 1, 'Expected one exact upstream gate')
        changed = changed.replace(old, new)
    restored = changed
    for old, new in replacements:
        restored = restored.replace(new, old)
    require(restored == raw, 'Unexpected source edit')
    path.write_bytes(changed)
    return {'originalSha256': TRACT_SHA, 'candidateSha256': sha(path), 'variant': variant,
        'minDbThreshold': -100 if variant in ('min-db-only', 'both') else -10,
        'energyEarlyReturnEnabled': variant not in ('energy-only', 'both'),
        'attenuationLimitUnchanged': 100, 'otherSourceBytesUnchanged': True}


def compare_results(left, right, left_run, right_run):
    valid = all(run.get('exitCode') == 0 and run.get('terminationReason') is None
        and report.get('status') == 'measured' and report.get('diagnosticValid') is True
        and report.get('accepted') is False and report.get('full56AcceptanceExecuted') is False
        and [row.get('case') for row in report.get('cases', [])] == [0, 22, 52, 54]
        for report, run in ((left, left_run), (right, right_run)))
    valid = bool(valid and left.get('variant') == 'upstream' and right.get('variant') in VARIANTS[1:])
    same = valid and all(left.get(key) == right.get(key) for key in (
        'headroom', 'fixtures', 'criteriaSha256', 'headroomPlannerSha256'))
    if same:
        a, b = left['nativeProof']['renders'], right['nativeProof']['renders']
        same = len(a) == len(b) == 16 and all(
            (x['case'], x['branch'], x['inputSha256']) == (y['case'], y['branch'], y['inputSha256'])
            and (x['branch'] not in ('clean-opus', 'noisy-off') or x['outputSha256'] == y['outputSha256'])
            for x, y in zip(a, b))
        same = same and all(x['cleanOpus'] == y['cleanOpus'] and x['source'] == y['source']
            for x, y in zip(left['cases'], right['cases']))
    return {'schema': 'altnet-dfn-hardgate-paired-pilot-v1',
        'status': 'complete-diagnostic-not-accepted' if same else 'inconclusive',
        'diagnosticValid': bool(same), 'accepted': False, 'passed': False,
        'sameInputsAndCleanControls': bool(same), 'full56AcceptanceExecuted': False,
        'cases': [{'case': x['case'], 'before': x['classification'], 'after': y['classification'],
            'beforeParts': x['filtered']['train']['threePartMatches'],
            'afterParts': y['filtered']['train']['threePartMatches']}
            for x, y in zip(left.get('cases', []), right.get('cases', []))] if same else [],
        'limitation': 'Four fixed diagnostic cases cannot establish full-corpus quality; thresholds unchanged.'}


def counts(report):
    rows = report.get('cases', [])
    return {name: sum(row.get('classification') == name for row in rows)
        for name in ('passed', 'filter-failed', 'source-control-invalid')}


def stage_artifacts(directory, report):
    """Выделенная выгрузка: quota failure сохраняет малый отказ, а не старый PASS."""
    files = [p for p in directory.rglob('*') if p.is_file()]
    total = sum(p.stat().st_size for p in files)
    valid = total <= ARTIFACT_LIMIT - 65536 and len(files) <= 128
    report.update(artifactBytes=total, artifactWithinBudget=valid)
    if not valid:
        report.update(passed=False, accepted=False, diagnosticValid=False, status='failed-or-inconclusive', failureClass='ArtifactQuotaExceeded')
    dump(directory / 'run.json', report)
    target = directory / 'artifact'
    require(not target.exists(), 'Refuse artifact staging overwrite')
    target.mkdir(mode=0o700)
    selected = files if valid else [directory / 'run.json']
    for path in selected:
        relative = path.relative_to(directory)
        require(not path.is_symlink(), 'Refuse artifact link')
        out = target / relative
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, out)
    require(sum(p.stat().st_size for p in target.rglob('*') if p.is_file()) <= ARTIFACT_LIMIT,
        'Staged artifact exceeds fixed quota')
    return valid


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--repository', type=Path, required=True)
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    manifest = json.loads((HERE / 'fixtures/air-noise-dfn-upstream.json').read_text(encoding='utf-8'))
    if not args.execute:
        print(json.dumps({'status': 'prepared-not-executed', 'sourceCommit': manifest['sourceCommit'],
            'toolchain': TOOLCHAIN, 'diagnosticCasesPerBackend': 4, 'wallBudgetSeconds': MAX_SECONDS}))
        return
    require(sys.platform.startswith('linux') and os.uname().machine == 'x86_64', 'Ubuntu x86_64 required')
    require(not args.work.exists() and not args.output.exists(), 'Use new owned work and output directories')
    os.umask(0o077)
    args.work.mkdir(parents=True, mode=0o700)
    args.output.mkdir(parents=True, mode=0o700)
    budget = MAX_SECONDS
    if 'ALTNET_DFN_STOP_UNIX' in os.environ:
        budget = min(budget, float(os.environ['ALTNET_DFN_STOP_UNIX']) - time.time())
    require(math.isfinite(budget) and budget > 0, 'Job preparation exhausted execution budget')
    deadline = time.monotonic() + budget
    report = {'schema': 'altnet-dfn-hardgate-build-and-run-v1', 'status': 'preparing', 'passed': False, 'accepted': False, 'diagnosticValid': False,
        'manifestSha256': sha(HERE / 'fixtures/air-noise-dfn-upstream.json'),
        'sourceCommit': manifest['sourceCommit'], 'baselineCommit': manifest['baselineCommit'],
        'toolchain': TOOLCHAIN, 'build': {}, 'runs': {}, 'privateVmInputs': False}
    env = {key: value for key, value in os.environ.items() if key in ('PATH', 'LANG', 'LD_LIBRARY_PATH')}
    env.update(HOME=str(args.work), TMPDIR=str(args.work), CARGO_HOME=str(args.work / 'cargo'),
        RUSTUP_HOME=str(args.work / 'rustup'), CARGO_BUILD_JOBS='2', RAYON_NUM_THREADS='1',
        OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1', ALTNET_AIR_TRACE='0', LANG='C.UTF-8')
    try:
        report['system'] = system_inventory()
        report['baselineFiles'] = git_baseline(args.repository, args.work, manifest)
        for row in manifest['files']:
            download(row, args.work / row['name'], deadline)
        download(manifest['keyboardsLicense'], args.work / 'licenses/ms-snsd-LICENSE', deadline)
        fixture = json.loads((HERE / 'fixtures/air-noise-manifest.json').read_text())
        keys = args.work / 'keyboards'
        keys.mkdir()
        for row in fixture['recordedKeyboards']:
            download(row, keys / row['name'], deadline)
        speech = Path('/usr/share/sounds/alsa')
        require(all(sha(speech / name) == digest for name, digest in fixture['speech'].items()),
            'ALSA public speech fixture differs')
        source = args.work / 'upstream'
        extract_source(args.work / manifest['files'][0]['name'], source)
        for name, digest in manifest['sourcePins'].items():
            require(sha(source / name) == digest, 'Pinned source/license differs')
        require(sha(source / 'models/DeepFilterNet3_onnx.tar.gz') == manifest['files'][1]['sha256'],
            'Embedded default model differs from external model')
        report['build']['manifest'] = patch_manifest(source, manifest['sourcePins']['libDF/Cargo.toml'])
        for name in ('LICENSE', 'LICENSE-MIT', 'LICENSE-APACHE'):
            shutil.copyfile(source / name, args.work / 'licenses' / ('dfn-' + name))
        alsa_license = Path('/usr/share/doc/alsa-utils/copyright')
        require(alsa_license.is_file(), 'ALSA license receipt missing')
        shutil.copyfile(alsa_license, args.work / 'licenses/alsa-utils-copyright')
        rustup = shutil.which('rustup')
        require(rustup is not None, 'GitHub runner rustup missing')
        report['build']['toolchainInstall'] = child([rustup, 'toolchain', 'install', TOOLCHAIN, '--profile', 'minimal', '--no-self-update'],
            cwd=source, env=env, output=args.output, label='toolchain', timeout=150, deadline=deadline)
        require(report['build']['toolchainInstall']['exitCode'] == 0, 'Pinned Rust setup failed')
        for name in ('rustc', 'cargo'):
            result = subprocess.run([rustup, 'run', TOOLCHAIN, name, '--version'], env=env,
                stdin=subprocess.DEVNULL, capture_output=True, timeout=10, check=True)
            version = result.stdout.decode('utf-8').strip()
            require(version.startswith(name + ' ' + TOOLCHAIN + ' '), 'Toolchain version differs')
            report['build'][name] = version
        command = [rustup, 'run', TOOLCHAIN, 'cargo', 'build', '--locked', '--release',
            '--no-default-features', '--features', 'capi', '-p', 'deep_filter', '--lib', '-j', '2']
        report['build']['arguments'] = command[3:]
        report['build']['compile'] = child(command, cwd=source, env=env, output=args.output,
            label='compile', timeout=480, deadline=deadline)
        require(report['build']['compile']['exitCode'] == 0, 'Pinned DFN build failed')
        require(sha(source / 'Cargo.lock') == manifest['sourcePins']['Cargo.lock'], 'Cargo changed pinned lock')
        library = source / 'target/release/libdf.so'
        require(library.is_file() and library.stat().st_size < 128 << 20, 'Bounded C ABI output missing')
        report['build']['library'] = {'sha256': sha(library), 'bytes': library.stat().st_size}
        report['build']['cargoLockSha256'] = sha(source / 'Cargo.lock')
        baseline_library = args.work / 'dfn-upstream.so'
        shutil.copyfile(library, baseline_library)
        tract = source / 'libDF/src/tract.rs'
        original_tract = tract.read_bytes()
        require(hashlib.sha256(original_tract).hexdigest() == TRACT_SHA, 'Original gates differ')
        libraries = {'upstream': baseline_library}
        report['build']['gateVariants'] = {'upstream': patch_gate_variant(source, 'upstream')}
        for variant in VARIANTS[1:]:
            tract.write_bytes(original_tract)
            change = patch_gate_variant(source, variant)
            built = child(command, cwd=source, env=env, output=args.output,
                label='compile-'+variant, timeout=180, deadline=deadline)
            require(built['exitCode'] == 0, 'Incremental gate build failed')
            require(sha(source / 'Cargo.lock') == manifest['sourcePins']['Cargo.lock'], 'Candidate changed Cargo.lock')
            candidate_library = args.work / ('dfn-'+variant+'.so')
            shutil.copyfile(library, candidate_library)
            libraries[variant] = candidate_library
            report['build']['gateVariants'][variant] = {**change, 'compile': built,
                'librarySha256': sha(candidate_library), 'libraryBytes': candidate_library.stat().st_size}
        # Отдельные последовательно выполняющиеся процессы исключают конфликт state и CPU.
        results = {}
        for variant in VARIANTS:
            library = libraries[variant]
            output = args.output / variant
            cmd = [sys.executable, '-IB', str(HERE / 'air-noise-gate.py'), '--execute', '--variant', variant,
                '--native', str(args.work / 'native'), '--probe', str(args.work / 'external-air-av-probe.py'),
                '--speech-dir', str(speech), '--keyboards-dir', str(keys), '--output', str(output)]
            cmd.extend(['--library', str(library), '--library-sha256', sha(library),
                    '--model', str(args.work / 'DeepFilterNet3_onnx.tar.gz')])
            report['status'] = 'measuring-' + variant
            dump(args.output / 'run.json', report)
            run = report['runs'][variant] = child(cmd, cwd=HERE, env=env, output=args.output,
                label=variant, timeout=240,
                deadline=deadline, memory_limit=True)
            path = output / 'result.json'
            if path.is_file() and path.stat().st_size < 8 << 20:
                results[variant] = json.loads(path.read_text(encoding='utf-8'))
                run['resultSha256'] = sha(path)
            else:
                results[variant] = {}
            require(run['exitCode'] in (0, 1) and run['terminationReason'] is None
                and results[variant].get('status') == 'measured', 'Native branch incomplete')
        pairs = {variant: compare_results(results['upstream'], results[variant],
            report['runs']['upstream'], report['runs'][variant]) for variant in VARIANTS[1:]}
        valid = all(pair['diagnosticValid'] for pair in pairs.values())
        dump(args.output / 'comparison.json', {'schema': 'altnet-dfn-factorial-pilot-v1',
            'accepted': False, 'diagnosticValid': valid, 'full56AcceptanceExecuted': False, 'comparisons': pairs})
        report.update(status='complete-diagnostic-not-accepted' if valid else 'inconclusive',
            passed=False, accepted=False, diagnosticValid=valid)

    except Exception as error:
        report.update(status='failed-or-inconclusive', passed=False, failureClass=type(error).__name__,
            failureReason=str(error)[:200])
    finally:
        if (args.work / 'licenses').is_dir():
            shutil.copytree(args.work / 'licenses', args.output / 'licenses', dirs_exist_ok=True)
        dump(args.output / 'run.json', report)
        stage_artifacts(args.output, report)
    print(json.dumps({'status': report['status'], 'passed': report['passed']}))
    if not report.get('diagnosticValid', False):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
