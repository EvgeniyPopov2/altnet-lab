"""Bounded real VP8 records made by the pinned capture worker.

Only manufacture uses a deterministic synthetic source and clock. Transport,
sender pacing and receiving clocks must stay real in the caller's experiment.
This is not physical-camera or live-capture scheduling evidence.
"""
from dataclasses import dataclass
from fractions import Fraction
import hashlib
import math
from pathlib import Path
import runpy
import struct
from types import SimpleNamespace

CAPTURE_SHA='1341f5706f73e4ce9ca027ab60362d3d65e761d8c5162c46f17f6d7756b94e36'
MAX_RECORDS=900
MAX_BYTES=32*1024*1024
MAX_FRAME=96*1024
RECORD=struct.Struct('!IIB')


def require(value):
    if not value:raise ValueError('Synthetic camera fixture invariant failed')


def validate_request(stream_index, seconds, fps, level):
    require(type(stream_index) is int and stream_index in (0,1))
    require(type(seconds) in (int,float) and math.isfinite(seconds) and 0<seconds<=30)
    require(type(fps) is int and fps==30)
    require(type(level) is int and 0<=level<5)
    count=int(seconds*fps)
    require(1<=count<=MAX_RECORDS)
    return count


def keyframe(payload):
    require(isinstance(payload,bytes) and 0<len(payload)<=MAX_FRAME)
    return not bool(payload[0]&1)


@dataclass(frozen=True)
class CameraRecords:
    records: tuple
    expected: dict
    proof: dict

    def __iter__(self):return iter(self.records)
    def __len__(self):return len(self.records)


class RecordSink:
    """Strict complete records, bounded before retaining bytes; no raw artifact."""
    def __init__(self):self.records=[];self.total=0;self.last=-1;self.skipped=[];self.calls=0

    def write(self, data):
        require(isinstance(data,bytes) and len(data)>=RECORD.size)
        size,pts,flags=RECORD.unpack_from(data)
        require(0<=size<=MAX_FRAME and len(data)==RECORD.size+size)
        require(flags in (0,1) and pts>self.last and self.calls<MAX_RECORDS)
        require(size>0 or flags==1)
        require(self.total+size<=MAX_BYTES)
        self.calls+=1
        if size==0:
            self.skipped.append(pts);self.last=pts
            return len(data)
        payload=data[RECORD.size:]
        require(bool(self.records) or keyframe(payload))
        self.records.append((pts,payload,keyframe(payload)))
        self.last=pts;self.total+=size
        return len(data)

    def flush(self):pass


def pixels(stream_index,index,np,texture='simple',base=None):
    """Different moving images plus source ordinal bars, all at requested 720p."""
    require(texture in ('simple','structured'))
    if base is not None:value=base.copy()
    elif texture=='structured':
        # Fixed multiscale colour tiles, made into actual pixels before encoding.
        # No packet padding or required payload target; oversize remains observable.
        yy,xx=np.indices((720,1280),dtype=np.uint16)
        tile=((xx//8)*17+(yy//8)*29+((xx//32)^(yy//32))*13+stream_index*41)%193
        value=np.stack((tile+25,(tile*3+47)%221+10,(tile*7+73)%219+12),axis=2).astype(np.uint8)
    else:
        value=np.empty((720,1280,3),dtype=np.uint8)
        value[:]=(35,65,95) if stream_index==0 else (95,45,25)
    left=(index*(13+2*stream_index)+83*stream_index)%1136
    top=(index*7+113*stream_index)%608
    value[top:top+112,left:left+144]=(220,170,70) if stream_index==0 else (70,180,225)
    for bit in range(10):
        value[20:60,20+bit*45:50+bit*45]=240 if (index>>bit)&1 else 12
    value[680:710,20:200]=230 if stream_index else 20
    return value


def frames(stream_index, seconds, fps=30, level=0, *, source_dir, texture='simple'):
    count=validate_request(stream_index,seconds,fps,level)
    require(texture in ('simple','structured'))
    source_dir=Path(source_dir)
    capture_path=source_dir/'air_capture.py'
    require(capture_path.is_file() and not capture_path.is_symlink())
    require(hashlib.sha256(capture_path.read_bytes()).hexdigest()==CAPTURE_SHA)
    # Imports happen only during explicit native generation, never on import.
    import av
    import numpy as np
    capture=runpy.run_path(str(capture_path))
    tracks=runpy.run_path(str(source_dir/'air_tracks.py'))
    modes=tracks['spatial_modes']('720p30',3,'camera')
    require(tracks['MAX_FRAME']==MAX_FRAME and tracks['FORMATS']['720p30']==(1280,720,30))
    now=[0.0];source_hash=hashlib.sha256();sink=RecordSink()
    base=pixels(stream_index,0,np,texture)

    class Capture:
        def __enter__(self):return self
        def __exit__(self,*_):return None
        def decode(self, *, video):
            require(video==0)
            for index in range(count):
                # The two streams have distinct millisecond PTS patterns.
                now[0]=(index+1)/fps + stream_index*.002
                image=pixels(stream_index,index,np,texture,base)
                source_hash.update(image.tobytes())
                frame=av.VideoFrame.from_ndarray(image,format='rgb24')
                frame.pts=index;frame.time_base=Fraction(1,fps)
                yield frame

    actual_worker=capture['worker']
    env=actual_worker.__globals__
    env.update(open_capture=lambda *_args,**_kwargs:Capture(),
        render_devices=lambda:iter(()),
        sys=SimpleNamespace(stdin=SimpleNamespace(fileno=lambda:-1),stdout=SimpleNamespace(buffer=sink)),
        select=SimpleNamespace(select=lambda *_args:([],[],[])),
        time=SimpleNamespace(monotonic=lambda:now[0]),
        os=SimpleNamespace(environ={}))
    # Same production spatial modes and initial-level contract; no source logic edits.
    actual_worker([[1280,720,30],'video4linux2','synthetic-owned',{},MAX_FRAME,
                   modes,False,False,False,level])
    require(sink.calls<=count)
    decoder=av.CodecContext.create('vp8','r')
    expected={};payload_hash=hashlib.sha256()
    for pts,payload,key in sink.records:
        pictures=decoder.decode(av.Packet(payload));require(len(pictures)==1)
        picture=pictures[0];raw=picture.to_ndarray(format='gray').tobytes()
        require((picture.width,picture.height)==modes[level][:2])
        expected[pts]={'sha256':hashlib.sha256(raw).hexdigest(),'width':picture.width,'height':picture.height}
        payload_hash.update(RECORD.pack(len(payload),pts,0));payload_hash.update(payload)
    distinct=len({r['sha256'] for r in expected.values()})
    require(len(sink.records)<2 or distinct>1)
    proof={'schema':'altnet-synthetic-native-camera-records-v1','streamIndex':stream_index,
        'requested':'720p30','initialLevel':level,'actualWidth':modes[level][0],
        'actualHeight':modes[level][1],'nativeModeFps':modes[level][2],
        'sourceFrames':count,'encodedFrames':len(sink.records),'payloadBytes':sink.total,
        'texture':texture,'sourceUsable':bool(sink.records),
        'oversizeSkippedFrames':len(sink.skipped),'oversizeSkippedPts':sink.skipped,
        'sourcePacerSkippedFrames':count-sink.calls,
        'firstEncodedKeyframeBytes':len(sink.records[0][1]) if sink.records else None,
        'largestEncodedFrameBytes':max((len(r[1]) for r in sink.records),default=0),
        'distinctDecodedFrames':distinct,'sourceRgbSha256':source_hash.hexdigest(),
        'recordSha256':payload_hash.hexdigest(),'captureSha256':CAPTURE_SHA,
        'tracksSha256':hashlib.sha256((source_dir/'air_tracks.py').read_bytes()).hexdigest(),
        'physicalCamera':False,'liveCaptureSchedulingMeasured':False,
        'fixtureClockOnly':True,'nativeWorkerUnchanged':True}
    return CameraRecords(tuple(sink.records),expected,proof)


class DecodedVerifier:
    """Each received frame must exactly match its independent reference decode.

    A caller may omit frames only if its actual key/delta chain still decodes to
    the reference. Missing frames stay visible in result(); they are not PASS.
    """
    def __init__(self,fixture, *, decoder=None, packet_factory=None):
        require(isinstance(fixture,CameraRecords))
        if decoder is None:
            import av
            decoder=av.CodecContext.create('vp8','r');packet_factory=av.Packet
        require(callable(packet_factory))
        self.fixture=fixture;self.decoder=decoder;self.packet=packet_factory
        self.last=-1;self.received=[]

    def accept(self,pts,payload):
        require(type(pts) is int and pts>self.last and pts in self.fixture.expected)
        require(isinstance(payload,bytes) and 0<len(payload)<=MAX_FRAME)
        pictures=self.decoder.decode(self.packet(payload));require(len(pictures)==1)
        picture=pictures[0];expected=self.fixture.expected[pts]
        require((picture.width,picture.height)==(expected['width'],expected['height']))
        digest=hashlib.sha256(picture.to_ndarray(format='gray').tobytes()).hexdigest()
        require(digest==expected['sha256'])
        self.last=pts;self.received.append(pts)
        return {'pts':pts,'width':picture.width,'height':picture.height,'pixelsExact':True}

    def result(self):
        return {'received':len(self.received),'expected':len(self.fixture.records),
            'missing':len(self.fixture.records)-len(self.received),'strictlyOrdered':True,
            'allReceivedPixelsExact':True,'allFramesReceived':bool(self.fixture.records) and len(self.received)==len(self.fixture.records),
            'physicalCamera':False,'liveCaptureSchedulingMeasured':False}
