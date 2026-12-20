"""Offline HTTP contract tests shared by both server implementations."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import os
import socket
import threading
import time
import unittest
from http.client import HTTPConnection
from unittest.mock import patch

import app
from data_clients import IST


class QuietHandler(app.AeroPaceStdLibHandler):
    def log_message(self, *args):
        pass


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        http = app.ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
        cls.addClassCleanup(http.server_close)
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        cls.addClassCleanup(thread.join, 3)
        cls.addClassCleanup(http.shutdown)
        cls.ports = [http.server_port]

        if app.app is not None:
            import uvicorn

            sock = socket.socket()
            cls.addClassCleanup(sock.close)
            sock.bind(("127.0.0.1", 0))
            server = uvicorn.Server(uvicorn.Config(app.app, log_level="error"))
            worker = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
            worker.start()
            cls.addClassCleanup(worker.join, 3)
            cls.addClassCleanup(setattr, server, "should_exit", True)
            for _ in range(200):
                if server.started:
                    break
                time.sleep(0.025)
            if not server.started:
                raise RuntimeError("FastAPI startup failed")
            cls.ports.append(sock.getsockname()[1])

    def setUp(self):
        self.enterContext(patch.dict(os.environ, AEROPACE_OLLAMA="0", OPENAQ_API_KEY=""))
        clock = self.enterContext(patch("data_clients.datetime"))
        clock.now.return_value = datetime(2026, 1, 1, 12, 30, tzinfo=IST)
        self.provider = self.enterContext(patch("data_clients._sync_get_json", side_effect=TimeoutError))

    def request(self, path, expected=200):
        bodies = []
        for port in self.ports:
            conn = HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn.request("GET", path)
                result = conn.getresponse()
                body = result.read()
                self.assertEqual(result.status, expected, (port, path, body[:200]))
                if expected != 404:
                    bodies.append(json.loads(body) if path.startswith("/api/") else body)
            finally:
                conn.close()
        if bodies:
            self.assertEqual(bodies[0], bodies[-1])
            return bodies[0]

    def test_servers_handle_overlapping_plans(self):
        barrier = threading.Barrier(2, timeout=3)
        fetch = app.fetch_air_quality

        async def wait_for_peer(*args, **kwargs):
            await asyncio.to_thread(barrier.wait)
            return await fetch(*args, **kwargs)

        with patch.object(app, "fetch_air_quality", wait_for_peer), ThreadPoolExecutor(2) as pool:
            results = list(pool.map(self.request, ["/api/plan?demo=1"] * 2))
        self.assertEqual(results[0], results[1])
        self.provider.assert_not_called()

    def test_invalid_plan_rejected_before_provider_calls(self):
        for key, values in {
            "orig_lat": ["", "nan", "-91", "abc"],
            "orig_lon": ["-181", "1e999"],
            "dest_lon": ["181", "inf"],
            "dest_lat": ["90.1", "-inf"],
            "departure_offset_hr": ["-1", "12", "1.5", "", "abc"],
            "mode": ["", "bus", "mode=car"],
        }.items():
            for value in values:
                with self.subTest(key=key, value=value):
                    error = self.request(f"/api/plan?{key}={value}", 422)
                    self.assertEqual(error["field"], key)
                    self.assertTrue(error["detail"])
        self.provider.assert_not_called()

    def test_nearby_points(self):
        for lat in ("26.9248", "26.92481"):
            error = self.request(f"/api/plan?dest_lat={lat}&dest_lon=80.9366", 422)
            self.assertEqual(error["field"], "destination")
        self.provider.assert_not_called()
        plan = self.request("/api/plan?dest_lat=26.9250&dest_lon=80.9366")
        self.assertAlmostEqual(plan["evaluation"]["routes"][0]["distance_km"], 0.03)

    def test_zero_length_provider_route(self):
        with patch("app.fetch_routes", return_value={"routes": [{"distance_km": 0, "duration_min": 0}]}):
            self.request("/api/plan", 422)

    def test_valid_plans(self):
        self.assertEqual(self.request("/api/plan")["evaluation"]["selected_mode"], "cycle")
        for mode in ("car", "auto", "cycle", "walk"):
            data = self.request(f"/api/plan?mode=x&mode={mode}&departure_offset_hr=11")
            self.assertEqual(data["evaluation"]["selected_mode"], mode)
            self.assertEqual(data["departure_offset_hr"], 11)
        # Valid coordinates, but the trip exceeds the available hourly forecast.
        error = self.request("/api/plan?orig_lat=-90&dest_lat=90&orig_lon=-180&dest_lon=180", 422)
        self.assertEqual(error["field"], "departure_offset_hr")

    def test_selected_time_and_deadline(self):
        self.request("/api/plan?arrive_by=bad", 422)
        self.provider.assert_not_called()
        data = self.request("/api/plan?departure_offset_hr=2&arrive_by=2026-01-01T14:31")
        ev = data["evaluation"]
        self.assertEqual(ev["selected_departure"], "2026-01-01T14:30:00+05:30")
        self.assertEqual(len(ev["departure_windows"]), 10)
        self.assertEqual(ev["departure_windows"][0]["iso_time"], ev["selected_departure"])
        self.assertIsNone(ev["best_departure_window"])

    def test_chat_execution_and_explicit_departure(self):
        with patch("app.datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 1, 1, 12, 30, tzinfo=IST)
            plan = self.request("/api/plan?depart_at=2026-01-01T14:15")
            self.assertEqual(plan["evaluation"]["selected_departure"], "2026-01-01T14:15:00+05:30")
            self.request("/api/plan?depart_at=2026-01-01T14:15&departure_offset_hr=2", 422)
            self.request("/api/plan?depart_at=2026-01-02T14:15", 422)
        trip = self.request("/api/chat?query=to+FOET+from+Hazratganj+by+car&execute=1")
        self.assertEqual(trip["plan"]["origin"]["lat"], 26.8467)
        self.assertEqual(trip["plan"]["evaluation"]["selected_mode"], "car")
        unclear = self.request("/api/chat?query=Lucknow+FOET+to+Charbagh+later&execute=1")
        self.assertTrue(unclear["needs_clarification"])
        self.assertNotIn("plan", unclear)

    def test_other_endpoints(self):
        self.assertEqual(self.request("/api/health"), {"status": "ok", "version": app.VERSION})
        self.provider.assert_not_called()
        for query in ("", "?query=", "?query=%20"):
            self.request("/api/chat" + query, 422)
        for value in ("-1", "", "nan", "inf", "bad"):
            self.request("/api/stations?model_pm25=" + value, 422)
        self.provider.assert_not_called()
        self.request("/api/stations?model_pm25=1e308", 422)
        self.assertIn("foet_lu", self.request("/api/landmarks")["landmarks"])
        self.assertEqual(self.request("/api/chat?query=walk")["parsed_mode"], "walk")
        self.assertFalse(self.request("/api/stations?model_pm25=25")["is_live"])

    def test_demo_bypasses_external_data(self):
        plan = self.request("/api/plan?demo=1")
        self.assertFalse(plan["air_quality"]["is_live"])
        self.assertFalse(plan["routing_meta"]["is_live_routing"])
        self.assertFalse(self.request("/api/stations?demo=1")["is_live"])
        chat = self.request("/api/chat?execute=1&query=walk+from+FOET+to+Charbagh&demo=1")
        self.assertFalse(chat["plan"]["air_quality"]["is_live"])
        self.request("/api/plan?demo=bad", 422)
        self.provider.assert_not_called()

    def test_static_files(self):
        for name in ("leaflet.js", "leaflet.css", "leaflet-LICENSE.txt"):
            self.assertTrue(self.request("/static/" + name))
        for path in ("/", "/index.html", "/static/index.html", "/static/app.js", "/static/style.css"):
            self.assertTrue(self.request(path))
        for name in ("other.txt", "nested/app.js", "missing.css"):
            self.request("/static/" + name, 404)
