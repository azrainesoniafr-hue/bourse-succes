"""Validation before and after the live sizing: python val_compare.py <folder with valall/, valsmc/ and valall_before.json>."""
import collections, glob, json, sys
import numpy as np
S = sys.argv[1]
files = sorted(glob.glob(S + "/valall/*.jsonl")) + sorted(glob.glob(S + "/valsmc/*.jsonl"))
new = {(r["strategy"], r["symbol"]): r["tests"] for f in files for r in map(json.loads, open(f)) if not r["error"]}
old = {(r["strategy_name"], r["symbol"]): r["tests"] for r in json.load(open(S + "/valall_before.json"))
       if str(r["validated_at"]).startswith("2026-11-25") and not r["error"]}
print("paires avec resultat: avant", len(old), "apres", len(new), "communes", len(set(old) & set(new)), "manquantes", set(old) ^ set(new))
keys = sorted(set(old) & set(new))
f = lambda d, k, n: float(d[k].get(n) or 0)
for n in ("in_sample_trades", "in_sample_sharpe", "walk_forward_sharpe", "walk_forward_pass_rate", "deflated_sharpe", "max_drawdown"):
    a = np.array([f(old, k, n) for k in keys]); b = np.array([f(new, k, n) for k in keys])
    print(f"{n:24s} moy avant {a.mean():9.3f} apres {b.mean():9.3f} | mediane {np.median(a):8.3f} -> {np.median(b):8.3f} | monte {int((b > a).sum())} baisse {int((b < a).sum())} egal {int((a == b).sum())}")
print("approuvees avant", sum(bool(old[k].get("approved")) for k in keys), "apres", sum(bool(new[k].get("approved")) for k in keys))
for n in ("in_sample_sharpe", "walk_forward_sharpe"):
    up = [k for k in keys if f(old, k, n) <= 0 < f(new, k, n)]; dn = [k for k in keys if f(old, k, n) > 0 >= f(new, k, n)]
    print(n, "positives avant", sum(f(old, k, n) > 0 for k in keys), "apres", sum(f(new, k, n) > 0 for k in keys), "| passe positif", up, "| passe negatif", dn)
TH = dict(IS=lambda t: t["in_sample_sharpe"] >= .5, ISp=lambda t: t["in_sample_p_value"] <= .05, WFp=lambda t: t["walk_forward_p_value"] <= .15,
          pass_=lambda t: t["walk_forward_pass_rate"] >= .5)
for lab, d in (("avant", old), ("apres", new)):
    print(lab, "franchissent:", {n: sum(bool(g(d[k])) for k in keys) for n, g in TH.items()}, "les 4:", [k for k in keys if all(g(d[k]) for g in TH.values())])
tr = sorted(((f(new, k, "in_sample_trades") - f(old, k, "in_sample_trades"), k, f(old, k, "in_sample_trades"), f(new, k, "in_sample_trades")) for k in keys))
print("baisses de trades les plus fortes"); [print("  ", x) for x in tr[:12]]
print("hausses"); [print("  ", x) for x in tr[-5:]]
best = sorted(keys, key=lambda k: -f(new, k, "deflated_sharpe"))[:12]
print("meilleures apres (DSR)")
for k in best:
    o, n = old[k], new[k]
    print(f"  {k[0]:22s} {k[1]:10s} trades {o['in_sample_trades']}->{n['in_sample_trades']}  IS {o['in_sample_sharpe']:.2f}->{n['in_sample_sharpe']:.2f} (p {n['in_sample_p_value']:.3f})  WF {o['walk_forward_sharpe']:.2f}->{n['walk_forward_sharpe']:.2f} (p {n['walk_forward_p_value']:.3f}, pass {n['walk_forward_pass_rate']:.2f})  DSR {o['deflated_sharpe']:.3f}->{n['deflated_sharpe']:.3f}  DD {n['max_drawdown']:.1f}")
by = collections.defaultdict(list)
for k in keys: by[k[0]].append((f(old, k, "in_sample_sharpe"), f(new, k, "in_sample_sharpe"), f(old, k, "walk_forward_sharpe"), f(new, k, "walk_forward_sharpe"), f(old, k, "in_sample_trades"), f(new, k, "in_sample_trades")))
print("par strategie: IS av/ap, WF av/ap, trades av/ap (moyennes sur les symboles)")
for s, v in sorted(by.items(), key=lambda x: -np.mean([y[3] for y in x[1]])):
    m = np.mean(v, axis=0); print(f"  {s:24s} {m[0]:6.2f} {m[1]:6.2f}  {m[2]:6.2f} {m[3]:6.2f}  {m[4]:7.0f} {m[5]:7.0f}")
print("refusees ou en baisse >= 5 % des trades")
for k in keys:
    a, b = f(old, k, "in_sample_trades"), f(new, k, "in_sample_trades")
    if a and abs(b - a) / a >= .05: print("  ", k, int(a), "->", int(b), f"IS {f(old,k,'in_sample_sharpe'):.2f} -> {f(new,k,'in_sample_sharpe'):.2f}")
