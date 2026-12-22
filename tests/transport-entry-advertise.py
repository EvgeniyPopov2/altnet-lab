"""Проверка выбора внешнего адреса без изменения сети или служб."""
import runpy
import unittest
import json
import os
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch


scripts = Path(__file__).resolve().parents[1] / "scripts"
meeting = runpy.run_path(str(scripts / "install-transport-entry.py"))
dedicated = runpy.run_path(str(scripts / "install-public-entry.py"))


class EntryAddressTests(unittest.TestCase):
    @unittest.skipUnless(os.geteuid()==0, "Проверка прав системного файла требует root")
    def test_share_rotate_and_stop_sharing_preserve_other_entries(self):
        with tempfile.TemporaryDirectory() as temp:
            directory=Path(temp)
            target=directory/"invite-peers.json"
            other="tls://1.0.0.1:17907?key="+"ac"*32
            original="tls://1.1.1.1:17907?key="+"ef"*32
            moved=original.replace("1.1.1.1","9.9.9.9")
            target.write_text(json.dumps([other]))
            for entry, enabled, result in ((original,True,[original,other]),(moved,True,[moved,other]),
                                           (moved,True,[moved,other]),(moved,False,[other])):
                meeting["update_invitations"](entry,enabled,directory)
                self.assertEqual(json.loads(target.read_bytes()),result)

    @unittest.skipUnless(os.geteuid()==0, "Проверка прав системного файла требует root")
    def test_contact_opt_in_never_mutates_invitation_permissions(self):
        with tempfile.TemporaryDirectory() as temp:
            directory=Path(temp)
            entry="tls://1.1.1.1:17907?key="+"ef"*32
            meeting["update_invitations"](entry,True,directory)
            contacts=directory/"contact-peers.json"
            self.assertFalse(contacts.exists())
            for share in (True,False):
                meeting["update_invitations"](entry,share,directory,contacts=True)
                self.assertEqual(json.loads(contacts.read_bytes()),[entry] if share else [])
                self.assertEqual(json.loads((directory/"invite-peers.json").read_bytes()),[entry])

    def test_public_unicast(self):
        for address in ("1.1.1.1", "2606:4700:4700::1111"):
            with self.subTest(address=address):
                self.assertEqual(str(meeting["public_address"](address)), address)

    def test_unusable_advertisement_fails_before_system_access(self):
        for address in ("192.168.1.10", "100.64.0.1", "127.0.0.1", "0.0.0.0",
                        "224.0.0.1", "192.0.2.1", "::ffff:1.1.1.1", "ff02::1",
                        "fe80::1%eth0", "a.example"):
            with self.subTest(address=address):
                for name, method in ((meeting, "main"), (dedicated, "install")):
                    with self.assertRaises(ValueError):
                        name[method]("192.168.1.20", address)

    def test_meeting_listener_keeps_its_local_address(self):
        main = meeting["main"]
        for advertised in (None, "1.1.1.1"):
            with self.subTest(advertised=advertised):
                read = Mock(return_value='[{"addr_info":[{"local":"192.168.1.21","scope":"global"}]}]')
                with patch.dict(main.__globals__, run=read):
                    with self.assertRaisesRegex(ValueError, "local IPv4"):
                        main("192.168.1.20", advertised)
                read.assert_called_once_with("ip", "-j", "-4", "address", "show", "up")

    def test_ipv4_listener_rejects_ipv6_advertisement(self):
        with self.assertRaisesRegex(ValueError, "IPv4"):
            meeting["main"]("192.168.1.20", "2606:4700:4700::1111")


if __name__ == "__main__":
    unittest.main()
