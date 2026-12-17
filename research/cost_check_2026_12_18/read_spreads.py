"""Read-only: FTMO's real spread by server hour, from the running MT5 terminal (no login, no order).

1. ticks of the last 28 days: the spread of the first tick of each minute (what an entry at a bar open pays),
   mean and median by server hour;
2. M1 bars 2020-2026: MT5's per-bar spread (the bar's lowest), mean by server hour and year;
3. the account's deals: commission per lot and side, by symbol.
Writes ticks_by_hour.json, bars_by_hour.json, commissions.json next to this file.
    Python311 -I read_spreads.py
"""
import datetime as dt
import json
import pathlib
import sys

import MetaTrader5 as mt5
import numpy as np

OUT = pathlib.Path(__file__).resolve().parent
SYMBOLS = ["EURUSD", "GBPUSD", "USDJPY", "EURJPY", "GBPJPY", "XAUUSD", "XAGUSD", "US30.cash", "US100.cash", "AUDUSD",
           "NZDUSD", "US500.cash", "USDCAD", "USDCHF", "AUDJPY", "BTCUSD", "USOIL.cash", "UKOIL.cash"]


def by_hour(t, v, how):
    h = (t // 3600) % 24
    return [float(how(v[h == k])) if (h == k).any() else None for k in range(24)]


def main():
    if not mt5.initialize():
        sys.exit(f"initialize failed: {mt5.last_error()}")
    try:
        info = mt5.account_info()
        print("account", info.server, "trade_mode", info.trade_mode, flush=True)
        now = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=3)
        ticks_out, bars_out = {}, {}
        for s in SYMBOLS:
            mt5.symbol_select(s, True)
            point = mt5.symbol_info(s).point
            tk = mt5.copy_ticks_range(s, now - dt.timedelta(days=28), now, mt5.COPY_TICKS_INFO)
            if tk is None or len(tk) == 0:
                print(s, "no ticks", mt5.last_error(), flush=True)
            else:
                t, sp = tk["time"].astype(np.int64), (tk["ask"] - tk["bid"]).astype(float)
                ok = (tk["ask"] > 0) & (tk["bid"] > 0)
                t, sp = t[ok], sp[ok]
                minute = t // 60
                first = np.r_[True, minute[1:] != minute[:-1]]
                ticks_out[s] = {"point": point, "ticks": int(len(t)), "minutes": int(first.sum()),
                                "from": int(t[0]), "to": int(t[-1]),
                                "mean": by_hour(t[first], sp[first], np.mean),
                                "median": by_hour(t[first], sp[first], np.median),
                                "all_ticks_mean": by_hour(t, sp, np.mean)}
                print(s, len(t), "ticks", flush=True)
            years = {}
            for y in range(2020, 2027):
                r = mt5.copy_rates_range(s, mt5.TIMEFRAME_M1, dt.datetime(y, 1, 1), dt.datetime(y + 1, 1, 1))
                if r is not None and len(r):
                    years[y] = {"bars": int(len(r)), "mean": by_hour(r["time"].astype(np.int64), r["spread"] * point, np.mean)}
            bars_out[s] = years
            print(s, "bars", sum(v["bars"] for v in years.values()), flush=True)
        deals = mt5.history_deals_get(dt.datetime(2025, 1, 1), now) or ()
        com = {}
        for d in deals:
            if d.symbol and d.volume > 0 and d.entry in (0, 1):
                c = com.setdefault(d.symbol, {"deals": 0, "lots": 0.0, "commission": 0.0, "prices": []})
                c["deals"] += 1
                c["lots"] += d.volume
                c["commission"] += d.commission
                c["prices"].append(d.price)
        for c in com.values():
            c["per_lot_side"] = c["commission"] / c["lots"]
            c["mean_price"] = float(np.mean(c.pop("prices")))
        json.dump(ticks_out, open(OUT / "ticks_by_hour.json", "w"), indent=1)
        json.dump(bars_out, open(OUT / "bars_by_hour.json", "w"))
        json.dump(com, open(OUT / "commissions.json", "w"), indent=1)
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    main()
