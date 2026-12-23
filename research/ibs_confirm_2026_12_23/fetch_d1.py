"""FTMO's daily bars from the running MT5 terminal to data/<SYMBOL>_D1.csv (gitignored). Read only: no login, no order.
Server clock, up to 2026-12-22, the last day closed when PLAN.md was written. Prints counts and dates, no price.
    Python311 -I fetch_d1.py GER40.cash UK100.cash ...
"""
import datetime as dt
import pathlib
import sys
import time

import MetaTrader5 as mt5

OUT = pathlib.Path(__file__).resolve().parent / "data"
START = dt.datetime(2015, 1, 1, tzinfo=dt.timezone.utc)
END = dt.datetime(2026, 12, 22, tzinfo=dt.timezone.utc)   # a daily bar is stamped 00:00: 22 December is the last one


def day(t):
    return dt.datetime.fromtimestamp(int(t), dt.timezone.utc).strftime("%Y-%m-%d")


def main(symbols):
    if not mt5.initialize():
        sys.exit(f"initialize failed: {mt5.last_error()}")
    OUT.mkdir(exist_ok=True)
    try:
        for s in symbols:
            r, before = None, -1
            for _ in range(5):   # the terminal may still be fetching that history
                r = mt5.copy_rates_range(s, mt5.TIMEFRAME_D1, START, END)
                if r is not None and len(r) == before:
                    break
                before = -1 if r is None else len(r)
                time.sleep(2)
            if r is None or not len(r):
                sys.exit(f"{s}: no bars {mt5.last_error()}")
            lines = [f"{day(b['time'])},{b['open']},{b['high']},{b['low']},{b['close']}" for b in r]
            (OUT / f"{s}_D1.csv").write_text("day,open,high,low,close\n" + "\n".join(lines) + "\n")
            print(s, len(lines), "bars", day(r["time"][0]), day(r["time"][-1]), flush=True)
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    main(sys.argv[1:])
