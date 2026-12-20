"""Open-Meteo, OSRM and optional OpenAQ v3 clients for the Lucknow prototype."""
import asyncio
import json
import math
import os
import unicodedata
import urllib.request
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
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


def _sync_get_json(url: str, timeout: float = 4.0, *, api_key=None) -> Dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    if api_key:
        req.add_unredirected_header("X-API-Key", api_key)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


IST = timezone(timedelta(hours=5, minutes=30))
UNIT = "\u00b5g/m\u00b3"
SOURCE_ERRORS = (HTTPException, OSError, ValueError, KeyError, TypeError, IndexError, OverflowError, AttributeError)
MAX_AGE = timedelta(hours=3)


def mass_unit(unit):
    return unicodedata.normalize("NFKC", unit or "") in ("\u03bcg/m3", "ug/m3")


def concentration(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("Invalid PM2.5 concentration")
    return float(value)


async def model_hours(lat, lon, past_days=0):
    url = (
        "https://air-quality-api.open-meteo.com/v1/air-quality"
        f"?latitude={lat:.4f}&longitude={lon:.4f}&hourly=pm2_5"
        f"&timezone=Asia%2FKolkata&forecast_days=2&past_days={past_days}"
    )
    data = await asyncio.to_thread(_sync_get_json, url)
    if data["utc_offset_seconds"] != 19800 or not mass_unit(data["hourly_units"]["pm2_5"]):
        raise ValueError("Unexpected model timezone or unit")
    hourly = data["hourly"]
    return dict(zip(hourly["time"], hourly["pm2_5"], strict=True))


def hour_key(dt):
    return dt.astimezone(IST).strftime("%Y-%m-%dT%H:00")


async def fetch_air_quality(lat: float, lon: float, departure_hour_offset: int = 0):
    start = datetime.now(IST).replace(minute=0, second=0, microsecond=0)
    slots = [start + timedelta(hours=i) for i in range(12)]
    try:
        hourly = await model_hours(lat, lon)
        values = [concentration(hourly[hour_key(dt)]) for dt in slots]
        label = "CAMS global forecast via Open-Meteo"
        live = True
    except SOURCE_ERRORS:
        # Never fill an incomplete forecast with invented live values.
        profile = load_fallback_data()["hourly_pm25_profile"]
        values = [profile[dt.hour] for dt in slots]
        label = "DEMO: Lucknow example profile (forecast unavailable or incomplete)"
        live = False

    forecast = [
        {"iso_time": dt.isoformat(timespec="minutes"), "time_label": dt.strftime("%H:00 IST"),
         "pm25": value}
        for dt, value in zip(slots, values)
    ]
    selected = forecast[departure_hour_offset]
    return {
        "is_live": live,
        "source_label": label,
        "attribution": "CAMS via Open-Meteo" if live else "AeroPace demo",
        "unit": UNIT,
        "retrieved_at": datetime.now(IST).isoformat(timespec="seconds"),
        "valid_at": selected["iso_time"],
        "active_pm25": selected["pm25"],
        "hourly_forecast": forecast,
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


OPENAQ = "https://api.openaq.org/v3"


def station_overlay(reason):
    examples = load_fallback_data()["cpcb_stations"]
    return {
        "is_live": False,
        "source_label": f"DEMO: illustrative stations only ({reason})",
        "stations": [dict(s, unit=UNIT, provider="Demo", observed_at=None,
                          age_minutes=None, model_pm25=None) for s in examples],
    }


def pm_sensors(location):
    return {
        sensor["id"] for sensor in location["sensors"]
        if sensor["parameter"]["name"] == "pm25" and mass_unit(sensor["parameter"]["units"])
    }


async def read_station(location, key, now):
    try:
        ident = int(location["id"])
        provider = location["provider"]["name"].strip()
        coords = location["coordinates"]
        lat, lon = coords["latitude"], coords["longitude"]
        sensors = pm_sensors(location)
        if not provider or not sensors or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return None
        latest = await asyncio.to_thread(
            _sync_get_json, f"{OPENAQ}/locations/{ident}/latest", api_key=key
        )
        candidates = []
        for row in latest["results"]:
            try:
                if row["locationsId"] != ident or row["sensorsId"] not in sensors:
                    continue
                observed = datetime.fromisoformat(row["datetime"]["utc"])
                if observed.tzinfo and timedelta(0) <= now - observed <= MAX_AGE:
                    candidates.append((observed.astimezone(IST), concentration(row["value"])))
            except SOURCE_ERRORS:
                continue
        if not candidates:
            return None
        observed, pm25 = max(candidates)
        station = {
            "name": location["name"], "provider": provider, "location_id": ident,
            "lat": lat, "lon": lon, "pm25": pm25, "unit": UNIT,
            "observed_at": observed.isoformat(), "age_minutes": int((now - observed).total_seconds() // 60),
            "model_pm25": None,
        }
    except SOURCE_ERRORS:
        return None

    try:
        hourly = await model_hours(lat, lon, past_days=1)
        station["model_pm25"] = concentration(hourly[hour_key(observed)])
        station["model_hour"] = hour_key(observed) + "+05:30"
    except SOURCE_ERRORS:
        pass  # A valid observation remains useful without a matched model value.
    return station


async def fetch_stations():
    key = os.environ.get("OPENAQ_API_KEY", "").strip()
    if not key:
        return station_overlay("OpenAQ key not configured")
    url = f"{OPENAQ}/locations?coordinates=26.8467,80.9462&radius=25000&limit=100"
    try:
        response = await asyncio.to_thread(_sync_get_json, url, api_key=key)
        locations = []
        for loc in response["results"]:
            try:
                if loc.get("isMonitor") and not loc.get("isMobile") and pm_sensors(loc):
                    locations.append(loc)
            except SOURCE_ERRORS:
                continue
    except SOURCE_ERRORS:
        return station_overlay("OpenAQ unavailable")
    now = datetime.now(IST)
    results = await asyncio.gather(*(read_station(loc, key, now) for loc in locations[:10]))
    stations = [s for s in results if s]
    if not stations:
        return station_overlay("no valid observations within 3 hours")
    return {
        "is_live": True, "source_label": "Recent PM2.5 observations via OpenAQ",
        "stations": stations, "retrieved_at": now.isoformat(timespec="seconds"),
    }
