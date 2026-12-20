"""
AeroPace Deterministic Engine (Phase 1)
Computes mode-aware inhaled PM2.5 dose, Monte Carlo uncertainty bounds (10th-90th percentile),
and optimal leave-by departure time windows without using any LLM or paid service.
"""
import math
import random
from datetime import datetime, timedelta
from dataclasses import dataclass
from typing import Dict, List, Any

# The studies motivate mode differences. Speeds, ventilation and variability are assumptions.
# - Manojkumar et al., Atmos. Pollut. Res., 2021 (Vellore 312 trips: Pedestrians/cyclists 4-8x higher dose/km)
# - Apte et al., Atmos. Environ., 2011 (New Delhi auto-rickshaws: ~1.5x simultaneous ambient PM2.5)
MODE_PARAMETERS: Dict[str, Dict[str, Any]] = {
    "car": {
        "label": "Car (Windows Up)",
        "ventilation_m3_hr": 0.60,
        "infiltration_factor": 0.80,
        "speed_kmh": 24,
        "sigma_fraction": 0.22,
        "citation": "Baseline enclosed motorised cabin (0.8x ambient infiltration, Ve = 0.60 m³/hr)"
    },
    "auto": {
        "label": "Auto-Rickshaw / Two-Wheeler",
        "ventilation_m3_hr": 0.75,
        "infiltration_factor": 1.50,
        "speed_kmh": 21.8,
        "sigma_fraction": 0.25,
        "citation": "Apte et al. (2011) New Delhi study (~1.5x ambient in-vehicle PM2.5, Ve = 0.75 m³/hr)"
    },
    "cycle": {
        "label": "Cyclist",
        "ventilation_m3_hr": 2.10,
        "infiltration_factor": 1.20,
        "speed_kmh": 16,
        "sigma_fraction": 0.28,
        "citation": "Manojkumar et al. (2021) Vellore study (4-8x inhaled dose/km vs car due to elevated breathing rate Ve = 2.10 m³/hr & trip duration)"
    },
    "walk": {
        "label": "Pedestrian (Walking)",
        "ventilation_m3_hr": 1.20,
        "infiltration_factor": 1.15,
        "speed_kmh": 5.5,
        "sigma_fraction": 0.26,
        "citation": "Manojkumar et al. (2021) Vellore study (4-8x inhaled dose/km vs car due to prolonged street exposure & Ve = 1.20 m³/hr)"
    }
}

DRAWS = 500
HOUR = timedelta(hours=1)


class ForecastGap(ValueError):
    """A trip extends outside the contiguous forecast."""


@dataclass
class Trip:
    departure: datetime
    arrival: datetime
    mean: float
    ambient: float
    samples: list[float]

    def summary(self):
        ordered = sorted(self.samples)
        return {
            "mean_ug": round(self.mean, 2),
            **{f"p{q}_ug": round(ordered[q * DRAWS // 100], 2) for q in (10, 50, 90)},
        }

    def improvement_pct(self, baseline):
        if baseline.mean == 0:
            return None
        return round(100 * (1 - self.mean / baseline.mean), 1)

    def beats_pct(self, baseline):
        wins = sum(a < b for a, b in zip(self.samples, baseline.samples))
        return round(100 * wins / DRAWS, 1)


class ExposureModel:
    """Reuse the same simulated conditions for each option in a single plan."""

    def __init__(self, forecast):
        self.hourly = {datetime.fromisoformat(s["iso_time"]): s["pm25"] for s in forecast}
        self.factors = {}

    def multipliers(self, mode, hour):
        # Half the log variance persists across the trip, half varies by model hour.
        # Shared draws prevent identical options from looking different by chance.
        key = (mode, hour)
        if key not in self.factors:
            variance = math.log1p(MODE_PARAMETERS[mode]["sigma_fraction"] ** 2) / 2
            rng = random.Random("AeroPace/" + (hour.isoformat() if hour else "shared"))
            self.factors[key] = [
                rng.lognormvariate(-variance / 2, math.sqrt(variance)) for _ in range(DRAWS)
            ]
        return self.factors[key]

    def trip(self, departure, minutes, mode, corridor=1.0):
        cfg = MODE_PARAMETERS[mode]
        arrival = departure + timedelta(minutes=minutes)
        cursor = departure
        weighted = []
        samples = [0.0] * DRAWS
        while cursor < arrival:
            hour = cursor.replace(minute=0, second=0, microsecond=0)
            if hour not in self.hourly:
                raise ForecastGap("Forecast ends before arrival. Choose an earlier or shorter trip.")
            end = min(hour + HOUR, arrival)
            exposure = self.hourly[hour] * ((end - cursor) / HOUR)
            weighted.append(exposure)
            for i, factor in enumerate(self.multipliers(mode, hour)):
                samples[i] += exposure * factor
            cursor = end
        scale = cfg["ventilation_m3_hr"] * cfg["infiltration_factor"] * corridor
        integral = math.fsum(weighted)
        draws = [v * scale * f for v, f in zip(samples, self.multipliers(mode, None))]
        return Trip(departure, arrival, integral * scale, integral / (minutes / 60), draws)


def time_label(dt):
    return dt.strftime("%d %b %H:%M:%S IST")


def arrival_label(dt):
    # Do not display an arrival earlier than the calculated time.
    if dt.microsecond:
        dt += timedelta(seconds=1)
    return time_label(dt)


def mode_table(model, route, selected_mode, departure):
    distance = route["distance_km"]
    scenarios = {}
    for mode, cfg in MODE_PARAMETERS.items():
        minutes = (route["duration_min"] if mode == selected_mode
                   else distance * 60 / cfg["speed_kmh"])
        try:
            trip = model.trip(departure, minutes, mode, route.get("corridor_factor", 1))
        except ForecastGap:
            continue
        scenarios[mode] = (minutes, trip)

    car = scenarios["car"][1].mean if "car" in scenarios else None
    rows = []
    for mode, (minutes, trip) in scenarios.items():
        cfg = MODE_PARAMETERS[mode]
        dose = trip.summary()
        rows.append({
            "mode_key": mode, "label": cfg["label"], "duration_min": round(minutes, 1),
            "ventilation_m3_hr": cfg["ventilation_m3_hr"],
            "infiltration_factor": cfg["infiltration_factor"],
            "mean_dose_ug": dose["mean_ug"], "p10_ug": dose["p10_ug"], "p90_ug": dose["p90_ug"],
            "dose_per_km_ug": round(trip.mean / distance, 2),
            "relative_to_car_per_km": f"{trip.mean / car:.1f}x" if car else None,
            "citation": cfg["citation"],
        })
    return rows


def departure_options(model, route, mode, baseline, slot_count, deadline):
    windows = []
    best = None
    for offset in range(slot_count):
        when = baseline.departure + offset * HOUR
        try:
            trip = model.trip(when, route["duration_min"], mode, route.get("corridor_factor", 1))
        except ForecastGap:
            break
        feasible = deadline is None or trip.arrival <= deadline
        dose = trip.summary()
        window = {
            "time_label": time_label(when), "iso_time": when.isoformat(),
            "arrival_at": trip.arrival.isoformat(), "arrival_label": arrival_label(trip.arrival),
            "meets_deadline": feasible, "wait_minutes": offset * 60,
            "ambient_pm25": round(trip.ambient, 1), "mean_dose_ug": dose["mean_ug"],
            "p10_ug": dose["p10_ug"], "p90_ug": dose["p90_ug"],
        }
        windows.append(window)
        if feasible and (best is None or trip.mean < best[0].mean):
            best = trip, window
    return {
        "departure_windows": windows,
        "best_departure_window": best[1] if best else None,
        "time_shift_saving_pct": best[0].improvement_pct(baseline) if best else None,
        "time_shift_win_pct": best[0].beats_pct(baseline) if best and best[1]["wait_minutes"] else None,
        "forecast_limited": len(windows) < slot_count,
    }


def evaluate_routes_and_modes(routes, hourly_forecast, selected_mode="cycle", *,
                              departure=None, arrive_by=None, slot_count=12):
    if selected_mode not in MODE_PARAMETERS:
        raise ValueError("Unsupported travel mode")
    model = ExposureModel(hourly_forecast)
    if not model.hourly:
        raise ForecastGap("No hourly forecast available.")
    departure = departure or min(model.hourly)
    cfg = MODE_PARAMETERS[selected_mode]
    trips = {}
    for r in routes:
        try:
            trips[r["route_id"]] = model.trip(
                departure, r["duration_min"], selected_mode, r.get("corridor_factor", 1)
            )
        except ForecastGap:
            continue
    covered = [r for r in routes if r["route_id"] in trips]
    if not covered:
        raise ForecastGap("Forecast ends before arrival. Choose an earlier or shorter trip.")
    primary = min(covered, key=lambda r: r["duration_min"])
    fastest = trips[primary["route_id"]]
    reference = min(covered, key=lambda r: (trips[r["route_id"]].mean, r["duration_min"]))
    lowest = trips[reference["route_id"]]
    multiple = len(covered) > 1
    evaluated = []
    for r in covered:
        trip = trips[r["route_id"]]
        kind = "fastest" if r is primary else "alternative"
        if not multiple:
            kind = "demo" if r.get("is_simulated_geometry") else "only"
        evaluated.append({
            "route_id": r["route_id"], "name": r["name"], "route_type": kind,
            "is_simulated_geometry": r.get("is_simulated_geometry", False),
            "distance_km": round(r["distance_km"], 2),
            "mode_duration_min": round(r["duration_min"], 1),
            "arrival_at": trip.arrival.isoformat(), "arrival_label": arrival_label(trip.arrival),
            "meets_deadline": arrive_by is None or trip.arrival <= arrive_by,
            "corridor_factor": r.get("corridor_factor", 1),
            "corridor_assumption_note": r.get("corridor_assumption_note", ""),
            "effective_pm25": round(trip.ambient * cfg["infiltration_factor"] * r.get("corridor_factor", 1), 1),
            "dose_ug": trip.summary(), "dose_per_km_ug": round(trip.mean / r["distance_km"], 2),
            "beats_fastest_pct": trip.beats_pct(fastest) if r is not primary else None,
            "geometry": r["geometry"],
        })

    return {
        "selected_mode": selected_mode, "selected_mode_label": cfg["label"],
        "selected_departure": departure.isoformat(), "departure_label": time_label(departure),
        "routes": evaluated, "excluded_routes": len(routes) - len(covered),
        "fastest_route_id": primary["route_id"], "lowest_dose_route_id": reference["route_id"],
        "route_saving_pct": lowest.improvement_pct(fastest) if multiple else None,
        "mode_comparison": mode_table(model, primary, selected_mode, departure),
        **departure_options(model, reference, selected_mode, lowest, slot_count, arrive_by),
        "assumptions_and_disclaimers": [
            "Dose sums hourly PM2.5 times hours travelled, mode factor, corridor factor and ventilation in m³/hour.",
            "CAMS global grid spacing is about 45 km over Lucknow. All routes share the same hourly air. A longer route cannot beat a shorter one under these assumptions.",
            "Travel times stay fixed across departures. Arrival estimates exclude delays.",
            f"Assumed variability for this mode: {cfg['sigma_fraction']:.0%} coefficient of variation for a single hour. Half of log variance is shared across hours.",
            "P10–P90 and win rates use 500 paired simulations. These assumptions have not been calibrated against actual trips.",
            "Educational estimates only. No clinical health benefit is claimed."
        ]
    }


def parse_hinglish_query(query: str, landmarks: Dict[str, Any]) -> Dict[str, Any]:
    """
    Deterministic rule-based NLP intent parser.
    Fulfills the 'Ask in English or Hinglish' requirement without needing a heavy local LLM.
    """
    q = query.lower()
    
    # 1. Extract Mode
    mode = "cycle"  # default
    if any(w in q for w in ["car", "gaadi", "drive", "4 wheeler", "four wheeler"]):
        mode = "car"
    elif any(w in q for w in ["auto", "rickshaw", "scooter", "bike", "2 wheeler", "two wheeler", "motorcycle"]):
        mode = "auto"
    elif any(w in q for w in ["walk", "paidal", "pedestrian", "foot"]):
        mode = "walk"
    elif any(w in q for w in ["cycle", "bicycle", "bicycling"]):
        mode = "cycle"

    # 2. Extract Departure Time Offset
    offset = 0
    if any(w in q for w in ["kal", "tomorrow", "subah", "morning", "sham", "evening", "raat", "night", "baad", "later"]):
        # Simple heuristic: if they mention later/tomorrow/evening, suggest checking +2 hours as a demo
        offset = 2
    if "now" in q or "abhi" in q:
        offset = 0

    # 3. Extract Origin & Destination (Look for sequence 'from X' or 'X se')
    found_lms = []
    for key, info in landmarks.items():
        # Match by key or by first part of the name
        main_name = info["name"].split(",")[0].lower()
        if key in q or main_name in q or main_name.replace(" ", "") in q:
            found_lms.append((q.find(main_name) if main_name in q else q.find(key), key))
    
    # Sort by appearance in the string
    found_lms.sort(key=lambda x: x[0])
    keys_only = [k for idx, k in found_lms]

    orig_key = keys_only[0] if len(keys_only) > 0 else "foet_lu"
    dest_key = keys_only[1] if len(keys_only) > 1 else ("hazratganj" if orig_key != "hazratganj" else "charbagh")

    # Handle explicit "to" or "tak" indicating destination
    if len(keys_only) == 1:
        if " to " in q or " tak " in q:
            # The found landmark is likely the destination
            dest_key = keys_only[0]
            orig_key = "foet_lu" if dest_key != "foet_lu" else "hazratganj"

    mode_label = MODE_PARAMETERS[mode]["label"]
    orig_name = landmarks[orig_key]["name"].split(",")[0]
    dest_name = landmarks[dest_key]["name"].split(",")[0]

    return {
        "parsed_mode": mode,
        "parsed_origin": orig_key,
        "parsed_destination": dest_key,
        "parsed_offset": offset,
        "explanation": f"I understood you want to travel from {orig_name} to {dest_name} by {mode_label}."
    }

def compare_stations(stations):
    """Descriptive comparison only. These observations are not a held-out test."""
    errors = [
        abs(s["model_pm25"] - s["pm25"]) for s in stations
        if s.get("model_pm25") is not None and s.get("observed_at")
    ]
    if not errors:
        return None
    return {"matched_count": len(errors), "mae": round(sum(errors) / len(errors), 2)}
