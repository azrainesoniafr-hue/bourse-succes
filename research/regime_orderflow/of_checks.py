"""Checks of the tick features before use.

1. Clock and prices: the tick bid rebuilt per minute against the HistData M1 file (same source, same clock).
2. Coverage: minutes with quotes per month, against minutes with an M1 bar.
3. Broker: HistData quote count per M15 bar against the FTMO terminal's tick_volume (MT5 M15 bars saved
   2025-10 to 2026-11), on the overlap to 2026-02. The broker file gives no direction, only activity: the
   upticks/downticks split cannot be checked (the "MT5" tick CSV in backtest-data is HistData converted).
    python of_checks.py [SYMBOL ...]  -> results/of_checks.csv, of_coverage.csv
"""
import json
import sys

import numpy as np
import pandas as pd
from scipy import stats

import common
import data_prep

RES = common.HERE / "results"
MT5 = {"EURUSD": "EURUSD_M15", "GBPUSD": "GBPUSD_M15", "XAUUSD": "XAUUSD_M15", "US100": "US100.cash_M15"}


def load_of(name):
    z = np.load(common.HERE / "data" / f"of_m1_{name}.npz")
    df = pd.DataFrame({k: z[k] for k in z.files if k != "t"}, index=pd.to_datetime(z["t"]))
    return df


def main(names):
    RES.mkdir(exist_ok=True)
    rows, cov = [], []
    for name in names:
        hd, folder, _, _ = data_prep.SYMBOLS[name] if name in data_prep.SYMBOLS else (name, name, None, None)
        of = load_of(name)
        m1 = data_prep.load_m1(hd, folder)
        m1 = m1[(m1.index >= of.index[0]) & (m1.index <= of.index[-1])]
        both = of.index.intersection(m1.index)
        point = data_prep.POINT.get(name, 1e-3)
        dc = (of.loc[both, "bc"] - m1.loc[both, "c"]).abs() / point
        dh = (of.loc[both, "bh"] - m1.loc[both, "h"]).abs() / point
        row = {"symbol": name, "tick_minutes": len(of), "m1_minutes": len(m1), "common": len(both),
               "m1_without_ticks": len(m1.index.difference(of.index)), "ticks_without_m1": len(of.index.difference(m1.index)),
               "close_equal_share": float((dc < 0.5).mean()), "close_within_2pt": float((dc <= 2).mean()),
               "high_equal_share": float((dh < 0.5).mean())}
        # best clock shift, in minutes, between the two sources (0 expected)
        s = of["bc"].reindex(m1.index)
        best = {}
        for k in (-60, -1, 0, 1, 60):
            best[k] = float(((of["bc"].shift(k, freq="min").reindex(m1.index) - m1["c"]).abs() / point < 0.5).mean())
        row["shift_match"] = json.dumps(best)
        del s
        mon = pd.DataFrame({"ticks": of.groupby(of.index.to_period("M")).size(),
                            "m1": m1.groupby(m1.index.to_period("M")).size()}).fillna(0)
        mon["coverage"] = mon["ticks"] / mon["m1"]
        mon["symbol"] = name
        cov.append(mon.reset_index(names="month"))
        if name in MT5:
            d = pd.DataFrame(json.load(open(data_prep.OLD / "mt5data" / f"{MT5[name]}.json")))
            d.index = pd.to_datetime(d["time"], unit="s")
            q = of["n"].resample("15min").sum()
            j = d.index.intersection(q.index[q > 0])
            j = j[j < pd.Timestamp("2026-02-28")]
            a, b = q.loc[j].to_numpy(), d.loc[j, "tick_volume"].to_numpy()
            row["broker_bars"] = len(j)
            row["broker_spearman_raw"] = float(stats.spearmanr(a, b)[0]) if len(j) > 50 else np.nan
            # activity relative to the time of day, as rvol uses it
            slot = j.hour * 4 + j.minute // 15
            ra = a / pd.Series(a).groupby(slot).transform("median").to_numpy()
            rb = b / pd.Series(b).groupby(slot).transform("median").to_numpy()
            row["broker_spearman_rel"] = float(stats.spearmanr(ra, rb)[0]) if len(j) > 50 else np.nan
            row["broker_over_histdata"] = float(np.median(b / np.maximum(a, 1)))
        rows.append(row)
        print(row, flush=True)
    out = pd.DataFrame(rows)
    prev = RES / "of_checks.csv"
    if prev.exists():
        old = pd.read_csv(prev)
        out = pd.concat([old[~old["symbol"].isin(names)], out])
    out.to_csv(prev, index=False)
    c = pd.concat(cov)
    pc = RES / "of_coverage.csv"
    if pc.exists():
        old = pd.read_csv(pc)
        c = pd.concat([old[~old["symbol"].isin(names)], c.astype({"month": str})])
    c.to_csv(pc, index=False)
    low = c[c["coverage"] < 0.9]
    print("months under 90 % coverage:\n", low.to_string())


if __name__ == "__main__":
    main(sys.argv[1:] or ["EURUSD"])
