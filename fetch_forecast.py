#!/usr/bin/env python3
"""Fetch a forecast from MET Norway and save the first timeseries entry to a file.

Runs once by default. With --auto it keeps running and fetches new data every --interval
minutes (default 5) until it is stopped (Ctrl+C, or "Stopp Auto Vær" in BandyTools)."""

import argparse
import json
import os
import sys
import time

import requests

URL = "https://api.met.no/weatherapi/locationforecast/2.0/compact.json"
PARAMS = {"altitude": 0, "lat": 59.7643, "lon": 10.0739}   # default location, used when no --lat/--lon is given

# MET Norway requires an identifying User-Agent (ideally with contact info).
HEADERS = {"User-Agent": "my-weather-script/1.0 (metdata@aknutsen.org)"}

# The file the SPX weather template reads. WEATHER_OUTPUT_FILE overrides it (in Docker e.g.
# /spx/templates/NBF/Data/first_timeseries_entry.json).
OUTPUT_FILE = (os.environ.get("WEATHER_OUTPUT_FILE", "").strip()
               or r"D:\docker\SPX\ASSETS\templates\NBF\Data\first_timeseries_entry.json")

DEFAULT_INTERVAL_MINUTES = 5.0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lat", type=float, help="Latitude (default: the location in PARAMS)")
    parser.add_argument("--lon", type=float, help="Longitude (default: the location in PARAMS)")
    parser.add_argument("--auto", action="store_true",
                        help="Keep running and fetch new data every --interval minutes "
                             "(default: fetch once and exit)")
    parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL_MINUTES,
                        help="Minutes between fetches with --auto (default: %(default)s)")
    args = parser.parse_args()
    if (args.lat is None) != (args.lon is None):
        parser.error("--lat and --lon must be given together")
    if args.lat is not None and not (-90 <= args.lat <= 90 and -180 <= args.lon <= 180):
        parser.error("--lat must be between -90 and 90, and --lon between -180 and 180")
    if args.interval <= 0:
        parser.error("--interval must be greater than 0")
    return args


def fetch_once(params: dict) -> bool:
    """Fetch the forecast and write the first timeseries entry. Returns True on success."""
    try:
        response = requests.get(URL, params=params, headers=HEADERS, timeout=10)
        response.raise_for_status()
        data = response.json()
    except requests.RequestException as e:
        print(f"Request failed: {e}", file=sys.stderr)
        return False
    except ValueError as e:
        print(f"Invalid JSON in response: {e}", file=sys.stderr)
        return False

    try:
        first_entry = data["properties"]["timeseries"][0]
    except (KeyError, IndexError, TypeError):
        print("Could not find properties.timeseries[0] in the response.", file=sys.stderr)
        return False

    # Write to a temporary file and swap it in, so the template never reads a half-written file
    tmp_file = OUTPUT_FILE + ".tmp"
    try:
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(first_entry, f, indent=2, ensure_ascii=False)
        os.replace(tmp_file, OUTPUT_FILE)
    except OSError as e:
        print(f"Could not write {OUTPUT_FILE}: {e}", file=sys.stderr)
        return False

    print(f"Saved first timeseries entry ({first_entry.get('time')}) for "
          f"lat={params['lat']}, lon={params['lon']} to {OUTPUT_FILE}", flush=True)
    return True


def main() -> int:
    args = parse_args()
    params = dict(PARAMS)
    if args.lat is not None:
        params["lat"], params["lon"] = args.lat, args.lon

    if not args.auto:
        return 0 if fetch_once(params) else 1

    # Auto mode: a failed fetch is reported and retried at the next interval
    print(f"Auto mode: fetching every {args.interval:g} minute(s). Stop with Ctrl+C.", flush=True)
    try:
        while True:
            fetch_once(params)
            time.sleep(args.interval * 60)
    except KeyboardInterrupt:
        print("Auto mode stopped.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
