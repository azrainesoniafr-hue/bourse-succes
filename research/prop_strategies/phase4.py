"""Phase 4: walk-forward per symbol, stable parameter zones, Deflated Sharpe, final test once.

Inside 2012-01 to 2023-11 (in-sample + validation): choose on 12 months, trade the next 3, roll by 3.
Score of a setting in a window: net R / max(drawdown R, 3), at least 30 trades. The setting kept is the best
average of its own score and its grid neighbours' (one step on one axis); if that average is not positive,
the quarter is not traded. The final setting is chosen the same way on all of 2012-01 to 2023-11, then run
once on the untouched test 2023-11 to 2026-10.
    python phase4.py [--all]   (--all: every pair, not only those retained by phase 3; information only)
"""
import sys

import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from analysis import (HERE, PERIODS, START, SYMBOLS, VAL_END, cut, daily_r, deflated_sharpe, grids,  # noqa: E402
                      load_trades, metrics, save_json)

MIN_TRADES, DD_FLOOR = 30, 3.0
N_TRIALS = sum(len(g) for g in grids().values()) * len(SYMBOLS)


def axes_of(grid):
    keys = list(grid[0])
    axes = {k: list(dict.fromkeys(str(p[k]) for p in grid)) for k in keys}
    shape = tuple(len(v) for v in axes.values())
    assert int(np.prod(shape)) == len(grid)
    return keys, axes, shape


def neighbours(grid):
    _, _, shape = axes_of(grid)
    out = []
    for i in range(len(grid)):
        idx = np.unravel_index(i, shape)
        nb = []
        for a in range(len(shape)):
            for step in (-1, 1):
                j = list(idx)
                j[a] += step
                if 0 <= j[a] < shape[a]:
                    nb.append(int(np.ravel_multi_index(j, shape)))
        out.append(nb)
    return out


def window_scores(by_combo, n_combos, s, e):
    sc = np.full(n_combos, np.nan)
    for c, (t, r) in by_combo.items():
        a, b = np.searchsorted(t, s.value), np.searchsorted(t, e.value)
        x = r[a:b]
        if len(x) >= MIN_TRADES:
            eq = np.concatenate([[0.0], np.cumsum(x)])
            dd = np.max(np.maximum.accumulate(eq) - eq)
            sc[c] = x.sum() / max(dd, DD_FLOOR)
    return sc


def smooth(sc, nbs):
    out = np.full(len(sc), np.nan)
    for i, nb in enumerate(nbs):
        vals = [sc[j] for j in nb if np.isfinite(sc[j])]
        if np.isfinite(sc[i]) and vals:
            out[i] = (sc[i] + sum(vals)) / (1 + len(vals))
    return out


def walk_forward(tr, grid):
    nbs = neighbours(grid)
    tr = tr.sort_values("entry_time")
    by_combo = {c: (g["entry_time"].values.astype("datetime64[ns]").astype(np.int64), g["r"].to_numpy())
                for c, g in tr.groupby("combo")}
    oos, history = [], []
    t = START
    while t + pd.DateOffset(months=12) < VAL_END:
        tr_s, tr_e = t, t + pd.DateOffset(months=12)
        te_s, te_e = tr_e, min(tr_e + pd.DateOffset(months=3), VAL_END)
        sm = smooth(window_scores(by_combo, len(grid), tr_s, tr_e), nbs)
        best = int(np.nanargmax(sm)) if np.isfinite(sm).any() else -1
        trade = best >= 0 and sm[best] > 0
        history.append({"test_start": te_s, "combo": best if trade else None, "score": float(sm[best]) if best >= 0 else None})
        if trade:
            q = tr[(tr["combo"] == best) & (tr["entry_time"] >= te_s) & (tr["entry_time"] < te_e)]
            oos.append(q)
        t = t + pd.DateOffset(months=3)
    oos = pd.concat(oos) if oos else tr.iloc[0:0]
    final_sm = smooth(window_scores(by_combo, len(grid), START, VAL_END), nbs)
    final = int(np.nanargmax(final_sm)) if np.isfinite(final_sm).any() else -1
    return oos, history, final, final_sm


def heatmap(name, sym, grid, sm, path):
    keys, axes, shape = axes_of(grid)
    order = sorted(range(len(keys)), key=lambda a: -shape[a])[:2]
    if len(order) < 2:
        return
    cube = sm.reshape(shape)
    other = tuple(a for a in range(len(shape)) if a not in order)
    with np.errstate(all="ignore"):
        plane = np.nanmax(cube, axis=other) if other else cube
    if order[0] > order[1]:
        plane = plane.T
    fig, ax = plt.subplots(figsize=(6, 4))
    im = ax.imshow(plane, cmap="RdYlGn", aspect="auto")
    ax.set_yticks(range(shape[order[0]]), axes[keys[order[0]]])
    ax.set_xticks(range(shape[order[1]]), axes[keys[order[1]]], rotation=45)
    ax.set_ylabel(keys[order[0]])
    ax.set_xlabel(keys[order[1]])
    ax.set_title(f"{name} {sym}: score lissé 2012-2023 (max des autres axes)", fontsize=9)
    fig.colorbar(im, ax=ax)
    fig.tight_layout()
    fig.savefig(path, dpi=90)
    plt.close(fig)


def main():
    base = pd.read_csv(HERE / "results" / "phase3_baseline.csv")
    pairs = base if "--all" in sys.argv else base[base["retained"]]
    tag = "_all" if "--all" in sys.argv else ""
    g = grids()
    # spread of trial Sharpes, for the Deflated Sharpe: every setting of every pair on 2012-01 to 2023-11
    srs = []
    for name in g:
        for sym in SYMBOLS:
            tr = cut(load_trades(name, sym), START, VAL_END)
            for _, q in tr.groupby("combo"):
                d = daily_r(q, START, VAL_END)
                if d.std() > 0:
                    srs.append(d.mean() / d.std())
    sr_std = float(np.std(srs, ddof=1))
    (HERE / "results" / "heatmaps").mkdir(exist_ok=True)
    rows, configs, oos_all = [], {}, []
    oos_span = (START + pd.DateOffset(months=12), VAL_END)
    for _, row in pairs.iterrows():
        name, sym = row["strategy"], row["symbol"]
        tr = load_trades(name, sym)
        ins = cut(tr, START, VAL_END)
        oos, hist, final, sm = walk_forward(ins, g[name])
        mo = metrics(oos, *oos_span)
        out = {"strategy": name, "symbol": sym, "final_combo": final, "final_params": g[name][final] if final >= 0 else None,
               "quarters_traded": sum(h["combo"] is not None for h in hist), "quarters": len(hist),
               "distinct_settings": len({h["combo"] for h in hist if h["combo"] is not None})}
        out.update({f"wf_{k}": v for k, v in mo.items()})
        if mo.get("trades", 0) > 2:
            out["wf_dsr"] = deflated_sharpe(mo["sr_daily"], N_TRIALS, sr_std, mo["n_days"], mo["skew"], mo["kurt"])
        for per in ("IS", "VAL", "TEST"):
            s, e = PERIODS[per]
            mp_ = metrics(cut(tr, s, e).query("combo == @final"), s, e) if final >= 0 else {"trades": 0}
            out.update({f"{per.lower()}_{k}": mp_.get(k) for k in ("trades", "expectancy_r", "net_r", "profit_factor", "max_dd_r", "worst_day_r", "sharpe", "p_value")})
            if per == "TEST" and mp_.get("trades", 0) > 2:
                out["test_dsr"] = deflated_sharpe(mp_["sr_daily"], N_TRIALS, sr_std, mp_["n_days"], mp_["skew"], mp_["kurt"])
        rows.append(out)
        oos = oos.assign(strategy=name, symbol=sym)
        oos_all.append(oos)
        configs.setdefault(sym, {})[name] = out["final_params"]
        heatmap(name, sym, g[name], sm, HERE / "results" / "heatmaps" / f"{name}_{sym}.png")
        print(f"{name} {sym}: WF {mo.get('trades', 0)} trades, exp {mo.get('expectancy_r', float('nan')):+.3f} R, "
              f"test {out.get('test_trades')} trades exp {out.get('test_expectancy_r')}", flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(HERE / "results" / f"phase4_walkforward{tag}.csv", index=False)
    if oos_all:
        pd.concat(oos_all).to_pickle(HERE / "data" / f"phase4_oos{tag}.pkl")
    save_json({"n_trials": N_TRIALS, "sr_std_daily": sr_std, "configs": configs}, HERE / "results" / f"phase4_meta{tag}.json")
    print(f"\nN trials {N_TRIALS}, std of trial daily Sharpe {sr_std:.4f}")


if __name__ == "__main__":
    main()
