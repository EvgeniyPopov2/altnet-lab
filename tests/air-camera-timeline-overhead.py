"""Только RAM numeric hooks; не запускает codec, Pulse, sockets или VM."""
import argparse
import hashlib
import json
import platform
import sys
import time
from pathlib import Path
from types import ModuleType

HERE=Path(__file__).resolve().parent


def measure():
    path=HERE.parent/'browser/tor-browser/linux/air_audio_trace.py'
    module=ModuleType('camera_benchmark')
    exec(compile(path.read_bytes(),str(path),'exec'),module.__dict__)
    began=time.process_time_ns()
    arena=module.CameraTimeline('transport',time.monotonic_ns())
    allocation=time.process_time_ns()-began
    epoch=arena.stream('synthetic',1)
    count=60000
    cpu=time.process_time_ns();wall=time.perf_counter_ns()
    for i in range(count):arena.point('firstWrite',epoch,i,1800,12000,8,2)
    cpu=time.process_time_ns()-cpu;wall=time.perf_counter_ns()-wall
    dump_cpu=time.process_time_ns()
    raw=json.dumps(arena.report(),separators=(',',':'),allow_nan=False).encode()
    dump_cpu=time.process_time_ns()-dump_cpu
    # Это предварительный budget диагностики, не media quality verdict.
    return {'schema':'altnet-camera-overhead-prototype-v1','system':platform.system(),
        'python':platform.python_version(),'sourceSha256':hashlib.sha256(path.read_bytes()).hexdigest(),
        'events':count,'rawArenaBytes':len(arena.rows)*8,'allocationCpuNs':allocation,
        'recordLoopCpuNs':cpu,'recordLoopWallNs':wall,'cpuNsPerEventIncludingLoop':cpu/count,
        'hookTotalWallNs':arena.cost_ns,'hookMaxWallNs':arena.max_cost_ns,
        'serializedBytes':len(raw),'serializationCpuNs':dump_cpu,'diskWritesInsideLoop':0,
        'parentAndOneCaptureRawBytes':(98304+32768)*80,
        'example170s30fps17eventsPerFrame':86700,'parentRemainingRowsInExample':11604,
        '240sAtSameWorstRateWouldOverflow':True,'overflowMustInvalidate':True,
        'localCpuBudget20usPerEventMet':cpu/count<=20000,
        'linuxRuntimeVerified':False,'nativeOrWanAccepted':False}


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output');args=parser.parse_args()
    result=measure()
    if args.output:
        with Path(args.output).open('x',encoding='utf-8') as f:json.dump(result,f,indent=2);f.write('\n')
    print(json.dumps(result,separators=(',',':')))
    raise SystemExit(0 if result['localCpuBudget20usPerEventMet'] else 1)
