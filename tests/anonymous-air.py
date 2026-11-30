"""Проверки одноразового допуска, TLS, разделения профилей и смены маршрута."""
import asyncio
import json
from pathlib import Path
import secrets
import socket
import ssl
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/"browser/tor-browser/linux"),str(ROOT/"scripts")]
import anonymous_air as aa
import voice_transport as voice


class AnonymousAir(unittest.IsolatedAsyncioTestCase):
    async def test_invite_and_media_require_distinct_proofs(self):
        from hashlib import sha3_256
        import base64
        raw=secrets.token_bytes(32)
        check=sha3_256(b".onion checksum"+raw+b"\x03").digest()[:2]
        onion=base64.b32encode(raw+check+b"\x03").decode().lower()+".onion"
        host,guest=aa.Call(voice),aa.Call(voice)
        broker,channel=socket.socketpair()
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
        def connect(proxy,host,port):
            self.assertEqual(proxy,aa.RUNTIME/"socks")
            self.assertEqual(host,onion)
            return socket.create_connection(ports[port],2)
        async def wait(predicate):
            for _ in range(160):
                if predicate():return
                await asyncio.sleep(.025)
            self.fail("Состояние комнаты не подтверждено")
        async def no_audio(reader,writer):
            await reader.read(1)
        host.talk=guest.talk=no_audio
        self.addAsyncCleanup(guest.close)
        self.addAsyncCleanup(host.close)
        with patch.object(aa,"ENABLE",marker),patch.object(aa,"lease",return_value=(onion,channel,listeners)),patch.object(aa,"connect_onion",side_effect=connect):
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
            guest.begin(link)
            await wait(lambda:host.phase=="incoming")
            self.assertIsNone(host.invite)
            self.assertIsNone(host.audio.devices)
            self.assertIsNone(guest.audio.devices)
            self.assertTrue(guest.audio.muted and host.audio.muted)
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
            marker.unlink()
            await wait(lambda:host.phase in ("ended","error") and guest.phase in ("ended","error"))


if __name__=="__main__":unittest.main()
