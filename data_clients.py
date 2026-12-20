"""
Keyless Data Clients for AeroPace (Phase 1):
1. Open-Meteo Air Quality API (Keyless, free non-commercial use, CAMS global/regional forecast)
2. OSRM Public Routing API (Keyless OpenStreetMap street routing)
3. Automatic clearly-labeled fallback if offline or rate-limited.
Uses Python standard library `urllib.request` + `asyncio.to_thread` so zero external HTTP libraries are required.
"""
import asyncio
import json
import math
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Any, List

FALLBACK_PATH = Path(__file__).parent / "fallback_lucknow.json"
USER_AGENT = "AeroPace-Hackathon-Prototype/1.0 (FOET University of Lucknow; Educational Non-Commercial)"


def load_fallback_data() -> Dict[str, Any]:
    with open(FALLBACK_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    a = min(1.0, max(0.0, a))  # Roundoff near antipodal points
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _sync_get_json(url: str, timeout: float = 4.0) -> Dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


async def fetch_air_quality(lat: float, lon: float, departure_hour_offset: int = 0) -> Dict[str, Any]:
    """
    Queries keyless Open-Meteo Air Quality API for live & 24h hourly PM2.5 forecast.
    Falls back to clearly labeled Lucknow diurnal curve if offline.
    """
    url = (
        f"https://air-quality-api.open-meteo.com/v1/air-quality"
        f"?latitude={lat:.4f}&longitude={lon:.4f}"
        f"&current=pm2_5,pm10,us_aqi"
        f"&hourly=pm2_5"
        f"&timezone=Asia%2FKolkata&forecast_days=2"
    )
    try:
        data = await asyncio.to_thread(_sync_get_json, url, 4.0)

        hourly_times = data.get("hourly", {}).get("time", [])
        hourly_pm25 = data.get("hourly", {}).get("pm2_5", [])
        current_block = data.get("current", {})

        now_str = datetime.now().strftime("%Y-%m-%dT%H:00")
        start_idx = 0
        for i, t_str in enumerate(hourly_times):
            if t_str >= now_str:
                start_idx = i
                break

        selected_idx = min(start_idx + max(departure_hour_offset, 0), max(len(hourly_pm25) - 1, 0))
        active_pm25 = hourly_pm25[selected_idx] if hourly_pm25 else current_block.get("pm2_5", 95.0)
        if active_pm25 is None:
            active_pm25 = current_block.get("pm2_5") or 95.0

        forecast_list: List[Dict[str, Any]] = []
        for idx in range(start_idx, min(start_idx + 12, len(hourly_times))):
            val = hourly_pm25[idx]
            if val is None:
                val = active_pm25
            t_raw = hourly_times[idx]
            time_short = t_raw.split("T")[-1] if "T" in t_raw else t_raw
            forecast_list.append({
                "iso_time": t_raw,
                "time_label": f"{time_short} IST",
                "pm25": float(val)
            })

        if not forecast_list:
            raise ValueError("Empty forecast array from Open-Meteo")

        return {
            "is_live": True,
            "source_label": "LIVE: Open-Meteo Air Quality API (Keyless CAMS Regional Model)",
            "attribution": "Air quality data by Open-Meteo.com (CC BY 4.0)",
            "active_pm25": round(float(active_pm25), 1),
            "current_pm10": current_block.get("pm10"),
            "current_us_aqi": current_block.get("us_aqi"),
            "hourly_forecast": forecast_list
        }
    except Exception as exc:
        fb = load_fallback_data()
        profile = fb["hourly_pm25_profile"]
        now = datetime.now()
        forecast_list = []
        for h in range(12):
            dt = now + timedelta(hours=h)
            hr_val = profile[dt.hour % 24]
            forecast_list.append({
                "iso_time": dt.strftime("%Y-%m-%dT%H:00"),
                "time_label": dt.strftime("%H:00 IST"),
                "pm25": float(hr_val)
            })
        offset_idx = min(max(departure_hour_offset, 0), len(forecast_list) - 1)
        return {
            "is_live": False,
            "source_label": f"OFFLINE FALLBACK: Cached Lucknow Diurnal PM2.5 Profile ({type(exc).__name__})",
            "attribution": "Fallback baseline calibrated to Lucknow CPCB/Indo-Gangetic diurnal pattern",
            "active_pm25": forecast_list[offset_idx]["pm25"],
            "current_pm10": None,
            "current_us_aqi": None,
            "hourly_forecast": forecast_list
        }


def _build_curved_alternative_geometry(
    lat1: float, lon1: float, lat2: float, lon2: float, offset_scale: float = 0.14
) -> List[List[float]]:
    """
    Generates a clearly labeled geometric bypass curve if OSRM returns only 1 route
    or when operating offline, so the user can always visually compare two route corridors.
    """
    mid_lat = (lat1 + lat2) / 2.0
    mid_lon = (lon1 + lon2) / 2.0
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    perp_lat = -dlon * offset_scale
    perp_lon = dlat * offset_scale

    q1_lat = (lat1 + mid_lat) / 2.0 + perp_lat * 0.65
    q1_lon = (lon1 + mid_lon) / 2.0 + perp_lon * 0.65
    ctrl_lat = mid_lat + perp_lat
    ctrl_lon = mid_lon + perp_lon
    q3_lat = (mid_lat + lat2) / 2.0 + perp_lat * 0.65
    q3_lon = (mid_lon + lon2) / 2.0 + perp_lon * 0.65

    return [
        [lat1, lon1],
        [round(q1_lat, 5), round(q1_lon, 5)],
        [round(ctrl_lat, 5), round(ctrl_lon, 5)],
        [round(q3_lat, 5), round(q3_lon, 5)],
        [lat2, lon2]
    ]



async def fetch_routes(lat1: float, lon1: float, lat2: float, lon2: float) -> Dict[str, Any]:
    """
    Queries keyless public OSRM API for street route geometry & alternatives.
    If OSRM only returns 1 route, we forcefully generate a detour waypoint and query OSRM again
    to ensure the alternative route strictly follows real physical streets (not flying over buildings).
    """
    osrm_url = (
        f"https://router.project-osrm.org/route/v1/driving/"
        f"{lon1:.5f},{lat1:.5f};{lon2:.5f},{lat2:.5f}"
        f"?alternatives=true&overview=full&geometries=geojson"
    )
    try:
        data = await asyncio.to_thread(_sync_get_json, osrm_url, 4.5)

        raw_routes = data.get("routes", [])
        if not raw_routes:
            raise ValueError("No routes found in OSRM response")

        routes_out: List[Dict[str, Any]] = []
        
        # Route 1: Primary Fastest Arterial Route
        r0 = raw_routes[0]
        coords0 = [[pt[1], pt[0]] for pt in r0["geometry"]["coordinates"]]
        dist0_km = r0["distance"] / 1000.0
        dur0_min = r0["duration"] / 60.0

        routes_out.append({
            "route_id": "route_fastest",
            "name": "Route A: Fastest Arterial Corridor (OSRM Live)",
            "route_type": "fastest",
            "is_simulated_geometry": False,
            "distance_km": dist0_km,
            "duration_min": dur0_min,
            "corridor_factor": 1.00,
            "corridor_assumption_note": "Primary arterial road baseline (1.00x ambient traffic corridor multiplier).",
            "geometry": coords0
        })

        if len(raw_routes) > 1:
            # Native alternative found by OSRM
            r1 = raw_routes[1]
            coords1 = [[pt[1], pt[0]] for pt in r1["geometry"]["coordinates"]]
            dist1_km = r1["distance"] / 1000.0
            dur1_min = r1["duration"] / 60.0
            routes_out.append({
                "route_id": "route_lower_exposure",
                "name": "Route B: Secondary / Less-Congested Alternative (OSRM Live)",
                "route_type": "alternative",
                "is_simulated_geometry": False,
                "distance_km": dist1_km,
                "duration_min": dur1_min,
                "corridor_factor": 0.85,
                "corridor_assumption_note": "Model Assumption: Secondary/alternate street corridor estimated at 0.85x arterial PM2.5 concentration.",
                "geometry": coords1
            })
        else:
            # Force a real street detour via a midpoint offset
            mid_lat = (lat1 + lat2) / 2.0
            mid_lon = (lon1 + lon2) / 2.0
            dlat = lat2 - lat1
            dlon = lon2 - lon1
            
            # Offset the midpoint perpendicularly by ~18% of the distance
            offset_scale = 0.18
            detour_lat = mid_lat - (dlon * offset_scale)
            detour_lon = mid_lon + (dlat * offset_scale)
            
            detour_url = (
                f"https://router.project-osrm.org/route/v1/driving/"
                f"{lon1:.5f},{lat1:.5f};{detour_lon:.5f},{detour_lat:.5f};{lon2:.5f},{lat2:.5f}"
                f"?overview=full&geometries=geojson"
            )
            
            detour_data = await asyncio.to_thread(_sync_get_json, detour_url, 4.5)
            detour_routes = detour_data.get("routes", [])
            
            if detour_routes:
                r_detour = detour_routes[0]
                coords_detour = [[pt[1], pt[0]] for pt in r_detour["geometry"]["coordinates"]]
                dist_detour_km = r_detour["distance"] / 1000.0
                dur_detour_min = r_detour["duration"] / 60.0
                
                routes_out.append({
                    "route_id": "route_lower_exposure",
                    "name": "Route B: Sub-Arterial Detour (Forced OSRM Street Route)",
                    "route_type": "alternative",
                    "is_simulated_geometry": False,  # It is a REAL street geometry now!
                    "distance_km": dist_detour_km,
                    "duration_min": dur_detour_min,
                    "corridor_factor": 0.84,
                    "corridor_assumption_note": "FORCED STREET DETOUR: Route follows real roads through an offset waypoint to model a lower-traffic sub-arterial path (0.84x corridor factor).",
                    "geometry": coords_detour
                })
            else:
                # Absolute worst-case offline/failure fallback
                alt_coords = _build_curved_alternative_geometry(lat1, lon1, lat2, lon2, offset_scale=0.12)
                routes_out.append({
                    "route_id": "route_lower_exposure",
                    "name": "Route B: Geometric Bypass (API Failure Fallback)",
                    "route_type": "alternative",
                    "is_simulated_geometry": True,
                    "distance_km": dist0_km * 1.08,
                    "duration_min": dur0_min * 1.11,
                    "corridor_factor": 0.84,
                    "corridor_assumption_note": "API Failed: Displaying a geometric bypass curve to illustrate exposure differences.",
                    "geometry": alt_coords
                })

        return {
            "is_live_routing": True,
            "routing_source": "LIVE: OSRM Public Routing Engine (OpenStreetMap Data)",
            "routes": routes_out
        }
    except Exception as exc:
        # ... fallback logic remains same
        straight_km = haversine_km(lat1, lon1, lat2, lon2)
        est_dist_a = straight_km * 1.28
        est_dur_a = (est_dist_a / 24.0) * 60.0

        coords_a = _build_curved_alternative_geometry(lat1, lon1, lat2, lon2, offset_scale=0.03)
        coords_b = _build_curved_alternative_geometry(lat1, lon1, lat2, lon2, offset_scale=-0.14)

        return {
            "is_live_routing": False,
            "routing_source": f"OFFLINE FALLBACK: Haversine Urban Corridor Estimator ({type(exc).__name__})",
            "routes": [
                {
                    "route_id": "route_fastest",
                    "name": "Route A: Direct Arterial Corridor (Offline Fallback)",
                    "route_type": "fastest",
                    "is_simulated_geometry": True,
                    "distance_km": est_dist_a,
                    "duration_min": est_dur_a,
                    "corridor_factor": 1.00,
                    "corridor_assumption_note": "Offline fallback route.",
                    "geometry": coords_a
                },
                {
                    "route_id": "route_lower_exposure",
                    "name": "Route B: Green/Residential Bypass (Offline Fallback)",
                    "route_type": "alternative",
                    "is_simulated_geometry": True,
                    "distance_km": est_dist_a * 1.09,
                    "duration_min": est_dur_a * 1.12,
                    "corridor_factor": 0.84,
                    "corridor_assumption_note": "Offline fallback route.",
                    "geometry": coords_b
                }
            ]
        }


async def fetch_cpcb_stations() -> Dict[str, Any]:
    """
    Fetches live CPCB station data for Lucknow from OpenAQ public API.
    Falls back to deterministic mock JSON data to ensure reliability during demo.
    """
    url = "https://api.openaq.org/v2/latest?city=Lucknow&parameter=pm25&limit=10"
    try:
        data = await asyncio.to_thread(_sync_get_json, url, 4.0)
        stations = []
        for res in data.get("results", []):
            coords = res.get("coordinates")
            measurements = res.get("measurements", [])
            if coords and measurements:
                stations.append({
                    "name": res.get("location", "Unknown CPCB Station"),
                    "lat": coords.get("latitude"),
                    "lon": coords.get("longitude"),
                    "pm25": float(measurements[0].get("value", 0))
                })
        
        if not stations:
            raise ValueError("No valid stations found in live payload.")
            
        return {
            "is_live": True,
            "source_label": "LIVE: OpenAQ CPCB Sensors",
            "stations": stations
        }
    except Exception as exc:
        fb = load_fallback_data()
        return {
            "is_live": False,
            "source_label": f"OFFLINE FALLBACK: Static CPCB Stations ({type(exc).__name__})",
            "stations": fb.get("cpcb_stations", [])
        }
