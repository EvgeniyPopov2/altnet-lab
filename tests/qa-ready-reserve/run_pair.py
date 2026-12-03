"""Six unmodified native recovery cases, then the existing 100s history guard.

This process calls the frozen recovery supervisor (which owns and bounds each
private DBus/Pulse process group). No installed client, hardware or network is
used. Baseline latency failures are recorded, not turned into candidate passes.
"""
import argparse
from array import array
from contextlib import redirect_stdout
import hashlib
import json
import os
from pathlib import Path
import runpy
import signal
import sys
import time

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]


def store(path,value):
    with path.open('x',encoding='utf-8') as out:
        json.dump(value,out,indent=2,allow_nan=False)
        out.write('\n')


def pcm_preserved(folder):
    # This fixture is exact digital silence between spoken phrases. Every
    # nonzero sample must remain byte-exact and in the original order; the
    # unmodified harness separately checks whole phrases and timing.
    result={}
    for kind in ('source','written'):
        raw=(folder/(kind+'.pcm')).read_bytes()
        if len(raw)>8*1024*1024 or len(raw)%2:
            raise ValueError('Unexpected synthetic PCM bounds')
        samples=array('h',raw)
        if sys.byteorder!='little':samples.byteswap()
        nonzero=array('h',(x for x in samples if x))
        if sys.byteorder!='little':nonzero.byteswap()
        result[kind]={'bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest(),
                      'nonzeroSha256':hashlib.sha256(nonzero.tobytes()).hexdigest(),
                      'nonzeroSamples':len(nonzero)}
    result['allNonzeroSamplesIdenticalInOrder']=(
        result['source']['nonzeroSha256']==result['written']['nonzeroSha256'] and
        result['source']['nonzeroSamples']==result['written']['nonzeroSamples'])
    return result


def main(output):
    if sys.platform!='linux':raise RuntimeError('Native Linux required')
    if not output.is_absolute() or output.is_symlink() or output.exists():
        raise ValueError('Expected a new absolute output directory')
    parent=output.parent.lstat()
    if output.parent.is_symlink() or parent.st_uid!=os.geteuid() or parent.st_mode&0o022:
        raise ValueError('Output parent is not private and owned')
    output.mkdir(mode=0o700)
    os.umask(0o077)
    # SIGTERM from the outer deadline becomes a Python exception. The original
    # recovery supervisor catches BaseException and reaps its own process group.
    def interrupt(*_):raise KeyboardInterrupt('bounded native deadline')
    oldterm=signal.signal(signal.SIGTERM,interrupt)
    before=time.monotonic()
    report={'schema':'altnet-ready-reserve-pair-v1','completed':False,'accepted':False,
            'scope':'Private native output only; no WAN or hardware claim',
            'cases':{},'errorType':None}
    try:
        native=runpy.run_path(str(ROOT/'tests/air-native-recovery.py'))
        cases=(('small-pipe',8192,1),('ordinary-pipe',65536,1),('burst-five',65536,5))
        for label,capacity,burst in cases:
            for variant in ('baseline','candidate'):
                name=label+'-'+variant
                target=output/name
                sys.argv=[str(ROOT/'tests/air-native-recovery.py'),
                          '--subject',str(HERE/('air_playout.'+variant+'.py')),
                          '--pipe-bytes',str(capacity),'--burst-frames',str(burst),
                          '--artifacts',str(target)]
                with (output/(name+'.log')).open('x') as log,redirect_stdout(log):
                    status=native['main']()
                result=json.loads((target/'result.json').read_text())
                preserved=pcm_preserved(target)
                report['cases'][name]={'exitCode':status,'status':result['status'],
                    'reasons':result.get('reasons',[]),'pcm':preserved,
                    'hasNativeError':'error' in result or 'errorType' in result,
                    'requestedPipeBytes':capacity,'actualPipeBytes':result.get('pipeCapacityBytes'),
                    'spokenDelayReductionMs':result.get('spokenDelayReductionMs'),
                    'interiorUnderflows':len(result.get('interiorUnderflows',[])),
                    'timerMaxGapMs':result.get('timerMaxGapMs'),
                    'lateComplete':result.get('lateComplete'),'lateExpected':result.get('lateExpected'),
                    'requestedLevels':result.get('requestedReserveLevelsMs'),
                    'actualLevels':result.get('negotiatedReserveLevelsMs')}
                print(json.dumps({'completedCase':name,'status':result['status']}),flush=True)
        # The existing replay owns its private Pulse processes and retains its
        # exact old baseline/thresholds. Only its candidate subject SHA differs.
        replay=runpy.run_path(str(HERE/'air-reserve-replay.py'))
        args=argparse.Namespace(artifacts=output/'history-replay',
            baseline=ROOT/'tests/fixtures/reserve-replay-baseline/air_playout.py',
            candidate=HERE/'air_playout.candidate.py')
        replay_status=replay['main'](args)
        replay_result=json.loads((args.artifacts/'summary.json').read_text())
        report['historyReplay']={'exitCode':replay_status,'accepted':replay_result['accepted'],
                                  'comparison':replay_result.get('comparison')}
        permitted='Late spoken end-to-end delay did not decrease by at least 250 ms'
        baseline_valid=all(((c['exitCode']==0 and c['status']=='passed' and c['reasons']==[]) or
            (c['exitCode']==1 and c['status']=='failed' and c['reasons']==[permitted])) and
            not c['hasNativeError'] and
            c['actualPipeBytes']==c['requestedPipeBytes'] and
            c['pcm']['allNonzeroSamplesIdenticalInOrder'] for name,c in report['cases'].items()
            if name.endswith('-baseline'))
        candidate_pass=all(c['exitCode']==0 and c['status']=='passed' and c['reasons']==[] and
            not c['hasNativeError'] and
            c['actualPipeBytes']==c['requestedPipeBytes'] and
            c['pcm']['allNonzeroSamplesIdenticalInOrder'] for name,c in report['cases'].items()
            if name.endswith('-candidate'))
        small=report['cases']['small-pipe-baseline']
        report.update(completed=True,baselineComparisonsValid=baseline_valid,
            baselineSmallPipeDelayFailureReproduced=small['exitCode']==1 and small['reasons']==[permitted],
            allCandidateRecoveryCriteriaPassed=candidate_pass,
            accepted=bool(baseline_valid and candidate_pass and replay_status==0 and replay_result['accepted']))
    except BaseException as exc:
        report['errorType']=type(exc).__name__
        raise
    finally:
        signal.signal(signal.SIGTERM,oldterm)
        report['elapsedSeconds']=time.monotonic()-before
        store(output/'summary.json',report)
    print(json.dumps({'completed':report['completed'],'accepted':report['accepted'],
                     'baselineReproduced':report['baselineSmallPipeDelayFailureReproduced']}))
    return 0 if report['accepted'] else 1


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--artifacts',required=True,type=Path)
    raise SystemExit(main(parser.parse_args().artifacts))
