import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer

from sleepi.dashboard import _listener, dashboard_app


class DashboardTests(unittest.IsolatedAsyncioTestCase):
    def test_private_listener(self):
        for value in (
            "0.0.0.0:8765",
            "[::]:80",
            "8.8.8.8:80",
            "example.org:80",
            "127.0.0.1:65536",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                _listener(value)
        self.assertEqual(_listener("[::1]:80"), ("::1", 80, "[::1]"))
        self.assertEqual(_listener("192.168.1.2:8080")[2], "192.168.1.2:8080")

    def test_explicit_shared_address_listener(self):
        for ip in ("100.64.0.0", "100.100.1.2", "100.127.255.255"):
            self.assertEqual(_listener(ip + ":8765"), (ip, 8765, ip + ":8765"))
        for ip in ("100.63.255.255", "100.128.0.0"):
            with self.assertRaises(ValueError):
                _listener(ip + ":8765")

    async def test_boundary_and_admission(self):
        service = SimpleNamespace(id="example")
        host = "127.0.0.1:8765"
        good = {"Host": host, "Origin": "http://" + host}
        data = {"id": service.id, "seconds": 23}
        async with TestClient(TestServer(dashboard_app((service,), host))) as client:
            with patch(
                "sleepi.dashboard.operator.operator_wake", new_callable=AsyncMock
            ) as wake:
                for headers in (
                    {"Host": host},
                    {**good, "Host": "example.org"},
                    {**good, "Origin": "null"},
                    {**good, "Sec-Fetch-Site": "cross-site"},
                ):
                    reply = await client.post("/api/wake", json=data, headers=headers)
                    self.assertEqual(reply.status, 403)
                for value in (-1, True, 1.5, "5", None):
                    reply = await client.post(
                        "/api/wake", json={**data, "seconds": value}, headers=good
                    )
                    self.assertEqual(reply.status, 400)
                wake.assert_not_awaited()
                for error, status in (
                    (None, 202),
                    (ValueError("rejected"), 409),
                    (OSError(), 503),
                ):
                    wake.side_effect = error
                    reply = await client.post("/api/wake", json=data, headers=good)
                    self.assertEqual(reply.status, status)
                    self.assertEqual(reply.headers["Cache-Control"], "no-store")
                    wake.assert_awaited_with(service, 23)
