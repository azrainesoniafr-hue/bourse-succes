"""A walk-forward model picking 1:3 trades on the 9 HistData markets. Research only.

Protocol: PLAN.md, "Fourth extension of 2026-11-15", committed (5a31a41) before this file ran.
    python picker.py --build    labels and features per symbol -> data/picker/
    python picker.py --check    labels = engine.run, no look-ahead in the features
    python picker.py --fit      walk-forward predictions -> data/picker/pred.npz
    python picker.py            deciles, the four accounts, verdict -> results/picker_*
"""
import copy
import sys

import numpy as np
import pandas as pd
from numba import njit

import portfolio as P
from analysis import HERE
from engine import Market, run
from patterns import TRIALS as TRIALS_BEFORE, days

SYMS = P.SYMS                                       # the 9 HistData symbols
SETTINGS = {"S1": (0.25, 32), "S2": (0.5, 96)}      # stop in daily ATR, time exit in M15 bars
THETAS = (0.0, 0.25)
SPAN = (pd.Timestamp("2016-01-01"), pd.Timestamp("2026-10-31"))
HSPAN = (pd.Timestamp("2023-11-12"), pd.Timestamp("2026-10-30"))
TRIALS = TRIALS_BEFORE + 4
OUT = HERE / "data" / "picker"
OWN = ["r1", "r4", "r16", "r96", "r480", "atr15", "place_day", "d_yh", "d_yl", "d_yc", "d_hi20", "d_lo20",
       "d_sma20", "d_sma200", "ret_y", "ret5", "vol", "cost", "hour", "minute", "weekday"]
CROSS = [f"x_{s}_r{k}" for s in SYMS for k in (4, 16, 96)]
COLS = OWN + CROSS + ["sym"]
GAP = pd.Timedelta(hours=6)


# ── labels: one independent 1:3 trade per bar and direction, the engine's fills ──

@njit(cache=True)
def labels(o, h, l, sp, half, comm, dist, horizon, ok):
    n = len(o)
    r = np.full((2, n), np.nan)
    why = np.zeros((2, n), np.int8)               # 1 stop, 2 target, 3 time
    for i in range(n):
        if not ok[i]:
            continue
        D = dist[i]
        for k in range(2):
            d = 1 if k == 0 else -1
            px = o[i] + sp[i] + half if d > 0 else o[i] - half
            sl, tp = px - d * D, px + 3.0 * d * D
            w, xp = 3, 0.0
            for j in range(i, i + horizon):
                if d > 0:
                    hit_sl, hit_tp = l[j] <= sl, h[j] >= tp
                else:
                    hit_sl, hit_tp = h[j] + sp[j] >= sl, l[j] + sp[j] <= tp
                if hit_sl:
                    if d > 0:
                        xp = (min(o[j], sl) if j > i else sl) - half
                    else:
                        xp = (max(o[j] + sp[j], sl) if j > i else sl) + half
                    w = 1
                    break
                if hit_tp:
                    if d > 0:
                        xp = (max(o[j], tp) if j > i else tp) - half
                    else:
                        xp = (min(o[j] + sp[j], tp) if j > i else tp) + half
                    w = 2
                    break
            if w == 3:
                e = i + horizon
                xp = o[e] - half if d > 0 else o[e] + sp[e] + half
            r[k, i] = d * (xp - px) / D - comm / D
            why[k, i] = w
    return r, why


# ── features, as of the open of each bar (bars closed before it only) ─────────

def own_features(m):
    dd = days(m)
    n = m.n
    i = np.arange(n)
    day = np.searchsorted(dd["first"], i, side="right") - 1
    y = day - 1

    def g(a, lag=0):
        k = y - lag
        return np.where(k >= 0, np.asarray(a, float)[np.maximum(k, 0)], np.nan)

    atr = g(dd["atr"])
    cp = np.r_[np.nan, m.c[:-1]]
    F = {f"r{k}": (cp - np.r_[np.full(k + 1, np.nan), m.c[:n - k - 1]]) / atr for k in (1, 4, 16, 96, 480)}
    pc = np.r_[m.c[0], m.c[:-1]]
    tr = np.maximum(m.h - m.l, np.maximum(np.abs(m.h - pc), np.abs(m.l - pc)))
    F["atr15"] = np.r_[np.nan, pd.Series(tr).rolling(14).mean().to_numpy()[:-1]] / atr
    hs = pd.Series(m.h).groupby(m.day_id).cummax().to_numpy()
    ls = pd.Series(m.l).groupby(m.day_id).cummin().to_numpy()
    has, j = (i - 1) >= dd["first"][day], np.maximum(i - 1, 0)
    hi, lo = np.where(has, hs[j], np.nan), np.where(has, ls[j], np.nan)
    F["place_day"] = np.where(hi - lo > 0, (cp - lo) / np.where(hi - lo > 0, hi - lo, 1.0), np.nan)
    c_y = g(dd["c"])
    F["d_yh"], F["d_yl"], F["d_yc"] = (cp - g(dd["h"])) / atr, (cp - g(dd["l"])) / atr, (cp - c_y) / atr
    F["d_hi20"], F["d_lo20"] = (cp - g(dd["hi20"])) / atr, (cp - g(dd["lo20"])) / atr
    F["d_sma20"] = (cp - g(pd.Series(dd["c"]).rolling(20).mean().to_numpy())) / atr
    F["d_sma200"] = (cp - g(dd["sma200"])) / atr
    F["ret_y"], F["ret5"] = (c_y - g(dd["o"])) / atr, (c_y - g(dd["c"], 5)) / atr
    F["vol"] = atr / g(dd["atr_med"])
    F["cost"] = (m.spread + m.slip + m.comm_px) / atr
    F["hour"], F["minute"], F["weekday"] = m.hour, m.minute, m.t.day_of_week.to_numpy()
    return pd.DataFrame(F), atr


def feature_table(markets):
    """Feature rows of every symbol (all bars), cross returns from each other symbol's last bar opened at or
    before the entry bar's open (its own features use only bars closed by then)."""
    own = {s: own_features(m) for s, m in markets.items()}
    out = {}
    for code, (s, m) in enumerate(markets.items()):
        F = own[s][0].copy()
        for s2, m2 in markets.items():
            k = np.searchsorted(m2.t.values, m.t.values, side="right") - 1
            for q in (4, 16, 96):
                v = own[s2][0][f"r{q}"].to_numpy()
                F[f"x_{s2}_r{q}"] = np.nan if s2 == s else np.where(k >= 0, v[np.maximum(k, 0)], np.nan)
        F["sym"] = code
        out[s] = (F[COLS], own[s][1])
    return out


def valid(m, atr, horizon):
    n = m.n
    i = np.arange(n)
    e = np.minimum(i + horizon, n - 1)
    late = (m.t.values[e] - m.t.values) > np.timedelta64(horizon * 15, "m") + GAP.to_timedelta64()
    return (i >= 480) & (i + horizon < n) & np.isfinite(atr) & (atr > 0) & ~m.news_block() & ~late


def build():
    OUT.mkdir(exist_ok=True)
    markets = {s: Market(s) for s in SYMS}
    table = feature_table(markets)
    for s, m in markets.items():
        F, atr = table[s]
        save = {"t": m.t.values.astype("int64"), "X": F.to_numpy(np.float32)}
        for name, (k, hz) in SETTINGS.items():
            ok = valid(m, atr, hz)
            r, why = labels(m.o, m.h, m.l, m.spread, m.slip / 2, m.comm_px, k * np.nan_to_num(atr, nan=1.0), hz, ok)
            save[f"r_{name}"], save[f"why_{name}"] = r.astype(np.float32), why
            print(f"{s} {name}: {ok.sum():,} bars, long {np.nanmean(r[0]):+.3f} R, short {np.nanmean(r[1]):+.3f} R, "
                  f"targets {100 * (why[0][ok] == 2).mean():.1f} / {100 * (why[1][ok] == 2).mean():.1f} %", flush=True)
        np.savez(OUT / f"{s}.npz", **save)


def load():
    Z = {s: dict(np.load(OUT / f"{s}.npz")) for s in SYMS}
    for s, z in Z.items():
        z["t"] = pd.DatetimeIndex(z["t"].astype("datetime64[ns]"))
    return Z


# ── checks ────────────────────────────────────────────────────────────────────

def check():
    rng = np.random.default_rng(0)
    markets = {s: Market(s) for s in SYMS}
    table = feature_table(markets)
    # 1) labels = engine.run without swap, on spaced single-trade signals
    for s, m in markets.items():
        atr = table[s][1]
        for name, (k, hz) in SETTINGS.items():
            ok = valid(m, atr, hz)
            dist = k * np.nan_to_num(atr, nan=1.0)
            r, _ = labels(m.o, m.h, m.l, m.spread, m.slip / 2, m.comm_px, dist, hz, ok)
            for side, d in ((0, 1), (1, -1)):
                pick, last = [], -10**9
                for i in np.sort(rng.choice(np.flatnonzero(ok), 3000, replace=False)):
                    if i > last + hz + 1:
                        pick.append(i)
                        last = i
                pick = np.array(pick[:300])
                sig = {"entry": np.zeros(m.n, np.int8), "sl": np.full(m.n, np.nan), "tp": np.full(m.n, np.nan),
                       "exit_at": np.full(m.n, m.n, np.int64), "block": np.zeros(m.n, bool), "max_per_day": 100}
                px = np.where(d > 0, m.o + m.spread + m.slip / 2, m.o - m.slip / 2)
                sig["entry"][pick] = d
                sig["sl"][pick], sig["tp"][pick] = px[pick] - d * dist[pick], px[pick] + 3 * d * dist[pick]
                sig["exit_at"][pick] = pick + hz
                tr = run(m, sig, swap=False)
                assert len(tr) == len(pick), (s, name, d, len(tr), len(pick))
                assert np.allclose(tr["r"].to_numpy(), r[side][pick], atol=1e-9), (s, name, d)
        print(f"labels = engine: {s}", flush=True)
    # 2) no look-ahead: alter every bar of every symbol from time T on, feature rows at T unchanged
    base = {s: table[s][0] for s in SYMS}
    for T in pd.to_datetime(["2014-03-11 10:00", "2017-08-02 15:30", "2020-03-16 16:45", "2023-06-01 01:00",
                             "2025-11-20 22:15", "2019-01-03 08:00"]):
        alt = {}
        for s, m in markets.items():
            a = copy.copy(m)
            cut = m.t >= T
            n1, n2 = (1 + rng.normal(0, 0.05, m.n) * cut for _ in range(2))
            a.o, a.c = m.o * n1, m.c * n2
            a.h, a.l = np.where(cut, m.h * n1 * 1.03, m.h), np.where(cut, m.l * n1 * 0.97, m.l)
            alt[s] = a
        got = feature_table(alt)
        for s, m in markets.items():
            i = np.searchsorted(m.t.values, T.to_datetime64())
            if i < m.n and m.t[i] == T:
                x, y = base[s].iloc[i].to_numpy(float), got[s][0].iloc[i].to_numpy(float)
                assert np.allclose(x, y, equal_nan=True), (s, T, base[s].columns[~np.isclose(x, y, equal_nan=True)].tolist())
        print(f"no look-ahead at {T}", flush=True)
    print("picker checks ok")


# ── walk-forward model ────────────────────────────────────────────────────────

def fit():
    from sklearn.ensemble import HistGradientBoostingRegressor
    Z = load()
    X = np.concatenate([Z[s]["X"] for s in SYMS])
    t = pd.DatetimeIndex(np.concatenate([Z[s]["t"].values for s in SYMS]))
    every3 = np.concatenate([np.arange(len(Z[s]["t"])) % 3 == 0 for s in SYMS])
    sym_col = COLS.index("sym")
    pred = {}
    for name in SETTINGS:
        R = np.concatenate([Z[s][f"r_{name}"] for s in SYMS], axis=1)
        for side in (0, 1):
            y = R[side]
            p = np.full(len(y), np.nan, np.float32)
            for year in range(SPAN[0].year, SPAN[1].year + 1):
                a = pd.Timestamp(f"{year}-01-01")
                tr = every3 & np.isfinite(y) & (t < a - pd.Timedelta(days=2))
                te = np.isfinite(y) & (t >= a) & (t < pd.Timestamp(f"{year + 1}-01-01"))
                mdl = HistGradientBoostingRegressor(learning_rate=0.05, max_iter=300, max_leaf_nodes=31,
                                                    min_samples_leaf=200, l2_regularization=1.0, early_stopping=False,
                                                    random_state=0, categorical_features=[sym_col])
                mdl.fit(X[tr], np.clip(y[tr], -1.5, 3.0))
                p[te] = mdl.predict(X[te])
                print(f"{name} {'long' if side == 0 else 'short'} {year}: trained on {tr.sum():,}, predicted {te.sum():,}, "
                      f"mean pred {np.mean(p[te]):+.3f}, max {np.max(p[te]):+.3f}", flush=True)
            pred[f"{name}_{side}"] = p
    np.savez(OUT / "pred.npz", **pred)


# ── reading ───────────────────────────────────────────────────────────────────

def deciles(Z, pred):
    t = pd.DatetimeIndex(np.concatenate([Z[s]["t"].values for s in SYMS]))
    rows = []
    for name in SETTINGS:
        R = np.concatenate([Z[s][f"r_{name}"] for s in SYMS], axis=1)
        W = np.concatenate([Z[s][f"why_{name}"] for s in SYMS], axis=1)
        for side in (0, 1):
            p = pred[f"{name}_{side}"]
            for lab, (a, b) in (("2016-2026", SPAN), ("H 2023-11 to 2026-10", HSPAN)):
                k = np.isfinite(p) & (t >= a) & (t < b)
                pk, rk, wk = p[k], R[side][k], W[side][k]
                ndays = len(pd.bdate_range(a, b))
                qs = np.quantile(pk, np.linspace(0, 1, 11))
                bins = [(f"decile {j + 1}", (pk >= qs[j]) & (pk <= qs[j + 1]) if j == 9 else (pk >= qs[j]) & (pk < qs[j + 1]))
                        for j in range(10)]
                bins += [("top 1 %", pk >= np.quantile(pk, 0.99)), ("top 0.1 %", pk >= np.quantile(pk, 0.999)),
                         ("pred > 0", pk > 0), ("pred > 0.25", pk > 0.25)]
                for bl, sel in bins:
                    rows.append({"setting": name, "side": "long" if side == 0 else "short", "span": lab, "bucket": bl,
                                 "candidates": int(sel.sum()), "per_day": sel.sum() / ndays,
                                 "pred_mean": float(pk[sel].mean()) if sel.any() else np.nan,
                                 "realised_r": float(rk[sel].mean()) if sel.any() else np.nan,
                                 "targets_pct": 100 * float((wk[sel] == 2).mean()) if sel.any() else np.nan,
                                 "stops_pct": 100 * float((wk[sel] == 1).mean()) if sel.any() else np.nan})
    return pd.DataFrame(rows)


def candidates(Z, pred, name, theta, markets):
    k, hz = SETTINGS[name]
    parts = []
    for code, s in enumerate(SYMS):
        m, z = markets[s], Z[s]
        assert len(z["t"]) == m.n and (z["t"] == m.t).all()
        lo = np.cumsum([0] + [len(Z[x]["t"]) for x in SYMS])[code]
        pl, ps = pred[f"{name}_0"][lo:lo + m.n], pred[f"{name}_1"][lo:lo + m.n]
        best = np.fmax(pl, ps)
        d = np.where(pl >= ps, 1, -1)
        go = np.isfinite(best) & (best > theta) & np.isfinite(z[f"r_{name}"][0])
        atr = own_features(m)[1]
        dist = k * np.nan_to_num(atr, nan=1.0)
        px = np.where(d > 0, m.o + m.spread + m.slip / 2, m.o - m.slip / 2)
        sig = {"entry": np.where(go, d, 0).astype(np.int8), "sl": px - d * dist, "tp": px + 3 * d * dist,
               "exit_at": np.arange(m.n) + hz, "block": m.news_block(), "max_per_day": 4}
        tr = run(m, sig)
        if tr.empty:
            continue
        e, why = tr["e"].to_numpy(), tr["why"].to_numpy()
        parts.append(pd.DataFrame({
            "strategy": f"picker_{name}_{theta}", "symbol": s, "entry_time": tr["entry_time"].to_numpy(),
            "exit_time": tr["exit_time"].to_numpy(),
            "release": (tr["exit_time"] + pd.to_timedelta(np.where(np.isin(why, (1, 2)), 15, 0), unit="m")).to_numpy(),
            "r": tr["r"].to_numpy(), "gross": tr["gross_r"].to_numpy(), "mae_r": tr["mae_r"].to_numpy(),
            "stress": (0.5 * m.spread[e] + m.slip) / tr["risk"].to_numpy(), "prio": best[e], "why": why}))
    return pd.concat(parts, ignore_index=True)


def main():
    pd.set_option("display.width", 250)
    pd.set_option("display.max_rows", 300)
    Z = load()
    pred = dict(np.load(OUT / "pred.npz"))
    D = deciles(Z, pred)
    D.to_csv(HERE / "results" / "picker_deciles.csv", index=False)
    print("deciles of the predicted R, out of sample (realised R net of costs, without swap)\n"
          + D.round(3).to_string(index=False), flush=True)

    markets = {s: Market(s) for s in SYMS}
    V, Y, A = [], [], []
    months = (SPAN[1] - SPAN[0]).days / 30.44
    for name in SETTINGS:
        for theta in THETAS:
            label = f"picker {name}, pred > {theta}"
            c = candidates(Z, pred, name, theta, markets)
            c = c[(c["entry_time"] >= SPAN[0]) & (c["entry_time"] < SPAN[1])]
            P.SPLIT, P.END, P.RISK = SPAN[0], SPAN[1], 1.0
            tk = P.account(c, ftmo=False)[0] if len(c) else pd.DataFrame()
            v = P.verdict_of(label, tk, 4, TRIALS, 1.0, start=SPAN[0])
            per_day = len(tk) / len(pd.bdate_range(*SPAN)) if len(tk) else 0.0
            v |= {"signals": len(c), "trades_per_day": per_day, "r_per_month": tk["r"].sum() / months if len(tk) else 0.0,
                  "targets_pct": 100 * (tk["why"] == 2).mean() if len(tk) else np.nan,
                  "owner_goal_20R_month": bool(len(tk) and tk["r"].sum() / months >= 20)}
            if len(tk):
                hk = tk[(tk["entry_time"] >= HSPAN[0]) & (tk["entry_time"] < HSPAN[1])]
                v |= {"H_trades": len(hk), "H_expectancy_r": hk["r"].mean(),
                      "H_r_per_month": hk["r"].sum() / ((HSPAN[1] - HSPAN[0]).days / 30.44)}
                g = tk.groupby(tk["entry_time"].dt.year)["r"].agg(["size", "mean", "sum"])
                Y += [{"test": label, "year": yr, "trades": int(r["size"]), "expectancy_r": r["mean"], "net_r": r["sum"]}
                      for yr, r in g.iterrows()]
                tk_f, _, status, bal = P.account(c, ftmo=True)
                A.append({"test": label, "risk_pct": 1.0, "taken": len(tk_f), **P.monthly(tk_f, status, bal, start=SPAN[0])})
            V.append(v)
            print(f"{label}: {v.get('trades')} trades, {v.get('expectancy_r', float('nan')):+.3f} R, "
                  f"{v['r_per_month']:+.2f} R a month, verdict {v.get('verdict')}", flush=True)
    V, Y, A = pd.DataFrame(V), pd.DataFrame(Y), pd.DataFrame(A)
    V.to_csv(HERE / "results" / "picker_accounts.csv", index=False)
    Y.to_csv(HERE / "results" / "picker_years.csv", index=False)
    A.to_csv(HERE / "results" / "picker_ftmo.csv", index=False)
    vc = ["strategy", "signals", "trades", "trades_per_day", "expectancy_r", "win_rate", "targets_pct", "profit_factor",
          "max_dd_r", "p_value", "halves", "expectancy_costs_up", "r_per_month", "H_trades", "H_expectancy_r",
          "H_r_per_month", "dsr", "verdict", "owner_goal_20R_month"]
    print("\nthe four accounts, 2016-01 to 2026-10, the bot's position rule\n" + V[[c for c in vc if c in V]].round(3).to_string(index=False))
    if len(Y):
        print("\nyear by year, expectancy (R)\n" + Y.pivot_table(index="test", columns="year", values="expectancy_r").round(3).to_string())
        print("\nyear by year, net R\n" + Y.pivot_table(index="test", columns="year", values="net_r").round(1).to_string())
    if len(A):
        print("\nFTMO account at 1 % risk\n" + A.round(2).to_string(index=False))
    V.to_json(HERE / "results" / "picker_verdict.json", orient="records", indent=1, default_handler=str)


if __name__ == "__main__":
    {"--build": build, "--check": check, "--fit": fit}.get(sys.argv[1] if len(sys.argv) > 1 else "", main)()
