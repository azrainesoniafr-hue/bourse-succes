"""OF6: gradient boosting on the order-flow features, retrained every quarter on all earlier data.

Label of bar i, one per side: from the next open (long pays the spread), +1.5 ATR reached before -1 ATR
within 16 bars, stop first when both are in one bar. Model per side, fixed settings (nothing tuned).
Training for the quarter starting at T: bars before T - 1 day (labels end 4 h after their bar at most).
Predictions exist from 2021-01 (2020 only trains). Trades: probability >= threshold and above the other
side's, stop 1 ATR and target 1.5 ATR from the fill, out after 16 bars, as the label.
    python of_ml.py [--spread 1.5] [--slip 2] [--delay 1] [--tag costs] SYMBOL ...
"""
import argparse
import time

import numpy as np
import pandas as pd
from numba import njit
from sklearn.ensemble import HistGradientBoostingClassifier

import common
import engine
import orderflow as of
from of_run import KEEP

THRESHOLDS = [0.55, 0.60, 0.65]
FIRST_TEST = pd.Timestamp("2021-01-01")


@njit(cache=True)
def labels(o, h, l, spread, slip, a, up_k, dn_k, horizon):
    n = len(o)
    lo = np.full(n, -1, np.int8)
    sh = np.full(n, -1, np.int8)
    half = slip / 2.0
    for i in range(n - horizon - 1):
        if not np.isfinite(a[i]) or a[i] <= 0:
            continue
        e = o[i + 1] + spread[i + 1] + half
        tp, sl = e + up_k * a[i], e - dn_k * a[i]
        res = 0
        for j in range(i + 1, i + 1 + horizon):
            if l[j] <= sl:
                break
            if h[j] >= tp:
                res = 1
                break
        lo[i] = res
        e = o[i + 1] - half
        tp, sl = e - up_k * a[i], e + dn_k * a[i]
        res = 0
        for j in range(i + 1, i + 1 + horizon):
            if h[j] + spread[j] >= sl:
                break
            if l[j] + spread[j] <= tp:
                res = 1
                break
        sh[i] = res
    return lo, sh


def design(m, F, name):
    a = F["atr"]
    s = lambda x, k: np.r_[np.full(k, np.nan), x[:-k]] if k else x  # noqa: E731
    own = (m.c - m.o) / a
    cq = pd.Series(F["q"]).groupby(m.day_id).cumsum().to_numpy()
    reg = common.label(m.t, common.regimes(common.market(name)))
    trend = reg["trend"].map({"bull": 1.0, "bear": -1.0, "transition": 0.0}).to_numpy()
    vol = reg["vol"].map({"high": 1.0, "low": 0.0}).to_numpy()
    atr_rel = a / pd.Series(a).rolling(960, min_periods=200).median().shift(1).to_numpy()
    with np.errstate(invalid="ignore", divide="ignore"):
        cols = {f"ofi_ratio_{k}": s(F["ofi_ratio"], k) for k in range(4)}
        cols.update({f"tick_ratio_{k}": s(F["tick_ratio"], k) for k in range(4)})
        cols.update({f"own_{k}": s(own, k) for k in range(4)})
        cols.update({"log_rvol_0": np.log(F["rvol"]), "log_rvol_1": s(np.log(F["rvol"]), 1), "eff": F["eff"],
                     "cvd_ofi_norm": F["cvd_ofi"] / cq, "cvd_tick_norm": F["cvd_tick"] / cq,
                     "vwap_dist": (m.c - F["vwap"]) / a,
                     "ret4": (m.c - s(m.c, 4)) / a, "ret16": (m.c - s(m.c, 16)) / a, "ret96": (m.c - s(m.c, 96)) / a,
                     "slot": (m.hour * 4 + m.minute // 15).astype(float), "weekday": m.weekday.astype(float),
                     "atr_rel": atr_rel, "trend": trend, "vol_regime": vol})
    return pd.DataFrame(cols)


def predict(name):
    m = common.market(name, of.START, of.END)
    F = of.features(m, name)
    X = design(m, F, name)
    lo, sh = labels(m.o, m.h, m.l, m.spread, m.slip, F["atr"], 1.5, 1.0, 16)
    usable = (F["mins"] >= 5) & ~of.base_block(m, F) & np.isfinite(F["atr"])
    p_long, p_short = np.full(m.n, np.nan), np.full(m.n, np.nan)
    q = FIRST_TEST
    t0 = time.time()
    while q < of.END:
        q_end = q + pd.DateOffset(months=3)
        train = usable & (m.t < q - pd.Timedelta(days=1)) & (lo >= 0)
        test = (m.t >= q) & (m.t < q_end)
        for y, out in ((lo, p_long), (sh, p_short)):
            clf = HistGradientBoostingClassifier(max_iter=200, learning_rate=0.05, max_leaf_nodes=31, min_samples_leaf=500,
                                                 l2_regularization=1.0, early_stopping=False, random_state=0)
            clf.fit(X[train], y[train])
            out[test] = clf.predict_proba(X[test])[:, 1]
        print(f"{name} {q.date()}: trained on {int(train.sum()):,} bars, base rate long {lo[train].mean():.3f}, "
              f"{time.time() - t0:.0f}s", flush=True)
        q = q_end
    np.savez_compressed(common.HERE / "data" / f"of6_proba_{name}.npz", t=m.t.values.astype("datetime64[ns]").astype(np.int64),
                        p_long=p_long, p_short=p_short, lo=lo, sh=sh)


def trades(name, spread, slip, delay, tag):
    m = common.market(name, of.START, of.END)
    F = of.features(m, name)
    z = np.load(common.HERE / "data" / f"of6_proba_{name}.npz")
    assert np.array_equal(z["t"], m.t.values.astype("datetime64[ns]").astype(np.int64))
    pl, ps = z["p_long"], z["p_short"]
    a = F["atr"]
    nxt_o = np.r_[m.o[1:], np.nan]
    nxt_s = np.r_[m.spread[1:], np.nan]
    parts = []
    for ci, th in enumerate(THRESHOLDS):
        long_ = (pl >= th) & (pl >= ps)
        short_ = (ps >= th) & (ps > pl)
        sig = of._build(m, F, long_, short_, nxt_o + nxt_s - a, nxt_o + a, 1.5, 16)
        df = engine.run(m, sig, spread_mult=spread, slip_mult=slip, delay=delay)
        if len(df):
            df = df[KEEP].copy()
            df["combo"] = ci
            parts.append(df)
    out = common.HERE / "data" / ("of_trades" + (f"_{tag}" if tag else ""))
    out.mkdir(parents=True, exist_ok=True)
    tr = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=KEEP + ["combo"])
    tr.to_pickle(out / f"OF6_{name}.pkl")
    print(f"{name} OF6 {tag or 'base'}: {len(tr):,} trades", flush=True)


def self_check():
    o = np.array([1.0, 1.0, 1.0, 1.0, 1.0, 1.0])
    h = np.array([1.0, 1.0, 1.02, 1.0, 1.0, 1.0])
    l = np.array([1.0, 1.0, 1.0, 0.98, 1.0, 1.0])
    lo, sh = labels(o, h, l, np.zeros(6), 0.0, np.full(6, 0.01), 1.5, 1.0, 3)
    # bar 0: entry at 1.0 (bar 1), +0.015 reached in bar 2 before -0.01 in bar 3 -> long 1; short stopped in bar 2 -> 0
    assert lo[0] == 1 and sh[0] == 0, (lo, sh)
    # bar 1: entry bar 2 open 1.0, bar 2 high 1.02 -> long 1
    assert lo[1] == 1 and lo[2] == -1 or lo[2] in (0, 1)
    print("of_ml checks ok")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("symbols", nargs="+")
    ap.add_argument("--spread", type=float, default=1.0)
    ap.add_argument("--slip", type=float, default=1.0)
    ap.add_argument("--delay", type=int, default=0)
    ap.add_argument("--tag", default="")
    ap.add_argument("--trades-only", action="store_true")
    a = ap.parse_args()
    self_check()
    for s in a.symbols:
        if not a.trades_only:
            predict(s)
        trades(s, a.spread, a.slip, a.delay, a.tag)
