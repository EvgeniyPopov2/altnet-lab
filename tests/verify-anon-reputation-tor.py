"""Three VMs: ephemeral Tor wire smoke test with disposable identities only.

This does not use real AltNet profiles, validate signed reputation documents,
or provide persistent onion services. No hostnames or keys are written out.
"""
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import runpy
import shlex
import sys
import time

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.x509.oid import ExtendedKeyUsageOID,NameOID

ROOT=Path(__file__).resolve().parents[1]
WORK=Path('H:/CodexData/Projects/Altnet 2.0')
HELPER=WORK/'air-reserve-history/install_release.py'
SOURCES={name:ROOT/path for name,path in {
    'worker.py':'tests/ubuntu-anon-reputation-wire.py',
    'anonymous_reputation_transport.py':'browser/tor-browser/linux/anonymous_reputation_transport.py',
    'contact_sync.py':'browser/tor-browser/linux/contact_sync.py'}.items()}


def keypair():
    key=ed25519.Ed25519PrivateKey.generate()
    name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'AltNet disposable Tor test')])
    now=datetime.now(timezone.utc)
    cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=1))
          .not_valid_after(now+timedelta(days=1)).add_extension(x509.BasicConstraints(ca=False,path_length=None),critical=True)
          .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH,ExtendedKeyUsageOID.SERVER_AUTH]),critical=False)
          .sign(key,algorithm=None))
    return {'cert':cert.public_bytes(serialization.Encoding.PEM).decode(),
            'key':key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()).decode()}


def command(ssh,script,timeout=60):
    _,out,err=ssh.exec_command(script,timeout=timeout)
    output=out.read();error=err.read();status=out.channel.recv_exit_status()
    if status:raise RuntimeError('remote test setup failed')
    return output.decode()


class Worker:
    def __init__(self,node,ssh,own,expected,role,bad=None):
        self.node=node;self.ssh=ssh;self.directory=None;self.stdin=None
        try:
            directory=command(ssh,'umask 077; mktemp -d /dev/shm/altnet-anon-wire.XXXXXXXX').strip()
            if not re.fullmatch(r'/dev/shm/altnet-anon-wire\.[A-Za-z0-9]{8}',directory):raise RuntimeError('invalid test directory')
            self.directory=directory
            with ssh.open_sftp() as sftp:
                for name,path in SOURCES.items():sftp.put(str(path),directory+'/'+name);sftp.chmod(directory+'/'+name,0o644)
            args=' '.join(shlex.quote(directory+'/'+name) for name in SOURCES)
            command(ssh,'sudo -n chown root:root '+shlex.quote(directory)+' '+args)
            command(ssh,'sudo -n chmod 0755 '+shlex.quote(directory))
            self.stdin,self.stdout,self.stderr=ssh.exec_command('python3 -B -u '+shlex.quote(directory+'/worker.py'),timeout=180)
            initial={'role':role,'own_cert':own['cert'],'own_key':own['key'],'expected_cert':expected['cert']}
            if bad:initial.update(bad_cert=bad['cert'],bad_key=bad['key'])
            self.stdin.write((json.dumps(initial)+'\n').encode());self.stdin.flush()
            self.ready=self.read()
            if not self.ready.get('ready'):raise RuntimeError('test worker failed')
        except Exception:
            try:self.close()
            except Exception:pass
            raise

    def read(self):
        line=self.stdout.readline()
        if not line:raise RuntimeError('test worker ended')
        result=json.loads(line)
        if result.get('failure'):raise RuntimeError('test worker error')
        return result

    def call(self,row):
        self.stdin.write((json.dumps(row)+'\n').encode());self.stdin.flush();return self.read()

    def close(self):
        if self.stdin:
            try:self.stdin.write(b'{"op":"quit"}\n');self.stdin.flush()
            except Exception:pass
            try:self.stdout.channel.recv_exit_status()
            except Exception:pass
        if self.directory:
            payload=base64.b64encode(json.dumps({'directory':self.directory,'sha':{n:hashlib.sha256(p.read_bytes()).hexdigest()
                            for n,p in SOURCES.items()}}).encode()).decode()
            script='''import base64,hashlib,json,os,re,stat,sys
x=json.loads(base64.b64decode(sys.argv[1]));d=x['directory']
assert re.fullmatch(r'/dev/shm/altnet-anon-wire\\.[A-Za-z0-9]{8}',d)
s=os.lstat(d);assert stat.S_ISDIR(s.st_mode) and s.st_uid==0 and not os.path.islink(d)
assert set(os.listdir(d))==set(x['sha'])
for n,h in x['sha'].items():
 p=os.path.join(d,n);s=os.lstat(p);assert stat.S_ISREG(s.st_mode) and s.st_uid==0 and not os.path.islink(p)
 with open(p,'rb') as f:assert hashlib.sha256(f.read()).hexdigest()==h
for n in x['sha']:os.unlink(os.path.join(d,n))
os.rmdir(d)
'''
            command(self.ssh,'sudo -n python3 -c '+shlex.quote(script)+' '+shlex.quote(payload))
            self.directory=None


def main():
    if len(sys.argv)!=2:raise ValueError('output path required')
    output=Path(sys.argv[1]);assert not output.exists() and output.parent.is_dir()
    helper=runpy.run_path(str(HELPER))
    assert hashlib.sha256(helper['MESH'].read_bytes()).hexdigest()==helper['MESH_SHA']
    configs=json.loads(helper['CONNECTIONS'].read_text(encoding='utf-8-sig'))
    sshclass=runpy.run_path(str(helper['MESH']))['PinnedSSH']
    connections=[];workers=[];result={'schema':'anonymous-reputation-tor-wire-v1','accepted':False,
        'syntheticIdentity':True,'realTor':True,'transportOnly':True,'signatureValidationMocked':True,
        'persistentOnionOrContactRoute':False,'thirdNodeBaselineSharesDisposableCertificate':True,
        'offlineTestScope':'listener only; Tor and worker remained running',
        'certificateDistributionMocked':True,'directInternetConnectBlockedInWorker':True,'tests':{}}
    try:
        for node in ('node1','node2','node3'):
            via=connections[0].get_transport() if node=='node3' and configs[node].get('privateHost') else None
            connections.append(sshclass({**configs[node],'authTimeout':45},via))
        a,b,c=keypair(),keypair(),keypair()
        receiver=Worker('node1',connections[0],a,b,'receiver');workers.append(receiver)
        host=receiver.ready['onion']
        sender=Worker('node2',connections[1],b,a,'sender');workers.append(sender)
        # Node3 first uses the same disposable credential as node2 to establish
        # that its own Tor route is working; it then tries an unrelated key.
        intruder=Worker('node3',connections[2],b,a,'sender',bad=c);workers.append(intruder)
        result['tests']['queueSurvivesReopen']=sender.ready['queued'] is True
        print('Disposable onion service and three workers ready',flush=True)
        print('Waiting for Tor delivery',flush=True)
        delivered=False
        for attempt in range(3):
            sent=sender.call({'op':'send','onion':host})
            if sent=={'sent':True,'pending':0}:delivered=True;break
            time.sleep(3)
        result['tests']['mutualTlsAndDelivery']=delivered
        result['tests']['oneDurableMessage']=receiver.call({'op':'count'})=={'count':1}
        if delivered:
            baseline=intruder.call({'op':'send','onion':host})
            result['tests']['thirdNodeTorBaseline']=baseline=={'sent':True,'pending':0}
            bad=intruder.call({'op':'duplicate','onion':host,'bad':True})
            result['tests']['unknownCertificateRejected']=(bad.get('sent') is False and bad.get('pending')==1 and
                bad.get('kind') in ('SSLError','SSLEOFError','SSLZeroReturnError','ConnectionResetError','IncompleteReadError'))
            retry=intruder.call({'op':'send','onion':host})
            result['tests']['retryDoesNotDuplicate']=retry=={'sent':True,'pending':0} and receiver.call({'op':'count'})=={'count':1}
            result['failureKind']=bad.get('kind')
            paused=receiver.call({'op':'pause'})
            waiting=sender.call({'op':'duplicate','onion':host})
            result['tests']['offlineKeepsQueue']=(paused=={'paused':True} and waiting.get('sent') is False and waiting.get('pending')==1)
            resumed=receiver.call({'op':'resume'})
            redelivered=sender.call({'op':'send','onion':host})
            result['tests']['retryAfterListenerRestart']=(resumed=={'resumed':True} and redelivered=={'sent':True,'pending':0} and
                                                        receiver.call({'op':'count'})=={'count':1})
        result['accepted']=all(result['tests'].values()) and len(result['tests'])==8
    finally:
        cleanup=True
        for worker in reversed(workers):
            try:worker.close()
            except Exception:cleanup=False
        for connection in reversed(connections):connection.close()
        result['testProcessesAndFilesCleaned']=cleanup
        output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    if not result['accepted'] or not result['testProcessesAndFilesCleaned']:raise RuntimeError('Tor test did not pass')
    print('Tor wire acceptance passed',flush=True)


if __name__=='__main__':main()
