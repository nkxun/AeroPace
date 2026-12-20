"""
AeroPace Phase 1 Server
Supports FastAPI/Uvicorn when installed, and includes a built-in zero-dependency
Python standard library HTTP server fallback (`python app.py`) so it can run immediately
even before installing pip packages.
"""
import asyncio
import json
import math
import mimetypes
from datetime import datetime
from http.server import HTTPServer, BaseHTTPRequestHandler
from inspect import signature
from pathlib import Path
from urllib.parse import urlsplit, parse_qsl, unquote

from data_clients import IST, haversine_km, load_fallback_data, fetch_air_quality, fetch_routes, fetch_stations
from engine import ForecastGap, MODE_PARAMETERS, evaluate_routes_and_modes, parse_hinglish_query, compare_stations

STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_FILES = {"index.html", "app.js", "style.css"}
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


async def compute_plan_payload(
    orig_lat: str = "26.9248",
    orig_lon: str = "80.9366",
    dest_lat: str = "26.8467",
    dest_lon: str = "80.9462",
    mode: str = "cycle",
    departure_offset_hr: str = "0",
    arrive_by: str = "",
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

    deadline = None
    if arrive_by:
        try:
            deadline = datetime.strptime(arrive_by, "%Y-%m-%dT%H:%M").replace(tzinfo=IST)
        except ValueError:
            raise InvalidInput("arrive_by", "Enter an IST date and time as YYYY-MM-DDTHH:MM.") from None

    mid_lat = (orig_lat + dest_lat) / 2.0
    mid_lon = (orig_lon + dest_lon) / 2.0

    aq_data = await fetch_air_quality(mid_lat, mid_lon, departure_hour_offset=departure_offset_hr)
    routing_data = await fetch_routes(orig_lat, orig_lon, dest_lat, dest_lon, mode)

    routes = routing_data["routes"]
    if not routes or any(
        not math.isfinite(r[key]) or r[key] <= 0
        for r in routes for key in ("distance_km", "duration_min")
    ):
        raise InvalidInput("destination", "No usable route for this mode. Try different locations or another mode.")

    try:
        evaluation = evaluate_routes_and_modes(
            routes, aq_data["hourly_forecast"], mode,
            departure=datetime.fromisoformat(aq_data["departure_at"]),
            arrive_by=deadline, slot_count=12 - departure_offset_hr,
        )
    except ForecastGap as exc:
        raise InvalidInput("departure_offset_hr", str(exc)) from exc

    return {
        "origin": {"lat": orig_lat, "lon": orig_lon},
        "destination": {"lat": dest_lat, "lon": dest_lon},
        "departure_offset_hr": departure_offset_hr,
        "arrive_by": deadline.isoformat() if deadline else None,
        "air_quality": aq_data,
        "routing_meta": {
            "is_live_routing": routing_data["is_live_routing"],
            "routing_source": routing_data["routing_source"]
        },
        "evaluation": evaluation
    }


async def get_landmarks():
    return {"landmarks": load_fallback_data()["landmarks"]}


async def chat_parser(query: str = ""):
    if not query.strip():
        raise InvalidInput("query", "Enter a commute request.")
    return parse_hinglish_query(query.strip(), load_fallback_data()["landmarks"])


async def get_stations(model_pm25: str = "0"):
    # Legacy clients send a route value. Never use it to score observations.
    number("model_pm25", model_pm25, 0, 1e9)
    data = await fetch_stations()
    data["comparison"] = compare_stations(data["stations"]) if data["is_live"] else None
    return data


ENDPOINTS = {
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
        title="AeroPace Phase 1 MVP",
        description="Deterministic commute PM2.5 inhaled-dose & departure-window planner for Lucknow",
        version="1.0.0",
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
    print(f"AeroPace Phase 1 Server running at http://127.0.0.1:{port}")
    server = HTTPServer(("127.0.0.1", port), AeroPaceStdLibHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down AeroPace server.")
        server.server_close()
