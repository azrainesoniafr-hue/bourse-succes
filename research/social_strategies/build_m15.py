"""FTMO M1 bars (backtest-data/m1, 2020-01 to 2026-11-06, server clock) -> M15 npz for the research engine.

Writes research/prop_strategies/data/<SYM>_M15F.npz (git-ignored), one symbol at a time (low memory).
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "backtest-data" / "m1"
DST = ROOT / "research" / "prop_strategies" / "data"
SYMS = ["EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "XAUUSD", "US100", "US500", "EURJPY", "XAGUSD", "USOIL",
        "UKOIL", "US30", "BTCUSD", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD", "AUDJPY"]


def build(sym: str) -> None:
    df = pd.read_csv(SRC / f"{sym}_M1.csv.gz", usecols=[0, 1, 2, 3, 4])
    df.index = pd.to_datetime(df.pop("time"), format="%Y%m%d %H%M%S")
    r = df.resample("15min", label="left", closed="left")
    b = pd.DataFrame({"o": r["open"].first(), "h": r["high"].max(), "l": r["low"].min(), "c": r["close"].last()}).dropna()
    assert (b["h"] >= b[["o", "c"]].max(axis=1) - 1e-9).all() and (b["l"] <= b[["o", "c"]].min(axis=1) + 1e-9).all()
    np.savez(DST / f"{sym}_M15F.npz", t=b.index.values.astype("datetime64[ns]").astype(np.int64),
             o=b["o"].values, h=b["h"].values, l=b["l"].values, c=b["c"].values)
    print(sym, len(b), b.index[0], b.index[-1], flush=True)


if __name__ == "__main__":
    for s in sys.argv[1:] or SYMS:
        build(s)
