"""Отдельный clean-reference протокол. По умолчанию только SHA-проверки.

Native DSP разрешён лишь Linux --execute; сетевых/SSH/Pulse/UI операций нет.
Старые v1 измерения не читаются как вход и не перезаписываются.
"""
from pathlib import Path
import argparse
import hashlib
import json
import os
import runpy
import sys
import time
import wave

HERE=Path(__file__).resolve().parent
NATIVE_DEFAULT=Path('/opt/altnet-browser/Browser/altnet-linux')
PROBE_DEFAULT=HERE/'external-air-av-probe.py'
SPEECH_DEFAULT=Path('/usr/share/sounds/alsa')
KEYBOARDS_DEFAULT=HERE/'noise-inputs'
PINS={'voice_transport.py':'65fbbf004f35e44127647c77e4453056b957a0e37721c2976f0576891828f1f8',
      'rnnoise/librnnoise.so':'1456306983a5d9ea2846e9d817738420db7e20340216547375ffdd4f773966b5'}
PROBE_SHA='1d585202080a8e8799d82e6df68fd362d4f7c25629cbe2ea45b0b6bd9b75042e'
RATE=48000
SECONDS=36
VARIANTS=((0,1.),(120,1.),(240,1.),(360,1.),(479,1.),(240,.25),(240,.0625))
SPEAKERS={'node1':('Front_Left','Side_Right','Rear_Center'),
          'node2':('Rear_Right','Front_Center','Side_Left')}
PCM_LIMIT=40*1024*1024
WORST_CASES=2


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def require(value,message):
    if not value:raise ValueError(message)


def full_rate_clipped(samples):
    import numpy as np
    return int(np.count_nonzero((samples>=32767)|(samples<=-32768)))


def basename(name):
    require(isinstance(name,str) and Path(name).name==name and name not in ('','.','..')
            and not any(c in name for c in ('/', '\\', ':')), 'Nonportable fixture name')
    return name


def prepare(args):
    manifest=json.loads((HERE/'fixtures/air-noise-manifest.json').read_text(encoding='utf-8'))
    for relative,digest in PINS.items():require(sha(args.native/relative)==digest,'Native payload differs')
    require(sha(args.probe)==PROBE_SHA,'Acoustic analyser differs')
    for name,digest in manifest['speech'].items():require(sha(args.speech_dir/basename(name))==digest,'Speech fixture differs')
    rows=manifest[args.corpus+'Keyboards']
    for row in rows:require(sha(args.keyboards_dir/basename(row['name']))==row['sha256'],'Keyboard fixture differs')
    return manifest,{'schema':'altnet-noise-clean-reference-v3','status':'prepared-not-executed','passed':False,
        'nativeExecuted':False,'corpus':args.corpus,'casesExpected':2*2*len(VARIANTS)*2,
        'variants':[{'offsetSamples':offset,'voiceScale':scale} for offset,scale in VARIANTS],
        'nativePins':PINS,'probeSha256':PROBE_SHA,'manifestSha256':sha(HERE/'fixtures/air-noise-manifest.json'),
        'harnessSha256':sha(__file__),'criteriaSha256':sha(HERE/'air-noise-reference.py'),
        'headroomPlannerSha256':sha(HERE/'air-noise-headroom.py'),
        'fixtures':{'speech':manifest['speech'],'keyboards':rows},
        'networkTested':False,'actualMicrophoneTested':False,'krispParityTested':False,
        'pcmRetention':{'maxCases':WORST_CASES,'maxBytes':PCM_LIMIT,'rate':RATE,
                        'branches':['clean-source','clean-opus','noisy-off','filtered','clean-filter'],
                        'selection':'worst metrics; all cases still counted in acceptance'},
        'criterionVersionNote':'Noisy-off recognition is diagnostic. Each source and clean-Opus control must pass; every filtered phrase/part and fixed-window gain must pass. >=6dB noise reduction is additionally compensated for speech attenuation.'}


def rank_case(row):
    """Только выбор сохранённых PCM; не отбор сценариев для общего результата."""
    noise=[r['gainCompensatedReductionDb'] for r in row['noise'] if isinstance(r.get('gainCompensatedReductionDb'),(int,float))]
    gains=[r['gainDb'] for r in row['filtered']['fixedGains'] if isinstance(r.get('gainDb'),(int,float))]
    missing=9-int(row['filtered']['train'].get('threePartMatches',0))
    return (len(row['sourceControlFailures'])+len(row['filterFailures']),missing,
            -min(gains,default=-100.),-min(noise,default=-100.),-row['case'])


def save_pcm_evidence(directory,retained):
    """Проверяем весь bounded export до первой записи; существующее не трогаем."""
    branches={'clean-source','clean-opus','noisy-off','filtered','clean-filter'}
    require(len(retained)<=WORST_CASES,'Too many retained cases')
    require(len({case for _,case,_ in retained})==len(retained),'Duplicate retained case')
    files=[]
    for _,case,payload in retained:
        require(type(case) is int and 0<=case<56 and set(payload)==branches,'Invalid retained case')
        for branch,raw in payload.items():
            require(type(raw) is bytes and len(raw)==SECONDS*RATE*2,'PCM must contain the complete case')
            name=f'case-{case:03d}-{branch}.wav'
            require(not (directory/name).exists() and not (directory/name).is_symlink(),'PCM destination already exists')
            files.append((case,branch,name,raw))
    require(sum(len(raw)+44 for _,_,_,raw in files)<=PCM_LIMIT,'Bounded PCM budget exceeded')
    evidence=[]
    for case,branch,name,raw in files:
        with (directory/name).open('xb') as stream:
            with wave.open(stream,'wb') as wav:
                wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(RATE);wav.writeframes(raw)
        evidence.append({'case':case,'branch':branch,'name':name,'sha256':sha(directory/name),'bytes':(directory/name).stat().st_size})
    return evidence


def execute(args,manifest,report):
    require(sys.platform.startswith('linux'),'Actual shipped RNNoise must run on Linux')
    require(os.environ.get('ALTNET_AIR_TRACE')!='1','Keep the offline DSP uninstrumented')
    os.environ['OPENBLAS_NUM_THREADS']=os.environ['OMP_NUM_THREADS']='1'
    import numpy as np
    core=runpy.run_path(str(HERE/'air-noise-reference.py'))
    headroom=runpy.run_path(str(HERE/'air-noise-headroom.py'))
    probe=runpy.run_path(str(args.probe))
    rows=report['cases']=[]
    report.update(nativeExecuted=False,status='source-preflight',nativeRenderCount=0)
    retained=[]

    def read_wav(path):
        with wave.open(str(path),'rb') as wav:
            require(wav.getnchannels()==1 and wav.getsampwidth()==2 and wav.getframerate()==RATE,'Expected exact 48 kHz mono PCM16 speech')
            return np.frombuffer(wav.readframes(wav.getnframes()),'<i2').astype(float)

    def render(samples,mode):
        codec,mic=native['Opus'](speech_budget=True),native['MicrophoneFilter']()
        output=bytearray();began=time.monotonic()
        try:
            mic.configure(mode)
            for frame in samples.reshape(-1,960):
                output.extend(codec.decode(codec.encode(mic.process(frame.tobytes()))))
        finally:
            try:mic.reset()
            finally:codec.close()
        report['nativeRenderCount']+=1
        raw=np.frombuffer(output,'<i2').copy()
        require(len(raw)==len(samples),'Native pipeline changed duration')
        return raw,time.monotonic()-began

    def analyse(signal,words,starts,delay,reference=None,reference_delay=0):
        measured=core['measure'](signal[::3].astype(float),words,starts,probe,delay,
            reference=None if reference is None else reference[::3].astype(float), reference_delay=reference_delay)
        measured['clippedSamples']=full_rate_clipped(signal)
        measured['clippingCheckRate']=RATE
        return measured

    def calibration(source,output):
        try:return {'valid':True,**core['calibrate_delay'](source[::3],output[::3])}
        except ValueError:
            # Не подбирать замену по noisy-ветке. Нулевой сдвиг ниже даёт только
            # диагностические числа; явный invalid запрещает принятие сценария.
            return {'valid':False,'samples':0,'seconds':None,'correlation':None,
                    'source':'independent-clean-branch','provisionalAlignmentOnly':True}

    originals_by_speaker={speaker:[read_wav(args.speech_dir/(name+'.wav')) for name in names]
                          for speaker,names in SPEAKERS.items()}
    noises=[]
    for keyrow in manifest[args.corpus+'Keyboards']:
        noise=probe['pcm'](args.keyboards_dir/keyrow['name'],RATE,4)
        require(len(noise)==4*RATE,'Keyboard fixture too short')
        # Прежние peak alignment и 850 RMS сохраняются ДО общего масштаба.
        energy=(noise.reshape(-1,480)**2).mean(axis=1)
        peak=int(np.argmax(np.convolve(energy,np.ones(35),'same')))
        noise=np.roll(noise,RATE-peak*480)
        noise*=850/max(1.,np.sqrt(np.mean(noise**2)))
        noises.append(noise)
    report['headroom']=headroom['plan'](originals_by_speaker,noises,VARIANTS)
    common_scale=report['headroom']['commonScale']
    require(report['headroom']['valid'] and report['nativeRenderCount']==0,'Source preflight must precede every codec')
    # Native импорт и первый codec допустимы только после всего source preflight.
    native=runpy.run_path(str(args.native/'voice_transport.py'))
    report.update(nativeExecuted=True,status='clean-opus-controls')
    controls={};control_report=report['cleanOpusControls']=[]
    for speaker,originals in originals_by_speaker.items():
        words=[word[::3] for word in originals]
        for offset,scale in VARIANTS:
            clean=(headroom['clean_source'](originals,scale,offset)*common_scale).astype('<i2')
            starts=[1.5+offset/RATE+4*i for i in range(9)]
            source=analyse(clean,words,starts,0)
            clean_opus,clean_seconds=render(clean,'off')
            off_delay=calibration(clean,clean_opus)
            control=analyse(clean_opus,words,starts,off_delay['samples'],clean,0)
            errors=['source:'+v for v in core['speech_failures'](source)]
            errors+=['clean-opus:'+v for v in core['speech_failures'](control,require_gains=True)]
            if not off_delay['valid']:errors.append('clean-opus:delay-calibration-invalid')
            control_report.append({'speaker':speaker,'offsetSamples':offset,'voiceScale':scale,
                'actualVoiceScale':scale*common_scale,'passed':not errors,'failures':errors,
                'delay':off_delay,'source':source,'cleanOpus':control})
            controls[(speaker,offset,scale)]=(source,clean_opus,clean_seconds,off_delay,control)
    report['cleanOpusValidity']={'complete':len(control_report)==len(SPEAKERS)*len(VARIANTS),
        'total':len(control_report),'passed':sum(row['passed'] for row in control_report),
        'allPassed':all(row['passed'] for row in control_report),
        'note':'Projection gain is a coherent-reference component, not RMS loudness. Diagnostic RMS/correlation never override acceptance.'}
    report['status']='measuring'
    # Чистые ветки одинаковы для двух клавиатур и не зависят от noisy-результатов.
    for speaker,names in SPEAKERS.items():
        originals=originals_by_speaker[speaker]
        words=[word[::3] for word in originals]
        for offset,scale in VARIANTS:
            clean_float=headroom['clean_source'](originals,scale,offset)*common_scale
            clean=clean_float.astype('<i2')
            starts=[1.5+offset/RATE+4*i for i in range(9)]
            source,clean_opus,clean_seconds,off_delay,control=controls[(speaker,offset,scale)]
            clean_modes={}
            for mode in ('balanced','strong'):
                output,seconds=render(clean,mode)
                delay=calibration(clean,output)
                proof=analyse(output,words,starts,delay['samples'],clean_opus,off_delay['samples'])
                clean_modes[mode]=(output,seconds,delay,proof)
            for keyboard,keyrow in enumerate(manifest[args.corpus+'Keyboards']):
                noise_source=headroom['repeated_noise'](noises[keyboard],offset)*common_scale
                mixture=clean_float+noise_source
                clipped=int(np.count_nonzero((mixture>=32767)|(mixture<=-32768)))
                require(clipped==0 and float(np.max(np.abs(mixture)))<=headroom['CEILING']+1e-6,
                        'Actual source differs from whole-corpus preflight')
                noisy=mixture.astype('<i2')
                windows=core['noise_windows'](noise_source[::3],clean[::3],starts)
                dry,dry_seconds=render(noisy,'off')
                dry_metrics=analyse(dry,words,starts,off_delay['samples'],clean_opus,off_delay['samples'])
                for mode in ('balanced','strong'):
                    clean_filtered,clean_mode_seconds,delay,clean_proof=clean_modes[mode]
                    output,seconds=render(noisy,mode)
                    measured=analyse(output,words,starts,delay['samples'],clean_opus,off_delay['samples'])
                    gains=[r['gainDb'] for r in measured['fixedGains']]
                    minimum=min(gains) if gains and all(core['finite'](gain) for gain in gains) else None
                    benefit=core['noise_reduction'](dry[::3],output[::3],windows,off_delay['samples'],delay['samples'],minimum)
                    verdict=core['accept'](source,control,clean_proof,measured,benefit)
                    if not off_delay['valid']:
                        verdict.update(passed=False,classification='source-control-invalid')
                        verdict['sourceControlFailures'].append('clean-opus:delay-calibration-invalid')
                    if not delay['valid']:
                        verdict['filterFailures'].append('clean-filter:delay-calibration-invalid')
                        verdict['passed']=False
                        if verdict['classification']=='passed':verdict['classification']='filter-failed'
                    if clipped:
                        verdict.update(passed=False,classification='source-control-invalid')
                        verdict['sourceControlFailures'].append('clipped-noisy-input')
                    row={'case':len(rows),'speaker':speaker,'keyboard':keyboard,'mode':mode,
                        'offsetSamples':offset,'voiceScale':scale,'audioSeconds':SECONDS,
                        'commonScale':common_scale,'actualVoiceScale':scale*common_scale,
                        'inputClippedSamples':clipped,'source':source,'cleanOpus':control,
                        'cleanFilter':clean_proof,'noisyOff':dry_metrics,'filtered':measured,
                        'noise':benefit,'noiseWindows':windows,'delays':{'off':off_delay,'filtered':delay},
                        'processingSeconds':{'cleanOpus':clean_seconds,'cleanFilter':clean_mode_seconds,
                                             'noisyOff':dry_seconds,'filtered':seconds},
                        'processingRealtimeRatio':seconds/SECONDS,**verdict}
                    rows.append(row)
                    rank=rank_case(row)
                    if len(retained)<WORST_CASES or rank>retained[-1][0]:
                        payload={'clean-source':clean,'clean-opus':clean_opus,'noisy-off':dry,
                                 'filtered':output,'clean-filter':clean_filtered}
                        retained.append((rank,row['case'],{name:value.tobytes() for name,value in payload.items()}))
                        retained.sort(reverse=True,key=lambda item:item[0]);del retained[WORST_CASES:]
    report.update(status='measured',passed=len(rows)==report['casesExpected'] and all(row['passed'] for row in rows))
    # Только два худших набора после измерений; никаких полных массовых экспортов.
    report['pcmEvidence']=save_pcm_evidence(args.output,retained)
    report['limitations']=['Fixed-window gains/correlations are objective fixture checks, not subjective intelligibility.',
        'Noise benefit concerns declared speech-free windows, not every keyboard event during speech.',
        'A failed clean control remains unvalidated; a failed filtered branch is never rescued by poor noisy-off recognition.',
        'No network, microphone, AEC/AGC, music bypass or Krisp comparison is tested.']
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--native',type=Path,required=True)
    parser.add_argument('--probe',type=Path,default=PROBE_DEFAULT)
    parser.add_argument('--speech-dir',type=Path,required=True)
    parser.add_argument('--keyboards-dir',type=Path,required=True)
    parser.add_argument('--corpus',choices=('recorded','synthetic'),default='recorded')
    parser.add_argument('--output',type=Path)
    parser.add_argument('--execute',action='store_true')
    args=parser.parse_args()
    manifest,report=prepare(args)
    if args.execute:
        require(args.output is not None and not args.output.exists(),'A new output directory is required')
        os.umask(0o077);args.output.mkdir(mode=0o700)
        try:execute(args,manifest,report)
        except Exception as error:
            report.update(status='failed',passed=False,failureClass=type(error).__name__)
            raise
        finally:
            with (args.output/'result.json').open('x',encoding='utf-8',newline='\n') as stream:
                json.dump(report,stream,indent=2,allow_nan=False);stream.write('\n')
    print(json.dumps({key:report[key] for key in ('status','passed','nativeExecuted','casesExpected')}))
    if args.execute and not report['passed']:raise SystemExit(1)


if __name__=='__main__':main()
