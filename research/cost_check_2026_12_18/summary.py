"""Compare the three cost scenarios (base = the bot's model, real = FTMO's measured costs, zero = no cost)."""
import json, math, pathlib, collections

HERE = pathlib.Path(__file__).resolve().parent
pairs = [l.split() for l in open(HERE / "pairs.txt") if l.strip()]
rows = collections.defaultdict(dict)
for sc in ("base", "real", "zero"):
    for name, sym in pairs:
        f = HERE / "out" / sc / f"{name}_{sym}.json"
        if not f.exists():
            continue
        d = json.load(open(f))
        n, m, sd = (d.get("controls") or {}).get("r_per_trade") or [0, 0.0, 0.0]
        t = m / sd * math.sqrt(n) if n > 1 and sd > 0 else 0.0
        rows[(name, sym)][sc] = dict(n=n, m=m, t=t, dsr=d["tests"].get("deflated_sharpe") or 0.0,
                                     bt=d["tests"].get("backtest_approved"), ok=d["tests"].get("approved"),
                                     ftmo=d.get("ftmo_risk_pct"))

print(f"{'scenario':8} {'pairs':>5} {'>=30 tr':>7} {'trades':>8} {'mean R':>7} {'R>0':>5} {'t>=2':>5} {'t>=3':>5} {'t>=4':>5} {'max t':>6} {'max DSR':>7} {'bt ok':>5} {'appr':>5}")
for sc in ("base", "real", "zero"):
    r = [v[sc] for v in rows.values() if sc in v]
    big = [x for x in r if x["n"] >= 30]
    tr = sum(x["n"] for x in big)
    mean = sum(x["n"] * x["m"] for x in big) / max(tr, 1)
    print(f"{sc:8} {len(r):5} {len(big):7} {tr:8} {mean:+7.3f} {sum(x['m'] > 0 for x in big):5} {sum(x['t'] >= 2 for x in big):5} "
          f"{sum(x['t'] >= 3 for x in big):5} {sum(x['t'] >= 4 for x in big):5} {max(x['t'] for x in big):6.2f} "
          f"{max(x['dsr'] for x in r):7.4f} {sum(bool(x['bt']) for x in r):5} {sum(bool(x['ok']) for x in r):5}")

print("\nBest 12 pairs by t at real costs (>= 30 trades): trades, mean R, t  base -> real -> zero, DSR real")
best = sorted((k for k, v in rows.items() if "real" in v and v["real"]["n"] >= 30), key=lambda k: -rows[k]["real"]["t"])[:12]
for k in best:
    v = rows[k]
    s = " -> ".join(f"{v[sc]['n']} {v[sc]['m']:+.3f} t {v[sc]['t']:.2f}" for sc in ("base", "real", "zero") if sc in v)
    print(f"  {k[0]:24} {k[1]:11} {s}   DSR {v['real']['dsr']:.4f} ftmo {v['real']['ftmo']}")

print("\nMean R a trade by symbol (trade-weighted, pairs >= 30 trades): base / real / zero")
by = collections.defaultdict(lambda: collections.defaultdict(lambda: [0, 0.0]))
for (name, sym), v in rows.items():
    for sc, x in v.items():
        if x["n"] >= 30:
            by[sym][sc][0] += x["n"]; by[sym][sc][1] += x["n"] * x["m"]
for sym in sorted(by):
    print(f"  {sym:11}", "  ".join(f"{by[sym][sc][1] / by[sym][sc][0]:+.3f}" if by[sym][sc][0] else "   -  " for sc in ("base", "real", "zero")))
