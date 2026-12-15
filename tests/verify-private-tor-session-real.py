"""Живой Tor-тест отдельного владельца; не проверяет аккаунт или UI.

Запускается только в изолированном тестовом окружении с явной политикой direct.
Существующий системный Tor и профили не используются и не изменяются.
"""
import asyncio
import base64
from contextlib import ExitStack
from pathlib import Path
import select
import secrets
import runpy
import sys
import tempfile
import time

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'browser/tor-browser/linux'))
sys.path.insert(0,str(ROOT/'scripts'))
from anonymous_tor_session import PrivateTorSession
from anonymous_tor_credentials import TorClientAuthLeases
from anonymous_personal_onion import PersonalOnion
from anonymous_reputation_transport import tor_socket
from bridge_tor import command


class TestPrivateTor:
    def __init__(self,root,offline=False):
        # Test fixture explicitly chooses direct Tor. This is not a trusted
        # source of the real user's bridge policy and must never be shipped.
        self.offline=offline
        self.mode='offline' if offline else 'direct'
        self.session=PrivateTorSession(mode=self.mode,current=lambda:True,policy_current=lambda mode:mode==self.mode)

    @property
    def socks(self):
        return self.session

    def controller(self):
        return self.session.controller()

    def control_ready(self):
        return self.session.ready()

    def ready(self):
        if not self.session.ready():return False
        try:
            with self.session.controller() as (_,stream):
                return b'status/circuit-established=1' in command(stream,b'GETINFO status/circuit-established').splitlines()
        except (OSError,ValueError,RuntimeError):return False

    def close(self):
        self.session.terminate()


successes=0


async def connect(proxy,host):
    global successes
    sock=await tor_socket(proxy,host)
    reader,writer=await asyncio.open_connection(sock=sock)
    try:
        writer.write(b'ping');await writer.drain()
        if await asyncio.wait_for(reader.readexactly(4),15)!=b'pong':return False
        successes+=1
        if successes==2:
            # While a genuine onion stream is still open, stop only this owner.
            # Tor process termination must end the stream; it cannot fall back.
            proxy.terminate()
            try:tail=await asyncio.wait_for(reader.read(1),5)
            except (OSError,ConnectionError):tail=b''
            if tail!=b'':raise RuntimeError('private stream survived owner stop')
            print('PRIVATE_OWNER_CLOSED_ACTIVE_STREAM',flush=True)
        return True
    finally:
        writer.close()
        try:await writer.wait_closed()
        except (OSError,ConnectionError):pass


async def unauthorised_status(proxy,host):
    reader,writer=await asyncio.open_unix_connection(str(proxy.socks))
    try:
        writer.write(b'\x05\x01\x02');await writer.drain()
        if await reader.readexactly(2)!=b'\x05\x02':raise RuntimeError('SOCKS negotiation failed')
        isolation=secrets.token_hex(16).encode('ascii');name=b'<torS0X>0'
        writer.write(b'\x01'+bytes([len(name)])+name+bytes([len(isolation)])+isolation);await writer.drain()
        if await reader.readexactly(2)!=b'\x01\x00':raise RuntimeError('SOCKS isolation failed')
        encoded=host.encode('ascii')
        writer.write(b'\x05\x01\x00\x03'+bytes([len(encoded)])+encoded+b'\x01\xbb');await writer.drain()
        reply=await reader.readexactly(4)
        if reply[0]!=5:raise RuntimeError('SOCKS response invalid')
        return reply[1]
    finally:
        writer.close();await writer.wait_closed()


async def stream_only():
    """Проверяет остановку уже открытого потока; это не тест подписи оценки."""
    with tempfile.TemporaryDirectory(prefix='alt-session-stream-',dir='/dev/shm') as temp:
        root=Path(temp)
        with ExitStack() as cleanup:
            server=TestPrivateTor(root/'server');cleanup.callback(server.close)
            client=TestPrivateTor(root/'client');cleanup.callback(client.close)
            generator=TestPrivateTor(root/'offline',offline=True);cleanup.callback(generator.close)
            deadline=time.monotonic()+180
            while not (server.ready() and client.ready() and generator.control_ready()):
                if time.monotonic()>=deadline:raise TimeoutError('private Tor bootstrap')
                await asyncio.sleep(.2)
            print('Two isolated Tor processes bootstrapped',flush=True)
            event_control,event_stream=cleanup.enter_context(server.controller())
            command(event_stream,b'SETEVENTS HS_DESC')
            private=X25519PrivateKey.generate()
            raw=private.private_bytes(serialization.Encoding.Raw,serialization.PrivateFormat.Raw,serialization.NoEncryption())
            pub=private.public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)
            service=PersonalOnion(server.controller,base64.b32encode(pub).rstrip(b'='),
                lambda *_:True,lambda:True,lambda:None,offline_controller=generator.controller)
            cleanup.callback(service.close)
            def wait_published():
                until=time.monotonic()+150
                expected=service.host[:-6].encode('ascii')
                while time.monotonic()<until:
                    if not select.select([event_control],[],[],1)[0]:continue
                    line=event_stream.readline(8192)
                    if not line:raise RuntimeError('descriptor watcher closed')
                    parts=line.split()
                    if len(parts)>=4 and parts[:3]==[b'650',b'HS_DESC',b'UPLOADED'] and parts[3]==expected:return True
                return False
            if not await asyncio.to_thread(wait_published):raise TimeoutError('onion descriptor was not uploaded')
            print('PERSONAL_DESCRIPTOR_UPLOADED',flush=True)
            writers=set()
            async def accepted(reader,writer):
                writers.add(writer)
                try:
                    if await reader.readexactly(4)==b'ping':
                        writer.write(b'pong');await writer.drain()
                        await reader.read()
                except (OSError,ConnectionError,asyncio.IncompleteReadError):pass
                finally:
                    writers.discard(writer);writer.close()
            listener=await asyncio.start_server(accepted,sock=service.listener.dup())
            leases=TorClientAuthLeases(client.session)
            try:
                with leases.lease(service.host,raw):
                    stream=None
                    # Отдельный Tor нередко получает дескриптор не сразу; три
                    # быстрых отказа не доказывают недоступность маршрута.
                    deadline=time.monotonic()+150
                    for attempt in range(12):
                        if time.monotonic()>=deadline:break
                        try:
                            sock=await asyncio.wait_for(tor_socket(client.session,service.host),min(35,deadline-time.monotonic()))
                            reader,writer=await asyncio.open_connection(sock=sock)
                            writer.write(b'ping');await writer.drain()
                            if await asyncio.wait_for(reader.readexactly(4),15)!=b'pong':raise RuntimeError('invalid reply')
                            stream=(reader,writer);break
                        except (OSError,ValueError,RuntimeError,asyncio.TimeoutError,asyncio.IncompleteReadError):
                            print('RETRY_ERROR:'+str(attempt+1)+':TorRouteUnavailable',flush=True)
                            await asyncio.sleep(4)
                    if stream is None:raise RuntimeError('authorised Tor stream unavailable')
                    print('Authorised client exchanged data over Tor',flush=True)
                    reader,writer=stream
                    leases.close()
                    try:tail=await asyncio.wait_for(reader.read(1),5)
                    except (OSError,ConnectionError):tail=b''
                    if tail!=b'':raise RuntimeError('stream survived owner stop')
                    print('PRIVATE_OWNER_CLOSED_ACTIVE_STREAM',flush=True)
                    writer.close()
                    try:await writer.wait_closed()
                    except (OSError,ConnectionError):pass
            finally:
                leases.close()
                for writer in tuple(writers):writer.close()
                listener.close();await listener.wait_closed()


if __name__=='__main__':
    try:
        PrivateTorSession(mode='bridge',current=lambda:True,policy_current=lambda _:True)
        raise RuntimeError('unsupported bridge policy accepted')
    except ValueError:
        print('UNSUPPORTED_BRIDGE_POLICY_REJECTED',flush=True)
    if sys.argv[1:]==['--stream-only']:
        asyncio.run(stream_only())
    elif not sys.argv[1:]:
        existing=runpy.run_path(str(ROOT/'tests/verify-personal-onion-real.py'))
        scope=existing['main'].__globals__
        scope['TestTor']=TestPrivateTor
        scope['connect']=connect
        scope['unauthorised_status']=unauthorised_status
        asyncio.run(existing['main']())
    else:raise ValueError('Недопустимый режим теста')
