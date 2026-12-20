"""Route selection, provenance and mode-specific timing without live requests."""

import unittest
from unittest.mock import patch

from provider_runtime import ProviderCache
from app import InvalidInput, compute_plan_payload
from data_clients import fetch_routes
from engine import evaluate_routes_and_modes

START = [80.9366, 26.9248]
END = [80.9462, 26.8467]
TRIP = (START[1], START[0], END[1], END[0])


def route(midpoint=None, duration=600):
    points = [START, END] if midpoint is None else [START, midpoint, END]
    return {"geometry": {"coordinates": points}, "distance": 10000, "duration": duration}


class RoutingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch("data_clients.ROUTE_CACHE", ProviderCache("router", 1800, 64)))
        self.fetch = self.enterContext(patch("data_clients._sync_get_json"))

    async def request(self, *routes, mode="cycle"):
        self.fetch.return_value = {"code": "Ok", "routes": list(routes)}
        return await fetch_routes(*TRIP, mode)

    async def test_mode_specific_time_used_once(self):
        for mode, network, minutes in (
            ("walk", "foot", 10),
            ("cycle", "bike", 10),
            ("car", "car", 10),
            ("auto", "car", 11),
        ):
            with self.subTest(mode=mode):
                data = await self.request(route(), mode=mode)
                self.assertIn("routed-" + network + "/", self.fetch.call_args.args[0])
                ev = evaluate_routes_and_modes(
                    data["routes"], [{"pm25": 40, "time_label": "now", "iso_time": "2026-01-01T12:00"}], mode
                )
                selected = next(m for m in ev["mode_comparison"] if m["mode_key"] == mode)
                self.assertEqual(selected["duration_min"], minutes)
                self.assertEqual(ev["routes"][0]["mode_duration_min"], minutes)
                self.assertEqual(ev["departure_windows"][0]["mean_dose_ug"], selected["mean_dose_ug"])
                self.assertIsNone(ev["route_saving_pct"])

    async def test_single_path_requires_no_detour_call(self):
        data = await self.request(route())
        self.fetch.assert_called_once()
        self.assertTrue(data["is_live_routing"])
        self.assertEqual(len(data["routes"]), 1)

    async def test_malformed_and_similar_options_do_not_replace_primary(self):
        data = await self.request(
            route(),
            {},
            route(duration=0),
            route(),
            route([80.9414, 26.88575]),
            route([80.9415, 26.88575]),
            route([float("nan"), 26.9]),
        )
        self.assertEqual(len(data["routes"]), 1)
        self.assertFalse(data["routes"][0]["is_simulated_geometry"])

    async def test_distinct_faster_alternative_wins_without_discount(self):
        data = await self.request(route(), route([80.95, 26.89], duration=540))
        self.assertEqual([r["corridor_factor"] for r in data["routes"]], [1, 1])
        ev = evaluate_routes_and_modes(data["routes"], [{"pm25": 100, "iso_time": "2026-01-01T12:00+05:30"}])
        self.assertEqual(ev["fastest_route_id"], "route_b")
        self.assertEqual(ev["lowest_dose_route_id"], "route_b")
        self.assertEqual(ev["routes"][1]["route_type"], "fastest")
        self.assertEqual(ev["route_saving_pct"], 0)

    async def test_outage_yields_one_demo_without_street_geometry(self):
        self.fetch.side_effect = TimeoutError()
        data = await fetch_routes(*TRIP, "walk")
        self.assertFalse(data["is_live_routing"])
        self.assertEqual(len(data["routes"]), 1)
        self.assertEqual(data["routes"][0]["geometry"], [])
        self.assertTrue(data["routes"][0]["is_simulated_geometry"])

    async def test_no_route_is_not_an_outage(self):
        self.fetch.return_value = {"code": "NoRoute"}
        with self.assertRaises(InvalidInput):
            await compute_plan_payload()
        bad = route()
        bad["geometry"]["coordinates"][0] = [80, 26]
        self.assertFalse((await self.request(bad))["routes"])
