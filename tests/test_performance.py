"""Offline checks for concurrent planning, reuse and transport limits."""

import asyncio
import json
import threading
import unittest
from io import BytesIO
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

import app
import data_clients as dc
from provider_runtime import ProviderCache, get_json
from tests.test_air_data import Clock, forecast
from tests.test_routing import TRIP, route


class RuntimeTests(unittest.TestCase):
    def test_router_spacing_and_queue_timeout(self):
        with (
            patch("provider_runtime.time") as clock,
            patch("provider_runtime._next_route_request", 0),
            patch("provider_runtime.urllib.request.urlopen") as send,
        ):
            clock.monotonic.return_value = 100.0
            clock.sleep.side_effect = lambda seconds: setattr(
                clock.monotonic, "return_value", clock.monotonic.return_value + seconds
            )
            send.return_value.__enter__.return_value.read.return_value = b"{}"
            get_json(dc.ROUTER)
            with self.assertRaises(TimeoutError):
                get_json(dc.ROUTER, timeout=0.5)
            self.assertEqual(send.call_count, 1)
            get_json(dc.ROUTER, timeout=2)
            self.assertEqual(send.call_count, 2)
            self.assertAlmostEqual(clock.monotonic(), 101.05)
            self.assertAlmostEqual(send.call_args.kwargs["timeout"], 0.95)

    def test_expiration_eviction_and_failure_recovery(self):
        now = 0
        cache = ProviderCache("forecast", 10, 2, clock=lambda: now)
        load = MagicMock(side_effect=[1, 2, 3, 4, TimeoutError("private url"), 5])
        with self.assertLogs("aeropace.providers", level="INFO") as logs:
            for key, value in zip("abacb", [1, 2, 1, 3, 4]):
                self.assertEqual(cache.get(key, load), value)
            now = 10
            with self.assertRaises(TimeoutError):
                cache.get("private key", load)
            self.assertEqual(cache.get("b", load), 5)
            self.assertEqual(cache.get("private key", lambda: 6), 6)
        self.assertNotIn("private", str(logs.output))
        self.assertEqual(json.loads(logs.records[2].getMessage())["outcome"], "hit")

    def test_retry_only_transient_public_requests_once(self):
        url = "https://example.org/"
        response = MagicMock()
        response.__enter__.return_value.read.return_value = b"{}"
        with patch("provider_runtime.urllib.request.urlopen") as send, patch("provider_runtime.time.sleep"):
            send.side_effect = [HTTPError(url, 502, "", {}, BytesIO()), response]
            self.assertEqual(get_json(url), {})
            self.assertEqual(send.call_count, 2)
            for status, headers, key, count in [
                (504, {}, None, 2),
                (429, {}, None, 1),
                (400, {}, None, 1),
                (503, {"Retry-After": "10"}, None, 1),
                (503, {}, "test", 1),
            ]:
                send.reset_mock()
                send.side_effect = HTTPError(url, status, "", headers, BytesIO())
                with self.assertRaises(HTTPError):
                    get_json(url, api_key=key)
                self.assertEqual(send.call_count, count)


class PlanningTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(dc, "datetime", Clock))
        self.enterContext(patch.object(dc, "FORECAST_CACHE", ProviderCache("forecast", 600, 128)))
        self.enterContext(patch.object(dc, "ROUTE_CACHE", ProviderCache("router", 1800, 64)))
        self.send = self.enterContext(patch.object(dc, "_sync_get_json"))

    async def test_concurrent_plans_share_providers_and_reselect_departure(self):
        barrier = threading.Barrier(2, timeout=3)

        def provider(url, *args):
            barrier.wait()
            if url.startswith(dc.ROUTER):
                return {"code": "Ok", "routes": [route()]}
            return forecast()

        self.send.side_effect = provider
        plans = await asyncio.gather(
            *(app.compute_plan_payload(departure_offset_hr=str(i)) for i in range(4))
        )
        self.assertEqual(self.send.call_count, 2)
        self.assertEqual([p["air_quality"]["active_pm25"] for p in plans], list(range(4)))
        self.assertTrue(all(p["routing_meta"]["is_live_routing"] for p in plans))

    async def test_route_copy_and_profile_isolation(self):
        self.send.return_value = {"code": "Ok", "routes": [route()]}
        auto = await dc.fetch_routes(*TRIP, "auto")
        self.assertEqual(auto["routes"][0]["duration_min"], 11)
        auto["routes"][0]["geometry"][0][0] = 0
        car = await dc.fetch_routes(*TRIP, "car")
        self.assertEqual(car["routes"][0]["duration_min"], 10)
        self.assertEqual(car["routes"][0]["geometry"][0][0], TRIP[0])
        self.assertEqual(self.send.call_count, 1)
        await dc.fetch_routes(*TRIP, "walk")
        self.assertEqual(self.send.call_count, 2)

    async def test_outage_does_not_cache_demo(self):
        self.send.side_effect = [TimeoutError(), forecast()]
        self.assertFalse((await dc.fetch_air_quality(*TRIP[:2]))["is_live"])
        self.assertTrue((await dc.fetch_air_quality(*TRIP[:2]))["is_live"])
        self.assertFalse((await dc.fetch_air_quality(*TRIP[:2], demo=True))["is_live"])
        self.assertEqual(self.send.call_count, 2)
