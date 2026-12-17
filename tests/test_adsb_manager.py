import asyncio
import tempfile
import unittest
from pathlib import Path

from src.adsb_manager import Manager


class ManagerLeaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.manager = Manager({
            "api_token": "test-token-that-is-long-enough-123456",
            "http_host": "127.0.0.1",
            "http_port": 0,
            "decoder_command": [],
            "decoder_log": str(root / "adsb.log"),
            "decoder_pid": str(root / "adsb.pid"),
        })
        self.socket_path = root / "control.sock"
        self.server = await asyncio.start_unix_server(
            self.manager.handle_proxy, path=str(self.socket_path)
        )

    async def asyncTearDown(self):
        self.server.close()
        await self.server.wait_closed()
        await self.manager.shutdown()
        self.tmp.cleanup()

    async def test_proxy_lease_blocks_adsb_and_returns_to_idle(self):
        reader, writer = await asyncio.open_unix_connection(str(self.socket_path))
        writer.write(b"SDRPP_CONNECT\n")
        await writer.drain()
        self.assertEqual(await reader.readline(), b"OK\n")
        self.assertEqual(self.manager.status()["mode"], "SDRPP")

        code, payload = await self.manager.start_adsb()
        self.assertEqual(code, 409)
        self.assertIn("SDR++", payload["error"])

        writer.write(b"SDRPP_DISCONNECT\n")
        await writer.drain()
        writer.close()
        await writer.wait_closed()
        for _ in range(20):
            if self.manager.status()["mode"] == "IDLE":
                break
            await asyncio.sleep(0.01)
        self.assertEqual(self.manager.status()["mode"], "IDLE")
        self.assertFalse(self.manager.status()["adsb_running"])

    async def test_unconfigured_decoder_cannot_start(self):
        code, payload = await self.manager.start_adsb()
        self.assertEqual(code, 503)
        self.assertIn("not configured", payload["error"])
        self.assertEqual(self.manager.status()["mode"], "IDLE")

    async def test_eof_releases_proxy_lease(self):
        reader, writer = await asyncio.open_unix_connection(str(self.socket_path))
        writer.write(b"SDRPP_CONNECT\n")
        await writer.drain()
        self.assertEqual(await reader.readline(), b"OK\n")
        writer.close()
        await writer.wait_closed()
        for _ in range(20):
            if self.manager.status()["mode"] == "IDLE":
                break
            await asyncio.sleep(0.01)
        self.assertEqual(self.manager.status()["mode"], "IDLE")


if __name__ == "__main__":
    unittest.main()
