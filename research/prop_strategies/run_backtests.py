"""Every strategy x symbol x parameter set over 2012-01 to 2026-10, trades saved for later slicing.

Trades are path independent per parameter set (one position at a time, daily caps), so one full run gives the
trades of any window: in-sample, validation, walk-forward quarters and the final test are cut from it.
Output: data/trades/<strategy>_<symbol>.pkl (column `combo` = index in the grid), results/grids.json.
    python run_backtests.py [--spread 1.5] [--slip 2] [--tag robust] [SYMBOL ...]
"""
import argparse
import json
import multiprocessing as mp
import time
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
SYMBOLS = ["EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "XAUUSD", "US100", "US500"]
KEEP = ["entry_time", "exit_time", "dir", "r", "gross_r", "comm_r", "swap_r", "mae_r", "why"]


def one_symbol(args):
    symbol, spread, slip, tag, only, delay = args
    from engine import Market, run
    from rules import STRATEGIES
    out = HERE / "data" / ("trades" + (f"_{tag}" if tag else ""))
    out.mkdir(parents=True, exist_ok=True)
    m = Market(symbol)
    block = m.news_block()
    t0 = time.time()
    for name, (fn, grid) in STRATEGIES.items():
        if only and name not in only:
            continue
        parts = []
        for ci, p in enumerate(grid):
            sig = fn(m, p)
            sig["block"] = block
            df = run(m, sig, spread_mult=spread, slip_mult=slip, delay=delay)
            if len(df):
                df = df[KEEP].copy()
                df["combo"] = ci
                parts.append(df)
        trades = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=KEEP + ["combo"])
        trades.to_pickle(out / f"{name}_{symbol}.pkl")
        print(f"{symbol} {name}: {len(grid)} sets, {len(trades):,} trades, {time.time() - t0:.0f}s", flush=True)
    return symbol


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("symbols", nargs="*", default=SYMBOLS)
    ap.add_argument("--spread", type=float, default=1.0)
    ap.add_argument("--slip", type=float, default=1.0)
    ap.add_argument("--tag", default="")
    ap.add_argument("--only", nargs="*", default=None)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--delay", type=int, default=0)
    a = ap.parse_args()
    from rules import STRATEGIES
    (HERE / "results").mkdir(exist_ok=True)
    json.dump({k: v[1] for k, v in STRATEGIES.items()}, open(HERE / "results" / "grids.json", "w"), indent=1, default=str)
    jobs = [(s, a.spread, a.slip, a.tag, a.only, a.delay) for s in a.symbols]
    with mp.get_context("spawn").Pool(a.workers, maxtasksperchild=1) as pool:
        for s in pool.imap_unordered(one_symbol, jobs):
            print("done", s, flush=True)


if __name__ == "__main__":
    main()
