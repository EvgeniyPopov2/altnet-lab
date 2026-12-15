"""Транспортный QA внешних ролей на 3 ВМ; без подписей, Gecko и CAS."""
import base64
import hashlib
import json
from pathlib import Path
import re
import runpy
import shlex
import ssl
import sys
import time

REPO=Path(__file__).resolve().parents[1]
WORK=Path('H:/CodexData/Projects/Altnet 2.0')
FILES={name:REPO/'tests'/name for name in ('external-tor-mtls-sender.experimental.py',
       'external-tor-mtls-receiver.experimental.py','prepare-offline-recipient-onion.py')}
FILES.update({name:REPO/'browser/tor-browser/linux'/name for name in ('anonymous_tor_session.py',
    'anonymous_tor_credentials.py','anonymous_personal_onion.py','anonymous_reputation_transport.py','contact_sync.py')})
FILES.update({name:REPO/'scripts'/name for name in ('bridge_tor.py','site_onion.py','bridge_route.py')})


def command(ssh,script,timeout=60,input_bytes=None):
    stdin,out,err=ssh.exec_command(script,timeout=timeout)
    if input_bytes is not None:stdin.write(input_bytes);stdin.flush();stdin.channel.shutdown_write()
    body=out.read();err.read()
    if out.channel.recv_exit_status()!=0:raise RuntimeError('QA setup failed')
    return body.decode()


class Stage:
    def __init__(self,node,ssh,snapshots):
        self.node=node;self.ssh=ssh;self.directory=None;self.hashes={k:hashlib.sha256(v).hexdigest() for k,v in snapshots.items()};self.generated=False
        self.directory=command(ssh,'umask 077; mktemp -d /dev/shm/altnet-gecko-child-qa.XXXXXXXX').strip()
        assert re.fullmatch(r'/dev/shm/altnet-gecko-child-qa\.[A-Za-z0-9]{8}',self.directory)
        with ssh.open_sftp() as sftp:
            for name,data in snapshots.items():
                with sftp.open(self.directory+'/'+name,'wb') as stream:stream.write(data)
                sftp.chmod(self.directory+'/'+name,0o644)
        allpaths=[self.directory]+[self.directory+'/'+name for name in snapshots]
        command(ssh,'sudo -n chown root:root '+' '.join(shlex.quote(p) for p in allpaths))
        command(ssh,'sudo -n chmod 0755 '+shlex.quote(self.directory))
        rows=command(ssh,'sha256sum '+' '.join(shlex.quote(self.directory+'/'+name) for name in snapshots),90).splitlines()
        assert {row.split()[1].rsplit('/',1)[-1]:row.split()[0] for row in rows}==self.hashes

    def prepare_recipient(self,sender):
        payload=json.dumps({'authPublic':sender['authPublic'].upper()},separators=(',',':')).encode()+b'\n'
        cmd='sudo -n python3 -I -B '+shlex.quote(self.directory+'/prepare-offline-recipient-onion.py')+' '+shlex.quote(self.directory)
        public=json.loads(command(self.ssh,cmd,60,payload));assert set(public)=={'host','serverDER'}
        # The sender's public certificate is installed by exact O_EXCL path.
        der=base64.urlsafe_b64decode(sender['certificate']+'='*((-len(sender['certificate']))%4))
        pem=ssl.DER_cert_to_PEM_cert(der).encode('ascii')
        code=r'''import os,re,stat,sys
d=sys.argv[1];assert re.fullmatch(r'/dev/shm/altnet-gecko-child-qa\.[A-Za-z0-9]{8}',d)
s=os.lstat(d);assert stat.S_ISDIR(s.st_mode) and s.st_uid==0 and not os.path.islink(d) and not(stat.S_IMODE(s.st_mode)&0o022)
b=sys.stdin.buffer.read(8193);assert 0<len(b)<=8192
p=os.path.join(d,'fixture-sender-cert.pem');fd=os.open(p,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o644)
with os.fdopen(fd,'wb') as f:f.write(b);f.flush();os.fchmod(f.fileno(),0o644)
'''
        command(self.ssh,'sudo -n python3 -I -c '+shlex.quote(code)+' '+shlex.quote(self.directory),30,pem)
        names=('fixture-server-cert.pem','fixture-server-key.pem','fixture-onion-key','fixture-onion-host',
               'fixture-clientauth-public','fixture-sender-cert.pem')
        rows=command(self.ssh,'sudo -n sha256sum '+' '.join(shlex.quote(self.directory+'/'+n) for n in names),30).splitlines()
        assert len(rows)==len(names)
        for row in rows:
            digest,path=row.split(maxsplit=1);name=path.rsplit('/',1)[-1];assert name in names and re.fullmatch(r'[a-f0-9]{64}',digest);self.hashes[name]=digest
        self.generated=True
        return public

    def cleanup(self):
        payload=base64.b64encode(json.dumps({'directory':self.directory,'sha':self.hashes}).encode()).decode()
        script=r'''import base64,hashlib,json,os,re,stat,sys
x=json.loads(base64.b64decode(sys.argv[1]));d=x['directory']
assert re.fullmatch(r'/dev/shm/altnet-gecko-child-qa\.[A-Za-z0-9]{8}',d)
s=os.lstat(d);assert stat.S_ISDIR(s.st_mode) and s.st_uid==0 and not os.path.islink(d)
assert set(os.listdir(d))==set(x['sha'])
for n,h in x['sha'].items():
 p=os.path.join(d,n);s=os.lstat(p);assert stat.S_ISREG(s.st_mode) and s.st_uid==0 and not os.path.islink(p)
 with open(p,'rb') as f:assert hashlib.sha256(f.read()).hexdigest()==h
for pid in os.listdir('/proc'):
 if not pid.isdigit():continue
 try:
  with open('/proc/'+pid+'/mountinfo') as f:assert d not in f.read()
 except (FileNotFoundError,ProcessLookupError,PermissionError):pass
for n in x['sha']:os.unlink(os.path.join(d,n))
os.rmdir(d)
'''
        command(self.ssh,'sudo -n python3 -c '+shlex.quote(script)+' '+shlex.quote(payload),60)


class Worker:
    def __init__(self,stage,name):
        self.stage=stage;self.closed=False
        self.stdin,self.stdout,self.stderr=stage.ssh.exec_command('python3 -I -B -u '+shlex.quote(stage.directory+'/'+name),timeout=480)
    def send(self,value):self.stdin.write((json.dumps(value,separators=(',',':'))+'\n').encode());self.stdin.flush()
    def read(self):
        raw=self.stdout.readline()
        if not raw:raise RuntimeError('QA worker exited')
        return json.loads(raw)
    def lock(self):
        if self.closed:return
        self.send({'id':999,'op':'lock'})
        while True:
            row=self.read()
            if row.get('id')==999:
                if row.get('status')!='closed':raise RuntimeError('QA close unconfirmed')
                break
        if self.stdout.channel.recv_exit_status()!=0:raise RuntimeError('QA worker exit failed')
        self.closed=True


def main():
    if len(sys.argv)!=2:raise ValueError('output path required')
    output=Path(sys.argv[1]);assert not output.exists() and output.parent.is_dir()
    helper=runpy.run_path(str(WORK/'air-reserve-history/install_release.py'))
    assert hashlib.sha256(helper['MESH'].read_bytes()).hexdigest()==helper['MESH_SHA']
    configs=json.loads(helper['CONNECTIONS'].read_text(encoding='utf-8-sig'))
    sshclass=runpy.run_path(str(helper['MESH']))['PinnedSSH']
    snapshots={name:path.read_bytes() for name,path in FILES.items()}
    result={'schema':'altnet-external-tor-transport-3vm-v1','accepted':False,'testOnly':True,
        'privateTorOnly':True,'userProfile':False,'signedIntro':False,'nativeCas':False,'geckoUi':False,
        'routeProvisioning':'pinned SSH fixture','privateKeysSharedBetweenVms':False,
        'sourceSha256':{k:hashlib.sha256(v).hexdigest() for k,v in snapshots.items()},'checks':{},'cleanup':False}
    clients=[];stages=[];workers=[]
    try:
        for node in ('node1','node2','node3'):
            via=clients[0].get_transport() if node=='node3' and configs[node].get('privateHost') else None
            clients.append(sshclass({**configs[node],'authTimeout':45,'bannerTimeout':60},via))
        senders=[]
        for index in (1,2):
            stage=Stage('node'+str(index+1),clients[index],snapshots);stages.append(stage)
            worker=Worker(stage,'external-tor-mtls-sender.experimental.py');workers.append(worker)
            worker.send({'id':1,'op':'identity'});identity=worker.read()
            if identity.get('status')!='ready' or identity.get('id')!=1:raise RuntimeError('QA identity failed')
            senders.append((worker,identity))
        assert senders[0][1]['certificate']!=senders[1][1]['certificate'] and senders[0][1]['authPublic']!=senders[1][1]['authPublic']
        print('Два независимых тестовых отправителя подготовлены',flush=True)
        token='alt://reputation/v1/c3ludGhldGlj';wire=hashlib.sha256(token.encode()).hexdigest()
        for index,(sender,identity) in enumerate(senders,start=2):
            stage=Stage('node1',clients[0],snapshots);stages.append(stage)
            public=stage.prepare_recipient(identity)
            receiver=Worker(stage,'external-tor-mtls-receiver.experimental.py');workers.append(receiver)
            receiver.send({'id':1,'op':'open'})
            sender.send({'id':2,'op':'connect','onion':public['host'],'serverDER':public['serverDER']})
            connected=sender.read()
            if connected!={'id':2,'status':'connected'}:raise RuntimeError('QA sender connection failed before receiver ready')
            ready=receiver.read()
            if ready.get('id')!=1 or ready.get('status')!='ready' or ready.get('peerDER')!=identity['certificate'] or ready.get('fixtureDER')!=identity['certificate']:
                raise RuntimeError('QA receiver TLS connection failed')
            # Equivalent to the future privileged receiver-bound signal.
            sender.send({'id':3,'op':'send','wireId':wire,'token':token})
            received=receiver.read()
            if received!={'event':'received','lease':ready['lease'],'generation':ready['generation'],'peerDER':identity['certificate'],'id':wire,'token':token}:
                raise RuntimeError('QA socket frame binding failed')
            receiver.send({'id':2,'op':'ack','lease':ready['lease'],'generation':ready['generation'],'wireId':wire,'delayMs':0})
            ack=receiver.read();delivered=sender.read()
            result['checks']['node'+str(index)]={'sameSocketAndCert':True,'ack':ack=={'id':2,'status':'sent'} and delivered=={'id':3,'status':'sent'}}
            receiver.lock();sender.lock()
            print('QA доставка node'+str(index)+' → node1 проверена',flush=True)
        # Fresh node2 session: stop the personal onion while ACK is pending.
        sender_stage=Stage('node2',clients[1],snapshots);stages.append(sender_stage)
        fresh=Worker(sender_stage,'external-tor-mtls-sender.experimental.py');workers.append(fresh)
        fresh.send({'id':1,'op':'identity'});identity=fresh.read()
        if identity.get('status')!='ready':raise RuntimeError('QA identity failed')
        receiver_stage=Stage('node1',clients[0],snapshots);stages.append(receiver_stage)
        public=receiver_stage.prepare_recipient(identity)
        target=Worker(receiver_stage,'external-tor-mtls-receiver.experimental.py');workers.append(target)
        target.send({'id':1,'op':'open'});fresh.send({'id':2,'op':'connect','onion':public['host'],'serverDER':public['serverDER']})
        connected=fresh.read()
        if connected!={'id':2,'status':'connected'}:raise RuntimeError('QA sender connection failed before receiver ready')
        ready=target.read()
        if ready.get('status')!='ready' or ready.get('peerDER')!=identity['certificate']:raise RuntimeError('QA receiver TLS connection failed')
        print('QA отрицательный сеанс подключён',flush=True)
        fresh.send({'id':3,'op':'send','wireId':wire,'token':token})
        incoming=target.read()
        print('QA отрицательный пакет получен',flush=True)
        if incoming!={'event':'received','lease':ready['lease'],'generation':ready['generation'],'peerDER':identity['certificate'],'id':wire,'token':token}:raise RuntimeError('QA frame binding failed')
        target.send({'id':2,'op':'ack','lease':ready['lease'],'generation':ready['generation'],'wireId':wire,'delayMs':1000})
        target.send({'id':3,'op':'stop-onion'})
        stopped=False;revoked=False
        for _ in range(3):
            row=target.read()
            if row=={'id':3,'status':'onion-stopped'}:stopped=True
            elif row=={'event':'revoked','lease':ready['lease'],'generation':ready['generation']}:revoked=True
            elif row=={'id':2,'status':'sent'}:raise RuntimeError('QA ack escaped')
            elif row!={'id':2,'status':'cancelled'}:raise RuntimeError('QA unexpected response')
            if stopped and revoked:break
        cancelled=fresh.read()
        result['checks']['onionStoppedWhileAckPending']={'sameSocketAndCert':stopped and revoked,'ack':cancelled=={'id':3,'status':'cancelled'}}
        target.lock();fresh.lock()
        print('QA остановка onion во время ожидания ACK проверена',flush=True)
        result['inputsUnchanged']=all(path.read_bytes()==snapshots[name] for name,path in FILES.items())
        result['accepted']=result['inputsUnchanged'] and all(row['sameSocketAndCert'] and row['ack'] for row in result['checks'].values()) and len(result['checks'])==3
    finally:
        cleanup=True
        for worker in reversed(workers):
            try:worker.lock()
            except Exception:cleanup=False
        for stage in reversed(stages):
            try:stage.cleanup()
            except Exception:cleanup=False
        for client in reversed(clients):client.close()
        result['cleanup']=cleanup
        output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    if not result['accepted'] or not result['cleanup']:raise RuntimeError('QA transport incomplete')


if __name__=='__main__':main()
