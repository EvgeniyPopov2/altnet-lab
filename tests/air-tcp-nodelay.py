"""Keep media/control TCP noncoalescing, including sockets passed into asyncio.

The unit cases exercise the actual bound_socket function. --native additionally
reads real outgoing/listening/accepted options before and after asyncio/TLS and
exchanges >4KiB in each direction on ::1/lo only. Requires SO_BINDTODEVICE
capability; no product profile, Tor, Yggdrasil or public endpoint is contacted.
"""
import argparse
import ast
import asyncio
from tempfile import TemporaryDirectory
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import ssl
import stat
import subprocess
import sys

SOURCE=Path(__file__).resolve().parents[1]/'browser/tor-browser/linux/voice_transport.py'


def bound_function(data, socket_module=socket):
    tree=ast.parse(data)
    selected=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='bound_socket']
    if len(selected)!=1:raise ValueError('Missing actual bound_socket function')
    scope={'socket':socket_module}
    exec(compile(ast.Module(body=selected,type_ignores=[]),'exact-reviewed-bound_socket','exec'),scope)
    return scope['bound_socket']


def socket_state(sock):
    return {'family':int(sock.family),'type':int(sock.type),'pythonProto':int(sock.proto),
            'nodelay':sock.getsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY),
            'ipv6Only':sock.getsockopt(socket.IPPROTO_IPV6,socket.IPV6_V6ONLY),
            'boundDevice':sock.getsockopt(socket.SOL_SOCKET,socket.SO_BINDTODEVICE,32).rstrip(b'\0').decode('ascii'),
            'localHost':sock.getsockname()[0],
            'localPortIsEphemeral':sock.getsockname()[1]>0}


async def connected_case(bound, contexts=None):
    listener=client=accepted=None
    tasks=[];writers=[];accept_task=open_task=None
    report={'kind':'tls13' if contexts else 'asyncio_plain','sockets':{}}
    try:
        route={'interface':'lo','source':'::1','peer':'::1','port':0}
        listener=bound(route,True)
        listener.listen(2)
        report['sockets']['listenerBeforeAccept']=socket_state(listener)
        port=listener.getsockname()[1]
        client=bound({**route,'port':port},False)
        report['sockets']['outgoingBeforeConnect']=socket_state(client)
        loop=asyncio.get_running_loop()
        connect=asyncio.create_task(loop.sock_connect(client,('::1',port)));tasks.append(connect)
        accepted,remote=await asyncio.wait_for(loop.sock_accept(listener),4)
        await asyncio.wait_for(connect,4)
        if remote[0]!='::1':raise RuntimeError('Unexpected loopback peer')
        report['sockets']['acceptedBeforeTransport']=socket_state(accepted)
        report['sockets']['outgoingBeforeTransport']=socket_state(client)
        incoming=asyncio.StreamReader(limit=16384)
        protocol=asyncio.StreamReaderProtocol(incoming)
        server_kwargs={'ssl':contexts[0],'ssl_handshake_timeout':4} if contexts else {}
        client_kwargs={'ssl':contexts[1],'server_hostname':'','ssl_handshake_timeout':4} if contexts else {}
        accept_task=asyncio.create_task(loop.connect_accepted_socket(lambda:protocol,accepted,**server_kwargs))
        open_task=asyncio.create_task(asyncio.open_connection(sock=client,limit=16384,**client_kwargs))
        tasks.extend([accept_task,open_task])
        (transport,_),(reader,writer)=await asyncio.wait_for(asyncio.gather(accept_task,open_task),6)
        client=accepted=None  # Ownership was transferred to the two transports.
        server_writer=asyncio.StreamWriter(transport,protocol,incoming,loop)
        writers.extend([writer,server_writer])
        report['sockets']['outgoingAfterTransport']=socket_state(writer.get_extra_info('socket'))
        report['sockets']['acceptedAfterTransport']=socket_state(server_writer.get_extra_info('socket'))
        payload=bytes(range(251))*23  # More than4KiB, with a nonempty final chunk.
        reply=payload[::-1]
        async def send_fragments(outgoing,body):
            outgoing.write(body[:4096]);await outgoing.drain()
            outgoing.write(body[4096:]);await outgoing.drain()
        await asyncio.wait_for(asyncio.gather(send_fragments(writer,payload),send_fragments(server_writer,reply)),4)
        got_server,got_client=await asyncio.wait_for(asyncio.gather(incoming.readexactly(len(payload)),reader.readexactly(len(reply))),4)
        report['payloadBytes']=len(payload)
        report['bothDirectionsByteIdentical']=got_server==payload and got_client==reply
        if contexts:
            report['tlsVersions']=[w.get_extra_info('ssl_object').version() for w in writers]
        report['allNodelayEnabled']=all(s['nodelay']==1 for s in report['sockets'].values())
        report['allTcpProtocolExplicit']=all(s['pythonProto']==socket.IPPROTO_TCP for s in report['sockets'].values())
        report['routeBindingsPreserved']=all(s['ipv6Only']==1 and s['boundDevice']=='lo' and s['localHost']=='::1' for s in report['sockets'].values())
        return report
    finally:
        for task in tasks:
            if not task.done():task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        if open_task is not None and not open_task.cancelled() and open_task.exception() is None:
            ready_writer=open_task.result()[1]
            if ready_writer not in writers:writers.append(ready_writer)
        if accept_task is not None and not accept_task.cancelled() and accept_task.exception() is None:
            accept_task.result()[0].close()
        for writer in writers:writer.close()
        for writer in writers:
            try:await asyncio.wait_for(writer.wait_closed(),2)
            except (OSError,asyncio.TimeoutError):pass
        for sock in (client,accepted,listener):
            if sock is not None:sock.close()


def tls_contexts(root):
    key=root/'qa.key';cert=root/'qa.crt'
    subprocess.run([shutil.which('openssl'),'req','-x509','-newkey','ed25519','-nodes','-days','1',
                    '-subj','/CN=AltNet Socket QA','-keyout',str(key),'-out',str(cert)],
                   check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10)
    server=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    client=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT);client.check_hostname=False
    for ctx in (server,client):
        ctx.minimum_version=ctx.maximum_version=ssl.TLSVersion.TLSv1_3
        ctx.verify_mode=ssl.CERT_REQUIRED
        ctx.load_verify_locations(cafile=cert)
        ctx.load_cert_chain(cert,key)
    return server,client


import unittest

BIND_TO_DEVICE=getattr(socket,'SO_BINDTODEVICE',25)

class SocketDouble:
    def __init__(self,failure=None):
        self.events=[];self.failure=failure
    def setsockopt(self,level,name,value):
        self.events.append(('option',level,name,value))
        if self.failure==name:raise OSError('injected option failure')
    def bind(self,value):
        self.events.append(('bind',value))
        if self.failure=='bind':raise OSError('injected binding failure')
    def setblocking(self,value):self.events.append(('blocking',value))
    def close(self):self.events.append(('close',))


class SocketAPI:
    def __init__(self,failure=None):self.created=[];self.value=SocketDouble(failure)
    def __getattr__(self,name):return BIND_TO_DEVICE if name=='SO_BINDTODEVICE' else getattr(socket,name)
    def socket(self,*args):self.created.append(args);return self.value


class SocketPolicyTests(unittest.TestCase):
    route={'interface':'ygg-test0','source':'200::123','peer':'200::456','port':17918}
    def call(self,listening=False,failure=None):
        api=SocketAPI(failure)
        result=bound_function(SOURCE.read_bytes(),api)(dict(self.route),listening)
        return api,result
    def test_explicit_tcp_and_nodelay_before_any_binding(self):
        api,result=self.call()
        self.assertIs(result,api.value)
        self.assertEqual(api.created,[(socket.AF_INET6,socket.SOCK_STREAM,socket.IPPROTO_TCP)])
        self.assertEqual(result.events[0],('option',socket.IPPROTO_TCP,socket.TCP_NODELAY,1))
    def test_source_device_ipv6_only_and_nonblocking_preserved(self):
        api,result=self.call()
        self.assertIn(('option',socket.IPPROTO_IPV6,socket.IPV6_V6ONLY,1),result.events)
        self.assertIn(('option',socket.SOL_SOCKET,BIND_TO_DEVICE,b'ygg-test0\0'),result.events)
        self.assertIn(('bind',('200::123',0)),result.events)
        self.assertEqual(result.events[-1],('blocking',False))
        self.assertFalse(any(e[:3]==('option',socket.SOL_SOCKET,socket.SO_REUSEADDR) for e in result.events))
    def test_listener_keeps_own_port_and_reuseaddr(self):
        api,result=self.call(True)
        self.assertIn(('option',socket.SOL_SOCKET,socket.SO_REUSEADDR,1),result.events)
        self.assertIn(('bind',('200::123',17918)),result.events)
    def assert_failure_closed(self,failure):
        api=SocketAPI(failure)
        with self.assertRaises(OSError):bound_function(SOURCE.read_bytes(),api)(dict(self.route),False)
        self.assertEqual(api.value.events[-1],('close',))
        self.assertEqual(api.value.events.count(('close',)),1)
        return api.value.events
    def test_nodelay_failure_closes_and_never_binds(self):
        events=self.assert_failure_closed(socket.TCP_NODELAY)
        self.assertFalse(any(e[0]=='bind' for e in events))
    def test_device_failure_closes_and_never_binds(self):
        events=self.assert_failure_closed(BIND_TO_DEVICE)
        self.assertFalse(any(e[0]=='bind' for e in events))
    def test_bind_failure_closes(self):self.assert_failure_closed('bind')
    def test_route_dictionary_is_not_modified(self):
        route=dict(self.route);api=SocketAPI()
        bound_function(SOURCE.read_bytes(),api)(route,True)
        self.assertEqual(route,self.route)
    def test_existing_authenticated_voice_defense_is_retained(self):
        tree=ast.parse(SOURCE.read_bytes())
        auth=next(n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='authenticate_stream')
        calls=[n for n in ast.walk(auth) if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr=='setsockopt']
        self.assertTrue(any(len(c.args)==3 and isinstance(c.args[1],ast.Attribute) and c.args[1].attr=='TCP_NODELAY' and isinstance(c.args[2],ast.Constant) and c.args[2].value==1 for c in calls))


def main(args):
    unit=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(SocketPolicyTests))
    if not unit.wasSuccessful():return 1
    if not args.native:return 0
    if sys.platform!='linux':raise RuntimeError('Native socket readback requires Linux')
    if not (ssl.HAS_TLSv1_3 and shutil.which('openssl')):raise RuntimeError('TLS1.3 and openssl are required for native acceptance')
    artifacts=args.artifacts
    if artifacts is None:raise ValueError('Native run requires an existing private --artifacts directory')
    info=artifacts.lstat()
    if (not artifacts.is_absolute() or artifacts.is_symlink() or not stat.S_ISDIR(info.st_mode)
            or info.st_mode&0o077 or info.st_uid not in (os.geteuid(),int(os.environ.get('SUDO_UID',os.geteuid())))):
        raise ValueError('Artifacts must be an owned private directory')
    target=artifacts/'socket-readback.json'
    with target.open('x',encoding='utf-8') as out:out.write('{}\n')
    data=SOURCE.read_bytes();bound=bound_function(data)
    report={'sourceSha256':hashlib.sha256(data).hexdigest(),'unitTestsPassed':unit.testsRun,
            'scope':'Actual Linux loopback sockets and disposable TLS1.3; no application profiles or external routes.',
            'pythonVersion':sys.version.split()[0],'cases':{},'passed':False}
    try:
        report['cases']['plain']=asyncio.run(connected_case(bound))
        with TemporaryDirectory(prefix='socket-qa-tls-',dir=artifacts) as tmp:
            root=Path(tmp);root.chmod(0o700)
            report['cases']['tls']=asyncio.run(connected_case(bound,tls_contexts(root)))
        report['tlsTemporaryDirectoryRemoved']=not root.exists()
        report['passed']=(all(c['allNodelayEnabled'] and c['allTcpProtocolExplicit'] and c['routeBindingsPreserved'] and c['bothDirectionsByteIdentical'] for c in report['cases'].values())
            and report['cases']['tls']['tlsVersions']==['TLSv1.3','TLSv1.3'] and report['tlsTemporaryDirectoryRemoved'])
        return 0 if report['passed'] else 1
    except Exception as exc:
        report['errorType']=type(exc).__name__
        report['requiresBindToDeviceCapability']=isinstance(exc,PermissionError)
        return 2
    finally:
        target.write_text(json.dumps(report,indent=2)+'\n','utf-8')
        print(json.dumps(report,indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--native',action='store_true')
    parser.add_argument('--artifacts',type=Path)
    raise SystemExit(main(parser.parse_args()))
