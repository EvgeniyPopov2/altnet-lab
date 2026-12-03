"""Pure full56 join: exact seven shards, original criteria, never product acceptance."""
import argparse
import ast
import hashlib
import json
import math
import numbers
import os
from pathlib import Path
import re
import runpy
import stat
import subprocess
import wave

HERE=Path(__file__).resolve().parent
VARIANTS=('rnnoise','dpdfnet-2','dpdfnet-ceiling')
BRANCHES=('clean-opus','noisy-off','clean-filter','filtered')
HELPERS=('air-noise-wet-ceiling.py','air-noise-wet-ceiling-runner.py','air-noise-wet-ceiling-core.py','air-noise-dpdfnet-stream.py',
         'air-noise-reference.py','air-noise-headroom.py','air-noise-offline.py')


class Rejected(ValueError):
    def __init__(self,code):self.code=code;super().__init__(code)


def require(value,code):
    if not value:raise Rejected(code)


def sha(raw):return hashlib.sha256(raw).hexdigest()
def digest(value):return type(value) is str and re.fullmatch('[a-f0-9]{64}',value) is not None


def read_json(path):
    info=path.lstat()
    require(stat.S_ISREG(info.st_mode) and not path.is_symlink() and info.st_nlink==1
        and 0<info.st_size<=16<<20,'json-file-boundary')
    raw=path.read_bytes()
    after=path.stat()
    require((info.st_size,info.st_mtime_ns,info.st_ino)==(after.st_size,after.st_mtime_ns,after.st_ino)
        and len(raw)==info.st_size,'json-changed')
    def unique(pairs):
        result={}
        for key,value in pairs:require(key not in result,'duplicate-json-key');result[key]=value
        return result
    try:value=json.loads(raw,object_pairs_hook=unique,parse_constant=lambda _:(_ for _ in ()).throw(Rejected('nonfinite-json')))
    except (UnicodeError,json.JSONDecodeError):raise Rejected('invalid-json')
    return value,sha(raw)


def context(here=HERE):
    reference,reference_sha=read_json(here/'fixtures/air-noise-dpdfnet-full56-reference.json')
    manifest,manifest_sha=read_json(here/'fixtures/air-noise-dpdfnet-upstream.json')
    fixture,_=read_json(here/'fixtures/air-noise-manifest.json')
    require([r['case'] for r in reference['cases']]==list(range(56)),'reference-id-set')
    runner=runpy.run_path(str(here/'air-noise-wet-ceiling-runner.py'))
    tree=ast.parse((here/'air-noise-reference.py').read_text(encoding='utf-8'))
    methods=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in ('finite','speech_failures','accept')]
    require({n.name for n in methods}=={'finite','speech_failures','accept'},'criteria-functions')
    core={'math':math,'numbers':numbers,'EXPECTED':9}
    exec(compile(ast.Module(body=methods,type_ignores=[]),'<frozen-criteria>','exec'),core)
    return {'reference':reference,'referenceSha256':reference_sha,'manifest':manifest,
        'manifestSha256':manifest_sha,'fixtures':{'speech':fixture['speech'],'keyboards':fixture['recordedKeyboards']},
        'helperSha256':{name:sha((here/name).read_bytes()) for name in HELPERS},
        'runner':runner,'accept':core['accept']}


def pcm_expected(case_ids,variant):
    return {(case,branch) for case in case_ids for branch in
        (('clean-filter-pre','clean-filter','filtered-pre','filtered') if variant=='rnnoise' or case%2==0 else ())}


def validate_pcm_rows(result,case_ids,variant):
    expected=pcm_expected(case_ids,variant)
    if variant=='rnnoise':expected|={(c,b) for c in case_ids if c%2==0 for b in ('clean-source','clean-opus','noisy-off')}
    rows=result.get('pcmEvidence',[])
    require(type(rows) is list and len(rows)==len(expected),'pcm-count')
    seen=set()
    for row in rows:
        identity=(row.get('case'),row.get('branch'))
        require(identity in expected and identity not in seen,'pcm-identity');seen.add(identity)
        require(set(row)=={'case','branch','name','bytes','sha256','startSeconds','seconds','playbackGain'}
            and row['name']==f'case-{identity[0]:03d}-{identity[1]}-first12s.wav'
            and row['bytes']==1152044 and digest(row['sha256']) and row['startSeconds']==0
            and row['seconds']==12 and row['playbackGain']==1.0,'pcm-metadata')


def canonical_headroom(value,reference):
    require(value.get('version')=='whole-corpus-headroom-v1' and value.get('valid') is True
        and value.get('preflightBeforeNativeDSP') is True and value.get('ceilingPCM16')==30000.
        and value.get('commonScale')==reference['commonScale']
        and value.get('sameScaleForSpeechAndNoise') is True and value.get('floatSnrPreserved') is True,'headroom')
    expected={tuple(r[k] for k in ('speaker','keyboard','offsetSamples','voiceScale')) for r in reference['cases']}
    seen=set();rows=[]
    for row in value.get('conditions',[]):
        identity=tuple(row.get(k) for k in ('speaker','keyboard','offsetSamples','voiceScale'))
        require(identity in expected and identity not in seen,'headroom-condition');seen.add(identity)
        before,after=row.get('floatSnrBeforeDb'),row.get('floatSnrAfterDb')
        require(all(type(v) in (int,float) and math.isfinite(v) for v in (before,after))
            and abs(after-before)<1e-9 and row.get('clippedSamples')==row.get('cleanClippedSamples')==0
            and type(row.get('peakAfterCommonScale')) in (int,float)
            and 0<row['peakAfterCommonScale']<=30000.+1e-6
            and type(row.get('quantizationMaxAbsLSB')) in (int,float)
            and 0<=row['quantizationMaxAbsLSB']<1,'headroom-condition-proof')
        # Dot-product reductions can differ in their last bits across runners.
        # Source identities, scale, peaks and actual input PCM hashes stay exact.
        rows.append({k:v for k,v in row.items() if k not in ('floatSnrBeforeDb','floatSnrAfterDb')})
    require(seen==expected,'headroom-condition-set')
    return {**value,'conditions':rows}


def rms_summary(rows):
    answer={}
    for branch in ('cleanFilter','filtered'):
        all_values=[];normal=[];missing=0
        for row in rows:
            gains=row.get(branch,{}).get('fixedGains',[])
            values=[g.get('diagnosticRmsGainDb') for g in gains]
            valid=[v for v in values if type(v) in (int,float) and math.isfinite(v)]
            all_values.extend(valid);missing+=max(0,36-len(valid))
            if row['voiceScale']==1.:normal.extend(valid)
        answer[branch]={'finiteSegments':len(all_values),'unavailableSegments':missing,
            'minDb':min(all_values,default=None),'maxDb':max(all_values,default=None),
            'normalVoiceScale':1.0,'normalMaxDb':max(normal,default=None),
            'normalMeanDb':sum(normal)/len(normal) if normal else None,
            'allMeanDb':sum(all_values)/len(all_values) if all_values else None}
    return answer


def join(shards,expected_commit,ctx=None):
    ctx=context() if ctx is None else ctx
    require(type(expected_commit) is str and re.fullmatch('[a-f0-9]{40}',expected_commit) is not None,'source-commit')
    require(type(shards) is list and len(shards)==7,'shard-count')
    runner=ctx['runner'];seen=set();cases={v:[] for v in VARIANTS};levels={v:True for v in VARIANTS}
    common_headroom=None;baseline=None;common_model=None;raw_proofs=[];measurements={v:[] for v in VARIANTS}
    for shard in shards:
        run,results=shard['run'],shard['results']
        index=run.get('shardIndex')
        require(type(index) is int and 0<=index<7 and index not in seen,'shard-id');seen.add(index)
        ids=list(range(index*8,index*8+8))
        require(run.get('caseIds')==ids and all(type(i) is int for i in run['caseIds'])
            and run.get('qaSourceCommit')==expected_commit,'shard-source-or-cases')
        require(run.get('schema')=='altnet-wet-ceiling-run-v1'
            and run.get('status')=='complete-diagnostic-not-accepted' and run.get('diagnosticValid') is True
            and run.get('accepted') is False and run.get('artifactWithinBudget') is True,'run-incomplete')
        require(run.get('manifestSha256')==ctx['manifestSha256'] and run.get('referenceSha256')==ctx['referenceSha256']
            and run.get('helperSha256')==ctx['helperSha256'],'source-pins')
        pins=ctx['manifest']['baselineFiles'];actual=run.get('baselineFiles',{})
        require(set(actual)==set(pins) and all(actual[k].get('sha256')==pins[k]['sha256']
            and type(actual[k].get('bytes')) is int and actual[k]['bytes']>0 for k in pins),'native-baseline-pins')
        if baseline is None:baseline=actual
        require(actual==baseline,'baseline-size-mismatch')
        for name in ('runtimeInstall','offlinePreflight'):
            require(run.get(name,{}).get('exitCode')==0 and run[name].get('terminationReason') is None,'runtime-preflight')
        require(set(results)==set(run.get('runs',{}))==set(VARIANTS),'variant-set')
        require(runner['compare'](results,run['runs'])==shard.get('comparison')
            and shard['comparison'].get('diagnosticValid') is True,'comparison-mismatch')
        for variant in VARIANTS:
            result=results[variant]
            require(runner['complete'](result,run['runs'][variant],variant),'native-or-level-evidence-incomplete')
            require(all(type(i) is int for i in result['caseIds'])
                and all(type(r['case']) is int for r in result['cases']),'native-case-types')
            require(all(type(result['nativeProof'].get(k)) is int for k in
                ('originalParityRenders','originalParityRecordsPreAndPost','hops','startupZeroSamples')),'native-counter-types')
            require(result.get('qaSourceCommit')==expected_commit and result.get('shardIndex')==index
                and result.get('referenceSha256')==ctx['referenceSha256'],'variant-source')
            require(shard['rawSha256'][variant]==run['runs'][variant].get('resultSha256'),'result-bytes')
            require(result.get('driverSha256')==ctx['helperSha256']['air-noise-wet-ceiling.py']
                and result.get('criteriaSha256')==ctx['helperSha256']['air-noise-reference.py']
                and result.get('headroomPlannerSha256')==ctx['helperSha256']['air-noise-headroom.py']
                and result.get('fixtures')==ctx['fixtures'],'criteria-or-fixtures')
            require(result.get('modelSha256')==(None if variant=='rnnoise' else ctx['manifest']['model']['sha256']),'model-sha')
            if variant!='rnnoise':
                model=result['modelProof']
                require(model.get('bytes')==ctx['manifest']['model']['bytes'] and model.get('hop')==480
                    and model.get('fft')==960 and model.get('sampleRate')==48000
                    and model.get('stateFloats')==56436,'model-interface')
                if common_model is None:common_model=model
                require(model==common_model,'model-cross-shard')
            headroom=canonical_headroom(result.get('headroom',{}),ctx['reference'])
            if common_headroom is None:common_headroom=headroom
            require(headroom==common_headroom,'headroom-cross-shard')
            validate_pcm_rows(result,ids,variant)
            for record in result['nativeProof']['renders']:
                require(all(type(record[k]) is int for k in ('case','samples','sourceSamples','fixedTrailerSamples')),'native-render-types')
                ref=ctx['reference']['cases'][record['case']]
                key='cleanInputSha256' if record['branch'] in ('clean-opus','clean-filter') else 'noisyInputSha256'
                require(record['inputSha256']==ref[key] and digest(record['preOpusSha256'])
                    and digest(record['outputSha256']),'input-or-output-sha')
            for row in result['cases']:
                ref=ctx['reference']['cases'][row['case']]
                require(row.get('voiceScale')==ref['voiceScale'] and row.get('mode')==ref['mode'],'case-identity')
                verdict=ctx['accept'](row['source'],row['cleanOpus'],row['cleanFilter'],row['filtered'],row['noise'])
                delays=row.get('delays',{})
                require(all(type(delays.get(k,{}).get('valid')) is bool for k in ('off','filtered','preOpusDiagnostic')),'calibration-evidence')
                if not delays['off']['valid'] or not delays['filtered']['valid']:
                    verdict.update(passed=False,classification='diagnostic-invalid-calibration')
                require(all(row.get(k)==v for k,v in verdict.items()),'quality-verdict-mismatch')
                cases[variant].append({'case':row['case'],**verdict})
                measurements[variant].append(row)
            levels[variant]=levels[variant] and result['makeupLevelValid']
        raw_proofs.append({'shardIndex':index,'resultsSha256':dict(shard['rawSha256'])})
    require(seen==set(range(7)),'shard-set')
    for variant in VARIANTS:
        cases[variant].sort(key=lambda row:row['case'])
        require([r['case'] for r in cases[variant]]==list(range(56)),'global-case-set')
    return {'schema':'altnet-wet-ceiling-full56-join-v1','diagnosticComplete':True,'accepted':False,
        'qaSourceCommit':expected_commit,'caseIds':list(range(56)),'shards':7,
        'referenceSha256':ctx['referenceSha256'],'manifestSha256':ctx['manifestSha256'],
        'helperSha256':ctx['helperSha256'],'sourceControlAndQualityRecomputed':True,
        'all56QualityAndLevelsPassed':{v:levels[v] and all(c['passed'] for c in cases[v]) for v in VARIANTS},
        'diagnosticRmsGainDb':{v:rms_summary(measurements[v]) for v in VARIANTS},
        'upperAmplificationBoundInOriginalCriteria':False,
        'levelsSafe':levels,'cases':cases,'shardEvidence':sorted(raw_proofs,key=lambda r:r['shardIndex']),
        'limitation':'Recorded public fixtures only. Original criteria have no upper amplification bound. '
            'Complete diagnostics or all56QualityAndLevelsPassed is not product or physical-device acceptance.'}


def read_shards(root,run_id):
    require(type(run_id) is int and run_id>0,'run-id')
    require(root.is_dir() and not root.is_symlink(),'input-directory')
    expected={f'altnet-noise-wet-ceiling-{run_id}-shard-{i}' for i in range(7)}
    require({p.name for p in root.iterdir()}==expected,'artifact-directory-set')
    result=[]
    for index in range(7):
        directory=root/f'altnet-noise-wet-ceiling-{run_id}-shard-{index}'
        require(directory.is_dir() and not directory.is_symlink(),'artifact-directory')
        files=[];total=0
        for parent,dirs,names in os.walk(directory,followlinks=False):
            require(len(Path(parent).relative_to(directory).parts)<=4,'artifact-depth')
            for name in dirs:require(not (Path(parent)/name).is_symlink(),'artifact-link')
            for name in names:
                path=Path(parent)/name;info=path.lstat()
                require(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and not path.is_symlink(),'artifact-file')
                files.append(path);total+=info.st_size
                require(len(files)<=128 and total<=128<<20,'artifact-quota')
        run,_=read_json(directory/'run.json');comparison,_=read_json(directory/'comparison.json')
        require(run.get('shardIndex')==index,'artifact-shard-name')
        results={};hashes={}
        for variant in VARIANTS:
            results[variant],hashes[variant]=read_json(directory/variant/'result.json')
            validate_pcm_rows(results[variant],list(range(index*8,index*8+8)),variant)
            for row in results[variant]['pcmEvidence']:
                path=directory/variant/row['name'];info=path.lstat()
                require(stat.S_ISREG(info.st_mode) and not path.is_symlink() and info.st_size==row['bytes'],'pcm-file')
                require(sha(path.read_bytes())==row['sha256'],'pcm-bytes')
                with wave.open(str(path),'rb') as wav:
                    require((wav.getnchannels(),wav.getsampwidth(),wav.getframerate(),wav.getnframes())==(1,2,48000,576000),'pcm-format')
        result.append({'run':run,'comparison':comparison,'results':results,'rawSha256':hashes})
    return result


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--source-commit',required=True);parser.add_argument('--run-id',type=int,required=True)
    args=parser.parse_args(argv)
    require(not args.output.exists(),'refuse-overwrite')
    report={'schema':'altnet-wet-ceiling-full56-join-v1','diagnosticComplete':False,'accepted':False,'runId':args.run_id}
    try:
        head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=HERE.parent,
            env={**os.environ,'GIT_OPTIONAL_LOCKS':'0'},timeout=15,text=True).strip()
        require(head==args.source_commit,'checkout-source')
        for name in (*HELPERS,'fixtures/air-noise-dpdfnet-upstream.json','fixtures/air-noise-dpdfnet-full56-reference.json',
                     'fixtures/air-noise-manifest.json','air-noise-wet-ceiling-join.py'):
            raw=subprocess.check_output(['git','show',head+':tests/'+name],cwd=HERE.parent,
                env={**os.environ,'GIT_OPTIONAL_LOCKS':'0'},timeout=15)
            require(raw==(HERE/name).read_bytes(),'checkout-file-changed')
        report.update(join(read_shards(args.inputs,args.run_id),args.source_commit))
    except Rejected as error:report['failureCode']=error.code
    except Exception:report['failureCode']='invalid-or-incomplete-artifact'
    with args.output.open('x',encoding='utf-8') as out:json.dump(report,out,indent=2,allow_nan=False);out.write('\n')
    print(json.dumps({k:report[k] for k in ('diagnosticComplete','accepted')}))
    return 0 if report['diagnosticComplete'] else 1


if __name__=='__main__':raise SystemExit(main())
