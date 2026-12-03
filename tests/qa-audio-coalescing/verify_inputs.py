"""Fail closed before native execution: exact reviewed files and source scope."""
import ast
import hashlib
import json
import os
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
BASE = 'addd6f0e2c48a2958d5a8a9d67788a1d527b68d1'
BRANCH = 'refs/heads/qa/air-voice-coalescing-20261203'
PINS = {
    'voice_transport.baseline.py':'65fbbf004f35e44127647c77e4453056b957a0e37721c2976f0576891828f1f8',
    'voice_transport.candidate.py':'5f53d2df37ad9a1dd3462f227c623a0a23965aa50c6c4468aaa9590e08b8eb37',
    'air_playout.py':'a1b83efe5cc996322b2b85129a36b96f200182792606880ed296f3c99ab2b370',
    'native_coalescing.py':'90112288de1539db08e82d87de7b59c0fa1c71af6523f7ba8dca5676c230abf9',
    'test_coalescing.py':'d5e3242f1e91c2a10449001fd91c566f6e21d690df495d6fe53311e4a25e4413',
    'test_native_coalescing.py':'1f53ed230c052919c040f82bedace21e2b8e12961cca4e6088757dc891ea7ba7',
}
PREFIX = 'tests/qa-audio-coalescing/'
WORKFLOW = '.github/workflows/air-coalescing-qa.yml'


def verify_files(root):
    for name,digest in PINS.items():
        path=root/name
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
            raise ValueError('Frozen input differs: '+name)
        ast.parse(path.read_bytes(),feature_version=(3,10))
    before=ast.parse((root/'voice_transport.baseline.py').read_bytes())
    after=ast.parse((root/'voice_transport.candidate.py').read_bytes())
    for tree in (before,after):
        room=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='Room')
        selected=[n for n in room.body if getattr(n,'name',None)=='transmit']
        if len(selected)!=1:
            raise ValueError('Unexpected transmit method')
        room.body=[n for n in room.body if n not in selected]
    if ast.dump(before)!=ast.dump(after):
        raise ValueError('Product changes outside Room.transmit')


def verify_git(root):
    def git(*args):
        return subprocess.check_output(['git',*args],cwd=root)
    if os.environ.get('GITHUB_ACTIONS')!='true' or os.environ.get('GITHUB_REF')!=BRANCH:
        raise ValueError('This runner is scoped to the isolated QA branch')
    head=git('rev-parse','HEAD').decode().strip()
    if head!=os.environ.get('GITHUB_SHA') or git('merge-base',BASE,head).decode().strip()!=BASE:
        raise ValueError('Unexpected checkout ancestry')
    changed=set(git('diff','--name-only',BASE,head).decode().splitlines())
    expected={PREFIX+n for n in (*PINS,'verify_inputs.py')}|{WORKFLOW}
    if changed!=expected:
        raise ValueError('QA commit includes unexpected or missing changes')
    for name,source in (('voice_transport.baseline.py','voice_transport.py'),('air_playout.py','air_playout.py')):
        original=git('show',BASE+':browser/tor-browser/linux/'+source)
        if original!=(HERE/name).read_bytes():
            raise ValueError('Baseline is not the published source')
    return head


def main():
    verify_files(HERE)
    head=verify_git(HERE.parents[1])
    print(json.dumps({'verified':True,'qaCommit':head,'baselineCommit':BASE,'nativeInputs':PINS,
                      'productChanged':False,'publicEndpoints':False,'secretsRequired':False}))


if __name__=='__main__':
    main()
