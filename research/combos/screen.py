"""Combos of the 22 strategies on one symbol, screened on the trades stored by the validation of 2026-11-30.
Whole history = the most generous reading (hindsight). If nothing reaches the needed t here, no combo can pass."""
import json, math, sys
import numpy as np
from collections import defaultdict
docs = json.load(open(sys.argv[1], encoding="utf-8"))
NEED = 5.38
P = {}
for d in docs:
    pt = d.get("portfolio_trades") or {}
    if pt.get("ret"):
        e = np.asarray(pt["entry"], np.int64); x = np.asarray(pt["exit"], np.int64)
        o = np.argsort(e)
        P[(d["strategy_name"], d["symbol"])] = (e[o], x[o], np.asarray(pt["buy"], bool)[o], np.asarray(pt["ret"], float)[o])
def tstat(r):
    r = np.asarray(r, float)
    if len(r) < 3 or r.std(ddof=1) == 0: return 0.0
    return r.mean() / r.std(ddof=1) * math.sqrt(len(r) - 1)
T = {k: tstat(v[3]) for k, v in P.items()}
by_sym = defaultdict(list)
for (s, y) in P: by_sym[y].append(s)

print("== 1. Bound for any union of streams (Cauchy-Schwarz, independent trades): sqrt(sum of positive t^2)")
allpos = [t for t in T.values() if t > 0]
print(f"   all 396 pairs together: {math.sqrt(sum(t*t for t in allpos)):.2f}  (need {NEED})")
for y in sorted(by_sym):
    b = math.sqrt(sum(max(T[(s, y)], 0) ** 2 for s in by_sym[y]))
    print(f"   {y:11} bound {b:5.2f}")

def union(keys):
    """One position at a time on the symbol, first signal wins: what live does."""
    ev = sorted((e, x, r) for k in keys for e, x, r in zip(P[k][0], P[k][1], P[k][3]))
    out, busy = [], -1
    for e, x, r in ev:
        if e >= busy:
            out.append(r); busy = x
    return out
print("== 2. Best union per symbol, greedy on t (hindsight)")
best_u = []
for y in sorted(by_sym):
    cand = sorted(by_sym[y], key=lambda s: -T[(s, y)])
    chosen, cur = [], -1e9
    for s in cand:
        t = tstat(union([(c, y) for c in chosen + [s]]))
        if t > cur: chosen.append(s); cur = t
    best_u.append((cur, y, chosen))
for t, y, ch in sorted(best_u, reverse=True)[:6]:
    print(f"   {y:11} t {t:5.2f}  n {len(union([(c, y) for c in ch]))}  {'+'.join(ch)}")

print("== 3. Filters: A's trades kept by B's position at A's entry (same symbol)")
def state(k, ts):
    """+1 long, -1 short, 0 flat for stream k at each time ts (B entered before, not yet out)."""
    e, x, b, _ = P[k]
    i = np.searchsorted(e, ts, side="left") - 1
    ok = (i >= 0) & (x[np.clip(i, 0, None)] > ts)
    return np.where(ok, np.where(b[np.clip(i, 0, None)], 1, -1), 0)
def recent(k, ts, secs):
    e, x, b, _ = P[k]
    i = np.searchsorted(e, ts, side="left") - 1
    ok = (i >= 0) & (ts - e[np.clip(i, 0, None)] <= secs)
    return np.where(ok, np.where(b[np.clip(i, 0, None)], 1, -1), 0)
res, trials = [], 0
for y in by_sym:
    for a in by_sym[y]:
        ea, xa, ba, ra = P[(a, y)]
        da = np.where(ba, 1, -1)
        for bname in by_sym[y]:
            if bname == a: continue
            st = state((bname, y), ea)
            for name, keep in (("B holds same side", st == da), ("B not opposite", st != -da),
                               ("B entered same side <24h", recent((bname, y), ea, 86400) == da),
                               ("B entered same side <5d", recent((bname, y), ea, 5 * 86400) == da)):
                trials += 1
                r = ra[keep]
                if len(r) >= 30:
                    res.append((tstat(r), len(r), float(r.mean()), a, bname, y, name, T[(a, y)]))
res.sort(reverse=True)
print(f"   {trials} filter combos, {len(res)} with 30 trades or more")
for t, n, m, a, b, y, name, ta in res[:12]:
    print(f"   t {t:5.2f} (A alone {ta:5.2f})  n {n:5d}  mean {m:6.3f}%  {a} on {y} if {b}: {name}")
print("   filters with t >= 3:", sum(1 for r in res if r[0] >= 3), " >= 4:", sum(1 for r in res if r[0] >= 4), f" >= {NEED}:", sum(1 for r in res if r[0] >= NEED))
gain = [r[0] - r[7] for r in res]
print(f"   t change from the filter: median {np.median(gain):+.2f}, share improved {np.mean(np.array(gain) > 0):.2f}")
json.dump({"trials_filters": trials, "top": [list(map(lambda v: v if not isinstance(v, np.generic) else v.item(), r)) for r in res[:50]],
           "best_union": [[t, y, ch] for t, y, ch in best_u]}, open(sys.argv[2], "w"), indent=1, default=float)
