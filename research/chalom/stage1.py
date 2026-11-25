"""Stage 1 of PLAN.md: rules R1-R10 on IS and VAL only. The data end at VAL_END, so TEST cannot be read.

    python stage1.py            everything (parallel), results/stage1_*.json and data/trades/*.pkl
"""
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

import rules_chalom as RC
import sim
from controls import ALPHA, IS, VAL, both, clustered, fast_r, placebo, window, yearly
from engine import run

HERE = Path(__file__).resolve().parent
OUT = HERE / "results"
TRADES = HERE / "data" / "trades"
VAL_END = VAL[1]
DRAWS_M15, DRAWS_M1 = 1000, 300
WORKERS = 4


def load(sym, tf="M15", prop=None):
    return RC.market(sym, tf, end=VAL_END, prop=prop)


def run_rule(m, sig, **kw):
    return run(m, sig, **kw)


def task(args):
    """One rule on one symbol: base, costs x2, fixed costs, late entries, neighbours, placebo statistics."""
    rule, sym, part = args
    out = {"rule": rule, "symbol": sym}
    if rule.startswith("R4"):
        fn, p, syms, neigh = RC.amt_orb, RC.ORB[1], RC.ORB[2], RC.ORB[3]
        mk = lambda prop=None: RC.m1_session(sym, end=VAL_END, prop=prop)  # noqa: E731
        draws = DRAWS_M1
    else:
        fn, p, syms, neigh = RC.RULES_M15[rule]
        mk = lambda prop=None: load(sym, prop=prop)  # noqa: E731
        draws = DRAWS_M15
    m = mk()
    sig = fn(m, p)
    tr = run_rule(m, sig)
    out["base"] = tr
    if part == "main":
        out["costs2"] = run_rule(m, sig, spread_mult=2.0, slip_mult=2.0)
        out["delay"] = run_rule(m, sig, delay=1)
        if sym in RC.PROP:
            mf = mk(prop=False)
            out["fixed"] = run_rule(mf, fn(mf, p))
        out["neigh"] = []
        for v in neigh:
            s2 = fn(m, {**p, **v})
            t2 = run_rule(m, s2)
            out["neigh"].append((json.dumps(v), t2["r"].to_numpy() if len(t2) else np.array([])))
    if part in ("main", "placebo"):
        e, r = fast_r(m, sig)
        if len(r):
            mask = np.ones(m.n, bool)
            pv, means = placebo(m, sig, float(np.mean(r)), mask, draws=draws)
            out["placebo"] = {"obs": float(np.mean(r)), "n": int(len(r)), "means": means, "p_symbol": pv}
    return out


def task_r10(_=None):
    ms = {s: load(s) for s in RC.S9}
    p = RC.ROTATION[1]
    sigs = RC.rotation_signals(ms, p)
    out = {"rule": RC.ROTATION[0], "symbols": {}, "neigh": {}}
    for s in RC.S9:
        m = ms[s]
        out["symbols"][s] = {"base": run(m, sigs[s]), "costs2": run(m, sigs[s], spread_mult=2.0, slip_mult=2.0),
                             "delay": run(m, sigs[s], delay=1)}
        if s in RC.PROP:
            mf = load(s, prop=False)
            out["symbols"][s]["fixed"] = run(mf, RC.rotation_signals({x: (load(x, prop=False) if x in RC.PROP else ms[x]) for x in RC.S9}, p)[s])
    for v in RC.ROTATION[3]:
        sg = RC.rotation_signals(ms, {**p, **v})
        out["neigh"][json.dumps(v)] = np.concatenate([run(ms[s], sg[s])["r"].to_numpy() for s in RC.S9])
    # placebo: per symbol, then pooled
    out["placebo"] = {}
    for s in RC.S9:
        e, r = fast_r(ms[s], sigs[s])
        if len(r) < 5:
            continue
        pv, means = placebo(ms[s], sigs[s], float(np.mean(r)), np.ones(ms[s].n, bool), draws=DRAWS_M15)
        out["placebo"][s] = {"obs": float(np.mean(r)), "n": int(len(r)), "means": means}
    return out


def task_r6(_=None):
    sym, p = "XAUUSD", RC.PULLBACK[1]
    m = load(sym)
    out = {"rule": RC.PULLBACK[0], "symbol": sym, "base": sim.run_r6(m, p), "costs2": sim.run_r6(m, p, 2.0, 2.0),
           "delay": sim.run_r6(m, p, delay=1), "fixed": sim.run_r6(load(sym, prop=False), p), "neigh": []}
    for v in RC.PULLBACK[3]:
        out["neigh"].append((json.dumps(v), sim.run_r6(m, {**p, **v})["r"].to_numpy()))
    # placebo: entries moved to random weeks (same clock time and direction), exits by the managed simulator
    up, dn, a = RC.pullback_or_entries(m, p)
    k = np.flatnonzero(up | dn)
    k = k[k + 1 < m.n]
    dirs = np.where(up[k], 1, -1).astype(np.int8)
    ent = k + 1
    day0, span = int(m.day_id[0]), int(m.day_id[-1]) - int(m.day_id[0])
    tod = m.hour * 60 + m.minute
    table = {}
    for i in range(m.n):
        table.setdefault((int(m.day_id[i]), int(tod[i])), i)
    fill = np.where(dirs > 0, m.o[ent] + m.spread[ent] + m.slip / 2, m.o[ent] - m.slip / 2)
    sd = p["stop"] * a[k] / fill
    td = p["trail"] * a[k] / fill
    rng = np.random.default_rng(7)
    e0, x0, d0, r0, risk0, w0 = sim._managed(m.o, m.h, m.l, m.c, m.spread, m.slip / 2, ent.astype(np.int64), dirs,
                                             fill - dirs * sd * fill, p["frac"], td * fill,
                                             np.full(len(k), int(p["hold"]), np.int64), len(k))
    means = []
    for _i in range(DRAWS_M15):
        w = int(rng.integers(4, span // 7 - 4)) * 7
        cand = []
        for q, i in enumerate(ent):
            nd = (int(m.day_id[i]) - day0 + w) % (span + 1) + day0
            j = table.get((nd, int(tod[i])))
            if j is not None and j + 1 < m.n:
                cand.append((j, int(dirs[q]), sd[q], td[q]))
        cand.sort()
        e2 = np.array([c[0] for c in cand], np.int64)
        d2 = np.array([c[1] for c in cand], np.int8)
        f2 = np.where(d2 > 0, m.o[e2] + m.spread[e2] + m.slip / 2, m.o[e2] - m.slip / 2)
        st = f2 - d2 * np.array([c[2] for c in cand]) * f2
        tr = np.array([c[3] for c in cand]) * f2
        _, _, _, r, _, _ = sim._managed(m.o, m.h, m.l, m.c, m.spread, m.slip / 2, e2, d2, st, p["frac"], tr,
                                        np.full(len(e2), int(p["hold"]), np.int64), len(e2))
        if len(r):
            means.append(float(np.mean(r)))
    out["placebo"] = {"obs": float(np.mean(r0)), "n": int(len(r0)), "means": means}
    return out


def pooled_placebo(parts):
    """Share of draws whose pooled mean R (over the symbols' trades) is at least the observed pooled mean."""
    parts = [x for x in parts if x]
    if not parts:
        return float("nan"), 0
    n_draws = min(len(x["means"]) for x in parts)
    w = np.array([x["n"] for x in parts], float)
    obs = float(np.sum(w * [x["obs"] for x in parts]) / w.sum())
    sims = np.zeros(n_draws)
    for x in parts:
        sims += x["n"] * np.array(x["means"][:n_draws])
    sims /= w.sum()
    return float((np.sum(sims >= obs) + 1) / (n_draws + 1)), int(w.sum())


def assemble(rule, parts):
    """Verdict lines of one rule from the per-symbol parts (PLAN.md, stage 1)."""
    base = pd.concat([p["base"].assign(symbol=p["symbol"]) for p in parts if len(p["base"])], ignore_index=True) if any(len(p["base"]) for p in parts) else pd.DataFrame()
    res = {"rule": rule, "symbols": [p["symbol"] for p in parts], "trades": int(len(base))}
    if len(base) == 0:
        return {**res, "pass": False, "why": "no trades"}
    b = both(base)
    cl = clustered(b)
    isv = {nm: clustered(window(base, *w)) for nm, w in (("IS", IS), ("VAL", VAL))}
    costs2 = pd.concat([p["costs2"] for p in parts if len(p.get("costs2", []))], ignore_index=True)
    delay = pd.concat([p["delay"] for p in parts if len(p.get("delay", []))], ignore_index=True)
    nb = {}
    for p in parts:
        for name, r in p["neigh"]:
            nb.setdefault(name, []).append(r)
    nb_mean = {k: float(np.mean(np.concatenate(v))) if sum(len(x) for x in v) else float("nan") for k, v in nb.items()}
    pos = sum(1 for v in nb_mean.values() if v > 0)
    ppl, npl = pooled_placebo([p.get("placebo") for p in parts])
    yr = yearly(b)
    share_years = float((yr["mean"] > 0).mean()) if len(yr) else 0.0
    best5 = b.sort_values("r", ascending=False).head(5).index
    wo5 = b.drop(index=best5)
    fixed = pd.concat([p["fixed"] for p in parts if p.get("fixed") is not None and len(p["fixed"])], ignore_index=True) if any(p.get("fixed") is not None for p in parts) else None
    checks = {"S1_100_trades": len(b) >= 100, "S2_p": cl["p"] < ALPHA and cl["mean"] > 0,
              "S3_IS_and_VAL": isv["IS"]["mean"] > 0 and isv["VAL"]["mean"] > 0,
              "S4_costs_x2": clustered(both(costs2))["mean"] > 0, "S5_delay": clustered(both(delay))["mean"] > 0,
              "S6_neighbours": len(nb_mean) > 0 and pos / len(nb_mean) >= 0.75,
              "S7_placebo": ppl < 0.05, "S8_years": share_years >= 0.6, "S9_wo_best5": len(wo5) > 0 and wo5["r"].mean() > 0}
    out = {**res, "IS_exp": isv["IS"]["mean"], "VAL_exp": isv["VAL"]["mean"], "IS_n": isv["IS"]["n"], "VAL_n": isv["VAL"]["n"],
           "exp": cl["mean"], "p": cl["p"], "t": cl["t"], "days": cl["days"], "costs2_exp": clustered(both(costs2))["mean"],
           "delay_exp": clustered(both(delay))["mean"], "neigh": nb_mean, "placebo_p": ppl, "years_positive": share_years,
           "wo_best5_exp": float(wo5["r"].mean()), "checks": checks, "pass": bool(all(checks.values()))}
    if fixed is not None:
        out["fixed_cost_exp"] = clustered(both(fixed))["mean"]
    out["pf"] = float(b.loc[b["r"] > 0, "r"].sum() / -b.loc[b["r"] <= 0, "r"].sum()) if (b["r"] <= 0).any() else float("inf")
    return out


def main():
    OUT.mkdir(exist_ok=True)
    TRADES.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    jobs = []
    for rule, (fn, p, syms, nb) in RC.RULES_M15.items():
        for s in syms:
            jobs.append((rule, s, "main"))
    m1_jobs = [("R4 CHALOM_AMT_ORB", s, "main") for s in RC.ORB[2]]
    parts = {}
    with ProcessPoolExecutor(WORKERS) as ex:
        futs = [ex.submit(task, j) for j in jobs]
        f10, f6 = ex.submit(task_r10), ex.submit(task_r6)
        for j, f in zip(jobs, futs):
            r = f.result()
            parts.setdefault(j[0], []).append(r)
            print(f"done {j[0]} {j[1]}  {len(r['base'])} trades  {time.time()-t0:.0f}s", flush=True)
        r10, r6 = f10.result(), f6.result()
        print(f"done R10 and R6  {time.time()-t0:.0f}s", flush=True)
    # one-minute bars are heavy: one process at a time
    with ProcessPoolExecutor(1) as ex:
        for j in m1_jobs:
            r = ex.submit(task, j).result()
            parts.setdefault(j[0], []).append(r)
            print(f"done {j[0]} {j[1]}  {len(r['base'])} trades  {time.time()-t0:.0f}s", flush=True)
    # R10 and R6 in the same shape
    p10 = []
    for s, d in r10["symbols"].items():
        q = {"symbol": s, "base": d["base"], "costs2": d["costs2"], "delay": d["delay"], "fixed": d.get("fixed"),
             "neigh": [], "placebo": r10["placebo"].get(s)}
        p10.append(q)
    p10[0]["neigh"] = list(r10["neigh"].items())
    for s in p10[1:]:
        s["neigh"] = []
    # neighbours of R10 are already pooled over symbols: put them on one part
    parts["R10 CHALOM_ROTATION"] = p10
    parts[r6["rule"]] = [{"symbol": r6["symbol"], "base": r6["base"], "costs2": r6["costs2"], "delay": r6["delay"],
                          "fixed": r6["fixed"], "neigh": r6["neigh"], "placebo": r6["placebo"]}]
    results = []
    for rule in sorted(parts, key=lambda x: (int(x.split()[0][1:]))):
        res = assemble(rule, parts[rule])
        results.append(res)
        pd.to_pickle({p["symbol"]: p["base"] for p in parts[rule]}, TRADES / f"{rule.split()[1]}.pkl")
        print(json.dumps({k: v for k, v in res.items() if k not in ("neigh", "checks")}, default=str), flush=True)
    json.dump(results, open(OUT / "stage1.json", "w"), indent=1, default=str)
    print(f"total {time.time()-t0:.0f}s")


if __name__ == "__main__":
    main()
