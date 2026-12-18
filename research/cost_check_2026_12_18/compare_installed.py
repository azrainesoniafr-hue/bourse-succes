"""Old costs (d9f282e base run) vs the bot's validation with 4a403e1's costs, per pair and overall.
Usage: python compare.py <recost/out dir> <night.json> <after.json>"""
import json, math, sys, collections

out, night_f, after_f = sys.argv[1:4]


def row(n, m, sd, tests, ftmo):
    t = m / sd * math.sqrt(n) if n > 1 and sd > 0 else 0.0
    return dict(n=n, m=m, t=t, dsr=tests.get("deflated_sharpe") or 0.0, ok=bool(tests.get("approved")),
                bt=bool(tests.get("backtest_approved")), ftmo=ftmo)


rows = collections.defaultdict(dict)
pairs = set()
for name, f in (("night", night_f), ("new", after_f)):
    for d in json.load(open(f)):
        rpt = (d.get("controls") or {}).get("r_per_trade")
        if not rpt or not str(d.get("validated_at", "")).startswith("2026-12-18"):
            continue
        k = (d["strategy_name"], d["symbol"])
        pairs.add(k)
        rows[k][name] = row(*rpt, d.get("tests") or {}, d.get("ftmo_risk_pct"))
for k in pairs:
    for sc in ("base", "real", "zero"):
        try:
            d = json.load(open(f"{out}/{sc}/{k[0]}_{k[1]}.json"))
        except (OSError, ValueError):
            continue
        rpt = (d.get("controls") or {}).get("r_per_trade")
        if rpt:
            rows[k][sc] = row(*rpt, d["tests"], d.get("ftmo_risk_pct"))

SC = ("base", "night", "new", "real", "zero")
print(f"{'run':6} {'pairs':>5} {'>=30':>5} {'trades':>8} {'mean R':>7} {'R>0':>4} {'t>=2':>4} {'t>=3':>4} {'max t':>6} {'max DSR':>7} {'bt ok':>5} {'appr':>4}")
for sc in SC:
    r = [v[sc] for v in rows.values() if sc in v]
    big = [x for x in r if x["n"] >= 30]
    if not big:
        continue
    tr = sum(x["n"] for x in big)
    mean = sum(x["n"] * x["m"] for x in big) / tr
    print(f"{sc:6} {len(r):5} {len(big):5} {tr:8} {mean:+7.3f} {sum(x['m'] > 0 for x in big):4} {sum(x['t'] >= 2 for x in big):4} "
          f"{sum(x['t'] >= 3 for x in big):4} {max(x['t'] for x in big):6.2f} {max(x['dsr'] for x in r):7.4f} "
          f"{sum(x['bt'] for x in r):5} {sum(x['ok'] for x in r):4}")

# same pairs in both runs, so the change is the costs and not which pairs reach 30 trades
both = [k for k, v in rows.items() if "base" in v and "new" in v and v["base"]["n"] >= 30 and v["new"]["n"] >= 30]
d = [rows[k]["new"]["m"] - rows[k]["base"]["m"] for k in both]
print(f"\nSame {len(both)} pairs (>= 30 trades in both): mean R per pair base {sum(rows[k]['base']['m'] for k in both)/len(both):+.4f}"
      f" -> new {sum(rows[k]['new']['m'] for k in both)/len(both):+.4f}; better on {sum(x > 0 for x in d)}, worse on {sum(x < 0 for x in d)}")

print("\nMean R a trade by symbol (trade-weighted, pairs >= 30 trades): base -> new  (zero)")
by = collections.defaultdict(lambda: collections.defaultdict(lambda: [0, 0.0]))
for (name, sym), v in rows.items():
    for sc, x in v.items():
        if x["n"] >= 30:
            by[sym][sc][0] += x["n"]; by[sym][sc][1] += x["n"] * x["m"]
f = lambda s, sc: f"{by[s][sc][1] / by[s][sc][0]:+.3f}" if by[s][sc][0] else "   -  "
for sym in sorted(by):
    print(f"  {sym:11} {f(sym, 'base')} -> {f(sym, 'new')}   ({f(sym, 'zero')})")

print("\nBest 12 pairs by t with the new costs (>= 30 trades): trades, mean R, t   base -> new")
best = sorted((k for k, v in rows.items() if "new" in v and v["new"]["n"] >= 30), key=lambda k: -rows[k]["new"]["t"])[:12]
for k in best:
    v = rows[k]
    s = " -> ".join(f"{v[sc]['n']} {v[sc]['m']:+.3f} t {v[sc]['t']:.2f}" for sc in ("base", "new") if sc in v)
    print(f"  {k[0]:26} {k[1]:11} {s}   DSR {v['new']['dsr']:.4f} ftmo {v['new']['ftmo']} bt {v['new']['bt']}")
