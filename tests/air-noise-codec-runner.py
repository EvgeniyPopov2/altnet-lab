"""Secretless bounded full56 baseline/x4/x16 Opus-level comparison, no installs."""
from pathlib import Path
import argparse
import collections
import hashlib
import json
import math
import os
import runpy
import shutil
import sys
import time

HERE=Path(__file__).resolve().parent
BASE_SHA='017f823c2d320c8db5557c28d2f69e3842eca7e430f0889093b2d11ab6637177'
GAINS=(1,4,16)


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def require(value,message):
    if not value:raise ValueError(message)
def dump(path,value):path.write_text(json.dumps(value,indent=2,allow_nan=False)+'\n',encoding='utf-8',newline='\n')


def complete(result,child,gain):
    rows=result.get('codecExperiment',{}).get('renders',[])
    quality=result.get('passed')
    return bool(type(quality) is bool and child.get('exitCode')==(0 if quality else 1)
        and child.get('terminationReason') is None and result.get('status')=='measured'
        and result.get('nativeRenderCount')==126 and result.get('casesExpected')==56
        and [r.get('case') for r in result.get('cases',[])]==list(range(56)) and len(rows)==126
        and quality==all(r.get('passed') is True for r in result.get('cases',[]))
        and result['codecExperiment'].get('requestedGain')==gain
        and result['codecExperiment'].get('filterChanged') is False
        and result['codecExperiment'].get('codecBudgetChanged') is False
        and result['codecExperiment'].get('offlineOracleNotRealtimeAgc') is True
        and all(r.get('requestedGain')==gain and type(r.get('actualGain')) in (int,float)
            and math.isfinite(r['actualGain']) and 1<=r['actualGain']<=gain
            and r.get('encodedRecords20ms')==1800 and 0<r.get('encodedPacketMaxBytes',0)<=64
            and 0<=r.get('encodedPeakLsb',32767)<32767 and r.get('gainTransitionsWithinCapture')==0 for r in rows)
        and all(type(r.get('decodedClippedSamplesBeforeInverse')) is int and r['decodedClippedSamplesBeforeInverse']>=0 for r in rows)
        and (gain!=1 or result['codecExperiment'].get('sameRunOriginalExactRecords20ms')==226800
            and all(r.get('sameRunOriginalPreExact') is True and r.get('sameRunOriginalPostExact') is True for r in rows)))


def compare(results,reference):
    baseline=results[1];left=baseline['codecExperiment']['renders'];comparisons=[]
    historical=reference['historicalRenders']
    require(len(historical)==len(left)==126,'Historical inventory differs')
    historical_rows=[{'render':i,'inputExact':a['inputSha256']==b['inputSha256'],
        'preOpusExact':a['preOpusSha256']==b['outputSha256']} for i,(a,b) in enumerate(zip(left,historical))]
    for gain in (4,16):
        candidate=results[gain];right=candidate['codecExperiment']['renders']
        same=(baseline['headroom']==candidate['headroom'] and baseline['criteriaSha256']==candidate['criteriaSha256']
            and len(right)==len(left) and all(all(a[k]==b[k] for k in ('mode','inputSha256','preOpusSha256')) for a,b in zip(left,right)))
        require(same,'Candidate changed input, filter PCM or criteria')
        changes=[{'case':a['case'],'baseline':a['classification'],'candidate':b['classification'],
            'baselineSourceFailures':a['sourceControlFailures'],'candidateSourceFailures':b['sourceControlFailures'],
            'baselineFilterFailures':a['filterFailures'],'candidateFilterFailures':b['filterFailures'],
            'newSourceControlFailures':sorted(set(b['sourceControlFailures'])-set(a['sourceControlFailures'])),
            'newFilterFailures':sorted(set(b['filterFailures'])-set(a['filterFailures']))}
            for a,b in zip(baseline['cases'],candidate['cases'])
            if a['classification']!=b['classification'] or a['sourceControlFailures']!=b['sourceControlFailures'] or a['filterFailures']!=b['filterFailures']]
        regressions=sorted({a['case'] for a,b in zip(baseline['cases'],candidate['cases']) if a['passed'] and not b['passed']}
            |{row['case'] for row in changes if row['newSourceControlFailures'] or row['newFilterFailures']})
        decoder_clipped=sum(r['decodedClippedSamplesBeforeInverse'] for r in right)
        comparisons.append({'requestedGain':gain,'sameInputAndPreOpus':same,'criteriaUnchanged':True,
            'counts':dict(collections.Counter(r['classification'] for r in candidate['cases'])),
            'regressionCases':regressions,'changes':changes,'full56Passed':candidate['passed'],
            'decodedClippedSamplesBeforeInverse':decoder_clipped,'normalizationValid':decoder_clipped==0,
            'candidateQualityPassed':candidate['passed'] and not regressions and decoder_clipped==0,
            'minimumActualGain':min(r['actualGain'] for r in right),'maximumActualGain':max(r['actualGain'] for r in right)})
    return {'baselineCounts':dict(collections.Counter(r['classification'] for r in baseline['cases'])),
        'baselineDecodedClippedSamplesBeforeInverse':sum(r['decodedClippedSamplesBeforeInverse'] for r in left),
        'comparisons':comparisons,'historicalBaselineParity':historical_rows,'historicalFailureResolved':False,
        'historicalCases':reference['historicalCases'],'accepted':False,'productChanged':False,
        'normalizationIsOfflineOracle':True,'sameRunBaselineExactRequired':True}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('repository','work','output'):parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--execute',action='store_true');args=parser.parse_args()
    require(sha(HERE/'air-noise-gate-runner.py')==BASE_SHA,'Frozen process/download/artifact guards changed')
    base=runpy.run_path(str(HERE/'air-noise-gate-runner.py'))
    manifest=json.loads((HERE/'fixtures/air-noise-dfn-upstream.json').read_text())
    reference=json.loads((HERE/'fixtures/air-noise-codec-reference.json').read_text())
    if not args.execute:
        print(json.dumps({'status':'prepared-not-executed','accepted':False,'gains':GAINS,'casesPerGain':56,'wallBudgetSeconds':1050}));return
    require(sys.platform.startswith('linux') and os.uname().machine=='x86_64','Ubuntu x86_64 required')
    require(not args.work.exists() and not args.output.exists(),'New owned directories required')
    os.umask(0o077);args.work.mkdir(mode=0o700,parents=True);args.output.mkdir(mode=0o700,parents=True)
    budget=min(1050.,float(os.environ.get('ALTNET_CODEC_STOP_UNIX',time.time()+1050))-time.time())
    require(math.isfinite(budget) and budget>0,'Preparation exhausted budget');deadline=time.monotonic()+budget
    report={'schema':'altnet-codec-level-build-and-run-v1','status':'preparing','accepted':False,'passed':False,
        'diagnosticValid':False,'productModified':False,'runnerSha256':sha(Path(__file__)),
        'referenceSha256':sha(HERE/'fixtures/air-noise-codec-reference.json'),'runs':{},
        'validityContract':'Matched same-run original interleaved baseline parity and identical input/preOpus across3; historical mismatch remains an unresolved separate fact, not erased.'}
    env={k:v for k,v in os.environ.items() if k in ('PATH','LANG')}
    env.update(HOME=str(args.work),TMPDIR=str(args.work),LANG='C.UTF-8',OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',ALTNET_AIR_TRACE='0')
    try:
        report['system']=base['system_inventory']();report['baselineFiles']=base['git_baseline'](args.repository,args.work,manifest)
        base['download'](manifest['keyboardsLicense'],args.work/'licenses/ms-snsd-LICENSE',deadline)
        corpus=json.loads((HERE/'fixtures/air-noise-manifest.json').read_text());keys=args.work/'keyboards';keys.mkdir()
        for row in corpus['recordedKeyboards']:base['download'](row,keys/row['name'],deadline)
        speech=Path('/usr/share/sounds/alsa');require(all(sha(speech/n)==d for n,d in corpus['speech'].items()),'Public speech SHA differs')
        shutil.copyfile('/usr/share/doc/alsa-utils/copyright',args.work/'licenses/alsa-utils-copyright')
        results={}
        for gain in GAINS:
            target=args.output/f'gain{gain}'
            command=[sys.executable,'-IB',str(HERE/'air-noise-codec.py'),'--execute','--gain',str(gain),
                '--native',str(args.work/'native'),'--probe',str(args.work/'external-air-av-probe.py'),
                '--speech-dir',str(speech),'--keyboards-dir',str(keys),'--output',str(target)]
            report['status']='measuring';dump(args.output/'run.json',report)
            child=base['child'](command,cwd=HERE,env=env,output=args.output,label=f'gain{gain}',timeout=450 if gain==1 else 300,deadline=deadline,memory_limit=True)
            report['runs'][str(gain)]=child;path=target/'result.json'
            require(path.is_file() and path.stat().st_size<8<<20,'Missing bounded native receipt')
            value=json.loads(path.read_text());child['resultSha256']=sha(path)
            require(complete(value,child,gain),'Native comparison incomplete or baseline parity failed')
            results[gain]=value
        report['comparison']=compare(results,reference)
        report.update(status='complete-experiment-not-product-accepted',diagnosticValid=True)
    except Exception as error:
        report.update(status='failed-or-inconclusive',diagnosticValid=False,failureClass=type(error).__name__,failureReason=str(error)[:200])
    finally:
        if (args.work/'licenses').is_dir():shutil.copytree(args.work/'licenses',args.output/'licenses',dirs_exist_ok=True)
        dump(args.output/'run.json',report);base['stage_artifacts'](args.output,report)
    print(json.dumps({'status':report['status'],'diagnosticValid':report['diagnosticValid'],'accepted':False}))
    if not report['diagnosticValid']:raise SystemExit(1)


if __name__=='__main__':main()
