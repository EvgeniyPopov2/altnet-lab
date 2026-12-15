"""Disposable stdio child owning private Tor processes, test only.

One synthetic ping/echo uses an authenticated onion stream. On lock it closes
the stream and waits for every private Tor process; never touches system Tor,
application profiles, or persistent secrets. Direct Tor policy is test-only.
"""
import asyncio
import base64
from contextlib import ExitStack
import json
from pathlib import Path
import re
import select
import sys
import time

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

sys.path.insert(0,str(Path(__file__).resolve().parent))
from anonymous_tor_session import PrivateTorSession
from anonymous_tor_credentials import TorClientAuthLeases
from anonymous_personal_onion import PersonalOnion
from anonymous_reputation_transport import tor_socket
from bridge_tor import command

ID=re.compile(r'^[a-f0-9]{64}$')


async def main():
    active=True;contexts=ExitStack();sessions=[];listener=None;service=None;leases=None;client_writer=None;client_reader=None
    async def accepted(reader,writer):
        try:
            data=await reader.readexactly(64);writer.write(data);await writer.drain();await reader.read()
        except (OSError,ConnectionError,asyncio.IncompleteReadError):pass
        finally:
            writer.close()
            try:await writer.wait_closed()
            except (OSError,ConnectionError):pass
    def reply(ident,status):
        sys.stdout.write(json.dumps({'id':ident,'status':status},separators=(',',':'))+'\n');sys.stdout.flush()
    def session(mode):
        value=PrivateTorSession(mode=mode,current=lambda:active,policy_current=lambda p:p==mode)
        sessions.append(value);return value
    async def ready(item,network):
        if not item.ready():return False
        if not network:return True
        try:
            with item.controller() as (_,stream):
                return b'status/circuit-established=1' in command(stream,b'GETINFO status/circuit-established').splitlines()
        except (OSError,ValueError,RuntimeError):return False
    async def initialize():
        nonlocal listener,service,leases,client_reader,client_writer
        server=session('direct');client=session('direct');generator=session('offline')
        deadline=time.monotonic()+120
        while not (await ready(server,True) and await ready(client,True) and await ready(generator,False)):
            if time.monotonic()>deadline:raise TimeoutError('bootstrap')
            await asyncio.sleep(.2)
        control,events=contexts.enter_context(server.controller());command(events,b'SETEVENTS HS_DESC')
        private=X25519PrivateKey.generate()
        raw=private.private_bytes(serialization.Encoding.Raw,serialization.PrivateFormat.Raw,serialization.NoEncryption())
        public=private.public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)
        service=PersonalOnion(server.controller,base64.b32encode(public).rstrip(b'='),lambda *_:True,lambda:True,lambda:None,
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
        listener=await asyncio.start_server(accepted,sock=service.listener.dup())
        leases=TorClientAuthLeases(client);contexts.enter_context(leases.lease(service.host,raw))
        until=time.monotonic()+90
        while time.monotonic()<until:
            try:
                sock=await asyncio.wait_for(tor_socket(client,service.host),min(35,until-time.monotonic()))
                client_reader,client_writer=await asyncio.open_connection(sock=sock);return
            except (OSError,ValueError,RuntimeError,asyncio.TimeoutError):await asyncio.sleep(4)
        raise TimeoutError('onion route')
    async def send(ident,wire):
        try:
            await init
            if not active:raise RuntimeError('closed')
            client_writer.write(wire.encode('ascii'));await client_writer.drain()
            if await asyncio.wait_for(client_reader.readexactly(64),30)!=wire.encode('ascii'):raise RuntimeError('bad echo')
            if not active:raise RuntimeError('closed')
            reply(ident,'sent')
        except asyncio.CancelledError:
            reply(ident,'cancelled');raise
        except Exception:
            reply(ident,'cancelled')
    init=asyncio.create_task(initialize());pending=None
    try:
        while True:
            line=await asyncio.to_thread(sys.stdin.readline)
            if not line or len(line)>2048:break
            try:value=json.loads(line)
            except ValueError:break
            if not isinstance(value,dict) or not isinstance(value.get('id'),int) or value['id']<1:break
            ident=value['id'];op=value.get('op')
            if op=='send' and set(value)=={'id','op','wireId','delayMs'}:
                if not isinstance(value['wireId'],str) or not ID.fullmatch(value['wireId']) or value['delayMs']!=0 or pending:break
                pending=asyncio.create_task(send(ident,value['wireId']))
            elif op=='lock' and set(value)=={'id','op'}:
                active=False
                if pending and not pending.done():pending.cancel();await asyncio.gather(pending,return_exceptions=True)
                if not init.done():init.cancel();await asyncio.gather(init,return_exceptions=True)
                # Shutting down the owned client Tor must close the open stream.
                if leases:leases.close()
                if client_reader:
                    try:tail=await asyncio.wait_for(client_reader.read(1),8)
                    except (OSError,ConnectionError):tail=b''
                    if tail!=b'':raise RuntimeError('Tor stream survived lock')
                if client_writer:
                    client_writer.close()
                    try:await client_writer.wait_closed()
                    except (OSError,ConnectionError):pass
                if listener:listener.close();await listener.wait_closed()
                if service:service.close()
                contexts.close()
                for item in reversed(sessions):item.terminate()
                if any(item._proc is not None and item._proc.poll() is None or item._root.exists() for item in sessions):
                    raise RuntimeError('Tor process still alive')
                reply(ident,'closed');return
            else:break
    finally:
        active=False
        if pending and not pending.done():pending.cancel();await asyncio.gather(pending,return_exceptions=True)
        if not init.done():init.cancel();await asyncio.gather(init,return_exceptions=True)
        if client_writer:client_writer.close()
        if listener:listener.close();await listener.wait_closed()
        if service:service.close()
        if leases:leases.close()
        contexts.close()
        for item in reversed(sessions):item.terminate()


if __name__=='__main__':asyncio.run(main())
