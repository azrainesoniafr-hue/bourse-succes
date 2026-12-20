"""FRED macro series for research, cached in backtest-data/macro/ (owner, 2026-12-19). Not imported by the bot.

Run on the host with the OpenBB env (C:/Users/sasha/openbb-env, kept apart from the backend image and trading-env):
    C:/Users/sasha/openbb-env/Scripts/python.exe backend/data/fetch_macro_openbb.py

Values come from OpenBB's FRED provider. OpenBB drops FRED's real-time fields (openbb_fred/models/series.py), so
the publication dates come from ALFRED (FRED's own API, same key): each observation keeps its FIRST published value
and the date it was first published, never the period it covers. Backtests read only these files (no network).

available_at (server clock = New York + 7 h, the bars' clock):
- CPIAUCSL, PAYEMS: 08:30 New York on the release day (BLS releases at 08:30 ET).
- daily series: 00:00 New York the day after the release day (FRED gives dates, not times).
- release day = max(ALFRED's first realtime_start, observation date): a few VIXCLS vintages are stamped earlier
  than the day they cover.
"""
import csv
import json
import os
import ssl
import sys
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import truststore

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "backtest-data" / "macro"
START = "2019-01-01"  # one year before the bars, for 252-day windows
SERIES = ["DGS10", "DGS2", "T10Y2Y", "DTWEXBGS", "VIXCLS", "CPIAUCSL", "PAYEMS", "DFF", "DFII10"]  # DFII10: 2026-12-20
RELEASED_0830 = {"CPIAUCSL", "PAYEMS"}
SERVER_AHEAD_OF_NY = timedelta(hours=7)
CTX = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)  # Avast intercepts TLS: trust the Windows store


def api_key() -> str:
    key = os.environ.get("FRED_API_KEY")
    if not key and (ROOT / ".env").exists():
        key = next((l.split("=", 1)[1].strip() for l in (ROOT / ".env").read_text().splitlines()
                    if l.startswith("FRED_API_KEY=")), None)
    if not key:
        sys.exit("FRED_API_KEY missing (root .env or environment)")
    return key


def latest_values(symbol: str, key: str) -> dict:
    """Current values through OpenBB: {observation date: value}."""
    from openbb import obb
    obb.user.credentials.fred_api_key = key
    df = obb.fred.economy.fred_series(symbol=symbol, start_date=START, provider="fred").to_df()
    return {d.isoformat() if hasattr(d, "isoformat") else str(d)[:10]: float(v)
            for d, v in df[symbol].dropna().items()}


def first_releases(symbol: str, key: str) -> dict:
    """ALFRED: {observation date: (first release date, first value)}."""
    rows, offset = [], 0
    while True:
        q = urllib.parse.urlencode({"series_id": symbol, "api_key": key, "file_type": "json",
                                    "observation_start": START, "realtime_start": START,
                                    "realtime_end": "9999-12-31", "limit": 100000, "offset": offset})
        with urllib.request.urlopen("https://api.stlouisfed.org/fred/series/observations?" + q, context=CTX, timeout=60) as r:
            page = json.load(r)
        rows += page["observations"]
        offset += len(page["observations"])
        if offset >= page["count"] or not page["observations"]:
            break
    first = {}
    for o in rows:
        if o["value"] != "." and (o["date"] not in first or o["realtime_start"] < first[o["date"]][0]):
            first[o["date"]] = (o["realtime_start"], float(o["value"]))
    return first


def available_at(symbol: str, observation: str, release: str) -> datetime:
    day = max(date.fromisoformat(release), date.fromisoformat(observation))
    if symbol in RELEASED_0830:
        ny = datetime(day.year, day.month, day.day, 8, 30)
    else:
        ny = datetime(day.year, day.month, day.day) + timedelta(days=1)
    return ny + SERVER_AHEAD_OF_NY


def check(symbol: str, rows: list) -> None:
    """No value usable before the period it covers is over."""
    for obs, _, avail, _, _ in rows:
        o = date.fromisoformat(obs)
        period_end = (date(o.year + o.month // 12, o.month % 12 + 1, 1) if symbol in RELEASED_0830
                      else o + timedelta(days=1))
        assert avail.date() >= period_end, (symbol, obs, avail)


def main() -> None:
    key = api_key()
    OUT.mkdir(parents=True, exist_ok=True)
    manifest = {"fetched_at": datetime.now(timezone.utc).isoformat(), "start": START, "series": {}}
    for s in SERIES:
        latest, first = latest_values(s, key), first_releases(s, key)
        rows = sorted((obs, rel, available_at(s, obs, rel), val, latest.get(obs)) for obs, (rel, val) in first.items())
        check(s, rows)
        with open(OUT / f"{s}.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["observation_date", "first_release_date", "available_at_server", "first_value", "latest_value"])
            for obs, rel, avail, val, last in rows:
                w.writerow([obs, rel, avail.strftime("%Y-%m-%dT%H:%M:%S"), val, "" if last is None else last])
        lags = sorted((date.fromisoformat(r[1]) - date.fromisoformat(r[0])).days for r in rows)
        manifest["series"][s] = {"rows": len(rows), "first": rows[0][0], "last": rows[-1][0],
                                 "median_release_lag_days": lags[len(lags) // 2], "openbb_rows": len(latest)}
        print(s, manifest["series"][s])
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=1))


if __name__ == "__main__":
    main()
