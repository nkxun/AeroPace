"""
AeroPace Server
Supports FastAPI/Uvicorn when installed, and includes a built-in zero-dependency
Python standard library HTTP server fallback (`python app.py`) so it can run immediately
even before installing pip packages.
"""

import asyncio
import json
import math
import mimetypes
import logging
import time
from datetime import datetime
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from inspect import signature
from pathlib import Path
from urllib.parse import urlsplit, parse_qsl, unquote

from data_clients import (
    IST,
    haversine_km,
    load_fallback_data,
    fetch_air_quality,
    fetch_routes,
    fetch_stations,
    station_overlay,
)
from engine import ForecastGap, MODE_PARAMETERS, evaluate_routes_and_modes, compare_stations
from provider_runtime import event
from commute_agent import TIME_FORMAT, explain, interpret, localized

STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_FILES = {"index.html", "app.js", "style.css", "leaflet.js", "leaflet.css", "leaflet-LICENSE.txt"}
MIN_TRIP_METRES = 10


class InvalidInput(ValueError):
    def __init__(self, field, message):
        super().__init__(message)
        self.payload = {"field": field, "detail": message}


def number(field, raw, minimum, maximum=math.inf):
    try:
        value = float(raw)
    except (ValueError, TypeError, OverflowError):
        raise InvalidInput(field, f"{field} must be a number.") from None
    if not math.isfinite(value) or not minimum <= value <= maximum:
        bounds = f"between {minimum} and {maximum}" if math.isfinite(maximum) else f"at least {minimum}"
        raise InvalidInput(field, f"{field} must be finite and {bounds}.")
    return value


def is_demo(value):
    if value not in ("0", "1"):
        raise InvalidInput("demo", "Use 0 or 1 for demo mode.")
    return value == "1"


async def compute_plan_payload(
    orig_lat: str = "26.9248",
    orig_lon: str = "80.9366",
    dest_lat: str = "26.8467",
    dest_lon: str = "80.9462",
    mode: str = "cycle",
    departure_offset_hr: str = "0",
    arrive_by: str = "",
    depart_at: str = "",
    demo: str = "0",
):
    orig_lat = number("orig_lat", orig_lat, -90, 90)
    orig_lon = number("orig_lon", orig_lon, -180, 180)
    dest_lat = number("dest_lat", dest_lat, -90, 90)
    dest_lon = number("dest_lon", dest_lon, -180, 180)
    if mode not in MODE_PARAMETERS:
        raise InvalidInput("mode", "Choose one of: " + ", ".join(MODE_PARAMETERS))
    if str(departure_offset_hr) not in {str(i) for i in range(12)}:
        raise InvalidInput("departure_offset_hr", "Choose a whole hour from 0 to 11.")
    departure_offset_hr = int(departure_offset_hr)
    if haversine_km(orig_lat, orig_lon, dest_lat, dest_lon) * 1000 < MIN_TRIP_METRES:
        raise InvalidInput("destination", f"Choose locations at least {MIN_TRIP_METRES} metres apart.")

    exact = None
    if depart_at:
        try:
            exact = datetime.strptime(depart_at, TIME_FORMAT).replace(tzinfo=IST)
        except ValueError:
            raise InvalidInput("depart_at", "Enter an IST date and time as YYYY-MM-DDTHH:MM.") from None
        if departure_offset_hr:
            raise InvalidInput("depart_at", "Choose either an offset or a departure time.")
        if not 0 <= (exact - datetime.now(IST)).total_seconds() < 12 * 3600:
            raise InvalidInput("depart_at", "Choose a departure within the next 12 hours.")

    deadline = None
    if arrive_by:
        try:
            deadline = datetime.strptime(arrive_by, "%Y-%m-%dT%H:%M").replace(tzinfo=IST)
        except ValueError:
            raise InvalidInput("arrive_by", "Enter an IST date and time as YYYY-MM-DDTHH:MM.") from None

    mid_lat = (orig_lat + dest_lat) / 2.0
    mid_lon = (orig_lon + dest_lon) / 2.0

    preview = is_demo(demo)
    started = time.monotonic()
    aq_data, routing_data = await asyncio.gather(
        fetch_air_quality(mid_lat, mid_lon, departure_hour_offset=departure_offset_hr, demo=preview),
        fetch_routes(orig_lat, orig_lon, dest_lat, dest_lon, mode, demo=preview),
    )
    if exact:
        baseline = datetime.fromisoformat(aq_data["departure_at"])
        elapsed = (exact - baseline).total_seconds()
        if not 0 <= elapsed < 12 * 3600:
            raise InvalidInput("depart_at", "Choose a departure within the next 12 hours.")
        departure_offset_hr = int(elapsed // 3600)
        forecast = aq_data["hourly_forecast"]
        slot = next(
            (
                row
                for row in forecast
                if row["iso_time"] == exact.replace(minute=0).isoformat(timespec="minutes")
            ),
            None,
        )
        if slot is None:
            raise InvalidInput("depart_at", "The requested time has no forecast.")
        aq_data.update(departure_at=exact.isoformat(), valid_at=slot["iso_time"], active_pm25=slot["pm25"])

    routes = routing_data["routes"]
    if not routes or any(
        not math.isfinite(r[key]) or r[key] <= 0 for r in routes for key in ("distance_km", "duration_min")
    ):
        raise InvalidInput(
            "destination", "No usable route for this mode. Try different locations or another mode."
        )

    try:
        evaluation = evaluate_routes_and_modes(
            routes,
            aq_data["hourly_forecast"],
            mode,
            departure=datetime.fromisoformat(aq_data["departure_at"]),
            arrive_by=deadline,
            slot_count=12 - departure_offset_hr,
        )
    except ForecastGap as exc:
        raise InvalidInput("departure_offset_hr", str(exc)) from exc

    event(
        "plan",
        "complete",
        started,
        forecast_live=aq_data["is_live"],
        route_live=routing_data["is_live_routing"],
    )
    return {
        "origin": {"lat": orig_lat, "lon": orig_lon},
        "destination": {"lat": dest_lat, "lon": dest_lon},
        "departure_offset_hr": departure_offset_hr,
        "arrive_by": deadline.isoformat() if deadline else None,
        "air_quality": aq_data,
        "routing_meta": {
            "is_live_routing": routing_data["is_live_routing"],
            "routing_source": routing_data["routing_source"],
        },
        "evaluation": evaluation,
    }


async def get_landmarks():
    return {"landmarks": load_fallback_data()["landmarks"]}


async def chat_parser(
    query: str = "",
    execute: str = "0",
    mode: str = "",
    orig_lat: str = "",
    orig_lon: str = "",
    dest_lat: str = "",
    dest_lon: str = "",
    departure_offset_hr: str = "0",
    depart_at: str = "",
    arrive_by: str = "",
    demo: str = "0",
):
    if not query.strip() or len(query) > 500:
        raise InvalidInput("query", "Enter a commute request of 1 to 500 characters.")
    if execute not in ("0", "1"):
        raise InvalidInput("execute", "Use 0 to parse or 1 to run the skill.")
    result = await interpret(query.strip())
    if result["needs_clarification"] or execute == "0":
        return result

    lang = result["language"]
    if result["skill"] == "read-station-data":
        stations = await get_stations(demo=demo)
        result["station_data"] = stations
        result["explanation"] = (
            stations["source_label"]
            + ". "
            + localized(
                lang,
                (
                    "Select a marker for the source and reading time.",
                    "स्रोत और समय के लिए नक्शे पर स्टेशन चुनें।",
                    "Marker par source aur time dekhein.",
                ),
            )
        )
        return result

    landmarks = load_fallback_data()["landmarks"]
    origin, destination = result["parsed_origin"], result["parsed_destination"]
    if origin and destination:
        orig_lat, orig_lon = landmarks[origin]["lat"], landmarks[origin]["lon"]
        dest_lat, dest_lon = landmarks[destination]["lat"], landmarks[destination]["lon"]
    mode = result["parsed_mode"] or mode
    if not mode or "" in (orig_lat, orig_lon, dest_lat, dest_lon):
        result.update(
            needs_clarification=True,
            explanation=localized(
                lang,
                (
                    "Select both locations and a travel mode.",
                    "दोनों जगह और यात्रा का साधन चुनें।",
                    "Dono jagah aur travel mode chunein.",
                ),
            ),
        )
        return result

    if result["parsed_offset"] is not None:
        departure_offset_hr, depart_at = str(result["parsed_offset"]), ""
    elif result["depart_at"]:
        departure_offset_hr, depart_at = "0", result["depart_at"]
    plan = await compute_plan_payload(
        orig_lat,
        orig_lon,
        dest_lat,
        dest_lon,
        mode,
        departure_offset_hr,
        result["arrive_by"] or arrive_by,
        depart_at,
        demo,
    )
    result["plan"] = plan
    result["explanation"] = explain(plan, lang, result["skill"])
    if origin and destination:
        result["explanation"] = (
            f"{landmarks[origin]['name']} → {landmarks[destination]['name']} · " + result["explanation"]
        )
    return result


async def get_stations(model_pm25: str = "0", demo: str = "0"):
    # Legacy clients send a route value. Never use it to score observations.
    number("model_pm25", model_pm25, 0, 1e9)
    data = station_overlay("demo mode") if is_demo(demo) else await fetch_stations()
    data["comparison"] = compare_stations(data["stations"]) if data["is_live"] else None
    return data


VERSION = "1.0.0"


async def health():
    """Process liveness only. No API keys, user inputs or provider checks."""
    return {"status": "ok", "version": VERSION}


ENDPOINTS = {
    "/api/health": health,
    "/api/landmarks": get_landmarks,
    "/api/plan": compute_plan_payload,
    "/api/chat": chat_parser,
    "/api/stations": get_stations,
}


def static_file(path):
    name = "index.html" if path in ("/", "/index.html") else path.removeprefix("/static/")
    if name not in STATIC_FILES:
        return None
    try:
        candidate = (STATIC_DIR / name).resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if candidate.is_relative_to(STATIC_DIR) and candidate.is_file():
        return candidate
    return None


try:
    from fastapi import FastAPI, HTTPException
    from fastapi.responses import FileResponse, JSONResponse
except ImportError:
    app = None
else:
    app = FastAPI(
        title="AeroPace",
        description="Deterministic commute PM2.5 inhaled-dose & departure-window planner for Lucknow",
        version=VERSION,
    )

    @app.exception_handler(InvalidInput)
    async def invalid_input(request, exc):
        return JSONResponse(exc.payload, status_code=422)

    @app.get("/")
    @app.get("/index.html", include_in_schema=False)
    async def index():
        return await asset("index.html")

    @app.get("/static/{name}", include_in_schema=False)
    async def asset(name: str):
        file_path = static_file("/static/" + name)
        if file_path is None:
            raise HTTPException(404, "File Not Found")
        return FileResponse(file_path)

    for path, endpoint in ENDPOINTS.items():
        app.add_api_route(path, endpoint, methods=["GET"])


class AeroPaceStdLibHandler(BaseHTTPRequestHandler):
    """Zero-dependency standard-library HTTP handler so `python app.py` works out of the box."""

    def log_request(self, code="-", size="-"):
        # The default request line includes exact coordinates and chat text.
        logging.getLogger("aeropace.http").info("request status=%s", code)

    def _send_json(self, data: dict, status: int = 200):
        raw = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _send_file(self, file_path: Path):
        if not file_path.exists() or not file_path.is_file():
            self.send_error(404, "File Not Found")
            return
        mime, _ = mimetypes.guess_type(str(file_path))
        raw = file_path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mime or "application/octet-stream")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        parsed = urlsplit(self.path)
        path = unquote(parsed.path)
        endpoint = ENDPOINTS.get(path)
        if endpoint:
            params = dict(parse_qsl(parsed.query, keep_blank_values=True))
            # Match FastAPI: ignore unrelated keys and use the last repeated value.
            allowed = signature(endpoint).parameters
            kwargs = {k: v for k, v in params.items() if k in allowed}
            try:
                payload = asyncio.run(endpoint(**kwargs))
            except InvalidInput as exc:
                return self._send_json(exc.payload, 422)
            return self._send_json(payload)

        file_path = static_file(path)
        if file_path is not None:
            return self._send_file(file_path)
        self.send_error(404, "Not Found")


if __name__ == "__main__":
    port = 8000
    print(f"AeroPace {VERSION} running at http://127.0.0.1:{port}")
    server = ThreadingHTTPServer(("127.0.0.1", port), AeroPaceStdLibHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down AeroPace server.")
        server.server_close()
