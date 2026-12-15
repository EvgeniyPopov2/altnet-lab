"""QA transport worker: three VMs, disposable private Tor/mTLS only.

No product identity, UI, signed intro, real account or CAS is exercised.
Only public test certificates and public client-auth keys cross the SSH test
control channel. All private key material remains on its originating VM.
"""
import asyncio
import base64
from contextlib import ExitStack
from datetime import datetime,timedelta,timezone
import json
import os
from pathlib import Path
import secrets
import select
import socket
import ssl
import sys
import tempfile
import time

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from cryptography.x509.oid import ExtendedKeyUsageOID,NameOID

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from anonymous_tor_session import PrivateTorSession
from anonymous_tor_credentials import TorClientAuthLeases
from anonymous_personal_onion import PersonalOnion
from anonymous_reputation_transport import Outbox,PROTOCOL,flush_one,_token,_read,_write,_pin
from bridge_tor import command


def emit(value):print(json.dumps(value,separators=(',',':'),ensure_ascii=True),flush=True)
async def line():
    raw=await asyncio.to_thread(sys.stdin.readline,16385)
    if not raw or len(raw)>16384 or not raw.endswith('\n'):return {'op':'quit'}
    return json.loads(raw)


def cert_pair(root,label):
    key=ed25519.Ed25519PrivateKey.generate();name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'Disposable AltNet transport '+label)])
    now=datetime.now(timezone.utc)
    cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=1))
          .not_valid_after(now+timedelta(days=1)).add_extension(x509.BasicConstraints(ca=False,path_length=None),critical=True)
          .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH,ExtendedKeyUsageOID.SERVER_AUTH]),critical=False)
          .sign(key,algorithm=None))
    pem=cert.public_bytes(serialization.Encoding.PEM)
    secret=key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption())
    cp=root/(label+'.pem');kp=root/(label+'.key');cp.write_bytes(pem);kp.write_bytes(secret);os.chmod(kp,0o600)
    return cp,kp,pem,cert.public_bytes(serialization.Encoding.DER)


def context(own,peer_pem,server):
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version=ctx.maximum_version=ssl.TLSVersion.TLSv1_3
    ctx.check_hostname=False;ctx.verify_mode=ssl.CERT_REQUIRED
    ctx.verify_flags|=getattr(ssl,'VERIFY_X509_PARTIAL_CHAIN',0)
    ctx.load_cert_chain(own[0],own[1]);ctx.load_verify_locations(cadata=peer_pem)
    ctx.set_alpn_protocols([PROTOCOL])
    if server:ctx.num_tickets=0
    return ctx


async def wait_ready(item,network=True):
    deadline=time.monotonic()+180
    while time.monotonic()<deadline:
        if item.ready():
            if not network:return
            try:
                with item.controller() as (_,stream):
                    if b'status/circuit-established=1' in command(stream,b'GETINFO status/circuit-established').splitlines():return
            except (OSError,ValueError,RuntimeError):pass
        await asyncio.sleep(.2)
    raise TimeoutError('private Tor unavailable')


async def sender(initial,root):
    own=cert_pair(root,'sender')
    auth=X25519PrivateKey.generate()
    secret=auth.private_bytes(serialization.Encoding.Raw,serialization.PrivateFormat.Raw,serialization.NoEncryption())
    public=auth.public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)
    tor=PrivateTorSession(mode='direct',current=lambda:True,policy_current=lambda mode:mode=='direct')
    box=None
    try:
        await wait_ready(tor)
        box=Outbox(root/'out.sqlite',secrets.token_bytes(32));recipient='a'*64
        token='alt://reputation/v1/'+('bm9kZTI' if initial['node']=='node2' else 'bm9kZTM')
        ident=box.queue(recipient,token)
        # The Tor process is the only internet-facing component: this worker
        # can connect solely to Unix sockets, including the owned SOCKS socket.
        original=socket.socket.connect
        def guarded(sock,address):
            if sock.family!=socket.AF_UNIX:raise PermissionError('direct network prohibited')
            return original(sock,address)
        socket.socket.connect=guarded
        emit({'ready':True,'clientCert':own[2].decode('ascii'),
              'authPublic':base64.b32encode(public).rstrip(b'=').decode('ascii'),'queued':True})
        while True:
            request=await line()
            if request.get('op')=='quit':break
            if request.get('op')!='send' or set(request)!={'op','onion','serverCert'}:raise ValueError('bad request')
            peer=request['serverCert'];cert=x509.load_pem_x509_certificate(peer.encode('ascii'))
            expected=cert.public_bytes(serialization.Encoding.DER)
            try:
                with TorClientAuthLeases(tor).lease(request['onion'],secret):
                    result=await flush_one(box,recipient,tor,request['onion'],context(own,peer,False),expected,current=lambda:True)
                emit({'sent':result==ident,'pending':len(box.pending(recipient))})
            except Exception as error:emit({'sent':False,'pending':len(box.pending(recipient)),'kind':type(error).__name__})
    finally:
        if box:box.close()
        tor.terminate()


async def receiver(initial,root):
    peers=initial['peers'];assert set(peers)=={'node2','node3'}
    own=cert_pair(root,'receiver');active=True;services=[];servers=[];writers=set();saved={}
    tor=PrivateTorSession(mode='direct',current=lambda:active,policy_current=lambda mode:mode=='direct')
    generator=PrivateTorSession(mode='offline',current=lambda:active,policy_current=lambda mode:mode=='offline')
    stack=ExitStack()
    try:
        await wait_ready(tor);await wait_ready(generator,False)
        control,events=stack.enter_context(tor.controller());command(events,b'SETEVENTS HS_DESC')
        destinations={}
        for node in ('node2','node3'):
            entry=peers[node];assert set(entry)=={'clientCert','authPublic'}
            cert=x509.load_pem_x509_certificate(entry['clientCert'].encode('ascii'))
            expected=cert.public_bytes(serialization.Encoding.DER)
            service=PersonalOnion(tor.controller,entry['authPublic'].encode('ascii'),lambda *_:True,
                lambda:active,lambda:None,offline_controller=generator.controller)
            services.append(service)
            async def accepted(reader,writer,expected=expected,node=node):
                writers.add(writer)
                try:
                    _pin(writer,expected)
                    packet=await _read(reader)
                    if not active or not isinstance(packet,dict) or set(packet)!={'id','token'} or packet['id']!=_token(packet['token']):raise ValueError('invalid packet')
                    # Isolated in-memory test stand-in: no signature/CAS claim.
                    prior=saved.get(packet['id'])
                    if prior is not None and prior!=node:raise ValueError('unexpected duplicate')
                    saved[packet['id']]=node
                    await _write(writer,{'id':packet['id'],'status':'saved'})
                except Exception:pass
                finally:
                    writers.discard(writer);writer.close()
                    try:await writer.wait_closed()
                    except (OSError,ConnectionError):pass
            servers.append(await asyncio.start_server(accepted,sock=service.listener.dup(),ssl=context(own,entry['clientCert'],True),limit=65536))
            destinations[node]={'onion':service.host,'serverCert':own[2].decode('ascii')}
        # No controller returns a route before both temporary descriptors are published.
        pending={service.host[:-6].encode('ascii') for service in services};deadline=time.monotonic()+180
        while pending and time.monotonic()<deadline:
            if select.select([control],[],[],0)[0]:
                raw=events.readline(8192)
                if not raw:raise RuntimeError('descriptor watcher closed')
                fields=raw.split()
                if len(fields)>=4 and fields[:3]==[b'650',b'HS_DESC',b'UPLOADED']:pending.discard(fields[3])
            await asyncio.sleep(.2)
        if pending:raise TimeoutError('descriptor unavailable')
        emit({'ready':True,'destinations':destinations})
        while True:
            request=await line()
            if request.get('op')=='quit':break
            if request.get('op')=='counts':emit({'node2':list(saved.values()).count('node2'),'node3':list(saved.values()).count('node3')})
            else:raise ValueError('bad request')
    finally:
        active=False
        for server in servers:server.close()
        for server in servers:await server.wait_closed()
        for writer in tuple(writers):writer.close()
        for service in services:service.close()
        stack.close();generator.terminate();tor.terminate()


async def main():
    os.umask(0o077);initial=await line()
    with tempfile.TemporaryDirectory(prefix='altnet-three-tor-',dir='/dev/shm') as temporary:
        root=Path(temporary)
        if initial.get('role')=='sender' and initial.get('node') in ('node2','node3'):await sender(initial,root)
        elif initial.get('role')=='receiver':await receiver(initial,root)
        else:raise ValueError('invalid role')


try:asyncio.run(main())
except Exception:
    # Never print ephemeral credentials, routes, certificates or wire data.
    emit({'failure':True});sys.exit(1)
