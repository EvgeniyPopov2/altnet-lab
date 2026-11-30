"""Managed bridge selection must cover mixed calls, including cold-start recovery."""
import asyncio
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"browser/tor-browser/linux"))
import onion_proxy


class RouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_selected_socket_cannot_dial_tcp_or_saved_system_tor(self):
        host=b"fixture.onion"
        proxy=onion_proxy.OnionProxy(["tls://fixture.onion:17907"])
        with tempfile.TemporaryDirectory() as scratch:
            path=Path(scratch)/"missing"
            with patch.object(onion_proxy,"managed_socket",return_value=path), \
                    patch.object(asyncio,"open_connection",new_callable=AsyncMock) as tcp:
                with self.assertRaises(FileNotFoundError):
                    await proxy.dial(host)
                self.assertIsNone(await proxy.remember(host))
                self.assertIsNone(await proxy.open_lease(host,"saved"))
                with self.assertRaises(ValueError):
                    await proxy.dial(b"other.onion")
                tcp.assert_not_awaited()


if __name__=="__main__":
    unittest.main()

