# AeroPace

AeroPace is a local web app for exploring how route, departure time and travel mode affect estimated PM2.5 exposure on a commute in Lucknow, India.

Created and developed solely by [Nishant (@nkxun)](https://github.com/nkxun) for Hacktoberfest Hack Day 2026.

**Status**  This is a working prototype. Route differences and uncertainty ranges are model assumptions. The estimates have not been independently validated. Use the app for exploration only. It provides neither navigation guidance nor medical advice.

![AeroPace demo showing the FOET cycling trip, hourly estimates and recommended departure](docs/demo.png)

[API and deployment](docs/operations.md) · [Station evaluation](docs/evaluation.md) · [Release notes](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

## Run locally

Use Python 3.11 or 3.12. The built-in server runs without extra Python packages. An optional key enables station observations. If you already have a checkout, open a terminal in its root and skip the clone step.

```sh
git clone https://github.com/nkxun/AeroPace.git
cd AeroPace
```

**Windows PowerShell**

```powershell
python app.py
```

**macOS or Linux**

```sh
python3 app.py
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). Stop the server with Ctrl+C.

### Optional FastAPI server

Choose this option for interactive [API documentation](http://127.0.0.1:8000/docs). Run only one server on port 8000 at a time.

**Windows PowerShell**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000
```

**macOS or Linux**

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

## How a request becomes a recommendation

```mermaid
flowchart LR
    UI[Browser] --> API[Python HTTP server]
    API --> Agent[Chat rules and optional local Qwen]
    Agent --> Plan[Validated trip]
    API --> Plan
    Plan --> F[Open-Meteo forecast or demo]
    Plan --> R[OSRM route or distance estimate]
    F --> E[Dose and deadline calculations]
    R --> E
    E --> UI
    API --> S[OpenAQ station overlay]
    S --> UI
```

The station overlay provides context. It does not change the trip estimate. The [evaluation tool](tools/evaluate.py) runs separately and stores data only when explicitly invoked.

## Try a commute

1. Start with FOET to Hazratganj. Choose cycling, walking, car or auto-rickshaw/two-wheeler.
2. Compare estimated travel time and dose on the route cards. Check the data source badges and each route's geometry label.
3. Set the earliest departure with the slider. Optionally enter an arrival date and time in IST. The chart compares hourly departures from that selection through 11 hours from now. Late options remain visible but cannot win.
4. Try `Hazratganj se FOET cycle se jaana hai` in the chat box. Check the selected landmarks, mode and departure. Fields omitted from a request retain their current form values.

## Ask AeroPace

The app supports short English, Hindi and Hinglish requests for the six Lucknow presets. You can also select custom pins and ask about the current trip. Use the complete request again after a clarification. Chat has no conversation memory.

| Example | Action |
| --- | --- |
| `Walk to FOET from Hazratganj` | Plan a walking trip in the specified direction |
| `गोमती नगर से चारबाग पैदल` | Plan a walking trip and explain the result in Hindi |
| `FOET se Charbagh cycle se 2 ghante baad` | Compare departures beginning two hours from now |
| `Leave at 18:30` or `Arrive by 7 pm` | Change one IST time on the selected trip |
| `Show stations` | Show the Lucknow station overlay |
| `Why this route?` | Explain the selected commute using the engine results |

Use a specific time for vague periods like “evening”. A clock time that has passed rolls forward to the next day unless you specify today. Departures must be within 12 hours. To set both times, use the form. Changing the slider clears the exact time.

### Optional local model

Install [Ollama](https://ollama.com/download), start it and run `ollama pull qwen3:0.6b` once. AeroPace uses [Qwen3 0.6B](https://ollama.com/library/qwen3:0.6b) on loopback port 11434. The weights are separate from this repository. No cloud model is required. To skip inference, set `$env:AEROPACE_OLLAMA="0"` in PowerShell or `export AEROPACE_OLLAMA=0` in Bash before starting the server.

The local classifier receives the request text and skill descriptions. It selects from four allowed skills or asks for clarification. Python validates the selection, extracts places and times, runs the providers and engine, and formats the explanation from computed values. The UI shows whether Qwen3 or the rule fallback handled the query. Unsupported phrasing can still be misclassified. Requests use GET and may appear in local server logs, so avoid private information in chat.

`/api/chat?query=walk` returns a parsed intent. Use `execute=1` to run a skill with the same trip parameters as `/api/plan`. Provide both endpoints and a mode through the text or form. The response carries a plan, station data or a clarification. The plan endpoint accepts `depart_at=YYYY-MM-DDTHH:MM` in IST with a zero departure offset.

## How estimates work

The server requests a regional PM2.5 forecast at the trip midpoint and routes for the selected mode between the endpoints. The Python engine estimates inhaled mass for a trip using

```text
dose (ug) = sum(hourly PM2.5 (ug/m3) x hours travelled in that hour)
            x mode factor x corridor factor x ventilation (m3/hour)
```

At 23:45 IST, a one-hour trip spends 15 minutes in one forecast hour and 45 minutes in the next. At concentrations of 100 and 20 µg/m³, the trip average is 40 µg/m³. With the car assumptions of 0.8 and 0.60 m³/hour, the estimated dose is 19.2 µg.

**Uncertainty.** The engine compares 500 paired draws. Each uses a shared trip multiplier and a multiplier specific to each hour. Both are mean-one log-normal variables with equal shares of the log variance. Options travelling in the same hour share the same simulated conditions. The assumed single-hour coefficients of variation are 22% for car, 25% for auto, 28% for cycling and 26% for walking. These are illustrative settings in [engine.py](engine.py), without empirical calibration. Travel times are fixed. P10–P90 describes the simulated range. The win rate counts strictly lower doses across paired draws. These figures do not establish real-world accuracy.

**Scheduling.** The optional query parameter `arrive_by=YYYY-MM-DDTHH:MM` uses IST. The selected departure, including the current minute and second, is the comparison baseline. The planner minimizes unrounded expected dose across eligible slots and breaks ties by earlier departure. Time savings in dose compare departures on the same path. Route savings compare paths at the same departure. They must not be added. If all arrivals are late, the API returns `best_departure_window: null`. A zero baseline has no percentage change.

| Input | Current behavior and limitations |
| --- | --- |
| Air quality | [CAMS global forecasts via Open-Meteo](https://open-meteo.com/en/docs/air-quality-api) have roughly 45 km grid spacing over Lucknow. Concentration is constant within each hourly bucket. Up to 12 additional hours support longer trips. Options extending past available data are omitted. If any of the next 12 hourly concentrations is missing or invalid, the entire chart uses a labelled demo profile. |
| Routes | [FOSSGIS OSRM](https://routing.openstreetmap.de/about.html) uses separate walking, cycling and driving networks. Auto-rickshaw and two-wheeler journeys use a driving approximation with 10% extra time. Access restrictions may differ. |
| Route comparison | Every path gets the same regional concentration (corridor factor 1). With the same mode and departure, a shorter travel time gives a lower estimated dose when PM2.5 is positive. |
| Stations | The optional OpenAQ v3 overlay displays observations separately from forecasts. Markers labelled D are demo examples. No held-out evaluation has been completed. |
| Time | Forecast slots use India Standard Time (UTC+05:30). Retrieval time records when AeroPace fetched the data, not when CAMS generated the forecast. |

**Network and privacy**  The server runs locally. Planning sends coordinates to the public FOSSGIS OSRM server, which logs requests, and the trip midpoint to Open-Meteo. The browser requests map tiles from OpenStreetMap. [Leaflet 1.9.4](static/leaflet-LICENSE.txt) is served locally.

### Offline demonstration

Open [demo mode](http://127.0.0.1:8000/?demo=1) with the server running to skip external provider calls and map tiles from the first page load. The switch also changes modes during a session. Demo mode uses example PM2.5 data and a distance estimate, without street directions. Chat still works with local Ollama or keyword rules. A missing map library leaves the form, results and station list usable.

Use **Edit coordinates** for manual pins and **Exact time & arrival deadline** for scheduling. On phones, expand **Hourly comparison** for every departure. The station list includes the text shown on map markers. Both server implementations accept `demo=1` on the plan, chat and stations endpoints.

## How to read a route comparison

AeroPace requests paths for the selected mode only. It accepts street endpoints within 150 metres of the pins. The map shows up to two paths. An alternative must differ by at least 30 metres at three of 19 equally spaced samples along the paths. This heuristic may miss small detours. A single route is a valid result. No street path is drawn if the router is down. In that case, a demo estimate uses 1.28 times the straight-line distance. If the router explicitly reports no path, choose different points or a different mode.

The mode table uses the fastest path's distance. Other modes and offline estimates assume 5.5 km/h walking, 16 cycling, 21.8 for auto and 24 by car. Select each mode to request its own path. The public router is for light use. Run one server process to respect its one-request-per-second limit. [Fix the map](https://www.openstreetmap.org/fixthemap) if roads are missing.

## Planner performance and privacy

Both servers can handle overlapping requests. The planner requests the forecast and route concurrently. Identical requests in progress share one provider call. Changing departure time recalculates the trip using the available hourly data.

Each server process holds two bounded caches in memory. A restart clears both.

| Data | Reuse conditions | Maximum age | Entries |
| --- | --- | --- | --- |
| Validated forecast | Same midpoint at provider precision and same IST clock hour | 10 minutes | 128 |
| Street paths | Same ordered endpoints at provider precision and same routing profile | 30 minutes | 64 |

Car and auto share driving paths. The planner applies the auto time adjustment separately for each trip. Forecasts keep their original retrieval time. Demo data, failed requests and station observations stay out of these caches. Public forecast and routing requests can retry once after HTTP 502, 503 or 504 if time remains and the provider gives no `Retry-After` header.

To check reuse, set `AEROPACE_LOG_TIMINGS=1` before starting the server. Plan a live trip and change only the departure offset. Look for `miss` then `hit` for each successful provider and compare the plan's `elapsed_ms`. Timing logs omit URLs, coordinates, chat text and keys. Use `--no-access-log` with Uvicorn to keep query strings out of its separate access log.

## Optional station observations

To use real observations, obtain an [OpenAQ API key](https://docs.openaq.org/using-the-api/api-key). Save `OPENAQ_API_KEY=your_key_here` in a local `.env` file beside `app.py`. Git ignores this file. Only the server reads it. A process environment variable overrides this file, and an empty value disables station requests.

In PowerShell, use `$env:OPENAQ_API_KEY = (Get-Credential -UserName OpenAQ -Message "Enter API key as password").GetNetworkCredential().Password`. In Bash, use `read -rs OPENAQ_API_KEY && export OPENAQ_API_KEY`. Start the server in the same shell and choose **Show stations**.

The server checks up to ten stationary monitors from the first 100 OpenAQ locations within 25 km of central Lucknow. It uses the latest valid PM2.5 measurement from each monitor within the past three hours. The popup identifies the provider reported by OpenAQ. Coverage varies. Without a key, a working provider or recent readings, the overlay uses only labelled demo markers.

The optional mean absolute difference compares observations with CAMS ambient concentrations at each station location for the corresponding IST hour. The comparison excludes missing matches. It is independent of route, mode and departure selection. This snapshot cannot establish forecast accuracy or street-level exposure. The legacy `model_pm25` query parameter is ignored after validation. The stations endpoint now returns `comparison` instead of `validation`.

## Troubleshooting

- If `python` is unavailable on Windows, try `py -3 --version` and use `py -3` in place of `python` for the commands above.
- If the port is busy, stop the previous server or run Uvicorn with `--port 8001` and open the matching URL.
- If the map or controls stay empty, open [the landmarks endpoint](http://127.0.0.1:8000/api/landmarks) to verify the server is responding.
- If a fallback badge appears, the provider request failed or returned unusable data. The app does not read a WAQI token or require a `.env` file.

## Repository guide

| Path | Purpose |
| --- | --- |
| [app.py](app.py) | Built-in HTTP server and optional FastAPI routes for landmarks, planning, chat and stations |
| [data_clients.py](data_clients.py) | Provider requests and fallback selection |
| [provider_runtime.py](provider_runtime.py) | In-memory caches, request spacing, retries and timing logs |
| [engine.py](engine.py) | Dose estimates, mode comparison and departure scoring |
| [commute_agent.py](commute_agent.py) | Local skill selection, language rules and explanations |
| [fallback_lucknow.json](fallback_lucknow.json) | Six landmarks, hourly example profile and four demonstration stations |
| [static/](static/) | HTML, CSS and Leaflet interface |
| [skills/](skills/) | Skill descriptions used for local classification and workflow documentation |
| [tools/validate_skills.py](tools/validate_skills.py) | Skill metadata checks run by GitHub Actions |

## Run the checks

GitHub Actions runs the offline Python suite on Python 3.11 and 3.12 for pushes and pull requests. The first run uses the built-in server alone. A second run exercises both servers and requires at least 85% combined statement and branch coverage across the application and evaluation modules. The tests use local fixtures and loopback HTTP servers. They need no API key or local model.

To reproduce the checks, use a virtual environment and Node.js 22. Run these commands from the repository root. Installing the development dependencies requires internet access.

```sh
python -S -m unittest discover -s tests -t . -v
python -m pip install -r requirements-dev.txt
python -m coverage run -m unittest discover -s tests -t . -v
python -m coverage report
ruff check .
ruff format --check .
python tools/validate_skills.py
node --check static/app.js
node tests/route_render.js
```

Skill validation checks required metadata and rejects empty skill directories. The repository tests also check local README links, the documented chat examples and every skill registered by the agent.

## Request validation

Both servers return HTTP 422 with JSON fields `field` and `detail` for invalid query values. The planner accepts finite latitudes from -90 to 90 and longitudes from -180 to 180. Choose points at least 10 metres apart, a mode of `car`, `auto`, `cycle` or `walk`, and a departure offset of 0 to 11 whole hours. Blank chat queries and negative or non-finite station comparison values are rejected.

## Roadmap

- Collect a prospective dataset with permission and publish paired station error metrics using the [evaluation protocol](docs/evaluation.md).
- Calibrate uncertainty ranges against independent trip observations.
- Evaluate the local model on a larger multilingual set of commute queries.

## Research background

An AQI number describes a place, not a trip. Published studies suggest that mode, time and route all change what a commuter breathes:

- In Vellore (312 trips), PM2.5 exposure was consistently higher on a traffic route than on a residential route, morning traffic-route trips were more polluted than afternoon trips, and pedestrians and cyclists inhaled 4–8 times more per kilometre than motorised commuters ([Manojkumar et al., *Atmospheric Pollution Research*, 2021](https://research.vit.ac.in/publication/commuter-exposure-concentrations-and-inhalation-doses-in-traffic)).
- In New Delhi auto-rickshaws, in-vehicle PM2.5 was about 1.5 times the simultaneous ambient level ([Apte et al., *Atmospheric Environment*, 2011](https://depts.washington.edu/airqual/Marshall_29.pdf)).
- In Indo-Gangetic Plain winters, a shallower boundary layer and weaker winds reduce ventilation roughly fourfold ([Ojha et al., *Scientific Reports*, 2020](https://pmc.ncbi.nlm.nih.gov/articles/PMC7125076)).

These studies motivate the project. They do not validate the current Lucknow estimates.

## License and attribution

AeroPace code is available under the [MIT License](LICENSE). Map data &copy; [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) (ODbL). Routing by [FOSSGIS OSRM](https://routing.openstreetmap.de/about.html). Air quality forecasts from the Copernicus Atmosphere Monitoring Service (CAMS) via [Open-Meteo](https://open-meteo.com/en/docs/air-quality-api).
