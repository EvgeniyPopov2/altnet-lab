"""Bounded QA-only paired native graph lifetime diagnostic; no product acceptance."""
import argparse
import ast
import copy
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import runpy
import shutil
import subprocess
import sys
import tarfile
import time

BASE='ccba8172f32b8b5936dd650cb1f76480aa675ff9'
SUBJECT='418a23112f942c835444f0a7c7044a476f8c06ef'
TREES={BASE:'f1d979e1c6e25a1906ac72995b9f187364c6aa0f',SUBJECT:'4ac52cd7bd1b7291b5f54ec397c9dccf07af5cf4'}
TEST='tests/air-native-capture.py'
TEST_SHA='1677be8a4a4a210e8864eb70c237619dfddd8307f050abb1d6752710578db12b'
PROBE_SHA='b22b2cfaa0d4fccc03bc759c79842653b2037f5c722d6ed50e47ffe93a3502a5'
NATIVE='browser/tor-browser/linux'
QA_PATHS={'.github/workflows/air-camera-graph-lifetime.yml','tests/air-camera-graph-lifetime.py','tests/air-camera-graph-lifetime-tests.py'}
PAIRS=12
SECONDS=180


def require(value,code):
    if not value:raise ValueError(code)


def digest(raw):return hashlib.sha256(raw).hexdigest()


def dump(path,value):
    raw=(json.dumps(value,indent=2,allow_nan=False)+'\n').encode()
    require(len(raw)<=2<<20,'json-bound')
    with path.open('xb') as f:f.write(raw)


def original_verdict(result):
    """The existing test's assertions, including immediate final thread equality."""
    sizes=result['sizes'];rows=result['snapshots'];pools={}
    shapes=sizes==[[256,144],[128,72]]*6
    counts=len(rows)==12 and len(sizes)==12
    graphs=all(r['graphs']==1 for r in rows)
    stable=True
    for size,row in zip(sizes,rows):
        first=pools.setdefault(tuple(size),row['threads'])
        stable=stable and row['threads']<=first+1
    equal=result['finalThreads']==result['initialThreads']
    return {'sizes':shapes,'snapshots':counts,'singleGraph':graphs,'boundedPools':stable,
        'immediateThreadEquality':equal,'passed':shapes and counts and graphs and stable and equal}


def instrument(source):
    tree=ast.parse(source)
    fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='graph_lifetime_capture')
    require(digest(ast.get_source_segment(source,fn).encode())==PROBE_SHA,'probe-source')
    old=copy.deepcopy(fn);new=[];found=[]
    for node in fn.body:
        new.append(node)
        if isinstance(node,ast.Assign) and len(node.targets)==1 and isinstance(node.targets[0],ast.Name):
            name=node.targets[0].id
            if name in ('initial_threads','final_threads'):
                new.append(ast.Expr(ast.Call(ast.Name('_qa_observe',ast.Load()),[ast.Constant(name)],[])))
                found.append(name)
    require(found==['initial_threads','final_threads'],'hook-count-order')
    fn.body=new
    stripped=copy.deepcopy(fn)
    stripped.body=[n for n in stripped.body if not (isinstance(n,ast.Expr) and isinstance(n.value,ast.Call)
        and isinstance(n.value.func,ast.Name) and n.value.func.id=='_qa_observe')]
    require(ast.dump(stripped,include_attributes=False)==ast.dump(old,include_attributes=False),'changed-original-algorithm')
    return ast.fix_missing_locations(ast.Module(body=[fn],type_ignores=[]))


def tasks(root=Path('/proc/self/task')):
    paths=list(root.iterdir());require(len(paths)<=256,'task-count')
    rows=[]
    for path in sorted(paths,key=lambda p:int(p.name)):
        require(path.name.isdecimal(),'task-id')
        try:
            # Only the current synthetic child. No cmdline/env/stack/addresses.
            stat=(path/'stat').read_text(encoding='ascii')
            tail=stat[stat.rfind(')')+2:].split()
            comm=(path/'comm').read_text(encoding='ascii').strip()
            wchan=(path/'wchan').read_text(encoding='ascii').strip()
            require(len(comm)<=64 and re.fullmatch(r'[A-Za-z0-9_. -]+',comm) is not None,'comm-shape')
            require(len(wchan)<=96 and re.fullmatch(r'[A-Za-z0-9_]+',wchan) is not None,'wchan-shape')
            rows.append({'tid':int(path.name),'startTicks':int(tail[19]),'comm':comm,'wchan':wchan,'state':tail[0]})
        except FileNotFoundError:
            rows.append({'tid':int(path.name),'vanishedDuringRead':True})
    return rows


class Observation:
    def __init__(self):self.initial=None;self.samples=[];self.durationNs=0

    def __call__(self,point):
        if point=='initial_threads':
            self.initial=tasks();return
        require(point=='final_threads' and self.initial is not None,'observation-order')
        start=time.monotonic_ns();deadline=start+450_000_000
        # No additional gc/close/join and no decoder is constructed during this window.
        while True:
            now=time.monotonic_ns()
            if self.samples and now>=deadline:break
            self.samples.append({'afterImmediateCountNs':now-start,'tasks':tasks()})
            require(len(self.samples)<=25,'sample-bound')
            left=(deadline-time.monotonic_ns())/1e9
            if left<=0:break
            time.sleep(min(.02,left))
        self.durationNs=time.monotonic_ns()-start

    def report(self):
        initial={(r['tid'],r.get('startTicks')) for r in self.initial if 'startTicks' in r}
        rows=[]
        for sample in self.samples:
            rows.append({**sample,'extraTasks':[r for r in sample['tasks'] if 'startTicks' in r
                and (r['tid'],r['startTicks']) not in initial]})
        return {'initialTasks':self.initial,'postCountSamples':rows,'durationNs':self.durationNs,
            'withinHalfSecond':self.durationNs<=500_000_000,'noAdditionalCleanup':True,
            'scope':'Supplementary observation only; never replaces original immediate equality.'}


def child(snapshot,output):
    require(sys.platform.startswith('linux'),'linux-only')
    test=snapshot/TEST;source=test.read_text(encoding='utf-8')
    require(digest(test.read_bytes())==TEST_SHA,'test-sha')
    # Imports and the entire native worker are original pinned bytes.
    ns=runpy.run_path(str(test),run_name='qa_import_only')
    observer=Observation();ns['_qa_observe']=observer
    exec(compile(instrument(source),str(test),'exec'),ns)
    result=ns['graph_lifetime_capture']()
    result['supplementary']=observer.report()
    import av
    result['runtime']={'python':platform.python_version(),'pyav':av.__version__,
        'libraryVersions':av.library_versions,'platform':platform.system(),'machine':platform.machine(),
        'cpuCount':os.cpu_count()}
    dump(output,result)


def git(repo,*args):
    return subprocess.check_output(['git','-C',str(repo),*args],timeout=20,env={**os.environ,'GIT_OPTIONAL_LOCKS':'0'})


def snapshot(repo,commit,target):
    require(git(repo,'rev-parse',commit+':'+NATIVE).decode().strip()==TREES[commit],'native-tree')
    require(digest(git(repo,'show',commit+':'+TEST))==TEST_SHA,'test-git-sha')
    raw=git(repo,'archive','--format=tar',commit,NATIVE,TEST)
    require(len(raw)<=8<<20,'archive-bound')
    proof={}
    with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
        members=archive.getmembers();require(len(members)<=64,'members-bound')
        seen=set()
        for member in members:
            p=PurePosixPath(member.name)
            require(not p.is_absolute() and '..' not in p.parts and '\\' not in member.name,'unsafe-path')
            require(member.isfile() or member.isdir(),'special-member')
            require(member.name not in seen,'duplicate-member');seen.add(member.name)
            if member.isfile():require(member.name==TEST or member.name.startswith(NATIVE+'/'),'unexpected-file')
            else:require(member.name in ('browser','browser/tor-browser',NATIVE,NATIVE+'/rnnoise','tests'),'unexpected-directory')
        target.mkdir(mode=0o700)
        for member in members:
            path=target.joinpath(*PurePosixPath(member.name).parts)
            if member.isdir():path.mkdir(parents=True,exist_ok=True)
            else:
                value=archive.extractfile(member).read();require(len(value)==member.size,'short-member')
                path.parent.mkdir(parents=True,exist_ok=True)
                path.open('xb').write(value);proof[member.name]=digest(value)
    return {'commit':commit,'nativeTree':TREES[commit],'testSha256':TEST_SHA,'files':proof}


def order(pair):return [('baseline',BASE),('subject',SUBJECT)] if pair%2==0 else [('subject',SUBJECT),('baseline',BASE)]


def stage(output,report):
    paths=[p for p in output.iterdir() if p.is_file()]
    # Reserve the same bounded JSON writer's maximum for the final summary.
    valid=(len(paths)+1<=160 and sum(p.stat().st_size for p in paths)+(2<<20)<=32<<20
        and all(not p.is_symlink() and p.suffix in ('.json','.stdout','.stderr') for p in paths))
    if not valid:
        report.update(diagnosticCompleted=False,artifactWithinBudget=False,errorCode='artifact-quota')
    else:report['artifactWithinBudget']=True
    target=output/'artifact';target.mkdir(mode=0o700)
    dump(output/'summary.json',report)
    if valid:
        for path in paths:shutil.copyfile(path,target/path.name)
    shutil.copyfile(output/'summary.json',target/'summary.json')


def run(repo,output):
    require(sys.platform.startswith('linux'),'linux-only')
    require(not output.exists(),'fresh-output-required')
    os.umask(0o077);output.mkdir(mode=0o700)
    report={'schema':'altnet-paired-graph-lifetime-v1','diagnosticCompleted':False,'productAccepted':False,
        'base':BASE,'subject':SUBJECT,'pairsPerMode':PAIRS,'records':[],
        'limits':['Synthetic frames with original real PyAV graph/VP8; no camera/display/network.','No automatic rerun or product changes.','Delayed disappearance is not an immediate test PASS.']}
    try:
        head=git(repo,'rev-parse','HEAD').decode().strip()
        require(git(repo,'merge-base',SUBJECT,head).decode().strip()==SUBJECT,'qa-ancestry')
        paths=set(git(repo,'diff','--name-only',SUBJECT,head).decode().splitlines())
        require(paths==QA_PATHS,'qa-exact-scope')
        report['qaCommit']=head
        roots={};sources={}
        for label,commit in order(0):
            roots[label]=output/label;sources[label]=snapshot(repo,commit,roots[label])
        dump(output/'source-verification.json',sources)
        # No diagnostic flags, audio service or user profile is used.
        env={k:v for k,v in os.environ.items() if k in ('PATH','LANG')}
        env.update(HOME=str(output),TMPDIR=str(output),PYTHONDONTWRITEBYTECODE='1',
            ALTNET_AIR_TRACE='0',ALTNET_AIR_CAMERA_TRACE='0',LANG='C.UTF-8')
        deadline=time.monotonic()+SECONDS
        for mode in ('original','observed'):
            for pair in range(PAIRS):
                for label,commit in order(pair):
                    name=f'{mode}-{pair:02}-{label}';result_path=output/(name+'.json')
                    command=([sys.executable,'-IB',str(roots[label]/TEST),'--graph-probe'] if mode=='original'
                        else [sys.executable,'-IB',str(Path(__file__).resolve()),'--child',str(roots[label]),'--child-output',str(result_path)])
                    remaining=deadline-time.monotonic();require(remaining>0,'overall-timeout')
                    start=time.monotonic()
                    with (output/(name+'.stdout')).open('xb') as stdout,(output/(name+'.stderr')).open('xb') as stderr:
                        done=subprocess.run(command,cwd=roots[label],env=env,stdout=stdout,stderr=stderr,timeout=min(20,remaining))
                    require((output/(name+'.stdout')).stat().st_size<=1<<20 and (output/(name+'.stderr')).stat().st_size<=1<<20,'child-output-bound')
                    require(done.returncode==0,'native-child-error')
                    if mode=='original':
                        result=json.loads((output/(name+'.stdout')).read_bytes());dump(result_path,result)
                    else:result=json.loads(result_path.read_bytes())
                    if mode=='observed':require(result['supplementary']['withinHalfSecond'] is True,'observation-overshot-half-second')
                    verdict=original_verdict(result)
                    report['records'].append({'mode':mode,'pair':pair,'variant':label,'commit':commit,
                        'seconds':time.monotonic()-start,'result':result_path.name,'sha256':digest(result_path.read_bytes()),
                        'verdict':verdict,'initialThreads':result['initialThreads'],'finalThreads':result['finalThreads']})
        require(len(report['records'])==48,'coverage')
        report['immediateResults']={mode:{label:{'passed':sum(r['verdict']['passed'] for r in report['records'] if r['mode']==mode and r['variant']==label),
            'failed':sum(not r['verdict']['passed'] for r in report['records'] if r['mode']==mode and r['variant']==label)}
            for label in ('baseline','subject')} for mode in ('original','observed')}
        report['diagnosticCompleted']=True
    except Exception as exc:
        report['errorClass']=type(exc).__name__
        report['errorCode']=str(exc) if isinstance(exc,ValueError) else 'native-or-controller-error'
    finally:
        # Retain exact source snapshots locally; upload only bounded results/logs.
        stage(output,report)
    return 0 if report['diagnosticCompleted'] else 1


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute',action='store_true');parser.add_argument('--repository',type=Path)
    parser.add_argument('--output',type=Path);parser.add_argument('--child',type=Path);parser.add_argument('--child-output',type=Path)
    args=parser.parse_args(argv)
    if args.child:
        require(args.child_output is not None,'child-output');child(args.child,args.child_output);return 0
    if not args.execute:
        print(json.dumps({'prepared':True,'nativeExecuted':False,'base':BASE,'subject':SUBJECT,
            'pairsPerMode':PAIRS,'modes':['original','observed'],'children':48,'seconds':SECONDS,'productAccepted':False}));return 0
    require(args.repository is not None and args.output is not None,'required-paths')
    return run(args.repository.resolve(),args.output.resolve())


if __name__=='__main__':raise SystemExit(main())
