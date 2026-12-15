"""QA sender: свои временные ключи и отдельный Tor; не клиент AltNet."""
import asyncio
import base64
from contextlib import ExitStack
from datetime import datetime,timedelta,timezone
import json
import os
from pathlib import Path
import re
import secrets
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

sys.path.insert(0,str(Path(__file__).resolve().parent))
from anonymous_tor_session import PrivateTorSession
from anonymous_tor_credentials import TorClientAuthLeases
from anonymous_reputation_transport import PROTOCOL,tor_socket,_pin,_read,_write,_token
from bridge_tor import command

ID=re.compile(r'^[a-f0-9]{64}$')
MAX=65536


def emit(ident,status,**data):
    sys.stdout.write(json.dumps({'id':ident,'status':status,**data},separators=(',',':'),ensure_ascii=True)+'\n');sys.stdout.flush()


def pair(root):
    key=ed25519.Ed25519PrivateKey.generate();name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'Disposable AltNet QA sender')])
    now=datetime.now(timezone.utc)
    cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=1))
          .not_valid_after(now+timedelta(days=1)).add_extension(x509.BasicConstraints(ca=False,path_length=None),critical=True)
          .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH,ExtendedKeyUsageOID.SERVER_AUTH]),critical=False)
          .sign(key,algorithm=None))
    cp=root/'cert.pem';kp=root/'key.pem'
    cp.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    kp.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()));os.chmod(kp,0o600)
    return cp,kp,cert.public_bytes(serialization.Encoding.DER)


def context(own,peer_der):
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT);ctx.minimum_version=ctx.maximum_version=ssl.TLSVersion.TLSv1_3
    ctx.check_hostname=False;ctx.verify_mode=ssl.CERT_REQUIRED;ctx.verify_flags|=getattr(ssl,'VERIFY_X509_PARTIAL_CHAIN',0)
    ctx.load_cert_chain(own[0],own[1]);ctx.load_verify_locations(cadata=ssl.DER_cert_to_PEM_cert(peer_der));ctx.set_alpn_protocols([PROTOCOL])
    return ctx


def unique_pairs(items):
    out={}
    for key,value in items:
        if key in out:raise ValueError('duplicate key')
        out[key]=value
    return out


async def verified_tor_connection(tor,onion,own,server_der,current,*,timeout=90,retry_delay=4):
    """Never return a writer until the exact live TLS peer pin succeeds."""
    until=time.monotonic()+timeout
    while time.monotonic()<until:
        sock=None;candidate=None
        try:
            sock=await asyncio.wait_for(tor_socket(tor,onion),min(35,until-time.monotonic()))
            candidate_reader,candidate=await asyncio.wait_for(
                asyncio.open_connection(sock=sock,ssl=context(own,server_der),server_hostname=''),
                min(30,until-time.monotonic()))
            _pin(candidate,server_der)
            if not current() or candidate.is_closing():raise RuntimeError('route unavailable')
            return candidate_reader,candidate
        except (OSError,ValueError,RuntimeError,asyncio.TimeoutError):
            if candidate:
                candidate.close()
                try:await asyncio.wait_for(candidate.wait_closed(),5)
                except asyncio.TimeoutError:raise
                except (OSError,ConnectionError):pass
                # A candidate that does not confirm closure prevents retry.
            elif sock:sock.close()
            await asyncio.sleep(min(retry_delay,max(0,until-time.monotonic())))
        except asyncio.CancelledError:
            if candidate:
                candidate.close()
                try:await asyncio.wait_for(candidate.wait_closed(),5)
                except asyncio.TimeoutError:raise
                except (OSError,ConnectionError):pass
            elif sock:sock.close()
            raise
    raise TimeoutError('verified Tor route unavailable')


async def main():
    os.umask(0o077)
    scratch=Path('/dev/shm') if Path('/dev/shm').is_dir() else Path(os.environ.get('TEMP') or os.environ['TMP']) if sys.platform=='win32' else None
    if scratch is None:raise RuntimeError('QA tmpfs unavailable')
    with tempfile.TemporaryDirectory(prefix='altnet-external-sender-',dir=scratch) as temporary:
        root=Path(temporary);own=pair(root);auth=X25519PrivateKey.generate()
        auth_private=auth.private_bytes(serialization.Encoding.Raw,serialization.PrivateFormat.Raw,serialization.NoEncryption())
        auth_public=auth.public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)
        tor=None;leases=None;stack=ExitStack();reader=None;writer=None;active=True;running=None;used=False;identity=False
        original_connect=socket.socket.connect
        def guarded_connect(sock,address):
            if sock.family!=socket.AF_UNIX:raise PermissionError('direct network prohibited')
            return original_connect(sock,address)
        socket.socket.connect=guarded_connect
        b64=lambda raw:base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')
        async def open_route(ident,onion,server_der):
            nonlocal tor,leases,reader,writer
            try:
                # Only this subprocess owns its ephemeral direct-policy Tor.
                tor=PrivateTorSession(mode='direct',current=lambda:active,policy_current=lambda mode:mode=='direct')
                deadline=time.monotonic()+180
                while time.monotonic()<deadline:
                    if tor.ready():
                        try:
                            with tor.controller() as (_,stream):
                                if b'status/circuit-established=1' in command(stream,b'GETINFO status/circuit-established').splitlines():break
                        except (OSError,ValueError,RuntimeError):pass
                    await asyncio.sleep(.2)
                else:raise TimeoutError('Tor unavailable')
                leases=TorClientAuthLeases(tor);stack.enter_context(leases.lease(onion,auth_private))
                reader,writer=await verified_tor_connection(tor,onion,own,server_der,lambda:active)
                if not active:raise RuntimeError('route unavailable')
                emit(ident,'connected')
            except asyncio.CancelledError:emit(ident,'cancelled');raise
            except Exception:emit(ident,'cancelled')

        async def send_wire(ident,wire,token):
            try:
                if not active or not writer or writer.is_closing() or _token(token)!=wire:raise ValueError('inactive')
                await _write(writer,{'id':wire,'token':token})
                response=await _read(reader)
                if not active or response!={'id':wire,'status':'saved'}:raise ValueError('ack failed')
                emit(ident,'sent')
            except asyncio.CancelledError:emit(ident,'cancelled');raise
            except Exception:emit(ident,'cancelled')

        try:
            while True:
                raw=await asyncio.to_thread(sys.stdin.readline,MAX+1)
                if not raw or len(raw)>MAX or not raw.endswith('\n'):break
                try:value=json.loads(raw,object_pairs_hook=unique_pairs)
                except ValueError:break
                if not isinstance(value,dict) or type(value.get('id')) is not int or not 1<=value['id']<=2147483647:break
                ident=value['id'];op=value.get('op')
                if op=='identity' and set(value)=={'id','op'} and not identity:
                    identity=True;emit(ident,'ready',certificate=b64(own[2]),authPublic=base64.b32encode(auth_public).rstrip(b'=').decode('ascii').lower())
                elif op=='connect' and set(value)=={'id','op','onion','serverDER'} and identity and not tor and not running:
                    try:
                        encoded=value['serverDER'];der=base64.urlsafe_b64decode(encoded+'='*((-len(encoded))%4))
                        if b64(der)!=encoded or not 128<=len(der)<=8192:break
                        x509.load_der_x509_certificate(der)
                    except Exception:break
                    running=asyncio.create_task(open_route(ident,value['onion'],der))
                elif op=='send' and set(value)=={'id','op','wireId','token'} and writer and running and running.done() and not used:
                    if not isinstance(value['wireId'],str) or not ID.fullmatch(value['wireId']) or not isinstance(value['token'],str):break
                    used=True;running=asyncio.create_task(send_wire(ident,value['wireId'],value['token']))
                elif op=='lock' and set(value)=={'id','op'}:
                    active=False
                    if running and not running.done():running.cancel();await asyncio.gather(running,return_exceptions=True)
                    if leases:leases.close()
                    if writer:
                        writer.close()
                        try:await asyncio.wait_for(writer.wait_closed(),5)
                        except (OSError,ConnectionError):pass
                    stack.close()
                    if tor:tor.terminate()
                    if tor and ((tor._proc is not None and tor._proc.poll() is None) or tor._root.exists()):raise RuntimeError('Tor not stopped')
                    emit(ident,'closed');return
                else:break
        finally:
            active=False
            if running and not running.done():running.cancel();await asyncio.gather(running,return_exceptions=True)
            if writer:writer.close()
            if leases:leases.close()
            stack.close()
            if tor:tor.terminate()


if __name__=='__main__':
    try:asyncio.run(main())
    except Exception:sys.exit(1)
