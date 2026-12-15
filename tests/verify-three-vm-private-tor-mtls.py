"""Disposable 3-VM transport baseline; no signed identity, Gecko or native CAS."""
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import runpy
import shlex
import sys
import time

REPO=Path(__file__).resolve().parents[1]
WORK=Path('H:/CodexData/Projects/Altnet 2.0')
FILES={'worker.py':REPO/'tests/tor-mtls-three-vm-worker.py',
       **{name:REPO/'browser/tor-browser/linux'/name for name in ('anonymous_tor_session.py',
           'anonymous_tor_credentials.py','anonymous_personal_onion.py','anonymous_reputation_transport.py','contact_sync.py')},
       **{name:REPO/'scripts'/name for name in ('bridge_tor.py','site_onion.py','bridge_route.py')}}


def command(ssh,script,timeout=60):
    _,out,err=ssh.exec_command(script,timeout=timeout)
    body=out.read();err.read()
    if out.channel.recv_exit_status()!=0:raise RuntimeError('QA setup failed')
    return body.decode()


class Worker:
    def __init__(self,node,ssh,initial,snapshots):
        self.node=node;self.ssh=ssh;self.directory=None;self.stdin=None;self.hashes={k:hashlib.sha256(v).hexdigest() for k,v in snapshots.items()}
        try:
            self.directory=command(ssh,'umask 077; mktemp -d /dev/shm/altnet-three-tor-stage.XXXXXXXX').strip()
            if not re.fullmatch(r'/dev/shm/altnet-three-tor-stage\.[A-Za-z0-9]{8}',self.directory):raise ValueError('invalid QA directory')
            with ssh.open_sftp() as sftp:
                for name,data in snapshots.items():
                    with sftp.open(self.directory+'/'+name,'wb') as stream:stream.write(data)
                    sftp.chmod(self.directory+'/'+name,0o644)
            names=[self.directory]+[self.directory+'/'+name for name in snapshots]
            command(ssh,'sudo -n chown root:root '+' '.join(shlex.quote(name) for name in names))
            command(ssh,'sudo -n chmod 0755 '+shlex.quote(self.directory))
            result=command(ssh,'sha256sum '+' '.join(shlex.quote(self.directory+'/'+name) for name in snapshots),90).splitlines()
            assert len(result)==len(snapshots)
            assert {row.split()[1].rsplit('/',1)[-1]:row.split()[0] for row in result}==self.hashes
            self.stdin,self.stdout,self.stderr=ssh.exec_command('python3 -I -B -u '+shlex.quote(self.directory+'/worker.py'),timeout=480)
            self.stdin.write((json.dumps(initial,separators=(',',':'))+'\n').encode());self.stdin.flush()
            self.ready=self.read()
            if not self.ready.get('ready'):raise RuntimeError('QA worker unavailable')
        except Exception:
            try:self.close()
            except Exception:pass
            raise

    def read(self):
        raw=self.stdout.readline()
        if not raw:raise RuntimeError('QA worker exited')
        value=json.loads(raw)
        if value.get('failure'):raise RuntimeError('QA worker failed')
        return value

    def call(self,row):
        self.stdin.write((json.dumps(row,separators=(',',':'))+'\n').encode());self.stdin.flush()
        return self.read()

    def close(self):
        if self.stdin:
            try:self.stdin.write(b'{"op":"quit"}\n');self.stdin.flush()
            except Exception:pass
            status=self.stdout.channel.recv_exit_status()
            if status:raise RuntimeError('QA worker did not exit cleanly')
            self.stdin=None
        if self.directory:
            payload=base64.b64encode(json.dumps({'directory':self.directory,'sha':self.hashes}).encode()).decode()
            script=r'''import base64,hashlib,json,os,re,stat,sys
x=json.loads(base64.b64decode(sys.argv[1]));d=x['directory']
assert re.fullmatch(r'/dev/shm/altnet-three-tor-stage\.[A-Za-z0-9]{8}',d)
s=os.lstat(d);assert stat.S_ISDIR(s.st_mode) and s.st_uid==0 and not os.path.islink(d)
assert set(os.listdir(d))==set(x['sha'])
for n,h in x['sha'].items():
 p=os.path.join(d,n);s=os.lstat(p);assert stat.S_ISREG(s.st_mode) and s.st_uid==0 and not os.path.islink(p)
 with open(p,'rb') as f:assert hashlib.sha256(f.read()).hexdigest()==h
for n in x['sha']:os.unlink(os.path.join(d,n))
os.rmdir(d)
'''
            command(self.ssh,'sudo -n python3 -c '+shlex.quote(script)+' '+shlex.quote(payload),60)
            self.directory=None


def main():
    if len(sys.argv)!=2:raise ValueError('output path required')
    output=Path(sys.argv[1]);assert not output.exists() and output.parent.is_dir()
    helper=runpy.run_path(str(WORK/'air-reserve-history/install_release.py'))
    assert hashlib.sha256(helper['MESH'].read_bytes()).hexdigest()==helper['MESH_SHA']
    configs=json.loads(helper['CONNECTIONS'].read_text(encoding='utf-8-sig'))
    sshclass=runpy.run_path(str(helper['MESH']))['PinnedSSH']
    snapshots={name:path.read_bytes() for name,path in FILES.items()}
    result={'schema':'altnet-three-vm-private-tor-mtls-transport-v1','accepted':False,'syntheticProfiles':True,
        'privateTorOnly':True,'userProfile':False,'systemTorChanged':False,'signatureValidation':False,
        'nativeCas':False,'geckoUi':False,'inMemoryReceiver':True,'privateKeysSharedBetweenVms':False,
        'routeProvisioning':'test-only SSH control channel','sourceSha256':{k:hashlib.sha256(v).hexdigest() for k,v in snapshots.items()},
        'checks':{},'cleanup':False}
    clients=[];workers=[]
    try:
        for node in ('node1','node2','node3'):
            via=clients[0].get_transport() if node=='node3' and configs[node].get('privateHost') else None
            clients.append(sshclass({**configs[node],'authTimeout':45,'bannerTimeout':60},via))
        def start_sender(index):return Worker('node'+str(index+1),clients[index],{'role':'sender','node':'node'+str(index+1)},snapshots)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(start_sender,i) for i in (1,2)]
            failures=[]
            for future in futures:
                try:workers.append(future.result())
                except Exception as error:failures.append(type(error).__name__)
            if failures:raise RuntimeError('QA sender setup failed')
        a,b=workers
        assert a.ready['queued'] and b.ready['queued'] and a.ready['clientCert']!=b.ready['clientCert'] and a.ready['authPublic']!=b.ready['authPublic']
        print('Два независимых тестовых отправителя Tor готовы',flush=True)
        peers={'node2':{'clientCert':a.ready['clientCert'],'authPublic':a.ready['authPublic']},
               'node3':{'clientCert':b.ready['clientCert'],'authPublic':b.ready['authPublic']}}
        receiver=Worker('node1',clients[0],{'role':'receiver','peers':peers},snapshots);workers.append(receiver)
        destinations=receiver.ready['destinations'];assert set(destinations)=={'node2','node3'} and destinations['node2']['onion']!=destinations['node3']['onion']
        print('Две отдельные временные onion-службы опубликованы',flush=True)
        for node,sender in (('node2',a),('node3',b)):
            value=None
            for _ in range(3):
                value=sender.call({'op':'send',**destinations[node]})
                if value.get('sent') is True and value.get('pending')==0:break
                time.sleep(3)
            result['checks'][node+'Delivery']=value.get('sent') is True and value.get('pending')==0
            print('Доставка',node,':',result['checks'][node+'Delivery'],flush=True)
        result['checks']['independentPeersCounted']=receiver.call({'op':'counts'})=={'node2':1,'node3':1}
        result['inputsUnchanged']=all(path.read_bytes()==snapshots[name] for name,path in FILES.items())
        result['accepted']=len(result['checks'])==3 and all(result['checks'].values()) and result['inputsUnchanged']
    finally:
        cleanup=True
        for worker in reversed(workers):
            try:worker.close()
            except Exception:cleanup=False
        for client in reversed(clients):client.close()
        result['cleanup']=cleanup
        output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    if not result['accepted'] or not result['cleanup']:raise RuntimeError('QA transport baseline incomplete')


if __name__=='__main__':main()
