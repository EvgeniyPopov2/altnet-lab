"""Изолированное QA: подписанный формат по mTLS внутри временного Tor.

Контакты, подписи и нативный CAS здесь не проверяются; значение token —
синтетическое. Настоящие пользовательские данные и системный Tor не нужны.
"""
import base64
import hashlib
import json
from pathlib import Path
import queue
import subprocess
import sys
import threading

from cryptography import x509
from cryptography.hazmat.primitives import serialization

ROOT=Path(__file__).resolve().parent
CHILD=ROOT/'private-tor-mtls-ingress-child.experimental.py'
TOKEN='alt://reputation/v1/c3ludGhldGlj'
WIRE=hashlib.sha256(TOKEN.encode('ascii')).hexdigest()


def main():
    cert=x509.load_pem_x509_certificate((ROOT/'fixture-cert.pem').read_bytes())
    expected=base64.urlsafe_b64encode(cert.public_bytes(serialization.Encoding.DER)).rstrip(b'=').decode('ascii')
    process=subprocess.Popen([sys.executable,'-I','-B',str(CHILD),'--use-prepared-peer'],
        stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,bufsize=1)
    messages=queue.Queue()
    def pump():
        try:
            for line in process.stdout:messages.put(json.loads(line))
        except Exception:messages.put({'error':'invalid child framing'})
        finally:messages.put(None)
    thread=threading.Thread(target=pump,daemon=True);thread.start()
    def send(row):process.stdin.write(json.dumps(row,separators=(',',':'))+'\n');process.stdin.flush()
    def read(timeout=20):
        row=messages.get(timeout=timeout)
        if row is None or 'error' in row:raise RuntimeError('child unavailable')
        return row
    try:
        send({'id':1,'op':'open'});ready=read(330)
        if ready.get('status')!='ready' or ready.get('id')!=1 or ready.get('peerDER')!=expected or ready.get('fixtureDER')!=expected:raise RuntimeError('mTLS fixture mismatch')
        lease=ready['lease'];generation=ready['generation']
        if len(lease)!=64 or generation!=1:raise RuntimeError('lease unavailable')
        send({'id':2,'op':'inject','wireId':WIRE,'token':TOKEN})
        if read()!={'id':2,'status':'inject-triggered'}:raise RuntimeError('fixture injection failed')
        received=read()
        if received!={'event':'received','lease':lease,'generation':generation,'peerDER':expected,'id':WIRE,'token':TOKEN}:
            raise RuntimeError('connection binding failed')
        send({'id':3,'op':'ack','lease':lease,'generation':generation,'wireId':WIRE,'delayMs':0})
        if read()!={'id':3,'status':'sent'}:raise RuntimeError('ack failed')
        send({'id':4,'op':'inject','wireId':WIRE,'token':TOKEN})
        if read()!={'id':4,'status':'inject-triggered'}:raise RuntimeError('retry fixture failed')
        if read()!={'event':'revoked','lease':lease,'generation':generation}:raise RuntimeError('retry not rejected')
        send({'id':5,'op':'lock'})
        if read(40)!={'id':5,'status':'closed'}:raise RuntimeError('close failed')
        if process.wait(timeout=20)!=0:raise RuntimeError('unclean child exit')
        if messages.get(timeout=10) is not None:raise RuntimeError('unexpected trailing data')
        print(json.dumps({'realPrivateTor':True,'realMtls':True,'preparedCert':True,'wireFromTls':True,
            'connectionDerMatchesPreparedCert':True,'exactLeaseAck':True,'replayRevoked':True,'privateChildrenStopped':True,
            'signedIntroVerified':False,'nativeCasVerified':False,'productEnabled':False}),flush=True)
    finally:
        if process.poll() is None:
            process.kill();process.wait(timeout=15)
        thread.join(timeout=3)
        if process.stdin and not process.stdin.closed:process.stdin.close()
        if process.stdout:process.stdout.close()
        if process.stderr:process.stderr.close()


if __name__=='__main__':main()
