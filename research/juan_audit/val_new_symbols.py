"""Summary of the validation of the 10 symbols added on 2026-11-26 (FTMO bars, and US500 from HistData)."""
import collections
import glob
import json
import sys

rows = [json.loads(l) for f in sorted(glob.glob(sys.argv[1] + "/*.jsonl")) for l in open(f)]
print(len(rows), "tests", len({(r["symbol"], r["strategy"]) for r in rows}), "paires")
errs = collections.Counter((r["error"] or "")[:70] for r in rows if r["error"])
print("erreurs:", sum(errs.values()), dict(errs))
ok = [r for r in rows if not r["error"] and r["tests"]]
t = lambda r, k: float(r["tests"].get(k) or 0)
print("approuvees:", [(r["strategy"], r["symbol"]) for r in ok if r["tests"].get("approved")])
print("0 trade:", sorted((r["strategy"], r["symbol"]) for r in ok if not t(r, "in_sample_trades")))
TH = dict(IS=lambda r: t(r, "in_sample_sharpe") >= .5, ISp=lambda r: r["tests"]["in_sample_p_value"] < .05,
          WFp=lambda r: r["tests"]["walk_forward_p_value"] < .05, pass_=lambda r: t(r, "walk_forward_pass_rate") >= .5,
          DSR=lambda r: t(r, "deflated_sharpe") >= .95)
traded = [r for r in ok if t(r, "in_sample_trades")]
print("avec trades:", len(traded), "franchissent:", {n: sum(bool(g(r)) for r in traded) for n, g in TH.items()})
print("Sharpe IS > 0:", sum(t(r, "in_sample_sharpe") > 0 for r in traded), " WF > 0:", sum(t(r, "walk_forward_sharpe") > 0 for r in traded))
print("par symbole (paires avec trades, IS moyen, WF moyen, meilleure WF):")
for s in sorted({r["symbol"] for r in traded}):
    v = [r for r in traded if r["symbol"] == s]
    b = max(v, key=lambda r: t(r, "walk_forward_sharpe"))
    print(f"  {s:11s} {len(v):2d}  IS {sum(t(r, 'in_sample_sharpe') for r in v) / len(v):6.2f}  WF {sum(t(r, 'walk_forward_sharpe') for r in v) / len(v):6.2f}"
          f"  meilleure {b['strategy']} WF {t(b, 'walk_forward_sharpe'):.2f}")
print("meilleures (WF Sharpe):")
for r in sorted(traded, key=lambda r: -t(r, "walk_forward_sharpe"))[:12]:
    x = r["tests"]
    print(f"  {r['strategy']:22s} {r['symbol']:11s} trades {x['in_sample_trades']:5d} IS {x['in_sample_sharpe']:.2f} (p {x['in_sample_p_value']:.3f})"
          f" WF {x['walk_forward_sharpe']:.2f} (p {x['walk_forward_p_value']:.3f}, pass {x['walk_forward_pass_rate']:.2f}) DSR {x['deflated_sharpe']:.3f} DD {x['max_drawdown']:.1f}")
j = [r for r in traded if r["strategy"] == "JUAN_SWING_FIB"]
print("JUAN_SWING_FIB:")
for r in sorted(j, key=lambda r: r["symbol"]):
    x = r["tests"]
    print(f"  {r['symbol']:11s} trades {x['in_sample_trades']:4d} IS {x['in_sample_sharpe']:.2f} WF {x['walk_forward_sharpe']:.2f} pass {x['walk_forward_pass_rate']:.2f} DD {x['max_drawdown']:.1f}")
print("duree totale", sum(r["s"] for r in rows), "s ; plus long", max(rows, key=lambda r: r["s"])["s"], "s")
