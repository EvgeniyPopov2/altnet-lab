"""Проверки границы между системным и резервным Tor."""
import asyncio
from contextlib import contextmanager
import os
from pathlib import Path
import runpy
import shutil
import socket
import sys
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch


root=Path(__file__).resolve().parents[1]
native=root/"browser/tor-browser/linux"
installed=tempfile.TemporaryDirectory()
unittest.addModuleCleanup(installed.cleanup)
dest=Path(installed.name)
for name in ("air_tor.py","onion_proxy.py","bridge_tor.py"):
    source=native/name if (native/name).is_file() else root/"scripts"/name
    shutil.copyfile(source,dest/name)
api=runpy.run_path(str(dest/"air_tor.py"))
A,B="A"*40,"B"*40
HOST="a"*56+".onion"


class Policy(unittest.TestCase):
    def select(self, config="", target=HOST, alternate=True, one_hop=False, media_tag=None, port=17907, stream_state="SUCCEEDED", preparing=False):
        def answer(stream, request):
            if request==b"GETINFO config-text":
                return ("config-text=\n"+config+"\nOK").encode()
            if request==b"GETINFO stream-status":
                return ("1 "+stream_state+" 7 "+HOST+":"+str(port)).encode()
            if request==b"GETINFO circuit-status":
                rows=[f'7 BUILT ${A}~a,x PURPOSE=HS_CLIENT_REND REND_QUERY={HOST[:-6]} SOCKS_USERNAME="{"a"*48}"']
                if alternate:
                    rows.append(f"8 BUILT ${B}~b PURPOSE=GENERAL BUILD_FLAGS=ONEHOP_TUNNEL" if one_hop
                                else f"8 BUILT ${B}~b,x PURPOSE=GENERAL")
                return "\n".join(rows).encode()
            return b"r test id digest 2020-01-01 00:00:00 192.1.2.3 443 0\ns Guard Running Valid"
        with patch.dict(api["policy"].__globals__,command=answer):
            return api["policy"](None,target,media_tag=media_tag,preparing=preparing)

    def test_media_reuses_only_the_guard_of_the_guest_stream(self):
        self.assertIn("EntryNodes $"+A,self.select(media_tag="a"*48,port=443))
        with self.assertRaises(ValueError):self.select(media_tag="a"*48)
        with self.assertRaises(ValueError):self.select(media_tag="b"*48,port=443)
        with self.assertRaises(ValueError):self.select(media_tag="a"*48,port=443,target="b"*56+".onion")

    def test_room_keeps_only_its_active_obfs4_bridge(self):
        a=f"obfs4 192.0.2.1:443 {A} cert=AA== iat-mode=0"
        b=f"obfs4 192.0.2.2:443 {B} cert=AA== iat-mode=0"
        config="UseBridges 1\nClientTransportPlugin obfs4 exec /usr/bin/obfs4proxy\n"
        rules=self.select(config+"Bridge "+a+"\nBridge "+b,port=443,media_tag="a"*48)
        self.assertIn("Bridge "+a,rules)
        self.assertNotIn("Bridge "+b,rules)
        with self.assertRaises(ValueError):self.select(config+"Bridge "+b,port=443,media_tag="a"*48)

    def test_bootstrap_can_overlap_only_the_named_guest_circuit(self):
        args=dict(port=443,stream_state="NEW",media_tag="a"*48)
        self.assertIn("EntryNodes $"+A,self.select(**args,preparing=True))
        with self.assertRaises(ValueError):self.select(**args)
        with self.assertRaises(LookupError):
            self.select(**args,target="b"*56+".onion",preparing=True)
        with self.assertRaises(LookupError):
            self.select(port=443,stream_state="NEW",media_tag="b"*48,preparing=True)

    def test_only_existing_guard_endpoints(self):
        rules=self.select()
        self.assertIn("EntryNodes $"+B,rules)
        self.assertIn("ReachableAddresses accept 192.1.2.3:443, reject *:*",rules)
        self.assertIn("EntryNodes $"+A,self.select(alternate=False))
        self.assertIn("EntryNodes $"+A,self.select(one_hop=True))

    def test_no_direct_fallback_from_private_policy(self):
        for config in ("Socks5Proxy 127.0.0.1:1080","ExcludeNodes {xx}","DisableNetwork 1",
                       "UseBridges 1","ClientTransportPlugin unknown exec /bin/false"):
            with self.subTest(config=config), self.assertRaises(ValueError):
                self.select(config)
        with self.assertRaises(ValueError):
            self.select(target="b"*56+".onion")

    def test_bridge_policy_preserved(self):
        line="Bridge obfs4 192.0.2.4:443 "+A+" cert=YWJjZA== iat-mode=0"
        rows=self.select("UseBridges 1\nClientTransportPlugin obfs4 exec /usr/bin/obfs4proxy\n"+line)
        self.assertEqual(rows,["UseBridges 1","ClientTransportPlugin obfs4 exec /usr/bin/obfs4proxy",line])


class PreparedReserve(unittest.IsolatedAsyncioTestCase):
    async def test_unconfirmed_or_changed_route_never_opens_guest_stream(self):
        from types import SimpleNamespace
        @contextmanager
        def control(_):
            yield None,None
        for approval,same in ((b"",True),(b"A",False),(b"A",True)):
            with self.subTest(approval=approval,same=same), tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp)
                reader=asyncio.StreamReader()
                writer=Mock()
                writer.drain=AsyncMock()
                stopped=asyncio.Event()
                launched=asyncio.Event()
                opts=["EntryNodes $"+A]
                route=Mock(side_effect=[opts,opts if same else ["EntryNodes $"+B]])
                child=Mock(returncode=None)
                child.wait=stopped.wait
                child.terminate=stopped.set
                async def spawn(*args,**kwargs):
                    launched.set()
                    return child
                async def monitor(_self,stamp):await asyncio.Future()
                dial=AsyncMock()
                def answer(stream,request):
                    if request==b"GETCONF DisableNetwork":return b"DisableNetwork=0"
                    return b"OK"
                async def no_refresh(operation,refresh):return await operation
                modules={"anonymous_onion":SimpleNamespace(refresh_during=no_refresh,refresh_descriptor=Mock()),
                         "site_onion":SimpleNamespace(onion_address=lambda value:value),
                         "anonymous_air":SimpleNamespace(timed_dial=dial)}
                fn=api["guest_reserve"]
                stamp=(api["policy_digest"](["OK"]),"defaults")
                with patch.dict(sys.modules,modules),patch.dict(fn.__globals__,
                        policy=route,command=answer,controller=control,disk_policy=lambda:stamp,prepare=Mock()), \
                        patch.object(asyncio,"create_subprocess_exec",spawn),patch.object(api["SystemPermit"],"monitor",monitor):
                    task=asyncio.create_task(fn(Mock(),reader,writer,root,HOST.encode(),b"a"*48,overlap=True))
                    await asyncio.wait_for(launched.wait(),2)
                    writer.write.assert_not_called()
                    dial.assert_not_awaited()
                    if approval:reader.feed_data(approval)
                    reader.feed_eof()
                    await asyncio.wait_for(task,2)
                    self.assertEqual(route.call_count,2 if approval else 1)
                    if approval and same:writer.write.assert_called_once_with(b"P")
                    else:writer.write.assert_not_called()
                    dial.assert_not_awaited()
                    self.assertTrue(stopped.is_set())


class SavedPolicy(unittest.TestCase):
    def test_ticket_is_bound_to_owner_endpoint_policy_and_expiration(self):
        from cryptography.fernet import Fernet, InvalidToken
        cipher=Fernet(Fernet.generate_key())
        stamp=[api["policy_digest"]([]),"defaults"]
        rules=["EntryNodes $"+A]
        globals_=api["restore_policy"].__globals__
        with patch.dict(globals_,disk_policy=lambda:stamp.copy(),ticket_cipher=lambda:cipher,
                        policy=lambda *args:rules, command=lambda *args:b"config-text=\nOK"):
            token=api["issue_ticket"](42,HOST,None)
            self.assertEqual(api["restore_policy"](42,HOST,token),(stamp,rules))
            for uid,host in ((43,HOST),(42,"b"*56+".onion")):
                with self.assertRaises(ValueError):
                    api["restore_policy"](uid,host,token)
            with self.assertRaises(InvalidToken):
                api["restore_policy"](42,HOST,token[:-8])
            with patch("time.time",return_value=time.time()+api["TICKET_LIFETIME"]+2):
                with self.assertRaises(InvalidToken):
                    api["restore_policy"](42,HOST,token)
            stamp[1]="changed"
            with self.assertRaises(ValueError):
                api["restore_policy"](42,HOST,token)

    def test_changed_or_unsupported_network_policy_rejects_saved_access(self):
        direct=api["policy_digest"](["RunAsDaemon 0"])
        self.assertNotEqual(api["policy_digest"](["UseBridges 1"]),direct)
        with self.assertRaises(ValueError):
            api["policy_digest"](["Socks5Proxy 127.0.0.1:1080"])
        with patch.dict(api["issue_ticket"].__globals__, disk_policy=lambda:[direct,"defaults"],
                        command=lambda *args:b"config-text=\nUseBridges 1\nOK"):
            with self.assertRaises(ValueError):
                api["issue_ticket"](42,HOST,None)


class Permit(unittest.IsolatedAsyncioTestCase):
    async def test_restart_grants_new_epoch_only_for_enabled_network(self):
        sockets=[socket.socketpair() for _ in range(2)]
        for pair in sockets:
            for sock in pair:self.addCleanup(sock.close)
        epoch=0
        allowed=False
        @contextmanager
        def control(root):
            if epoch==1 and not allowed:raise FileNotFoundError()
            yield sockets[epoch][0],None
        stamp=[api["policy_digest"]([]),"defaults"]
        def answer(_,cmd):
            if cmd==b"GETCONF DisableNetwork":return b"DisableNetwork=0"
            if cmd==b"GETINFO config-text":return b"config-text=\nOK"
            return b"OK"
        permit=api["SystemPermit"]()
        with patch.dict(permit.monitor.__globals__,controller=control,command=answer,disk_policy=lambda:stamp):
            monitor=asyncio.create_task(permit.monitor(stamp))
            try:
                await asyncio.wait_for(permit.ready.wait(),2)
                old=permit.lost
                epoch=1
                sockets[0][1].close()
                await asyncio.wait_for(old.wait(),2)
                self.assertFalse(permit.ready.is_set())
                allowed=True
                await asyncio.wait_for(permit.ready.wait(),2)
                self.assertIsNot(permit.lost,old)
            finally:
                monitor.cancel()
                await asyncio.gather(monitor,return_exceptions=True)

    async def test_stops_on_policy_event_and_revokes_grant(self):
        local,peer=socket.socketpair()
        self.addCleanup(local.close)
        self.addCleanup(peer.close)
        @contextmanager
        def control(root):yield local,None
        stamp=[api["policy_digest"]([]),"defaults"]
        def answer(_,cmd):
            return {b"SETEVENTS CONF_CHANGED":b"OK",b"GETINFO config-text":b"config-text=\nOK",
                    b"GETCONF DisableNetwork":b"DisableNetwork=0",
                    b"GETINFO status/circuit-established":b"status/circuit-established=1"}[cmd]
        permit=api["SystemPermit"]()
        with patch.dict(permit.monitor.__globals__,controller=control,command=answer,disk_policy=lambda:stamp):
            monitor=asyncio.create_task(permit.monitor(stamp))
            await asyncio.wait_for(permit.ready.wait(),2)
            grant=permit.lost
            peer.sendall(b"650 CONF_CHANGED\r\n")
            await asyncio.wait_for(monitor,2)
            self.assertTrue(grant.is_set())
            self.assertFalse(permit.ready.is_set())


class GuardTunnel(unittest.IsolatedAsyncioTestCase):
    async def test_exact_destination_and_authorization_before_outbound_tcp(self):
        async def echo(reader, writer):
            try:
                writer.write(await reader.readexactly(4))
                await writer.drain()
            finally:
                writer.close()
        async with await asyncio.start_server(echo,"127.0.0.1",0) as target:
            endpoint=f"127.0.0.1:{target.sockets[0].getsockname()[1]}"
            guard=api["GuardLink"](endpoint)
            await guard.start()
            self.addAsyncCleanup(guard.close)
            guard.connect=AsyncMock(wraps=guard.connect)
            port=guard.server.sockets[0].getsockname()[1]
            for host,auth,ok in [(guard.endpoint,b"wrong",False),(b"192.0.2.1:443",guard.header,False),
                                 (guard.endpoint,guard.header,True)]:
                reader,writer=await asyncio.open_connection("127.0.0.1",port)
                try:
                    writer.write(b"CONNECT "+host+b" HTTP/1.0\r\nProxy-Authorization: "+auth+b"\r\n\r\n")
                    if ok:
                        self.assertIn(b"200",await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"),2))
                        writer.write(b"test")
                        self.assertEqual(await asyncio.wait_for(reader.readexactly(4),2),b"test")
                        guard.connect.assert_awaited_once()
                    else:
                        self.assertEqual(await asyncio.wait_for(reader.read(),2),b"")
                        guard.connect.assert_not_awaited()
                finally:
                    writer.close()
                    await writer.wait_closed()

    async def test_returned_guard_is_reused_by_authenticated_connect(self):
        requests=[]
        async def echo(reader,writer):
            requests.append(True)
            try:
                writer.write(await reader.readexactly(4))
                await writer.drain()
            finally:
                writer.close()
        async with await asyncio.start_server(echo,"127.0.0.1",0) as peer:
            guard=api["GuardLink"](f"127.0.0.1:{peer.sockets[0].getsockname()[1]}")
            await guard.start()
            self.addAsyncCleanup(guard.close)
            guard.recovering=True
            with patch.dict(guard.prepare_return.__globals__,guard_repair=lambda root,reset:False):
                warming=asyncio.create_task(guard.prepare_return(None))
                try:
                    async def ready():
                        while guard.prepared is None:
                            await asyncio.sleep(.01)
                    await asyncio.wait_for(ready(),2)
                    r,w=await asyncio.open_connection("127.0.0.1",guard.server.sockets[0].getsockname()[1])
                    try:
                        w.write(b"CONNECT "+guard.endpoint+b" HTTP/1.0\r\nProxy-Authorization: "+guard.header+b"\r\n\r\n")
                        self.assertIn(b"200",await asyncio.wait_for(r.readuntil(b"\r\n\r\n"),1))
                        w.write(b"test")
                        self.assertEqual(await asyncio.wait_for(r.readexactly(4),1),b"test")
                        self.assertEqual(len(requests),1)
                    finally:
                        w.close()
                        await w.wait_closed()
                finally:
                    warming.cancel()
                    await asyncio.gather(warming,return_exceptions=True)

    async def test_real_local_guard_can_start_after_tor_requests_a_tunnel(self):
        listener=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
        self.addCleanup(listener.close)
        listener.bind(("127.0.0.1",0))
        host,port=listener.getsockname()
        guard=api["GuardLink"](f"{host}:{port}")
        await guard.start()
        self.addAsyncCleanup(guard.close)
        guard.recovering=True
        reader,writer=await asyncio.open_connection("127.0.0.1",guard.server.sockets[0].getsockname()[1])
        try:
            writer.write(b"CONNECT "+guard.endpoint+b" HTTP/1.0\r\nProxy-Authorization: "+guard.header+b"\r\n\r\n")
            with self.assertRaises(asyncio.TimeoutError):
                await asyncio.wait_for(reader.read(1),.08)
            self.assertEqual(guard.connecting,1)
            async def echo(r,w):
                try:
                    w.write(await r.readexactly(4))
                    await w.drain()
                finally:
                    w.close()
            listener.listen()
            async with await asyncio.start_server(echo,sock=listener):
                self.assertIn(b"200",await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"),3))
                writer.write(b"live")
                self.assertEqual(await asyncio.wait_for(reader.readexactly(4),2),b"live")
        finally:
            writer.close()
            await writer.wait_closed()

    async def test_returned_socket_wakes_an_existing_authorized_guard_request(self):
        guard=api["GuardLink"]("192.0.2.1:443")
        guard.recovering=True
        guard.on_tcp_return=progress=Mock()
        started=asyncio.Event()
        cancelled=asyncio.Event()
        attempts=[]
        fresh_reader,fresh_writer=asyncio.StreamReader(),Mock()
        fresh_writer.is_closing.return_value=False
        async def connect(*target,**kwargs):
            self.assertEqual(target,guard.target)
            attempts.append(True)
            if len(attempts)==2:
                return fresh_reader,fresh_writer
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()
        with patch.object(asyncio,"open_connection",side_effect=connect):
            request=asyncio.create_task(guard.connect(asyncio.StreamReader()))
            await asyncio.wait_for(started.wait(),1)
            warm=asyncio.create_task(guard.prepare_return(None))
            try:
                self.assertEqual(await asyncio.wait_for(request,.5),(fresh_reader,fresh_writer))
                await asyncio.wait_for(cancelled.wait(),.5)
                self.assertEqual(len(attempts),2)
                progress.assert_called_once_with()
                self.assertIsNone(guard.on_tcp_return)
                self.assertIsNone(guard.prepared)
                self.assertFalse(guard.prepared_ready.is_set())
                fresh_writer.close.assert_not_called()
            finally:
                warm.cancel()
                request.cancel()
                await asyncio.gather(request,warm,return_exceptions=True)

    async def test_retries_only_pending_tor_request_after_outage(self):
        guard=api["GuardLink"]("192.0.2.1:443")
        owner=asyncio.StreamReader()
        pair=(Mock(),Mock())
        dial=AsyncMock(side_effect=[ConnectionRefusedError(),pair])
        guard.recovering=True
        with patch.object(asyncio,"open_connection",dial),patch.object(asyncio,"sleep",AsyncMock()):
            self.assertEqual(await guard.connect(owner),pair)
            self.assertEqual(dial.await_count,2)
            self.assertTrue(all(c.args==guard.target for c in dial.await_args_list))
            owner.feed_eof()
            with self.assertRaises(ConnectionError):
                await guard.connect(owner)
            self.assertEqual(dial.await_count,2)
            self.assertEqual(guard.connecting,0)

    def test_rto_limit_is_local_and_restores_timeout_if_rejected(self):
        sock=Mock()
        sock.getsockopt.side_effect=OSError()
        self.assertFalse(api["bound_guard_retries"](sock))
        sock.setsockopt.assert_not_called()
        sock.getsockopt.side_effect=[120000,0]
        sock.setsockopt.side_effect=[None,OSError(),None]
        self.assertFalse(api["bound_guard_retries"](sock))
        self.assertEqual([c.args[-1] for c in sock.setsockopt.call_args_list],[180000,2000,0])
        sock.reset_mock()
        sock.getsockopt.side_effect=[120000,90000]
        sock.setsockopt.side_effect=None
        self.assertTrue(api["bound_guard_retries"](sock))
        sock.setsockopt.assert_called_once_with(socket.IPPROTO_TCP,getattr(socket,"TCP_RTO_MAX_MS",44),2000)

    def test_older_kernel_rearms_without_waiting_for_a_new_tcp_handshake(self):
        guard=api["GuardLink"]("192.0.2.1:443")
        writer=Mock()
        writer.get_extra_info.return_value.getsockopt.return_value=bytes([0,0,0,0,4])+bytes(27)
        guard.links[writer]=time.monotonic()-20
        self.assertTrue(guard.retire_stalled())
        writer.transport.abort.assert_called_once()

    def test_retirement_requires_silence_and_kernel_backoff(self):
        guard=api["GuardLink"]("192.0.2.1:443")
        for ago,backoff,unacked,returned,expected in [(20,4,1,6,True),(0,5,2,6,False),(20,0,1,6,False),
                                                    (20,4,0,3,False),(20,4,1,None,False),(20,4,1,.1,False)]:
            guard.reachable_at=None if returned is None else time.monotonic()-returned
            with self.subTest(ago=ago,backoff=backoff):
                writer=Mock()
                writer.get_extra_info.return_value.getsockopt.return_value=bytes([0,0,0,0,backoff])+bytes(19)+unacked.to_bytes(4,sys.byteorder)+bytes(4)
                guard.links={writer:time.monotonic()-ago}
                guard.bounded={writer}
                guard.retire_stalled()
                self.assertEqual(writer.transport.abort.called,expected)


class RelayLease(unittest.IsolatedAsyncioTestCase):
    def test_live_sibling_and_other_destinations_survive_withdrawal(self):
        cls=runpy.run_path(str(Path(api["HERE"])/"onion_proxy.py"))["OnionProxy"]
        proxy=cls([])
        stale,active,other=Mock(),Mock(),Mock()
        proxy.active_hosts={stale:b"first",active:b"first",other:b"elsewhere"}
        proxy.last_receive={stale:5,active:20,other:4}
        self.assertEqual(proxy.received_on(b"first"),20)
        proxy.retire_stale(b"first",10)
        stale.cancel.assert_called_once()
        active.cancel.assert_not_called()
        other.cancel.assert_not_called()

    async def test_departed_caller_releases_pending_tor_dial(self):
        async def pending(host, tag, connection):
            connection.close()
            self.assertEqual((host,tag),(HOST.encode(),b"a"*48))
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        started,cancelled=asyncio.Event(),asyncio.Event()
        clients=set()
        with tempfile.TemporaryDirectory() as tmp, socket.socket(socket.AF_UNIX) as marker:
            root=Path(tmp)
            marker.bind(str(root/"socks"))
            handler=api["relay"]
            with patch.dict(handler.__globals__,tor_stream=pending):
                async with await asyncio.start_unix_server(
                        lambda r,w:handler(r,w,HOST.encode(),root,os.geteuid(),clients),root/"lease"):
                    _,writer=await asyncio.open_unix_connection(root/"lease")
                    try:
                        writer.write(bytes([48])+b"a"*48)
                        await writer.drain()
                        await asyncio.wait_for(started.wait(),2)
                    finally:
                        writer.close()
                        await writer.wait_closed()
                    await asyncio.wait_for(cancelled.wait(),2)
                    await asyncio.gather(*clients)
                    self.assertFalse(clients)


if __name__=="__main__":
    unittest.main()
