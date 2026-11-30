"""Timing edge (strategy minus the same trades at random weeks) and cost proxy, per pair, from the validation's controls."""
import json, sys
import numpy as np
from collections import defaultdict
d = json.load(open(sys.argv[1], encoding="utf-8"))
rows = []
for v in d:
    c = v.get("controls") or {}
    if c.get("replay_mean_r") is None or c.get("random_mean_r") is None: continue
    n = (c.get("return_per_trade") or [0])[0]
    rows.append((v["strategy_name"], v["symbol"], n, c["replay_mean_r"], c["random_mean_r"]))
a = np.array([[r[2], r[3], r[4]] for r in rows], float)
n, rep, rnd = a.T
edge = rep - rnd
print(f"pairs {len(rows)}; trades {int(n.sum())}")
w = n / n.sum()
print(f"strategy R per trade (net of spread):  median {np.median(rep):+.3f}  trade-weighted {np.sum(w*rep):+.3f}")
print(f"same trades at random weeks:           median {np.median(rnd):+.3f}  trade-weighted {np.sum(w*rnd):+.3f}   (= cost + drift)")
print(f"timing edge (strategy - random):       median {np.median(edge):+.3f}  trade-weighted {np.sum(w*edge):+.3f}  positive in {np.mean(edge>0):.0%} of pairs")
print(f"pairs whose random baseline is already positive (drift): {np.mean(rnd>0):.0%}")
by = defaultdict(list)
for (s, y, nn, r1, r0) in rows: by[s].append((nn, r1, r0))
print(f"\n{'strategy':22} {'trades':>7} {'R/trade':>8} {'random':>8} {'edge':>7}")
out = []
for s, L in by.items():
    L = np.array(L, float); ww = L[:, 0] / L[:, 0].sum()
    out.append((np.sum(ww*(L[:,1]-L[:,2])), s, int(L[:,0].sum()), np.sum(ww*L[:,1]), np.sum(ww*L[:,2])))
for e, s, nn, r1, r0 in sorted(out, reverse=True):
    print(f"{s:22} {nn:7d} {r1:+8.3f} {r0:+8.3f} {e:+7.3f}")
