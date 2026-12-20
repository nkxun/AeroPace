"""Fixed-time provider fixtures. No external network or account needed."""

import os
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

import app
import data_clients as dc


NOW = datetime(2026, 1, 2, 0, 15, tzinfo=dc.IST)


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz)


def forecast():
    return {
        "utc_offset_seconds": 19800,
        "hourly_units": {"pm2_5": "\u03bcg/m\u00b3"},
        "hourly": {
            "time": [dc.hour_key(NOW + timedelta(hours=i)) for i in range(-1, 12)],
            "pm2_5": [21] + list(range(12)),
        },
    }


class AirDataTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(dc, "FORECAST_CACHE", dc.ProviderCache("forecast", 600, 128)))
        self.enterContext(patch("data_clients.datetime", Clock))
        self.enterContext(patch.dict(os.environ, OPENAQ_API_KEY="test-key"))
        self.fetch = self.enterContext(patch("data_clients._sync_get_json"))
        self.location = {
            "id": 1,
            "provider": {"name": "Example network"},
            "name": "Station",
            "isMonitor": True,
            "isMobile": False,
            "coordinates": {"latitude": 26.85, "longitude": 80.94},
            "sensors": [{"id": 8, "parameter": {"name": "pm25", "units": "ug/m3"}}],
        }
        self.row = {
            "locationsId": 1,
            "sensorsId": 8,
            "value": 30,
            "datetime": {"utc": "2026-01-01T18:00:00Z"},
        }

    async def test_forecast_includes_zero_and_correct_ist_offset(self):
        self.fetch.return_value = forecast()
        data = await dc.fetch_air_quality(26, 81, 11)
        self.assertTrue(data["is_live"])
        self.assertEqual(data["hourly_forecast"][0]["pm25"], 0)
        self.assertEqual(data["active_pm25"], 11)
        self.assertEqual(data["valid_at"], "2026-01-02T11:00+05:30")

    async def test_invalid_or_incomplete_forecast_is_demo(self):
        for invalid in (None, -1, float("nan"), float("inf"), "10", False):
            data = forecast()
            data["hourly"]["pm2_5"][3] = invalid
            self.fetch.return_value = data
            self.assertFalse((await dc.fetch_air_quality(26, 81))["is_live"])
        for field, value in (
            ("utc_offset_seconds", 0),
            ("hourly_units", {"pm2_5": "ppm"}),
            ("hourly", {"time": ["2000-01-01T00:00"], "pm2_5": [1]}),
        ):
            self.fetch.return_value = {**forecast(), field: value}
            self.assertFalse((await dc.fetch_air_quality(26, 81))["is_live"])

    async def test_missing_key_skips_network_and_comparison(self):
        os.environ["OPENAQ_API_KEY"] = ""
        data = await app.get_stations("99")
        self.fetch.assert_not_called()
        self.assertFalse(data["is_live"])
        self.assertIn("DEMO", data["source_label"])
        self.assertIsNone(data["comparison"])

    async def test_matches_previous_day_at_station_ignores_route_value(self):
        self.fetch.side_effect = [
            {"results": [self.location]},
            {"results": [dict(self.row, sensorsId=9, value=42), self.row]},
            forecast(),
        ]
        result = await app.get_stations("500")
        self.assertTrue(result["is_live"])
        station = result["stations"][0]
        self.assertEqual(station["age_minutes"], 45)
        self.assertEqual(station["provider"], "Example network")
        self.assertEqual(station["model_pm25"], 21)
        self.assertEqual(result["comparison"], {"matched_count": 1, "mae": 9})
        discovery, latest, model = self.fetch.call_args_list
        self.assertEqual(discovery.kwargs["api_key"], "test-key")
        self.assertIn("/v3/locations/1/latest", latest.args[0])
        self.assertNotIn("api_key", model.kwargs)
        self.assertIn("latitude=26.8500", model.args[0])

    async def test_capture_selects_only_requested_monitors_and_future_hour(self):
        self.fetch.side_effect = [
            {"results": [dict(self.location, id=2), self.location]},
            {"results": [self.row]},
            forecast(),
        ]
        result = await dc.fetch_stations(target=NOW + timedelta(hours=2), station_ids={1})
        self.assertEqual(len(result["stations"]), 1)
        self.assertEqual(result["stations"][0]["forecast_pm25"], 2)
        self.assertEqual(result["stations"][0]["model_pm25"], 21)

    async def test_unmatched_observation_has_no_score(self):
        self.fetch.side_effect = [{"results": [self.location]}, {"results": [self.row]}, TimeoutError()]
        result = await app.get_stations()
        self.assertTrue(result["is_live"])
        self.assertIsNone(result["comparison"])

    async def test_invalid_readings_are_excluded(self):
        for change in (
            {"value": -1},
            {"value": None},
            {"locationsId": 2},
            {"sensorsId": 1},
            {"datetime": {"utc": "2026-01-01T10:00:00Z"}},
            {"datetime": {"utc": "2026-01-02T12:00:00Z"}},
        ):
            self.fetch.side_effect = [{"results": [self.location]}, {"results": [{**self.row, **change}]}]
            result = await app.get_stations()
            self.assertFalse(result["is_live"])
            self.assertIsNone(result["comparison"])

    async def test_wrong_station_units_excluded(self):
        self.location["sensors"][0]["parameter"]["units"] = "ppm"
        self.fetch.return_value = {"results": [self.location]}
        self.assertFalse((await app.get_stations())["is_live"])
        self.fetch.assert_called_once()
