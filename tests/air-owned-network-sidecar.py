"""Read-only Linux voice socket diagnostic: existing inode marker -> NETLINK.

No ptrace, fd duplication, socket options, network changes, payload or addresses
in output. Only an explicitly bound test process and its active voice markers.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import select
import signal
import socket
import stat
import struct
import time

FIELDS=(('rtoUs',8,'I'),('unackedPackets',24,'I'),('retransmittingPackets',36,'I'),
 ('rttUs',68,'I'),('rttVariationUs',72,'I'),('congestionWindowPackets',80,'I'),
 ('totalRetransmissions',100,'I'),('bytesAcked',120,'Q'),('bytesReceived',128,'Q'),
 ('notSentBytes',144,'I'),('bytesSent',200,'Q'),('bytesRetransmitted',208,'Q'))
COLUMNS=['monotonicNs','flow','state','kernelOutqBytes','kernelReceiveQueueBytes',*[f[0] for f in FIELDS]]
INTERVAL=.2
MAX_ROWS=4804


def require(ok):
    if not ok:raise ValueError('Diagnostic binding or data invalid')


def digest(path):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    try:
        s=os.fstat(fd);require(stat.S_ISREG(s.st_mode) and s.st_size<=16*1024*1024)
        h=hashlib.sha256()
        while chunk:=os.read(fd,65536):h.update(chunk)
        after=os.fstat(fd)
        require(all(getattr(after,k)==getattr(s,k) for k in
            ('st_dev','st_ino','st_mode','st_uid','st_gid','st_size','st_mtime_ns','st_ctime_ns')))
        return h.hexdigest()
    finally:os.close(fd)


def identity(pid):
    p=Path('/proc')/str(pid)
    data=(p/'stat').read_text();tail=data[data.rfind(')')+2:].split()
    exe=(p/'exe').stat()
    argv=(p/'cmdline').read_bytes();require(0<len(argv)<=8192)
    return {'pid':pid,'startTicks':int(tail[19]),'uid':p.stat().st_uid,
        'exeDev':exe.st_dev,'exeInode':exe.st_ino,'argvSha256':hashlib.sha256(argv).hexdigest(),
        'netns':(p/'ns/net').stat().st_ino,
        'bootId':Path('/proc/sys/kernel/random/boot_id').read_text().strip()}


def source_identity(path):
    s=Path(path).lstat();require(stat.S_ISREG(s.st_mode))
    return (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns)


def owned_markers(binding):
    directory=Path(binding['diagnosticsDir']);s=directory.lstat()
    require(stat.S_ISDIR(s.st_mode) and s.st_uid==binding['uid'] and not(s.st_mode&0o077))
    entries=list(directory.iterdir());require(len(entries)<=512)
    fds=list((Path('/proc')/str(binding['pid'])/'fd').iterdir());require(len(fds)<=256)
    own=set()
    for fd in fds:
        try:link=os.readlink(fd)
        except FileNotFoundError:continue
        m=re.fullmatch(r'socket:\[(\d+)\]',link)
        if m:own.add(int(m[1]))
    found={}
    for path in entries:
        if not re.fullmatch(r'[1-9][0-9]{0,19}',path.name):continue
        try:info=path.lstat()
        except FileNotFoundError:continue
        require(stat.S_ISREG(info.st_mode) and info.st_uid==binding['uid'] and info.st_size==0 and not(info.st_mode&0o077))
        inode=int(path.name)
        if inode in own:found[inode]=(info.st_dev,info.st_ino,info.st_mtime_ns)
    require(len(found)<=4)
    return found


def decode_message(data):
    require(len(data)>=72)
    family,state=data[:2]
    require(family in (2,10)) # Linux UAPI values, independent of host test platform.
    expires,recvq,outq,uid,inode=struct.unpack_from('=IIIII',data,52)
    raw=None;offset=72
    while offset<len(data):
        require(offset+4<=len(data))
        length,kind=struct.unpack_from('=HH',data,offset)
        require(length>=4 and offset+length<=len(data))
        if kind==2:require(raw is None);raw=data[offset+4:offset+length]
        offset+=(length+3)&~3
    require(offset==len(data))
    # Private in-memory identifier only; never included in the exported row.
    return {'family':family,'state':state,'id':data[4:52],'uid':uid,'inode':inode,
        'outq':outq,'recvq':recvq,'raw':raw}


class Diag:
    def __init__(self):self.seq=0;self.resolve_count=0;self.exact_count=0

    def query(self,family,sockid=None):
        self.seq+=1;dump=sockid is None
        sockid=sockid or bytes(40)+b'\xff'*8
        require(len(sockid)==48)
        request=struct.pack('=BBBBI',family,socket.IPPROTO_TCP,2,0,1<<1)+sockid
        # A fresh netlink socket bounds stale replies after timeout/error.
        with socket.socket(socket.AF_NETLINK,socket.SOCK_RAW,4) as nl:
            nl.bind((0,0));nl.settimeout(.12)
            header=struct.pack('=IHHII',16+len(request),20,1|(0x300 if dump else 0),self.seq,0)
            nl.sendto(header+request,(0,0));rows=[];total=0
            deadline=time.monotonic()+.12
            while True:
                remaining=deadline-time.monotonic();require(remaining>0);nl.settimeout(remaining)
                data,anc,flags,peer=nl.recvmsg(65536)
                require(peer[0]==0 and not(flags&socket.MSG_TRUNC))
                total+=len(data);require(total<=1024*1024)
                offset=0
                while offset<len(data):
                    require(offset+16<=len(data))
                    n,kind,flags,seq,pid=struct.unpack_from('=IHHII',data,offset)
                    require(n>=16 and offset+n<=len(data) and seq==self.seq and not(flags&0x10))
                    payload=data[offset+16:offset+n];offset+=(n+3)&~3
                    if kind==3:
                        require(not payload or len(payload)>=4 and struct.unpack_from('=i',payload)[0]==0)
                        return rows
                    if kind==2:
                        require(len(payload)>=4);error=struct.unpack_from('=i',payload)[0]
                        if error:raise OSError(-error,'Netlink diagnostic unavailable')
                        return rows
                    require(kind==20 and len(rows)<512)
                    rows.append(decode_message(payload))
                require(offset==len(data))
                if not dump:return rows

    def resolve(self,inode,uid):
        require(self.resolve_count<16);self.resolve_count+=1
        # Native voice uses IPv6. Initial bounded resolution discards all
        # nonmatching rows. Subsequent requests use only this socket's cookie.
        matches=[r for r in self.query(socket.AF_INET6) if r['inode']==inode and r['uid']==uid]
        require(len(matches)==1)
        return matches[0]['id']

    def sample(self,inode,uid,sockid):
        self.exact_count+=1
        matches=self.query(socket.AF_INET6,sockid)
        require(len(matches)==1)
        row=matches[0]
        require(row['inode']==inode and row['uid']==uid and row['id']==sockid and row['state']==1)
        raw=row['raw'];require(type(raw) is bytes and 216<=len(raw)<=512)
        values=[struct.unpack_from('='+kind,raw,offset)[0] for _,offset,kind in FIELDS]
        require(all(0<=v<2**63 for v in values))
        return [row['state'],row['outq'],row['recvq'],*values]


def observe(binding,duration,stop=None):
    require(platform.system()=='Linux' and platform.machine()=='x86_64')
    require(type(duration) in (int,float) and 0<duration<=240)
    expected={k:binding[k] for k in ('pid','startTicks','uid','exeDev','exeInode','argvSha256','bootId','netns')}
    require(identity(binding['pid'])==expected)
    require(binding['netns']==os.stat('/proc/self/ns/net').st_ino)
    require(digest(binding['sourcePath'])==binding['sourceSha256'])
    original_source=source_identity(binding['sourcePath'])
    ownpid=os.pidfd_open(binding['pid'],0);poller=select.poll();poller.register(ownpid,select.POLLIN)
    diag=Diag();cache={};flow_ids={};rows=[];errors=[];costs=[];first=time.monotonic_ns();last=first;reason='duration'
    try:
        while (time.monotonic_ns()-first)/1e9<duration:
            if stop is not None and stop():reason='requested';break
            begin=time.monotonic_ns()
            if poller.poll(0):reason='target-exit';break
            try:
                require(identity(binding['pid'])==expected and source_identity(binding['sourcePath'])==original_source)
                markers=owned_markers(binding)
                for inode in list(cache):
                    if inode not in markers:cache.pop(inode)
                for inode,marker in markers.items():
                    if inode not in cache or cache[inode][0]!=marker:
                        require(len(flow_ids)<16)
                        sockid=diag.resolve(inode,binding['uid']);flow=len(flow_ids)+1
                        flow_ids[flow]=1 # authenticated current voice, no video inference
                        cache[inode]=(marker,sockid,flow)
                    marker,sockid,flow=cache[inode]
                    values=diag.sample(inode,binding['uid'],sockid)
                    # Revoke any sample racing teardown, marker replacement, or PID change.
                    require(not poller.poll(0) and identity(binding['pid'])==expected
                            and owned_markers(binding).get(inode)==marker)
                    require(len(rows)<MAX_ROWS)
                    rows.append([begin,flow,*values]);last=begin
            except (OSError,ValueError,KeyError,struct.error):
                if len(errors)>=128:reason='error-bound';break
                errors.append([begin,1])
            costs.append(time.monotonic_ns()-begin)
            # Minimum interval, no catch-up burst.
            time.sleep(max(0,INTERVAL-(time.monotonic_ns()-begin)/1e9))
    finally:os.close(ownpid)
    return {'schema':'altnet-owned-voice-netlink-v1','columns':COLUMNS,'rows':rows,
        'flows':[[k,v] for k,v in flow_ids.items()],'errors':errors,'sampleIntervalNs':200000000,
        'durationLimitSeconds':240,'firstNs':first,'lastNs':last,'resolveQueries':diag.resolve_count,
        'exactQueries':diag.exact_count,'sampleCostMaxNs':max(costs,default=0),'sampleCostTotalNs':sum(costs),
        'socketDuplicated':False,'ptraceUsed':False,'networkChanged':False,'addressesRetained':False,
        'cameraClassified':False,'productAccepted':False,'complete':len(rows)>=3 and not errors,
        'endReason':reason,'elapsedNs':time.monotonic_ns()-first,'fullCallCoverageClaimed':False}


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--binding',required=True);ap.add_argument('--binding-sha256',required=True)
    ap.add_argument('--output',required=True);ap.add_argument('--seconds',type=float,default=180)
    args=ap.parse_args();path=Path(args.binding)
    info=path.lstat();require(stat.S_ISREG(info.st_mode) and not(info.st_mode&0o077) and info.st_size<=8192)
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    try:
        opened=os.fstat(fd);require(opened.st_dev==info.st_dev and opened.st_ino==info.st_ino)
        raw=os.read(fd,8193);require(len(raw)<=8192 and hashlib.sha256(raw).hexdigest()==args.binding_sha256)
    finally:os.close(fd)
    binding=json.loads(raw);require(info.st_uid==binding['uid'])
    requested=[False]
    def request_stop(signum,frame):requested[0]=True
    previous=signal.signal(signal.SIGTERM,request_stop)
    observer_sha=digest(__file__)
    try:result=observe(binding,args.seconds,lambda:requested[0])
    finally:signal.signal(signal.SIGTERM,previous)
    require(digest(__file__)==observer_sha);result['observerSha256']=observer_sha
    result['bindingSha256']=args.binding_sha256
    data=json.dumps(result,separators=(',',':'),allow_nan=False).encode();require(len(data)<4*1024*1024)
    fd=os.open(args.output,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'wb') as stream:stream.write(data);stream.flush();os.fsync(stream.fileno())
    print(json.dumps({'complete':result['complete'],'rows':len(result['rows']),'errors':len(result['errors'])}))
    return 0 if result['complete'] else 2


if __name__=='__main__':raise SystemExit(main())
