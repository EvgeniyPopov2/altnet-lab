"""Согласие HD-камеры: настоящий обработчик IPC/дорожки, захват и сеть заменены фикстурой."""
import ast
import asyncio
import ssl
from pathlib import Path
import sys
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import patch

LINUX = Path(__file__).resolve().parents[1] / "browser/tor-browser/linux"
sys.path.insert(0, str(LINUX))
import air_tracks

KEY_FRAME = b"\x10\x00\x00\x9d\x01\x2a" + struct.pack("<HH", 1280, 720)


def require(value, message="invalid"):
    if not value:
        raise ValueError(message)


# Исполняем неизменённый метод из продукта, не требуя Linux ioctl на машине тестов.
tree = ast.parse((LINUX / "contact_air.py").read_text(encoding="utf-8"))
command_node = next(n for c in tree.body if isinstance(c, ast.ClassDef) and c.name == "Lobby"
                    for n in c.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "command")


async def packet(writer, value):
    await writer.drain()


class Fixture:
    def __init__(self):
        self.now = 100.
        self.physical = {"video2": ("usb-camera", 20, 200, 2000), "video3": ("other", 30, 300, 3000)}
        self.devices = {"video2": "camera", "video3": "other"}
        self.members = {name: (name, SimpleNamespace(distant_video=set(),
            audio_delayed=lambda **_: False), asyncio.Queue()) for name in ("b", "c")}
        roster = [{"id": name, "device": name+"-device", "certificate": name+"-cert", "address": name+"-route"} for name in "abc"]
        self.lobby = SimpleNamespace(room="accepted-room", device="own-profile", me=roster[0], roster=roster,
            known={p["id"]: (p.copy(), (p["id"]+"-pin").encode()) for p in roster[1:]},
            session=SimpleNamespace(phase="connected"), expire=lambda: None,
            video=SimpleNamespace(connection=self.members.get, capture=False, resume=False),
            voice=SimpleNamespace(media_diagnostic=lambda **_: None))
        self.tracks = self.lobby.tracks = air_tracks.Tracks(self.lobby, packet)
        self.tracks.snapshot(["720p30"], spatial=True, reserve_feedback=True)
        self.starts, self.ends, self.camera_checks = [], [], []
        self.capture_started = asyncio.Queue()
        self.live = set()
        self.overlap = False
        self.open_gate = asyncio.Event()
        self.open_gate.set()
        self.capture_end_gate = asyncio.Event()
        self.capture_end_gate.set()
        self.capture_start_gate = asyncio.Event()
        self.capture_start_gate.set()
        self.capture_callbacks, self.capture_errors = [], []
        self.next_error = None

        async def agreed(*args):
            await self.open_gate.wait()
            if self.next_error:
                error, self.next_error = self.next_error, None
                raise error
            return "720p30", 3

        self.tracks.agreed_mode = agreed

        def camera(device):
            device = device or next(iter(self.devices), "")
            require(device in self.devices)
            self.camera_checks.append(device)
            return ["ffmpeg", "-i", "/dev/"+device]

        async def capture(tracks, desc, geometry, camera_args, device, *_):
            self.capture_callbacks.append(camera_args)
            await self.capture_start_gate.wait()
            try:
                camera_args(device)
            except air_tracks.TrackUnavailable as error:
                self.capture_errors.append(type(error).__name__)
                return
            self.overlap |= bool(self.live)
            self.live.add(desc["id"])
            self.starts.append((desc["id"], device, geometry))
            self.capture_started.put_nowait(desc["id"])
            try:
                await asyncio.Event().wait()
            finally:
                await self.capture_end_gate.wait()
                self.live.discard(desc["id"])
                self.ends.append(desc["id"])

        def identify(device):
            if device not in self.physical:
                raise FileNotFoundError()
            return self.physical[device]

        scope = {"asyncio": asyncio, "require": require, "track_module": vars(air_tracks),
            "capture_module": {"capabilities": lambda: {"camera": True, "screen": True}, "run": capture},
            "video_module": {"camera_devices": lambda: self.devices.copy(), "camera_args": camera,
                             "camera_identity": identify}}
        exec(compile(ast.Module(body=[command_node], type_ignores=[]), "actual-Lobby.command", "exec"), scope)
        self.command = lambda op, arg: scope["command"](self.lobby, op, arg)

    async def open(self, **changes):
        arg = dict(room=self.lobby.room, source="camera", format="1080p60", native=True, device="",
                   resume=True, negotiate=True, asyncOpen=True, spatial=True, reserveFeedback=True)
        arg.update(changes)
        return await self.command("airTrackOpen", arg)

    async def poll(self):
        return await self.command("airTrackPoll", dict(room=self.lobby.room, formats=["720p30"], spatial=True,
                                                      reserveFeedback=True))

    async def flush(self):
        for _ in range(8):
            await asyncio.sleep(0)

    async def tick(self, advance=0):
        # Имитируем живую панель на всём интервале, не скрывая истечение lease.
        while advance > 3:
            self.now += 3
            advance -= 3
            await self.poll()
        self.now += advance
        await self.poll()
        await asyncio.sleep(.27)
        await self.flush()

    async def close(self):
        self.capture_end_gate.set()
        task = self.tracks.resume_job
        self.tracks.close()
        await self.flush()
        await asyncio.gather(*list(self.tracks.jobs), *([task] if task else []), return_exceptions=True)


class Recovery(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.fx = None
        self.clock = patch.object(air_tracks, "time", SimpleNamespace(monotonic=lambda: self.fx.now if self.fx else 100.))
        self.clock.start()
        self.fx = Fixture()

    async def asyncTearDown(self):
        await self.fx.close()
        self.clock.stop()

    async def started(self):
        opened = await self.fx.open()
        await self.fx.flush()
        self.assertEqual(len(self.fx.starts), 1)
        return opened["id"]

    async def test_first_format_timeout_retries_under_original_camera_consent(self):
        f = self.fx
        f.next_error = air_tracks.TrackTransient("format query timed out")
        control = (await f.open())["id"]
        await f.flush()
        self.assertFalse(f.starts)
        self.assertEqual(f.tracks.control_id(), control)
        state = f.tracks.status(control)
        self.assertTrue(state["pending"])
        self.assertEqual(state["reconnecting"], {"id": control, "remainingMs": 90000})
        deadline = f.tracks.resume.deadline
        f.next_error = air_tracks.TrackTransient("route still unavailable")
        await f.tick(.3)
        self.assertFalse(f.starts)
        self.assertEqual(f.tracks.resume.deadline, deadline)
        await f.tick(1.1)
        self.assertEqual(len(f.starts), 1)
        self.assertEqual(f.starts[0][1], "video2")
        self.assertEqual(f.tracks.control_id(), control)
        self.assertEqual(f.tracks.resume.awaiting, {"b", "c"})
        for who in ("b", "c"):
            f.tracks.confirm_frame(who, f.members[who], f.tracks.local)
        self.assertIsNone(f.tracks.reconnecting())

    async def test_first_format_timeout_respects_cancel_and_opt_out(self):
        f = self.fx
        for opt_in in (True, False):
            with self.subTest(opt_in=opt_in):
                f.next_error = air_tracks.TrackTransient("format query timed out")
                control = (await f.open(resume=opt_in))["id"]
                await f.flush()
                if opt_in:
                    self.assertIsNotNone(f.tracks.reconnecting())
                    await f.command("airTrackStop", {"room": f.lobby.room, "id": control})
                else:
                    self.assertIn("error", f.tracks.status(control))
                await f.tick(1.1)
                self.assertIsNone(f.tracks.resume)
                self.assertFalse(f.starts)

    async def test_peer_certificate_failure_does_not_retry_initial_camera(self):
        f = self.fx
        async def untrusted_peer(*_):
            raise ssl.SSLCertVerificationError("untrusted test certificate")
        f.tracks.agreed_mode = air_tracks.Tracks.agreed_mode.__get__(f.tracks)
        f.tracks.media_stream = untrusted_peer
        control = (await f.open())["id"]
        await f.flush()
        await f.flush()
        self.assertIsNone(f.tracks.resume)
        self.assertIn("сертификат", f.tracks.status(control)["error"].lower())
        self.assertFalse(f.starts)

    async def test_native_reconnect_preserves_control_but_replaces_wire_id_and_releases_capture(self):
        f = self.fx
        control = await self.started()
        old_wire = f.tracks.local["id"]
        old_member = f.members.pop("b")
        f.tracks.disconnected("b")
        await f.flush()
        state = await f.poll()
        self.assertEqual(state["controlId"], control)
        self.assertEqual(state["reconnecting"], {"id": control, "remainingMs": 90000})
        self.assertIsNone(state["local"])
        self.assertFalse(f.live)
        self.assertEqual(f.ends, [old_wire])
        f.devices = {"video3": "other", "video2": "camera"}
        f.members["b"] = ("new-transport", old_member[1], asyncio.Queue())
        await f.tick(.3)
        self.assertEqual(len(f.starts), 2)
        self.assertNotEqual(f.tracks.local["id"], old_wire)
        self.assertEqual(f.tracks.control_id(), control)
        self.assertEqual([start[1] for start in f.starts], ["video2", "video2"])
        self.assertTrue(all(start[2] == air_tracks.FORMATS["720p30"] for start in f.starts))
        self.assertFalse(f.overlap)
        self.assertIsNotNone(f.tracks.reconnecting())
        f.tracks.put(0, KEY_FRAME)
        self.assertFalse(f.tracks.confirm_frame("b", f.members["b"], f.tracks.local))
        self.assertIsNotNone(f.tracks.reconnecting())
        self.assertTrue(f.tracks.confirm_frame("c", f.members["c"], f.tracks.local))
        state = await f.poll()
        self.assertIsNone(state["reconnecting"])
        self.assertEqual(state["modes"][0][:2], (1280, 720))
        await f.command("airTrackStop", dict(room=f.lobby.room, id=control))
        await f.flush()
        self.assertIsNone(f.tracks.resume)
        self.assertFalse(f.live)

    async def test_capture_cleanup_finishes_before_reopening(self):
        f = self.fx
        await self.started()
        f.capture_end_gate.clear()
        f.tracks.disconnected("b")
        await f.tick(.3)
        self.assertEqual(len(f.starts), 1)
        self.assertTrue(f.live)
        f.capture_end_gate.set()
        await f.tick(.3)
        self.assertEqual(len(f.starts), 2)
        self.assertFalse(f.overlap)

    async def test_all_original_participants_must_reconnect(self):
        f = self.fx
        await self.started()
        b, c = f.members.pop("b"), f.members.pop("c")
        f.tracks.disconnected("b")
        f.members["b"] = b
        await f.tick(1)
        self.assertEqual(len(f.starts), 1)
        f.members["c"] = c
        await f.tick(1)
        self.assertEqual(len(f.starts), 2)

    async def test_repeated_disconnection_does_not_extend_hard_deadline(self):
        f = self.fx
        await self.started()
        f.members.pop("b")
        f.tracks.disconnected("b")
        deadline = f.tracks.resume.deadline
        await f.tick(40)
        f.tracks.interrupted()
        self.assertEqual(f.tracks.resume.deadline, deadline)
        await f.tick(51)
        self.assertIsNone(f.tracks.resume)
        self.assertIsNone(f.tracks.control_id())
        self.assertEqual(len(f.starts), 1)

    async def test_explicit_stop_while_waiting_does_not_restart_when_peer_returns(self):
        f = self.fx
        control = await self.started()
        peer = f.members.pop("b")
        f.tracks.disconnected("b")
        await f.command("airTrackStop", dict(room=f.lobby.room, id=control))
        f.members["b"] = peer
        await f.tick(1)
        self.assertEqual(len(f.starts), 1)
        self.assertIsNone(f.tracks.resume)

    async def test_cancel_pending_and_late_reply_cannot_reopen_or_stop_new_consent(self):
        f = self.fx
        f.open_gate.clear()
        old = await f.open()
        await f.command("airTrackStop", dict(room=f.lobby.room, cancelPending=True))
        f.open_gate.set()
        await f.flush()
        self.assertFalse(f.starts)
        new = await f.open()
        await f.flush()
        await f.command("airTrackStop", dict(room=f.lobby.room, id=old["id"]))
        self.assertEqual(f.tracks.control_id(), new["id"])
        self.assertEqual(len(f.starts), 1)

    async def test_room_roster_profile_pin_card_and_physical_device_changes_revoke_consent(self):
        mutations = [lambda f: setattr(f.lobby, "room", "other-room"),
            lambda f: f.lobby.roster.append({"id": "new-person"}),
            lambda f: setattr(f.lobby, "device", "other-profile"),
            lambda f: setattr(f.lobby, "me", {**f.lobby.me, "device": "new-own-device"}),
            lambda f: f.lobby.known.__setitem__("b", (f.lobby.known["b"][0], b"different-pin")),
            lambda f: f.lobby.known.__setitem__("b", ({**f.lobby.known["b"][0], "address": "changed"}, b"b-pin")),
            lambda f: f.physical.__setitem__("video2", ("replaced-camera", 20, 200, 2000)),
            lambda f: f.physical.pop("video2")]
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                await self.fx.close()
                self.fx = Fixture()
                f = self.fx
                await self.started()
                f.members.pop("b")
                f.tracks.disconnected("b")
                mutate(f)
                await f.tick(1)
                self.assertIsNone(f.tracks.resume)
                self.assertFalse(f.live)
                self.assertEqual(len(f.starts), 1)

    async def test_changed_device_after_negotiation_is_not_opened(self):
        f = self.fx
        f.open_gate.clear()
        await f.open()
        f.physical["video2"] = ("replaced", 1, 2, 3)
        f.open_gate.set()
        await f.flush()
        self.assertFalse(f.starts)
        self.assertIsNone(f.tracks.resume)

    async def test_hidden_panel_or_stale_lease_cannot_regain_consent_by_polling(self):
        f = self.fx
        await self.started()
        await f.command("airTrackPoll", dict(room=f.lobby.room, formats=[]))
        await f.flush()
        self.assertIsNone(f.tracks.resume)
        await f.poll()
        self.assertIsNone(f.tracks.resume)

    async def test_late_poll_before_watch_cannot_revive_expired_panel_lease(self):
        f = self.fx
        await self.started()
        f.now += 5
        await f.poll()
        self.assertIsNone(f.tracks.resume)
        await f.flush()
        self.assertFalse(f.live)
        await f.open()
        await f.flush()
        f.now += 5
        await asyncio.sleep(.27)
        self.assertIsNone(f.tracks.resume)
        await f.poll()
        self.assertIsNone(f.tracks.resume)

    async def test_resume_rejects_screen_browser_capture_and_nonboolean_flags(self):
        for change in ({"source": "screen"}, {"native": False}, {"resume": 1}, {"resume": "true"},
                       {"negotiate": False}, {"asyncOpen": False}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                await self.fx.open(**change)
        self.assertIsNone(self.fx.tracks.resume)
        self.assertFalse(self.fx.starts)
        for flag in (1, "true", None):
            with self.assertRaises(ValueError):
                await self.fx.command("airTrackStop", dict(room=self.fx.lobby.room, cancelPending=flag))

    async def test_no_optin_or_incoming_poll_never_arms_resume(self):
        f = self.fx
        await f.poll()
        self.assertIsNone(f.tracks.resume)
        await f.open(resume=False)
        await f.flush()
        f.tracks.disconnected("b")
        await f.tick(1)
        self.assertIsNone(f.tracks.resume)
        self.assertEqual(len(f.starts), 1)

    async def test_transient_renegotiation_retries_with_same_deadline(self):
        f = self.fx
        await self.started()
        f.tracks.disconnected("b")
        deadline = f.tracks.resume.deadline
        f.next_error = air_tracks.TrackTransient("route unavailable")
        await f.tick(1)
        self.assertEqual(f.tracks.resume.deadline, deadline)
        self.assertEqual(len(f.starts), 1)
        await f.tick(1.1)
        self.assertEqual(len(f.starts), 2)

    async def test_close_cancels_waiting_consent_and_pending_jobs(self):
        f = self.fx
        await self.started()
        f.tracks.disconnected("b")
        await f.close()
        await f.poll()
        self.assertIsNone(f.tracks.resume)
        self.assertIsNone(f.tracks.resume_job)
        self.assertFalse(f.live)
        self.assertEqual(len(f.starts), 1)

    async def test_expiry_cancels_a_reconnect_negotiation_already_in_flight(self):
        f = self.fx
        await self.started()
        f.open_gate.clear()
        f.tracks.disconnected("b")
        await f.tick(1)
        self.assertIsNotNone(f.tracks.opening)
        await f.tick(90)
        self.assertIsNone(f.tracks.resume)
        f.open_gate.set()
        await f.flush()
        self.assertEqual(len(f.starts), 1)
        self.assertIsNone(f.tracks.local)

    async def test_protocol_rejection_never_automatically_reopens_camera(self):
        f = self.fx
        await self.started()
        class Reader:
            async def readexactly(self, count): return b"N"
        class Writer:
            def close(self): pass
            async def drain(self): pass
        async def signal(*_): return Reader(), Writer()
        f.lobby.signal_stream = signal
        f.tracks.targets["b"].put(0, b"test-frame-never-transmitted", True)
        await f.flush()
        self.assertIsNone(f.tracks.resume)
        self.assertIsNone(f.tracks.local)
        self.assertEqual(len(f.starts), 1)

    async def test_media_socket_failure_keeps_only_existing_camera_consent(self):
        f = self.fx
        control = await self.started()
        async def signal(*_): raise ConnectionResetError()
        f.lobby.signal_stream = signal
        f.tracks.targets["b"].put(0, b"test-frame-never-transmitted", True)
        # media_stream имеет один штатный повтор подключения после200мс.
        await asyncio.sleep(.23)
        await f.flush()
        self.assertEqual(f.tracks.control_id(), control)
        self.assertIsNotNone(f.tracks.reconnecting())
        self.assertIsNone(f.tracks.local)
        self.assertFalse(f.live)

    async def test_screen_without_optin_keeps_manual_restart_semantics(self):
        f = self.fx
        f.tracks.start("screen", "720p30")
        f.tracks.disconnected("b")
        await f.tick(1)
        self.assertIsNone(f.tracks.local)
        self.assertIsNone(f.tracks.resume)
        self.assertFalse(f.starts)

    async def test_device_replacement_after_capture_start_cannot_emit_first_frame(self):
        f = self.fx
        await self.started()
        queues = list(f.tracks.targets.values())
        f.physical["video2"] = ("replacement", 20, 200, 2000)
        with self.assertRaises(air_tracks.TrackUnavailable):
            f.tracks.put(0, KEY_FRAME)
        self.assertTrue(all(not q.frames for q in queues))
        self.assertEqual(f.tracks.stages["encoded"], 0)
        self.assertIsNone(f.tracks.resume)
        await f.flush()
        self.assertFalse(f.live)

    async def test_delayed_capture_job_cannot_open_after_panel_lease_expires(self):
        f = self.fx
        f.capture_start_gate.clear()
        await f.open()
        await f.flush()
        self.assertIsNotNone(f.tracks.local)
        self.assertEqual(len(f.capture_callbacks), 1)
        f.now += 4.01
        f.capture_start_gate.set()
        await f.flush()
        self.assertEqual(f.capture_errors, ["TrackUnavailable"])
        self.assertFalse(f.starts)
        self.assertIsNone(f.tracks.resume)

    async def test_delayed_reconnect_capture_cannot_open_after_hard_deadline(self):
        f = self.fx
        await self.started()
        f.capture_start_gate.clear()
        f.tracks.disconnected("b")
        deadline = f.tracks.resume.deadline
        await f.tick(1)
        self.assertEqual(len(f.capture_callbacks), 2)
        self.assertEqual(len(f.starts), 1)
        f.now = deadline + .01
        f.tracks.last_poll = f.now
        f.capture_start_gate.set()
        await f.flush()
        self.assertEqual(f.capture_errors, ["TrackUnavailable"])
        self.assertEqual(len(f.starts), 1)
        self.assertIsNone(f.tracks.resume)

    async def test_stale_capture_callback_cannot_open_or_revoke_new_consent(self):
        f = self.fx
        old = await self.started()
        old_callback = f.capture_callbacks[0]
        await f.command("airTrackStop", dict(room=f.lobby.room, id=old))
        await f.flush()
        new = await f.open()
        await f.flush()
        with self.assertRaises(air_tracks.TrackUnavailable):
            old_callback("video2")
        self.assertEqual(f.tracks.control_id(), new["id"])
        self.assertTrue(f.live)

    async def test_identity_change_before_next_frame_is_not_delayed_until_watch_tick(self):
        f = self.fx
        await self.started()
        queues = list(f.tracks.targets.values())
        f.lobby.known["b"] = (f.lobby.known["b"][0], b"replaced-pin")
        with self.assertRaises(air_tracks.TrackUnavailable):
            f.tracks.put(0, KEY_FRAME)
        self.assertTrue(all(not q.frames for q in queues))
        self.assertIsNone(f.tracks.resume)

    async def test_reconnect_first_frame_after_deadline_is_rejected_even_after_spawn(self):
        f = self.fx
        await self.started()
        f.tracks.disconnected("b")
        deadline = f.tracks.resume.deadline
        await f.tick(1)
        self.assertEqual(len(f.starts), 2)
        self.assertEqual(f.tracks.resume.deadline, deadline)
        f.now = deadline + .01
        f.tracks.last_poll = f.now
        queues = list(f.tracks.targets.values())
        with self.assertRaises(air_tracks.TrackUnavailable):
            f.tracks.put(0, KEY_FRAME)
        self.assertTrue(all(not q.frames for q in queues))
        self.assertIsNone(f.tracks.resume)

    async def test_old_generation_partial_or_missing_acks_cannot_extend_wait(self):
        f = self.fx
        await self.started()
        old_desc, old_member = f.tracks.local, f.members["b"]
        f.tracks.disconnected("b")
        deadline = f.tracks.resume.deadline
        f.members["b"] = ("replacement-route", old_member[1], asyncio.Queue())
        await f.tick(1)
        current = f.tracks.local
        self.assertFalse(f.tracks.confirm_frame("b", old_member, old_desc))
        self.assertFalse(f.tracks.confirm_frame("b", old_member, current))
        self.assertEqual(f.tracks.resume.awaiting, {"b", "c"})
        self.assertFalse(f.tracks.confirm_frame("b", f.members["b"], current))
        self.assertEqual(f.tracks.resume.deadline, deadline)
        self.assertEqual(f.tracks.resume.awaiting, {"c"})
        f.now = deadline + .01
        f.tracks.last_poll = f.now
        self.assertFalse(f.tracks.confirm_frame("c", f.members["c"], current))
        self.assertIsNone(f.tracks.resume)
        self.assertIsNone(f.tracks.local)

    async def test_no_ack_during_repeated_media_failure_keeps_original_deadline(self):
        f = self.fx
        await self.started()
        f.tracks.disconnected("b")
        deadline = f.tracks.resume.deadline
        await f.tick(1)
        self.assertEqual(len(f.starts), 2)
        f.tracks.interrupted()
        self.assertEqual(f.tracks.resume.deadline, deadline)
        await f.tick(90)
        self.assertIsNone(f.tracks.resume)
        self.assertEqual(len(f.starts), 2)

    async def test_unsolicited_ack_without_outstanding_frame_cannot_confirm_recovery(self):
        # Control the actual send/feedback boundary, not the number of loop turns.
        # The positive control proves that the fake peer can really send a frame
        # and acknowledge it; an unrelated publisher exception must fail this test.
        for unsolicited in (True, False):
            with self.subTest(unsolicited=unsolicited):
                if not unsolicited:
                    await self.fx.close()
                    self.fx = Fixture()
                f = self.fx
                await f.open()
                await asyncio.wait_for(f.capture_started.get(), 2)
                f.tracks.disconnected("b")
                f.now += 1
                await f.poll()
                await asyncio.wait_for(f.capture_started.get(), 2)
                deadline = f.tracks.resume.deadline

                class Ready:
                    def __init__(self):
                        self.event = asyncio.Event()
                        self.publish_allowed = asyncio.Event()
                        self.publisher_waiting = asyncio.Event()
                        self.waits = 0
                    def set(self): self.event.set()
                    def clear(self): self.event.clear()
                    async def wait(self):
                        self.waits += 1
                        if self.waits > 1:
                            self.publisher_waiting.set()
                            await self.publish_allowed.wait()
                        await self.event.wait()

                class Reader:
                    def __init__(self):
                        self.calls = 0
                        self.acks = asyncio.Queue()
                        self.awaiting_ack = asyncio.Event()
                        self.ack_processed = asyncio.Event()
                    async def readexactly(self, count):
                        self.assert_count(count)
                        self.calls += 1
                        if self.calls == 1:
                            return b"A"
                        self.awaiting_ack.set()
                        if self.calls > 2:
                            # feedback has processed the previous byte before
                            # requesting the next one; no synthetic confirm call.
                            self.ack_processed.set()
                        return await self.acks.get()
                    def assert_count(self, count):
                        if count != 1:
                            raise AssertionError("Unexpected signal read")

                class Writer:
                    def __init__(self):
                        self.frame_written = asyncio.Event()
                        self.writes = []
                        self.closed = False
                    def close(self): self.closed = True
                    def write(self, data):
                        self.writes.append(data)
                        self.frame_written.set()
                    async def drain(self): pass

                reader, writer = Reader(), Writer()
                async def signal(*_): return reader, writer
                f.lobby.signal_stream = signal
                queue = air_tracks.Pictures()
                queue.ready = Ready()
                queue.put(0, KEY_FRAME, True)
                peer = next(p for p in f.lobby.roster if p["id"] == "b")
                task = asyncio.create_task(f.tracks.send(peer, f.members["b"], f.tracks.local, queue))
                try:
                    await asyncio.wait_for(queue.ready.publisher_waiting.wait(), 2)
                    await asyncio.wait_for(reader.awaiting_ack.wait(), 2)
                    self.assertFalse(writer.writes)
                    self.assertEqual(f.tracks.resume.awaiting, {"b", "c"})
                    if unsolicited:
                        reader.acks.put_nowait(air_tracks.track_ack(False, 220))
                        await asyncio.wait_for(task, 2)
                        self.assertIsNone(f.tracks.resume)
                        self.assertEqual(f.tracks.stages["acked"], 0)
                        self.assertFalse(writer.writes)
                        self.assertTrue(writer.closed)
                    else:
                        queue.ready.publish_allowed.set()
                        await asyncio.wait_for(writer.frame_written.wait(), 2)
                        self.assertEqual(b"".join(writer.writes), air_tracks.HEADER.pack(0, len(KEY_FRAME)) + KEY_FRAME)
                        reader.acks.put_nowait(air_tracks.track_ack(False, 220))
                        await asyncio.wait_for(reader.ack_processed.wait(), 2)
                        self.assertFalse(task.done())
                        self.assertEqual(f.tracks.stages["acked"], 1)
                        self.assertEqual(f.tracks.resume.awaiting, {"c"})
                        self.assertEqual(f.tracks.resume.deadline, deadline)
                    self.assertEqual(len(f.starts), 2)
                finally:
                    if not task.done(): task.cancel()
                    result = await asyncio.gather(task, return_exceptions=True)
                    if not isinstance(result[0], asyncio.CancelledError):
                        self.assertIsNone(result[0])

    async def test_cancel_pending_for_other_room_cannot_stop_current_camera(self):
        f = self.fx
        control = await self.started()
        with self.assertRaises(ValueError):
            await f.command("airTrackStop", dict(room="unaccepted-room", cancelPending=True))
        self.assertEqual(f.tracks.control_id(), control)
        self.assertTrue(f.live)


if __name__ == "__main__":
    unittest.main()
