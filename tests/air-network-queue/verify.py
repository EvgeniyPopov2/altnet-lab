"""Read-only exact baseline and QA path/hash gate, run before namespace setup."""
import argparse
import ast
import hashlib
import json
from pathlib import Path
import subprocess

BASE='86d5e5594a2bc77c00c74e592f5d4d5524d44c17'
PREFIX='tests/air-network-queue/'
QA={PREFIX+x for x in ('native.py','observer.py','abi_probe.c','test_native.py','test_observer.py','verify.py','inputs.json')}
QA.add('.github/workflows/air-network-queue.yml')

def require(value):
    if not value:raise ValueError('Exact network diagnostic source gate failed')

def git(root,*args):
    r=subprocess.run(['git','-C',str(root),*args],capture_output=True,timeout=10)
    require(r.returncode==0);return r.stdout

def verify(root):
    plan=json.loads((root/PREFIX/'inputs.json').read_bytes())
    require(plan['sourceCommit']==BASE)
    git(root,'merge-base','--is-ancestor',BASE,'HEAD')
    changed=set(git(root,'diff','--name-only',BASE,'HEAD').decode().splitlines())
    require(changed==QA)
    require(set(plan['qaFiles'])==QA-{PREFIX+'inputs.json'})
    for path,sha in {**plan['sourceFiles'],**plan['qaFiles']}.items():
        require(hashlib.sha256((root/path).read_bytes()).hexdigest()==sha)
    for path,sha in plan['sourceFiles'].items():
        require(hashlib.sha256(git(root,'show',BASE+':'+path)).hexdigest()==sha)
    require(len(plan['sourceFiles'])==3)
    module=ast.parse((root/'browser/tor-browser/linux/voice_transport.py').read_text(encoding='utf-8'))
    room=next(n for n in module.body if isinstance(n,ast.ClassDef) and n.name=='Room')
    loop=next(n for n in room.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='media_loop')
    calls=[ast.unparse(n.func) for n in ast.walk(loop) if isinstance(n,ast.Call)]
    require('self.transmit' in calls and 'self.session.receive' in calls)
    queues=[n for n in ast.walk(loop) if isinstance(n,ast.Call) and ast.unparse(n.func)=='asyncio.Queue']
    require(len(queues)==1 and len(queues[0].keywords)==1 and queues[0].keywords[0].arg=='maxsize'
            and ast.literal_eval(queues[0].keywords[0].value)==28)
    return {'sourceCommit':BASE,'qaCommit':git(root,'rev-parse','HEAD').decode().strip(),
            'sourceFiles':plan['sourceFiles'],'qaFiles':plan['qaFiles'],'verified':True,
            'roomMediaLoopPumpBindingVerified':True,'outgoingVoiceQueueCapacity':28,
            'productModified':False,'productAccepted':False}

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('root',type=Path);parser.add_argument('output',type=Path)
    args=parser.parse_args();value=verify(args.root)
    with args.output.open('x',encoding='utf-8') as f:json.dump(value,f,sort_keys=True,allow_nan=False)
