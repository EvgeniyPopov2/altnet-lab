"""Только QA: входящий подписанный документ через loopback mTLS, без Tor.

Строки JSON идут по закрытым stdin/stdout владельца. Тестовые сертификаты и
ключи создаются только во временном каталоге и никогда не выводятся в stderr.
Не устанавливать и не использовать этот протокол в пользовательском клиенте.
"""
import asyncio
import base64
import hashlib
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import secrets
import ssl
import sys
import tempfile

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

HEX=re.compile(r'^[a-f0-9]{64}$')
TOKEN=re.compile(r'^alt://(?:reputation/v1|reputation-graph/v2)/[A-Za-z0-9_-]+$')
LIMIT=65536
FRAME_TIMEOUT=.5 if '--short-frame-timeout' in sys.argv else 30


def cert_pair(root,label):
    key=ed25519.Ed25519PrivateKey.generate()
    name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'Disposable AltNet QA '+label)])
    now=datetime.now(timezone.utc)
    cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=1))
          .not_valid_after(now+timedelta(days=1)).add_extension(x509.BasicConstraints(ca=False,path_length=None),critical=True)
          .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH,ExtendedKeyUsageOID.SERVER_AUTH]),critical=False)
          .sign(key,algorithm=None))
    pem=cert.public_bytes(serialization.Encoding.PEM)
    private=key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption())
    certfile=root/(label+'.pem');keyfile=root/(label+'.key')
    certfile.write_bytes(pem);keyfile.write_bytes(private);os.chmod(keyfile,0o600)
    return certfile,keyfile,pem,cert.public_bytes(serialization.Encoding.DER)


def context(own,peer,server):
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version=ctx.maximum_version=ssl.TLSVersion.TLSv1_3
    ctx.check_hostname=False;ctx.verify_mode=ssl.CERT_REQUIRED
    ctx.verify_flags|=getattr(ssl,'VERIFY_X509_PARTIAL_CHAIN',0)
    ctx.load_cert_chain(own[0],own[1]);ctx.load_verify_locations(cadata=peer[2].decode('ascii'))
    ctx.set_alpn_protocols(['altnet-qa-lease/1'])
    if server:ctx.num_tickets=0
    return ctx


def reply(ident,status,**data):
    sys.stdout.write(json.dumps({'id':ident,'status':status,**data},separators=(',',':'),ensure_ascii=True)+'\n')
    sys.stdout.flush()


def event_revoked(lease,generation):
    sys.stdout.write(json.dumps({'event':'revoked','lease':lease,'generation':generation},separators=(',',':'))+'\n')
    sys.stdout.flush()


def unique_pairs(items):
    result={}
    for key,value in items:
        if key in result:raise ValueError('duplicate key')
        result[key]=value
    return result


async def main():
    parent=Path('/dev/shm') if Path('/dev/shm').is_dir() else Path(os.environ.get('TEMP') or os.environ['TMP'])
    with tempfile.TemporaryDirectory(prefix='altnet-mtls-lease-',dir=parent) as temporary:
        root=Path(temporary);server_cert=cert_pair(root,'server');client_cert=cert_pair(root,'client')
        connected=asyncio.get_running_loop().create_future();server=None;writer=None;client_reader=None;client_writer=None;accepted_writer=None
        active=False;lease=None;generation=0;send_task=None;open_task=None;used=False;received_id=None

        async def accepted(reader,peer_writer):
            nonlocal active,lease,generation,accepted_writer,received_id
            if connected.done():peer_writer.close();return
            accepted_writer=peer_writer
            connected.set_result((reader,peer_writer))
            if server:server.close()
            try:
                # Exactly one bounded, complete ingress frame; wire cannot
                # assert sender/device or choose a peer certificate.
                header=await asyncio.wait_for(reader.readexactly(4),FRAME_TIMEOUT)
                size=int.from_bytes(header,'big')
                if not 1<=size<=LIMIT:raise ValueError('frame size')
                raw=await asyncio.wait_for(reader.readexactly(size),FRAME_TIMEOUT)
                value=json.loads(raw.decode('ascii'),object_pairs_hook=unique_pairs)
                if not isinstance(value,dict) or set(value)!={'id','token'}:raise ValueError('wire fields')
                ident,token=value['id'],value['token']
                if not isinstance(ident,str) or not HEX.fullmatch(ident) or not isinstance(token,str) or len(token)>60000 or not TOKEN.fullmatch(token):raise ValueError('wire format')
                if hashlib.sha256(token.encode('ascii')).hexdigest()!=ident:raise ValueError('wire hash')
                if not active or not lease or writer is not peer_writer or writer.is_closing():raise ValueError('inactive')
                tls=peer_writer.get_extra_info('ssl_object');der=tls.getpeercert(binary_form=True) if tls else None
                if not der or tls.version()!='TLSv1.3' or tls.selected_alpn_protocol()!='altnet-qa-lease/1':raise ValueError('TLS')
                received_id=ident
                encoded=base64.urlsafe_b64encode(der).rstrip(b'=').decode('ascii')
                sys.stdout.write(json.dumps({'event':'received','lease':lease,'generation':generation,'peerDER':encoded,'id':ident,'token':token},separators=(',',':'),ensure_ascii=True)+'\n');sys.stdout.flush()
                # A second frame, partial data, EOF or idle timeout revokes.
                await asyncio.wait_for(reader.read(1),FRAME_TIMEOUT)
            except (asyncio.TimeoutError,asyncio.IncompleteReadError,OSError,ConnectionError,ValueError,UnicodeError):pass
            finally:
                # This event refers to the same actual server-side TLS writer.
                if active and writer is peer_writer:
                    old,g=lease,generation;active=False;lease=None;generation+=1
                    if send_task and not send_task.done():send_task.cancel();await asyncio.gather(send_task,return_exceptions=True)
                    event_revoked(old,g)
                peer_writer.close()

        async def open_connection(ident):
            nonlocal server,writer,client_reader,client_writer,active,lease,generation
            try:
                if '--delay-open' in sys.argv:await asyncio.sleep(1)
                server=await asyncio.start_server(accepted,'127.0.0.1',0,ssl=context(server_cert,client_cert,True),limit=1024)
                if '--delay-after-listen' in sys.argv:
                    sys.stdout.write('{"event":"qa-open-paused"}\n');sys.stdout.flush();await asyncio.sleep(1)
                port=server.sockets[0].getsockname()[1]
                client_reader,client_writer=await asyncio.open_connection('127.0.0.1',port,ssl=context(client_cert,server_cert,False),server_hostname='')
                _,writer=await asyncio.wait_for(connected,5)
                if '--delay-after-tls' in sys.argv:
                    sys.stdout.write('{"event":"qa-open-paused"}\n');sys.stdout.flush();await asyncio.sleep(1)
                if server.is_serving():raise RuntimeError('extra connections possible')
                tls=writer.get_extra_info('ssl_object');der=tls.getpeercert(binary_form=True) if tls else None
                if not der or writer.is_closing() or tls.version()!='TLSv1.3' or tls.selected_alpn_protocol()!='altnet-qa-lease/1':raise RuntimeError('TLS')
                if not secrets.compare_digest(der,client_cert[3]):raise RuntimeError('peer')
                generation=1;lease=secrets.token_hex(32);active=True
                b64=lambda raw:base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')
                reply(ident,'ready',lease=lease,generation=generation,peerDER=b64(der),fixtureDER=b64(client_cert[3]))
            except asyncio.CancelledError:
                reply(ident,'cancelled');raise
            except Exception:
                reply(ident,'cancelled')

        async def ack(ident,wire,delay):
            nonlocal used
            try:
                await asyncio.sleep(delay/1000)
                if not active or not writer or writer.is_closing():raise RuntimeError('closed')
                used=True
                frame=json.dumps({'id':wire,'status':'saved'},separators=(',',':')).encode('ascii')
                writer.write(len(frame).to_bytes(4,'big')+frame);await asyncio.wait_for(writer.drain(),5)
                header=await asyncio.wait_for(client_reader.readexactly(4),5)
                if int.from_bytes(header,'big')!=len(frame) or await asyncio.wait_for(client_reader.readexactly(len(frame)),5)!=frame:raise RuntimeError('frame')
                if not active or writer.is_closing():raise RuntimeError('closed')
                reply(ident,'sent')
            except asyncio.CancelledError:
                reply(ident,'cancelled');raise
            except Exception:
                reply(ident,'cancelled')

        try:
            while True:
                line=await asyncio.to_thread(sys.stdin.readline,LIMIT+1)
                if not line:break
                if len(line)>LIMIT or not line.endswith('\n'):break
                try:value=json.loads(line,object_pairs_hook=unique_pairs)
                except ValueError:break
                if not isinstance(value,dict) or type(value.get('id')) is not int or not 1<=value['id']<=2147483647:break
                ident=value['id'];op=value.get('op')
                if op=='open' and set(value)=={'id','op'} and not active and not generation and open_task is None:
                    open_task=asyncio.create_task(open_connection(ident))
                elif op=='ack' and set(value)=={'id','op','lease','generation','wireId','delayMs'}:
                    if not active or used or send_task or not received_id or not isinstance(value['lease'],str) or not secrets.compare_digest(value['lease'],lease) or type(value['generation']) is not int or value['generation']!=generation or not isinstance(value['wireId'],str) or value['wireId']!=received_id or type(value['delayMs']) is not int or not 0<=value['delayMs']<=2000:break
                    send_task=asyncio.create_task(ack(ident,value['wireId'],value['delayMs']))
                elif op=='lock' and set(value)=={'id','op'}:
                    active=False;lease=None;generation+=1
                    if open_task and not open_task.done():open_task.cancel();await asyncio.gather(open_task,return_exceptions=True)
                    if send_task and not send_task.done():send_task.cancel();await asyncio.gather(send_task,return_exceptions=True)
                    if writer:writer.close();await asyncio.wait_for(writer.wait_closed(),5)
                    elif accepted_writer:accepted_writer.close();await asyncio.wait_for(accepted_writer.wait_closed(),5)
                    if client_writer:client_writer.close();await asyncio.wait_for(client_writer.wait_closed(),5)
                    if server:server.close();await server.wait_closed()
                    if '--hang-lock' in sys.argv:await asyncio.Event().wait()
                    reply(ident,'closed');return
                elif op=='drop' and set(value)=={'id','op'} and active and client_writer:
                    # Explicit QA fault injection; not a product operation.
                    client_writer.close();await asyncio.wait_for(client_writer.wait_closed(),5)
                    reply(ident,'drop-triggered')
                elif op=='inject' and set(value)=={'id','op','wireId','token'} and active and client_writer:
                    # The injection is only a disposable local peer fixture;
                    # the owner receives data solely after TLS read/validation.
                    frame=json.dumps({'id':value['wireId'],'token':value['token']},separators=(',',':'),ensure_ascii=True).encode('ascii')
                    if not 1<=len(frame)<=LIMIT:break
                    reply(ident,'inject-triggered');client_writer.write(len(frame).to_bytes(4,'big')+frame);await asyncio.wait_for(client_writer.drain(),5)
                elif op=='inject-extra' and set(value)=={'id','op','wireId','token'} and active and client_writer:
                    frame=json.dumps({'id':value['wireId'],'token':value['token'],'sender':'a'*64},separators=(',',':')).encode('ascii')
                    reply(ident,'inject-triggered');client_writer.write(len(frame).to_bytes(4,'big')+frame);await asyncio.wait_for(client_writer.drain(),5)
                elif op=='inject-oversize' and set(value)=={'id','op'} and active and client_writer:
                    reply(ident,'inject-triggered');client_writer.write((LIMIT+1).to_bytes(4,'big'));await asyncio.wait_for(client_writer.drain(),5)
                elif op=='inject-partial' and set(value)=={'id','op'} and active and client_writer:
                    reply(ident,'inject-triggered');client_writer.write((20).to_bytes(4,'big')+b'{');await asyncio.wait_for(client_writer.drain(),5)
                elif op=='flood' and set(value)=={'id','op'} and active and client_writer:
                    # The receiver must revoke after the first unexpected byte.
                    reply(ident,'flood-triggered')
                    client_writer.write(b'x'*8192);await asyncio.wait_for(client_writer.drain(),5)
                else:break
        finally:
            active=False;lease=None
            if open_task and not open_task.done():open_task.cancel();await asyncio.gather(open_task,return_exceptions=True)
            if send_task and not send_task.done():send_task.cancel();await asyncio.gather(send_task,return_exceptions=True)
            if writer:writer.close()
            elif accepted_writer:accepted_writer.close()
            if client_writer:client_writer.close()
            if server:server.close();await server.wait_closed()


if __name__=='__main__':
    try:asyncio.run(main())
    except Exception:sys.exit(1)
