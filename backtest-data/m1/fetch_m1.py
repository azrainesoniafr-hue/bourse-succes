"""FTMO's own M1 bars for the 18 live symbols, from the running MT5 terminal: every backtest timeframe is built from them.

Why: 13 strategies need M5, and the 9 symbols without HistData had only FTMO's M15. MT5 served at most 100 000 bars
("Max bars in chart", about 70 days of M1); the owner set it to Unlimited on 2026-11-28 and asked for FTMO's bars on
every symbol, the 9 HistData ones included. Dukascopy, then HistData, were tried first (commits 428cab3, 219ab79).
Period: 2020-01-01, or FTMO's first bar if later, to 2026-11-06, the eve of the forward test.

Run from the project root with the Python that has MetaTrader5 (AppData/Local/Programs/Python/Python311):
    python -I backtest-data/m1/fetch_m1.py mt5        raw/<SYM>/FTMO_M1.csv.gz (gitignored), read only
    python -I backtest-data/m1/fetch_m1.py convert    <SYM>_M1.csv.gz for the symbols that pass, agreement.json

Agreement rule, written before any file was downloaded (for Dukascopy, kept since). On the M15 bars both have, in units
of the median FTMO M15 range (high - low), a symbol is kept only if all three hold:
    1. the M1 bars give at least 90 % of FTMO's M15 bars over the period they cover;
    2. the median |close difference| is at most 0.10;
    3. the 95th percentile of |close difference| is at most 0.50.
On FTMO's own M1 this checks the read: no hole, no clock shift (one hour either way must agree less).
"""
import datetime as dt
import json
import pathlib
import sys
import time

import numpy as np
import pandas as pd

HERE = pathlib.Path(__file__).resolve().parent
FTMO = HERE.parent / "ftmo"
RAW = HERE / "raw"
FIRST_YEAR = 2020
LAST_DAY = pd.Timestamp("2026-11-07")   # exclusive, server clock
NAMES = {"EURUSD": "EURUSD", "GBPUSD": "GBPUSD", "USDJPY": "USDJPY", "EURJPY": "EURJPY", "GBPJPY": "GBPJPY",
         "XAUUSD": "XAUUSD", "XAGUSD": "XAGUSD", "US30": "US30.cash", "US100": "US100.cash", "AUDUSD": "AUDUSD",
         "NZDUSD": "NZDUSD", "US500": "US500.cash", "USDCAD": "USDCAD", "USDCHF": "USDCHF", "AUDJPY": "AUDJPY",
         "BTCUSD": "BTCUSD", "USOIL": "USOIL.cash", "UKOIL": "UKOIL.cash"}   # file name (loader alias) -> MT5 name
RULE = {"min_coverage": 0.90, "max_median": 0.10, "max_p95": 0.50}


def ftmo_m15(sym: str) -> pd.DataFrame:
    df = pd.read_csv(FTMO / f"{sym}_M15MT5.csv")
    df.index = pd.to_datetime(df["time"], format="%Y%m%d %H%M%S")
    return df[["open", "high", "low", "close"]]


def mt5(symbols: list) -> None:
    """initialize() with no login attaches to the terminal already running; shutdown() closes only this connection.
    Bar times are the server clock, as in every FTMO file. Year by year, each read again until its count stops
    growing: the terminal may still be fetching that history from FTMO's server."""
    import MetaTrader5 as mt

    if not mt.initialize():
        sys.exit(f"MT5 attach failed: {mt.last_error()}")
    try:
        for sym in symbols or NAMES:
            name, chunks = NAMES[sym], []
            mt.symbol_select(name, True)
            for year in range(FIRST_YEAR, LAST_DAY.year + 1):
                start = dt.datetime(year, 1, 1, tzinfo=dt.timezone.utc)
                end = min(dt.datetime(year + 1, 1, 1, tzinfo=dt.timezone.utc), LAST_DAY.tz_localize("UTC").to_pydatetime())
                rates, before = None, -1
                for _ in range(5):
                    rates = mt.copy_rates_range(name, mt.TIMEFRAME_M1, start, end)
                    count = 0 if rates is None else len(rates)
                    if count == before:
                        break
                    before = count
                    time.sleep(2)
                if rates is not None and len(rates):
                    chunks.append(rates)
            bars = np.concatenate(chunks)
            bars = bars[np.unique(bars["time"], return_index=True)[1]]
            t = pd.to_datetime(bars["time"], unit="s")
            out = RAW / sym / "FTMO_M1.csv.gz"
            out.parent.mkdir(parents=True, exist_ok=True)
            pd.DataFrame({"time": t.strftime("%Y%m%d %H%M%S"), "open": bars["open"], "high": bars["high"],
                          "low": bars["low"], "close": bars["close"], "volume": bars["tick_volume"]}
                         ).to_csv(out, index=False, compression="gzip")
            print(sym, f"{len(bars)} bars, {t[0]} to {t[-1]}", flush=True)
    finally:
        mt.shutdown()


def m1_bars(sym: str) -> pd.DataFrame:
    df = pd.read_csv(RAW / sym / "FTMO_M1.csv.gz")
    df.index = pd.to_datetime(df.pop("time"), format="%Y%m%d %H%M%S")
    return df[df.index < LAST_DAY]


def clean(sym: str, m1: pd.DataFrame) -> tuple:
    """FTMO's older M1 history holds bars that are not minutes, or another product (audit of 2026-11-28). Dropped:
    - every day with fewer than 60 bars: before 2021-09-14 US100, US500 and UKOIL hold one daily bar a day;
    - a lone bar at 00:00 with no bar in the 5 minutes after it: the day's bar stored as a minute (gold and silver
      every day of 2020 to 2021-01-21). A forex rollover spike at 00:00 is followed by more minutes: it stays;
    - BTCUSD before its first Saturday with 1 000 bars (2021-09): a weekday CFD with a daily break and odd
      minutes at midnight, not the 24/7 one live trades.
    Returns the kept bars and how many each rule dropped."""
    day = m1.index.normalize()
    thin = day.map(day.value_counts()).to_numpy() < 60
    m1 = m1[~thin]
    after = np.r_[np.diff(m1.index.to_numpy()).astype("timedelta64[m]").astype(np.int64), 10 ** 6]
    lone = (m1.index.hour == 0) & (m1.index.minute == 0) & (after >= 5)
    m1 = m1[~lone]
    before_24_7 = 0
    if sym == "BTCUSD":
        counts = m1.index.normalize().value_counts()
        full_saturdays = counts[(counts.index.dayofweek == 5) & (counts >= 1000)].index
        if len(full_saturdays):
            before_24_7 = int((m1.index < full_saturdays.min()).sum())
            m1 = m1[m1.index >= full_saturdays.min()]
    return m1, {"thin_days": int(thin.sum()), "lone_midnight": int(lone.sum()), "btc_before_24_7": before_24_7}


def check_clean() -> None:
    """A day of one daily bar goes, a lone 00:00 bar goes, a 00:00 spike followed by minutes stays; BTCUSD starts at
    its first full Saturday."""
    t = pd.DatetimeIndex(["2020-01-02 00:00", "2020-01-03 00:00"])     # a daily bar alone, then a lone midnight bar
    t = t.append(pd.date_range("2020-01-03 01:05", periods=100, freq="1min"))
    t = t.append(pd.date_range("2020-01-06 00:00", periods=100, freq="1min"))   # a rollover minute, then more
    df = pd.DataFrame({"open": 1.0, "high": 1.1, "low": 0.9, "close": 1.0}, index=t)
    kept, n = clean("EURUSD", df)
    assert n == {"thin_days": 1, "lone_midnight": 1, "btc_before_24_7": 0} and len(kept) == 200
    assert pd.Timestamp("2020-01-06 00:00") in kept.index and pd.Timestamp("2020-01-03 00:00") not in kept.index
    weekdays = pd.date_range("2021-09-06", periods=5 * 1440, freq="1min")                  # Monday to Friday
    saturday = pd.date_range("2021-09-11", periods=1440, freq="1min")
    kept, n = clean("BTCUSD", pd.DataFrame({"open": 1.0, "high": 1.1, "low": 0.9, "close": 1.0},
                                           index=weekdays.append(saturday)))
    assert kept.index[0] == pd.Timestamp("2021-09-11") and n["btc_before_24_7"] == 5 * 1440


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
    check_clean()
    path = HERE / "agreement.json"
    report = {**(json.loads(path.read_text()) if path.exists() else {}), "rule": RULE}
    for sym in symbols or NAMES:
        ftmo, (m1, dropped) = ftmo_m15(sym), clean(sym, m1_bars(sym))
        check = agreement(m1, ftmo)
        clock = {h: agreement(m1, ftmo, h)["median"] for h in (-1, 1)}
        keep = (check["coverage"] >= RULE["min_coverage"] and check["median"] <= RULE["max_median"]
                and check["p95"] <= RULE["max_p95"] and min(clock.values()) > check["median"])
        report[sym] = {**check, "source": "FTMO MT5", "dropped": dropped,
                       "clock_minus_1h": clock[-1], "clock_plus_1h": clock[1],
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
    {"mt5": mt5, "convert": convert}[sys.argv[1]](sys.argv[2:])
