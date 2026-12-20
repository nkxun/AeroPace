"""Opt-in prospective station evaluation. Run from the repo with python -m tools.evaluate."""

import argparse
import asyncio
import json
import math
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from statistics import mean, median

from data_clients import IST, concentration, fetch_stations, openaq_key

ARCHIVE = Path("data/evaluation")
HOUR = timedelta(hours=1)


def hour(value):
    if value.tzinfo is None:
        raise ValueError("Expected timestamp with offset")
    return value.astimezone(IST).replace(minute=0, second=0, microsecond=0)


async def capture(ids, folder=ARCHIVE):
    if not openaq_key():
        raise ValueError("Configure OPENAQ_API_KEY before collecting observations")
    start = hour(datetime.now(IST))
    target = start + 2 * HOUR
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / start.strftime("%Y%m%d-%H.json")
    if path.exists():
        raise ValueError("A snapshot already exists for this IST hour")
    data = await fetch_stations(target=target, station_ids=ids)
    saved = datetime.now(IST)
    if hour(saved) != start:
        raise ValueError("Capture crossed an hour boundary. Retry in the new hour.")
    snapshot = {
        "captured_at": saved.isoformat(),
        "target": target.isoformat(),
        "requested": sorted(ids),
        "source": data["source_label"],
        "stations": [
            row
            for row in data["stations"]
            if data["is_live"] and saved - datetime.fromisoformat(row["observed_at"]) <= 3 * HOUR
        ],
    }
    with path.open("x", encoding="utf8") as out:
        json.dump(snapshot, out, allow_nan=False)
    print(f"{path}  {len(snapshot['stations'])}/{len(ids)} observations  {snapshot['source']}")


def metrics(errors):
    return {
        "n": len(errors),
        "mae": mean(map(abs, errors)) if errors else None,
        "rmse": math.sqrt(mean(e * e for e in errors)) if errors else None,
    }


def report(records):
    observations = {}
    forecasts = {}
    requested = missing = missing_forecasts = 0
    last = None
    for record in sorted(records, key=lambda row: row["captured_at"]):
        saved = datetime.fromisoformat(record["captured_at"])
        target = datetime.fromisoformat(record["target"])
        if hour(saved) == last or target != hour(saved) + 2 * HOUR:
            raise ValueError("Duplicate capture hour or invalid forecast horizon")
        last = hour(saved)
        ids = set(record["requested"])
        requested += len(ids)
        for row in record["stations"]:
            ident = row["location_id"]
            ids.remove(ident)
            observed = datetime.fromisoformat(row["observed_at"])
            if not timedelta() <= saved - observed <= 3 * HOUR:
                raise ValueError("Stale or future observation")
            actual = concentration(row["pm25"])
            # Count a repeated monitor hour once, at its first availability.
            observations.setdefault((ident, hour(observed)), (actual, saved, row["model_pm25"]))
            if row.get("forecast_pm25") is not None:
                forecasts[ident, target] = (concentration(row["forecast_pm25"]), actual, saved)
            else:
                missing_forecasts += 1
        missing += len(ids)

    by_hour = defaultdict(dict)
    for (ident, timestamp), (actual, _, _) in observations.items():
        by_hour[timestamp][ident] = actual
    matched, city = [], []
    for (ident, timestamp), (actual, _, model) in observations.items():
        peers = [v for other, v in by_hour[timestamp].items() if other != ident]
        if peers and model is not None:
            matched.append(concentration(model) - actual)
            city.append(median(peers) - actual)

    predicted, persistence, covered = [], [], []
    residuals = defaultdict(list)
    pending = unmatched = 0
    for (ident, target), (value, baseline, issued) in forecasts.items():
        if (ident, target) not in observations:
            if target > last:
                pending += 1
            else:
                unmatched += 1
            continue
        actual, available, _ = observations[ident, target]
        error = value - actual
        predicted.append(error)
        persistence.append(baseline - actual)
        # Use only errors already observable when this forecast was captured.
        history = [e for seen, e in residuals[ident] if seen <= issued][-100:]
        if len(history) >= 20:
            radius = sorted(history)[math.ceil(0.8 * (len(history) + 1)) - 1]
            covered.append(abs(error) <= radius)
        residuals[ident].append((available, abs(error)))
    return {
        "unit": "ug/m3",
        "requested": requested,
        "missing": missing,
        "missing_fraction": missing / requested if requested else None,
        "unique_station_hours": len(observations),
        "missing_forecast_with_observation": missing_forecasts,
        "same_hour_model": metrics(matched),
        "other_station_median": metrics(city),
        "forecast": metrics(predicted),
        "persistence": metrics(persistence),
        "pending": pending,
        "unmatched": unmatched,
        "station_interval": {
            "target": 0.8,
            "n": len(covered),
            "coverage": mean(covered) if covered else None,
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    collect = commands.add_parser("capture")
    collect.add_argument(
        "--stations", type=int, nargs="+", required=True, help="Permitted OpenAQ location IDs"
    )
    commands.add_parser("report")
    args = parser.parse_args()
    try:
        if args.command == "capture":
            selected = set(args.stations)
            if len(selected) > 10 or min(selected) < 1:
                parser.error("Select one to ten positive station IDs")
            asyncio.run(capture(selected))
        else:
            rows = [json.loads(p.read_text(encoding="utf8")) for p in ARCHIVE.glob("*.json")]
            if not rows:
                parser.error("No captures found in data/evaluation")
            print(json.dumps(report(rows), indent=2, allow_nan=False))
    except (ValueError, OSError, KeyError, TypeError) as exc:
        parser.error(str(exc))
