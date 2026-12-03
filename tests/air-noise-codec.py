"""Full56 codec-level diagnostic; original RNNoise and acoustic criteria unchanged."""
from pathlib import Path
import argparse
import ast
import copy
import hashlib
import json
import os
import runpy
import time

import numpy as np

HERE=Path(__file__).resolve().parent
HARNESS_SHA='e03cb88ef2e1e3188d142527c01d9974791c4906bbc4bce87cd6621b142f4c33'
CEILING=30000
GAINS=(1,4,16)


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def pcm_sha(data):return hashlib.sha256(np.asarray(data,dtype='<i2').tobytes()).hexdigest()
def require(value,message):
    if not value:raise ValueError(message)


def actual_gain(pre,requested):
    require(type(requested) is int and requested in GAINS,'Unknown codec gain')
    require(pre.dtype==np.dtype('<i2') and pre.ndim==1 and len(pre)==36*48000,'Expected full independent PCM16 capture')
    peak=int(np.max(np.abs(pre.astype(np.int32))))
    require(peak<32767,'Original preOpus PCM already clips')
    # Offline oracle: future peak of the entire independent capture is known here.
    # Existing >30000 peaks remain unchanged; amplification never clips/trims them.
    gain=min(float(requested),max(1.,CEILING/max(1,peak)))
    return gain,peak


def filtered_capture(samples,mode,factory):
    mic=factory();out=bytearray()
    try:
        mic.configure(mode)
        for frame in samples.reshape(-1,960):
            raw=mic.process(frame.tobytes());require(len(raw)==1920,'Filter duration differs');out.extend(raw)
    finally:mic.reset()
    return np.frombuffer(out,'<i2').copy()


def encoded_capture(pre,gain,factory):
    codec=factory(speech_budget=True);out=bytearray();packet_bytes=0;packet_max=0;encoded_peak=0;decoder_clipped=0
    try:
        for frame in pre.reshape(-1,960):
            scaled=frame.astype(float)*gain
            require(bool(np.isfinite(scaled).all()) and float(np.max(np.abs(scaled)))<32767,'Amplified PCM would clip')
            pcm=np.rint(scaled).astype('<i2')
            require(int(np.max(np.abs(pcm.astype(np.int32))))<32767,'Rounded amplified PCM would clip')
            encoded_peak=max(encoded_peak,int(np.max(np.abs(pcm.astype(np.int32)))))
            packet=codec.encode(pcm.tobytes());packet_bytes+=len(packet);packet_max=max(packet_max,len(packet))
            decoded=codec.decode(packet);require(len(decoded)==1920,'Codec duration differs')
            native_decoded=np.frombuffer(decoded,'<i2')
            decoder_clipped+=int(np.count_nonzero((native_decoded>=32767)|(native_decoded<=-32768)))
            restored=np.rint(native_decoded.astype(float)/gain)
            require(bool(np.isfinite(restored).all()) and float(np.min(restored))>=-32768 and float(np.max(restored))<=32767,'Inverse gain is invalid')
            out.extend(restored.astype('<i2').tobytes())
    finally:codec.close()
    return np.frombuffer(out,'<i2').copy(),{'encodedPeakLsb':encoded_peak,'encodedPacketBytes':packet_bytes,
        'encodedPacketMaxBytes':packet_max,'encodedRecords20ms':1800,'gainTransitionsWithinCapture':0,
        'decodedClippedSamplesBeforeInverse':decoder_clipped}


def original_capture(samples,mode,native):
    codec=None;mic=None;pre=bytearray();out=bytearray()
    try:
        codec=native['Opus'](speech_budget=True);mic=native['MicrophoneFilter']();mic.configure(mode)
        for frame in samples.reshape(-1,960):
            raw=mic.process(frame.tobytes());pre.extend(raw);out.extend(codec.decode(codec.encode(raw)))
    finally:
        try:
            if mic is not None:mic.reset()
        finally:
            if codec is not None:codec.close()
    require(len(pre)==len(out)==len(samples)*2,'Original duration differs')
    return np.frombuffer(pre,'<i2').copy(),np.frombuffer(out,'<i2').copy()


class Renderer:
    def __init__(self,requested):self.requested=requested

    def __call__(self,samples,mode,native,report):
        proof=report['codecExperiment'];require(len(proof['renders'])<126,'Too many native renders')
        began=time.monotonic()
        pre=filtered_capture(samples,mode,native['MicrophoneFilter'])
        gain,peak=actual_gain(pre,self.requested)
        post,encoded=encoded_capture(pre,gain,native['Opus'])
        measured_seconds=time.monotonic()-began
        row={'mode':mode,'inputSha256':pcm_sha(samples),'preOpusSha256':pcm_sha(pre),
            'outputSha256':pcm_sha(post),'requestedGain':self.requested,'actualGain':gain,
            'preOpusPeakLsb':peak,'headroomLimited':gain<self.requested,
            'processingSecondsExcludingParity':measured_seconds,**encoded}
        proof['renders'].append(row)
        if self.requested==1:
            parity_began=time.monotonic()
            original_pre,original_post=original_capture(samples,mode,native)
            row['originalParitySeconds']=time.monotonic()-parity_began
            row['sameRunOriginalPreExact']=bool(np.array_equal(original_pre,pre))
            row['sameRunOriginalPostExact']=bool(np.array_equal(original_post,post))
            require(row['sameRunOriginalPreExact'] and row['sameRunOriginalPostExact'],'Buffered baseline differs from original interleaved capture')
            proof['sameRunOriginalExactRecords20ms']+=len(samples)//960
        report['nativeRenderCount']+=1
        return post,measured_seconds


def transform(source):
    """Only the nested render implementation is replaced; all acoustic logic identical."""
    require(hashlib.sha256(source.encode()).hexdigest()==HARNESS_SHA,'Frozen full56 harness differs')
    tree=ast.parse(source)
    functions=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='execute']
    require(len(functions)==1,'Ambiguous frozen execute')
    renders=[n for n in functions[0].body if isinstance(n,ast.FunctionDef) and n.name=='render']
    require(len(renders)==1 and [a.arg for a in renders[0].args.args]==['samples','mode'],'Ambiguous frozen render')
    renders[0].body=ast.parse('return _codec_stage_render(samples,mode,native,report)').body
    return ast.fix_missing_locations(tree)


def harness(renderer):
    path=HERE/'air-noise-offline.py';source=path.read_text(encoding='utf-8')
    tree=transform(source)
    scope={'__file__':str(path),'__name__':'altnet_codec_fixture','_codec_stage_render':renderer}
    exec(compile(tree,str(path),'exec'),scope)
    return scope


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('native','probe','speech-dir','keyboards-dir','output'):parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--gain',type=int,choices=GAINS,required=True);parser.add_argument('--execute',action='store_true');args=parser.parse_args()
    args.corpus='recorded';fixture=harness(Renderer(args.gain));manifest,report=fixture['prepare'](args)
    report['codecExperiment']={'requestedGain':args.gain,'renders':[],'sameRunOriginalExactRecords20ms':0,
        'driverSha256':sha(__file__),'harnessSourceSha256':HARNESS_SHA,'criteriaUnchanged':True,
        'filterChanged':False,'sourceAmplitudeChanged':False,'offlineOracleNotRealtimeAgc':True,
        'gainRule':'min(requested,max(1,30000/maxAbs(full36sPreOpus))); constant per independent capture; inverse after decode',
        'codecBudgetChanged':False,'oneVariable':'codec input level','historicalFailuresResolved':False}
    if not args.execute:
        print(json.dumps({'status':'prepared-not-executed','gain':args.gain,'casesExpected':56}));return
    require(not args.output.exists(),'New output directory required');os.umask(0o077);args.output.mkdir(mode=0o700)
    try:
        fixture['execute'](args,manifest,report)
        rows=report['codecExperiment']['renders']
        require(len(rows)==126 and len(report['cases'])==56,'Incomplete full56 capture')
        if args.gain==1:require(report['codecExperiment']['sameRunOriginalExactRecords20ms']==226800,'Missing original parity')
    except Exception as error:
        report.update(status='failed-or-inconclusive',passed=False,failureClass=type(error).__name__);raise
    finally:
        with (args.output/'result.json').open('x',encoding='utf-8',newline='\n') as stream:
            json.dump(report,stream,separators=(',',':'),allow_nan=False);stream.write('\n')
    print(json.dumps({'status':report['status'],'passed':report['passed'],'gain':args.gain,'cases':len(report['cases'])}))
    if not report['passed']:raise SystemExit(1)


if __name__=='__main__':main()
