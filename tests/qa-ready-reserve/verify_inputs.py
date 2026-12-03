"""Exact local input and Git ancestry checks before isolated native execution."""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import subprocess

HERE=Path(__file__).resolve().parent
BASE='d03d04fb5ed87196c333a5ad8d039cbb2187ef02'
BRANCH='refs/heads/qa/air-ready-reserve-20261203'
PREFIX='tests/qa-ready-reserve/'
WORKFLOW='.github/workflows/air-ready-reserve-qa.yml'
PINS={
    'air-ready-reserve.py':'6abcb8996530b2c4a7cbb8a18a914d86c688c3515ef0567ba0ee4fa8de21a013',
    'air-reserve-replay.py':'9c15152c1d7e78ffeeb64198a55d4d61a40ffc49b7f5ac295614596ca04c8743',
    'air_playout.baseline.py':'a1b83efe5cc996322b2b85129a36b96f200182792606880ed296f3c99ab2b370',
    'air_playout.candidate.py':'785c17ec3a7acc0e4958608273ed7b08bc7a33800a52b8c832da55df366343e4',
    'run_pair.py':'181bdaddf37d0209889a4435f75d8e62b1de26bb235cee602f2fa04a8b14b76f',
}
DEPENDENCIES=('tests/air-native-recovery.py','tests/ubuntu-voice-room.py',
              'tests/ubuntu-workspace.py','tests/tor-native-ui.py',
              'tests/fixtures/reserve-replay-baseline/air_playout.py')


def verify_algorithm(before,after):
    changed='lead_ms + queued * 20 + len(shortened) * 1000 / (RATE * 2) > target_ms + 20'
    original='lead_ms + queued * 20 > target_ms + 20'
    if after.count(changed)!=1 or before.count(original)!=1:
        raise ValueError('Unexpected recovery expression')
    restored=after.replace(changed,original)
    if ast.dump(ast.parse(before))!=ast.dump(ast.parse(restored)):
        raise ValueError('Algorithm change outside the reviewed post-cut budget')


def verify_files(root):
    for name,digest in PINS.items():
        path=root/name
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
            raise ValueError('Frozen input differs: '+name)
        ast.parse(path.read_bytes(),feature_version=(3,10))
    verify_algorithm((root/'air_playout.baseline.py').read_text(encoding='utf-8'),
                     (root/'air_playout.candidate.py').read_text(encoding='utf-8'))


def verify_git(root):
    def git(*args):return subprocess.check_output(['git',*args],cwd=root)
    if os.environ.get('GITHUB_ACTIONS')!='true' or os.environ.get('GITHUB_REF')!=BRANCH:
        raise ValueError('Only the isolated QA branch may execute this workflow')
    head=git('rev-parse','HEAD').decode().strip()
    if head!=os.environ.get('GITHUB_SHA') or git('merge-base',BASE,head).decode().strip()!=BASE:
        raise ValueError('Unexpected checkout ancestry')
    expected={PREFIX+n for n in (*PINS,'verify_inputs.py')}|{WORKFLOW}
    changed=set(git('diff','--name-only',BASE,head).decode().splitlines())
    if changed!=expected or git('status','--porcelain','--untracked-files=normal').strip():
        raise ValueError('QA checkout contains unexpected/missing changes')
    if git('show',BASE+':browser/tor-browser/linux/air_playout.py')!=(HERE/'air_playout.baseline.py').read_bytes():
        raise ValueError('Baseline is not the published source')
    original_replay=git('show',BASE+':tests/air-reserve-replay.py')
    restored=(HERE/'air-reserve-replay.py').read_bytes().replace(
        PINS['air_playout.candidate.py'].encode(),PINS['air_playout.baseline.py'].encode())
    if restored!=original_replay:
        raise ValueError('Replay changed beyond its exact subject pin')
    hashes={}
    for path in DEPENDENCIES:
        before=git('show',BASE+':'+path)
        actual=root/path
        if actual.is_symlink() or actual.read_bytes()!=before:
            raise ValueError('Native fixture or dependency changed: '+path)
        hashes[path]=hashlib.sha256(before).hexdigest()
    return head,hashes


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--files-only',action='store_true')
    args=parser.parse_args()
    verify_files(HERE)
    head,dependencies=(None,{}) if args.files_only else verify_git(HERE.parents[1])
    print(json.dumps({'verified':True,'gitVerified':not args.files_only,'qaCommit':head,
        'baselineCommit':BASE,'inputs':PINS,'unchangedNativeDependencies':dependencies,
        'productChanged':False,'publicEndpoints':False,'secretsRequired':False}))
