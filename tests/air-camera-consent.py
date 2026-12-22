"""Проверки согласия на возврат камеры. Устройства и сеть не требуются."""
import asyncio
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch


Video = runpy.run_path(str(Path(__file__).resolve().parents[1] / "browser/tor-browser/linux/air_video.py"))["Video"]


class CameraConsent(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.peer = {"id":"other","certificate":"original"}
        self.room = SimpleNamespace(members={"other":object()})
        self.lobby = SimpleNamespace(room="first", roster=[self.peer.copy()], known={"other":(self.peer.copy(), b"cert")},
                                    session=SimpleNamespace(room=self.room,phase="connected"), voice=Mock())
        self.video = Video(self.lobby)
        self.clock = 10
        self.identity = Mock(return_value="original camera")
        self.devices = {"video3":"Камера"}
        patcher = patch.dict(Video.start.__globals__, camera_devices=lambda:self.devices,
                             camera_args=lambda device:[device], camera_identity=self.identity,
                             time=SimpleNamespace(monotonic=lambda:self.clock))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.video.open_capture = Mock(side_effect=self.capture)

    def capture(self, args, peers):
        self.video.process = object()
        self.video.capture = Mock()
        self.video.targets = peers

    def interrupt(self, opt=True):
        self.video.start("",opt)
        self.room.members.clear()
        self.video.disconnected("other")
        self.assertIsNone(self.video.process)
        self.assertFalse(self.video.snapshot({})["active"])
        self.assertEqual(self.video.snapshot({})["reconnecting"],opt)

    def returned(self):
        self.room.members["other"] = object()
        self.video.snapshot({})

    async def test_pending_camera_packs_speech_only_for_verified_pair_and_cleans_up(self):
        self.lobby.roster.append(dict(id="self"))
        path=SimpleNamespace(onion=None)
        self.lobby.links=SimpleNamespace(saved=[],transport=SimpleNamespace(current=path))
        meter=SimpleNamespace(camera_senders=set())
        member=self.room.members["other"]=("test",meter,None)
        for onion in (None,object()):
            path.onion=onion
            async def preparing(*args):
                self.assertEqual(len(meter.camera_senders),int(onion is None))
                raise asyncio.CancelledError
            self.video.send_frames=preparing
            with self.assertRaises(asyncio.CancelledError):
                await self.video.send("other",member)
            self.assertFalse(meter.camera_senders)

    async def test_prepared_socket_rejects_replaced_consent_or_contact(self):
        me = dict(id="self")
        self.lobby.roster.append(me)
        self.lobby.cinema=None
        self.lobby.links=SimpleNamespace(saved=[],transport=SimpleNamespace(current=SimpleNamespace(onion=None)))
        self.video.start("",True)
        saved=self.video.resume
        member=self.room.members["other"]
        peer=self.lobby.known["other"]
        for reason in ("changed","onion","revoked","ok"):
            writer=Mock()
            writer.is_closing.return_value=False
            reader=Mock()
            reader.at_eof.return_value=False
            self.video.reserve_out=("other",object(),reader,writer,saved)
            self.video.resume=saved if reason!="revoked" else None
            self.lobby.links.saved=["onion://test"] if reason=="onion" else []
            contact=peer if reason!="changed" else (self.peer,b"another")
            taken=self.video.take_idle("other",member,"first",contact)
            if reason=="ok":
                self.assertEqual(taken,(reader,writer))
                writer.close.assert_not_called()
            else:
                self.assertIsNone(taken)
                writer.close.assert_called_once()

    async def test_incoming_standby_waits_for_same_peer_in_new_voice_session(self):
        self.lobby.roster.append(dict(id="self"))
        self.lobby.cinema=None
        self.lobby.links=SimpleNamespace(saved=[],transport=SimpleNamespace(current=SimpleNamespace(onion=None)))
        self.lobby.permit=Mock(return_value=True)
        for reason in ("revoke","changed","closed","recovered"):
            with self.subTest(reason=reason):
                contact=self.lobby.known["other"]
                old=self.room.members["other"]
                self.video.motion_routes["other"]=contact[1]
                self.video.writers["other"]=Mock()
                writer=Mock(drain=AsyncMock())
                reader=asyncio.StreamReader()
                self.lobby.permit.return_value=True
                task=asyncio.create_task(self.video.accept_idle("other","first",reader,writer,old,contact))
                await asyncio.sleep(0)
                writer.write.assert_called_once_with(b"W")
                self.assertIsNone(await self.video.accept_idle("other","first",reader,Mock(),old,contact))
                if reason=="revoke":
                    self.lobby.permit.return_value=False
                if reason=="changed":
                    self.lobby.known["other"]=(contact[0],b"new")
                if reason=="closed":
                    self.video.close()
                nonce=b"n"*16
                reader.feed_data(nonce)
                await asyncio.sleep(0)
                writer.write.assert_called_once_with(b"W")
                self.video.writers.pop("other",None)
                current=self.room.members["other"]=object()
                result=await asyncio.wait_for(task,1)
                if reason=="recovered":
                    self.assertIs(current,result)
                    writer.write.assert_called_with(nonce)
                else:
                    self.assertIsNone(result)
                    writer.write.assert_called_once_with(b"W")
                self.assertFalse(self.video.reserve_in)
                self.lobby.known["other"]=contact

    async def test_default_requires_new_click(self):
        self.interrupt(False)
        self.returned()
        self.assertEqual(self.video.open_capture.call_count,1)

    async def test_reopens_only_selected_device_once(self):
        self.interrupt()
        self.devices = {"video0":"Новая камера", **self.devices}
        self.returned()
        self.video.snapshot({})
        self.assertEqual(self.video.open_capture.call_count,2)
        self.assertEqual(self.video.open_capture.call_args.args[0],["video3"])
        self.assertFalse(self.video.snapshot({})["reconnecting"])

    async def test_cancel_during_loss(self):
        self.interrupt()
        self.video.stop()
        self.returned()
        self.assertEqual(self.video.open_capture.call_count,1)

    async def test_leave_ends_consent(self):
        self.interrupt()
        self.video.close()
        self.returned()
        self.assertIsNone(self.video.process)

    async def test_expiry(self):
        self.interrupt()
        self.clock+=90
        self.returned()
        self.assertIsNone(self.video.process)

    async def test_other_room(self):
        self.interrupt()
        self.lobby.room="second"
        self.returned()
        self.assertIsNone(self.video.process)

    async def test_changed_roster(self):
        self.interrupt()
        self.lobby.roster.append({"id":"new"})
        self.returned()
        self.assertIsNone(self.video.process)

    async def test_contact_replaced(self):
        self.interrupt()
        self.lobby.known["other"]=({"id":"other","certificate":"replacement"},b"new")
        self.returned()
        self.assertIsNone(self.video.process)

    async def test_device_path_reused(self):
        self.interrupt()
        self.identity.return_value="replacement camera"
        self.returned()
        self.assertIsNone(self.video.process)

    async def test_wait_for_all_original_recipients(self):
        another={"id":"second","certificate":"second"}
        self.lobby.roster.append(another)
        self.lobby.known["second"]=(another,b"second")
        self.room.members["second"]=object()
        self.interrupt()
        self.returned()
        self.assertIsNone(self.video.process)
        self.room.members["second"]=object()
        self.video.snapshot({})
        self.assertEqual(set(self.video.targets),{"other","second"})


if __name__=="__main__":
    unittest.main()
