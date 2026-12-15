"""Disposable synthetic Tor wire worker; no user account or private keys in output."""
import asyncio
import json
import os
from pathlib import Path
import secrets
import socket
import sqlite3
import ssl
import sys
import tempfile

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
sys.path.insert(1,'/opt/altnet-browser/Browser/altnet-linux')
from anonymous_onion import lease
from anonymous_reputation_transport import Outbox, PROTOCOL, flush_one, serve_onion_listener


def write(row):
    print(json.dumps(row,separators=(',',':')),flush=True)


async def readline():
    return json.loads(await asyncio.to_thread(sys.stdin.readline))


def cert_context(root, config, server):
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
    config=await readline()
    role=config['role']
    # All temporary identity material lives in RAM and is destroyed on exit.
    with tempfile.TemporaryDirectory(prefix='altnet-anon-rep-test-',dir='/dev/shm') as temporary:
        root=Path(temporary);context,pinned=cert_context(root,config,role=='receiver')
        bad_context=None
        if role=='sender' and 'bad_cert' in config:
            bad_context,_=cert_context(root,{**config,'own_cert':config['bad_cert'],'own_key':config['bad_key']},False)
        original_connect=socket.socket.connect
        def guarded_connect(sock,address):
            if sock.family!=socket.AF_UNIX:
                raise PermissionError('direct network prohibited')
            return original_connect(sock,address)
        socket.socket.connect=guarded_connect
        if role=='receiver':
            host,lease_channel,listeners=await asyncio.to_thread(lease,False,Path('/nonexistent'),return_only=True)
            db=sqlite3.connect(root/'received.sqlite',isolation_level=None)
            db.execute('CREATE TABLE received (id TEXT PRIMARY KEY, payload TEXT)')
            async def save_verified(ident,token):
                # Synthetic fixture only: production must verify the sender's
                # current contact card and the AltNet document signature here.
                if token!='alt://reputation/v1/synthetic-vm-fixture':return False
                db.execute('INSERT OR IGNORE INTO received VALUES (?,?)',(ident,token))
                return True
            standby=listeners[0].dup()
            server=await serve_onion_listener(listeners[0],context,pinned,current=lambda:True,save_verified=save_verified)
            write({'ready':True,'onion':host})
            try:
                while True:
                    command=await readline()
                    if command['op']=='count':write({'count':db.execute('SELECT COUNT(*) FROM received').fetchone()[0]})
                    elif command['op']=='pause':
                        server.close();await server.wait_closed();write({'paused':True})
                    elif command['op']=='resume':
                        server=await serve_onion_listener(standby.dup(),context,pinned,current=lambda:True,save_verified=save_verified)
                        write({'resumed':True})
                    elif command['op']=='quit':break
                    else:raise ValueError('unknown request')
            finally:
                server.close();await server.wait_closed();standby.close();lease_channel.close();db.close()
        else:
            key=secrets.token_bytes(32);path=root/'out.sqlite';recipient='a'*64
            box=Outbox(path,key)
            ident=box.queue(recipient,'alt://reputation/v1/synthetic-vm-fixture');box.close()
            box=Outbox(path,key)
            try:
                write({'ready':True,'queued':len(box.pending(recipient))==1})
                while True:
                    command=await readline()
                    if command['op']=='send':
                        try:
                            result=await flush_one(box,recipient,Path('/run/tor/socks'),command['onion'],context,pinned,current=lambda:True)
                            write({'sent':result==ident,'pending':len(box.pending(recipient))})
                        except Exception:
                            write({'sent':False,'pending':len(box.pending(recipient))})
                    elif command['op']=='duplicate':
                        box.queue(recipient,'alt://reputation/v1/synthetic-vm-fixture')
                        try:
                            selected=bad_context if command.get('bad') else context
                            if selected is None:raise ValueError('bad identity absent')
                            result=await flush_one(box,recipient,Path('/run/tor/socks'),command['onion'],selected,pinned,current=lambda:True)
                            write({'sent':result==ident,'pending':len(box.pending(recipient))})
                        except Exception as error:
                            write({'sent':False,'pending':len(box.pending(recipient)),'kind':type(error).__name__})
                    elif command['op']=='quit':break
                    else:raise ValueError('unknown request')
            finally:box.close()


try:
    asyncio.run(main())
except Exception:
    # A test failure is reported without logging certificate material or hosts.
    write({'failure':True})
    sys.exit(1)
