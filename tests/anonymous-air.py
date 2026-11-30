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

    async def test_reconnect_and_peer_hangup(self):
        await self.exercise("resume")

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
        online=True
        attempts=[]
        async def connect(proxy,host,port,isolation):
            self.assertEqual(len(isolation),48)
            attempts.append(port)
            if not online:raise ConnectionRefusedError()
            self.assertEqual(proxy,aa.RUNTIME/"socks")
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
        with patch.object(aa,"ENABLE",marker),patch.object(aa,"lease",return_value=(onion,channel,listeners)),patch.object(aa,"dial_onion",side_effect=connect),patch.object(aa,"watch_policy",side_effect=lambda managed,runtime,host:watch.dup()):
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
