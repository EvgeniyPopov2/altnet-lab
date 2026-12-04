#!/usr/bin/env python3
"""Checkpoint только процессов частного QA-звонка; не изменяет настройки узла.

CLI: python3 -IB air-audio-trace-collect.py DIRECTORY NEW_OUTPUT
Новый OUTPUT создаётся внутри уже существующего owned0700 каталога.
Сигнал не считается подтверждением: ждём новый durable serial и cost-index.
Погибший player мог потерять RAM после последнего serial; это явно неполный tail.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import stat
import runpy
import time

BASE = "/opt/altnet-browser/Browser/altnet-linux/"
SOURCE_SHA = {
    "transport": "190ecad2237d4cedbc4d3949c3aa62042b72393c73a5eac8b55b44963a4a3dec",
    "player": "4a1af36d811b8414e6d77ef9698cef867b63a5f4755c4316e4e21e5a471fd8b6",
    "capture": '1341f5706f73e4ce9ca027ab60362d3d65e761d8c5162c46f17f6d7756b94e36',
}
STAGES = {"capture":1,"encode":2,"send":3,"drain":4,"receive":5,"decode":6,
    "queued":7,"dequeued":8,"pipe":9,"drop":10,"link":11,"pacing":12,
    "loop":13,"header":14,"payload":15,"unlink":16,"record":20,"write":21,
    "underflow":22,"started":23,"attributes":24,"resize":25,"shorten":26,
    "iterate":27,"checkpoint":30}
VALUE_LENGTH = {1:1,2:1,3:3,4:0,5:2,6:1,7:3,8:2,9:3,10:1,11:4,12:2,
    13:0,14:0,15:1,16:0,20:8,21:2,22:14,23:14,24:14,25:14,26:2,27:3,30:0}
NAME = re.compile(r"audio-trace-(transport|player|capture)-([1-9][0-9]{0,9})\.(ready|checkpoints|[0-9]{4})\.json\Z")
MAX_FILES, MAX_BYTES, MAX_TOTAL = 256, 16*1024*1024, 96*1024*1024
CAMERA_SOURCE_SHA = {'air_capture.py': '1341f5706f73e4ce9ca027ab60362d3d65e761d8c5162c46f17f6d7756b94e36', 'air_tracks.py': '3dc0f4c0ac781bb8535f47683c5a4ee561295e76ebcefabfafd1f8f72793d02b', 'air_audio_trace.py': '42f91e9204e213941e2f295b26a0c20f768a51c4a5be78c80fc626055d334734', 'contact_air.py': '7f76dc56a602b86ab4bda6e77b998b035467c3f34c69e68162b49a9213bc45a7'}
STARTUP_OVERLAY_SHA = {'air_tracks.py': '3dc0f4c0ac781bb8535f47683c5a4ee561295e76ebcefabfafd1f8f72793d02b', 'contact_air.py': '7f76dc56a602b86ab4bda6e77b998b035467c3f34c69e68162b49a9213bc45a7', 'air_audio_trace.py': '42f91e9204e213941e2f295b26a0c20f768a51c4a5be78c80fc626055d334734'}


def require(condition):
    if not condition:
        raise ValueError("Invalid private audio trace")


def integer(value, low=0, high=2**64-1):
    return type(value) is int and low <= value <= high


def private_directory(path):
    require(os.path.isabs(str(path)))
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    info = os.fstat(fd)
    if not (stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid()
            and stat.S_IMODE(info.st_mode) == 0o700):
        os.close(fd)
        raise ValueError("Invalid private audio trace directory")
    return fd


def read_json(fd, name):
    file = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    try:
        before = os.fstat(file)
        require(stat.S_ISREG(before.st_mode) and before.st_uid == os.geteuid()
            and before.st_nlink == 1 and stat.S_IMODE(before.st_mode) == 0o600
            and 0 < before.st_size <= MAX_BYTES)
        with os.fdopen(file, "rb", closefd=False) as stream:
            raw = stream.read(MAX_BYTES+1)
        after = os.fstat(file)
        require((before.st_size,before.st_mtime_ns,before.st_ino) ==
            (after.st_size,after.st_mtime_ns,after.st_ino) and len(raw)==before.st_size)
        def pairs(items):
            result={}
            for key,value in items:
                require(key not in result);result[key]=value
            return result
        return json.loads(raw, object_pairs_hook=pairs), len(raw)
    finally:
        os.close(file)


def checkpoint_rows(value):
    require(type(value) is list and len(value)<=16)
    last=0
    for row in value:
        require(type(row) is list and len(row)==4 and integer(row[0],last+1,16)
            and integer(row[1]) and integer(row[2],row[1]) and integer(row[3],0,1))
        last=row[0]


def counters(value):
    require(type(value) is list and len(value)<=len(STAGES)*65)
    seen=set()
    for row in value:
        require(type(row) is list and len(row)==3 and type(row[0]) is int
            and row[0] in STAGES.values() and integer(row[1],0,64) and integer(row[2]))
        key=tuple(row[:2]);require(key not in seen);seen.add(key)


def camera_timeline(value, role, origin, through):
    keys = {'schema','originNs','role','limit','columns','durationLimitNs','firstNs','lastNs',
        'rows','streams','dropped','errors','expired','streamOverflow','calls','hookTotalNs',
        'hookMaxNs','rawArrayBytes','complete','accepted'}
    limits = {'transport':98304, 'capture':32768}
    codes = {1,2,3,4,5,10,11,20,21,22,23,24,25,26,27,28,29,30,40,41,42,43,44,45,46,47}
    require(type(value) is dict and set(value)==keys and role in limits
        and value['schema']=='altnet-camera-timeline-v1' and value['role']==role
        and value['originNs']==origin and value['limit']==limits[role]
        and value['columns']==10 and value['durationLimitNs']==420_000_000_000
        and value['rawArrayBytes']==limits[role]*80 and value['accepted'] is False
        and type(value['complete']) is bool)
    for key in ('firstNs','lastNs','dropped','errors','expired','streamOverflow','calls','hookTotalNs','hookMaxNs'):
        require(integer(value[key]))
    require(integer(value['streams'],0,32) and type(value['rows']) is list
        and len(value['rows'])<=limits[role] and value['calls']>=len(value['rows']))
    previous=origin
    for row in value['rows']:
        require(type(row) is list and len(row)==10 and all(type(v) is int for v in row)
            and integer(row[0]+origin,previous,through) and row[1] in codes
            and integer(row[2],1,value['streams']) and integer(row[3],-1,0xffffffff)
            and integer(row[4],0,98304) and all(integer(v,-1,1_000_000_000) for v in row[5:]))
        previous=row[0]+origin
    if value['rows']:
        require(integer(value['firstNs'],origin,through) and integer(value['lastNs'],value['firstNs'],through)
            and value['lastNs']==previous and value['lastNs']-value['firstNs']<=420_000_000_000)
    require(value['complete']==(bool(value['rows']) and not any(value[k]
        for k in ('dropped','errors','expired','streamOverflow'))))
    return value


def camera_coverage(reports):
    required={'capture':(1,2,3,4), 'transport':(10,11,24,47,25,26,40,41,42,43,44,45)}
    counts={role:{code:0 for code in codes} for role,codes in required.items()}
    single_target=True
    # Только последний накопительный camera arena каждого процесса, без double-count checkpoint.
    latest={}
    for report in reports:
        if 'cameraTimeline' not in report:continue
        key=(report['role'],report['pid'])
        if key not in latest or report['serial']>latest[key]['serial']:latest[key]=report
    for report in latest.values():
        camera=report['cameraTimeline'];role=camera['role']
        for row in camera['rows']:
            if row[1] in counts[role]:counts[role][row[1]]+=1
            if row[1]==11 and row[7]!=1:single_target=False
    return {'stageCounts':{r:[[c,n] for c,n in values.items()] for r,values in counts.items()},
        'singleOutgoingTarget':single_target,
        'complete':single_target and all(n>=3 for values in counts.values() for n in values.values())}


def validate(name, value, ready=None):
    match=NAME.fullmatch(name);require(match is not None and type(value) is dict)
    role,pid,kind=match.group(1),int(match.group(2)),match.group(3)
    require(value.get('pid')==pid and type(value.get('pid')) is int)
    if kind=='ready':
        require(set(value)=={'schema','pid','role','originNs','epochNs'}
            and value['schema']=='altnet-audio-trace-ready-v1' and value['role']==role
            and integer(value['originNs'],1) and integer(value['epochNs'],1))
        return value
    require(ready is not None)
    if kind=='checkpoints':
        require(set(value)=={'schema','pid','checkpoints','checkpointLimit','indexWriteCostIncluded'}
            and value['schema']=='altnet-audio-trace-checkpoints-v1'
            and value['checkpointLimit']==16 and value['indexWriteCostIncluded'] is False)
        checkpoint_rows(value['checkpoints'])
        return value
    keys={'schema','role','pid','originNs','epochNs','throughNs','serial','events','counts','stages',
        'windowStartNs','windowEndNs','previousCounts','dropped','flowOverflow','windowFlowOverflow',
        'errors','expired','checkpoints','limit','checkpointLimit'}
    if role=='transport':
        require('startupProbe' in value)
        runpy.run_path(str(Path(__file__).with_name('external-air-startup.py')))['startup_trace'](value['startupProbe'],value.get('throughNs',0))
        keys.add('startupProbe')
    if 'cameraTimeline' in value:
        keys.add('cameraTimeline')
        camera_timeline(value['cameraTimeline'],role,ready['originNs'],value.get('throughNs',0))
    elif role=='capture':
        require(False)
    require(set(value)==keys and value['schema']=='altnet-audio-trace-v1'
        and value['role']==role and integer(value['serial'],1,16) and value['serial']==int(kind)
        and value['originNs']==ready['originNs'] and value['epochNs']==ready['epochNs']
        and integer(value['windowStartNs'],ready['originNs'])
        and integer(value['windowEndNs'],value['windowStartNs'])
        and integer(value['throughNs']) and value['windowEndNs']==value['throughNs']
        and type(value['stages']) is dict and value['stages']==STAGES
        and all(type(v) is int for v in value['stages'].values())
        and type(value['expired']) is bool and type(value['limit']) is int
        and (value['limit']==8192 or (value['limit']==32768 and role=='transport' and 'cameraTimeline' in value))
        and value['checkpointLimit']==16)
    for key in ('dropped','flowOverflow','windowFlowOverflow','errors'):require(integer(value[key]))
    counters(value['counts']);counters(value['previousCounts']);checkpoint_rows(value['checkpoints'])
    require(type(value['events']) is list and len(value['events'])<=value['limit'])
    previous=value['originNs']
    for row in value['events']:
        require(type(row) is list and len(row)>=6 and type(row[1]) is int and row[1] in VALUE_LENGTH)
        require(len(row)==6+VALUE_LENGTH[row[1]] and integer(row[0],previous,value['throughNs'])
            and integer(row[2],0,64) and integer(row[3],1) and integer(row[4]) and integer(row[5]))
        require(all(type(v) in (int,float,bool) and math.isfinite(v) and abs(v)<=2**64 for v in row[6:]))
        previous=row[0]
    return value


def inventory(fd):
    names=[]
    with os.scandir(fd) as entries:
        for count,entry in enumerate(entries):
            require(count<8192)
            if entry.name.startswith('audio-trace-') and entry.name.endswith('.json'):
                require(NAME.fullmatch(entry.name) is not None)
                names.append(entry.name);require(len(names)<=MAX_FILES)
    raw={};total=0
    for name in sorted(names):
        value,size=read_json(fd,name);total+=size;require(total<=MAX_TOTAL);raw[name]=value
    result={}
    for name,value in raw.items():
        if name.endswith('.ready.json'):result[name]=validate(name,value)
    for name,value in raw.items():
        if not name.endswith('.ready.json'):
            match=NAME.fullmatch(name)
            key=f'audio-trace-{match.group(1)}-{match.group(2)}.ready.json'
            result[name]=validate(name,value,result.get(key))
    return result


def approved_argv(argv, role):
    if not argv or not re.fullmatch(r'/usr/bin/python3(?:\.[0-9]{1,2})?',argv[0]):return False
    args=argv[1:]
    if args[:2]==['-I','-B']:args=args[2:]
    elif args[:1]==['-IB']:args=args[1:]
    else:return False
    if role=='capture':
        if len(args)!=2 or args[0]!=BASE+'air_capture.py' or len(args[1])>4096:return False
        try: settings=json.loads(args[1])
        except (ValueError,TypeError):return False
        return (type(settings) is list and len(settings)==10
            and settings[0]==[1280,720,30] and settings[1]=='video4linux2'
            and type(settings[2]) is str and re.fullmatch(r'/dev/video[0-9]{1,3}',settings[2]) is not None
            and settings[3]=={} and settings[4]==98304
            and type(settings[5]) is list and len(settings[5])==5
            and all(type(m) is list and len(m)==4 and all(integer(v,1,1_000_000_000) for v in m) for m in settings[5])
            and all(v is False for v in settings[6:9])
            and integer(settings[9],0,4))
    if role=='transport':
        return args in ([BASE+'voice_transport.py'],[BASE+'voice_transport.py','--contact-air'],
            [BASE+'voice_transport.py','--anonymous-air'])
    if role!='player':return False
    if len(args)==3 and args[1]=='--feedback':args=[args[0],args[2]]
    return (len(args)==2 and args[0]==BASE+'air_playout.py'
        and re.fullmatch(r'[A-Za-z0-9_.-]{1,255}',args[1]) is not None
        and not args[1].isdecimal() and not args[1].startswith('-'))


def process_matches(ready, directory):
    """pidfd открывается вызывающим раньше этого чтения /proc."""
    root=Path('/proc')/str(ready['pid'])
    require(root.stat().st_uid==os.geteuid())
    status=(root/'status').read_text()
    uids=re.search(r'^Uid:\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*$',status,re.M)
    require(uids is not None and all(int(v)==os.geteuid() for v in uids.groups()))
    raw=(root/'cmdline').read_bytes();require(len(raw)<=8192 and raw.endswith(b'\0'))
    argv=[v.decode('utf-8') for v in raw[:-1].split(b'\0')]
    require(approved_argv(argv,ready['role']))
    executable=os.readlink(root/'exe')
    require(re.fullmatch(r'/usr/bin/python3(?:\.[0-9]{1,2})?',executable) is not None)
    raw=(root/'environ').read_bytes();require(len(raw)<=131072)
    environment={}
    for pair in raw.split(b'\0'):
        if not pair:continue
        key,separator,value=pair.partition(b'=');require(bool(separator) and key not in environment)
        environment[key]=value
    require(environment.get(b'ALTNET_AIR_TRACE')==b'1'
        and environment.get(b'ALTNET_AIR_DIAGNOSTICS')==os.fsencode(str(directory))
        and environment.get(b'PULSE_SERVER',b'').startswith(b'unix:/'))
    ticks=int((root/'stat').read_text().rpartition(')')[2].split()[19])
    hz=os.sysconf('SC_CLK_TCK')
    require(ticks*1_000_000_000//hz <= ready['originNs']+1_000_000_000//hz)
    script=Path(BASE+{'transport':'voice_transport.py','player':'air_playout.py','capture':'air_capture.py'}[ready['role']])
    info=script.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid==0 and not info.st_mode&0o022)
    require(hashlib.sha256(script.read_bytes()).hexdigest()==SOURCE_SHA[ready['role']])
    require(environment.get(b'ALTNET_AIR_CAMERA_TRACE')==b'1')
    for name,digest in CAMERA_SOURCE_SHA.items():
        module=Path(BASE+name);info=module.lstat()
        if name in STARTUP_OVERLAY_SHA:
            require(stat.S_ISREG(info.st_mode) and info.st_uid==0 and stat.S_IMODE(info.st_mode)==0o444 and info.st_nlink==1)
            mounts=[r.split() for r in Path("/proc/self/mountinfo").read_text().splitlines()]
            require(any(r[4]==str(module) and "ro" in r[5].split(",") for r in mounts))
            require(environment.get(b"ALTNET_AIR_STARTUP_TRACE")==b"1")
        else:
            require(stat.S_ISREG(info.st_mode) and info.st_uid==0 and not info.st_mode&0o022)
        require(hashlib.sha256(module.read_bytes()).hexdigest()==digest)


def sequence(data, stem):
    return max((int(NAME.fullmatch(n).group(3)) for n in data
        if n.startswith(stem+'.') and NAME.fullmatch(n).group(3).isdecimal()),default=0)


def confirmed_serial(fd, stem, previous, ready):
    # Poll только маленького cost-index, а не всех предыдущих окон с событиями.
    name=stem+'.checkpoints.json'
    try:
        value,_=read_json(fd,name)
    except FileNotFoundError:
        return None
    index=validate(name,value,ready)['checkpoints']
    candidates=[c[0] for c in index if c[0]>previous and c[3]==1]
    if not candidates:return None
    serial=max(candidates)
    name=f'{stem}.{serial:04d}.json'
    try:
        value,_=read_json(fd,name)
    except FileNotFoundError:
        return None
    validate(name,value,ready)
    return serial


def write_output(fd,name,value):
    file=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
    with os.fdopen(file,'w',encoding='utf-8') as stream:
        json.dump(value,stream,separators=(',',':'),allow_nan=False)
        stream.flush();os.fsync(stream.fileno())


def collect(directory, output):
    directory,output=Path(directory),Path(output)
    require(directory.is_absolute() and output.is_absolute())
    source=private_directory(directory);parent=None;destination=None
    report={'schema':'altnet-audio-trace-collection-v1','processes':[],
        'complete':False,'copied':0,'rawMediaCollected':False,'maximumWaitSeconds':4}
    try:
        parent=private_directory(output.parent)
        os.mkdir(output.name,0o700,dir_fd=parent)
        destination=private_directory(output)
        before=inventory(source)
        ready=[(name,value) for name,value in before.items() if name.endswith('.ready.json')]
        require(0<len(ready)<=32)
        pending=[]
        deadline=time.monotonic()+4
        for name,value in ready:
            stem=name.removesuffix('.ready.json')
            row={'pid':value['pid'],'role':value['role'],'beforeSerial':sequence(before,stem),
                'signaled':False,'checkpointConfirmed':False,'incompleteTail':True}
            report['processes'].append(row)
            if row['beforeSerial']>=16:
                row['state']='checkpoint-quota';continue
            pidfd=None
            try:
                require(time.monotonic()<deadline)
                pidfd=os.pidfd_open(value['pid'],0)
                process_matches(value,directory)
                require(time.monotonic()<deadline)
                signal.pidfd_send_signal(pidfd,signal.SIGUSR2,None,0)
                row.update(signaled=True,state='waiting')
                pending.append((stem,row,value))
            except (FileNotFoundError,ProcessLookupError):row['state']='exited-unflushed-tail'
            except (OSError,ValueError,AttributeError,UnicodeError):row['state']='identity-not-confirmed'
            finally:
                if pidfd is not None:os.close(pidfd)
        while pending and time.monotonic()<deadline:
            for stem,row,value in list(pending):
                if time.monotonic()>=deadline:break
                serial=confirmed_serial(source,stem,row['beforeSerial'],value)
                if serial is not None:
                    row.update(afterSerial=serial,checkpointConfirmed=True,incompleteTail=False,state='checkpoint-saved')
                    pending.remove((stem,row,value))
            if pending:time.sleep(min(.05,max(0,deadline-time.monotonic())))
        for _,row,_ in pending:row['state']='checkpoint-timeout'
        after=inventory(source)
        known={name for name,_ in ready}
        for name,value in after.items():
            if name.endswith('.ready.json') and name not in known:
                report['processes'].append({'pid':value['pid'],'role':value['role'],
                    'state':'created-during-collection','signaled':False,'checkpointConfirmed':False,'incompleteTail':True})
        loss=[]
        for name,value in after.items():
            if value['schema']=='altnet-audio-trace-v1' and any(value[k] for k in ('dropped','errors','flowOverflow','expired')):
                loss.append(name)
            if 'cameraTimeline' in value and not value['cameraTimeline']['complete']:
                loss.append(name)
            write_output(destination,name,value);report['copied']+=1
        report['windowsWithLoss']=loss
        camera_roles={value['role'] for value in after.values() if 'cameraTimeline' in value and value['cameraTimeline']['complete']}
        report['cameraRolesComplete']=camera_roles=={'transport','capture'}
        report['cameraCoverage']=camera_coverage(after.values())
        report['cameraCoverageComplete']=report['cameraCoverage']['complete']
        probes=[v['startupProbe'] for v in after.values() if 'startupProbe' in v]
        report['startupComplete']=bool(probes) and all(v.get('earlyAudioTraceInitialized') is True and not any(v.get(k,1) for k in ('dropped','expired','errors')) and any(r[3]==1 and r[4]==0 for r in v.get('rows',[])) for v in probes)
        report['startupCheckpointCount']=len(probes)
        report['accepted']=False
        report['complete']=all(row['checkpointConfirmed'] for row in report['processes']) and not loss and report['cameraRolesComplete'] and report['cameraCoverageComplete']
    except Exception as error:
        report['failureClass']=type(error).__name__
    finally:
        try:
            if destination is not None:
                write_output(destination,'collection.json',report)
                os.fsync(destination)
        finally:
            if destination is not None:os.close(destination)
            if parent is not None:os.close(parent)
            os.close(source)
    return report


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory');parser.add_argument('output')
    args=parser.parse_args(argv)
    try:
        report=collect(args.directory,args.output)
    except Exception as error:
        report={'complete':False,'failureClass':type(error).__name__}
    print(json.dumps(report,separators=(',',':'),allow_nan=False))
    return 0 if report.get('complete') else 1


if __name__=='__main__':
    raise SystemExit(main())
