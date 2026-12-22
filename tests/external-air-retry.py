"""Повторные попытки комнаты после временной потери маршрута в установленном клиенте."""
import asyncio
import errno
import json
import os
import select
import signal
import socket
import subprocess
import sys
from pathlib import Path
import runpy
import unittest
from unittest.mock import AsyncMock, Mock, patch

native = Path("/opt/altnet-browser/Browser/altnet-linux/voice_transport.py")
voice = runpy.run_path(str(native))


class MailboxAudioEvidence(unittest.TestCase):
    def test_every_audio_round_accepts_measurements_and_rejects_a_status_flag(self):
        import http.client
        import threading

        mailbox = runpy.run_path(str(Path(__file__).with_name("external-air-mailbox.py")))
        headers = {"Authorization": "Bearer " + mailbox["token"]}
        observation = {"Hz440": 810, "Hz880": 4, "Hz1220": 3, "samples": 48000}
        with mailbox["ThreadingHTTPServer"](("127.0.0.1", 0), mailbox["Handler"]) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                for key in sorted(mailbox["INCOMING"]):
                    if not key.startswith("result"):
                        continue
                    for value, status in ((True, 400), (observation, 200)):
                        with self.subTest(key=key, expected=status):
                            client = http.client.HTTPConnection(*server.server_address, timeout=3)
                            try:
                                client.request("POST", "/" + key, json.dumps(value), headers)
                                response = client.getresponse()
                                response.read()
                                self.assertEqual(response.status, status)
                            finally:
                                client.close()
            finally:
                server.shutdown()
                worker.join()


class RoomRetry(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.route = {"selfName": "Маяк", "peerName": "Стриж"}
        self.context = object()
        self.pin = b"peer certificate fixture"
        self.room = voice["Room"](voice["Session"](), ([(self.route, self.context, self.pin, "peer")], b"room fixture"))
        self.room.session.devices = Mock()

    async def test_peer_promotion_needs_fresh_event_and_fast_room(self):
        for fast in (True,False):
            ch=voice["RoomChannels"](None,True,dict(fastRoom=fast))
            ch.connected_at=5
            ch.ever_connected=True
            ch.pinned_switch(4)
            self.assertFalse(ch.switch.is_set())
            ch.pinned_switch(6)
            self.assertEqual(ch.switch.is_set(),fast)
            ch.switch.clear()
            ch.pinned_switch(6)
            self.assertFalse(ch.switch.is_set())
            ch.waiting_since=7
            ch.pinned_switch(8)
            self.assertEqual(ch.confirmed_peer.is_set(),fast)

    async def test_only_listener_wakes_parked_tls_on_fresh_route_bytes(self):
        listener=voice["RoomChannels"](None,True)
        caller=voice["RoomChannels"](None,False)
        self.room.channels={caller,listener}
        listener.waiting_since=caller.waiting_since=10
        self.room.route_received(9)
        self.assertFalse(listener.wake.is_set())
        self.room.route_received(11)
        self.assertTrue(listener.wake.is_set())
        self.assertTrue(caller.mesh_hint.is_set())
        self.assertFalse(caller.wake.is_set())
        self.room.session.devices.read.assert_not_called()

    async def test_guard_wakes_candidate_but_keeps_the_parked_tls_stream_quiet(self):
        listener=voice["RoomChannels"](None,True)
        self.room.channels={listener}
        listener.waiting_since=11
        listener.reverse_negotiated=True
        self.room.route_received(0,10)
        self.assertFalse(listener.mesh_hint.is_set())
        self.room.route_received(0,12)
        self.assertTrue(listener.mesh_hint.is_set())
        self.assertFalse(listener.wake.is_set())
        self.assertFalse(listener.peer_return.is_set())
        self.room.route_received(13,12)
        self.assertTrue(listener.peer_return.is_set())
        self.room.session.devices.read.assert_not_called()

    async def test_intermediate_peer_leaves_late_stream_quiet_when_both_are_ready(self):
        listener=voice["RoomChannels"](None,True)
        listener.late_waits_for_echo=True
        listener.reverse_negotiated=True
        listener.waiting_since=10
        self.room.channels={listener}
        self.room.route_received(11,10.5)
        self.assertTrue(listener.peer_return.is_set() and listener.mesh_hint.is_set())
        self.assertFalse(listener.confirmed_peer.is_set())
        self.room.route_received(12,10.5,11.5)
        self.assertTrue(listener.confirmed_peer.is_set())
        self.assertFalse(listener.wake.is_set())
        self.assertFalse(self.room.ready.is_set())

    async def test_returning_peer_can_reach_tls_while_old_syn_is_still_delayed(self):
        loop = asyncio.get_running_loop()
        notice = asyncio.Event()
        started = asyncio.Event()
        first, second = Mock(), Mock()
        sockets = Mock(side_effect=[first, second])
        target = {"peer":"::1", "port":443}
        async def connect(sock, addr):
            self.assertEqual(addr, ("::1",443))
            if sock is first:
                started.set()
                await asyncio.Future()
        dial = voice["connect_room_peer"]
        with patch.dict(dial.__globals__, bound_socket=sockets), patch.object(loop,"sock_connect",connect):
            task = asyncio.create_task(dial(target, 5, notice))
            self.addAsyncCleanup(self.cancel_attempt,task)
            await asyncio.wait_for(started.wait(), 1)
            await asyncio.sleep(.85)
            sockets.assert_called_once()
            notice.set()
            self.assertIs(await asyncio.wait_for(task, 1), second)
        self.assertEqual(sockets.call_count,2)
        first.close.assert_called_once()
        second.close.assert_not_called()

    @staticmethod
    async def cancel_attempt(task):
        task.cancel()
        await asyncio.gather(task,return_exceptions=True)

    async def test_committed_recovery_sends_empty_frame_before_audio_device_start(self):
        writer=Mock()
        writer.drain=AsyncMock()
        channels=Mock(ever_connected=True,media_ready=False)
        reader=asyncio.StreamReader()
        channels.acquire=AsyncMock(return_value=(reader,writer))
        writer.write.side_effect=lambda _frame: reader.feed_data(b"\x00\x00")
        def open_audio():
            writer.write.assert_called_once_with(b"\x00\x00")
            writer.drain.assert_awaited_once()
            raise RuntimeError("stop after device boundary")
        with patch.dict(self.room.media_loop.__globals__, Pulse=open_audio):
            with self.assertRaisesRegex(RuntimeError,"device boundary"):
                await self.room.media_loop(self.route, "peer", channels)
        self.room.session.devices.read.assert_not_called()

    async def test_recovery_keeps_capture_closed_until_first_complete_frame(self):
        reader = asyncio.StreamReader()
        writer = Mock()
        writer.drain = AsyncMock()
        channels = Mock(ever_connected=True,media_ready=False)
        channels.acquire = AsyncMock(return_value=(reader, writer))
        opened = asyncio.Event()
        def open_audio():
            opened.set()
            raise RuntimeError("stop before capture")
        with patch.dict(self.room.media_loop.__globals__, Pulse=open_audio):
            task = asyncio.create_task(self.room.media_loop(self.route, "peer", channels))
            self.addAsyncCleanup(self.cancel_attempt, task)
            reader.feed_data(b"\x00\x03A")
            await asyncio.sleep(1.1)
            self.assertFalse(opened.is_set())
            self.assertFalse(self.room.ready.is_set())
            self.assertGreaterEqual(writer.write.call_count,2)
            self.assertTrue(all(call.args == (b"\x00\x00",) for call in writer.write.call_args_list))
            reader.feed_data(b"BC")
            with self.assertRaisesRegex(RuntimeError,"before capture"):
                await asyncio.wait_for(task, 1)
        self.assertTrue(opened.is_set())
        self.room.session.devices.read.assert_not_called()

    async def test_first_legacy_audio_after_resume_is_decoded_once(self):
        reader = asyncio.StreamReader()
        reader.feed_data(b"\x00\x03abc\x00\x03def")
        reader.feed_eof()
        writer=Mock()
        writer.drain=AsyncMock()
        first=await voice["resume_audio"](reader, writer)
        codec, meter, output = Mock(), voice["Meter"](), Mock()
        # These are packet labels rather than aligned PCM samples.
        meter.feed = Mock()
        self.assertFalse(meter.video_playout())
        codec.decode.side_effect=lambda packet:packet
        output.play=AsyncMock()
        with self.assertRaises(asyncio.IncompleteReadError):
            await self.room.session.receive(reader, codec, meter, output, first)
        self.assertEqual([call.args for call in codec.decode.call_args_list],[(b"abc",),(b"def",)])
        self.assertEqual([call.args for call in output.play.await_args_list],[(b"abc",),(b"def",)])

    async def test_reconnect_commits_once_and_checks_the_room_before_audio(self):
        preface=b"accepted-room"
        for received in (preface,b"another-room!"):
            with self.subTest(received=received):
                reader=asyncio.StreamReader()
                writer=Mock()
                writer.get_extra_info.return_value.selected_alpn_protocol.return_value=voice["RoomChannels"].protocol
                async def drain():
                    pass
                writer.drain=drain
                writer.write.side_effect=lambda data: reader.feed_data(received+b"A") if data==b"C" else None
                async def fresh():
                    return reader,writer
                channels=voice["RoomChannels"](None,False,reconnect=fresh,preface=preface)
                channels.ever_connected=True
                if received==preface:
                    self.assertEqual(await channels.acquire(),(reader,writer))
                else:
                    with self.assertRaises(voice["VoiceError"]):
                        await channels.acquire()
                    writer.transport.abort.assert_called_once()
                writer.write.assert_called_once_with(b"C")

    async def connect(self):
        await self.room.link(self.route, self.context, self.pin, "peer")

    async def test_loss_of_route_retries_same_authenticated_session(self):
        for code in (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN, errno.EHOSTDOWN,
                     errno.ENODEV, errno.EADDRNOTAVAIL):
            with self.subTest(code=code):
                retried = asyncio.Event()
                calls = []
                async def route(*args):
                    calls.append(args)
                    if len(calls)==1:
                        raise OSError(code, "temporary route loss")
                    retried.set()
                    await asyncio.Future()
                self.room.session.devices.reset_mock()
                with patch.dict(self.room.link.__globals__, routed_stream=route):
                    task = asyncio.create_task(self.connect())
                    try:
                        await asyncio.wait_for(retried.wait(), 4)
                        self.assertEqual([args[:4] for args in calls],[(self.route,self.context,self.pin,self.room.preface)]*2)
                        self.assertIs(calls[0][4],calls[1][4])
                        self.assertEqual(self.room.session.phase,"waiting")
                        self.assertFalse(self.room.ready.is_set())
                        self.room.session.devices.mute.assert_called_once()
                    finally:
                        task.cancel()
                        await asyncio.gather(task,return_exceptions=True)

    async def test_permanent_failures_propagate(self):
        for error in (PermissionError(errno.EACCES,"access"),voice["VoiceError"]("pin mismatch")):
            with self.subTest(type=type(error).__name__):
                with patch.dict(self.room.link.__globals__,routed_stream=Mock(side_effect=error)):
                    with self.assertRaises(type(error)):
                        await asyncio.wait_for(self.connect(),2)


class DialTimingTests(unittest.TestCase):
    def test_short_retries_start_only_after_authentication(self):
        timing = voice["RoomDial"]()
        self.assertEqual(timing.timeout(0,0),4)
        timing.last_connect = .2
        self.assertEqual([timing.timeout(i,i*2) for i in range(5)],[1.1,1.1,1.1,4,1.1])
        self.assertEqual(timing.timeout(0,90),4)

    def test_long_round_trip_keeps_full_budget(self):
        timing = voice["RoomDial"]()
        timing.last_connect = 1.4
        self.assertEqual(timing.timeout(0,0),4)


class StandbyMedia(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        channels = voice["RoomChannels"]
        negotiated = patch.object(channels, "negotiated", return_value=True)
        negotiated.start()
        self.addCleanup(negotiated.stop)
        self.queues = [asyncio.Queue(), asyncio.Queue()]
        self.channels = [channels(q.get, server) for q, server in zip(self.queues, (False, True))]
        for channel in self.channels:
            self.addAsyncCleanup(channel.close)

    async def pair(self):
        sockets = socket.socketpair()
        streams = await asyncio.gather(*(asyncio.open_connection(sock=s) for s in sockets))
        for _, writer in streams:
            self.addCleanup(writer.transport.abort)
        return streams

    async def recovery(self):
        warm = await self.pair()
        for channel, queue, stream in zip(self.channels, self.queues, warm):
            queue.put_nowait(stream)
            channel.prepare(stream[1])
            await channel.spare
        tasks = [asyncio.create_task(channel.acquire()) for channel in self.channels]
        for task in tasks:
            self.addCleanup(task.cancel)
        await asyncio.sleep(0)
        return warm, tasks

    async def test_standby_wake_preserves_first_byte_and_requires_fresh_proof(self):
        pairs=await self.pair()
        responder,caller=self.channels
        cls=voice["RoomChannels"]
        with patch.object(cls,"selected_protocol",return_value=cls.dual_protocol):
            for i,ch in enumerate(self.channels):
                self.queues[i].put_nowait(pairs[i])
                ch.prepare(pairs[i][1])
                await ch.spare
            monitor=asyncio.create_task(responder.watch_switch())
            start=asyncio.create_task(caller.acquire())
            await asyncio.sleep(.01)
            caller.wake.set()
            with self.assertRaises(ConnectionError):
                await asyncio.wait_for(monitor,1)
            self.assertFalse(start.done())
            result=await asyncio.wait_for(asyncio.gather(responder.acquire(),start),1)
            self.assertEqual(result,pairs)
            pairs[0][1].write(b"ok")
            self.assertEqual(await pairs[1][0].readexactly(2),b"ok")

    async def test_either_participant_can_wake_the_same_authenticated_spare(self):
        for index in (0, 1):
            warm, tasks = await self.recovery()
            self.assertFalse(any(t.done() for t in tasks))
            self.channels[index].wake.set()
            selected = await asyncio.wait_for(asyncio.gather(*tasks), 2)
            self.assertEqual(selected, warm)
            selected[0][1].write(b"audio")
            self.assertEqual(await selected[1][0].readexactly(5), b"audio")

    async def test_cold_path_wins_while_the_idle_spare_has_no_proof_of_life(self):
        warm, tasks = await self.recovery()
        cold = await self.pair()
        for queue, stream in zip(self.queues, cold):
            queue.put_nowait(stream)
        self.assertEqual(await asyncio.wait_for(asyncio.gather(*tasks), 2), cold)
        self.assertTrue(all(writer.is_closing() for _, writer in warm))

    async def test_current_challenge_selects_only_one_warm_stream_without_extra_ack(self):
        for protocol in voice["RoomChannels"].confirmed_protocols:
            with patch.object(voice["RoomChannels"],"selected_protocol",return_value=protocol):
                for index in (0,1):
                    warm,tasks=await self.recovery()
                    self.channels[index].wake.set()
                    pairs=await asyncio.wait_for(asyncio.gather(*tasks),2)
                    self.assertEqual(pairs,warm)
                    for i in (0,1):
                        pairs[i][1].write(b"frame")
                        self.assertEqual(await pairs[1-i][0].readexactly(5),b"frame")

    async def test_early_and_late_reserves_commit_one_socket_and_preserve_audio_framing(self):
        protocol = voice["RoomChannels"].dual_protocol
        for signal in ("early","late","both"):
            originals, reverse = await self.pair(), await self.pair()
            reverse_queues=[asyncio.Queue(), asyncio.Queue()]
            with patch.object(voice["RoomChannels"],"selected_protocol",return_value=protocol):
                for i, channel in enumerate(self.channels):
                    channel.reverse=reverse_queues[i].get
                    self.queues[i].put_nowait(originals[i])
                    reverse_queues[i].put_nowait(reverse[i])
                    channel.prepare(originals[i][1])
                    await asyncio.gather(channel.spare,channel.early_spare)
                tasks=[asyncio.create_task(ch.acquire()) for ch in self.channels]
                for task in tasks:
                    self.addCleanup(task.cancel)
                await asyncio.sleep(.01)
                self.assertFalse(any(task.done() for task in tasks))
                if signal in ("early","both"):
                    self.channels[1].confirmed_peer.set()
                if signal in ("late","both"):
                    self.channels[1].wake.set()
                pairs=await asyncio.wait_for(asyncio.gather(*tasks),2)
                self.assertTrue(pairs==originals or pairs==reverse)
                if signal!="both":
                    self.assertEqual(pairs, reverse if signal=="early" else originals)
                self.assertTrue(all(ch.media_ready for ch in self.channels))
                losing = reverse if pairs==originals else originals
                self.assertTrue(all(writer.is_closing() for _,writer in losing))
                for i in (0,1):
                    pairs[i][1].write(b"VOICE")
                    self.assertEqual(await pairs[1-i][0].readexactly(5),b"VOICE")

    async def test_previous_protocols_prepare_only_their_single_compatible_standby(self):
        cls=voice["RoomChannels"]
        for previous in (cls.wake_protocol,cls.resume_protocol,cls.return_protocol,cls.protocol):
            with self.subTest(protocol=previous):
                warm,_=await self.pair()
                reverse=AsyncMock()
                channel=cls(AsyncMock(return_value=warm),True,reverse=reverse)
                with patch.object(cls,"selected_protocol",return_value=previous):
                    channel.prepare(warm[1])
                    try:
                        self.assertIs(await channel.spare,warm)
                        self.assertIsNone(channel.early_spare)
                        reverse.assert_not_awaited()
                    finally:
                        await channel.close()
                    self.assertTrue(warm[1].is_closing())

    async def test_late_responder_keeps_tcp_quiet_until_fresh_peer_challenge(self):
        channel=voice["RoomChannels"](None,False)
        channel.late_waits_for_echo=True
        channel.wake.set()
        reader,writer=asyncio.StreamReader(),Mock()
        writer.drain=AsyncMock()
        nonce=bytes(range(16))
        with patch.object(type(channel),"selected_protocol",return_value=channel.dual_protocol):
            ready=asyncio.create_task(channel.propose((reader,writer)))
            self.addCleanup(ready.cancel)
            await asyncio.sleep(.02)
            writer.write.assert_not_called()
            reader.feed_data(b"P"+nonce+b"C\0\0")
            self.assertEqual(await asyncio.wait_for(ready,1),(reader,writer))
            writer.write.assert_called_once_with(b"R"+nonce+b"\0\0")

    async def test_wrong_readiness_frame_never_activates_parked_tls(self):
        channels=voice["RoomChannels"](None, True)
        channels.wake.set()
        reader,writer=asyncio.StreamReader(),Mock()
        writer.drain=AsyncMock()
        writer.write.side_effect=lambda packet: reader.feed_data(b"R"+packet[1:]+b"XX")
        with patch.object(type(channels),"selected_protocol",return_value=channels.dual_protocol):
            with self.assertRaisesRegex(voice["VoiceError"],"готовность к звуку"):
                await asyncio.wait_for(channels.propose((reader,writer)),1)
        self.assertFalse(channels.media_ready)
        writer.transport.abort.assert_called_once()

    async def test_stale_challenge_never_commits_or_opens_audio(self):
        ch=voice["RoomChannels"](None,False)
        reader=asyncio.StreamReader()
        writer=Mock()
        async def drain():pass
        writer.drain=drain
        writer.write.side_effect=lambda data:reader.feed_data(b"R"+bytes(v^255 for v in data[1:]))
        ch.wake.set()
        with patch.object(ch,"selected_protocol",return_value=ch.resume_protocol):
            with self.assertRaises(voice["VoiceError"]):
                await asyncio.wait_for(ch.propose((reader,writer)),1)
        self.assertEqual([c.args[0][:1] for c in writer.write.call_args_list],[b"P"])
        self.assertTrue(writer.transport.abort.called)

    async def test_dead_idle_spare_is_rebuilt_during_healthy_audio(self):
        channel = self.channels[0]
        first, remote = await self.pair()
        self.queues[0].put_nowait(first)
        channel.prepare(first[1])
        await channel.spare
        remote[1].transport.abort()
        await asyncio.wait_for(first[0].read(1), 2)
        replacement, _ = await self.pair()
        self.queues[0].put_nowait(replacement)
        channel.refresh()
        self.assertEqual(await asyncio.wait_for(channel.spare, 2), replacement)

    async def test_echo_alone_does_not_activate_the_microphone(self):
        channel = self.channels[0]
        channel.route = {"peer":"200::1", "source":"200::2", "interface":"test"}
        local, remote = await self.pair()
        self.queues[0].put_nowait(local)
        channel.prepare(local[1])
        await channel.spare
        async def echo(route):
            return True
        with patch.dict(channel.acquire.__globals__,wait_mesh_echo=echo):
            task = asyncio.create_task(channel.acquire())
            try:
                self.assertEqual(await asyncio.wait_for(remote[0].readexactly(1), 2), b"?")
                self.assertFalse(task.done())
                remote[1].write(b"!")
                self.assertEqual(await asyncio.wait_for(remote[0].readexactly(1), 2), b"C")
                self.assertFalse(task.done())
                remote[1].write(b"A")
                self.assertEqual(await asyncio.wait_for(task, 2), local)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def test_one_way_mesh_hint_keeps_idle_tls_quiet_until_round_trip(self):
        channel=self.channels[0]
        channel.route={"peer":"200::1","source":"200::2","interface":"test"}
        local,remote=await self.pair()
        self.queues[0].put_nowait(local)
        channel.prepare(local[1])
        await channel.spare
        verified=asyncio.Event()
        async def echo(route):
            await verified.wait()
            return True
        with patch.dict(channel.acquire.__globals__,wait_mesh_echo=echo):
            task=asyncio.create_task(channel.acquire())
            try:
                await asyncio.sleep(0)
                channel.mesh_hint.set()
                with self.assertRaises(asyncio.TimeoutError):
                    await asyncio.wait_for(remote[0].readexactly(1),.06)
                verified.set()
                self.assertEqual(await asyncio.wait_for(remote[0].readexactly(1),1),b"?")
                self.assertFalse(task.done())
            finally:
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)

    async def test_one_way_return_starts_new_tcp_before_echo_without_committing_audio(self):
        channel = self.channels[0]
        channel.ever_connected = True
        channel.route = {"peer":"200::1", "source":"200::2", "interface":"test"}
        calls = []
        second_dial = asyncio.Event()
        async def dial():
            calls.append(True)
            if len(calls) == 2:
                second_dial.set()
            await asyncio.Future()
        async def silent_echo(route):
            await asyncio.Future()
        channel.dial = dial
        with patch.dict(channel.acquire.__globals__,wait_mesh_echo=silent_echo):
            task = asyncio.create_task(channel.acquire())
            try:
                await asyncio.sleep(0)
                channel.mesh_hint.set()
                await asyncio.wait_for(second_dial.wait(),1)
                self.assertFalse(task.done())
                self.assertFalse(channel.wake.is_set())
            finally:
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)

    async def test_lost_handshake_after_mesh_hint_does_not_strand_second_attempt(self):
        channel=self.channels[0]
        channel.ever_connected=True
        channel.route={"peer":"200::1","source":"200::2","interface":"test"}
        retried=asyncio.Event()
        dials=0
        async def dial():
            nonlocal dials
            dials+=1
            if dials==2:
                raise ConnectionResetError()
            if dials==3:
                retried.set()
            await asyncio.Future()
        async def silent(route):
            await asyncio.Future()
        channel.dial=dial
        with patch.dict(channel.acquire.__globals__,wait_mesh_echo=silent):
            task=asyncio.create_task(channel.acquire())
            try:
                await asyncio.sleep(0)
                channel.mesh_hint.set()
                await asyncio.wait_for(retried.wait(),2)
                self.assertFalse(task.done())
                self.assertEqual(dials,3)
            finally:
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)

    async def test_leave_while_waiting_closes_spares(self):
        warm, tasks = await self.recovery()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.assertTrue(all(writer.is_closing() for _, writer in warm))


class OwnerExit(unittest.TestCase):
    def test_owner_death_stops_helper_even_with_open_command_pipe(self):
        owner_code = """
import subprocess, sys, time
child=subprocess.Popen([sys.executable,"-IB",sys.argv[1],"--contact-air"],
                       stdin=int(sys.argv[2]),stdout=int(sys.argv[3]),close_fds=True)
print(child.pid,flush=True)
time.sleep(60)
"""
        read_cmd,write_cmd=os.pipe()
        read_reply,write_reply=os.pipe()
        with os.fdopen(read_cmd,"rb") as read, os.fdopen(write_cmd,"wb") as write, \
             os.fdopen(read_reply,"rb") as reply, os.fdopen(write_reply,"wb") as output:
            owner=subprocess.Popen([sys.executable,"-c",owner_code,str(native),str(read.fileno()),str(output.fileno())],
                                   stdout=subprocess.PIPE,pass_fds=(read.fileno(),output.fileno()))
            handle=None
            try:
                handle=os.pidfd_open(int(owner.stdout.readline()))
                write.write(b'{"op":"airPoll","arg":{}}\n')
                write.flush()
                self.assertTrue(select.select([reply],[],[],8)[0])
                self.assertIn("value",json.loads(reply.readline()))
                owner.terminate()
                owner.wait(timeout=5)
                self.assertTrue(select.select([handle],[],[],2)[0],"old helper still alive")
            finally:
                if owner.poll() is None:
                    owner.kill()
                    owner.wait()
                owner.stdout.close()
                if handle is not None:
                    if not select.select([handle],[],[],0)[0]:
                        signal.pidfd_send_signal(handle,signal.SIGKILL)
                    os.close(handle)


if __name__=="__main__":
    unittest.main()

