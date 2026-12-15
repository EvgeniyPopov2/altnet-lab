"""Изолированное испытание подписей и доставки; не является клиентом AltNet."""
import asyncio
import base64
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import sqlite3
import ssl
import sys
import tempfile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
sys.path.insert(1,'/opt/altnet-browser/Browser/altnet-linux')
from anonymous_onion import lease
from anonymous_reputation_transport import Outbox, PROTOCOL, flush_one, serve_onion_listener


def write(row):print(json.dumps(row,separators=(',',':')),flush=True)
async def readline():return json.loads(await asyncio.to_thread(sys.stdin.readline))
def b64(value):return base64.urlsafe_b64decode(value+'='*((-len(value))%4))


def verified_fixture(token,fixture):
    """Проверка одной тестовой карточки; не заменяет проверку клиента."""
    try:
        prefix='alt://reputation-graph/v2/'
        assert token.startswith(prefix)
        graph=json.loads(b64(token[len(prefix):]));assert list(graph)==['events'] and len(graph['events'])==1
        event=graph['events'][0];prefix='alt://reputation/v2/'
        assert event.startswith(prefix)
        wrapper=json.loads(b64(event[len(prefix):]));assert set(wrapper)=={'card','signature'}
        assert wrapper['card']==fixture['card']
        header,payload,signature=wrapper['signature'].split('.')
        assert json.loads(b64(header))=={'alg':'EdDSA','typ':'altnet-reputation-v2+jws'}
        data=json.loads(b64(payload))
        assert data['profile']=='anon' and data['issuer']==fixture['sender'] and data['device']==fixture['device']
        assert data['card']==hashlib.sha256(fixture['card'].encode()).hexdigest()
        Ed25519PublicKey.from_public_bytes(b64(fixture['devicePublic'])).verify(b64(signature),(header+'.'+payload).encode())
        return True
    except Exception:return False


def cert_context(root,config,server):
    cert=root/'cert.pem';key=root/'key.pem'
    cert.write_text(config['own_cert']);key.write_text(config['own_key']);os.chmod(key,0o600)
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version=ctx.maximum_version=ssl.TLSVersion.TLSv1_3
    ctx.check_hostname=False;ctx.verify_mode=ssl.CERT_REQUIRED
    ctx.verify_flags|=getattr(ssl,'VERIFY_X509_PARTIAL_CHAIN',0)
    ctx.load_cert_chain(cert,key);ctx.load_verify_locations(cadata=config['expected_cert'])
    ctx.set_alpn_protocols([PROTOCOL])
    if server:ctx.num_tickets=0
    return ctx,ssl.PEM_cert_to_DER_cert(config['expected_cert'])


async def main():
    config=await readline();role=config['role'];fixture=config['fixture']
    assert verified_fixture(fixture['token'],fixture) and not verified_fixture(fixture['invalid'],fixture)
    with tempfile.TemporaryDirectory(prefix='altnet-signed-wire-',dir='/dev/shm') as temporary:
        root=Path(temporary);context,pinned=cert_context(root,config,role=='receiver')
        original_connect=socket.socket.connect
        def guarded_connect(sock,address):
            if sock.family!=socket.AF_UNIX:raise PermissionError('direct network prohibited')
            return original_connect(sock,address)
        socket.socket.connect=guarded_connect
        if role=='receiver':
            host,lease_channel,listeners=await asyncio.to_thread(lease,False,Path('/nonexistent'),return_only=True)
            db=sqlite3.connect(root/'received.sqlite',isolation_level=None)
            db.execute('CREATE TABLE received (id TEXT PRIMARY KEY, payload TEXT)')
            pending={}
            async def save_verified(ident,token):
                if config.get('external_verifier'):
                    # Тестовая связь по закреплённому SSH; не является IPC приложения.
                    request=secrets.token_hex(16)
                    future=asyncio.get_running_loop().create_future();pending[request]=future
                    write({'verify_request':request,'token':token})
                    try:valid=await asyncio.wait_for(future,60)
                    finally:pending.pop(request,None)
                    if not valid:return False
                elif not verified_fixture(token,fixture):return False
                db.execute('INSERT OR IGNORE INTO received VALUES (?,?)',(ident,token))
                return True
            standby=listeners[0].dup()
            server=await serve_onion_listener(listeners[0],context,pinned,current=lambda:True,save_verified=save_verified)
            write({'ready':True,'onion':host})
            try:
                while True:
                    command=await readline()
                    if command['op']=='count':write({'count':db.execute('SELECT COUNT(*) FROM received').fetchone()[0]})
                    elif command['op']=='verify_response':
                        future=pending.get(command['request'])
                        if future and not future.done():future.set_result(command.get('valid') is True)
                    elif command['op']=='pause':server.close();await server.wait_closed();write({'paused':True})
                    elif command['op']=='resume':
                        server=await serve_onion_listener(standby.dup(),context,pinned,current=lambda:True,save_verified=save_verified)
                        write({'resumed':True})
                    elif command['op']=='quit':break
                    else:raise ValueError('unknown request')
            finally:server.close();await server.wait_closed();standby.close();lease_channel.close();db.close()
        else:
            key=secrets.token_bytes(32);path=root/'out.sqlite';recipient='a'*64
            box=Outbox(path,key);ident=box.queue(recipient,fixture['token']);box.close();box=Outbox(path,key)
            try:
                write({'ready':True,'queued':len(box.pending(recipient))==1})
                while True:
                    command=await readline()
                    if command['op'] in ('send','duplicate','forged'):
                        if command['op']=='duplicate':box.queue(recipient,fixture['token'])
                        if command['op']=='forged':box.queue(recipient,fixture['invalid'])
                        try:
                            result=await flush_one(box,recipient,Path('/run/tor/socks'),command['onion'],context,pinned,current=lambda:True)
                            write({'sent':result==ident,'pending':len(box.pending(recipient))})
                        except Exception as error:write({'sent':False,'pending':len(box.pending(recipient)),'kind':type(error).__name__})
                    elif command['op']=='quit':break
                    else:raise ValueError('unknown request')
            finally:box.close()


try:asyncio.run(main())
except Exception:
    # Не записывать содержимое одноразовых ключей, карточек и адресов.
    write({'failure':True});sys.exit(1)
