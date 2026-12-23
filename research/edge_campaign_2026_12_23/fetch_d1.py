"""FTMO's daily bars of the 47 instruments of costs_family1.json, to data/<SYMBOL>_D1.csv (gitignored). Read only: no
login, no order. Server clock, 2018-01-01 to 2026-12-22 as PLAN_FAMILY1.md says. Prints counts and dates, no price.

Paper reads its bars through the same terminal, and histories read in a row starved it on 2026-12-23. So: one instrument,
a real bar request to the bridge timed after it, a long pause; two slow answers running and the script stops. A file
already there is skipped, so a stopped run resumes.
    Python311 fetch_d1.py
"""
import datetime as dt
import json
import pathlib
import sys
import time
import urllib.request

import MetaTrader5 as mt5

HERE = pathlib.Path(__file__).resolve().parent
OUT = HERE / "data"
START = dt.datetime(2018, 1, 1, tzinfo=dt.timezone.utc)
END = dt.datetime(2026, 12, 22, tzinfo=dt.timezone.utc)   # a daily bar is stamped 00:00: 22 December is the last one
PAUSE = 40
SLOW = 3.0   # seconds; paper gives up at 5 to 10


def bridge_seconds():
    """Time of paper's own request (300 M15 bars), inf when it fails."""
    body = json.dumps({"symbol": "EURUSD", "timeframe": 15, "start_pos": 0, "count": 300}).encode()
    req = urllib.request.Request("http://localhost:5000/mt5/copy_rates_from_pos", body, {"Content-Type": "application/json"})
    t = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return time.monotonic() - t if r.status == 200 and len(r.read()) > 1000 else float("inf")
    except OSError:
        return float("inf")


def day(t):
    return dt.datetime.fromtimestamp(int(t), dt.timezone.utc).strftime("%Y-%m-%d")


def bars(s):
    r, before = None, -1
    for _ in range(5):   # the terminal may still be fetching that history
        r = mt5.copy_rates_range(s, mt5.TIMEFRAME_D1, START, END)
        if r is not None and len(r) == before:
            break
        before = -1 if r is None else len(r)
        time.sleep(3)
    return r


def main():
    if not mt5.initialize():
        sys.exit(f"initialize failed: {mt5.last_error()}")
    OUT.mkdir(exist_ok=True)
    slow = 0
    try:
        for s in json.loads((HERE / "costs_family1.json").read_text()):
            path = OUT / f"{s}_D1.csv"
            if path.exists():
                continue
            shown = mt5.symbol_info(s).visible
            if not shown:
                mt5.symbol_select(s, True)
            try:
                r = bars(s)
            finally:
                if not shown:
                    mt5.symbol_select(s, False)   # Market Watch left as it was
            if r is None or not len(r):
                sys.exit(f"{s}: no bars {mt5.last_error()}")
            lines = [f"{day(b['time'])},{b['open']},{b['high']},{b['low']},{b['close']}" for b in r]
            path.write_text("day,open,high,low,close\n" + "\n".join(lines) + "\n")
            took = bridge_seconds()
            print(dt.datetime.now(dt.timezone.utc).strftime("%H:%M:%S"), s, len(lines), "bars", day(r["time"][0]),
                  day(r["time"][-1]), f"bridge {took:.2f} s", flush=True)
            slow = slow + 1 if took > SLOW else 0
            if slow == 2:
                sys.exit("the bridge is slow twice running: stopped to leave the terminal to paper")
            time.sleep(PAUSE)
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    main()
