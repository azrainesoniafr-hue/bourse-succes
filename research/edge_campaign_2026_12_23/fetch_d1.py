"""FTMO's daily bars of the 47 instruments of costs_family1.json, to data/<SYMBOL>_D1.csv (gitignored). Read only: no
login, no order. Server clock, 2018-01-01 to 2026-12-22 as PLAN_FAMILY1.md says. Prints counts and dates, no price.

Paper reads its bars through the same terminal, and histories read in a row starved it on 2026-12-23. A history never
opened here has to come from FTMO, and MT5 answers nobody else meanwhile: 35 s for SPN35 in one go. So: a year at a time,
newest first, then left alone three times as long; a real bar request to the bridge timed after each instrument; two slow
answers running and the script stops. A file already there is skipped, so a stopped run resumes. FTMO's server drops the
terminal for a moment around its midnight (22:01 UTC on 2026-12-23): offline, MT5 would hand over the part of a history it
holds, so nothing is read or kept then.
    Python311 fetch_d1.py [SYMBOL ...]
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
PAUSE = 20
SLOW = 2.0   # seconds; paper gives up at 5 to 10


def bridge_seconds():
    """Time of paper's own request (300 M15 bars), inf when it fails."""
    body = json.dumps({"symbol": "EURUSD", "timeframe": 15, "start_pos": 0, "count": 300}).encode()
    req = urllib.request.Request("http://127.0.0.1:5000/mt5/copy_rates_from_pos", body, {"Content-Type": "application/json"})
    t = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return time.monotonic() - t if r.status == 200 and len(r.read()) > 1000 else float("inf")
    except OSError:
        return float("inf")


def online(wait=0):
    """Whether the terminal is on FTMO's server, waiting up to `wait` seconds for it."""
    end = time.monotonic() + wait
    while not mt5.terminal_info().connected:
        if time.monotonic() >= end:
            return False
        time.sleep(5)
    return True


def day(t):
    return dt.datetime.fromtimestamp(int(t), dt.timezone.utc).strftime("%Y-%m-%d")


def read(s, start, end):
    """Bars of [start, end], and how long the terminal was held."""
    t = time.monotonic()
    r = mt5.copy_rates_range(s, mt5.TIMEFRAME_D1, start, end)
    took = time.monotonic() - t
    time.sleep(max(0.5, 3 * took))
    return r, took


def bars(s):
    """All the bars, once two whole reads agree, and the longest the terminal was held."""
    longest, before = 0.0, -1
    for y in range(END.year, START.year - 1, -1):
        longest = max(longest, read(s, dt.datetime(y, 1, 1, tzinfo=dt.timezone.utc), min(END, dt.datetime(y, 12, 31, tzinfo=dt.timezone.utc)))[1])
    for _ in range(5):   # the terminal may still be fetching that history
        r, took = read(s, START, END)
        longest = max(longest, took)
        if r is not None and len(r) == before:
            break
        before = -1 if r is None else len(r)
    return r, longest


def main():
    if not mt5.initialize():
        sys.exit(f"initialize failed: {mt5.last_error()}")
    OUT.mkdir(exist_ok=True)
    slow = 0
    try:
        for s in sys.argv[1:] or json.loads((HERE / "costs_family1.json").read_text()):
            path = OUT / f"{s}_D1.csv"
            if path.exists():
                continue
            if not online(600):
                sys.exit(f"{s}: the terminal is offline")
            shown = mt5.symbol_info(s).visible
            if not shown:
                mt5.symbol_select(s, True)
            try:
                r, held = bars(s)
            finally:
                if not shown:
                    mt5.symbol_select(s, False)   # Market Watch left as it was
            if r is None or not len(r) or not online() or day(r["time"][-1]) < "2026-12-21":
                sys.exit(f"{s}: no bars, or not all of them {mt5.last_error()}")
            lines = [f"{day(b['time'])},{b['open']},{b['high']},{b['low']},{b['close']}" for b in r]
            path.write_text("day,open,high,low,close\n" + "\n".join(lines) + "\n")
            took = bridge_seconds()
            print(dt.datetime.now(dt.timezone.utc).strftime("%H:%M:%S"), s, len(lines), "bars", day(r["time"][0]),
                  day(r["time"][-1]), f"held {held:.1f} s, bridge {took:.2f} s", flush=True)
            slow = slow + 1 if took > SLOW else 0
            if slow == 2:
                sys.exit("the bridge is slow twice running: stopped to leave the terminal to paper")
            time.sleep(PAUSE)
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    main()
