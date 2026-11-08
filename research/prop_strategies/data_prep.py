"""M1 HistData 2012-2026 to M15 bars on the server clock, one symbol at a time, plus the spread by server hour.

Clock: file + 7 h is Athens wall clock, the server is New York + 7 h (same as
backend/strategy_validation/data_loader._histdata_to_server, checked on 174 weeks of broker bars).
Spread per hour, in price units: the larger of the bot's base spread and the mean FTMO spread measured at that
server hour on MT5 bars of 2025-10 to 2026-11 (M15, or H1 when no M15 was saved). US500 has no MT5 file: the
bot's flat figure. Output: data/<SYMBOL>_M15.npz, data/spread_by_hour.json, results/data_quality.csv.
"""
import glob
import json
import sys
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.append(str(REPO / "backend"))
from backtesting.engine import SYMBOL_EXECUTION  # noqa: E402

OLD = Path(r"C:/Users/sasha/AppData/Local/Temp/claude/85b0c4070d23a682/b803d053-596b-4b80-ab97-d5bf61913aa3/scratchpad")
SYMBOLS = {  # research name: (HistData name, backtest-data folder, engine symbol, MT5 file)
    "EURUSD": ("EURUSD", "EURUSD", "EURUSD", "EURUSD_M15"),
    "GBPUSD": ("GBPUSD", "GBPUSD", "GBPUSD", "GBPUSD_M15"),
    "USDJPY": ("USDJPY", "USDJPY", "USDJPY", "USDJPY_H1"),
    "GBPJPY": ("GBPJPY", "GBPJPY", "GBPJPY", "GBPJPY_H1"),
    "XAUUSD": ("XAUUSD", "XAUUSD", "XAUUSD", "XAUUSD_M15"),
    "US100": ("NSXUSD", "US100", "US100.cash", "US100.cash_M15"),
    "US500": ("SPXUSD", "US500", "US500.cash", None),
}
POINT = {"EURUSD": 1e-5, "GBPUSD": 1e-5, "USDJPY": 1e-3, "GBPJPY": 1e-3, "XAUUSD": 1e-2, "US100": 1e-2, "US500": 1e-2}


def to_server(stamps: pd.Series) -> pd.DatetimeIndex:
    wall = pd.DatetimeIndex(stamps + pd.Timedelta(hours=7))
    utc = wall.tz_localize("Europe/Athens", ambiguous=np.zeros(len(wall), dtype=bool), nonexistent="shift_forward")
    return utc.tz_convert("America/New_York").tz_localize(None) + pd.Timedelta(hours=7)


def load_m1(hd: str, folder: str) -> pd.DataFrame:
    files = sorted(glob.glob(str(OLD / "hd_old" / hd / f"HISTDATA_COM_ASCII_{hd}_M1*.zip")))
    files += sorted(glob.glob(str(REPO / "backtest-data" / folder / f"HISTDATA_COM_ASCII_{hd}_M1*.zip")))
    parts = []
    for f in files:
        with zipfile.ZipFile(f) as z:
            name = next(n for n in z.namelist() if n.lower().endswith(".csv"))
            parts.append(pd.read_csv(z.open(name), sep=";", header=None, usecols=[0, 1, 2, 3, 4],
                                     names=["t", "o", "h", "l", "c"], dtype={"t": str}))
    df = pd.concat(parts, ignore_index=True)
    df.index = to_server(pd.to_datetime(df.pop("t"), format="%Y%m%d %H%M%S"))
    return df[~df.index.duplicated()].sort_index()


def m15(df: pd.DataFrame) -> pd.DataFrame:
    r = df.resample("15min", label="left", closed="left")
    out = pd.DataFrame({"o": r["o"].first(), "h": r["h"].max(), "l": r["l"].min(), "c": r["c"].last(),
                        "n": r["c"].count()})
    return out[out["n"] > 0]


def spread_profile(name: str) -> list:
    _, _, eng, mt5 = SYMBOLS[name]
    spec = SYMBOL_EXECUTION[eng]
    base = spec["spread_pips"] * spec["pip_size"]
    if mt5 is None:
        return [base] * 24
    d = pd.DataFrame(json.load(open(OLD / "mt5data" / f"{mt5}.json")))
    hour = pd.to_datetime(d["time"], unit="s").dt.hour  # MT5 stamps are server time
    mean = (d["spread"] * POINT[name]).groupby(hour).mean()
    return [float(max(base, mean.get(h, base))) for h in range(24)]


def self_check():
    s = pd.Series(pd.to_datetime(["2024-07-15 09:00:00", "2024-01-15 09:00:00"]))
    got = to_server(s)
    # File 09:00 = Athens 16:00 = 13:00 UTC in summer (New York 09:00, server 16:00); winter: 14:00 UTC, NY 09:00.
    assert list(got) == [pd.Timestamp("2024-07-15 16:00"), pd.Timestamp("2024-01-15 16:00")], got
    toy = pd.DataFrame({"o": [1, 2, 3], "h": [1, 5, 3], "l": [1, 0, 3], "c": [1, 2, 4]},
                       index=pd.DatetimeIndex(["2024-01-02 10:00", "2024-01-02 10:14", "2024-01-02 10:15"]))
    bars = m15(toy)
    assert bars.iloc[0].tolist() == [1, 5, 0, 2, 2] and bars.iloc[1].tolist() == [3, 3, 3, 4, 1], bars
    print("data_prep checks ok")


def main(names):
    (HERE / "data").mkdir(exist_ok=True)
    quality, spreads = [], {}
    for name in names:
        hd, folder, eng, _ = SYMBOLS[name]
        bars = m15(load_m1(hd, folder))
        np.savez_compressed(HERE / "data" / f"{name}_M15.npz", t=bars.index.values.astype("datetime64[ns]").astype(np.int64),
                            o=bars["o"].to_numpy(), h=bars["h"].to_numpy(), l=bars["l"].to_numpy(), c=bars["c"].to_numpy())
        days = pd.Series(bars.index.normalize()).drop_duplicates()
        wk = pd.bdate_range(days.iloc[0], days.iloc[-1])
        missing = wk.difference(pd.DatetimeIndex(days))
        for y, g in bars.groupby(bars.index.year):
            quality.append({"symbol": name, "year": y, "bars": len(g),
                            "weekdays_missing": int(sum(1 for d in missing if d.year == y)),
                            "first": str(g.index[0]), "last": str(g.index[-1])})
        spreads[name] = spread_profile(name)
        print(f"{name}: {len(bars):,} M15 bars, {bars.index[0]} to {bars.index[-1]}, weekdays without bars {len(missing)}", flush=True)
        del bars
    old = json.load(open(HERE / "data" / "spread_by_hour.json")) if (HERE / "data" / "spread_by_hour.json").exists() else {}
    old.update(spreads)
    json.dump(old, open(HERE / "data" / "spread_by_hour.json", "w"), indent=1)
    q = pd.DataFrame(quality)
    path = HERE / "results" / "data_quality.csv"
    if path.exists():
        prev = pd.read_csv(path)
        q = pd.concat([prev[~prev["symbol"].isin(names)], q])
    q.to_csv(path, index=False)


if __name__ == "__main__":
    if "--check" in sys.argv:
        self_check()
    else:
        main([a for a in sys.argv[1:]] or list(SYMBOLS))
