"""M1 bars for the FTMO symbols the validation reads from FTMO's M15, kept only where they agree with it.

Why: the terminal keeps about 70 days of M1, so the 13 strategies that need M5 had no data on these symbols.
Owner's approval: 2026-11-27, Dukascopy first, then histdata.com the same day (Dukascopy's feed refused this
address after about 10 files every 30 min). HistData has no BTCUSD and no US30 and its oil disagrees, so on
2026-11-28 the owner raised MT5's "Max bars in chart" (it capped M1 at 100 000 bars, about 70 days) and FTMO's own
M1 for BTCUSD, US30, USOIL and UKOIL is read through the bridge, read only. A FTMO file wins over HistData.
Period: each symbol's FTMO M15 period (backtest-data/ftmo), to 2026-11-06, the eve of the forward test.
Files are read by the validation loader's own HistData reader (_load_from_zips), so the clock is the one the 9
HistData symbols already use.

Run from the project root with -I (the zip files are parsed as numbers only, never executed):
    python -I backtest-data/m1/fetch_m1.py fetch      HistData zips in raw/<SYM>/ (gitignored)
    python -I backtest-data/m1/fetch_m1.py bridge     FTMO M1 in raw/<SYM>/FTMO_M1.csv.gz, from the MT5 bridge
    python -I backtest-data/m1/fetch_m1.py convert    <SYM>_M1.csv.gz for the symbols that agree, agreement.json

Agreement rule, written before any file was downloaded. On the M15 bars both feeds have, in units of the median
FTMO M15 range (high - low), a symbol is kept only if all three hold:
    1. the M1 bars give at least 90 % of FTMO's M15 bars over the period they cover;
    2. the median |close difference| is at most 0.10;
    3. the 95th percentile of |close difference| is at most 0.50.
A symbol that fails gets no csv: its M5 strategies keep reporting no data rather than mixing two feeds that disagree.
The clock is checked too: shifting the M1 bars by one hour either way must make the closes agree less.
"""
import importlib.util
import json
import pathlib
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import numpy as np
import pandas as pd

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent
FTMO = HERE.parent / "ftmo"
RAW = HERE / "raw"
LAST_DAY = pd.Timestamp("2026-11-07")   # exclusive, server clock
PAGE = "https://www.histdata.com/download-free-forex-historical-data/?/ascii/1-minute-bar-quotes/{pair}/{period}"
GET = "https://www.histdata.com/get.php"
INSTRUMENTS = {"AUDUSD": "AUDUSD", "NZDUSD": "NZDUSD", "USDCAD": "USDCAD", "USDCHF": "USDCHF", "AUDJPY": "AUDJPY",
               "USOIL": "WTIUSD", "UKOIL": "BCOUSD"}
BRIDGE = "http://localhost:5000/mt5/copy_rates_from_pos"
FTMO_ONLY = {"BTCUSD": "BTCUSD", "US30": "US30.cash", "USOIL": "USOIL.cash", "UKOIL": "UKOIL.cash"}
RULE = {"min_coverage": 0.90, "max_median": 0.10, "max_p95": 0.50}
HEADERS = {"User-Agent": "Mozilla/5.0 (data client)"}


def ftmo_m15(sym: str) -> pd.DataFrame:
    df = pd.read_csv(FTMO / f"{sym}_M15MT5.csv")
    df.index = pd.to_datetime(df["time"], format="%Y%m%d %H%M%S")
    return df[["open", "high", "low", "close"]]


def periods(sym: str) -> list:
    """Whole years up to 2025, then the months of 2026 (HistData splits the current year by month)."""
    first = ftmo_m15(sym).index[0].year
    return [str(y) for y in range(first, 2026)] + [f"2026/{m}" for m in range(1, 12)]


def fetch_one(sym: str, period: str) -> int:
    pair = INSTRUMENTS[sym]
    year, _, month = period.partition("/")   # 2026/3 -> 202603, as HistData names its files
    path = RAW / sym / f"HISTDATA_COM_ASCII_{pair}_M1{year}{f'{int(month):02d}' if month else ''}.zip"
    if path.exists():
        return path.stat().st_size
    page_url = PAGE.format(pair=pair, period=period)
    with urllib.request.urlopen(urllib.request.Request(page_url, headers=HEADERS), timeout=60) as r:
        page = r.read().decode("utf-8", "replace")
    form = dict(re.findall(r'<input type="hidden" name="(\w+)" id="\w+" value="([^"]*)"', page))
    if form.get("fxpair") != pair or "tk" not in form:
        raise RuntimeError(f"no download form on {page_url}")
    data = urllib.parse.urlencode({k: form[k] for k in ("tk", "date", "datemonth", "platform", "timeframe", "fxpair")})
    request = urllib.request.Request(GET, data=data.encode(), headers={**HEADERS, "Referer": page_url})
    with urllib.request.urlopen(request, timeout=120) as r:
        body = r.read()
    if body[:2] != b"PK":
        raise RuntimeError(f"not a zip for {sym} {period}: {body[:80]!r}")
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    part.write_bytes(body)
    part.replace(path)
    return len(body)


def fetch(symbols: list) -> None:
    total, failed = 0, []
    for sym in symbols or INSTRUMENTS:
        for period in periods(sym):
            try:
                total += fetch_one(sym, period)
            except Exception as e:   # left out of raw/: a rerun retries it
                failed.append((sym, period, repr(e)))
            time.sleep(2)
        print(f"{sym}: {total / 1e6:.1f} MB so far, {len(failed)} failed", flush=True)
    for row in failed:
        print("failed", *row, flush=True)
    if failed:
        sys.exit(1)


def bridge(symbols: list) -> None:
    """FTMO's M1 bars, newest first in pages of 5 000 (the bridge's cap), until the FTMO M15 period is covered or the
    terminal has nothing older. Times are the server clock, as in the FTMO M15 files. Read only."""
    for sym in symbols or FTMO_ONLY:
        start, pages = ftmo_m15(sym).index[0], []
        while True:
            body = json.dumps({"symbol": FTMO_ONLY[sym], "timeframe": 1, "start_pos": 5000 * len(pages), "count": 5000})
            request = urllib.request.Request(BRIDGE, data=body.encode(), headers={"Content-Type": "application/json"})
            for attempt in range(6):   # the bridge sometimes drops a request after about 20 s (2026-11-28)
                try:
                    with urllib.request.urlopen(request, timeout=120) as r:
                        rates = json.loads(r.read())["rates"]
                    break
                except urllib.error.HTTPError:   # past the oldest bar the terminal holds
                    rates = []
                    break
                except (ConnectionError, urllib.error.URLError, TimeoutError):
                    if attempt == 5:
                        raise
                    time.sleep(3)
            if not rates:
                break
            pages.append(pd.DataFrame(rates))
            if pd.to_datetime(rates[0]["time"], unit="s") <= start:
                break
            time.sleep(0.2)
        # A bar formed during the read shifts the pages by one: overlaps only, dropped here.
        df = pd.concat(pages).drop_duplicates("time").sort_values("time")
        t = pd.to_datetime(df["time"], unit="s")
        out = RAW / sym / "FTMO_M1.csv.gz"
        out.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame({"time": t.dt.strftime("%Y%m%d %H%M%S"), "open": df["open"], "high": df["high"], "low": df["low"],
                      "close": df["close"], "volume": df["tick_volume"]}).to_csv(out, index=False, compression="gzip")
        print(sym, f"{len(df)} bars, {t.iloc[0]} to {t.iloc[-1]}, FTMO M15 from {start}", flush=True)


def loader():
    """The validation's data_loader module itself, without importing the package around it."""
    spec = importlib.util.spec_from_file_location("data_loader", ROOT / "backend" / "strategy_validation" / "data_loader.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.CSVDataLoader()


def m1_bars(sym: str) -> pd.DataFrame:
    ftmo = RAW / sym / "FTMO_M1.csv.gz"
    if ftmo.exists():
        df = pd.read_csv(ftmo)
        df.index = pd.to_datetime(df.pop("time"), format="%Y%m%d %H%M%S")
    else:
        df = loader()._load_from_zips(str(RAW / sym), INSTRUMENTS[sym])
        df.index = df.index.tz_localize(None)   # server clock, as the FTMO files are labelled
    return df[df.index < LAST_DAY]


def agreement(m1: pd.DataFrame, ftmo: pd.DataFrame, shift_hours: int = 0) -> dict:
    bars = m1.copy()
    bars.index = bars.index + pd.Timedelta(hours=shift_hours)
    m15 = bars.resample("15min", closed="left", label="left").agg({"close": "last"}).dropna()
    span = ftmo[(ftmo.index >= m15.index[0]) & (ftmo.index <= m15.index[-1])]
    common = span.join(m15, how="inner", rsuffix="_m1")
    unit = float(np.median(span["high"] - span["low"]))
    gap = (common["close"] - common["close_m1"]).abs() / unit
    return {"coverage": round(len(common) / len(span), 4), "median": round(float(gap.median()), 4),
            "p95": round(float(gap.quantile(0.95)), 4), "bars": len(common), "unit": unit}


def convert(symbols: list) -> None:
    path = HERE / "agreement.json"
    report = {**(json.loads(path.read_text()) if path.exists() else {}), "rule": RULE}
    for sym in symbols or {**INSTRUMENTS, **FTMO_ONLY}:
        ftmo, m1 = ftmo_m15(sym), m1_bars(sym)
        check = agreement(m1, ftmo)
        clock = {h: agreement(m1, ftmo, h)["median"] for h in (-1, 1)}
        keep = (check["coverage"] >= RULE["min_coverage"] and check["median"] <= RULE["max_median"]
                and check["p95"] <= RULE["max_p95"])
        report[sym] = {**check, "clock_minus_1h": clock[-1], "clock_plus_1h": clock[1], "minutes": len(m1),
                       "first": str(m1.index[0]), "last": str(m1.index[-1]), "kept": keep}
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
    {"fetch": fetch, "bridge": bridge, "convert": convert}[sys.argv[1]](sys.argv[2:])
