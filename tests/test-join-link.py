"""The network key is released only to the bound and approved device."""
import base64
import asyncio
import datetime
import hashlib
import ipaddress
import os
from pathlib import Path
import runpy
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

linux=Path(__file__).resolve().parents[1]/"browser/tor-browser/linux"
api=runpy.run_path(str(linux/"join_link.py"))
Mailbox=runpy.run_path(str(linux/"contact_sync.py"))["Mailbox"]
Links=api["Links"]


def example_onion():
    # Synthetic test address. No live endpoint or private key is involved.
    public = hashlib.sha256(b"AltNet join-link test fixture").digest()
    checksum = hashlib.sha3_256(b".onion checksum" + public + bytes([3])).digest()[:2]
    return base64.b32encode(public + checksum + bytes([3])).decode("ascii").lower() + ".onion"


def identity():
    key=Ed25519PrivateKey.generate()
    name=x509.Name([x509.NameAttribute(x509.oid.NameOID.COMMON_NAME,"QA")])
    now=datetime.datetime.now(datetime.timezone.utc)
    cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now-datetime.timedelta(minutes=1))
          .not_valid_after(now+datetime.timedelta(days=1)).sign(key,None))
    return key,cert.public_bytes(serialization.Encoding.DER)


class LinkTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_confirmed_pinned_entry_wakes_initial_join(self):
        links=Links.__new__(Links)
        entry="tls://1.1.1.1:17907?key="+"a"*64
        guest=dict(entries=[entry])
        pool=SimpleNamespace(generation=1,active=None)
        links.transport=SimpleNamespace(fast=pool)
        links.join_epoch=None
        links.next_try=float("inf")
        self.assertFalse(links.can_fetch(guest,False))
        pool.active=SimpleNamespace(uri="other",attached=True)
        self.assertFalse(links.can_fetch(guest,False))
        pool.active.uri=entry
        self.assertFalse(links.can_fetch(guest,True))
        self.assertTrue(links.can_fetch(guest,False))
        links.next_try=float("inf")
        self.assertFalse(links.can_fetch(guest,False))
        pool.generation+=1
        self.assertTrue(links.can_fetch(guest,False))
        links.exchange=AsyncMock(side_effect=asyncio.TimeoutError())
        links.retry_delay=16
        await links.fetch(guest)
        self.assertEqual(links.retry_delay,6)
        links.exchange=AsyncMock(side_effect=InvalidSignature())
        await links.fetch(guest)
        self.assertEqual(links.retry_delay,12)

    async def test_queued_commands_cannot_starve_saved_route_or_reopen_after_lock(self):
        lobby_type=runpy.run_path(str(linux/"contact_air.py"))["Lobby"]
        links=SimpleNamespace(saved=["signed"],next_restore=0,restore_transport=AsyncMock())
        lobby=SimpleNamespace(room=None,last_connected_room=None,links=links,
                              session=SimpleNamespace(phase="idle"),route_current=lambda:True)
        reader=asyncio.StreamReader()
        reader.feed_data(b"poll\nlock\n")
        reader.feed_eof()
        stream=lobby_type.commands(lobby,reader)
        self.assertEqual(await anext(stream),b"poll\n")
        self.assertEqual(await anext(stream),b"lock\n")
        links.restore_transport.assert_awaited_once()
        lobby.links=None
        with self.assertRaises(StopAsyncIteration):
            await anext(stream)
        links.restore_transport.assert_awaited_once()

    async def test_native_recovery_runs_without_window_poll_and_stops_on_eof(self):
        lobby_type=runpy.run_path(str(linux/"contact_air.py"))["Lobby"]
        tick=asyncio.Event()
        async def advance(phase):
            self.assertEqual(phase,"waiting")
            tick.set()
        lobby=SimpleNamespace(room="accepted",last_connected_room="accepted",links=True,session=SimpleNamespace(phase="waiting"),
                              route_current=lambda:True,advance_call=advance)
        reader=asyncio.StreamReader()
        stream=lobby_type.commands(lobby,reader)
        task=asyncio.create_task(anext(stream))
        try:
            marker = asyncio.create_task(tick.wait())
            try:
                done, _ = await asyncio.wait([task, marker],timeout=3,return_when=asyncio.FIRST_COMPLETED)
                if task in done:
                    task.result()
                self.assertIn(marker,done)
            finally:
                marker.cancel()
                await asyncio.gather(marker,return_exceptions=True)
            self.assertFalse(task.done())
            reader.feed_data(b"command\n")
            self.assertEqual(await task,b"command\n")
            lobby.room=None
            lobby.links=None
            reader.feed_eof()
            with self.assertRaises(StopAsyncIteration):
                await anext(stream)
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
            await stream.aclose()

    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path=Path(temp.name)
        key,_=identity()
        (path/"key").write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
        mail=Mailbox(path/"mail",os.urandom(32))
        self.addCleanup(mail.db.close)
        self.host=SimpleNamespace(pair=path,known={},room=None)
        sync=SimpleNamespace(lobby=self.host,mail=mail,own="owner card",local_pin="aa"*32,me=dict(id="ba"*32,address="201::1"))
        self.links=Links(sync,None,None)
        self.links.offer=lambda:{"config":"authenticated network"}
        self.secret=os.urandom(32)
        self.links.save(api["HOST"],dict(until=int(time.time())+800,token=api["digest"](self.secret)))
        self.card="alt://contact/v1/test"
        self.owner="ab"*32
        self.guest=identity()

    async def exchange(self,device,secret=None,wrong_key=False):
        replies=[]
        async def capture(_writer,value):
            replies.append(value)
        async def request(_reader):
            key,der=device
            challenge=bytes.fromhex(replies[-1]["challenge"])
            value=self.secret if secret is None else secret
            signer=Ed25519PrivateKey.generate() if wrong_key else key
            return dict(token=value.hex(),card=self.card,cert=base64.b64encode(der).decode(),
                        signature=signer.sign(api["transcript"](challenge,value,self.card)).hex())
        self.links.write,self.links.read=capture,request
        writer=SimpleNamespace(get_extra_info=lambda _:("202::2",12345))
        await self.links.serve(None,writer)
        return replies[-1]

    async def test_only_approved_card_and_live_certificate_receive_membership(self):
        self.assertEqual(await self.exchange(self.guest),{"wait":True})
        key,der=self.guest
        self.links.approve(api["digest"](der),self.owner)
        self.assertEqual(await self.exchange(self.guest),{"wait":True})
        self.host.known[self.owner]=({"address":"202::2"},der)
        self.assertIn("config",await self.exchange(self.guest))
        self.assertIn("config",await self.exchange(self.guest))  # Same claimant can retry after lost response.
        with self.assertRaises(ValueError):await self.exchange(identity())
        self.links.cancel("host")
        with self.assertRaises(ValueError):await self.exchange(self.guest)

    async def test_invalid_proof_or_secret_does_not_bind_offer(self):
        with self.assertRaises(InvalidSignature):await self.exchange(self.guest,wrong_key=True)
        with self.assertRaises(ValueError):await self.exchange(self.guest,secret=os.urandom(32))
        self.assertNotIn("candidate",self.links.mail.get(api["HOST"],"current"))
        self.assertEqual(await self.exchange(self.guest),{"wait":True})

    def test_scope_expiry_self_and_lengths(self):
        def link(addr="203::3",owner="cd"*32,remaining=60):
            raw=ipaddress.IPv6Address(addr).packed+bytes.fromhex("ee"*32+owner)+self.secret+(int(time.time())+remaining).to_bytes(8,"big")
            return api["PREFIX"]+api["pack"](raw)
        for invalid in (link("::1"),link(remaining=-1),link(remaining=6000),link()[:-1],link()+"/",link(owner="ba"*32)):
            with self.assertRaises(ValueError):self.links.redeem(invalid)
        self.links.redeem(link())
        self.assertEqual(len(self.links.mail.get(api["GUEST"],"current")["code"]),6)

    def test_transport_distribution_accepts_only_pinned_endpoints(self):
        import json
        parse=runpy.run_path(str(linux/"transport_peers.py"))["peers"]
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"entries"
            good="tls://192.0.2.2:17907?key="+"af"*32
            for item in (good.split("?")[0],good.replace("tls:","tcp:"),good.replace("192.0.2.2","127.0.0.1"),good+"/"):
                path.write_text(json.dumps([item]))
                with self.assertRaises(ValueError):parse(path)
            path.write_text(json.dumps([good,good]))
            self.assertEqual(parse(path),[good])

    async def test_signed_entries_round_trip_and_tampering(self):
        cert_key, der = identity()
        self.links.key = cert_key
        self.links.sync.local_pin = api["digest"](der)
        self.links.sync.me["certificate"] = base64.b64encode(der).decode()
        peers = ["tls://1.1.1.1:17907?key="+"ab"*32, "tls://[2606:4700:4700::1111]:17907?key="+"cd"*32]
        self.links.listen = AsyncMock()
        with patch.dict(api["bootstrap"], shareable=lambda learned, generation: peers):
            invitation = await self.links.create()
        link = invitation["link"]
        self.assertTrue(link.startswith(api["V2"]))
        self.assertEqual(api["decode"](link)[-1], peers)
        raw = base64.urlsafe_b64decode(link[len(api["V2"]):]+"===")
        for pos in (0, 16, 48, 80, 112, 120, 125, -65, -1):
            corrupted = bytearray(raw)
            corrupted[pos] ^= 1
            with self.subTest(pos=pos), self.assertRaises(ValueError):
                api["decode"](api["V2"]+api["pack"](corrupted))
        with self.assertRaises(ValueError):
            self.links.redeem(link)

    def test_invitation_peers_are_bounded_public_pinned_and_unique(self):
        transport = api["bootstrap"]
        key = "7f"*32
        for ip in ("127.0.0.1", "100.64.0.1", "192.168.1.1", "224.0.0.1",
                   "[::ffff:127.0.0.1]", "[2002:7f00:1::]", "[2001:db8::1]", "[201::1]"):
            with self.subTest(ip=ip), self.assertRaises(ValueError):
                transport["peer"](f"tls://{ip}:17907?key={key}")
        candidate = f"tls://1.1.1.1:17907?key={key}"
        body = transport["pack_peers"]([candidate])
        for bad in (body * 2, body[:-1], body+b"x", b"", b"\x05"+body[1:]):
            with self.assertRaises(ValueError):
                transport["unpack_peers"](bad)
        for uri in (candidate.replace("17907","22"),candidate.split("?")[0],candidate.replace("tls:", "tcp:")):
            with self.assertRaises(ValueError):
                transport["peer"](uri)

    async def test_onion_alias_belongs_to_current_generation_and_same_pinned_mesh_peer(self):
        transport = api["bootstrap"]
        path = self.host.pair / "peer"
        def uri(seed, key):
            return "onion://" + transport["onion_host"](bytes([seed]) * 32) + ":17907?key=" + key * 32
        primary, alternate = uri(1, "ab"), uri(2, "ab")
        path.write_text(primary)
        alias_file = path.with_name("aliases")
        generation = transport["entry_generation"](primary)
        with patch.dict(transport["shareable"].__globals__, ONION_ENTRY=path):
            self.assertEqual(transport["shareable"]([], generation), [primary])
            for first, second in ((alternate,primary),(primary,uri(2,"cd")),(primary,primary),(primary,"invalid")):
                alias_file.write_text(first+"\n"+second+"\n")
                self.assertEqual(transport["shareable"]([], generation), [primary])
            alias_file.write_text(primary+"\n"+alternate+"\n")
            pair = transport["shareable"]([],generation)
            self.assertEqual(pair,[primary,alternate])
            self.assertEqual(transport["unpack_peers"](transport["pack_peers"](pair),onion=True),pair)

    async def test_unlocked_profile_keeps_slow_first_rendezvous_on_the_saved_private_tor(self):
        client,host,stream=self.recovering_transport()
        proxy=client.onion
        proxy.tickets={host:"ticket"}
        private=Mock(allowed=set())
        private.open_lease=AsyncMock(return_value=("leased",Mock()))
        pair=(asyncio.StreamReader(),stream)
        private.dial_on_new_circuits=AsyncMock(return_value=pair)
        with patch.dict(proxy.saved_path.__globals__,OnionProxy=Mock(return_value=private)):
            self.assertEqual(await proxy.saved_path(),(host,private,pair))
        private.open_lease.assert_awaited_once_with(host,"ticket")
        private.dial_on_new_circuits.assert_awaited_once_with(host,first_delay=12,keep_initial=True)
        self.assertEqual(private.allowed,{host})
        proxy.dial.assert_not_awaited()

    async def test_cold_reserved_stream_replaces_only_the_signed_pending_peer(self):
        client,host,_=self.recovering_transport()
        proxy=client.onion
        proxy.tickets={host:"saved"}
        private=Mock()
        private.close=AsyncMock()
        private.lease_host=host
        private.dial=AsyncMock()
        private.lost_lease.return_value=False
        stream=asyncio.StreamReader(),Mock()
        async def cold(*args,**kwargs):
            await asyncio.Future()
        proxy.dial_on_new_circuits=cold
        proxy.saved_path=AsyncMock(return_value=(host,private,stream))
        await proxy.ready()
        self.assertIs(proxy.cold_path,private)
        self.assertEqual(proxy.pending[host].result(),stream)
        del proxy.dial
        await proxy.dial(host)
        private.dial.assert_awaited_once()
        await proxy.close()
        private.close.assert_awaited_once()

    async def test_healthy_alias_keeps_worker_after_cold_service_revocation(self):
        client,host,_=self.recovering_transport()
        client.process.returncode=None
        client.onion.tickets={host:"old"}
        client.onion.renew_cold=True
        client.onion.last_receive={object():time.monotonic()}
        client.close=AsyncMock()
        await client.update(list(client.entries))
        client.close.assert_not_awaited()
        client.onion.last_receive.clear()
        client.close.side_effect=OSError("restart requested")
        client.retry=0
        with self.assertRaisesRegex(OSError,"restart requested"):
            await client.update(list(client.entries))

    async def test_saved_alias_opens_while_first_onion_is_unreachable(self):
        client, host, _ = self.recovering_transport()
        proxy = client.onion
        alias = api["bootstrap"]["onion_host"](b"a"*32).encode()
        proxy.allowed.add(alias)
        connected = asyncio.Event()
        async def open_one(address, **options):
            if address == host:
                await asyncio.Future()
            connected.set()
            return asyncio.StreamReader(), Mock()
        proxy.dial_on_new_circuits = open_one
        await asyncio.wait_for(proxy.ready(), 1)
        self.assertTrue(connected.is_set())
        self.assertFalse(proxy.pending[host].done())
        self.assertTrue(proxy.pending[alias].done())

    async def test_signed_onion_entry_cannot_be_opened_as_direct_invitation(self):
        transport = api["bootstrap"]
        host = example_onion()
        entry = f"onion://{host}:17907?key=" + "91"*32
        for wrong in (entry.replace(host, ("a" if host[0] != "a" else "b") + host[1:]), entry.replace(":17907", ":80"),
                      entry.replace("onion://", "tls://"), entry.replace(host, "127.0.0.1")):
            with self.assertRaises(ValueError):
                transport["peer"](wrong)
        material = transport["pack_peers"]([entry])
        self.assertEqual(transport["unpack_peers"](material, onion=True), [entry])
        with self.assertRaises(ValueError):
            transport["unpack_peers"](material)
        route = transport["Transport"]()
        route.onion = runpy.run_path(str(linux/"onion_proxy.py"))["OnionProxy"]([entry])
        route.proxy_port = await route.onion.start()
        self.addAsyncCleanup(route.close)
        dial = route.destination(entry, authenticated=True)
        self.assertRegex(dial, rf"^socks://[0-9a-f]{{48}}:x@127\.0\.0\.1:{route.proxy_port}/")
        self.assertTrue(dial.endswith(entry.split("://")[1]))
        self.links.key, cert = identity()
        self.links.sync.local_pin = api["digest"](cert)
        self.links.sync.me["certificate"] = base64.b64encode(cert).decode()
        self.links.listen = AsyncMock()
        with patch.dict(transport, shareable=lambda learned, generation: [entry]):
            self.assertTrue((await self.links.create())["link"].startswith(api["PREFIX"]))
            link = (await self.links.create(transport["entry_generation"](entry)))["link"]
        self.assertTrue(link.startswith(api["V3"]))
        self.assertEqual(api["decode"](link)[-1], [entry])
        self.links.sync.me["id"]="fc"*32
        self.links.sync.local_pin="ab"*32
        with self.assertRaises(ValueError):
            self.links.redeem(link)
        self.links.redeem(link,True)
        self.assertEqual(self.links.permitted([entry]),[entry])
        await self.links.mixed_permission(False)
        self.assertEqual(self.links.permitted([entry]),[])
        with self.assertRaises(ValueError):
            api["decode"](link.replace("/v3/", "/v2/"))

    async def test_rotated_or_closed_entry_preserves_existing_invitation(self):
        module = self.links.transport_api
        address = "onion://" + module["onion_host"](bytes(32)) + ":17907?key=" + "ab"*32
        generation = module["entry_generation"](address)
        previous = self.links.mail.get(api["HOST"], "current")
        for new in (None, address.replace("ab"*32, "cd"*32)):
            with patch.dict(module["shareable"].__globals__, local_entry=lambda: new):
                with self.assertRaisesRegex(ValueError, "Точка входа сменилась"):
                    await self.links.create(generation)
                self.assertEqual(previous, self.links.mail.get(api["HOST"], "current"))
        with patch.dict(module["shareable"].__globals__, local_entry=lambda: address):
            self.assertEqual(module["shareable"]([], generation), [address])

    async def test_relearn_live_pins_after_local_transport_restarts(self):
        primary="tls://1.1.1.1:17907?key="+"fa"*32
        backup="tls://1.0.0.1:17907?key="+"bc"*32
        stored=dict(entries=[primary,backup], verified=[], until=2**62)
        self.links.save(api["CACHE"],stored)
        self.links.transport.connected=AsyncMock(return_value=[backup])
        await self.links.refresh_peers(stored)
        self.assertEqual(self.links.mail.get(api["CACHE"],"current")["verified"],[backup])

    async def test_slow_onion_circuit_survives_yggdrasil_retry(self):
        host = example_onion().encode("ascii")
        entry = f"onion://{host.decode()}:17907?key=" + "91"*32
        proxy = runpy.run_path(str(linux/"onion_proxy.py"))["OnionProxy"]([entry])
        port = await proxy.start()
        self.addAsyncCleanup(proxy.close)
        async def echo(reader,writer):
            try:
                writer.write(await reader.readexactly(4))
                await writer.drain()
            finally:
                writer.close()
        server = await asyncio.start_server(echo,"127.0.0.1",0)
        self.addCleanup(server.close)
        ready = asyncio.Event()
        async def dial(destination):
            self.assertEqual(destination,host)
            await ready.wait()
            return await asyncio.open_connection("127.0.0.1",server.sockets[0].getsockname()[1])
        proxy.dial = AsyncMock(side_effect=dial)
        async def request(destination, username):
            reader, writer = await asyncio.open_connection("127.0.0.1",port)
            self.addCleanup(writer.close)
            writer.write(b"\x05\x01\x02")
            self.assertEqual(await reader.readexactly(2),b"\x05\x02")
            writer.write(b"\x01"+bytes([len(username)])+username+b"\x01x")
            if username == proxy.user:
                self.assertEqual(await reader.readexactly(2),b"\x01\x00")
                writer.write(b"\x05\x01\x00\x03"+bytes([len(destination)])+destination+(17907).to_bytes(2,"big"))
            return reader,writer
        for address,user in ((host,b"other"),(b"localhost",proxy.user)):
            reader,_ = await request(address,user)
            self.assertEqual(await asyncio.wait_for(reader.read(1),2),b"")
        proxy.dial.assert_not_awaited()
        reader,_ = await request(host,proxy.user)
        self.assertEqual(await asyncio.wait_for(reader.read(1),5),b"")
        self.assertFalse(proxy.pending[host].cancelled())
        ready.set()
        reader,writer = await request(host,proxy.user)
        self.assertEqual((await reader.readexactly(10))[:2],b"\x05\x00")
        writer.write(b"test")
        self.assertEqual(await reader.readexactly(4),b"test")
        proxy.dial.assert_awaited_once()

    def recovering_transport(self):
        api_transport = api["bootstrap"]
        host = api_transport["onion_host"](b"p"*32)
        client = api_transport["Transport"]()
        client.entries = [f"onion://{host}:17907?key="+"91"*32]
        client.process = Mock()
        proxy = runpy.run_path(str(linux/"onion_proxy.py"))["OnionProxy"](client.entries)
        client.onion = proxy
        client.connected = AsyncMock(return_value=[])
        client.stop_worker = AsyncMock()
        client.launch = AsyncMock()
        stream = Mock()
        stream.is_closing.return_value = False
        reader = Mock()
        reader.at_eof.return_value = False
        proxy.dial = AsyncMock(return_value=(reader,stream))
        self.addAsyncCleanup(proxy.close)
        return client, host.encode(), stream

    async def test_waiting_room_reuses_ready_onion_before_periodic_retry(self):
        client, host, stream = self.recovering_transport()
        await client.recover_call(True)
        _, opening = client.call_probe
        await client.recover_call(True)
        await opening
        await client.recover_call(True)
        client.onion.dial.assert_awaited_once_with(host)
        client.stop_worker.assert_awaited_once()
        client.launch.assert_awaited_once()
        self.assertIs(client.onion.pending[host],opening)
        self.assertIsNone(client.call_probe)
        stream.close.assert_not_called()
        await client.recover_call(True)
        self.assertIsNone(client.call_probe)

    async def test_private_guard_return_overlaps_worker_start_with_onion_handshake(self):
        client,host,_=self.recovering_transport()
        proxy=client.onion
        proxy.lease_writer=Mock()
        gate=asyncio.Event()
        reader,writer=asyncio.StreamReader(),Mock()
        async def delayed(_host):
            await gate.wait()
            return reader,writer
        proxy.dial_for_room=delayed
        await client.recover_call(True,paced=True)
        signing=proxy.pending[host]
        proxy.guard_tcp_returned_at=time.monotonic()
        await client.recover_call(True,paced=True)
        client.launch.assert_awaited_once()
        self.assertFalse(signing.done())
        await client.recover_call(True,paced=True)
        gate.set()
        await signing
        await client.recover_call(True,paced=True)
        self.assertIs(proxy.pending.pop(host),signing)
        await client.recover_call(True,paced=True)
        client.stop_worker.assert_awaited_once()
        client.launch.assert_awaited_once()
        self.assertIsNone(client.call_probe)
        writer.close.assert_not_called()

    async def test_guard_return_preserves_still_pinned_worker(self):
        client,host,_=self.recovering_transport()
        proxy=client.onion
        proxy.lease_writer=Mock()
        client.connected.return_value=client.entries
        async def pending(_):
            await asyncio.Future()
        proxy.dial_for_room=pending
        await client.recover_call(True,paced=True)
        proxy.guard_tcp_returned_at=time.monotonic()
        await client.recover_call(True,paced=True)
        client.launch.assert_not_awaited()
        client.stop_worker.assert_not_awaited()
        await client.discard_call_probe()

    async def test_existing_worker_can_take_a_recovery_dial_without_a_restart(self):
        for waiting in (True, False):
            client, host, stream = self.recovering_transport()
            await client.recover_call(True, paced=True)
            opening = client.onion.pending[host]
            await opening
            # handle() removes the exact task once its authenticated local
            # SOCKS client has taken the stream, before yielding to a poll.
            self.assertIs(client.onion.pending.pop(host), opening)
            await client.recover_call(waiting, paced=True)
            self.assertIsNone(client.call_probe)
            client.stop_worker.assert_not_awaited()
            client.launch.assert_not_awaited()
            stream.close.assert_not_called()
            stream.close()

    async def test_live_socks_connection_survives_room_recovery_poll(self):
        client, host, _ = self.recovering_transport()
        proxy = client.onion
        port = await proxy.start()
        upstream_closed = asyncio.Event()

        async def echo(reader, writer):
            try:
                while data := await reader.read(1024):
                    writer.write(data)
                    await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()
                upstream_closed.set()

        async with await asyncio.start_server(echo, "127.0.0.1", 0) as upstream:
            upstream_port = upstream.sockets[0].getsockname()[1]
            proxy.dial = lambda _: asyncio.open_connection("127.0.0.1", upstream_port)
            await client.recover_call(True)
            await client.call_probe[1]
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            try:
                writer.write(b"\x05\x01\x02" + b"\x01" + bytes([len(proxy.user)]) +
                             proxy.user + b"\x01x" + b"\x05\x01\x00\x03" +
                             bytes([len(host)]) + host + (17907).to_bytes(2, "big"))
                self.assertEqual(await asyncio.wait_for(reader.readexactly(14), 2),
                                 b"\x05\x02\x01\x00\x05\x00\x00\x01" + b"\x00" * 6)
                await client.recover_call(True)
                writer.write(b"same peering")
                self.assertEqual(await asyncio.wait_for(reader.readexactly(12), 2), b"same peering")
                client.stop_worker.assert_not_awaited()
                client.launch.assert_not_awaited()
            finally:
                writer.close()
                await writer.wait_closed()
                await proxy.close()
            await asyncio.wait_for(upstream_closed.wait(), 2)

    async def test_silent_spare_retries_while_primary_keeps_its_adjacency(self):
        client, host, _ = self.recovering_transport()
        await client.recover_call(True, paced=True)
        await client.call_probe[1]
        await client.recover_call(True, paced=True)
        self.assertTrue(0 < client.call_retry_at - time.monotonic() <= 6)
        self.assertIn(host, client.onion.pending)

    async def test_healthy_or_closed_room_keeps_original_peer(self):
        for waiting in (True,False):
            client, _, stream = self.recovering_transport()
            await client.recover_call(False)
            client.onion.dial.assert_not_called()
            await client.recover_call(True)
            await client.call_probe[1]
            if waiting:
                client.onion.last_receive[object()] = time.monotonic()
            await client.recover_call(waiting)
            stream.close.assert_called_once()
            client.stop_worker.assert_not_awaited()
            client.launch.assert_not_awaited()

    async def test_unreachable_replacement_keeps_worker_and_backs_off(self):
        client, _, _ = self.recovering_transport()
        client.onion.dial.side_effect = ConnectionRefusedError()
        await client.recover_call(True)
        await asyncio.gather(client.call_probe[1],return_exceptions=True)
        await client.recover_call(True)
        await client.recover_call(True)
        self.assertIsNone(client.call_probe)
        client.stop_worker.assert_not_awaited()
        client.launch.assert_not_awaited()

    async def test_call_reserve_is_scoped_to_the_active_pinned_entry(self):
        routes = api["bootstrap"]["CallRoutes"]()
        active = self.recovering_transport()[0].entries[0]
        primary = routes.current = Mock()
        primary.entries = ["first",active]
        primary.connected = AsyncMock(return_value=[active])
        primary.recover_call = AsyncMock()
        primary.discard_call_probe = AsyncMock()
        primary.close = AsyncMock()
        primary.onion.last_receive = {}
        spare = Mock()
        spare.priming = asyncio.get_running_loop().create_future()
        spare.update = AsyncMock()
        spare.close = AsyncMock()
        spare.recover_call = AsyncMock()
        spare.onion.received_on.return_value = 0
        spare.onion.lost_lease.return_value = False
        spare.onion.lease_writer = None
        spare.connected = AsyncMock(return_value=[])
        with patch.dict(routes.recover_call.__globals__, Transport=Mock(return_value=spare)):
            await routes.recover_call(False)
            self.assertIsNone(routes.reserve)
            await routes.recover_call(False, connected=True)
            spare.update.assert_awaited_once_with(primary.entries,warm_entry=active)
            await routes.recover_call(True)
            primary.close.assert_not_awaited()
            reader = Mock()
            reader.at_eof.return_value = False
            spare.priming.set_result((reader,Mock()))
            await routes.recover_call(False, connected=True)
            spare.update.assert_awaited_with(primary.entries)
            await routes.recover_call(True)
            self.assertIs(routes.current,primary)
            primary.close.assert_not_awaited()
            spare.connected.return_value = [active]
            routes.verify_after = 0
            await routes.recover_call(False,connected=True)
            self.assertIs(routes.current,primary)
            self.assertIs(routes.reserve,spare)
            primary.connected.return_value = []
            routes.verify_after = 0
            await routes.recover_call(False,connected=True)
            self.assertIs(routes.current,spare)
            self.assertIs(routes.reserve,primary)
            primary.recover_call.assert_awaited_with(True, paced=True, rearming=True)
            primary.close.assert_not_awaited()

    async def test_failed_reserve_launch_keeps_current_transport(self):
        routes = api["bootstrap"]["CallRoutes"]()
        primary = routes.current = Mock()
        primary.recover_call = AsyncMock()
        spare = routes.reserve = Mock()
        spare.priming = asyncio.get_running_loop().create_future()
        reader = Mock()
        reader.at_eof.return_value = False
        spare.priming.set_result((reader,Mock()))
        spare.update = AsyncMock(side_effect=OSError())
        spare.close = AsyncMock()
        await routes.recover_call(True)
        spare.close.assert_awaited_once()
        self.assertIsNone(routes.reserve)
        self.assertIs(routes.current,primary)

    async def test_authenticated_standby_can_rejoin_without_interrupting_primary(self):
        routes = api["bootstrap"]["CallRoutes"]()
        primary = routes.current = Mock()
        primary.recover_call = AsyncMock()
        primary.close = AsyncMock()
        primary.connected = AsyncMock(return_value=self.recovering_transport()[0].entries)
        spare = routes.reserve = Mock()
        spare.onion.received_on.return_value = 0
        spare.onion.lost_lease.return_value = False
        spare.onion.lease_writer = None
        spare.connected = AsyncMock(return_value=[])
        spare.recover_call = AsyncMock()
        spare.close = AsyncMock()
        routes.engaged = True
        await routes.recover_call(False, connected=True)
        spare.close.assert_not_awaited()
        spare.recover_call.assert_awaited_with(True, paced=True, rearming=True)
        routes.verify_after = 0
        await routes.recover_call(True)
        spare.recover_call.assert_awaited_with(True, paced=True, rearming=False)
        primary.recover_call.assert_awaited_with(False)
        self.assertIs(routes.reserve, spare)
        routes.verify_after = 0
        await routes.recover_call(False, connected=True)
        spare.close.assert_not_awaited()
        self.assertIs(routes.reserve, spare)
        spare.recover_call.assert_awaited_with(True, paced=True, rearming=True)
        primary.close.assert_not_awaited()

    async def test_both_absent_pins_recover_without_displacing_a_live_peer(self):
        routes = api["bootstrap"]["CallRoutes"]()
        primary, spare = Mock(), Mock()
        # The manager owns these two paths for the already accepted room.
        routes.current, routes.reserve = primary, spare
        routes.engaged = True
        for peer in (primary, spare):
            peer.onion.received_on.return_value = 0
            peer.connected = AsyncMock(return_value=[])
            peer.recover_call = AsyncMock()
        await routes.recover_call(True)
        primary.recover_call.assert_awaited_once_with(True, paced=True)
        spare.recover_call.assert_awaited_once_with(True, paced=True, rearming=False)
        primary.connected.return_value = ["active"]
        routes.verify_after = 0
        await routes.recover_call(True)
        primary.recover_call.assert_awaited_with(False)

    async def test_independent_reserve_rearms_missing_primary_during_call(self):
        routes=api["bootstrap"]["CallRoutes"]()
        primary,spare=Mock(),Mock()
        active=self.recovering_transport()[0].entries[0]
        routes.current,routes.reserve=primary,spare
        routes.engaged=True
        primary.connected=AsyncMock(return_value=[])
        spare.connected=AsyncMock(return_value=[active])
        spare.onion.lease_writer=object()
        primary.recover_call,spare.recover_call=AsyncMock(),AsyncMock()
        await routes.recover_call(False,connected=True)
        primary.recover_call.assert_awaited_once_with(True,paced=True, rearming=True)
        self.assertIs(routes.reserve,spare)
        spare.recover_call.assert_awaited_once_with(False,paced=True, rearming=False)

    async def test_recovered_reserve_is_preserved_while_media_negotiates(self):
        routes = api["bootstrap"]["CallRoutes"]()
        primary, spare = Mock(), Mock()
        routes.current, routes.reserve = primary, spare
        routes.engaged = True
        active=self.recovering_transport()[0].entries[0]
        for peer in (primary, spare):
            peer.connected = AsyncMock(return_value=[active])
            peer.recover_call = AsyncMock()
        primary.onion.received_on.return_value = 0
        spare.onion.received_on.return_value = 0
        await routes.recover_call(True)
        spare.onion.interruption.assert_called_with(True)
        spare.onion.received_on.return_value = routes.waiting_since
        routes.verify_after = 0
        await routes.recover_call(True)
        spare.onion.interruption.assert_called_with(False)
        primary.onion.retire_stale.assert_called_once()
        self.assertEqual(routes.pinned_received, routes.waiting_since)
        spare.connected.return_value=[]
        routes.verify_after=0
        await routes.recover_call(True)
        self.assertEqual(routes.pinned_received,0)

    async def test_alias_failover_withdraws_only_stale_links_to_the_recovered_pin(self):
        routes=api["bootstrap"]["CallRoutes"]()
        normal, extra = Mock(), Mock()
        routes.current, routes.reserve, routes.engaged = normal, extra, True
        first=self.recovering_transport()[0].entries[0]
        alias=api["bootstrap"]["onion_host"](b"z"*32)
        other="onion://"+alias+":17907?"+first.split("?",1)[1]
        unrelated=other.rsplit("=",1)[0]+"="+"01"*32
        normal.connected=AsyncMock(return_value=[other,unrelated])
        extra.connected=AsyncMock(return_value=[first])
        normal.recover_call=AsyncMock()
        extra.recover_call=AsyncMock()
        # После запуска ОС значение 0 означает, что байты ещё не приходили.
        routes.waiting_since=0
        with patch.dict(routes.recover_call.__func__.__globals__,time=SimpleNamespace(monotonic=lambda:1.5)):
            for via_reserve in (True,False):
                normal.onion.received_on.return_value=0 if via_reserve else 1.4
                extra.onion.received_on.return_value=1.4 if via_reserve else 0
                routes.verify_after=0
                await routes.recover_call(True)
        self.assertEqual(normal.onion.retire_stale.call_count,1)
        self.assertEqual(normal.onion.retire_stale.call_args.args[0],alias.encode())
        self.assertEqual(extra.onion.retire_stale.call_count,1)

    async def test_waiting_primary_does_not_restart_a_peer_that_recovered_during_the_dial(self):
        client, _, stream = self.recovering_transport()
        await client.recover_call(True)
        await client.call_probe[1]
        client.connected.return_value = client.entries
        await client.recover_call(True)
        client.stop_worker.assert_not_awaited()
        stream.close.assert_called_once()

    async def test_background_rearm_keeps_a_pin_that_returns_during_the_onion_dial(self):
        client, host, stream = self.recovering_transport()
        client.onion.dial_for_room = client.onion.dial
        await client.recover_call(True, paced=True, rearming=True)
        await client.call_probe[1]
        client.connected.return_value = client.entries
        await client.recover_call(True, paced=True, rearming=True)
        client.stop_worker.assert_not_awaited()
        self.assertNotIn(host, client.onion.pending)
        stream.close.assert_called_once()

    async def test_signed_acceptance_starts_spare_before_first_audio(self):
        lobby_type = runpy.run_path(str(linux/"contact_air.py"))["Lobby"]
        lobby = self.host
        lobby.links, lobby.room, lobby.last_connected_room = self.links, "room", None
        lobby.me = {"id":"local"}
        lobby.wakes = {}
        lobby.session = SimpleNamespace(room=None)
        self.links.restore_transport = AsyncMock()
        self.links.transport = SimpleNamespace(recover_call=AsyncMock())
        for host, status, allowed in (("local", "delivered", False), ("local", "declined", False),
                                      ("local", "accepted", True), ("inviter", "accepted", True)):
            with self.subTest(host=host, status=status):
                lobby.host, lobby.delivery = host, {"peer":status}
                await lobby_type.advance_call(lobby, "waiting")
                self.links.transport.recover_call.assert_awaited_with(allowed, connected=False)

    async def test_queued_invitation_reopens_saved_primary_and_wakes_delivery(self):
        lobby_api=runpy.run_path(str(linux/"contact_air.py"))["Lobby"]
        wake=asyncio.Event()
        lobby=self.host
        lobby.me, lobby.host, lobby.delivery = {"id":"local"}, "local", {"contact":"queued"}
        lobby.room="fresh-room"
        lobby.last_connected_room=None
        lobby.links=self.links
        lobby.wakes={"contact":wake}
        lobby.session=SimpleNamespace(room=None)
        self.links.saved=("signed",)
        self.links.next_discovery=float("inf")  # Do not read the host machine’s configured peers.
        self.links.transport=SimpleNamespace(update=AsyncMock(),restore_saved=AsyncMock(side_effect=[False,True]),
                                              recover_call=AsyncMock())
        await lobby_api.advance_call(lobby,"waiting")
        self.assertFalse(wake.is_set())
        self.links.next_restore=0
        await lobby_api.advance_call(lobby,"waiting")
        self.assertTrue(wake.is_set())
        self.links.transport.update.assert_awaited_with(["signed"])
        self.links.transport.recover_call.assert_awaited_with(False,connected=False)
        self.assertEqual(self.links.transport.restore_saved.await_count,2)
        lobby.last_connected_room=lobby.room
        self.links.next_restore=0
        await lobby_api.advance_call(lobby,"waiting")
        self.links.transport.recover_call.assert_awaited_with(True,connected=False)
        self.assertEqual(self.links.transport.restore_saved.await_count,2)

    async def test_saved_transport_repairs_an_offline_worker_without_an_open_room(self):
        routes = api["bootstrap"]["CallRoutes"]()
        primary,host,stream = self.recovering_transport()
        routes.current = primary
        self.assertFalse(await routes.restore_saved())
        task = primary.call_probe[1]
        await task
        await routes.recover_call(False)
        self.assertIs(primary.call_probe[1], task)
        self.assertFalse(await routes.restore_saved())
        primary.launch.assert_awaited_once()
        self.assertIs(primary.onion.pending[host], task)
        stream.close.assert_not_called()

    async def test_room_leave_releases_prepared_reserve(self):
        routes = api["bootstrap"]["CallRoutes"]()
        primary = routes.current = Mock()
        primary.discard_call_probe = AsyncMock()
        spare = routes.reserve = Mock()
        spare.close = AsyncMock()
        await routes.recover_call(False)
        spare.close.assert_awaited_once()
        self.assertIsNone(routes.reserve)
        self.assertIs(routes.current,primary)

    async def test_fresh_stream_can_win_while_earlier_tor_request_is_pending(self):
        transport,host,_ = self.recovering_transport()
        proxy = transport.onion
        cancelled = asyncio.Event()
        stream = Mock()
        async def dial(destination, isolation=None):
            self.assertEqual(destination,host)
            if proxy.dial.await_count == 1:
                self.assertIsNone(isolation)
            else:
                self.assertRegex(isolation, rb"^[0-9a-f]{48}$")
                self.assertNotEqual(proxy.user, isolation)
            if proxy.dial.await_count == 1:
                try:
                    await asyncio.Future()
                finally:
                    cancelled.set()
            return object(),stream
        proxy.dial.side_effect = dial
        reader, writer = await asyncio.wait_for(proxy.dial_for_room(host),4)
        self.assertIs(writer,stream)
        self.assertTrue(cancelled.is_set())
        stream.close.assert_not_called()

    async def test_private_guard_receive_wakes_pending_rendezvous(self):
        transport, host, stream = self.recovering_transport()
        proxy = transport.onion
        proxy.lease_writer = Mock()
        proxy.HEDGE_DELAY = 30
        started, cancelled = asyncio.Event(), asyncio.Event()
        async def dial(destination, isolation=None):
            self.assertEqual(destination, host)
            if isolation is None:
                started.set()
                try:
                    await asyncio.Future()
                finally:
                    cancelled.set()
            return object(), stream
        proxy.dial.side_effect = dial
        task = asyncio.create_task(proxy.dial_on_new_circuits(host))
        try:
            await asyncio.wait_for(started.wait(), 1)
            proxy.guard_ready.set()
            _, selected = await asyncio.wait_for(task, 1)
            self.assertIs(selected, stream)
            self.assertTrue(cancelled.is_set())
            self.assertFalse(proxy.guard_ready.is_set())
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_primary_park_stays_quiet_until_guard_returns_while_fresh_dial_runs(self):
        client, host, _ = self.recovering_transport()
        proxy = client.onion
        proxy.standby_wake = asyncio.Event()
        proxy.HEDGE_DELAY = .01
        reader, writer = asyncio.StreamReader(), Mock()
        writer.drain = AsyncMock()
        parked = asyncio.get_running_loop().create_future()
        parked.set_result((reader,writer))
        proxy.standby = host,parked
        attempted = asyncio.Event()
        async def pending(*args):
            attempted.set()
            await asyncio.Future()
        proxy.dial = pending
        task = asyncio.create_task(proxy.dial_for_room(host))
        try:
            await asyncio.wait_for(attempted.wait(),1)
            writer.write.assert_not_called()
            proxy.standby_wake.set()
            reader.feed_data(b"R")
            self.assertEqual(await asyncio.wait_for(task,1),(reader,writer))
            writer.write.assert_called_once_with(b"G")
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)

    async def test_independent_reserve_selects_first_confirmed_onion_stream(self):
        for fresh_wins in (False,True):
            with self.subTest(fresh_wins=fresh_wins):
                transport,host,_=self.recovering_transport()
                proxy=transport.onion
                proxy.lease_writer=Mock()
                proxy.standby_hosts.add(host)
                proxy.HEDGE_DELAY=.01
                readers=[asyncio.StreamReader(),asyncio.StreamReader()]
                writers=[Mock(),Mock()]
                ready=asyncio.Event()
                for writer in writers:
                    writer.drain=AsyncMock()
                writers[1].write.side_effect=lambda data: ready.set() if data.endswith(b"G") else None
                parked=asyncio.get_running_loop().create_future()
                parked.set_result((readers[0],writers[0]))
                proxy.standby=host,parked
                proxy.dial=AsyncMock(return_value=(readers[1],writers[1]))
                readers[1].feed_data(b"P")
                task=asyncio.create_task(proxy.dial_for_room(host))
                try:
                    await asyncio.wait_for(ready.wait(),1)
                    self.assertFalse(task.done())
                    selected=int(fresh_wins)
                    readers[selected].feed_data(b"R")
                    self.assertEqual(await asyncio.wait_for(task,1),(readers[selected],writers[selected]))
                    self.assertTrue(writers[1-selected].close.called)
                    writers[selected].close.assert_not_called()
                finally:
                    task.cancel()
                    await asyncio.gather(task,return_exceptions=True)

    async def test_fresh_rendezvous_has_time_to_finish_during_a_long_outage(self):
        transport, host, stream = self.recovering_transport()
        proxy = transport.onion
        attempts = 0
        active = 0
        peak = 0
        async def dial(destination, isolation=None):
            nonlocal attempts, active, peak
            self.assertEqual(destination, host)
            attempts += 1
            active += 1
            peak = max(peak, active)
            try:
                if attempts == 1:
                    await asyncio.Future()
                await asyncio.sleep(3.4)
                return object(), stream
            finally:
                active -= 1
        proxy.dial.side_effect = dial
        _, winner = await asyncio.wait_for(proxy.dial_for_room(host), 7)
        self.assertIs(winner, stream)
        self.assertEqual((attempts, peak, active), (2, 2, 0))

    async def test_expires_old_circuit_without_cancelling_its_replacement(self):
        transport, host, stream = self.recovering_transport()
        proxy = transport.onion
        proxy.HEDGE_DELAY, proxy.ISOLATION_INTERVAL, proxy.RECOVERY_WINDOW = .01, .025, 2
        users = []
        active = set()
        async def dial(destination, isolation=None):
            self.assertEqual(destination, host)
            users.append(isolation)
            active.add(isolation)
            try:
                self.assertLessEqual(len(active), 2)
                if len(users) < 4:
                    await asyncio.Future()
                self.assertIn(users[-2], active)
                return object(), stream
            finally:
                active.remove(isolation)
        proxy.dial.side_effect = dial
        _, writer = await proxy.dial_for_room(host)
        self.assertIs(writer, stream)
        self.assertEqual(len(set(users)), 4)
        self.assertFalse(active)
        writer.close.assert_not_called()

    async def test_signed_entry_preserves_legacy_tls_and_parks_until_commit(self):
        module = runpy.run_path(str(linux/"onion_proxy.py"))
        upstream = asyncio.Queue()
        async def accept(reader, writer):
            await upstream.put((reader, writer))
        async with await asyncio.start_server(accept, "127.0.0.1", 0) as peer:
            gate = module["EntryGateway"](peer.sockets[0].getsockname()[1])
            async with await asyncio.start_server(gate.handle, "127.0.0.1", 0) as service:
                port = service.sockets[0].getsockname()[1]
                source, client = await asyncio.open_connection("127.0.0.1", port)
                data = bytes.fromhex("1603010004aabbccdd")
                client.write(data)
                remote, target = await asyncio.wait_for(upstream.get(),1)
                self.assertEqual(await remote.readexactly(len(data)), data)
                target.write(b"reply")
                self.assertEqual(await source.readexactly(5), b"reply")
                client.close()
                target.close()

                transport, host, _ = self.recovering_transport()
                proxy = transport.onion
                async def parked_dial(*args):
                    return await asyncio.open_connection("127.0.0.1", port)
                proxy.dial = AsyncMock(side_effect=parked_dial)
                proxy.warm_standby(host)
                await proxy.standby[1]
                self.assertTrue(upstream.empty())
                self.assertEqual(gate.parked, 1)
                proxy.dial = AsyncMock(return_value=(Mock(),Mock()))
                source, client = await asyncio.wait_for(proxy.dial_for_room(host),1)
                proxy.dial.assert_not_awaited()
                remote, target = await asyncio.wait_for(upstream.get(),1)
                self.assertEqual(gate.parked, 0)
                client.write(data)
                self.assertEqual(await remote.readexactly(len(data)), data)
                target.write(b"authenticated-by-yggdrasil")
                self.assertEqual(await source.readexactly(len(b"authenticated-by-yggdrasil")), b"authenticated-by-yggdrasil")
                client.close()
                target.close()
                await proxy.close()

    async def test_lock_releases_parked_entry_and_refusal_keeps_normal_dial(self):
        transport, host, _ = self.recovering_transport()
        proxy = transport.onion
        reader, writer = asyncio.StreamReader(), Mock()
        writer.drain = AsyncMock()
        reader.feed_data(b"P")
        proxy.dial = AsyncMock(return_value=(reader,writer))
        proxy.warm_standby(host)
        await proxy.standby[1]
        await proxy.close()
        writer.close.assert_called_once()
        self.assertIsNone(proxy.standby)
        reader, writer = asyncio.StreamReader(), Mock()
        writer.drain = AsyncMock()
        reader.feed_eof()
        proxy.dial = AsyncMock(return_value=(reader,writer))
        proxy.standby_after = 0
        proxy.warm_standby(host)
        with self.assertRaises(asyncio.IncompleteReadError):
            await proxy.standby[1]
        writer.close.assert_called_once()
        fresh = (asyncio.StreamReader(),Mock())
        fresh[1].drain = AsyncMock()
        fresh[0].feed_data(b"PR")
        proxy.dial = AsyncMock(return_value=fresh)
        self.assertEqual(await proxy.dial_for_room(host), fresh)
        fresh[1].write.assert_called_once_with(runpy.run_path(str(linux/"onion_proxy.py"))["STANDBY"]+b"G")
        await proxy.close()

    async def test_standby_handshake_is_negotiated_per_signed_entry(self):
        transport, modern, _ = self.recovering_transport()
        proxy=transport.onion
        legacy=b"older.onion"
        proxy.allowed.add(legacy)
        proxy.standby_hosts.add(modern)
        proxy.dial_on_new_circuits = AsyncMock()
        await proxy.dial_for_room(legacy)
        proxy.dial_on_new_circuits.assert_awaited_once_with(legacy, standby=None, confirm=False)
        await proxy.dial_for_room(modern)
        proxy.dial_on_new_circuits.assert_awaited_with(modern, standby=None, confirm=True)

    async def test_spare_worker_uses_private_parallel_rendezvous_without_restarting_tor(self):
        bootstrap=api["bootstrap"]
        client=bootstrap["Transport"]()
        host=bootstrap["onion_host"](bytes([1])*32)
        entry="onion://"+host+":17907?key="+"ab"*32
        proxy=Mock()
        proxy.start=AsyncMock(return_value=12345)
        proxy.user=b"abc"
        proxy.prepare.return_value=asyncio.get_running_loop().create_future()
        proxy.close=AsyncMock()
        loopback=Mock()
        loopback.read_text.return_value="tls://127.0.0.1:17910?key="+"ca"*32
        with patch.dict(client.update.__globals__,LOOPBACK=loopback), patch.object(runpy,"run_path",return_value={"OnionProxy":Mock(return_value=proxy)}):
            try:
                await client.update([entry],warm_entry=entry)
                proxy.independent.assert_called_once_with(host.encode("ascii"))
                proxy.prepare.assert_called_once_with(host.encode("ascii"),cold_start=True)
                self.assertIs(client.priming,proxy.prepare.return_value)
            finally:
                await client.close()
        self.assertTrue(proxy.prepare.return_value.cancelled())

    async def test_cold_rendezvous_can_outlast_multiple_hedge_intervals(self):
        client,host,writer=self.recovering_transport()
        proxy=client.onion
        proxy.ISOLATION_INTERVAL=.02
        slow=asyncio.Event()
        started=0
        active=0
        async def dial(_host,isolation=None):
            nonlocal started,active
            started+=1
            active+=1
            self.assertLessEqual(active,2)
            try:
                if started>=4:
                    slow.set()
                if isolation is None:
                    await slow.wait()
                    return object(),writer
                await asyncio.Future()
            finally:
                active-=1
        proxy.dial=dial
        _,result=await asyncio.wait_for(proxy.dial_on_new_circuits(
            host,first_delay=.01,keep_initial=True),1)
        self.assertIs(result,writer)
        self.assertEqual(active,0)

    async def test_first_ready_onion_is_reused_and_lock_closes_unused_stream(self):
        transport = api["bootstrap"]
        hosts = [transport["onion_host"](bytes([i])*32) for i in (1,2)]
        entries = [f"onion://{host}:17907?key="+"91"*32 for host in hosts]
        proxy = runpy.run_path(str(linux/"onion_proxy.py"))["OnionProxy"](entries)
        from unittest.mock import Mock
        stream = Mock()
        async def dial(host, isolation=None):
            if host == hosts[0].encode():
                raise ConnectionRefusedError()
            return object(),stream
        proxy.dial = AsyncMock(side_effect=dial)
        await proxy.ready()
        self.assertIs((await proxy.prepare(hosts[1].encode()))[1],stream)
        self.assertEqual(proxy.dial.await_count,2)
        await proxy.close()
        stream.close.assert_called_once()


if __name__=="__main__":unittest.main()
