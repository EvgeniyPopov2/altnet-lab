import io
from pathlib import Path
import runpy
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


linux = Path(__file__).resolve().parents[1] / "browser/tor-browser/linux"
api = runpy.run_path(str(linux / "entry_control.py"))
transport = runpy.run_path(str(linux / "invite_transport.py"))


class EntryControlTests(unittest.TestCase):
    def test_only_fixed_actions_reach_systemd(self):
        for request in (b"start\n", b"stop\n", b"", b"restart\n", b"start tor\n", b"stop\0\n", b"x"*100):
            reply = io.BytesIO()
            with self.subTest(request=request), patch("subprocess.run") as run:
                run.return_value.returncode = 0
                api["serve"](io.BytesIO(request), reply)
                if request in (b"start\n", b"stop\n"):
                    self.assertEqual(reply.getvalue(), b"OK\n")
                    self.assertEqual(run.call_args.args[0], ["/usr/bin/systemctl", "--no-ask-password", "--no-block",
                                     request.decode().strip(), "altnet-onion-entry.service"])
                else:
                    run.assert_not_called()
                    self.assertEqual(reply.getvalue(), b"ERR\n")

    def test_failed_submission(self):
        reply = io.BytesIO()
        with patch("subprocess.run", side_effect=OSError()):
            api["serve"](io.BytesIO(b"start\n"), reply)
        self.assertEqual(reply.getvalue(), b"ERR\n")

    def test_service_states_permissions_and_endpoint(self):
        uri = "onion://" + transport["onion_host"](bytes(32)) + ":17907?key=" + "11"*32
        sock = Mock()
        sock.stat.return_value.st_mode = stat.S_IFSOCK
        for active, local, expected in [("active", None, "starting"), ("active", uri, "ready"),
                                      ("inactive", uri, "off"), ("deactivating", uri, "stopping"),
                                      ("failed", uri, "failed")]:
            for permitted in (True, False):
                system = SimpleNamespace(returncode=0, stdout=f"LoadState=loaded\nActiveState={active}\n")
                with self.subTest(active=active, permitted=permitted), patch("subprocess.run", return_value=system), \
                        patch("os.access", return_value=permitted), patch.dict(api["status"].__globals__, SOCKET=sock):
                    result = api["status"](dict(transport, local_entry=lambda:local))
                    self.assertEqual(result, dict(state=expected, canControl=permitted,
                                     generation=transport["entry_generation"](uri) if expected=="ready" else None))
        with patch("subprocess.run", side_effect=OSError()):
            self.assertEqual(api["status"](transport), dict(state="unavailable", canControl=False, generation=None))


if __name__ == "__main__":
    unittest.main()
