"""Observe unchanged RNNoise PCM before/after Opus; never a new noise policy."""
from pathlib import Path
import argparse
import ctypes as C
import hashlib
import json
import math
import os
import re
import runpy
import signal
import time
import wave

import numpy as np

HERE=Path(__file__).resolve().parent
VAD_SHA='5c48a2c56b77083f7e5bde7b85895f8215ac0a1acc12de3de9f52bd6f98f5c46'
CASES=(0,1,22,23,26,27,54,55)
RATE=48000


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def require(value,message):
    if not value:raise ValueError(message)


def signal_hash(value):return hashlib.sha256(np.asarray(value,dtype='<i2').tobytes()).hexdigest()


def pcm_difference(first,second):
    a=np.asarray(first,dtype='<i2');b=np.asarray(second,dtype='<i2')
    require(a.ndim==b.ndim==1 and len(a)==len(b) and len(a)%960==0,'Repeat PCM lengths differ')
    delta=a.astype(np.int32)-b.astype(np.int32)
    return {'byteEqual':bool(np.array_equal(a,b)),'samples':len(a),
        'differentSamples':int(np.count_nonzero(delta)),
        'differentRecords20ms':int(np.count_nonzero(np.any(delta.reshape(-1,960),axis=1))),
        'maxAbsDifferenceLsb':int(np.max(np.abs(delta),initial=0)),
        'rmsDifferenceLsb':float(np.sqrt(np.mean(delta.astype(float)**2)))}


def native_pass(signal,filter_factory,codec_factory,mode):
    """One actual pass with fresh states; collect exact PCM without altering samples."""
    mic=None;codec=None;pre=bytearray();post=bytearray();began=time.monotonic()
    try:
        mic=filter_factory();codec=codec_factory(speech_budget=True);mic.configure(mode)
        for frame in signal.reshape(-1,960):
            payload=mic.process(frame.tobytes())
            require(len(payload)==1920,'Actual filter record differs')
            pre.extend(payload)
            decoded=codec.decode(codec.encode(payload))
            require(len(decoded)==1920,'Actual codec record differs')
            post.extend(decoded)
    finally:
        try:
            if mic is not None:mic.reset()
        finally:
            if codec is not None:codec.close()
    return np.frombuffer(pre,'<i2').copy(),np.frombuffer(post,'<i2').copy(),time.monotonic()-began


def repeated_render(signal,native,observer,proof,vad,case,branch,filtered,mode):
    if filtered:observer.begin(case,branch,mode)
    selected=mode if filtered else 'off'
    pre,post,seconds=native_pass(signal,
        lambda:vad['ParityFilter'](native['MicrophoneFilter'],observer,proof),native['Opus'],selected)
    # A second entire capture in sequence, not merely interleaved calls to another state.
    repeat_pre,repeat_post,repeat_seconds=native_pass(signal,native['MicrophoneFilter'],native['Opus'],selected)
    differences={'preOpus':pcm_difference(pre,repeat_pre),'postOpus':pcm_difference(post,repeat_post)}
    proof['renders'].append({'case':case,'branch':branch,'inputSha256':signal_hash(signal),
        'preOpusSha256':signal_hash(pre),'outputSha256':signal_hash(post),
        'repeatPreOpusSha256':signal_hash(repeat_pre),'repeatOutputSha256':signal_hash(repeat_post),
        'repeatDifferences':differences,'wallSeconds':seconds,'repeatWallSeconds':repeat_seconds})
    return pre,post,repeat_pre,repeat_post


def cpu_metadata(text):
    """Only public CPU capability fields; no serial, hostname or unbounded raw file."""
    require(len(text)<4<<20,'CPU metadata exceeds bound')
    first=text.split('\n\n',1)[0];fields={}
    for line in first.splitlines():
        key,separator,value=line.partition(':')
        if separator:fields[key.strip()]=value.strip()
    result={}
    for key in ('vendor_id','cpu family','model','model name','stepping','microcode'):
        value=fields.get(key)
        if value is not None:
            require(len(value)<=200 and re.fullmatch(r'[A-Za-z0-9 ._()+@/-]+',value),'Unexpected public CPU field')
            result[key]=value
    flags=fields.get('flags','').split()
    require(len(flags)<=512 and all(re.fullmatch(r'[a-z0-9_]+',f) for f in flags),'Invalid CPU capability list')
    result['flags']=sorted(set(flags))
    return result


def runtime_metadata(native_dir,observer_path):
    require(os.name=='posix','Native runtime inventory requires Linux')
    maps=Path('/proc/self/maps').read_text(encoding='ascii')
    require(len(maps)<4<<20,'Runtime map exceeds bound')
    paths={Path(line.split()[-1]) for line in maps.splitlines() if line.split()[-1].startswith('/')}
    libraries={}
    for name,prefix in (('libc','libc.so'),('libm','libm.so'),('opus','libopus.so')):
        selected={p.resolve(strict=True) for p in paths if p.name.startswith(prefix)}
        require(len(selected)==1,'Required runtime library is not uniquely mapped')
        item=selected.pop()
        libraries[name]={'sha256':sha(item),'bytes':item.stat().st_size}
    for name,path in (('rnnoise',native_dir/'rnnoise/librnnoise.so'),('observer',observer_path)):
        require(path.resolve(strict=True) in {p.resolve(strict=True) for p in paths},'Native library was not actually mapped')
        libraries[name]={'sha256':sha(path),'bytes':path.stat().st_size}
    libc=C.CDLL(None);libm=C.CDLL('libm.so.6')
    libc.gnu_get_libc_version.restype=C.c_char_p;libc.gnu_get_libc_version.argtypes=[]
    libm.fegetround.restype=C.c_int;libm.fegetround.argtypes=[]
    return {'cpu':cpu_metadata(Path('/proc/cpuinfo').read_text(encoding='ascii')),
        'libraries':libraries,'glibcVersion':libc.gnu_get_libc_version().decode('ascii'),
        'floatingPointRoundingMode':libm.fegetround(),'cpuDispatchProven':False,
        'privateIdentifiersIncluded':False}


def stage_rows(core,words,starts,clean,noisy,pre_clean,pre_noisy,post_clean,post_noisy,pre_delay,codec_delay):
    """One clean calibration per stage; noisy/individual parts never choose their lag."""
    args=(words,starts)
    def rows(out,reference,delay,reference_delay):
        output=out[::3].astype(float);ref=reference[::3].astype(float)
        result=core['fixed_gain_rows'](output,ref,*args,delay,reference_delay)
        for row in result:
            start,length=row['sourceStartSample'],row['samples']
            a=ref[start+reference_delay:start+reference_delay+length]
            b=output[start+delay:start+delay+length]
            require(len(a)==len(b)==length,'Diagnostic stage window incomplete')
            energy=float(np.dot(a,a))
            row.update(referenceRmsLsb=float(np.sqrt(np.mean(a*a))),
                outputRmsLsb=float(np.sqrt(np.mean(b*b))),
                signedProjectionLinear=float(np.dot(a,b)/energy) if energy>0 else None)
        return result
    post_delay=pre_delay+codec_delay
    return {'cleanSourceToCleanPreOpus':rows(pre_clean,clean,pre_delay,0),
        'cleanSourceToNoisyPreOpus':rows(pre_noisy,clean,pre_delay,0),
        'cleanPreToCleanPostOpus':rows(post_clean,pre_clean,post_delay,pre_delay),
        'noisyPreToNoisyPostOpus':rows(post_noisy,pre_noisy,post_delay,pre_delay),
        'cleanSourceToNoisyPostOpus':rows(post_noisy,clean,post_delay,0),
        'cleanSourceToNoisySource':rows(noisy,clean,0,0)}


def run(args,report):
    require(sha(HERE/'air-noise-vad.py')==VAD_SHA,'Frozen observer harness differs')
    vad=runpy.run_path(str(HERE/'air-noise-vad.py'))
    require(sha(HERE/'air-noise-dfn.py')==vad['DRIVER_SHA'],'Frozen native driver differs')
    driver=runpy.run_path(str(HERE/'air-noise-dfn.py'));harness=driver['load_harness']()
    args.corpus='recorded';manifest,prepared=harness['prepare'](args)
    reference=json.loads((HERE/'fixtures/air-noise-stage-reference.json').read_text())
    require(tuple(r['case'] for r in reference['cases'])==CASES,'Stage selection differs')
    core=runpy.run_path(str(HERE/'air-noise-reference.py'))
    headroom=runpy.run_path(str(HERE/'air-noise-headroom.py'));probe=runpy.run_path(str(args.probe))
    originals,noises,plan=vad['corpus'](args,harness,manifest,probe,headroom)
    require(plan['commonScale']==reference['commonScale'],'Whole-corpus scale differs')
    report.update(headroom=plan,criteriaSha256=prepared['criteriaSha256'],
        headroomPlannerSha256=prepared['headroomPlannerSha256'],fixtures=prepared['fixtures'])
    native=runpy.run_path(str(args.native/'voice_transport.py'))
    library=vad['bind_library'](args.library,args.library_sha256)
    trace=report['vadTrace']=[];observer=vad['ObservedLibrary'](library,trace)
    proof=report['nativeProof']={'renders':[],'parityRecords20ms':0}

    def render(samples,case,branch,filtered,mode):
        return repeated_render(samples,native,observer,proof,vad,case,branch,filtered,mode)

    def analyse(samples,words,starts,delay,ref=None,ref_delay=0):
        result=core['measure'](samples[::3].astype(float),words,starts,probe,delay,
            reference=None if ref is None else ref[::3].astype(float),reference_delay=ref_delay)
        result.update(clippedSamples=harness['full_rate_clipped'](samples),clippingCheckRate=RATE)
        return result

    def calibrate(source,output):
        try:return {'valid':True,**core['calibrate_delay'](source[::3],output[::3])}
        except ValueError:return {'valid':False,'samples':0,'seconds':None,'provisionalAlignmentOnly':True}

    for ref in reference['cases']:
        case,offset,scale,mode=ref['case'],ref['offsetSamples'],ref['voiceScale'],ref['mode']
        words48=originals[ref['speaker']];words=[word[::3] for word in words48]
        clean_float=headroom['clean_source'](words48,scale,offset)*plan['commonScale']
        clean=clean_float.astype('<i2')
        noise=headroom['repeated_noise'](noises[ref['keyboard']],offset)*plan['commonScale']
        mixture=clean_float+noise;require(np.max(np.abs(mixture))<=headroom['CEILING']+1e-6,'Input clips')
        noisy=mixture.astype('<i2');vad['verify_inputs'](clean,noisy,ref)
        starts=[1.5+offset/RATE+4*i for i in range(9)]
        source=analyse(clean,words,starts,0)
        _,clean_opus,_,_=render(clean,case,'clean-opus',False,mode)
        off_delay=calibrate(clean,clean_opus)
        control=analyse(clean_opus,words,starts,off_delay['samples'],clean,0)
        _,dry,_,_=render(noisy,case,'noisy-off',False,mode)
        pre_clean,clean_filtered,_,_=render(clean,case,'clean-filter',True,mode)
        delay=calibrate(clean,clean_filtered)
        clean_proof=analyse(clean_filtered,words,starts,delay['samples'],clean_opus,off_delay['samples'])
        pre_noisy,filtered,repeat_pre,repeat_post=render(noisy,case,'filtered',True,mode)
        measured=analyse(filtered,words,starts,delay['samples'],clean_opus,off_delay['samples'])
        windows=core['noise_windows'](noise[::3],clean[::3],starts)
        gains=[r['gainDb'] for r in measured['fixedGains']]
        minimum=min(gains) if gains and all(core['finite'](g) for g in gains) else None
        benefit=core['noise_reduction'](dry[::3],filtered[::3],windows,off_delay['samples'],delay['samples'],minimum)
        verdict=core['accept'](source,control,clean_proof,measured,benefit)
        if not off_delay['valid'] or not delay['valid']:verdict.update(passed=False,classification='diagnostic-invalid-calibration')
        pre_delay=calibrate(clean,pre_clean)
        codec_delay=calibrate(pre_clean,clean_filtered)
        stages=stage_rows(core,words,starts,clean,noisy,pre_clean,pre_noisy,clean_filtered,filtered,
            pre_delay['samples'],codec_delay['samples'])
        stage_valid=pre_delay['valid'] and codec_delay['valid']
        historical=(signal_hash(pre_clean)==ref['baselineCleanPreOpusSha256'] and
            signal_hash(pre_noisy)==ref['baselineNoisyPreOpusSha256'])
        row={'case':case,'mode':mode,'voiceScale':scale,'source':source,'cleanOpus':control,
            'cleanFilter':clean_proof,'filtered':measured,'noise':benefit,'noiseWindows':windows,
            'delays':{'off':off_delay,'filtered':delay},'baselineParity':historical,**verdict,
            'stages':{'validCalibration':stage_valid,'preOpusDelay':pre_delay,'codecDelay':codec_delay,
                'postDelaySumSamples':pre_delay['samples']+codec_delay['samples'],
                'postDelaySumMinusDirectFilteredSamples':pre_delay['samples']+codec_delay['samples']-delay['samples'],
                'perPartRealignment':False,'qualityAcceptanceChanged':False,'fixedWindows':stages,
                'cleanPreOpus':analyse(pre_clean,words,starts,pre_delay['samples'],clean,0),
                'noisyPreOpus':analyse(pre_noisy,words,starts,pre_delay['samples'],clean,0)}}
        report['cases'].append(row)
        branches={'clean-source':clean,'noisy-source':noisy,'clean-opus':clean_opus,'noisy-off':dry,
            'clean-filter-pre':pre_clean,'clean-filter':clean_filtered,'filtered-pre':pre_noisy,'filtered':filtered,
            'repeat-filtered-pre':repeat_pre,'repeat-filtered':repeat_post}
        for branch,samples in branches.items():
            path=args.output/f'case-{case:03d}-{branch}-first12s.wav'
            with path.open('xb') as stream,wave.open(stream,'wb') as wav:
                wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(RATE);wav.writeframes(samples[:12*RATE].tobytes())
            report['pcmEvidence'].append({'case':case,'branch':branch,'name':path.name,'sha256':sha(path),
                'bytes':path.stat().st_size,'startSeconds':0,'seconds':12,'playbackGain':1.})
    report['runtime']=runtime_metadata(args.native,args.library)
    same_run=all(r['repeatDifferences'][stage]['byteEqual'] for r in proof['renders'] for stage in ('preOpus','postOpus'))
    complete=(len(report['cases'])==8 and len(proof['renders'])==32 and len(trace)==16
        and all(len(r['frames'])==3600 for r in trace) and proof['parityRecords20ms']==28800
        and len(report['pcmEvidence'])==80 and same_run)
    historical=all(r['baselineParity'] for r in report['cases'])
    for row in report['cases']:
        row['vadWindows']={branch:vad['map_windows'](next(t for t in trace if t['case']==row['case'] and t['branch']==branch),
            row[key]['fixedGains']) for branch,key in (('clean-filter','cleanFilter'),('filtered','filtered'))}
    aligned=all(r['stages']['validCalibration'] for r in report['cases'])
    report.update(status='measured',sameRunObservationComplete=complete,stageAttributionValid=complete and aligned,
        historicalBaselineParity=historical,diagnosticValid=complete and aligned and historical,accepted=False)
    require(complete,'Stage observation or same-run repeat is incomplete')
    require(aligned,'Stage calibration is incomplete')
    require(historical,'Historical preOpus parity remains unresolved')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('native','probe','speech-dir','keyboards-dir','library','output'):parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--library-sha256',required=True);parser.add_argument('--execute',action='store_true');args=parser.parse_args()
    if not args.execute:
        print(json.dumps({'status':'prepared-not-executed','accepted':False,'cases':CASES,
            'primaryRenders':32,'repeatRenders':32,'totalNativePasses':64}));return
    require(not args.output.exists(),'New private output required');args.output.mkdir(mode=0o700)
    report={'schema':'altnet-rnnoise-stage-observation-v1','status':'started','accepted':False,
        'diagnosticValid':False,'sameRunObservationComplete':False,'historicalBaselineParity':False,
        'cases':[],'pcmEvidence':[],'driverSha256':sha(__file__),'librarySha256':args.library_sha256,
        'full56AcceptanceExecuted':False,'criterionChange':False,'mixingPolicyChanged':False,
        'traceFields':['vad','nativeHoldHops','gainStart','gainEnd','sourceRms','modelRms','delayedDryRms',
            'modelDryCorrelation','pcmOutputRms','modelDryProjection'],
        'projectionMeaning':'Signed coherent projection and correlation are not RMS loudness.',
        'stageAlignment':'One independent clean delay per stage. Fixed source windows; no noisy or per-part lag fit.'}
    def terminate(*_):raise TimeoutError('Stage wall budget expired')
    signal.signal(signal.SIGTERM,terminate)
    try:run(args,report)
    except Exception as error:
        report.update(status='failed-or-inconclusive',diagnosticValid=False,failureClass=type(error).__name__);raise
    finally:
        with (args.output/'result.json').open('x',encoding='utf-8',newline='\n') as stream:
            json.dump(report,stream,separators=(',',':'),allow_nan=False);stream.write('\n')
    print(json.dumps({'status':report['status'],'diagnosticValid':report['diagnosticValid'],'accepted':False}))


if __name__=='__main__':main()
