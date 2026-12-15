"""QA receiver: mTLS peer over a dedicated pre-provisioned personal onion.

No product accounts or system Tor are used. Privileged parent is responsible
for binding the emitted peer DER/lease to a verified intro and CAS before ACK.
"""
import asyncio
import base64
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import stat
import sys
import time

from cryptography import x509
from cryptography.hazmat.primitives import serialization

sys.path.insert(0,str(Path(__file__).resolve().parent))
from anonymous_tor_session import PrivateTorSession
from anonymous_personal_onion import PersonalOnion
from anonymous_reputation_transport import PROTOCOL
from bridge_tor import command

HEX=re.compile(r'^[a-f0-9]{64}$')
TOKEN=re.compile(r'^alt://(?:reputation/v1|reputation-graph/v2)/[A-Za-z0-9_-]+$')
LIMIT=65536


def emit(ident,status,**data):
    sys.stdout.write(json.dumps({'id':ident,'status':status,**data},separators=(',',':'),ensure_ascii=True)+'\n');sys.stdout.flush()


def event(value):sys.stdout.write(json.dumps(value,separators=(',',':'),ensure_ascii=True)+'\n');sys.stdout.flush()
def b64(raw):return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')
def unique_pairs(items):
    out={}
    for key,value in items:
        if key in out:raise ValueError('duplicate key')
        out[key]=value
    return out


def fixture():
    root=Path(__file__).resolve().parent
    if not re.fullmatch(r'/dev/shm/altnet-gecko-child-qa\.[A-Za-z0-9]{8}',str(root)) or root.is_symlink():raise ValueError('invalid QA directory')
    directory=root.lstat()
    if directory.st_uid!=0 or stat.S_IMODE(directory.st_mode)&0o022:raise ValueError('invalid QA ownership')
    files=('fixture-server-cert.pem','fixture-server-key.pem','fixture-onion-key','fixture-onion-host',
           'fixture-clientauth-public','fixture-sender-cert.pem')
    for name in files:
        path=root/name;info=path.lstat()
        if not stat.S_ISREG(info.st_mode) or path.is_symlink() or info.st_uid!=0 or info.st_nlink!=1 or info.st_size>8192 or stat.S_IMODE(info.st_mode)&0o022:raise ValueError('invalid QA file')
        if name in ('fixture-server-key.pem','fixture-onion-key') and stat.S_IMODE(info.st_mode)&0o007:raise ValueError('invalid QA secret permissions')
    cert=root/'fixture-server-cert.pem';key=root/'fixture-server-key.pem'
    private=serialization.load_pem_private_key(key.read_bytes(),password=None);server=x509.load_pem_x509_certificate(cert.read_bytes())
    pub=lambda obj:obj.public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
    if not secrets.compare_digest(pub(private.public_key()),pub(server.public_key())):raise ValueError('key mismatch')
    peerpem=(root/'fixture-sender-cert.pem').read_text(encoding='ascii')
    peer=x509.load_pem_x509_certificate(peerpem.encode('ascii')).public_bytes(serialization.Encoding.DER)
    onion=(root/'fixture-onion-host').read_text(encoding='ascii').strip()
    private_onion=(root/'fixture-onion-key').read_bytes().strip()
    auth=(root/'fixture-clientauth-public').read_bytes().strip()
    return cert,key,peerpem,peer,onion,private_onion,auth


def context(cert,key,peerpem):
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.minimum_version=ctx.maximum_version=ssl.TLSVersion.TLSv1_3
    ctx.verify_mode=ssl.CERT_REQUIRED;ctx.verify_flags|=getattr(ssl,'VERIFY_X509_PARTIAL_CHAIN',0)
    ctx.load_cert_chain(cert,key);ctx.load_verify_locations(cadata=peerpem);ctx.set_alpn_protocols([PROTOCOL]);ctx.num_tickets=0
    return ctx


async def main():
    os.umask(0o077)
    cert,key,peerpem,expected,onion,private_onion,auth=fixture()
    tor=None;generator=None;service=None;server=None;writer=None;accepted_writer=None
    active=False;stopping=False;lease=None;generation=0;received_id=None;used=False;opening=None;sending=None
    loop=asyncio.get_running_loop();accepted_done=asyncio.Event();connected=loop.create_future()

    def onion_closed():
        # PersonalOnion's watcher can invoke this on a different thread. A
        # DEL_ONION alone does not close an accepted application connection.
        nonlocal active,lease,generation
        if stopping or not active:return
        old,current=lease,generation;active=False;lease=None;generation+=1
        if writer:
            try:
                raw=writer.get_extra_info('socket')
                if raw:raw.shutdown(socket.SHUT_RDWR)
            except (OSError,ConnectionError):pass
        def finish():
            if sending and not sending.done():sending.cancel()
            if writer:writer.close()
            event({'event':'revoked','lease':old,'generation':current})
        try:loop.call_soon_threadsafe(finish)
        except RuntimeError:pass
    async def accepted(reader,peer_writer):
        nonlocal active,lease,generation,writer,accepted_writer,received_id
        if connected.done():peer_writer.close();return
        accepted_writer=peer_writer;connected.set_result(peer_writer)
        if server:server.close()
        try:
            # Wait for the owner's bind before peer sends a document.
            header=await asyncio.wait_for(reader.readexactly(4),330)
            length=int.from_bytes(header,'big')
            if not 1<=length<=LIMIT:raise ValueError('frame size')
            raw=await asyncio.wait_for(reader.readexactly(length),20)
            packet=json.loads(raw.decode('ascii'),object_pairs_hook=unique_pairs)
            if not isinstance(packet,dict) or set(packet)!={'id','token'}:raise ValueError('wire fields')
            ident,token=packet['id'],packet['token']
            if not isinstance(ident,str) or not HEX.fullmatch(ident) or not isinstance(token,str) or len(token)>60000 or not TOKEN.fullmatch(token):raise ValueError('wire format')
            if hashlib.sha256(token.encode('ascii')).hexdigest()!=ident or not active or not lease or writer is not peer_writer or writer.is_closing():raise ValueError('wire inactive')
            tls=peer_writer.get_extra_info('ssl_object');der=tls.getpeercert(binary_form=True) if tls else None
            if not der or not secrets.compare_digest(der,expected) or tls.version()!='TLSv1.3' or tls.selected_alpn_protocol()!=PROTOCOL:raise ValueError('TLS')
            received_id=ident;event({'event':'received','lease':lease,'generation':generation,'peerDER':b64(der),'id':ident,'token':token})
            await asyncio.wait_for(reader.read(1),330)
        except (asyncio.TimeoutError,asyncio.IncompleteReadError,OSError,ConnectionError,ValueError,UnicodeError):pass
        finally:
            if active and writer is peer_writer:
                old,g=lease,generation;active=False;lease=None;generation+=1
                if sending and not sending.done():sending.cancel();await asyncio.gather(sending,return_exceptions=True)
                event({'event':'revoked','lease':old,'generation':g})
            peer_writer.close();accepted_done.set()

    async def open_listener(ident):
        nonlocal tor,generator,service,server,writer,active,lease,generation
        try:
            tor=PrivateTorSession(mode='direct',current=lambda:not stopping,policy_current=lambda mode:mode=='direct')
            generator=PrivateTorSession(mode='offline',current=lambda:not stopping,policy_current=lambda mode:mode=='offline')
            deadline=time.monotonic()+180
            while time.monotonic()<deadline:
                if tor.ready() and generator.ready():
                    try:
                        with tor.controller() as (_,stream):
                            if b'status/circuit-established=1' in command(stream,b'GETINFO status/circuit-established').splitlines():break
                    except (OSError,ValueError,RuntimeError):pass
                await asyncio.sleep(.2)
            else:raise TimeoutError('Tor unavailable')
            service=PersonalOnion(tor.controller,auth,lambda *_:True,lambda:not stopping,onion_closed,
                offline_controller=generator.controller,private_key=private_onion,expected_host=onion)
            server=await asyncio.start_server(accepted,sock=service.listener.dup(),ssl=context(cert,key,peerpem),limit=1024)
            writer=await asyncio.wait_for(connected,330)
            tls=writer.get_extra_info('ssl_object');der=tls.getpeercert(binary_form=True) if tls else None
            if not der or writer.is_closing() or not secrets.compare_digest(der,expected) or tls.version()!='TLSv1.3' or tls.selected_alpn_protocol()!=PROTOCOL:raise ValueError('TLS')
            generation=1;lease=secrets.token_hex(32);active=True
            emit(ident,'ready',lease=lease,generation=1,peerDER=b64(der),fixtureDER=b64(expected))
        except asyncio.CancelledError:emit(ident,'cancelled');raise
        except Exception:emit(ident,'cancelled')

    async def acknowledge(ident,wire,delay):
        nonlocal used
        try:
            await asyncio.sleep(delay/1000)
            if not active or not writer or writer.is_closing():raise ValueError('closed')
            used=True;data=json.dumps({'id':wire,'status':'saved'},separators=(',',':')).encode('ascii')
            writer.write(len(data).to_bytes(4,'big')+data);await asyncio.wait_for(writer.drain(),10)
            if not active or writer.is_closing():raise ValueError('closed')
            emit(ident,'sent')
        except asyncio.CancelledError:emit(ident,'cancelled');raise
        except Exception:emit(ident,'cancelled')

    async def close_writer(stream):
        if not stream:return
        stream.close()
        try:await asyncio.wait_for(stream.wait_closed(),5)
        except (OSError,ConnectionError):pass

    try:
        while True:
            raw=await asyncio.to_thread(sys.stdin.readline,LIMIT+1)
            if not raw or len(raw)>LIMIT or not raw.endswith('\n'):break
            try:value=json.loads(raw,object_pairs_hook=unique_pairs)
            except ValueError:break
            if not isinstance(value,dict) or type(value.get('id')) is not int or not 1<=value['id']<=2147483647:break
            ident=value['id'];op=value.get('op')
            if op=='open' and set(value)=={'id','op'} and opening is None:opening=asyncio.create_task(open_listener(ident))
            elif op=='ack' and set(value)=={'id','op','lease','generation','wireId','delayMs'}:
                if not active or used or sending or not received_id or not isinstance(value['lease'],str) or not secrets.compare_digest(value['lease'],lease) or type(value['generation']) is not int or value['generation']!=generation or value['wireId']!=received_id or type(value['delayMs']) is not int or not 0<=value['delayMs']<=2000:break
                sending=asyncio.create_task(acknowledge(ident,value['wireId'],value['delayMs']))
            elif op=='lock' and set(value)=={'id','op'}:
                stopping=True;active=False;lease=None;generation+=1
                if opening and not opening.done():opening.cancel();await asyncio.gather(opening,return_exceptions=True)
                if sending and not sending.done():sending.cancel();await asyncio.gather(sending,return_exceptions=True)
                if writer:await close_writer(writer)
                elif accepted_writer:await close_writer(accepted_writer)
                if accepted_writer:await asyncio.wait_for(accepted_done.wait(),10)
                if server:server.close();await server.wait_closed()
                if service:service.close()
                if generator:generator.terminate()
                if tor:tor.terminate()
                if any(item and ((item._proc and item._proc.poll() is None) or item._root.exists()) for item in (generator,tor)):raise RuntimeError('Tor not stopped')
                emit(ident,'closed');return
            elif op=='stop-onion' and set(value)=={'id','op'} and active and service:
                # Deliberate fault injection for the isolated transport test.
                service.close();emit(ident,'onion-stopped')
            else:break
    finally:
        stopping=True;active=False;lease=None
        if opening and not opening.done():opening.cancel();await asyncio.gather(opening,return_exceptions=True)
        if sending and not sending.done():sending.cancel();await asyncio.gather(sending,return_exceptions=True)
        if writer:writer.close()
        elif accepted_writer:accepted_writer.close()
        if server:server.close();await server.wait_closed()
        if service:service.close()
        if generator:generator.terminate()
        if tor:tor.terminate()


try:asyncio.run(main())
except Exception:sys.exit(1)
