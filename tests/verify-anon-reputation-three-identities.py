"""Тестовый мост к настоящей проверке карточек UI; не продуктовый IPC.

На каждой VM используется системный Tor и временные процессы. Два приёмника
на node1 имеют разные временные onion и закрепляют отдельные сертификаты.
Проверка происходит на управляющей машине, а не в пользовательском клиенте.
"""
import json
import os
from pathlib import Path
import queue
import runpy
import subprocess
import sys
import tempfile
import threading
import time
import hashlib

ROOT=Path(__file__).resolve().parents[1]
base=runpy.run_path(str(ROOT/'tests/verify-anon-reputation-signed-tor.py'))
WORK=base['WORK']


class Broker:
    def __init__(self,worker,fixture,verifier):
        self.worker=worker;self.fixture=fixture;self.verifier=verifier
        self.answers=queue.Queue();self.lock=threading.Lock()
        self.thread=threading.Thread(target=self.read,daemon=True);self.thread.start()

    def write(self,row):
        with self.lock:
            self.worker.stdin.write((json.dumps(row)+'\n').encode());self.worker.stdin.flush()

    def read(self):
        try:
            for line in self.worker.stdout:
                row=json.loads(line)
                if 'verify_request' not in row:
                    self.answers.put(row);continue
                request={k:self.fixture[k] for k in ('sender','device','recipient','card')}
                request['token']=row['token']
                p=subprocess.run(['node',str(self.verifier)],input=json.dumps(request)+'\n',text=True,
                    stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=30,check=True)
                verified=json.loads(p.stdout)
                self.write({'op':'verify_response','request':row['verify_request'],
                    'valid':verified=={'ok':True,'eventCount':1}})
        except Exception as error:self.answers.put({'broker_error':type(error).__name__})

    def call(self,row):
        self.write(row)
        answer=self.answers.get(timeout=90)
        if 'broker_error' in answer:raise RuntimeError('Test verifier failed: '+answer['broker_error'])
        return answer


def main():
    if len(sys.argv)!=2:raise ValueError('Укажите новый файл отчёта')
    output=Path(sys.argv[1]);assert not output.exists() and output.parent.is_dir()
    ui=ROOT/'ui/altnet-ui';sources=base['SOURCES'];worker_type=base['Worker']
    connections=[];workers=[];brokers=[]
    result={'schema':'anonymous-three-independent-identities-tor-v1','accepted':False,
        'syntheticIdentity':True,'systemTor':True,'distinctCardsAndCertificates':True,
        'actualAccountVerifier':True,'verifierExecutedOnController':True,'testBrokerNotProductIPC':True,
        'testOnlySavedDb':True,'nativeGateTested':False,'tests':{}}
    inputs={str(p.relative_to(ROOT)):p for p in (ui/'tests/anonymous-reputation-wire-fixture.ts',
        ui/'tests/anonymous-reputation-wire-verifier.ts',
        ui/'src/core/identity/anonymousReputationReceiver.experimental.ts',
        ui/'src/core/identity/reputationGraph.ts',ui/'src/core/identity/reputationV2.ts',
        ROOT/'tests/ubuntu-anon-reputation-signed-wire.py',
        ROOT/'browser/tor-browser/linux/anonymous_reputation_transport.py')}
    def hash_inputs():return {name:hashlib.sha256(path.read_bytes()).hexdigest() for name,path in inputs.items()}
    result['sourceSha256']=hash_inputs()
    with tempfile.TemporaryDirectory(prefix='signed-graph-broker-',dir=WORK/'reputation-vm-qa') as temporary:
        build=Path(temporary)
        for name in ('fixture','verifier'):
            subprocess.run(['node',str(ui/'node_modules/esbuild/bin/esbuild'),
                str(ui/f'tests/anonymous-reputation-wire-{name}.ts'),'--bundle','--platform=node','--format=esm',
                '--outfile='+str(build/(name+'.mjs'))],cwd=ui,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
        fixture=lambda:json.loads(subprocess.check_output(['node',str(build/'fixture.mjs')],text=True))
        fa,fb=fixture(),fixture();assert fa['sender']!=fb['sender'] and fa['card']!=fb['card']
        helper=runpy.run_path(str(base['HELPER']))
        assert hashlib.sha256(helper['MESH'].read_bytes()).hexdigest()==helper['MESH_SHA']
        configs=json.loads(helper['CONNECTIONS'].read_text(encoding='utf-8-sig'))
        sshclass=runpy.run_path(str(helper['MESH']))['PinnedSSH']
        # Worker init sends fixture and verifier flag through its initial private pipe.
        # Change only this imported test module's globals, never production sources.
        globals_=worker_type.__init__.__globals__
        original_read=worker_type.read
        original_write=worker_type.__init__
        def init(self,node,ssh,own,expected,role,fixture):
            globals_['FIXTURE']=fixture
            old_json=globals_['json']
            class JsonProxy:
                @staticmethod
                def dumps(value,*args,**kwargs):
                    if isinstance(value,dict) and value.get('role')=='receiver':value={**value,'external_verifier':True}
                    return old_json.dumps(value,*args,**kwargs)
                def __getattr__(self,name):return getattr(old_json,name)
            globals_['json']=JsonProxy()
            try:original_write(self,node,ssh,own,expected,role)
            finally:globals_['json']=old_json
        try:
            for node in ('node1','node2','node3'):
                via=connections[0].get_transport() if node=='node3' and configs[node].get('privateHost') else None
                connections.append(sshclass({**configs[node],'authTimeout':45},via))
            a,b,c,d=[base['keypair']() for _ in range(4)]
            def start(node,ssh,own,peer,role,fix):
                worker=object.__new__(worker_type);init(worker,node,ssh,own,peer,role,fix);workers.append(worker);return worker
            ra=start('node1',connections[0],a,b,'receiver',fa);ba=Broker(ra,fa,build/'verifier.mjs');brokers.append(ba)
            rb=start('node1',connections[0],d,c,'receiver',fb);bb=Broker(rb,fb,build/'verifier.mjs');brokers.append(bb)
            s2=start('node2',connections[1],b,a,'sender',fa)
            s3=start('node3',connections[2],c,d,'sender',fb)
            print('Две независимые карточки и две временные службы Tor готовы',flush=True)
            def deliver(sender,host):
                attempts=[]
                for _ in range(3):
                    value=sender.call({'op':'send','onion':host})
                    attempts.append(value.get('kind','sent' if value.get('sent') else 'unavailable'))
                    if value.get('sent') and value.get('pending')==0:return True
                    time.sleep(3)
                print('Delivery failures:',attempts,flush=True)
                return False
            result['tests']['node2VerifiedAndStored']=deliver(s2,ra.ready['onion']) and ba.call({'op':'count'})=={'count':1}
            print('node2:',result['tests']['node2VerifiedAndStored'],flush=True)
            result['tests']['node3VerifiedAndStored']=deliver(s3,rb.ready['onion']) and bb.call({'op':'count'})=={'count':1}
            print('node3:',result['tests']['node3VerifiedAndStored'],flush=True)
            wrong=s3.call({'op':'duplicate','onion':ra.ready['onion']})
            result['tests']['otherCertificateRejected']=not wrong.get('sent') and wrong.get('pending')==1 and ba.call({'op':'count'})=={'count':1}
            # Pending valid graph remains in the queue after the failed wrong-certificate attempt.
            result['tests']['pendingAfterWrongCertificateDelivered']=deliver(s3,rb.ready['onion']) and bb.call({'op':'count'})=={'count':1}
            bad=s2.call({'op':'forged','onion':ra.ready['onion']})
            result['tests']['forgedSignatureRejected']=not bad.get('sent') and bad.get('pending')==1 and ba.call({'op':'count'})=={'count':1}
            result['inputsUnchanged']=hash_inputs()==result['sourceSha256']
            result['accepted']=len(result['tests'])==5 and all(result['tests'].values()) and result['inputsUnchanged']
        finally:
            cleanup=True
            for worker in reversed(workers):
                try:worker.close()
                except Exception:cleanup=False
            for connection in reversed(connections):connection.close()
            result['testProcessesAndFilesCleaned']=cleanup
            output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    if not result['accepted'] or not result['testProcessesAndFilesCleaned']:raise RuntimeError('Проверка Tor не завершилась успешно')
    print('Проверка двух независимых карточек и сертификатов пройдена',flush=True)


if __name__=='__main__':main()
