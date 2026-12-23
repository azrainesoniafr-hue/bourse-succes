"""FTMO's real costs for a campaign family (read only: no login, no order). Only ask - bid is kept from the ticks, no price
is printed or stored but `ref_price`, the last bid, which turns points into a share of the price.

Spread, last DAYS days of ticks, first tick of each minute: open15 = mean over the first 15 minutes of the server day
(orders go at the daily open), day = median of the whole day. Commission and swaps: FTMO's own table, the one its
"Symbols" page reads (https://ftmo.com/wp-json/ftmo/symbols), saved beforehand. MT5's swap of the day is kept beside it:
it can differ a lot (UK100 long: +3.13 in MT5 on 2026-12-23, -2.73 in the table), probably that day's dividend.

The bridge and paper share this terminal: a pause between symbols, and a stop if the bridge no longer answers.
    Python311 -I measure_costs.py <ftmo_symbols.json> <out.json> <SYMBOL> ...
"""
import datetime as dt
import json
import pathlib
import sys
import time
import urllib.request

import MetaTrader5 as mt5
import numpy as np

DAYS = 14
PAUSE = 8


def bridge_answers():
    try:
        return urllib.request.urlopen("http://localhost:5000/health", timeout=10).status == 200
    except OSError:
        return False


def spreads(s, now):
    tk = mt5.copy_ticks_range(s, now - dt.timedelta(days=DAYS), now, mt5.COPY_TICKS_INFO)
    if tk is None or len(tk) == 0:
        return None
    ok = (tk["ask"] > 0) & (tk["bid"] > 0)
    t, sp = tk["time"].astype(np.int64)[ok], (tk["ask"] - tk["bid"]).astype(float)[ok]
    first = np.r_[True, np.diff(t // 60) != 0]
    t, sp = t[first], sp[first]
    start = np.r_[True, np.diff(t // 86400) != 0]
    opened = t[start][np.cumsum(start) - 1]   # each minute's first tick of its day
    return {"days": int(start.sum()), "open15": float(sp[t - opened < 900].mean()), "day": float(np.median(sp)),
            "ref_price": float(tk["bid"][ok][-1])}


def main(table, out, symbols):
    rows = json.loads(pathlib.Path(table).read_text(encoding="utf-8"))["data"]["symbols"]
    official = {r["code"].replace("/", ""): r for r in rows}
    if not mt5.initialize():
        sys.exit(f"initialize failed: {mt5.last_error()}")
    path = pathlib.Path(out)
    done = json.loads(path.read_text()) if path.exists() else {}
    try:
        now = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=3)
        for s in symbols:
            if s in done:
                continue
            if not bridge_answers():
                sys.exit(f"{s}: the bridge does not answer, stopped to leave the terminal to it")
            shown = mt5.symbol_info(s).visible
            if not shown:
                mt5.symbol_select(s, True)
            try:
                m = spreads(s, now)
            finally:
                if not shown:
                    mt5.symbol_select(s, False)   # Market Watch left as it was
            if m is None:
                print(s, "no ticks", mt5.last_error(), flush=True)
                continue
            i, f = mt5.symbol_info(s), official[s]
            done[s] = {**m, "point": i.point, "contract": i.trade_contract_size, "currency": f["profitCurrency"],
                       "commission": f["commission"], "commission_type": f["commissionType"],
                       "swap_type": f["swapType"], "swap_long": f["swapLong"], "swap_short": f["swapShort"],
                       "mt5_swap_long": i.swap_long, "mt5_swap_short": i.swap_short}
            path.write_text(json.dumps(done, indent=1) + "\n")
            print(s, m, flush=True)
            time.sleep(PAUSE)
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3:])
