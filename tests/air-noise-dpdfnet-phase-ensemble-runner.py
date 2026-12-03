"""Bounded public-input DPDFNet pilot; no VM, microphone, services or application changes."""
from pathlib import Path
import argparse
import hashlib
import json
import math
import os
import re
import runpy
import shutil
import subprocess
import sys
import time
import urllib.request
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
CASES = list(range(56))
VARIANT_GAINS = {'rnnoise':1.,'dpdfnet-2':2.,'dpdfnet-phase2':2.}
PHASE_OFFSETS = {'rnnoise':(0,),'dpdfnet-2':(0,),'dpdfnet-phase2':(0,240)}
PILOT_CASES = [0,1,22,23,26,27,54,55]
VARIANTS = tuple(VARIANT_GAINS)
MAX_SECONDS = 1050
ARTIFACT_LIMIT = 128 << 20
PARENT_SHA = 'e86f18246bca4d0b90e6056e0e3ef64b9c7f5803b3886b5869c8f2d86e8119f6'


def require(value,message):
    if not value: raise ValueError(message)


def sha(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def dump(path,value): path.write_text(json.dumps(value,indent=2,allow_nan=False)+'\n',encoding='utf-8',newline='\n')


def shard_cases(index):
    require(type(index) is int and index==0,'Single fixed pilot only')
    return list(PILOT_CASES)


def approved(url):
    p=urlparse(url);host=p.hostname or ''
    return p.scheme=='https' and (host in ('raw.githubusercontent.com','huggingface.co','files.pythonhosted.org','us.aws.cdn.hf.co')
        or host.endswith('.huggingface.co') or host.endswith('.xethub.hf.co'))


def download(row,path,deadline):
    require(approved(row['url']) and type(row['bytes']) is int and 0<row['bytes']<32<<20,'Bad download input')
    require(not path.exists(),'Refuse overwrite')
    digest=hashlib.sha256();count=0
    with urllib.request.urlopen(row['url'],timeout=30) as reply,path.open('xb') as out:
        require(approved(reply.url),'Unexpected redirect host')
        while True:
            require(time.monotonic()<deadline,'Download deadline')
            b=reply.read(1<<20)
            if not b:break
            count+=len(b);require(count<=row['bytes'],'Download quota');digest.update(b);out.write(b)
    require(count==row['bytes'] and digest.hexdigest()==row['sha256'],'Pinned bytes differ')


def complete(result,child,variant):
    shard=result.get('shardIndex')
    if type(shard) is not int or shard!=0:return False
    cases=shard_cases(shard)
    proof=result.get('nativeProof',{});rows=proof.get('renders',[])
    expected=[(c,b) for c in cases for b in ('clean-opus','noisy-off','clean-filter','filtered')]
    parity=32 if variant=='rnnoise' else 16
    valid=(child.get('exitCode')==0 and child.get('terminationReason') is None
        and result.get('status')=='measured' and result.get('diagnosticValid') is True
        and result.get('accepted') is False and result.get('variant')==variant
        and result.get('networkIsolated') is True and result.get('criterionChange') is False
        and result.get('numpyVersion')=='1.26.4'
        and result.get('full56AcceptanceExecuted') is False
        and result.get('caseIds')==cases
        and isinstance(result.get('qaSourceCommit'),str) and re.fullmatch(r'[0-9a-f]{40}',result['qaSourceCommit']) is not None
        and [x.get('case') for x in result.get('cases',[])]==cases
        and [(x.get('case'),x.get('branch')) for x in rows]==expected
        and all(x.get('samples')==1735680 and x.get('sourceSamples')==1728000
            and x.get('fixedTrailerSamples')==7680 for x in rows)
        and proof.get('originalParityRenders')==parity
        and proof.get('originalParityRecordsPreAndPost')==parity*1808*2)
    valid=valid and result.get('fixedMakeupGain')==VARIANT_GAINS[variant]
    valid=valid and result.get('makeupUsesFutureSamples') is False
    valid=valid and result.get('makeupDryBlend') is False and result.get('makeupAutomaticGain') is False
    valid=valid and all(levels_complete(row,variant) for row in rows)
    valid=valid and result.get('codecGainPositionControl')=={'realNativeOpus':True,'exactPreAndPost':True,
        'sourceSeconds':1,'recordsPerPass':58,'nativePasses':2,'gain':VARIANT_GAINS[variant],
        'modelInference':False}
    valid=valid and phase_complete(result,variant)
    level_valid=all(levels_safe(row) for row in rows)
    valid=valid and result.get('makeupLevelValid') is level_valid
    valid=valid and result.get('allEightQualityPassed') is (level_valid and all(c.get('passed') is True for c in result.get('cases',[])))
    if variant!='rnnoise':
        model=result.get('modelProof',{})
        valid=valid and proof.get('hops')==57856 and proof.get('startupZeroSamples')==7680
        valid=valid and model.get('modelSha256')=='7f0575a5cec0ba4ffd8f8bd657e06d007e4ccdd955d76faab922b9d3291dc14b'
        valid=valid and model.get('externalData') is False and model.get('customOperators') is False
        valid=valid and model.get('intraThreads')==model.get('interThreads')==1
        valid=valid and model.get('runtime')=='1.20.1' and model.get('provider')=='CPUExecutionProvider'
    return bool(valid)


def phase_complete(result,variant):
    offsets=PHASE_OFFSETS[variant];count=len(offsets);proof=result.get('nativeProof',{})
    expected=16 if variant=='dpdfnet-2' else 0
    valid=(result.get('phaseOffsets')==list(offsets) and result.get('phaseBranches')==count
        and result.get('extraDelaySamples')==max(offsets)
        and result.get('phaseUsesFutureSamples') is False and result.get('phaseDryBlend') is False
        and result.get('phaseAutomaticGain') is False
        and proof.get('originalDpdf2ParityRenders')==expected
        and proof.get('originalDpdf2RawModelParityRenders')==expected
        and proof.get('originalDpdf2ParityRecordsPreAndPost')==expected*1808*2)
    valid=valid and result.get('phaseAlignmentControl')=={
        'offsets':list(offsets),'sourceSamples':9600,'fixedExtraDelaySamples':max(offsets),
        'sampleExactAlignment':True,'resetExact':True,'nativeModelInference':False,
        'futureInput':False,'dryBlend':False}
    for row in proof.get('renders',[]):
        numeric=row.get('numericLevels',{});value=numeric.get('phaseEnsemble')
        if variant=='rnnoise' or row.get('branch') not in ('clean-filter','filtered'):
            valid=valid and value is None
            continue
        if not isinstance(value,dict):return False
        valid=valid and numeric.get('rawModelOutputSha256Domain')=='after-phase-alignment-average-before-fixed-makeup'
        valid=valid and numeric.get('rawFloatPeakDomain')=='after-phase-alignment-average-before-fixed-makeup'
        valid=valid and value.get('phaseOffsets')==list(offsets) and value.get('branches')==count
        valid=valid and value.get('extraDelaySamples')==max(offsets) and value.get('fifoSamples')==count*max(offsets)
        valid=valid and value.get('weights')==[1./count]*count
        valid=valid and value.get('inputSamples')==1735680 and value.get('outputSamples')==1735200
        valid=valid and value.get('branchHops')==[3616]*count and value.get('branchOutputSamples')==[1735200]*count
        valid=valid and value.get('allFloatsFinite') is True
        valid=valid and all(value.get(k) is False for k in ('dryBlend','automaticGain','futureInput'))
        for key in ('inputFloatPeak','outputFloatPeak'):
            v=value.get(key);valid=valid and type(v) in (int,float) and math.isfinite(v) and v>=0
        digests=value.get('branchOutputSha256',[])
        valid=valid and len(digests)==count and all(isinstance(d,str) and re.fullmatch(r'[0-9a-f]{64}',d) for d in digests)
        valid=valid and value.get('alignedMeanSha256')==numeric.get('rawModelOutputSha256')
    return bool(valid)


def speech_parts_summary(results):
    rows=[]
    for variant,result in results.items():
        for case in result.get('cases',[]):
            if case.get('case') not in (22,23,26,27,54,55):continue
            row={'variant':variant,'case':case['case'],'classification':case['classification'],
                'sourceControlFailures':case['sourceControlFailures'],'filterFailures':case['filterFailures'],
                'accepted':False,'branches':{}}
            for name in ('cleanFilter','filteredPreOpus','filtered'):
                m=case.get(name,{});parts=m.get('scheduledParts',[])
                scores=[p['score'] for r in parts for p in r.get('parts',[])]
                row['branches'][name]={'threePartMatches':m.get('train',{}).get('threePartMatches'),
                    'completeInterior':m.get('train',{}).get('completeInterior'),
                    'minimumScheduledPartScore':min(scores) if len(scores)==27 else None,
                    'minimumMiddleWordPartScore':min([r['parts'][1]['score'] for r in parts if r['word']==1],default=None),
                    'allScheduledPartsAtLeast055':len(scores)==27 and min(scores)>=.55,
                    'minimumProjectionDb':min([r['projectionDb'] for r in m.get('fixedGains',[]) if r.get('projectionDb') is not None],default=None)}
            row['minimumNoiseReductionDb']=min([r['gainCompensatedReductionDb'] for r in case.get('noise',[]) if r.get('gainCompensatedReductionDb') is not None],default=None)
            rows.append(row)
    return rows


def levels_safe(row):
    value=row.get('numericLevels',{})
    return (value.get('preConversionSaturationSamples')==0
        and value.get('preOpus',{}).get('clippedSamples')==0
        and value.get('postOpus',{}).get('clippedSamples')==0)


def levels_complete(row,variant):
    value=row.get('numericLevels',{});filtered=row.get('branch') in ('clean-filter','filtered')
    native=variant!='rnnoise' and filtered
    valid=value.get('nativeFloatAvailable') is native
    valid=valid and value.get('appliedMakeupGain')==(VARIANT_GAINS[variant] if native else 1.)
    n=value.get('preConversionSaturationSamples')
    valid=valid and type(n) is int and 0<=n<=1735680
    for key in ('preOpus','postOpus'):
        pcm=value.get(key,{})
        valid=valid and pcm.get('domain')=='quantized-pcm16' and pcm.get('samples')==1735680 and pcm.get('source36sSamples')==1728000
        for field in ('peakPcm16','source36sPeakPcm16'):
            v=pcm.get(field);valid=valid and type(v) in (float,int) and math.isfinite(v) and 0<=v<=32768
        for field in ('clippedSamples','source36sClippedSamples'):
            v=pcm.get(field);valid=valid and type(v) is int and 0<=v<=1735680
    if native:
        valid=valid and value.get('domain')=='native-model-float32-before-pcm16' and value.get('rawOutputSamples')==1735200
        valid=valid and value.get('makeupGain')==VARIANT_GAINS[variant]
        digest=value.get('rawModelOutputSha256','')
        valid=valid and type(digest) is str and len(digest)==64 and set(digest)<=set('0123456789abcdef')
        for field in ('rawFloatPeak','afterGainFloatPeak','source36sRawFloatPeak','source36sAfterGainFloatPeak'):
            v=value.get(field);valid=valid and type(v) in (float,int) and math.isfinite(v) and v>=0
    return bool(valid)


def compare(results,runs):
    valid=set(results)==set(runs)==set(VARIANTS)
    valid=valid and all(complete(results[v],runs[v],v) for v in VARIANTS)
    if valid:
        a=results['rnnoise']
        for variant in VARIANTS[1:]:
            b=results[variant]
            valid=valid and all(a.get(k)==b.get(k) for k in ('headroom','fixtures','criteriaSha256','headroomPlannerSha256',
                'shardIndex','caseIds','qaSourceCommit','referenceSha256','driverSha256'))
            valid=valid and all(x['source']==y['source'] and x['cleanOpus']==y['cleanOpus'] for x,y in zip(a['cases'],b['cases']))
            for x,y in zip(a['nativeProof']['renders'],b['nativeProof']['renders']):
                valid=valid and all(x[k]==y[k] for k in ('case','branch','inputSha256'))
                if x['branch'] in ('clean-opus','noisy-off'):
                    valid=valid and all(x[k]==y[k] for k in ('preOpusSha256','outputSha256'))
                # Different causal phases intentionally need not share raw model output hashes.
    differences=[]
    if valid:
        for variant in VARIANTS[1:]:
            for old,base,new in zip(results['rnnoise']['cases'],results['dpdfnet-2']['cases'],results[variant]['cases']):
                differences.append({'variant':variant,'case':new['case'],'beforeRnnoise':old['classification'],
                    'beforeDpdfnet2':base['classification'],'after':new['classification'],
                    'newFilterFailuresVsRnnoise':sorted(set(new['filterFailures'])-set(old['filterFailures'])),
                    'newFilterFailuresVsDpdfnet2':sorted(set(new['filterFailures'])-set(base['filterFailures'])),
                    'removedFilterFailuresVsDpdfnet2':sorted(set(base['filterFailures'])-set(new['filterFailures']))})
    return {'diagnosticValid':bool(valid),'accepted':False,'full56AcceptanceExecuted':False,
        'sameInputsAndCleanControls':bool(valid),'rawModelEqualityAcrossPhasesRequired':False,
        'singletonOriginalDpdf2Parity':bool(valid), 'causalSampleAlignmentControls':bool(valid),
        'phaseOffsets':{k:list(v) for k,v in PHASE_OFFSETS.items()},'fixedDpdfMakeupGain':2.,
        'speechParts':speech_parts_summary(results) if valid else [],
        'allEightQualityPassed':{v:valid and results[v].get('allEightQualityPassed') is True for v in VARIANTS},
        'differences':differences}


def stage(output,report):
    files=[p for p in output.rglob('*') if p.is_file()]
    total=sum(p.stat().st_size for p in files)
    valid=total<ARTIFACT_LIMIT-65536 and len(files)+(0 if output/'run.json' in files else 1)<=128 and not any(p.is_symlink() for p in files)
    report.update(artifactBytes=total,artifactWithinBudget=valid)
    if len(json.dumps(report,indent=2,allow_nan=False).encode('utf-8'))+1>65536:
        valid=False
        report.clear();report.update(schema='altnet-dpdfnet-phase-ensemble-run-v1',accepted=False,
            artifactBytes=total,artifactWithinBudget=False,diagnosticValid=False)
    if not valid:report.update(status='failed-or-inconclusive',diagnosticValid=False,failureClass='ArtifactQuotaExceeded')
    dump(output/'run.json',report)
    if output/'run.json' not in files:files.append(output/'run.json')
    target=output/'artifact';target.mkdir(mode=0o700)
    for source in files if valid else [output/'run.json']:
        destination=target/source.relative_to(output);destination.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(source,destination)
    return valid


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('work','output','repository'):parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--shard',type=int,choices=(0,),default=0)
    parser.add_argument('--source-commit',required=True)
    parser.add_argument('--execute',action='store_true');args=parser.parse_args()
    require(re.fullmatch(r'[0-9a-f]{40}',args.source_commit) is not None,'Expected exact QA source commit')
    manifest=json.loads((HERE/'fixtures/air-noise-dpdfnet-upstream.json').read_bytes())
    if not args.execute:
        print(json.dumps({'status':'prepared-not-executed','shardIndex':args.shard,'cases':shard_cases(args.shard),'variants':VARIANTS,
            'full36sCodecPasses':176,'full36sModelPasses':64,'additionalOneSecondCodecPasses':6,'wallBudgetSeconds':MAX_SECONDS,'accepted':False,'networkDuringDsp':False,
            'expectedWavFiles':76,'artifactBytesLimit':ARTIFACT_LIMIT,'artifactFileLimit':128}));return
    require(sys.platform.startswith('linux') and sys.version_info[:2]==(3,10),'Ubuntu22 Python3.10 required')
    require(not args.work.exists() and not args.output.exists(),'Owned fresh directories required')
    checkout=subprocess.run(['git','-C',str(args.repository),'rev-parse','HEAD'],check=True,capture_output=True,text=True,timeout=15)
    require(checkout.stdout.strip()==args.source_commit,'Actual checkout commit differs')
    require(sha(HERE/'air-noise-attenuation-runner.py')==PARENT_SHA,'Audited lifecycle helper changed')
    parent=runpy.run_path(str(HERE/'air-noise-attenuation-runner.py'))
    child=parent['child'];os.umask(0o077)
    args.work.mkdir(parents=True,mode=0o700);args.output.mkdir(parents=True,mode=0o700)
    budget=min(MAX_SECONDS,float(os.environ.get('ALTNET_DPDF_STOP_UNIX',time.time()+MAX_SECONDS))-time.time())
    require(math.isfinite(budget) and budget>0,'Preparation budget exhausted');deadline=time.monotonic()+budget
    report={'schema':'altnet-dpdfnet-phase-ensemble-run-v1','status':'preparing','accepted':False,'diagnosticValid':False,
        'manifestSha256':sha(HERE/'fixtures/air-noise-dpdfnet-upstream.json'),'runs':{},'privateVmInputs':False,
        'shardIndex':args.shard,'caseIds':shard_cases(args.shard),'qaSourceCommit':args.source_commit,
        'referenceSha256':sha(HERE/'fixtures/air-noise-dpdfnet-full56-reference.json'),
        'helperSha256':{name:sha(HERE/name) for name in ('air-noise-dpdfnet-phase-ensemble.py','air-noise-dpdfnet-phase-ensemble-runner.py',
            'air-noise-dpdfnet.py','air-noise-dpdfnet-runner.py',
            'air-noise-dpdfnet-stream.py','air-noise-reference.py','air-noise-headroom.py','air-noise-offline.py')}}
    env={k:v for k,v in os.environ.items() if k in ('PATH','LANG')}
    env.update(HOME=str(args.work),TMPDIR=str(args.work),OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',
        MKL_NUM_THREADS='1',NUMEXPR_NUM_THREADS='1',ALTNET_AIR_TRACE='0',LANG='C.UTF-8')
    try:
        report['preparationSystem']=parent['system_inventory']()
        report['dspRuntimePins']={'numpy':'1.26.4','onnxruntime':'1.20.1',
            'verification':'Offline preflight and each native report; preparationSystem uses system Python.'}
        report['baselineFiles']=parent['git_baseline'](args.repository,args.work,manifest)
        model=args.work/'dpdfnet2_48khz_hr.onnx';download(manifest['model'],model,deadline)
        wheels=args.work/'wheels';wheels.mkdir()
        require(sum(x['bytes'] for x in manifest['wheels'])<48<<20,'Runtime download bound')
        for row in manifest['wheels']:download(row,wheels/row['name'],deadline)
        venv=args.work/'venv'
        subprocess.run([sys.executable,'-m','venv','--system-site-packages',str(venv)],env=env,check=True,timeout=30)
        python=venv/'bin/python'
        install=child([str(python),'-m','pip','install','--no-index','--no-deps','--disable-pip-version-check',
            *[str(wheels/row['name']) for row in manifest['wheels']]],cwd=HERE,env=env,output=args.output,
            label='runtime-install',timeout=90,deadline=deadline)
        report['runtimeInstall']=install;require(install['exitCode']==0,'Pinned runtime install failed')
        licenses=args.work/'licenses';licenses.mkdir(exist_ok=True)
        download(manifest['keyboardsLicense'],licenses/'ms-snsd-LICENSE',deadline)
        shutil.copyfile(HERE/'fixtures/air-noise-dpdfnet/LICENSE',licenses/'dpdfnet-LICENSE')
        shutil.copyfile(HERE/'fixtures/air-noise-dpdfnet/model-card.md',licenses/'dpdfnet-model-card.md')
        shutil.copyfile('/usr/share/doc/alsa-utils/copyright',licenses/'alsa-utils-copyright')
        fixture=json.loads((HERE/'fixtures/air-noise-manifest.json').read_bytes())
        keys=args.work/'keyboards';keys.mkdir()
        for row in fixture['recordedKeyboards']:parent['download'](row,keys/row['name'],deadline)
        speech=Path('/usr/share/sounds/alsa')
        require(all(sha(speech/n)==v for n,v in fixture['speech'].items()),'Speech fixture changed')
        host_net=os.readlink('/proc/self/ns/net')
        isolate=['unshare','--user','--map-root-user','--net','--']
        preflight=child([*isolate,str(python),'-IB','-c',
            'import os,onnxruntime,numpy; assert os.readlink("/proc/self/ns/net") != '+repr(host_net)+
            '; assert onnxruntime.__version__=="1.20.1"; assert numpy.__version__=="1.26.4"; print("offline-runtime-ok")'],
            cwd=HERE,env=env,output=args.output,label='offline-preflight',timeout=15,deadline=deadline,memory_limit=True)
        report['offlinePreflight']=preflight;require(preflight['exitCode']==0,'Offline runtime preflight failed')
        results={}
        for variant in VARIANTS:
            cmd=[*isolate,str(python),'-IB',str(HERE/'air-noise-dpdfnet-phase-ensemble.py'),'--execute','--variant',variant,
                '--native',str(args.work/'native'),'--probe',str(args.work/'external-air-av-probe.py'),
                '--speech-dir',str(speech),'--keyboards-dir',str(keys),'--output',str(args.output/variant),
                '--host-network-namespace',host_net]
            cmd+=['--shard',str(args.shard),'--source-commit',args.source_commit]
            if variant!='rnnoise':cmd+=['--model',str(model)]
            report['status']='measuring-'+variant;dump(args.output/'run.json',report)
            run=report['runs'][variant]=child(cmd,cwd=HERE,env=env,output=args.output,label=variant,
                timeout=420,deadline=deadline,memory_limit=True)
            path=args.output/variant/'result.json'
            require(path.is_file() and path.stat().st_size<16<<20,'Bounded native result missing')
            results[variant]=json.loads(path.read_bytes());run['resultSha256']=sha(path)
            require(complete(results[variant],run,variant),'Incomplete native evidence')
        comparison=compare(results,report['runs']);dump(args.output/'comparison.json',comparison)
        report.update(status='complete-diagnostic-not-accepted' if comparison['diagnosticValid'] else 'inconclusive',
            diagnosticValid=comparison['diagnosticValid'])
    except Exception as error:
        report.update(status='failed-or-inconclusive',diagnosticValid=False,failureClass=type(error).__name__,failureReason=str(error)[:200])
    finally:
        if (args.work/'licenses').is_dir():shutil.copytree(args.work/'licenses',args.output/'licenses',dirs_exist_ok=True)
        dump(args.output/'run.json',report);stage(args.output,report)
    print(json.dumps({k:report[k] for k in ('status','diagnosticValid','accepted')}))
    if not report['diagnosticValid']:raise SystemExit(1)


if __name__=='__main__':main()
