"""Exact QA-only branch and isolated candidate, no checkout mutation."""
import argparse
import ast
import hashlib
import json
from pathlib import Path
import subprocess
import sys

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from test_pacing import normalize
BASE='86d5e5594a2bc77c00c74e592f5d4d5524d44c17'
PREFIX='tests/air-camera-unsent/'
NAMES=('native.py','air_tracks_candidate.py','camera_fixture.py','test_camera_fixture.py',
       'observer.py','network_trace.py','transport_fixture.py','abi_probe.c','test_pacing.py','verify.py','inputs.json')
QA={PREFIX+n for n in NAMES}|{'.github/workflows/air-camera-unsent.yml'}


def require(value):
    if not value:raise ValueError('Exact camera unsent QA binding failed')


def git(root,*args):
    r=subprocess.run(['git','-C',str(root),*args],capture_output=True,timeout=10)
    require(r.returncode==0);return r.stdout


def verify(root):
    plan=json.loads((HERE/'inputs.json').read_bytes());require(plan['sourceCommit']==BASE)
    git(root,'merge-base','--is-ancestor',BASE,'HEAD')
    require(set(git(root,'diff','--name-only',BASE,'HEAD').decode().splitlines())==QA)
    require(set(plan['qaFiles'])==QA-{PREFIX+'inputs.json'})
    for path,digest in {**plan['sourceFiles'],**plan['qaFiles']}.items():
        require(hashlib.sha256((root/path).read_bytes()).hexdigest()==digest)
    for path,digest in plan['sourceFiles'].items():require(hashlib.sha256(git(root,'show',BASE+':'+path)).hexdigest()==digest)
    original=ast.parse((root/'browser/tor-browser/linux/air_tracks.py').read_bytes())
    subject=ast.parse((HERE/'air_tracks_candidate.py').read_bytes())
    require(ast.dump(normalize(subject))==ast.dump(original))
    voice=ast.parse((root/'browser/tor-browser/linux/voice_transport.py').read_bytes())
    room=next(n for n in voice.body if isinstance(n,ast.ClassDef) and n.name=='Room')
    loop=next(n for n in room.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='media_loop')
    text=ast.unparse(loop);require('self.transmit(writer, queue, meter)' in text and 'self.session.receive(reader, codec, meter, output, first_packet)' in text)
    require('asyncio.Queue(maxsize=28)' in text)
    return {'sourceCommit':BASE,'qaCommit':git(root,'rev-parse','HEAD').decode().strip(),
        'verified':True,'sourceFiles':plan['sourceFiles'],'qaFiles':plan['qaFiles'],
        'actualRoomMediaLoopBindingVerified':True,'outsideCameraUnsentAstUnchanged':True,
        'productChanged':False,'productAccepted':False}


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('source',type=Path);p.add_argument('output',type=Path);args=p.parse_args()
    value=verify(args.source)
    with args.output.open('x',encoding='utf-8') as f:json.dump(value,f,sort_keys=True,allow_nan=False)
