"""Optional QA-owned observer. No native command, packet, address or route change."""
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import stat
import subprocess
import sys

HERE=Path(__file__).resolve().parent
S=runpy.run_path(str(HERE/'air-owned-network-sidecar.py'))
B=runpy.run_path(str(HERE/'air-owned-network-bind.py'))
require=S['require']
SOURCE=Path('/opt/altnet-browser/Browser/altnet-linux/voice_transport.py')
SOURCE_SHA='190ecad2237d4cedbc4d3949c3aa62042b72393c73a5eac8b55b44963a4a3dec'


def failed(code):
    return {'schema':'altnet-owned-network-optional-v1','complete':False,'failureCode':code,
            'productAccepted':False,'fullCallCoverageClaimed':False}


def discover(diag):
    paths=list(diag.glob('audio-trace-transport-*.ready.json'))
    require(len(paths)<=16)
    bindings=[]
    for path in paths:
        match=re.fullmatch(r'audio-trace-transport-([1-9][0-9]{0,9})\.ready\.json',path.name)
        require(match is not None)
        pid=int(match[1])
        # A dead bootstrap ready file is never accepted as an observer owner.
        # The independent trace collector's dead-PID policy is unchanged.
        try:bindings.append(B['bind'](diag,pid,SOURCE,SOURCE_SHA))
        except ProcessLookupError:continue
        except FileNotFoundError:
            require(not Path('/proc',str(pid)).exists())
    require(len(bindings)==1)
    return bindings[0]


def read_result(path,binding_sha,observer_sha):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    try:
        s=os.fstat(fd)
        require(stat.S_ISREG(s.st_mode) and s.st_uid==os.geteuid() and stat.S_IMODE(s.st_mode)==0o600
                and s.st_nlink==1 and s.st_size<4*1024*1024)
        raw=os.read(fd,s.st_size+1);require(len(raw)==s.st_size)
    finally:os.close(fd)
    value=json.loads(raw)
    expected={'schema','columns','rows','flows','errors','sampleIntervalNs','durationLimitSeconds',
      'firstNs','lastNs','resolveQueries','exactQueries','sampleCostMaxNs','sampleCostTotalNs',
      'socketDuplicated','ptraceUsed','networkChanged','addressesRetained','cameraClassified',
      'productAccepted','complete','endReason','elapsedNs','fullCallCoverageClaimed',
      'observerSha256','bindingSha256'}
    require(set(value)==expected and value['schema']=='altnet-owned-voice-netlink-v1'
      and value['observerSha256']==observer_sha and value['bindingSha256']==binding_sha
      and value['columns']==S['COLUMNS'])
    for key in ('socketDuplicated','ptraceUsed','networkChanged','addressesRetained','cameraClassified',
                'productAccepted','fullCallCoverageClaimed'):require(value[key] is False)
    require(type(value['complete']) is bool and value['endReason'] in ('duration','requested','target-exit','error-bound'))
    for key in ('firstNs','lastNs','resolveQueries','exactQueries','sampleCostMaxNs','sampleCostTotalNs','elapsedNs'):
        require(type(value[key]) is int and 0<=value[key]<2**63)
    require(value['sampleIntervalNs']==200000000 and value['durationLimitSeconds']==240)
    for key,width,limit in (('rows',len(S['COLUMNS']),4804),('flows',2,16),('errors',2,128)):
        require(type(value[key]) is list and len(value[key])<=limit)
        for row in value[key]:require(type(row) is list and len(row)==width and all(type(n) is int and 0<=n<2**63 for n in row))
    require(value['complete']==(len(value['rows'])>=3 and not value['errors']))
    # Private binding is retained only inside the owned temporary QA tree.
    value.pop('bindingSha256')
    return value


class Probe:
    def __init__(self):self.process=None;self.result=None;self.root=None

    def start(self,diag,stack):
        require(self.process is None and self.root is None)
        binding=discover(diag)
        self.root=diag.parent/'owned-network'
        self.root.mkdir(mode=0o700)
        require(stat.S_IMODE(self.root.stat().st_mode)==0o700)
        raw=json.dumps(binding,separators=(',',':')).encode()
        self.binding_sha=hashlib.sha256(raw).hexdigest()
        fd=os.open(self.root/'binding.json',os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,'wb') as stream:stream.write(raw)
        self.observer_sha=S['digest'](HERE/'air-owned-network-sidecar.py')
        # Owner is registered BEFORE child creation. Profile reset/close reaps it.
        stack.callback(self.close)
        self.process=subprocess.Popen([sys.executable,'-IB',str(HERE/'air-owned-network-sidecar.py'),
          '--binding',str(self.root/'binding.json'),'--binding-sha256',self.binding_sha,
          '--output',str(self.root/'result.json'),'--seconds','240'],
          stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,close_fds=True)
        return {'started':True,'sampleHz':5,'durationLimitSeconds':240,'cameraClassified':False}

    def close(self):
        if self.result is not None:return self.result
        self.result=failed(2)
        child=self.process
        if child is None:return self.result
        try:
            if child.poll() is None:child.terminate()
            try:code=child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill();child.wait(timeout=3);self.result=failed(3);return self.result
            if code not in (0,2):return self.result
            self.result=read_result(self.root/'result.json',self.binding_sha,self.observer_sha)
        except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError):self.result=failed(4)
        return self.result


def command(panel,op):
    if op=='duplex_network_start':
        require(not hasattr(panel,'_owned_network'))
        panel._owned_network=Probe()
        try:return panel._owned_network.start(Path(os.environ['ALTNET_AIR_DIAGNOSTICS']),panel._qa_profile_stack)
        except (OSError,ValueError,KeyError,TypeError,AttributeError):
            panel._owned_network.close();return failed(1)
    require(op=='duplex_network_finish')
    return panel._owned_network.close() if hasattr(panel,'_owned_network') else failed(5)
