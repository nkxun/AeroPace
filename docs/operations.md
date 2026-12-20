# Running and demonstrating AeroPace

Follow the [installation guide](../README.md#run-locally) for Python 3.11 or 3.12. The built-in server has no third-party dependencies. The optional FastAPI environment uses pinned packages. Copy [.env.example](../.env.example) to a new local `.env` only if you need station access. Preserve any existing key. Set other options in your shell.

## HTTP API

Both servers use GET requests and JSON responses. Start at `http://127.0.0.1:8000`. The FastAPI server also provides `/docs`. Invalid application inputs return HTTP 422 with `field` and `detail`. Use URL encoding for chat text and dates.

| Request | Expected result |
| --- | --- |
| `/api/health` | HTTP 200 with status and version. Checks the process only. |
| `/api/landmarks` | Preset names and coordinates by ID |
| `/api/plan?mode=cycle&departure_offset_hr=1&demo=1` | Default trip, data provenance, routes and departure evaluation |
| `/api/chat?query=Walk%20to%20FOET%20from%20Hazratganj&execute=1&demo=1` | Parsed intent and trip result. Omit execute to parse only. |
| `/api/stations?demo=1` | Labelled sample stations with no measured comparison |

For custom trips provide `orig_lat`, `orig_lon`, `dest_lat`, `dest_lon` and `mode` (walk, cycle, car or auto). Use an integer offset from 0 through 11 or an exact `depart_at`. Both `depart_at` and optional `arrive_by` use IST in YYYY-MM-DDTHH:MM form. Check live flags even on successful responses. Demo mode bypasses route, forecast and station providers. Set `AEROPACE_OLLAMA=0` to use rules alone.

## Optional container

```sh
docker build -t aeropace:local .
docker run --rm -p 127.0.0.1:8000:8000 aeropace:local
```

The image runs Uvicorn as a non-root user with one worker. It excludes local keys, data and development environments. Pass `--env-file .env` before the image name if station access is needed. The default container uses rules because a host Ollama instance is outside its loopback interface.

For a hosted demonstration, bind the application to a private interface and put authentication, HTTPS and request limits at a reverse proxy. Disable query-string logging at every layer. Restrict access to API docs and keep secrets in the host's runtime configuration. Probe `/api/health` for liveness. Keep one worker for the process-local router limit. Review provider permissions and arrange dedicated routing and tile capacity before public deployment. This prototype has no built-in accounts or public traffic controls.

## Hackathon rehearsal

- [ ] Start from a clean checkout. Run the [checks](../README.md#run-the-checks) and verify the health endpoint.
- [ ] Enable demo mode. Compare cycling from FOET to Hazratganj. Point out the demo badge and absence of a street path.
- [ ] Change departure time and set a deadline. Explain why a late option cannot win.
- [ ] Try `Hazratganj se FOET cycle se jaana hai`. Confirm the pins reverse. Explain which fields came from the parser and which numbers came from the engine.
- [ ] If connectivity permits, switch to live data. Verify each source badge before presenting results. Show stations and explain the difference between regional predictions and observed values.
- [ ] Return to demo mode if a service fails. Close with the [evaluation limitations](evaluation.md). Keep keys and private coordinates off screen.
