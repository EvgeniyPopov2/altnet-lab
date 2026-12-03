"""Secretless Ubuntu observational QA. No Rust/model download, no VM or product change."""
from pathlib import Path
import argparse
import hashlib
import json
import math
import os
import runpy
import shutil
import stat
import sys
import time

HERE = Path(__file__).resolve().parent
BASE_SHA = '017f823c2d320c8db5557c28d2f69e3842eca7e430f0889093b2d11ab6637177'
LIB_SHA = '1456306983a5d9ea2846e9d817738420db7e20340216547375ffdd4f773966b5'
FLAGS = ('-std=c99', '-O2', '-fPIC', '-shared', '-Wl,-z,relro,-z,now', '-Wl,--no-undefined')


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def require(value, message):
    if not value:raise ValueError(message)


def dump(path, value):
    path.write_text(json.dumps(value,indent=2,allow_nan=False)+'\n',encoding='utf-8',newline='\n')


def complete(report, child):
    return bool(child.get('exitCode') == 0 and child.get('terminationReason') is None
        and report.get('status') == 'measured' and report.get('diagnosticValid') is True
        and report.get('accepted') is False and report.get('mixingPolicyChanged') is False
        and report.get('sameRunObservationComplete') is True and report.get('historicalBaselineParity') is True
        and report.get('stageAttributionValid') is True
        and report.get('full56AcceptanceExecuted') is False
        and [row.get('case') for row in report.get('cases', [])] == [0,1,22,23,26,27,54,55]
        and all(row.get('baselineParity') is True for row in report.get('cases', []))
        and report.get('nativeProof', {}).get('parityRecords20ms') == 28800
        and len(report.get('nativeProof', {}).get('renders', [])) == 32
        and all(row.get('repeatDifferences', {}).get(stage, {}).get('byteEqual') is True
            for row in report.get('nativeProof', {}).get('renders', []) for stage in ('preOpus','postOpus'))
        and len(report.get('pcmEvidence', [])) == 80
        and len(report.get('vadTrace', [])) == 16
        and all(len(row.get('frames', [])) == 3600 for row in report.get('vadTrace', [])))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('repository','work','output'):parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--execute',action='store_true')
    args=parser.parse_args()
    require(sha(HERE/'air-noise-gate-runner.py')==BASE_SHA,'Frozen process/download guards changed')
    base=runpy.run_path(str(HERE/'air-noise-gate-runner.py'))
    manifest=json.loads((HERE/'fixtures/air-noise-dfn-upstream.json').read_text())
    reference=json.loads((HERE/'fixtures/air-noise-stage-reference.json').read_text())
    if not args.execute:
        print(json.dumps({'status':'prepared-not-executed','accepted':False,'cases':8,
            'primaryRenders':32,'repeatRenders':32,'totalNativePasses':64,'wallBudgetSeconds':600}))
        return
    require(sys.platform.startswith('linux') and os.uname().machine=='x86_64','Ubuntu x86_64 required')
    require(not args.work.exists() and not args.output.exists(),'New owned directories required')
    os.umask(0o077);args.work.mkdir(mode=0o700,parents=True);args.output.mkdir(mode=0o700,parents=True)
    budget=min(600.,float(os.environ.get('ALTNET_STAGE_STOP_UNIX',time.time()+600))-time.time())
    require(math.isfinite(budget) and budget>0,'Preparation exhausted budget')
    deadline=time.monotonic()+budget
    report={'schema':'altnet-rnnoise-stage-build-and-run-v1','status':'preparing',
        'accepted':False,'passed':False,'diagnosticValid':False,'productModified':False,
        'full56AcceptanceExecuted':False,'sourceReferenceCommit':manifest['baselineCommit'],
        'runnerSha256':sha(Path(__file__)),'referenceSha256':sha(HERE/'fixtures/air-noise-stage-reference.json')}
    env={key:value for key,value in os.environ.items() if key in ('PATH','LANG')}
    env.update(HOME=str(args.work),TMPDIR=str(args.work),LANG='C.UTF-8',OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',ALTNET_AIR_TRACE='0')
    try:
        report['system']=base['system_inventory']()
        report['baselineFiles']=base['git_baseline'](args.repository,args.work,manifest)
        base['download'](manifest['keyboardsLicense'],args.work/'licenses/ms-snsd-LICENSE',deadline)
        corpus=json.loads((HERE/'fixtures/air-noise-manifest.json').read_text())
        keys=args.work/'keyboards';keys.mkdir()
        for row in corpus['recordedKeyboards']:base['download'](row,keys/row['name'],deadline)
        speech=Path('/usr/share/sounds/alsa')
        require(all(sha(speech/name)==digest for name,digest in corpus['speech'].items()),'Public speech SHA differs')
        shutil.copyfile('/usr/share/doc/alsa-utils/copyright',args.work/'licenses/alsa-utils-copyright')
        library=args.work/'native/rnnoise/librnnoise.so'
        require(sha(library)==LIB_SHA,'Actual reference RNNoise differs')
        source=HERE/'fixtures/air-noise-vad.c';header=HERE/'fixtures/air-noise-vad-rnnoise.h'
        require(sha(source)==reference['observerSourceSha256'] and sha(header)==reference['headerSha256'],'Observer source differs')
        compiler=Path('/usr/bin/gcc').resolve(strict=True);info=compiler.stat()
        require(stat.S_ISREG(info.st_mode) and info.st_uid==0 and not info.st_mode&0o022,'Unsafe system compiler')
        output=args.work/'air-noise-stage.so'
        cmd=[str(compiler),*FLAGS,str(source),'-o',str(output),str(library),'-lm']
        report['compile']={'sourceSha256':sha(source),'headerSha256':sha(header),'compilerSha256':sha(compiler),
            'flags':FLAGS,'linkedLibrarySha256':sha(library),'absolutePinnedLibraryLink':True,
            'result':base['child'](cmd,cwd=HERE,env=env,output=args.output,label='compile',timeout=45,deadline=deadline)}
        require(report['compile']['result']['exitCode']==0,'Observer compile failed')
        item=output.lstat()
        require(stat.S_ISREG(item.st_mode) and item.st_uid==os.getuid() and item.st_nlink==1 and item.st_size<2<<20,'Invalid observer library')
        report['compile']['observerLibrarySha256']=sha(output)
        target=args.output/'observed'
        command=[sys.executable,'-IB',str(HERE/'air-noise-stage.py'),'--execute',
            '--native',str(args.work/'native'),'--probe',str(args.work/'external-air-av-probe.py'),
            '--speech-dir',str(speech),'--keyboards-dir',str(keys),'--library',str(output),
            '--library-sha256',sha(output),'--output',str(target)]
        report['status']='measuring';dump(args.output/'run.json',report)
        child=report['run']=base['child'](command,cwd=HERE,env=env,output=args.output,label='native',timeout=400,deadline=deadline,memory_limit=True)
        result=target/'result.json'
        require(result.is_file() and result.stat().st_size<16<<20,'Missing bounded native receipt')
        result_report=json.loads(result.read_text());report['resultSha256']=sha(result)
        report['sameRunObservationComplete']=result_report.get('sameRunObservationComplete') is True
        report['historicalBaselineParity']=result_report.get('historicalBaselineParity') is True
        valid=complete(result_report,child)
        report.update(status='complete-observation-not-accepted' if valid else 'inconclusive',diagnosticValid=valid)
    except Exception as error:
        report.update(status='failed-or-inconclusive',diagnosticValid=False,failureClass=type(error).__name__,failureReason=str(error)[:200])
    finally:
        if (args.work/'licenses').is_dir():shutil.copytree(args.work/'licenses',args.output/'licenses',dirs_exist_ok=True)
        dump(args.output/'run.json',report)
        base['stage_artifacts'](args.output,report)
    print(json.dumps({'status':report['status'],'diagnosticValid':report['diagnosticValid'],'accepted':False}))
    if not report['diagnosticValid']:raise SystemExit(1)


if __name__=='__main__':main()
