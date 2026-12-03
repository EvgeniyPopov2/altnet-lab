"""Prepared numeric QA observer; no tasks, commands, socket discovery or writes.

Callers must bind exact owned writers and verify abi_probe.c on their Linux
runner before sampling. This module does not alter TCP, qdiscs, rates or PCM.
"""
from array import array
import json
import math
import socket
import struct
import time

OFFSETS={'rtoUs':8,'unackedPackets':24,'retransmittingPackets':36,
    'rttUs':68,'rttVariationUs':72,'congestionWindowPackets':80,
    'totalRetransmissions':100,'bytesAcked':120,'bytesReceived':128,'segmentsOut':136,
    'segmentsIn':140,'notSentBytes':144,'dataSegmentsOut':156,
    'bytesSent':200,'bytesRetransmitted':208}
U64={'bytesAcked','bytesReceived','bytesSent','bytesRetransmitted'}
TCP_FIELDS=tuple(OFFSETS)
TC_FIELDS=('bytes','packets','drops','overlimits','requeues','backlog','qlen')
COUNTERS={'bytes','packets','drops','overlimits','requeues'}
MAX_NS=2**63-1


def require(value):
    if not value:raise ValueError('Numeric queue observation invalid')


def integer(value):
    require(type(value) is int and 0<=value<=MAX_NS)
    return value


def verify_abi(value):
    require(type(value) is dict and value.get('offsets')==OFFSETS
        and type(value.get('structBytes')) is int and value['structBytes']>=216
        and value.get('siocoutq')==0x5411 and value.get('tcpInfo')==11)
    return True


def decode_tcp(raw):
    require(type(raw) is bytes and 216<=len(raw)<=256)
    values={name:integer(struct.unpack_from('=Q' if name in U64 else '=I',raw,offset)[0])
        for name,offset in OFFSETS.items()}
    values['state']=raw[0]
    return values


def decode_tc(raw):
    require(type(raw) is bytes and 0<len(raw)<=65536)
    value=json.loads(raw)
    require(type(value) is list and len(value)<=16)
    matches=[x for x in value if type(x) is dict and x.get('kind')=='netem' and x.get('handle')=='1:']
    require(len(matches)==1)
    return {name:integer(matches[0].get(name)) for name in TC_FIELDS}


class SocketObserver:
    """At most four current owned voice/video writers, sampled at most5Hz.

    Roles:1voice-send,2voice-receive,3video-send,4video-receive. Role is supplied
    at the actual stream-opening site; it is never inferred from an address.
    """
    def __init__(self, *, abi, outq=None, clock=time.monotonic_ns):
        verify_abi(abi)
        self.outq=outq or self.kernel_outq
        self.clock=clock;self.flows=[];self.rows=[];self.errors=[]
        self.started=None;self.last=None;self.dropped=0;self.expired=False
        self.cost_ns=0;self.max_cost_ns=0

    @staticmethod
    def kernel_outq(fd):
        import fcntl
        value=array('i',[0]);fcntl.ioctl(fd,0x5411,value,True)
        return integer(value[0])

    def register(self,writer,role):
        require(type(role) is int and role in (1,2,3,4) and len(self.flows)<16)
        require(not any(x['active'] and (x['writer'] is writer or x['role']==role) for x in self.flows))
        sock=writer.get_extra_info('socket')
        require(sock is not None and not writer.is_closing() and sock.fileno()>=0)
        require(sock.getsockopt(socket.SOL_SOCKET,socket.SO_TYPE)==socket.SOCK_STREAM)
        flow={'writer':writer,'socket':sock,'fd':sock.fileno(),'role':role,'id':len(self.flows)+1,'active':True}
        self.flows.append(flow)
        return flow['id']

    def unregister(self,writer):
        for flow in self.flows:
            if flow['active'] and flow['writer'] is writer:
                flow.update(active=False,writer=None,socket=None,fd=None)

    def poll(self):
        now=self.clock()
        if self.started is None:self.started=now
        if now-self.started>240_000_000_000:self.expired=True;return
        if self.last is not None and now-self.last<200_000_000:return
        self.last=now;began=self.clock()
        for flow in self.flows:
            if not flow['active']:continue
            if len(self.rows)>=4804:self.dropped+=1;continue
            try:
                writer,sock=flow['writer'],flow['socket']
                require(not writer.is_closing() and writer.get_extra_info('socket') is sock
                    and sock.fileno()==flow['fd'])
                values=decode_tcp(sock.getsockopt(socket.IPPROTO_TCP,11,256))
                queued=self.outq(flow['fd'])
                app=integer(writer.transport.get_write_buffer_size())
                # SSLProtocolTransport accounts for its own encrypted/plaintext
                # queues; the underlying selector transport has another queue.
                # Follow only this owned TLS writer, never discover sockets.
                tls=getattr(writer.transport,'_ssl_protocol',None)
                underlying=getattr(tls,'_transport',None) if tls is not None else writer.transport
                require(underlying is not None and underlying.get_extra_info('socket') is sock)
                socket_app=integer(underlying.get_write_buffer_size())
                self.rows.append([now,flow['id'],flow['role'],values['state'],
                    *[values[k] for k in TCP_FIELDS],integer(queued),app,socket_app])
            except (OSError,ValueError,TypeError,AttributeError,struct.error):
                if len(self.errors)<128:self.errors.append([now,flow['id'],1])
                else:self.dropped+=1
        elapsed=max(0,self.clock()-began);self.cost_ns+=elapsed;self.max_cost_ns=max(self.max_cost_ns,elapsed)

    def report(self):
        return {'schema':'altnet-owned-socket-observation-v1','columns':
            ['monotonicNs','flow','role','tcpState',*TCP_FIELDS,'kernelOutqBytes','asyncioWriteBufferBytes','asyncioSocketWriteBufferBytes'],
            'rows':self.rows,'errors':self.errors,'dropped':self.dropped,'expired':self.expired,
            'flows':len(self.flows),'hookTotalNs':self.cost_ns,'hookMaxNs':self.max_cost_ns,
            'sampleIntervalNs':200_000_000,'durationLimitNs':240_000_000_000,'accepted':False}


class TcObserver:
    """Accept only the existing runner netem snapshots; caller performs reads."""
    def __init__(self):self.rows=[];self.previous={};self.errors=[];self.dropped=0

    def observe(self,device,monotonic_ns,raw):
        require(type(device) is int and device in (1,2)) #1ownedIFB ingress,2ownedoverlay egress
        try:
            integer(monotonic_ns);require(len(self.rows)<482)
            values=decode_tc(raw)
            prior=self.previous.get(device)
            delta=None
            if prior is not None:
                stamp,old=prior
                require(monotonic_ns-stamp>=1_000_000_000)
                require(all(values[k]>=old[k] for k in COUNTERS))
                delta={k:values[k]-old[k] for k in sorted(COUNTERS)}
            self.rows.append({'monotonicNs':monotonic_ns,'device':device,'values':values,'delta':delta})
            self.previous[device]=(monotonic_ns,values)
        except (ValueError,TypeError,KeyError):
            if len(self.errors)<128:self.errors.append([monotonic_ns,device,1])
            else:self.dropped+=1

    def report(self):
        return {'schema':'altnet-owned-netem-observation-v1','rows':self.rows,
            'errors':self.errors,'dropped':self.dropped,'accepted':False,'ratesOrQueuesChanged':False}
