"""Open-Meteo, OSRM and optional OpenAQ v3 clients for the Lucknow prototype."""

import asyncio
import json
import math
import os
import unicodedata
from urllib.error import HTTPError
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
from pathlib import Path
from typing import Dict, Any

from provider_runtime import ProviderCache, ROUTER, get_json as _sync_get_json

FALLBACK_PATH = Path(__file__).parent / "fallback_lucknow.json"
FORECAST_CACHE = ProviderCache("forecast", ttl=600, capacity=128)
ROUTE_CACHE = ProviderCache("router", ttl=1800, capacity=64)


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


IST = timezone(timedelta(hours=5, minutes=30))
UNIT = "\u00b5g/m\u00b3"
SOURCE_ERRORS = (
    HTTPException,
    OSError,
    ValueError,
    KeyError,
    TypeError,
    IndexError,
    OverflowError,
    AttributeError,
)
MAX_AGE = timedelta(hours=3)


def mass_unit(unit):
    return unicodedata.normalize("NFKC", unit or "") in ("\u03bcg/m3", "ug/m3")


def concentration(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("Invalid PM2.5 concentration")
    return float(value)


def model_hours(lat, lon, past_days=0):
    url = (
        "https://air-quality-api.open-meteo.com/v1/air-quality"
        f"?latitude={lat:.4f}&longitude={lon:.4f}&hourly=pm2_5"
        f"&timezone=Asia%2FKolkata&forecast_days=2&past_days={past_days}"
    )
    data = _sync_get_json(url)
    if data["utc_offset_seconds"] != 19800 or not mass_unit(data["hourly_units"]["pm2_5"]):
        raise ValueError("Unexpected model timezone or unit")
    hourly = data["hourly"]
    return dict(zip(hourly["time"], hourly["pm2_5"], strict=True))


def hour_key(dt):
    return dt.astimezone(IST).strftime("%Y-%m-%dT%H:00")


def _forecast_snapshot(lat, lon, start):
    """Require 12 valid hours. Keep contiguous extra hours for trips ending later."""
    hourly = model_hours(lat, lon)
    values = []
    for i in range(24):
        try:
            values.append(concentration(hourly[hour_key(start + timedelta(hours=i))]))
        except SOURCE_ERRORS:
            if i < 12:
                raise
            break
    return tuple(values), datetime.now(IST)


async def fetch_air_quality(lat: float, lon: float, departure_hour_offset: int = 0, *, demo=False):
    now = datetime.now(IST).replace(microsecond=0)
    start = now.replace(minute=0, second=0)
    snapshot = None
    if not demo:
        # Match the coordinate precision sent to Open-Meteo. Never cache trip selections.
        key = (f"{lat:.4f}", f"{lon:.4f}", start)
        try:
            snapshot = await asyncio.to_thread(
                FORECAST_CACHE.get, key, lambda: _forecast_snapshot(lat, lon, start)
            )
        except SOURCE_ERRORS:
            pass
    if snapshot is not None:
        values, retrieved = snapshot
        label = "CAMS global forecast via Open-Meteo"
    else:
        profile = load_fallback_data()["hourly_pm25_profile"]
        values = [profile[(start.hour + i) % 24] for i in range(24)]
        retrieved = now
        label = "DEMO: Lucknow example profile" if demo else "DEMO: forecast unavailable or incomplete"

    live = snapshot is not None
    forecast = []
    for i, value in enumerate(values):
        dt = start + timedelta(hours=i)
        forecast.append(
            {
                "iso_time": dt.isoformat(timespec="minutes"),
                "time_label": dt.strftime("%H:00 IST"),
                "pm25": value,
            }
        )
    selected = forecast[departure_hour_offset]
    return {
        "is_live": live,
        "source_label": label,
        "attribution": "CAMS via Open-Meteo" if live else "AeroPace demo",
        "unit": UNIT,
        "retrieved_at": retrieved.isoformat(timespec="seconds"),
        "valid_at": selected["iso_time"],
        "departure_at": (now + timedelta(hours=departure_hour_offset)).isoformat(),
        "active_pm25": selected["pm25"],
        "hourly_forecast": forecast,
    }


ROUTE_PROFILES = {
    "car": ("car", "driving"),
    "auto": ("car", "driving"),
    "walk": ("foot", "walking"),
    "cycle": ("bike", "cycling"),
}


def route_samples(points):
    """Interpolate at 5% distance intervals so vertex density does not affect comparison."""
    lengths = [haversine_km(*a, *b) for a, b in zip(points, points[1:])]
    total = sum(lengths)
    if not total:
        raise ValueError("Empty path")
    samples = []
    start = 0
    segment = 0
    for i in range(1, 20):
        target = total * i / 20
        while start + lengths[segment] < target:
            start += lengths[segment]
            segment += 1
        fraction = (target - start) / lengths[segment]
        samples.append([a + fraction * (b - a) for a, b in zip(points[segment], points[segment + 1])])
    return samples


def parse_routes(raw_routes, origin, destination):
    routes = []
    samples = []
    for raw in raw_routes:
        try:
            distance = raw["distance"] / 1000
            duration = raw["duration"] / 60
            if not all(math.isfinite(v) and v > 0 for v in (distance, duration)):
                continue
            coords = [[lat, lon] for lon, lat in raw["geometry"]["coordinates"]]
            if len(coords) < 2 or any(not (-90 <= lat <= 90 and -180 <= lon <= 180) for lat, lon in coords):
                continue
            if haversine_km(*origin, *coords[0]) > 0.15 or haversine_km(*destination, *coords[-1]) > 0.15:
                continue
            sampled = route_samples(coords)
        except SOURCE_ERRORS:
            continue
        if samples and sum(haversine_km(*a, *b) >= 0.03 for a, b in zip(samples[0], sampled)) < 3:
            continue
        samples.append(sampled)
        letter = "AB"[len(routes)]
        routes.append(
            {
                "route_id": "route_" + letter.lower(),
                "name": "Route " + letter,
                "distance_km": distance,
                "duration_min": duration,
                "geometry": coords,
                "is_simulated_geometry": False,
                "corridor_factor": 1.0,
                "corridor_assumption_note": "Regional PM2.5 only. No street-level traffic adjustment.",
            }
        )
        if len(routes) == 2:
            break
    return routes


class NoRoute(ValueError):
    """The provider returned no usable street path."""


def _street_routes(url, origin, destination):
    data = _sync_get_json(url, 4.5)
    if not isinstance(data, dict) or data.get("code") != "Ok" or not isinstance(data.get("routes"), list):
        raise NoRoute()
    routes = parse_routes(data["routes"], origin, destination)
    if not routes:
        raise NoRoute()
    return routes


async def fetch_routes(lat1, lon1, lat2, lon2, mode, *, demo=False):
    network, profile = ROUTE_PROFILES[mode]
    url = (
        f"{ROUTER}routed-{network}/route/v1/{profile}/"
        f"{lon1:.5f},{lat1:.5f};{lon2:.5f},{lat2:.5f}"
        "?alternatives=true&overview=full&geometries=geojson&radiuses=150;150"
    )
    try:
        data = (
            None
            if demo
            else await asyncio.to_thread(
                ROUTE_CACHE.get, url, lambda: _street_routes(url, (lat1, lon1), (lat2, lon2))
            )
        )
    except NoRoute:
        return {"routes": []}
    except HTTPError as error:
        if error.code == 400:
            return {"routes": []}
        data = None
    except SOURCE_ERRORS:
        data = None

    if data is None:
        # Preserve the offline calculator without drawing a fictitious street route.
        from engine import MODE_PARAMETERS

        distance = haversine_km(lat1, lon1, lat2, lon2) * 1.28
        return {
            "is_live_routing": False,
            "routing_source": "DEMO: distance estimate only" if demo else "DEMO: routing unavailable",
            "routes": [
                {
                    "route_id": "demo",
                    "name": "Illustrative trip",
                    "distance_km": distance,
                    "duration_min": 60 * distance / MODE_PARAMETERS[mode]["speed_kmh"],
                    "geometry": [],
                    "is_simulated_geometry": True,
                    "corridor_factor": 1.0,
                    "corridor_assumption_note": "Straight-line distance times 1.28. No street path verified.",
                }
            ],
        }

    # Auto and car share geometry. Apply the approximation only to a fresh copy.
    routes = [
        dict(
            r,
            duration_min=r["duration_min"] * (1.1 if mode == "auto" else 1),
            geometry=[point.copy() for point in r["geometry"]],
        )
        for r in data
    ]
    label = "driving approximation (+10% time)" if mode == "auto" else profile
    return {
        "is_live_routing": True,
        "routing_source": f"OSRM via FOSSGIS: {label}",
        "routes": routes,
    }


OPENAQ = "https://api.openaq.org/v3"
ENV_PATH = Path(__file__).resolve().with_name(".env")


def openaq_key():
    """Read only the OpenAQ setting. An explicit empty environment value disables it."""
    if "OPENAQ_API_KEY" in os.environ:
        return os.environ["OPENAQ_API_KEY"].strip()
    try:
        for line in ENV_PATH.read_text(encoding="utf-8-sig").splitlines():
            name, sep, value = line.partition("=")
            if sep and name.strip() == "OPENAQ_API_KEY":
                return value.strip().strip("\"'")
    except (OSError, UnicodeError):
        pass
    return ""


def station_overlay(reason):
    examples = load_fallback_data()["cpcb_stations"]
    return {
        "is_live": False,
        "source_label": f"DEMO: illustrative stations only ({reason})",
        "stations": [
            dict(s, unit=UNIT, provider="Demo", observed_at=None, age_minutes=None, model_pm25=None)
            for s in examples
        ],
    }


def pm_sensors(location):
    return {
        sensor["id"]
        for sensor in location["sensors"]
        if sensor["parameter"]["name"] == "pm25" and mass_unit(sensor["parameter"]["units"])
    }


async def read_station(location, key, now, *, target=None):
    try:
        ident = int(location["id"])
        provider = location["provider"]["name"].strip()
        coords = location["coordinates"]
        lat, lon = coords["latitude"], coords["longitude"]
        sensors = pm_sensors(location)
        if not provider or not sensors or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return None
        latest = await asyncio.to_thread(_sync_get_json, f"{OPENAQ}/locations/{ident}/latest", api_key=key)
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
            "name": location["name"],
            "provider": provider,
            "location_id": ident,
            "lat": lat,
            "lon": lon,
            "pm25": pm25,
            "unit": UNIT,
            "observed_at": observed.isoformat(),
            "age_minutes": int((now - observed).total_seconds() // 60),
            "model_pm25": None,
        }
    except SOURCE_ERRORS:
        return None

    try:
        hourly = await asyncio.to_thread(model_hours, lat, lon, past_days=1)
    except SOURCE_ERRORS:
        return station
    if target is not None:
        try:
            station["forecast_pm25"] = concentration(hourly[hour_key(target)])
        except SOURCE_ERRORS:
            station["forecast_pm25"] = None
    try:
        station["model_pm25"] = concentration(hourly[hour_key(observed)])
        station["model_hour"] = hour_key(observed) + "+05:30"
    except SOURCE_ERRORS:
        pass  # A valid observation remains useful without a matched model value.
    return station


async def fetch_stations(*, target=None, station_ids=None):
    key = openaq_key()
    if not key:
        return station_overlay("OpenAQ key not configured")
    url = f"{OPENAQ}/locations?coordinates=26.8467,80.9462&radius=25000&limit=100"
    try:
        response = await asyncio.to_thread(_sync_get_json, url, api_key=key)
        locations = []
        for loc in response["results"]:
            try:
                if station_ids is not None and loc["id"] not in station_ids:
                    continue
                if loc.get("isMonitor") and not loc.get("isMobile") and pm_sensors(loc):
                    locations.append(loc)
            except SOURCE_ERRORS:
                continue
    except SOURCE_ERRORS:
        return station_overlay("OpenAQ unavailable")
    now = datetime.now(IST)
    results = await asyncio.gather(*(read_station(loc, key, now, target=target) for loc in locations[:10]))
    stations = [s for s in results if s]
    if not stations:
        return station_overlay("no valid observations within 3 hours")
    return {
        "is_live": True,
        "source_label": "Recent PM2.5 observations via OpenAQ",
        "stations": stations,
        "retrieved_at": now.isoformat(timespec="seconds"),
    }
