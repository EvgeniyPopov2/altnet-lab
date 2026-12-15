"""Disposable Tor-only personal onion test; no user configuration is touched.

Two private test Tor processes and all their files live in tmpfs. The test
contains no product account, route exchange, UI or device-sync integration.
"""
import asyncio
import base64
from contextlib import contextmanager
import os
from pathlib import Path
import runpy
import socket
import subprocess
import sys
import tempfile
import threading
import time

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'browser/tor-browser/linux'))
sys.path.insert(0,str(ROOT/'scripts'))
from bridge_tor import command
from contact_sync import Mailbox
api=runpy.run_path(str(ROOT/'browser/tor-browser/linux/anonymous_personal_onion.py'))
wire=runpy.run_path(str(ROOT/'browser/tor-browser/linux/anonymous_reputation_transport.py'))


class TestTor:
    def __init__(self,root,offline=False):
        root.mkdir(mode=0o700)
        self.root=root;self.socks=root/'socks';self.address=root/'control.addr';self.cookie=root/'cookie'
        torrc=root/'torrc';torrc.write_text('')
        self.process=subprocess.Popen(['/usr/sbin/tor','-f',str(torrc),'--DataDirectory',str(root/'data'),
            '--ClientOnly','1','--DisableNetwork',('1' if offline else '0'),
            '--SocksPort','unix:'+str(self.socks)+' IsolateSOCKSAuth ExtendedErrors',
            '--ControlPort','auto','--ControlPortWriteToFile',str(self.address),'--CookieAuthentication','1',
            '--CookieAuthFile',str(self.cookie),'--AvoidDiskWrites','1','--SafeLogging','1',
            '--Log','notice stdout'],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

    @contextmanager
    def controller(self):
        address=self.address.read_text().strip()
        if not address.startswith('PORT=127.0.0.1:'):raise ValueError('bad private controller')
        port=int(address.rsplit(':',1)[1]);cookie=self.cookie.read_bytes()
        if len(cookie)!=32:raise ValueError('bad private cookie')
        with socket.create_connection(('127.0.0.1',port),5) as control,control.makefile('rwb',buffering=0) as stream:
            command(stream,b'AUTHENTICATE '+cookie.hex().encode());yield control,stream

    def control_ready(self):
        if self.process.poll() is not None:raise RuntimeError('private Tor exited')
        if not self.address.exists() or not self.cookie.exists():return False
        try:
            with self.controller() as (_,stream):
                command(stream,b'GETCONF DisableNetwork')
                return True
        except (OSError,ValueError,RuntimeError):return False

    def ready(self):
        if self.process.poll() is not None:raise RuntimeError('private Tor exited')
        if not self.address.exists() or not self.cookie.exists() or not self.socks.exists():return False
        try:
            with self.controller() as (_,stream):
                return b'status/circuit-established=1' in command(stream,b'GETINFO status/circuit-established').splitlines()
        except (OSError,ValueError,RuntimeError):return False

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:self.process.wait(8)
            except subprocess.TimeoutExpired:self.process.kill();self.process.wait(5)


async def connect(proxy,host):
    # Test-only allowance of the private Tor's tmpfs Unix socket.
    namespace=wire['tor_socket'].__globals__;original=namespace['allowed_proxies']
    namespace['allowed_proxies']=lambda:(proxy,)
    try:
        sock=await wire['tor_socket'](proxy,host)
        reader,writer=await asyncio.open_connection(sock=sock)
        try:
            writer.write(b'ping');await writer.drain()
            return await asyncio.wait_for(reader.readexactly(4),15)==b'pong'
        finally:writer.close();await writer.wait_closed()
    finally:namespace['allowed_proxies']=original


async def unauthorised_status(proxy,host):
    """Use Tor's extended SOCKS errors to prove a missing client key.

    A mere timeout or generic refusal does not establish access control.
    The only address passed to SOCKS is the onion name, resolved by Tor.
    """
    reader,writer=await asyncio.open_unix_connection(str(proxy))
    try:
        writer.write(b'\x05\x01\x02');await writer.drain()
        if await reader.readexactly(2)!=b'\x05\x02':raise RuntimeError('SOCKS negotiation failed')
        secret=os.urandom(16).hex().encode('ascii');name=b'<torS0X>0'
        writer.write(b'\x01'+bytes([len(name)])+name+bytes([len(secret)])+secret);await writer.drain()
        if await reader.readexactly(2)!=b'\x01\x00':raise RuntimeError('SOCKS isolation failed')
        encoded=host.encode('ascii')
        writer.write(b'\x05\x01\x00\x03'+bytes([len(encoded)])+encoded+b'\x01\xbb');await writer.drain()
        reply=await reader.readexactly(4)
        if reply[0]!=5:raise RuntimeError('SOCKS response invalid')
        return reply[1]
    finally:
        writer.close();await writer.wait_closed()


async def retry(proxy,host):
    for attempt in range(3):
        try:
            if await asyncio.wait_for(connect(proxy,host),45):return True
        except (OSError,ValueError,RuntimeError,asyncio.TimeoutError,asyncio.IncompleteReadError) as error:
            print("RETRY_ERROR:"+str(attempt+1)+":"+type(error).__name__,flush=True)
            await asyncio.sleep(2)
    return False


async def main():
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix='alt-personal-onion-',dir='/dev/shm') as temporary:
        root=Path(temporary);server=TestTor(root/'s');client=TestTor(root/'c')
        service=None;offline=None;attacker=None;listener_task=None;store=None;authorised=False
        try:
            start=time.monotonic()
            while not (server.ready() and client.ready()):
                if time.monotonic()-start>180:raise TimeoutError('private Tor bootstrap')
                await asyncio.sleep(1)
            print('Two isolated Tor processes bootstrapped',flush=True)
            offline=TestTor(root/'offline',offline=True)
            start=time.monotonic()
            while not offline.control_ready():
                if time.monotonic()-start>30:raise TimeoutError('offline key generator startup')
                await asyncio.sleep(.2)
            private=X25519PrivateKey.generate()
            raw_private=private.private_bytes(serialization.Encoding.Raw,serialization.PrivateFormat.Raw,serialization.NoEncryption())
            public=private.public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)
            auth=base64.b32encode(public).rstrip(b'=')
            store=Mailbox(root/'keys.sqlite',os.urandom(32));seen=[];active={'value':True};writers=set()
            def persist(host,key,pub):
                record={'host':host,'key':key.decode('ascii'),'public':pub.decode('ascii')}
                prior=store.get('personal-onion','fixture')
                if prior is not None:return prior==record
                store.put('personal-onion','','fixture',record,2**63-1,8)
                return store.get('personal-onion','fixture')==record
            loop=asyncio.get_running_loop()
            def close_connections():
                def stop_writers():
                    for writer in tuple(writers):writer.close()
                loop.call_soon_threadsafe(stop_writers)
            service=api['PersonalOnion'](server.controller,auth,persist,lambda:active['value'],close_connections,
                                         offline_controller=offline.controller)
            saved=store.get('personal-onion','fixture')
            assert saved and saved['key'].encode() not in (root/'keys.sqlite').read_bytes()
            old_host=service.host
            async def accept(reader,writer):
                writers.add(writer)
                try:
                    if await asyncio.wait_for(reader.readexactly(4),10)==b'ping':writer.write(b'pong');await writer.drain()
                except Exception:pass
                finally:writers.discard(writer);writer.close()
            listener=await asyncio.start_server(accept,sock=service.listener.dup())
            try:
                # Establish the working service first so a directory publication
                # delay cannot masquerade as an authorization failure.
                with client.controller() as (_,stream):
                    stream.write(b'ONION_CLIENT_AUTH_ADD '+service.host[:-6].encode()+b' x25519:'+base64.b64encode(raw_private)+b'\r\n')
                    reply=stream.readline(8192)
                    if not reply.startswith((b'250 ',b'251 ',b'252 ')):
                        raise RuntimeError('client authorization rejected')
                    print('CLIENT_AUTH_RESULT:'+reply[:3].decode('ascii'),flush=True)
                    command(stream,b'HSFETCH '+service.host[:-6].encode())
                    authorised=await retry(client.socks,service.host)
                print('SERVICE_AFTER_AUTH:'+('closed' if service.closed else 'open'),flush=True)
                assert authorised
                print('Authorised client exchanged data over Tor',flush=True)
                # A separate, clean Tor cannot reuse the decrypted descriptor or
                # the client's in-memory credential. Keep at most three Tor
                # processes by stopping the offline generator first.
                offline.close();offline=None
                attacker=TestTor(root/'attacker')
                start=time.monotonic()
                while not attacker.ready():
                    if time.monotonic()-start>180:raise TimeoutError('independent Tor bootstrap')
                    await asyncio.sleep(1)
                try:
                    status=await asyncio.wait_for(unauthorised_status(attacker.socks,service.host),90)
                    print('UNAUTHORISED_SOCKS:'+format(status,'02X'),flush=True)
                    if status!=0xF4:raise RuntimeError('missing client auth denial not established')
                finally:
                    attacker.close();attacker=None
                print('Client authorization and real Tor connection verified',flush=True)
            finally:
                listener.close();await listener.wait_closed();service.close();service=None
            # Saved Tor key must recover the same onion service after owner restart.
            offline=TestTor(root/'offline2',offline=True)
            start=time.monotonic()
            while not offline.control_ready():
                if time.monotonic()-start>30:raise TimeoutError('offline key validator startup')
                await asyncio.sleep(.2)
            service=api['PersonalOnion'](server.controller,auth,persist,lambda:active['value'],close_connections,
                                         offline_controller=offline.controller,private_key=saved['key'].encode(),expected_host=old_host)
            assert service.host==old_host
            listener=await asyncio.start_server(accept,sock=service.listener.dup())
            try:assert await retry(client.socks,service.host)
            finally:
                active['value']=False
                deadline=time.monotonic()+3
                while not service.closed and time.monotonic()<deadline:await asyncio.sleep(.05)
                assert service.closed and service.listener.fileno()==-1
                listener.close();await listener.wait_closed()
            print('Same onion restored; lock stopped the service',flush=True)
        finally:
            if service:service.close()
            if store:store.db.close()
            if offline:offline.close()
            if attacker:attacker.close()
            client.close();server.close()


if __name__=='__main__':
    try:asyncio.run(main())
    except Exception as error:
        # Report only the error class and source line, never routes or keys.
        import traceback
        frame=traceback.extract_tb(error.__traceback__)[-1]
        print('TEST_ERROR:'+type(error).__name__+':'+Path(frame.filename).name+':'+str(frame.lineno),flush=True)
        sys.exit(1)
