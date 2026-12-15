"""Только QA: входящий документ через mTLS и отдельный временный Tor.

Строки JSON идут по закрытым stdin/stdout владельца. Тестовые сертификаты и
ключи создаются только во временном каталоге и никогда не выводятся в stderr.
Не устанавливать и не использовать этот протокол в пользовательском клиенте.
"""
import asyncio
import base64
import hashlib
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import secrets
import select
import ssl
import stat
import sys
import tempfile
import time

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

sys.path.insert(0,str(Path(__file__).resolve().parent))
from anonymous_tor_session import PrivateTorSession
from anonymous_tor_credentials import TorClientAuthLeases
from anonymous_personal_onion import PersonalOnion
from anonymous_reputation_transport import tor_socket
from bridge_tor import command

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


def prepared_peer():
    """Загрузить только заранее созданную синтетическую QA-пару из tmpfs."""
    root=Path(__file__).resolve().parent
    if not re.fullmatch(r'/dev/shm/altnet-gecko-child-qa\.[A-Za-z0-9]{8}',str(root)) or root.is_symlink():
        raise ValueError('invalid fixture directory')
    directory=root.lstat()
    if directory.st_uid!=0 or stat.S_IMODE(directory.st_mode)&0o022:raise ValueError('invalid fixture directory owner')
    certfile=root/'fixture-cert.pem';keyfile=root/'fixture-key.pem'
    for path in (certfile,keyfile):
        info=path.lstat()
        if not stat.S_ISREG(info.st_mode) or path.is_symlink() or info.st_uid!=0 or stat.S_IMODE(info.st_mode)&0o022 or info.st_nlink!=1 or info.st_size>8192:
            raise ValueError('invalid fixture file')
    if stat.S_IMODE(keyfile.lstat().st_mode)&0o007:raise ValueError('invalid fixture permissions')
    pem=certfile.read_bytes();private=serialization.load_pem_private_key(keyfile.read_bytes(),password=None)
    cert=x509.load_pem_x509_certificate(pem)
    public=private.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
    cert_public=cert.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
    if not secrets.compare_digest(public,cert_public):raise ValueError('fixture key mismatch')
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
        root=Path(temporary);server_cert=cert_pair(root,'server')
        client_cert=prepared_peer() if '--use-prepared-peer' in sys.argv else cert_pair(root,'client')
        connected=asyncio.get_running_loop().create_future();server=None;writer=None;client_reader=None;client_writer=None;accepted_writer=None
        active=False;lease=None;generation=0;send_task=None;open_task=None;used=False;received_id=None;stopping=False
        contexts=ExitStack();sessions=[];service=None;leases=None;accepted_done=asyncio.Event()

        async def close_writer(stream):
            if not stream:return
            stream.close()
            try:await asyncio.wait_for(stream.wait_closed(),5)
            except (OSError,ConnectionError):pass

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
                accepted_done.set()

        async def open_connection(ident):
            nonlocal server,writer,client_reader,client_writer,active,lease,generation,service,leases
            try:
                if '--delay-open' in sys.argv:await asyncio.sleep(1)
                def create_tor(mode):
                    obj=PrivateTorSession(mode=mode,current=lambda:not stopping,policy_current=lambda value:value==mode)
                    sessions.append(obj);return obj
                server_tor=create_tor('direct');client_tor=create_tor('direct');generator=create_tor('offline')
                deadline=time.monotonic()+120
                async def ready(item,network):
                    if not item.ready():return False
                    if not network:return True
                    try:
                        with item.controller() as (_,stream):
                            return b'status/circuit-established=1' in command(stream,b'GETINFO status/circuit-established').splitlines()
                    except (OSError,ValueError,RuntimeError):return False
                while not (await ready(server_tor,True) and await ready(client_tor,True) and await ready(generator,False)):
                    if time.monotonic()>deadline:raise TimeoutError('bootstrap')
                    await asyncio.sleep(.2)
                control,events=contexts.enter_context(server_tor.controller());command(events,b'SETEVENTS HS_DESC')
                secret=X25519PrivateKey.generate()
                raw=secret.private_bytes(serialization.Encoding.Raw,serialization.PrivateFormat.Raw,serialization.NoEncryption())
                public=secret.public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)
                service=PersonalOnion(server_tor.controller,base64.b32encode(public).rstrip(b'='),lambda *_:True,lambda:True,lambda:None,
                                      offline_controller=generator.controller)
                until=time.monotonic()+90;expected=service.host[:-6].encode('ascii');published=False
                while time.monotonic()<until:
                    if select.select([control],[],[],0)[0]:
                        line=events.readline(8192)
                        if not line:raise RuntimeError('descriptor watcher closed')
                        fields=line.split()
                        if len(fields)>=4 and fields[:3]==[b'650',b'HS_DESC',b'UPLOADED'] and fields[3]==expected:published=True;break
                    await asyncio.sleep(.2)
                if not published:raise TimeoutError('descriptor')
                server=await asyncio.start_server(accepted,sock=service.listener.dup(),ssl=context(server_cert,client_cert,True),limit=1024)
                leases=TorClientAuthLeases(client_tor);contexts.enter_context(leases.lease(service.host,raw))
                until=time.monotonic()+90;last_error=None
                while time.monotonic()<until:
                    try:
                        sock=await asyncio.wait_for(tor_socket(client_tor,service.host),min(35,until-time.monotonic()))
                        client_reader,client_writer=await asyncio.open_connection(sock=sock,ssl=context(client_cert,server_cert,False),server_hostname='')
                        break
                    except (OSError,ValueError,RuntimeError,asyncio.TimeoutError) as error:
                        last_error=error;await asyncio.sleep(4)
                if client_writer is None:raise RuntimeError('Tor route unavailable') from last_error
                _,writer=await asyncio.wait_for(connected,5)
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
                    stopping=True;active=False;lease=None;generation+=1
                    if open_task and not open_task.done():open_task.cancel();await asyncio.gather(open_task,return_exceptions=True)
                    if send_task and not send_task.done():send_task.cancel();await asyncio.gather(send_task,return_exceptions=True)
                    # The child owns all three private Tor processes. A live
                    # TLS reader must observe termination before lock ACK.
                    if leases:leases.close()
                    if accepted_writer:await asyncio.wait_for(accepted_done.wait(),10)
                    if writer:await close_writer(writer)
                    elif accepted_writer:await close_writer(accepted_writer)
                    if client_writer:await close_writer(client_writer)
                    if server:server.close();await server.wait_closed()
                    if service:service.close()
                    contexts.close()
                    for item in reversed(sessions):item.terminate()
                    if any((item._proc is not None and item._proc.poll() is None) or item._root.exists() for item in sessions):
                        raise RuntimeError('private Tor still active')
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
            stopping=True;active=False;lease=None
            if open_task and not open_task.done():open_task.cancel();await asyncio.gather(open_task,return_exceptions=True)
            if send_task and not send_task.done():send_task.cancel();await asyncio.gather(send_task,return_exceptions=True)
            if writer:writer.close()
            elif accepted_writer:accepted_writer.close()
            if client_writer:client_writer.close()
            if server:server.close();await server.wait_closed()
            if service:service.close()
            if leases:leases.close()
            contexts.close()
            for item in reversed(sessions):item.terminate()


if __name__=='__main__':
    try:asyncio.run(main())
    except Exception:sys.exit(1)
