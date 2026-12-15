"""Проверки одноразового допуска, TLS, разделения профилей и смены маршрута."""
import asyncio
import base64
from contextlib import ExitStack, contextmanager
from array import array
import threading
import json
from pathlib import Path
import secrets
import socket
import ssl
import sys
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/"browser/tor-browser/linux"),str(ROOT/"scripts")]
import anonymous_air as aa
import anonymous_onion as ao
import voice_transport as voice


class AnonymousAir(unittest.IsolatedAsyncioTestCase):
    async def test_managed_profile_never_starts_a_system_reserve(self):
        with tempfile.TemporaryDirectory() as tmp:
            enabled=Path(tmp)/"enabled"
            enabled.touch()
            with patch.object(aa,"ENABLE",enabled):
                call=aa.Call(voice)
                call.run=AsyncMock()
                call.begin(reserve=True)
                await call.job
                self.assertEqual(call.state()["reserve"],"unavailable")
                self.assertIsNone(call.reserve_job)
                default=aa.Call(voice)
                default.run=AsyncMock()
                default.begin()
                await default.job
                self.assertEqual(default.state()["reserve"],"off")

    async def test_leave_keeps_the_lease_until_peer_sees_the_last_frame(self):
        call=aa.Call(voice)
        call.phase="connected"
        call.writer=Mock()
        sent=asyncio.Event()
        async def drained():sent.set()
        call.writer.drain=drained
        call.job=asyncio.create_task(asyncio.sleep(60))
        leave=asyncio.create_task(call.close())
        await asyncio.wait_for(sent.wait(),1)
        self.assertFalse(call.job.done())
        call.writer.write.assert_called_once_with(b"\xff\xff")
        call.hangup_seen.set()
        await asyncio.wait_for(leave,1)
        self.assertTrue(call.job.cancelled())

    async def test_reserve_fd_is_scoped_and_invalid_reply_is_rejected(self):
        with ExitStack() as stack:
            a,b=socket.socketpair()
            x,y=socket.socketpair()
            for sock in (a,b,x,y):stack.enter_context(sock)
            a.setblocking(False)
            producer=asyncio.create_task(aa.reserve_socket(a))
            await asyncio.sleep(.01)
            b.sendmsg([b"F"],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,array("i",[x.fileno()]))])
            granted=stack.enter_context(await producer)
            y.sendall(b"ping")
            self.assertEqual(await asyncio.get_running_loop().sock_recv(granted,4),b"ping")
            b.sendall(b"F")
            with self.assertRaises(ConnectionError):await aa.reserve_socket(a)

    async def test_slow_recovery_attempt_keeps_its_chance_and_releases_loser(self):
        for winner in (0,1):
            with ExitStack() as stack:
                sockets=[stack.enter_context(socket.socket()) for _ in range(2)]
                started=asyncio.Event()
                calls=[]
                async def dial(*args):
                    index=len(calls)
                    calls.append(args)
                    if index==1:started.set()
                    await started.wait()
                    if index==winner:return sockets[index]
                    try:await asyncio.Event().wait()
                    except asyncio.CancelledError:return sockets[index]
                with patch.object(aa,"dial_onion",side_effect=dial):
                    result=await asyncio.wait_for(aa.timed_dial("s","h",443,b"same",retry_after=.01),2)
                self.assertIs(result,sockets[winner])
                self.assertEqual(calls[0],calls[1])
                self.assertEqual(sockets[1-winner].fileno(),-1)

    async def test_warm_target_refresh_only_requests_an_absent_descriptor(self):
        for cached in (True,False):
            reader=asyncio.StreamReader()
            writer=Mock()
            writer.drain=AsyncMock()
            @contextmanager
            def controller():yield None,None
            reader.feed_data(b"MM")
            reader.feed_eof()
            with patch.object(ao,"command",side_effect=[b"signed"] if cached else [RuntimeError(),b"OK"]) as query, \
                    patch.object(ao,"onion_address",return_value="fixture.onion"):
                await ao.watch_route(reader,writer,"fixture.onion",lambda:True,controller)
            expected=[b"GETINFO hs/client/desc/id/fixture"]
            if not cached:expected.append(b"HSFETCH fixture")
            self.assertEqual([a.args[1] for a in query.call_args_list],expected)

    async def test_fast_warmup_never_refreshes_and_preserves_return_value(self):
        refresh=Mock()
        value=await ao.refresh_during(asyncio.sleep(0,result=17),refresh)
        self.assertEqual(value,17)
        refresh.assert_not_called()

    async def test_slow_warmup_has_two_directory_checks(self):
        delays=[]
        finished=asyncio.Event()
        loop=asyncio.get_running_loop()
        async def delay(seconds):delays.append(seconds)
        calls=[]
        def refresh():
            calls.append(1)
            if len(calls)==2:loop.call_soon_threadsafe(finished.set)
        with patch.object(ao.asyncio,"sleep",delay):
            await asyncio.wait_for(ao.refresh_during(finished.wait(),refresh),2)
        self.assertEqual(delays,[20,40])
        self.assertEqual(len(calls),2)

    async def test_refresh_limited_to_leased_address(self):
        reader=asyncio.StreamReader()
        writer=Mock()
        writer.drain=AsyncMock()
        @contextmanager
        def controller():
            yield None, None
        reader.feed_data(b"RR")
        reader.feed_eof()
        with patch.object(ao,"command") as command, patch.object(ao,"onion_address",return_value="fixture.onion"):
            await ao.watch_route(reader,writer,"fixture.onion",lambda:True,controller)
            command.assert_called_once_with(None,b"HSFETCH fixture")
        writer.write.assert_called_once_with(b"+")

    def test_service_republished_only_under_original_lease(self):
        with ExitStack() as stack:
            client, broker = socket.socketpair()
            stack.enter_context(client)
            stack.enter_context(broker)
            control, restart = socket.socketpair()
            stack.enter_context(control)
            stack.enter_context(restart)
            published_again = threading.Event()
            ended = threading.Event()
            key = b"ED25519-V3:" + base64.b64encode(secrets.token_bytes(64))
            requests = []
            @contextmanager
            def controller():
                yield control, None
            def command(stream, request):
                if request.startswith(b"GETINFO"):
                    return b"status/circuit-established=1"
                requests.append(request)
                if len(requests) == 1:
                    return b"ServiceID=fixture\nPrivateKey=" + key + b"\nOK"
                control.recv(1)
                published_again.set()
                return b"ServiceID=fixture\nOK"
            def worker():
                try:
                    ao.publish(broker, controller, lambda: True)
                finally:
                    ended.set()
            with patch.object(ao,"command",side_effect=command), patch.object(ao,"onion_address",side_effect=lambda host:host):
                thread=threading.Thread(target=worker,daemon=True)
                thread.start()
                client.settimeout(4)
                data,anc,_,_=client.recvmsg(80,socket.CMSG_SPACE(2*array("i").itemsize))
                self.assertEqual(data,b"fixture.onion\n")
                rights=array("i")
                rights.frombytes(anc[0][2])
                self.assertEqual(len(rights),2)
                for fd in rights:stack.enter_context(socket.socket(fileno=fd))
                restart.sendall(b"!")
                self.assertTrue(published_again.wait(4))
                self.assertEqual(requests[1],requests[0].replace(b"NEW:ED25519-V3",key))
                client.close()
                self.assertTrue(ended.wait(2))
                thread.join(2)

    async def test_guest_keeps_primary_if_return_listener_fails(self):
        client,owner=socket.socketpair()
        listener=socket.socket()
        with client, owner, listener:
            call=aa.Call(voice)
            call.managed=False
            optional=(None,client,[listener])
            with patch.object(aa,"lease",return_value=optional), patch.object(asyncio,"start_server",side_effect=OSError()):
                await call.open_return(None,None)
            self.assertIsNone(call.return_address)
            self.assertIsNone(call.return_channel)
            self.assertEqual(listener.fileno(),-1)
            self.assertEqual(owner.recv(1),b"")

    async def test_reconnect_and_peer_hangup(self):
        await self.exercise("resume")

    async def test_three_rejoins_with_unreachable_original_service(self):
        await self.exercise("reverse")

    async def test_hangup_during_outage(self):
        await self.exercise("leave")

    async def test_profile_change(self):
        await self.exercise("profile")

    async def test_deadline(self):
        await self.exercise("timeout")

    async def exercise(self, scenario):
        from hashlib import sha3_256
        raw=secrets.token_bytes(32)
        check=sha3_256(b".onion checksum"+raw+b"\x03").digest()[:2]
        onion=base64.b32encode(raw+check+b"\x03").decode().lower()+".onion"
        host,guest=aa.Call(voice),aa.Call(voice)
        broker,channel=socket.socketpair()
        watch,observer=socket.socketpair()
        self.addCleanup(watch.close)
        self.addCleanup(observer.close)
        self.addCleanup(broker.close)
        listeners=[socket.socket() for _ in range(2)]
        for sock in listeners:
            sock.bind(("127.0.0.1",0))
            sock.listen()
        ports={port:sock.getsockname() for port,sock in zip((80,443),listeners)}
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        marker=Path(directory.name)/"enabled"
        marker.touch()
        reverse_raw=secrets.token_bytes(32)
        reverse_check=sha3_256(b".onion checksum"+reverse_raw+b"\x03").digest()[:2]
        reverse_name=base64.b32encode(reverse_raw+reverse_check+b"\x03").decode().lower()+".onion"
        reverse_port=socket.socket()
        reverse_port.bind(("127.0.0.1",0))
        reverse_port.listen()
        self.addCleanup(reverse_port.close)
        reverse_owner,reverse_channel=socket.socketpair()
        self.addCleanup(reverse_owner.close)
        self.addCleanup(reverse_channel.close)
        def publish(managed,runtime,return_only=False):
            if return_only:
                if scenario!="reverse":raise OSError("Нет обратной публикации")
                return reverse_name,reverse_channel.dup(),[reverse_port.dup()]
            return onion,channel,listeners
        block_primary=False
        online=True
        attempts=[]
        async def connect(proxy,host,port,isolation):
            self.assertEqual(len(isolation),48)
            attempts.append(port)
            if not online:raise ConnectionRefusedError()
            self.assertEqual(proxy,aa.RUNTIME/"socks")
            if host==reverse_name:
                self.assertEqual(port,443)
                return socket.create_connection(reverse_port.getsockname(),2)
            if block_primary:raise ConnectionRefusedError()
            self.assertEqual(host,onion)
            return socket.create_connection(ports[port],2)
        async def wait(predicate):
            for _ in range(160):
                if predicate():return
                await asyncio.sleep(.025)
            self.fail("Состояние комнаты не подтверждено")
        async def no_audio(reader,writer,first):
            while True:
                await voice.read_audio_packet(reader,60,allow_hangup=True)
        host.talk=guest.talk=no_audio
        self.addAsyncCleanup(guest.close)
        self.addAsyncCleanup(host.close)
        actual_contexts=aa.contexts
        def make_contexts(server,**options):
            result=actual_contexts(server,**options)
            if not server and scenario=="profile":
                for ctx in result[1:]:ctx.set_alpn_protocols([])
            return result
        with patch.object(aa,"contexts",side_effect=make_contexts),patch.object(aa,"ENABLE",marker),patch.object(aa,"lease",side_effect=publish),patch.object(aa,"dial_onion",side_effect=connect),patch.object(aa,"watch_policy",side_effect=lambda managed,runtime,host:watch.dup()):
            host.begin()
            await wait(lambda:host.invite)
            link=host.invite
            data=aa.unpack(link)
            expired={**data,"until":int(time.time())-1}
            with self.assertRaises(ValueError):aa.unpack(aa.PREFIX+aa.encode(json.dumps(expired).encode()))
            other=aa.Call(voice)
            self.addAsyncCleanup(other.close)
            other.begin(aa.PREFIX+aa.encode(json.dumps({**data,"token":aa.encode(secrets.token_bytes(32))}).encode()))
            await wait(lambda:other.phase=="error")
            self.assertEqual(host.invite,link)
            admissions=[]
            original_connect=guest.connect
            async def observe_connect(host,port,ctx,expected):
                reader,writer=await original_connect(host,port,ctx,expected)
                if port==80:admissions.append(writer)
                return reader,writer
            guest.connect=observe_connect
            guest.begin(link)
            await wait(lambda:host.phase=="incoming")
            self.assertIsNone(host.invite)
            self.assertIsNone(host.audio.devices)
            self.assertIsNone(guest.audio.devices)
            self.assertTrue(guest.audio.muted and host.audio.muted)
            if scenario=="resume":
                admissions[0].transport.abort()
                await wait(lambda:len(admissions)==2)
                self.assertEqual(host.phase,"incoming")
                self.assertIsNone(host.invite)
            host.phase="accepted"
            host.approval.set()
            await wait(lambda:guest.phase==host.phase=="connected")
            replay=aa.Call(voice)
            self.addAsyncCleanup(replay.close)
            replay.begin(link)
            await wait(lambda:replay.phase=="error")
            self.assertEqual(host.phase,"connected")
            # The original invite alone is insufficient for a second media connection.
            _,_,impostor=aa.contexts(False)
            der=aa.decode(data["cert"])
            impostor.load_verify_locations(cadata=ssl.DER_cert_to_PEM_cert(der))
            try:
                r,w=await guest.connect(onion,443,impostor,der)
                try:self.assertEqual(await asyncio.wait_for(r.read(1),2),b"")
                finally:w.close()
            except (ssl.SSLError,ConnectionResetError):
                pass
            if scenario=="profile":
                marker.unlink()
                await wait(lambda:host.phase in ("ended","error") and guest.phase in ("ended","error"))
                return

            if scenario=="reverse":
                self.assertEqual(host.return_address,reverse_name)
                _,_,_,rogue=aa.contexts(True,with_return=True)
                rogue.load_verify_locations(cadata=ssl.DER_cert_to_PEM_cert(host.peer))
                active_guest=guest.writer
                try:
                    r,w=await host.connect(reverse_name,443,rogue,host.peer)
                    try:
                        w.write(b"M")
                        await w.drain()
                        self.assertEqual(await asyncio.wait_for(r.read(1),2),b"")
                    finally:w.close()
                except (ssl.SSLError,ConnectionResetError):
                    pass
                self.assertIs(guest.writer,active_guest)
                self.assertTrue(guest.return_inbox.empty())
                enrollments=attempts.count(80)
                host.audio.mute(False)
                block_primary=True
                for _ in range(3):
                    old=host.writer
                    old.transport.abort()
                    await wait(lambda:host.writer is not None and host.writer is not old and
                               host.phase==guest.phase=="connected" and aa.negotiated(host.writer,aa.RETURN_MEDIA))
                    self.assertFalse(host.audio.muted)
                    self.assertTrue(guest.audio.muted)
                self.assertEqual(attempts.count(80),enrollments)
                await guest.close()
                await wait(lambda:host.phase=="ended")
                return
            host.audio.mute(False)
            # Закончился срок исходной ссылки. Сеанс сохраняет только допуск принятых участников.
            host.until=guest.until=time.time()-3
            online=False
            guest.writer.transport.abort()
            await wait(lambda:host.phase==guest.phase=="reconnecting")
            enrollments=attempts.count(80)
            self.assertTrue(guest.audio.muted)
            self.assertFalse(host.audio.muted)
            if scenario=="leave":
                await guest.close()
                before=len(attempts)
                online=True
                await asyncio.sleep(.7)
                self.assertEqual(len(attempts),before)
                self.assertEqual(guest.phase,"ended")
                self.assertEqual(host.phase,"reconnecting")
            elif scenario=="timeout":
                host.recover_until=guest.recover_until=time.monotonic()-.1
                await wait(lambda:host.phase==guest.phase=="error")
            else:
                online=True
                await wait(lambda:host.phase==guest.phase=="connected")
                self.assertEqual(attempts.count(80),enrollments)
                self.assertNotEqual(guest.isolation,other.isolation)
                self.assertIsNone(host.invite)
                self.assertTrue(guest.audio.muted)
                self.assertFalse(host.audio.muted)
                await guest.close()
                await wait(lambda:host.phase=="ended")



if __name__=="__main__":unittest.main()
