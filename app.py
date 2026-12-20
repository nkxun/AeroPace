"""
AeroPace Phase 1 Server
Supports FastAPI/Uvicorn when installed, and includes a built-in zero-dependency
Python standard library HTTP server fallback (`python app.py`) so it can run immediately
even before installing pip packages.
"""
import asyncio
import json
import mimetypes
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs

from data_clients import load_fallback_data, fetch_air_quality, fetch_routes, fetch_cpcb_stations
from engine import evaluate_routes_and_modes, parse_hinglish_query, calculate_spatial_accuracy

STATIC_DIR = Path(__file__).parent / "static"


async def compute_plan_payload(
    orig_lat: float = 26.9248,
    orig_lon: float = 80.9366,
    dest_lat: float = 26.8467,
    dest_lon: float = 80.9462,
    mode: str = "cycle",
    departure_offset_hr: int = 0
):
    mid_lat = (orig_lat + dest_lat) / 2.0
    mid_lon = (orig_lon + dest_lon) / 2.0

    aq_data = await fetch_air_quality(mid_lat, mid_lon, departure_hour_offset=departure_offset_hr)
    routing_data = await fetch_routes(orig_lat, orig_lon, dest_lat, dest_lon)

    evaluation = evaluate_routes_and_modes(
        routes=routing_data["routes"],
        current_pm25=aq_data["active_pm25"],
        hourly_forecast=aq_data["hourly_forecast"],
        selected_mode=mode
    )

    return {
        "origin": {"lat": orig_lat, "lon": orig_lon},
        "destination": {"lat": dest_lat, "lon": dest_lon},
        "departure_offset_hr": departure_offset_hr,
        "air_quality": aq_data,
        "routing_meta": {
            "is_live_routing": routing_data["is_live_routing"],
            "routing_source": routing_data["routing_source"]
        },
        "evaluation": evaluation
    }


# Optional FastAPI app object (used when running `uvicorn app:app --reload`)
try:
    from fastapi import FastAPI, Query
    from fastapi.staticfiles import StaticFiles
    from fastapi.responses import FileResponse, JSONResponse

    app = FastAPI(
        title="AeroPace Phase 1 MVP",
        description="Deterministic commute PM2.5 inhaled-dose & departure-window planner for Lucknow",
        version="1.0.0"
    )
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/")
    async def index():
        return FileResponse(str(STATIC_DIR / "index.html"))

    @app.get("/api/landmarks")
    async def get_landmarks():
        fb = load_fallback_data()
        return JSONResponse({"landmarks": fb["landmarks"]})

    @app.get("/api/plan")
    async def plan_commute(
        orig_lat: float = Query(26.9248),
        orig_lon: float = Query(80.9366),
        dest_lat: float = Query(26.8467),
        dest_lon: float = Query(80.9462),
        mode: str = Query("cycle"),
        departure_offset_hr: int = Query(0, ge=0, le=11)
    ):
        payload = await compute_plan_payload(
            orig_lat, orig_lon, dest_lat, dest_lon, mode, departure_offset_hr
        )
        return JSONResponse(payload)


    @app.get("/api/chat")
    async def chat_parser(query: str = Query(..., description="Hinglish natural language query")):
        fb = load_fallback_data()
        parsed = parse_hinglish_query(query, fb["landmarks"])
        return JSONResponse(parsed)

    @app.get("/api/stations")
    async def get_stations(model_pm25: float = Query(0.0)):
        st_data = await fetch_cpcb_stations()
        validation = calculate_spatial_accuracy(model_pm25, st_data["stations"])
        st_data["validation"] = validation
        return JSONResponse(st_data)

except ImportError:
    app = None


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
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/" or path == "/index.html":
            return self._send_file(STATIC_DIR / "index.html")
        if path.startswith("/static/"):
            rel = path.replace("/static/", "", 1)
            return self._send_file(STATIC_DIR / rel)
        if path == "/api/landmarks":
            fb = load_fallback_data()
            return self._send_json({"landmarks": fb["landmarks"]})
        if path == "/api/plan":
            qs = parse_qs(parsed.query)
            orig_lat = float(qs.get("orig_lat", [26.9248])[0])
            orig_lon = float(qs.get("orig_lon", [80.9366])[0])
            dest_lat = float(qs.get("dest_lat", [26.8467])[0])
            dest_lon = float(qs.get("dest_lon", [80.9462])[0])
            mode = qs.get("mode", ["cycle"])[0]
            offset = int(qs.get("departure_offset_hr", [0])[0])
            payload = asyncio.run(
                compute_plan_payload(orig_lat, orig_lon, dest_lat, dest_lon, mode, offset)
            )
            return self._send_json(payload)

        
        if path == "/api/chat":
            qs = parse_qs(parsed.query)
            query_str = qs.get("query", [""])[0]
            fb = load_fallback_data()
            parsed_res = parse_hinglish_query(query_str, fb["landmarks"])
            return self._send_json(parsed_res)
            
        if path == "/api/stations":
            qs = parse_qs(parsed.query)
            model_pm25 = float(qs.get("model_pm25", [0.0])[0])
            st_data = asyncio.run(fetch_cpcb_stations())
            st_data["validation"] = calculate_spatial_accuracy(model_pm25, st_data["stations"])
            return self._send_json(st_data)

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
