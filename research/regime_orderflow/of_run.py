"""Every order-flow rule setting on 2020-01 to 2026-02, trades saved with their setting index (combo).
    python of_run.py [--spread 1.5] [--slip 2] [--delay 1] [--tag costs] SYMBOL ...
"""
import argparse
import time

import pandas as pd

import common
import engine
import orderflow as of

KEEP = ["entry_time", "exit_time", "dir", "r", "gross_r", "comm_r", "swap_r", "mae_r", "why"]


def one(name, spread, slip, delay, tag):
    out = common.HERE / "data" / ("of_trades" + (f"_{tag}" if tag else ""))
    out.mkdir(parents=True, exist_ok=True)
    m = common.market(name, of.START, of.END)
    F = of.features(m, name)
    t0 = time.time()
    for fam, (fn, grid) in of.FAMILIES.items():
        parts = []
        for ci, p in enumerate(grid):
            df = engine.run(m, fn(m, F, p), spread_mult=spread, slip_mult=slip, delay=delay)
            if len(df):
                df = df[KEEP].copy()
                df["combo"] = ci
                parts.append(df)
        tr = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=KEEP + ["combo"])
        tr.to_pickle(out / f"{fam}_{name}.pkl")
        print(f"{name} {fam}: {len(grid)} settings, {len(tr):,} trades, {time.time() - t0:.0f}s", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("symbols", nargs="+")
    ap.add_argument("--spread", type=float, default=1.0)
    ap.add_argument("--slip", type=float, default=1.0)
    ap.add_argument("--delay", type=int, default=0)
    ap.add_argument("--tag", default="")
    a = ap.parse_args()
    for s in a.symbols:
        one(s, a.spread, a.slip, a.delay, a.tag)
