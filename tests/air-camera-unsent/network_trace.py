"""Opt-in bounded numeric observation of explicitly owned media writers.

No discovery, addresses, payload, files, subprocesses or socket options.
Linux x86_64 UAPI offsets verified by the independent native ABI experiment.
The caller owns the private checkpoint directory and serializes report().
"""
import array
import asyncio
import platform
import socket
import struct
import sys
import time

TCP_FIELDS=(('rtoUs',8,'I'),('unackedPackets',24,'I'),('retransmittingPackets',36,'I'),
 ('rttUs',68,'I'),('rttVariationUs',72,'I'),('congestionWindowPackets',80,'I'),
 ('totalRetransmissions',100,'I'),('bytesAcked',120,'Q'),('bytesReceived',128,'Q'),
 ('segmentsOut',136,'I'),('segmentsIn',140,'I'),('notSentBytes',144,'I'),
 ('dataSegmentsOut',156,'I'),('bytesSent',200,'Q'),('bytesRetransmitted',208,'Q'))
COLUMNS=['monotonicNs','flow','role','tcpState',*[x[0] for x in TCP_FIELDS],
 'kernelOutqBytes','writerReportedBufferBytes','socketTransportBufferBytes',
 'tlsPlaintextBacklogUpperBoundBytes','tlsOutgoingBioBytes']
LIMIT=4804
DURATION=240_000_000_000
INTERVAL=200_000_000

def number(value):
    if type(value) is not int or not 0<=value<2**63:raise ValueError('Numeric queue value invalid')
    return value


def buffers(transport,sock):
    protocol=getattr(transport,'_ssl_protocol',None)
    if protocol is None:raise ValueError('Owned TLS writer required')
    underlying=protocol._transport
    if underlying is None or underlying.get_extra_info('socket') is not sock:raise ValueError('Socket changed')
    # On3.10 the public SSL getter aliases the selector getter. Keep both raw
    # values; never add them. The internal plaintext scalar is separately named.
    plain=number(protocol._write_buffer_size)
    bio=getattr(protocol,'_outgoing',None)
    if bio is None:bio=protocol._sslpipe._outgoing
    return [number(transport.get_write_buffer_size()),number(underlying.get_write_buffer_size()),plain,number(bio.pending)]


class NetworkTrace:
    def __init__(self,origin):
        self.origin=origin;self.first=0;self.last=0;self.rows=[];self.errors=0;self.dropped=0
        self.expired=False;self.flows=[];self.timer=None;self.loop=None;self.cost=0;self.max_cost=0
        # Fail diagnosis, never PCM, if the verified layout/runtime is unsupported.
        self.supported=(sys.platform=='linux' and platform.machine()=='x86_64'
                        and sys.byteorder=='little' and sys.version_info[:2] in ((3,10),(3,12)))
        if not self.supported:self.errors+=1

    def _error(self):self.errors=min(2**31-1,self.errors+1)

    def register(self,writer,role):
        try:
            if not self.supported:return
            if type(role) is not int or role not in (1,3,4) or len(self.flows)>=16:raise ValueError('Flow bound')
            if any(f['active'] and (f['writer'] is writer or f['role']==role) for f in self.flows):raise ValueError('Flow duplicate')
            sock=writer.get_extra_info('socket')
            if sock is None or writer.is_closing() or sock.fileno()<0 or sock.getsockopt(socket.SOL_SOCKET,socket.SO_TYPE)!=socket.SOCK_STREAM:
                raise ValueError('Owned stream unavailable')
            buffers(writer.transport,sock)
            self.loop=asyncio.get_running_loop()
            self.flows.append({'id':len(self.flows)+1,'role':role,'writer':writer,'socket':sock,'fd':sock.fileno(),'active':True})
            if self.timer is None and not self.expired:self.timer=self.loop.call_later(.2,self.poll)
        except Exception:self._error()

    def unregister(self,writer):
        try:
            for f in self.flows:
                if f['active'] and f['writer'] is writer:f.update(active=False,writer=None,socket=None,fd=None)
            if not any(f['active'] for f in self.flows) and self.timer is not None:
                self.timer.cancel();self.timer=None
        except Exception:self._error()

    def poll(self):
        self.timer=None;begin=time.monotonic_ns()
        try:
            if self.first and begin-self.first>DURATION:self.expired=True;return
            if self.last and begin-self.last<INTERVAL:return
            if not self.first:self.first=begin
            self.last=begin
            import fcntl
            for f in self.flows:
                if not f['active']:continue
                if len(self.rows)>=LIMIT:self.dropped+=1;continue
                try:
                    writer,sock=f['writer'],f['socket']
                    if writer.is_closing() or writer.get_extra_info('socket') is not sock or sock.fileno()!=f['fd']:raise ValueError('Stream changed')
                    raw=sock.getsockopt(socket.IPPROTO_TCP,socket.TCP_INFO,256)
                    if not 216<=len(raw)<=256:raise ValueError('TCP_INFO layout unavailable')
                    values=[number(struct.unpack_from('='+kind,raw,offset)[0]) for _,offset,kind in TCP_FIELDS]
                    outq=array.array('i',[0]);fcntl.ioctl(f['fd'],0x5411,outq,True)
                    self.rows.append([begin,f['id'],f['role'],raw[0],*values,number(outq[0]),*buffers(writer.transport,sock)])
                except Exception:self._error()
        except Exception:self._error()
        finally:
            cost=max(0,time.monotonic_ns()-begin);self.cost+=cost;self.max_cost=max(self.max_cost,cost)
            try:
                if not self.expired and any(f['active'] for f in self.flows):self.timer=self.loop.call_later(.2,self.poll)
            except Exception:self._error()

    def report(self):
        return {'schema':'altnet-network-timeline-v1','originNs':self.origin,'firstNs':self.first,'lastNs':self.last,
          'columns':COLUMNS,'rows':self.rows,'flows':[[f['id'],f['role']] for f in self.flows],
          'limit':LIMIT,'durationLimitNs':DURATION,'sampleIntervalNs':INTERVAL,'errors':self.errors,
          'dropped':self.dropped,'expired':self.expired,'hookTotalNs':self.cost,'hookMaxNs':self.max_cost,
          'complete':bool(self.rows) and not(self.errors or self.dropped or self.expired),'accepted':False}


def validate(value,origin,through):
    keys={'schema','originNs','firstNs','lastNs','columns','rows','flows','limit','durationLimitNs','sampleIntervalNs',
          'errors','dropped','expired','hookTotalNs','hookMaxNs','complete','accepted'}
    if type(value) is not dict or set(value)!=keys:raise ValueError('Network schema invalid')
    if (value['schema']!='altnet-network-timeline-v1' or value['originNs']!=origin or value['columns']!=COLUMNS
        or value['limit']!=LIMIT or value['durationLimitNs']!=DURATION or value['sampleIntervalNs']!=INTERVAL
        or type(value['expired']) is not bool or type(value['complete']) is not bool or value['accepted'] is not False):
        raise ValueError('Network binding invalid')
    for k in ('originNs','firstNs','lastNs','errors','dropped','hookTotalNs','hookMaxNs'):number(value[k])
    flows=value['flows'];rows=value['rows']
    if type(flows) is not list or len(flows)>16 or type(rows) is not list or len(rows)>LIMIT:raise ValueError('Network quota invalid')
    for i,f in enumerate(flows,1):
        if type(f) is not list or len(f)!=2 or type(f[0]) is not int or f[0]!=i or type(f[1]) is not int or f[1] not in(1,3,4):raise ValueError('Network flow invalid')
    last=origin;previous={}
    for row in rows:
        if type(row) is not list or len(row)!=len(COLUMNS):raise ValueError('Network row invalid')
        for item in row:number(item)
        stamp,flow,role=row[:3]
        if not(last<=stamp<=through and 1<=flow<=len(flows) and flows[flow-1][1]==role):raise ValueError('Network row scope invalid')
        if flow in previous and stamp-previous[flow]<INTERVAL:raise ValueError('Network sample rate invalid')
        previous[flow]=stamp;last=stamp
    if rows and not(origin<=value['firstNs']<=rows[0][0]<=last<=value['lastNs']<=through and value['lastNs']-value['firstNs']<=DURATION):
        raise ValueError('Network interval invalid')
    if value['complete']!=(bool(rows) and not(value['errors'] or value['dropped'] or value['expired'])):raise ValueError('Network completeness invalid')
    return value
