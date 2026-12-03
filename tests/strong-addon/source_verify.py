"""Read-only exact branch/source/payload guards before any native execution."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess

HERE=Path(__file__).absolute().parent
REPO=HERE.parents[1]
BASE='6aac6492df9ce4c46fb2d645349ee45bf494f203'
PARENT='edd782005a1d0896b49f5aa8234a852a00d946a9'
BRANCH='refs/heads/qa/air-strong-addon-path-20261204'


def sha(b):return hashlib.sha256(b).hexdigest()


def git(*args):
    return subprocess.check_output(['git',*args],cwd=REPO,env={**os.environ,'GIT_OPTIONAL_LOCKS':'0'})


def verify(commit,package=None):
    pins=json.loads((HERE/'source-pins.json').read_bytes())
    assert os.environ.get('GITHUB_REF')==BRANCH
    assert git('rev-parse','HEAD').decode().strip()==commit
    assert git('rev-list','--parents','-n','1',commit).decode().split()==[commit,PARENT]
    changed=set(git('diff','--name-only',BASE,commit).decode().splitlines())
    allowed=set(pins['files'])|{'tests/strong-addon/source-pins.json','tests/strong-addon/source_verify.py'}
    assert changed==allowed
    for name,row in pins['files'].items():
        raw=(REPO/name).read_bytes()
        assert sha(raw)==row['sha256'] and len(raw)==row['bytes']
        assert raw==git('show',commit+':'+name)
    for name,digest in pins['inherited'].items():
        assert sha((REPO/name).read_bytes())==digest
        assert git('show',BASE+':'+name)==(REPO/name).read_bytes()
    report=dict(schema='altnet-strong-addon-source-v1',commit=commit,parent=PARENT,nativeBase=BASE,
                sourceFiles={name:sha((REPO/name).read_bytes()) for name in sorted(allowed)},
                inherited=pins['inherited'],onlyQaChanges=True,packageMatchesLocal=None)
    if package:
        actual=json.loads(package.read_bytes())
        for key in ('payloadInventorySha256','manifestSha256','loaderSha256','voiceSha256','expandedBytes','fileCount'):
            assert actual[key]==pins['package'][key]
        assert actual['nativeReady'] is True and actual['productAccepted'] is False
        report['packageMatchesLocal']=True
        report['actualArchiveSha256']=actual['archiveSha256']
        report['localArchiveSha256']=pins['package']['archiveSha256']
        report['compressedContainerByteExact']=actual['archiveSha256']==pins['package']['archiveSha256']
    output=Path(os.environ['RUNNER_TEMP'])/'strong-addon-source.json'
    output.write_text(json.dumps(report,indent=2,sort_keys=True)+'\n',encoding='utf-8')
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('commit');parser.add_argument('--package',type=Path)
    args=parser.parse_args();print(json.dumps(verify(args.commit,args.package),indent=2))
