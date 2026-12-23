"""FTMO's real costs on the 7 indices, from the running MT5 terminal (read only: no login, no order). Run before
PLAN.md was written: only ask - bid is kept, no price is printed or stored.

Ticks of the last 28 days, first tick of each minute (what an entry at a bar's open pays):
- open15: mean spread over the first 15 minutes of each server day the index trades (the rule buys the day's open);
- first: median spread of the day's very first tick;
- day: median spread over the whole day.
Swap: today's points a night for a long, and the triple day. Commission: MT5's Python API does not give it.
    Python311 -I measure_costs.py
"""
import datetime as dt
import json
import pathlib
import sys

import MetaTrader5 as mt5
import numpy as np

OUT = pathlib.Path(__file__).resolve().parent
SYMBOLS = ["GER40.cash", "UK100.cash", "FRA40.cash", "EU50.cash", "JP225.cash", "AUS200.cash", "HK50.cash"]
KNOWN = ["US30.cash", "US100.cash", "US500.cash"]   # already measured on 2026-12-18: the check of this reader


def main():
    if not mt5.initialize():
        sys.exit(f"initialize failed: {mt5.last_error()}")
    out = {}
    try:
        now = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=3)
        for s in SYMBOLS + KNOWN:
            shown = mt5.symbol_info(s).visible
            if not shown:
                mt5.symbol_select(s, True)
            try:
                tk = mt5.copy_ticks_range(s, now - dt.timedelta(days=28), now, mt5.COPY_TICKS_INFO)
            finally:
                if not shown:
                    mt5.symbol_select(s, False)   # Market Watch left as it was
            if tk is None or len(tk) == 0:
                print(s, "no ticks", mt5.last_error(), flush=True)
                continue
            ok = (tk["ask"] > 0) & (tk["bid"] > 0)
            t, sp = tk["time"].astype(np.int64)[ok], (tk["ask"] - tk["bid"]).astype(float)[ok]
            first = np.r_[True, np.diff(t // 60) != 0]
            t, sp = t[first], sp[first]
            day = t // 86400
            start = np.r_[True, np.diff(day) != 0]
            opened = t[start][np.cumsum(start) - 1]   # each minute's first tick of its day
            i = mt5.symbol_info(s)
            out[s] = {"days": int(start.sum()), "minutes": int(len(t)),
                      "open15": round(float(sp[t - opened < 900].mean()), 4),
                      "first": round(float(np.median(sp[start])), 4), "day": round(float(np.median(sp)), 4),
                      "swap_long_points": round(i.swap_long * i.point, 4), "triple_day": i.swap_rollover3days,
                      "opens_at": sorted({f"{int(x % 86400) // 3600:02d}:{int(x % 3600) // 60:02d}" for x in t[start]})[:6]}
            print(s, out[s], flush=True)
    finally:
        mt5.shutdown()
    (OUT / "costs.json").write_text(json.dumps(out, indent=1) + "\n")


if __name__ == "__main__":
    main()
