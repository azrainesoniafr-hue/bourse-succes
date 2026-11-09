"""HistData tick quotes 2020-01 to 2026-02 to one row per server-clock minute of order-flow proxies.

Spot FX and CFDs have no central tape: no traded volume, no aggressor side. What the quotes give, per minute:
  n      quote updates (tick volume, what MT5 calls volume on these symbols)
  up/dn  mid-price upticks and downticks (tick rule)
  ofi    sum of sign(change of bid) + sign(change of ask): the order-flow imbalance of Cont, Kukanov and Stoikov
         (2014) with every quote size set to 1, since HistData gives no sizes
  path   sum of absolute mid changes, to compare with the net move (efficiency)
  spread mean and max, bid OHLC (to check the clock against the M1 files), mid close
    python ticks.py [SYMBOL ...]   -> data/of_m1_<SYMBOL>.npz
"""
import glob
import sys
import time
import zipfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.append(str(REPO / "research" / "prop_strategies"))
from data_prep import to_server  # noqa: E402

SYMBOLS = {"EURUSD": ("EURUSD", "EURUSD"), "GBPUSD": ("GBPUSD", "GBPUSD"), "USDJPY": ("USDJPY", "USDJPY"),
           "EURJPY": ("EURJPY", "EURJPY"), "GBPJPY": ("GBPJPY", "GBPJPY"), "XAUUSD": ("XAUUSD", "XAUUSD"),
           "XAGUSD": ("XAGUSD", "XAGUSD"), "US100": ("NSXUSD", "US100"), "US500": ("SPXUSD", "US500")}
CHUNK = 2_000_000


def minute_aggregate(key, bid, ask, prev):
    """Per raw-clock minute sums of one chunk; prev = (bid, ask) of the tick before the chunk, or None."""
    mid = (bid + ask) / 2.0
    pb = np.concatenate([[prev[0] if prev else bid[0]], bid[:-1]])
    pa = np.concatenate([[prev[1] if prev else ask[0]], ask[:-1]])
    dmid = mid - (pb + pa) / 2.0
    sb, sa = np.sign(bid - pb), np.sign(ask - pa)
    start = np.flatnonzero(np.r_[True, key[1:] != key[:-1]])
    end = np.r_[start[1:], len(key)] - 1
    red = lambda x: np.add.reduceat(x, start)  # noqa: E731
    spr = ask - bid
    return pd.DataFrame({
        "key": key[start], "n": np.diff(np.r_[start, len(key)]), "up": red((dmid > 0).astype(np.int32)),
        "dn": red((dmid < 0).astype(np.int32)), "ofi": red((sb + sa).astype(np.int32)), "path": red(np.abs(dmid)),
        "spr_sum": red(spr), "spr_max": np.maximum.reduceat(spr, start), "bo": bid[start],
        "bh": np.maximum.reduceat(bid, start), "bl": np.minimum.reduceat(bid, start), "bc": bid[end], "mc": mid[end]})


def one_symbol(name):
    hd, folder = SYMBOLS[name]
    files = sorted(glob.glob(str(REPO / "backtest-data" / folder / f"HISTDATA_COM_ASCII_{hd}_T*.zip")))
    t0, parts, prev, nticks, unsorted = time.time(), [], None, 0, 0
    for f in files:
        with zipfile.ZipFile(f) as z:
            csv = next(n for n in z.namelist() if n.lower().endswith(".csv"))
            for ch in pd.read_csv(z.open(csv), header=None, usecols=[0, 1, 2], names=["t", "bid", "ask"],
                                  dtype={"t": str, "bid": np.float64, "ask": np.float64}, chunksize=CHUNK):
                ts = pd.to_datetime(ch["t"], format="%Y%m%d %H%M%S%f").values.astype("datetime64[ns]").astype(np.int64)
                order = np.argsort(ts, kind="stable")
                unsorted += int((np.diff(ts) < 0).sum())
                ts, bid, ask = ts[order], ch["bid"].to_numpy()[order], ch["ask"].to_numpy()[order]
                ok = (bid > 0) & (ask >= bid)
                ts, bid, ask = ts[ok], bid[ok], ask[ok]
                if len(ts) == 0:
                    continue
                parts.append(minute_aggregate(ts // 60_000_000_000, bid, ask, prev))
                prev, nticks = (bid[-1], ask[-1]), nticks + len(ts)
    df = pd.concat(parts, ignore_index=True)
    g = df.groupby("key", sort=True)   # minutes split between two chunks
    out = g.agg(n=("n", "sum"), up=("up", "sum"), dn=("dn", "sum"), ofi=("ofi", "sum"), path=("path", "sum"),
                spr_sum=("spr_sum", "sum"), spr_max=("spr_max", "max"), bo=("bo", "first"), bh=("bh", "max"),
                bl=("bl", "min"), bc=("bc", "last"), mc=("mc", "last"))
    raw = pd.Series(pd.to_datetime(out.index.to_numpy() * 60_000_000_000))
    t = to_server(raw).values.astype("datetime64[ns]").astype(np.int64)
    keep = np.r_[True, np.diff(t) > 0]   # the autumn hour repeated by the clock change: first copy kept
    o = out.to_numpy()[keep]
    cols = list(out.columns)
    arr = {c: o[:, i].astype(np.int32 if c in ("n", "up", "dn", "ofi") else np.float64) for i, c in enumerate(cols)}
    arr["spr"] = arr.pop("spr_sum") / arr["n"]
    np.savez_compressed(HERE / "data" / f"of_m1_{name}.npz", t=t[keep], **arr)
    return f"{name}: {len(files)} months, {nticks:,} ticks, {keep.sum():,} minutes, unsorted {unsorted}, {time.time() - t0:.0f}s"


def self_check():
    key = np.array([0, 0, 0, 1, 1])
    bid = np.array([1.0, 1.1, 1.0, 1.0, 0.9])
    ask = np.array([1.2, 1.2, 1.3, 1.3, 1.3])
    a = minute_aggregate(key, bid, ask, None)
    # mids 1.1, 1.15, 1.15, 1.15, 1.1: minute 0 one uptick, minute 1 one downtick
    assert list(a["up"]) == [1, 0] and list(a["dn"]) == [0, 1], a
    # ofi: tick 2 bid+ (+1), tick 3 bid- ask+ (0), tick 5 bid- (-1)
    assert list(a["ofi"]) == [1, -1] and list(a["n"]) == [3, 2] and list(a["bc"]) == [1.0, 0.9], a
    b = minute_aggregate(key[3:], bid[3:], ask[3:], (1.0, 1.3))
    assert list(b["ofi"]) == [-1] and list(b["dn"]) == [1], b


if __name__ == "__main__":
    self_check()
    names = sys.argv[1:] or list(SYMBOLS)
    (HERE / "data").mkdir(exist_ok=True)
    with ProcessPoolExecutor(max_workers=2) as pool:
        for msg in pool.map(one_symbol, names):
            print(msg, flush=True)
