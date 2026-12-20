"""Numerical and scheduling invariants, including trips across midnight IST."""
import unittest
from datetime import datetime, timedelta

from data_clients import IST
from engine import ExposureModel, ForecastGap, evaluate_routes_and_modes


START = datetime(2026, 1, 1, 23, tzinfo=IST)


def forecast(*values):
    return [{"iso_time": (START + timedelta(hours=i)).isoformat(), "pm25": v}
            for i, v in enumerate(values)]


def route(minutes, name="A"):
    return {"name": name, "route_id": name, "duration_min": minutes, "distance_km": 2,
            "geometry": [], "corridor_factor": 1}


class DoseTests(unittest.TestCase):
    def test_midnight_integral_matches_manual_calculation(self):
        # 15 minutes at 100 then 45 minutes at 20. Car factor 0.8 and 0.6 m3/h.
        result = evaluate_routes_and_modes([route(60)], forecast(100, 20), "car",
                                           departure=START + timedelta(minutes=45))
        card = result["routes"][0]
        self.assertEqual(card["arrival_at"], "2026-01-02T00:45:00+05:30")
        self.assertEqual(card["dose_ug"]["mean_ug"], 19.2)
        self.assertEqual(card["dose_per_km_ug"], 9.6)
        self.assertEqual(result["departure_windows"][0]["ambient_pm25"], 40)
        self.assertEqual(result["mode_comparison"][0]["mean_dose_ug"], 19.2)

    def test_exact_hour_end_does_not_require_extra_data(self):
        model = ExposureModel(forecast(20))
        self.assertAlmostEqual(model.trip(START, 60, "car").mean, 9.6)
        with self.assertRaises(ForecastGap):
            model.trip(START, 60.1, "car")

    def test_deadline_inclusive_and_excludes_cleaner_late_slot(self):
        result = evaluate_routes_and_modes([route(30)], forecast(80, 40, 10), "car",
                                            arrive_by=START + timedelta(minutes=90))
        self.assertEqual(result["best_departure_window"]["wait_minutes"], 60)
        self.assertFalse(result["departure_windows"][2]["meets_deadline"])
        self.assertEqual(result["time_shift_saving_pct"], 50)
        self.assertGreater(result["time_shift_win_pct"], 50)

    def test_infeasible_deadline_has_no_recommendation(self):
        result = evaluate_routes_and_modes([route(30)], forecast(10, 1), arrive_by=START)
        self.assertIsNone(result["best_departure_window"])
        self.assertIsNone(result["time_shift_saving_pct"])
        self.assertIsNone(result["time_shift_win_pct"])

    def test_zero_baseline_does_not_invent_a_ratio(self):
        result = evaluate_routes_and_modes([route(30)], forecast(0, 0))
        self.assertIsNone(result["mode_comparison"][0]["relative_to_car_per_km"])
        self.assertIsNone(result["time_shift_saving_pct"])
        self.assertEqual(result["best_departure_window"]["wait_minutes"], 0)

    def test_paired_draws_are_repeatable_and_identical_trips_tie(self):
        inputs = ([route(45), route(45, "B")], forecast(50, 30))
        first = evaluate_routes_and_modes(*inputs)
        self.assertEqual(first, evaluate_routes_and_modes(*inputs))
        a, b = first["routes"]
        self.assertEqual(a["dose_ug"], b["dose_ug"])
        self.assertEqual(b["beats_fastest_pct"], 0)
        dose = a["dose_ug"]
        self.assertLess(dose["p10_ug"], dose["p50_ug"])
        self.assertLess(dose["p50_ug"], dose["p90_ug"])

    def test_less_than_display_precision_still_ranks_correctly(self):
        result = evaluate_routes_and_modes([route(1.001), route(1, "B")], forecast(1))
        self.assertEqual(result["lowest_dose_route_id"], "B")
        self.assertEqual(result["routes"][0]["beats_fastest_pct"], 0)

    def test_no_silent_forecast_extension(self):
        result = evaluate_routes_and_modes([route(30), route(200, "B")], forecast(60, 10),
                                            departure=START + timedelta(minutes=40))
        self.assertEqual(result["excluded_routes"], 1)
        self.assertEqual(len(result["departure_windows"]), 1)
        self.assertTrue(result["forecast_limited"])
