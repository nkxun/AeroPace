"""Synthetic fixtures only. No observed performance claims."""

import json
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_clients import IST, station_overlay
from tools.evaluate import HOUR, capture, report


def snapshot(index):
    start = datetime(2026, 1, 1, 0, tzinfo=IST) + index * HOUR
    return {
        "captured_at": start.isoformat(),
        "target": (start + 2 * HOUR).isoformat(),
        "requested": [1, 2, 3],
        "stations": [
            {
                "location_id": i,
                "observed_at": start.isoformat(),
                "pm25": level + index,
                "model_pm25": level + index + 1,
                "forecast_pm25": level + index + 2,
            }
            for i, level in [(1, 10), (2, 30)]
        ],
    }


class EvaluationTests(unittest.IsolatedAsyncioTestCase):
    def test_matched_pairs_and_missing_data(self):
        a, b = snapshot(0), snapshot(2)
        a["stations"][1]["forecast_pm25"] += 4
        result = report([b, a])
        self.assertEqual(result["missing_fraction"], 1 / 3)
        self.assertEqual(result["other_station_median"]["mae"], 20)
        self.assertEqual(result["same_hour_model"]["mae"], 1)
        self.assertEqual(result["forecast"], {"n": 2, "mae": 2, "rmse": 8**0.5})
        self.assertEqual(result["persistence"]["rmse"], 2)
        self.assertEqual(result["pending"], 2)
        self.assertIsNone(result["station_interval"]["coverage"])

    def test_stale_duplicates_and_missing_peer(self):
        a, b = snapshot(0), snapshot(1)
        a["stations"] = a["stations"][:1]
        b["stations"] = a["stations"]
        result = report([a, b])
        self.assertEqual(result["unique_station_hours"], 1)
        self.assertEqual(result["other_station_median"]["n"], 0)
        self.assertIsNone(result["forecast"]["mae"])
        with self.assertRaises(ValueError):
            report([a, a])
        b["stations"][0]["observed_at"] = snapshot(2)["captured_at"]
        with self.assertRaises(ValueError):
            report([b])

    def test_interval_uses_only_residuals_known_at_issue(self):
        rows = [snapshot(i) for i in range(24)]
        rows[-1]["stations"][0]["pm25"] += 10
        result = report(rows)
        self.assertEqual(result["station_interval"], {"target": 0.8, "n": 2, "coverage": 0.5})

    async def test_outage_records_missing_without_demo_or_key(self):
        with (
            TemporaryDirectory() as folder,
            patch("tools.evaluate.openaq_key", return_value="private"),
            patch("tools.evaluate.fetch_stations", return_value=station_overlay("unavailable")),
            patch("builtins.print"),
        ):
            await capture({1}, Path(folder))
            raw = next(Path(folder).glob("*.json")).read_text(encoding="utf8")
            self.assertNotIn("private", raw)
            self.assertEqual(report([json.loads(raw)])["missing"], 1)
            with self.assertRaises(ValueError):
                await capture({1}, Path(folder))
