import io
from pathlib import Path
import runpy
import socket
import unittest
from unittest.mock import MagicMock, patch

here = Path(__file__).resolve().parents[1] / "browser/tor-browser/linux"
check = runpy.run_path(str(here / "check_transport.py"))


class TransportChecks(unittest.TestCase):
    def test_tor_requires_authenticated_listener_and_session_isolation(self):
        for port, method, valid in [(b'"127.0.0.1:9050"', b"\x05\x02", True),
                                    (b'"127.0.0.1:19050"', b"\x05\x02", False),
                                    (b'"127.0.0.1:9050"', b"\x05\x00", False)]:
            commands = []
            def control(stream, request):
                commands.append(request)
                return b"net/listeners/socks=" + port + b"\nOK"
            local = MagicMock()
            session = local.return_value.__enter__.return_value
            session.makefile.return_value = io.BytesIO(method)
            with self.subTest(port=port, method=method), patch.object(Path, "read_bytes", return_value=b"x"*32), \
                    patch.object(socket,"AF_UNIX",1,create=True), patch.object(socket,"socket"), patch.object(socket,"create_connection",local), \
                    patch("runpy.run_path",return_value={"command":control}):
                if valid:
                    check["tor"]()
                else:
                    with self.assertRaises(ValueError):
                        check["tor"]()
                self.assertEqual(commands, [b"AUTHENTICATE " + b"78"*32, b"GETINFO net/listeners/socks"])
                if b"19050" in port:
                    local.assert_not_called()

    def test_fast_profile_requires_local_pin_and_mesh_interface(self):
        for uri in ("","tls://127.0.0.1:17910","tls://127.0.0.2:17910?key="+"ab"*32):
            with self.subTest(uri=uri),patch.object(Path,"read_text",return_value=uri),patch.object(socket,"create_connection") as connect:
                with self.assertRaises(ValueError):
                    check["yggdrasil"]()
                connect.assert_not_called()
        with patch.object(Path, "read_text", return_value="tls://127.0.0.1:17910?key="+"ab"*32), \
                patch.object(socket, "create_connection"), patch("runpy.run_path") as load:
            load.return_value={"mesh_address":MagicMock(side_effect=ValueError("нет интерфейса"))}
            with self.assertRaisesRegex(ValueError,"нет интерфейса"):
                check["yggdrasil"]()


if __name__ == "__main__":
    unittest.main()
