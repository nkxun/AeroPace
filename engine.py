"""
AeroPace Deterministic Engine (Phase 1)
Computes mode-aware inhaled PM2.5 dose, Monte Carlo uncertainty bounds (10th-90th percentile),
and optimal leave-by departure time windows without using any LLM or paid service.
"""
import math
import random
from typing import Dict, List, Any

# Mode parameters transparently grounded in presentation literature:
# - Manojkumar et al., Atmos. Pollut. Res., 2021 (Vellore 312 trips: Pedestrians/cyclists 4-8x higher dose/km)
# - Apte et al., Atmos. Environ., 2011 (New Delhi auto-rickshaws: ~1.5x simultaneous ambient PM2.5)
MODE_PARAMETERS: Dict[str, Dict[str, Any]] = {
    "car": {
        "label": "Car (Windows Up)",
        "ventilation_m3_hr": 0.60,
        "infiltration_factor": 0.80,
        "speed_factor": 1.0,  # Uses baseline motorised OSRM duration
        "sigma_fraction": 0.22,
        "citation": "Baseline enclosed motorised cabin (0.8x ambient infiltration, Ve = 0.60 m³/hr)"
    },
    "auto": {
        "label": "Auto-Rickshaw / Two-Wheeler",
        "ventilation_m3_hr": 0.75,
        "infiltration_factor": 1.50,
        "speed_factor": 1.10,  # Slightly slower than car in urban traffic
        "sigma_fraction": 0.25,
        "citation": "Apte et al. (2011) New Delhi study (~1.5x ambient in-vehicle PM2.5, Ve = 0.75 m³/hr)"
    },
    "cycle": {
        "label": "Cyclist",
        "ventilation_m3_hr": 2.10,
        "infiltration_factor": 1.20,
        "speed_factor": 1.35,  # ~16 km/h urban cycling vs ~22 km/h congested urban car (yields ~7.1x dose/km vs car)
        "sigma_fraction": 0.28,
        "citation": "Manojkumar et al. (2021) Vellore study (4-8x inhaled dose/km vs car due to elevated breathing rate Ve = 2.10 m³/hr & trip duration)"
    },
    "walk": {
        "label": "Pedestrian (Walking)",
        "ventilation_m3_hr": 1.20,
        "infiltration_factor": 1.15,
        "speed_factor": 2.65,  # ~5.5 km/h brisk walk vs congested urban traffic (yields ~7.6x dose/km vs car)
        "sigma_fraction": 0.26,
        "citation": "Manojkumar et al. (2021) Vellore study (4-8x inhaled dose/km vs car due to prolonged street exposure & Ve = 1.20 m³/hr)"
    }
}

def run_monte_carlo_dose(
    ambient_pm25: float,
    infiltration_factor: float,
    corridor_factor: float,
    ventilation_m3_hr: float,
    duration_hr: float,
    sigma_fraction: float,
    iterations: int = 500,
    seed: int = 42
) -> Dict[str, float]:
    """
    Runs a deterministic-seeded Monte Carlo simulation to estimate 10th, 50th, and 90th
    percentile inhaled PM2.5 dose (in micrograms) to reflect sparse-sensor spatial & micro-environmental uncertainty.
    """
    rng = random.Random(seed + int(ambient_pm25 * 10) + int(duration_hr * 100))
    samples: List[float] = []

    mean_dose = ambient_pm25 * infiltration_factor * corridor_factor * ventilation_m3_hr * duration_hr
    if mean_dose <= 0:
        return {"mean_ug": 0.0, "p10_ug": 0.0, "p50_ug": 0.0, "p90_ug": 0.0}

    # Log-normal parameterization so concentrations/doses are strictly non-negative
    variance = (mean_dose * sigma_fraction) ** 2
    mu_ln = math.log((mean_dose ** 2) / math.sqrt(variance + mean_dose ** 2))
    sigma_ln = math.sqrt(math.log(1.0 + (variance / (mean_dose ** 2))))

    for _ in range(iterations):
        sample = rng.lognormvariate(mu_ln, sigma_ln)
        samples.append(sample)

    samples.sort()
    p10 = samples[int(0.10 * iterations)]
    p50 = samples[int(0.50 * iterations)]
    p90 = samples[int(0.90 * iterations)]

    return {
        "mean_ug": round(mean_dose, 2),
        "p10_ug": round(p10, 2),
        "p50_ug": round(p50, 2),
        "p90_ug": round(p90, 2)
    }


def evaluate_routes_and_modes(
    routes: List[Dict[str, Any]],
    current_pm25: float,
    hourly_forecast: List[Dict[str, Any]],
    selected_mode: str = "cycle"
) -> Dict[str, Any]:
    """
    Evaluates fastest vs lower-exposure route options, computes mode-aware doses across all 4 modes,
    and scans the next 12 hours of forecast data to find the optimal leave-by departure window.
    """
    if selected_mode not in MODE_PARAMETERS:
        raise ValueError("Unsupported travel mode")

    mode_cfg = MODE_PARAMETERS[selected_mode]
    evaluated_routes = []

    for r in routes:
        dist_km = r["distance_km"]
        base_motor_hr = r["duration_min"] / 60.0
        mode_duration_hr = base_motor_hr * mode_cfg["speed_factor"]
        mode_duration_min = round(mode_duration_hr * 60.0, 1)

        corridor_factor = r.get("corridor_factor", 1.0)
        mc = run_monte_carlo_dose(
            ambient_pm25=current_pm25,
            infiltration_factor=mode_cfg["infiltration_factor"],
            corridor_factor=corridor_factor,
            ventilation_m3_hr=mode_cfg["ventilation_m3_hr"],
            duration_hr=mode_duration_hr,
            sigma_fraction=mode_cfg["sigma_fraction"]
        )

        dose_per_km = round(mc["mean_ug"] / dist_km, 2)
        evaluated_routes.append({
            "route_id": r["route_id"],
            "name": r["name"],
            "route_type": r["route_type"],
            "is_simulated_geometry": r.get("is_simulated_geometry", False),
            "distance_km": round(dist_km, 2),
            "base_motor_duration_min": round(r["duration_min"], 1),
            "mode_duration_min": mode_duration_min,
            "corridor_factor": corridor_factor,
            "corridor_assumption_note": r.get("corridor_assumption_note", ""),
            "effective_pm25": round(current_pm25 * mode_cfg["infiltration_factor"] * corridor_factor, 1),
            "dose_ug": mc,
            "dose_per_km_ug": dose_per_km,
            "geometry": r["geometry"]
        })

    # Identify fastest vs lowest mean dose route
    fastest_route = min(evaluated_routes, key=lambda x: x["mode_duration_min"])
    lowest_dose_route = min(evaluated_routes, key=lambda x: x["dose_ug"]["mean_ug"])

    # Mode comparison table for the primary (fastest) route
    # A short route can round to zero on the display. Keep raw inputs for calculations.
    primary = routes[evaluated_routes.index(fastest_route)]
    primary_dist_km = primary["distance_km"]
    primary_base_hr = primary["duration_min"] / 60.0
    primary_corridor = fastest_route["corridor_factor"]

    car_cfg = MODE_PARAMETERS["car"]
    car_dose_ug = (
        current_pm25
        * car_cfg["infiltration_factor"]
        * primary_corridor
        * car_cfg["ventilation_m3_hr"]
        * (primary_base_hr * car_cfg["speed_factor"])
    )
    car_dose_per_km = max(car_dose_ug / primary_dist_km, 0.01)

    mode_comparison = []
    for m_key, m_info in MODE_PARAMETERS.items():
        m_hr = primary_base_hr * m_info["speed_factor"]
        m_mc = run_monte_carlo_dose(
            ambient_pm25=current_pm25,
            infiltration_factor=m_info["infiltration_factor"],
            corridor_factor=primary_corridor,
            ventilation_m3_hr=m_info["ventilation_m3_hr"],
            duration_hr=m_hr,
            sigma_fraction=m_info["sigma_fraction"]
        )
        m_per_km = m_mc["mean_ug"] / primary_dist_km
        rel_to_car = round(m_per_km / car_dose_per_km, 1)
        mode_comparison.append({
            "mode_key": m_key,
            "label": m_info["label"],
            "duration_min": round(m_hr * 60.0, 1),
            "ventilation_m3_hr": m_info["ventilation_m3_hr"],
            "infiltration_factor": m_info["infiltration_factor"],
            "mean_dose_ug": m_mc["mean_ug"],
            "p10_ug": m_mc["p10_ug"],
            "p90_ug": m_mc["p90_ug"],
            "dose_per_km_ug": round(m_per_km, 2),
            "relative_to_car_per_km": f"{rel_to_car}x",
            "citation": m_info["citation"]
        })

    # Departure window scan (next 12 hours on lowest-exposure route)
    reference = routes[evaluated_routes.index(lowest_dose_route)]
    ref_duration_hr = reference["duration_min"] * mode_cfg["speed_factor"] / 60.0
    ref_corridor = lowest_dose_route["corridor_factor"]
    departure_windows = []

    for slot in hourly_forecast[:12]:
        slot_pm25 = float(slot["pm25"])
        slot_mc = run_monte_carlo_dose(
            ambient_pm25=slot_pm25,
            infiltration_factor=mode_cfg["infiltration_factor"],
            corridor_factor=ref_corridor,
            ventilation_m3_hr=mode_cfg["ventilation_m3_hr"],
            duration_hr=ref_duration_hr,
            sigma_fraction=mode_cfg["sigma_fraction"]
        )
        departure_windows.append({
            "time_label": slot["time_label"],
            "iso_time": slot["iso_time"],
            "ambient_pm25": round(slot_pm25, 1),
            "mean_dose_ug": slot_mc["mean_ug"],
            "p10_ug": slot_mc["p10_ug"],
            "p90_ug": slot_mc["p90_ug"]
        })

    best_window = min(departure_windows, key=lambda w: w["mean_dose_ug"]) if departure_windows else None
    now_window = departure_windows[0] if departure_windows else None
    time_shift_saving_pct = 0.0
    if best_window and now_window and now_window["mean_dose_ug"] > 0:
        time_shift_saving_pct = round(
            ((now_window["mean_dose_ug"] - best_window["mean_dose_ug"]) / now_window["mean_dose_ug"]) * 100.0, 1
        )

    route_saving_pct = 0.0
    if fastest_route["dose_ug"]["mean_ug"] > 0:
        route_saving_pct = round(
            ((fastest_route["dose_ug"]["mean_ug"] - lowest_dose_route["dose_ug"]["mean_ug"])
             / fastest_route["dose_ug"]["mean_ug"]) * 100.0, 1
        )

    return {
        "selected_mode": selected_mode,
        "selected_mode_label": mode_cfg["label"],
        "routes": evaluated_routes,
        "fastest_route_id": fastest_route["route_id"],
        "lowest_dose_route_id": lowest_dose_route["route_id"],
        "route_saving_pct": route_saving_pct,
        "mode_comparison": mode_comparison,
        "departure_windows": departure_windows,
        "best_departure_window": best_window,
        "time_shift_saving_pct": time_shift_saving_pct,
        "assumptions_and_disclaimers": [
            "Formula: Inhaled Dose (µg) = Ambient PM2.5 (µg/m³) × Micro-environment Factor × Corridor Factor × Minute Ventilation (m³/hr) × Trip Duration (hr).",
            "Sparse-Sensor Disclaimer: Open-Meteo provides regional gridded CAMS/model forecasts (~10 km resolution), NOT street-by-street live sensors. Corridor differences (1.00x arterial vs 0.86x lower-traffic alternative) are explicit model assumptions.",
            "Uncertainty Bounds: 10th–90th percentile ranges are computed via a 500-iteration log-normal Monte Carlo simulation to prevent false precision.",
            "Health Disclaimer: AeroPace provides educational commute exposure estimates for Lucknow and does not claim medical or clinical health benefits."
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

def calculate_spatial_accuracy(model_pm25: float, stations: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Computes spatial accuracy against held-out CPCB stations (Constraint #9 + Deck Validation Target).
    """
    if not stations:
        return {"error_pct": 0, "status": "No stations available for validation."}
    
    # Calculate Mean Absolute Error (MAE) between the regional Open-Meteo model and point CPCB stations
    errors = [abs(model_pm25 - s["pm25"]) for s in stations]
    mae = sum(errors) / len(errors)
    avg_station_pm25 = sum(s["pm25"] for s in stations) / len(stations)
    
    error_pct = (mae / avg_station_pm25) * 100 if avg_station_pm25 > 0 else 0
    
    return {
        "model_pm25": round(model_pm25, 1),
        "avg_station_pm25": round(avg_station_pm25, 1),
        "mae": round(mae, 1),
        "error_pct": round(error_pct, 1),
        "status": f"Regional model differs from held-out CPCB point sensors by ~{round(error_pct, 1)}% on average."
    }
