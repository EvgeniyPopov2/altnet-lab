"""Bind only a verified native transport ready record; run as the QA user."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import select
import stat

S=runpy.run_path(str(Path(__file__).with_name('air-owned-network-sidecar.py')))
require=S['require']


def bind(directory,pid,source,source_sha):
    uid=os.geteuid();directory=Path(directory);source=Path(source)
    ds=directory.lstat();require(stat.S_ISDIR(ds.st_mode) and ds.st_uid==uid and not(ds.st_mode&0o077))
    pidfd=os.pidfd_open(pid,0)
    try:
        poll=select.poll();poll.register(pidfd,select.POLLIN);require(not poll.poll(0))
        before=S['identity'](pid);require(before['uid']==uid)
        ready=directory/f'audio-trace-transport-{pid}.ready.json'
        fd=os.open(ready,os.O_RDONLY|os.O_NOFOLLOW)
        try:
            info=os.fstat(fd);require(stat.S_ISREG(info.st_mode) and info.st_uid==uid and not(info.st_mode&0o077) and info.st_size<=4096)
            parsed=json.loads(os.read(fd,4097))
        finally:os.close(fd)
        require(parsed.get('schema')=='altnet-audio-trace-ready-v1' and parsed.get('pid')==pid and parsed.get('role')=='transport')
        root=Path('/proc')/str(pid)
        argv=(root/'cmdline').read_bytes().split(b'\0');require(argv[-1]==b'');argv=[v.decode() for v in argv[:-1]]
        require(re.fullmatch(r'/usr/bin/python3(?:\.[0-9]{1,2})?',argv[0]) is not None)
        args=argv[1:]
        if args[:2]==['-I','-B']:args=args[2:]
        elif args[:1]==['-IB']:args=args[1:]
        else:raise ValueError('Native isolated argv required')
        require(args in ([str(source)],[str(source),'--contact-air'],[str(source),'--anonymous-air']))
        require(source.name=='voice_transport.py' and source.is_absolute())
        info=source.lstat();require(stat.S_ISREG(info.st_mode) and info.st_uid==0 and not(info.st_mode&0o022))
        require(S['digest'](source)==source_sha)
        raw=(root/'environ').read_bytes();require(len(raw)<=131072)
        env=dict(x.split(b'=',1) for x in raw.split(b'\0') if x)
        require(env.get(b'ALTNET_AIR_TRACE')==b'1' and env.get(b'ALTNET_AIR_DIAGNOSTICS')==os.fsencode(str(directory))
                and env.get(b'PULSE_SERVER',b'').startswith(b'unix:/'))
        require(type(parsed.get('originNs')) is int and before['startTicks']*10**9//os.sysconf('SC_CLK_TCK')<=parsed['originNs']+10**9//os.sysconf('SC_CLK_TCK'))
        require(not poll.poll(0) and S['identity'](pid)==before)
        return {**before,'sourcePath':str(source),'sourceSha256':source_sha,'diagnosticsDir':str(directory)}
    finally:os.close(pidfd)


if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('--pid',type=int,required=True);ap.add_argument('--diagnostics',required=True)
    ap.add_argument('--source',required=True);ap.add_argument('--source-sha256',required=True);ap.add_argument('--output',required=True)
    a=ap.parse_args();value=bind(a.diagnostics,a.pid,a.source,a.source_sha256)
    data=json.dumps(value,separators=(',',':')).encode()
    fd=os.open(a.output,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno())
    print(json.dumps({'bindingSha256':hashlib.sha256(data).hexdigest(),'bound':True}))
