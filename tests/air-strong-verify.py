"""Read-only source guard for one isolated QA tree, never a product overlay."""
import ast
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
BASE='903776cb3dfab6de6d8e8a8f4966f0e79a0f6313'
PARENT='0d6c018fe9920a1f031b5c86391498e6b26e3563'
PINS=ROOT/'tests/fixtures/strong-pilot/pins.json'


def git(*args):
    return subprocess.check_output(['git','-C',str(ROOT),*args],env={**os.environ,'GIT_OPTIONAL_LOCKS':'0'})


def main(commit):
    assert re.fullmatch('[0-9a-f]{40}',commit)
    assert git('rev-parse','HEAD').decode().strip()==commit
    assert git('rev-parse',commit+'^').decode().strip()==PARENT
    pins=json.loads(PINS.read_bytes())
    assert pins['baseCommit']==BASE
    paths=set(pins['files'])|{'tests/fixtures/strong-pilot/pins.json'}
    assert set(git('diff','--name-only',BASE,commit).decode().splitlines())==paths
    for path,digest in pins['files'].items():
        raw=(ROOT/path).read_bytes()
        assert hashlib.sha256(raw).hexdigest()==digest
        assert git('show',commit+':'+path)==raw
        if path.endswith('.py'):ast.parse(raw,feature_version=(3,10))
    fixture=ROOT/'tests/fixtures/strong-pilot'
    assert (fixture/'voice_transport.baseline.py').read_bytes()==git('show',BASE+':browser/tor-browser/linux/voice_transport.py')
    # These are the only existing methods the experiment can change.
    allowed={'Opus':{'strong_hint'},'Room':{'broadcast'},'Session':{'__init__','state','ensure_strong_preload','close_strong','noise_scope','same_noise_scope','filter_microphone','send','run','leave'}}
    def strip(raw):
        tree=ast.parse(raw)
        for node in tree.body:
            if isinstance(node,ast.ClassDef) and node.name in allowed:
                node.body=[f for f in node.body if getattr(f,'name',None) not in allowed[node.name]]
        return ast.dump(tree,include_attributes=False)
    assert strip((fixture/'voice_transport.py').read_bytes())==strip((fixture/'voice_transport.baseline.py').read_bytes())
    for path,proof in pins['inherited'].items():
        # Historical objects need not be reachable from this separate branch.
        # Preparation compares their Git bytes; this tree retains exact SHA pins.
        assert hashlib.sha256((ROOT/path).read_bytes()).hexdigest()==proof['sha256']
    print(json.dumps(dict(sourceCommit=commit,baseCommit=BASE,paths=len(paths),
                         productChanged=False,sourceVerified=True)))


if __name__=='__main__':main(sys.argv[1])
