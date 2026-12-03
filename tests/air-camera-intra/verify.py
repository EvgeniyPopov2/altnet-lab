"""Exact QA-only branch, unchanged native source and fixture bytes."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

HERE=Path(__file__).resolve().parent
BASE='903776cb3dfab6de6d8e8a8f4966f0e79a0f6313'


def need(v):
    if not v:raise ValueError('Keyframe source binding failed')


def git(root,*args):
    r=subprocess.run(['git','-C',str(root),*args],capture_output=True,timeout=10)
    need(r.returncode==0)
    return r.stdout


def verify(root):
    plan=json.loads((HERE/'inputs.json').read_bytes())
    need(plan['baseCommit']==BASE)
    git(root,'merge-base','--is-ancestor',BASE,'HEAD')
    need(set(git(root,'diff','--name-only',BASE,'HEAD').decode().splitlines())==set(plan['qaFiles'])|{'tests/air-camera-intra/inputs.json'})
    for path,digest in {**plan['sourceFiles'],**plan['qaFiles']}.items():
        need(hashlib.sha256((root/path).read_bytes()).hexdigest()==digest)
    for path,digest in plan['sourceFiles'].items():
        need(hashlib.sha256(git(root,'show',BASE+':'+path)).hexdigest()==digest)
    return {'verified':True,'baseCommit':BASE,'qaCommit':git(root,'rev-parse','HEAD').decode().strip(),
            'sourceFiles':plan['sourceFiles'],'qaFiles':plan['qaFiles'],'productChanged':False,'productAccepted':False}


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('source',type=Path);p.add_argument('output',type=Path);a=p.parse_args()
    with a.output.open('x',encoding='utf-8') as f:json.dump(verify(a.source),f,sort_keys=True,allow_nan=False)
