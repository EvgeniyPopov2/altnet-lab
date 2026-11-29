"""Проверки согласия на возврат камеры. Устройства и сеть не требуются."""
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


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
