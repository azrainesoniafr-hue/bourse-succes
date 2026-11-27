"""Dukascopy M1 bid candles for the 9 live symbols HistData lacks, on the MT5 server clock, checked against FTMO's M15.

Why: the terminal keeps about 70 days of M1, so the 13 strategies that need M5 had no data on these symbols.
Owner's approval: 2026-11-27. Source: datafeed.dukascopy.com, one LZMA file of 1 440 minute candles per UTC day.
Period: each symbol's FTMO M15 period (backtest-data/ftmo), to 2026-11-06, the eve of the forward test.

Run from the project root with -I (downloaded bytes are parsed as numbers only, never executed):
    python -I backtest-data/dukascopy/fetch_m1.py probe      one day per symbol
    python -I backtest-data/dukascopy/fetch_m1.py fetch [SYM...]    every day, cached in raw/ (gitignored), stops at 400 MB
    python -I backtest-data/dukascopy/fetch_m1.py convert [SYM...]  <SYM>_M1.csv.gz for the symbols that agree, agreement.json

Agreement rule, written before any file was downloaded. On the M15 bars both feeds have, in units of the median
FTMO M15 range (high - low), a symbol is kept only if all three hold:
    1. Dukascopy has at least 90 % of FTMO's M15 bars over the period it covers;
    2. the median |close difference| is at most 0.10;
    3. the 95th percentile of |close difference| is at most 0.50.
A symbol that fails gets no csv: its M5 strategies keep reporting no data rather than mixing two feeds that disagree.
The clock is checked too: shifting Dukascopy by one hour either way must make the closes agree less.
"""
import datetime as dt
import json
import lzma
import pathlib
import sys
import time
import urllib.error
import urllib.request

import numpy as np
import pandas as pd

HERE = pathlib.Path(__file__).resolve().parent
FTMO = HERE.parent / "ftmo"
RAW = HERE / "raw"
LAST_DAY = dt.date(2026, 11, 6)
MAX_BYTES = 400 * 1024 * 1024
PAUSE = 3.0  # s between two requests, doubled after each refusal
URL = "https://datafeed.dukascopy.com/datafeed/{inst}/{y:04d}/{m:02d}/{d:02d}/BID_candles_min_1.bi5"  # month from 0
INSTRUMENTS = {"AUDUSD": "AUDUSD", "NZDUSD": "NZDUSD", "USDCAD": "USDCAD", "USDCHF": "USDCHF", "AUDJPY": "AUDJPY",
               "BTCUSD": "BTCUSD", "US30": "USA30IDXUSD", "USOIL": "LIGHTCMDUSD", "UKOIL": "BRENTCMDUSD"}
WEEKEND_TRADING = {"BTCUSD"}
RULE = {"min_coverage": 0.90, "max_median": 0.10, "max_p95": 0.50}
RECORD = np.dtype([("t", ">i4"), ("o", ">i4"), ("c", ">i4"), ("l", ">i4"), ("h", ">i4"), ("v", ">f4")])


def ftmo_m15(sym: str) -> pd.DataFrame:
    df = pd.read_csv(FTMO / f"{sym}_M15MT5.csv")
    df.index = pd.to_datetime(df["time"], format="%Y%m%d %H%M%S")
    return df[["open", "high", "low", "close"]]


def days(sym: str) -> list:
    first = ftmo_m15(sym).index[0].date()
    out = [first + dt.timedelta(n) for n in range((LAST_DAY - first).days + 1)]
    return out if sym in WEEKEND_TRADING else [d for d in out if d.weekday() != 5]


def raw_path(sym: str, day: dt.date) -> pathlib.Path:
    return RAW / sym / f"{day.isoformat()}.bi5"


def fetch_one(sym: str, day: dt.date) -> int:
    """Bytes stored; an empty file marks a day the feed has no data for (404 or empty body)."""
    path = raw_path(sym, day)
    if path.exists():
        return path.stat().st_size
    url = URL.format(inst=INSTRUMENTS[sym], y=day.year, m=day.month - 1, d=day.day)
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (data client)"})
    for attempt in range(3):  # the feed answers 503 or not at all when asked too fast
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                body = response.read()
            break
        except urllib.error.HTTPError as e:
            if e.code == 404:
                body = b""
                break
            if attempt == 2:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt == 2:
                raise
        time.sleep(2 ** attempt)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    tmp.write_bytes(body)
    tmp.replace(path)
    return len(body)


def decode(sym: str, day: dt.date) -> np.ndarray:
    body = raw_path(sym, day).read_bytes()
    if not body:
        return np.empty(0, RECORD)
    rec = np.frombuffer(lzma.decompress(body), RECORD)
    # The field order (open, close, low, high) is checked on every file, not assumed.
    assert (rec["h"] >= np.maximum.reduce([rec["o"], rec["c"], rec["l"]])).all(), (sym, day, "high is not field 5")
    assert (rec["l"] <= np.minimum(rec["o"], rec["c"])).all(), (sym, day, "low is not field 4")
    return rec


def to_server(utc: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """UTC to the MT5 server clock, New York + 7 h (naive), as the validation's loader labels bars."""
    return utc.tz_convert("America/New_York").tz_localize(None) + pd.Timedelta(hours=7)


def m1_bars(sym: str) -> pd.DataFrame:
    frames = []
    for day in days(sym):
        rec = decode(sym, day)
        if len(rec):
            start = pd.Timestamp(day, tz="UTC")
            frames.append(pd.DataFrame({"t": start + pd.to_timedelta(rec["t"].astype(np.int64), unit="s"),
                                        "open": rec["o"], "high": rec["h"], "low": rec["l"], "close": rec["c"],
                                        "volume": rec["v"].astype(float)}))
    df = pd.concat(frames, ignore_index=True)
    df = df[df["volume"] > 0]  # minutes without a tick are flat copies of the last close
    df.index = to_server(pd.DatetimeIndex(df.pop("t")))
    assert df.index.is_monotonic_increasing and not df.index.duplicated().any()
    return df


def scale(raw: pd.DataFrame, ftmo: pd.DataFrame) -> float:
    """Dukascopy stores prices as integers: the power of ten that puts them on FTMO's level."""
    ratio = float(np.median(raw["close"])) / float(np.median(ftmo["close"]))
    power = round(np.log10(ratio))
    assert abs(ratio / 10 ** power - 1) < 0.10, (ratio, power)
    return 10.0 ** power


def agreement(m1: pd.DataFrame, ftmo: pd.DataFrame, shift_hours: int = 0) -> dict:
    duka = m1.copy()
    duka.index = duka.index + pd.Timedelta(hours=shift_hours)
    m15 = duka.resample("15min", closed="left", label="left").agg({"close": "last"}).dropna()
    span = ftmo[(ftmo.index >= m15.index[0]) & (ftmo.index <= m15.index[-1])]
    common = span.join(m15, how="inner", rsuffix="_d")
    unit = float(np.median(span["high"] - span["low"]))
    gap = (common["close"] - common["close_d"]).abs() / unit
    return {"coverage": round(len(common) / len(span), 4), "median": round(float(gap.median()), 4),
            "p95": round(float(gap.quantile(0.95)), 4), "bars": len(common), "unit": unit}


def probe() -> None:
    for sym in INSTRUMENTS:
        day = next(d for d in reversed(days(sym)) if d.weekday() < 5 and d <= dt.date(2026, 11, 4))
        size = fetch_one(sym, day)
        rec = decode(sym, day)
        ftmo = ftmo_m15(sym)
        last = ftmo[ftmo.index.date == day]["close"]
        print(sym, day, f"{size} bytes, {len(rec)} candles, {int((rec['v'] > 0).sum())} with ticks, "
                        f"median close {np.median(rec['c']) if len(rec) else None}, FTMO {last.median() if len(last) else None}")


def fetch(symbols: list) -> None:
    """One request at a time. The feed stops answering this address for about 25 min when asked faster than it likes
    (2026-11-27: after about 25 files at 2 in parallel, then at one every 0.5 s): after 5 refusals in a row this waits
    30 min and doubles the pause. Passes repeat until no file is missing, or 400 MB are stored."""
    pause, refusals = PAUSE, 0
    total = sum(f.stat().st_size for f in RAW.rglob("*.bi5"))
    for attempt in range(8):
        jobs = [(sym, day) for sym in symbols or INSTRUMENTS for day in days(sym) if not raw_path(sym, day).exists()]
        print(f"pass {attempt + 1}: {len(jobs)} files left, {pause:g} s between requests, {total / 1e6:.1f} MB", flush=True)
        if not jobs:
            return
        streak = 0
        for done, (sym, day) in enumerate(jobs, 1):
            try:
                total += fetch_one(sym, day)
                streak = 0
            except Exception as e:  # left out of raw/: the next pass retries it
                streak += 1
                if streak == 5:
                    refusals += 1
                    print(f"{time.strftime('%H:%M')} {sym} {day}: refused 5 times in a row ({e!r}), waiting 30 min", flush=True)
                    time.sleep(1800)
                    pause, streak = min(pause * 2, 16), 0
            time.sleep(pause)
            if done % 1000 == 0:
                print(f"{time.strftime('%H:%M')} {done}/{len(jobs)} ({sym}), {total / 1e6:.1f} MB", flush=True)
            if total > MAX_BYTES:
                sys.exit("400 MB reached: stopping")
    sys.exit(f"gave up after 8 passes, {refusals} refusals")


def convert(symbols: list) -> None:
    path = HERE / "agreement.json"
    report = {**(json.loads(path.read_text()) if path.exists() else {}), "rule": RULE}
    for sym in symbols or INSTRUMENTS:
        ftmo = ftmo_m15(sym)
        m1 = m1_bars(sym)
        unit = scale(m1, ftmo)
        for col in ("open", "high", "low", "close"):
            m1[col] = m1[col] / unit
        check = agreement(m1, ftmo)
        clock = {h: agreement(m1, ftmo, h)["median"] for h in (-1, 1)}
        keep = (check["coverage"] >= RULE["min_coverage"] and check["median"] <= RULE["max_median"]
                and check["p95"] <= RULE["max_p95"])
        report[sym] = {**check, "scale": unit, "clock_minus_1h": clock[-1], "clock_plus_1h": clock[1],
                       "minutes": len(m1), "first": str(m1.index[0]), "last": str(m1.index[-1]), "kept": keep}
        out = HERE / f"{sym}_M1.csv.gz"
        if keep:
            frame = pd.DataFrame({"time": m1.index.strftime("%Y%m%d %H%M%S"), **{c: m1[c] for c in m1.columns}})
            part = out.with_name(out.name + ".part")   # the validation never reads a half-written file
            frame.to_csv(part, index=False, compression="gzip")
            part.replace(out)
        elif out.exists():
            out.unlink()
        print(sym, report[sym], flush=True)
    path.write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    {"probe": probe, "fetch": fetch, "convert": convert}[sys.argv[1]](*([sys.argv[2:]] if sys.argv[1] != "probe" else []))
