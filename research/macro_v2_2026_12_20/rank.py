"""'Paper-Ready' out-of-sample ranking of PLAN.md (descriptive, not an approval).

Usage: python rank.py <nightly.jsonl> <folder of <RULE>_<SYMBOL>.json> [<folder> ...]
nightly.jsonl: one validation document a line (strategy_name, symbol, portfolio_trades, tests), mongoexport.
"""
import json
import math
import random
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "prop_rules_ftmo_2026_12_18"))
from read_results import criteria, r_multiples  # noqa: E402  the validator's sizing replayed, as for the 77

CUT = datetime(2024, 10, 17, tzinfo=timezone.utc).timestamp()
END = datetime(2026, 11, 7, tzinfo=timezone.utc).timestamp()
YEARS = (END - CUT) / (365.25 * 86400)
RISK = 0.5  # % of the account a trade


def metrics(r):
    """(trades, annual Sharpe, profit factor, max DD % at 0.5 % risk)"""
    n = len(r)
    if n < 2:
        return n, 0.0, 0.0, 0.0
    mean = sum(r) / n
    sd = math.sqrt(sum((x - mean) ** 2 for x in r) / (n - 1))
    loss = -sum(x for x in r if x < 0)
    pf = sum(x for x in r if x > 0) / loss if loss > 0 else math.inf
    eq = peak = dd = 0.0
    for x in r:
        eq += x * RISK
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return n, (mean / sd * math.sqrt(n / YEARS) if sd > 0 else 0.0), pf, dd


def ready(m):
    n, sharpe, pf, dd = m
    return n >= 30 and sharpe >= 1.0 and pf >= 1.20 and dd < 5.0


def t_stat(r):
    if len(r) < 2:
        return 0.0
    mean = sum(r) / len(r)
    sd = math.sqrt(sum((x - mean) ** 2 for x in r) / (len(r) - 1))
    return mean / sd * math.sqrt(len(r)) if sd > 0 else 0.0


def load(argv):
    docs = [json.loads(line) for line in open(argv[0], encoding="utf-8") if line.strip()]
    for folder in argv[1:]:
        for p in sorted(Path(folder).glob("*.json")):
            d = json.loads(p.read_text())
            if not d.get("error"):
                docs.append(d)
    return docs


def main(argv):
    rows = []
    for d in load(argv):
        pt = d.get("portfolio_trades") or {}
        if not pt.get("ret"):
            continue
        r = r_multiples(pt)
        oos = [(x, e, xt) for x, e, xt in zip(r, pt["entry"], pt["exit"]) if e >= CUT]
        is_r = [x for x, e in zip(r, pt["entry"]) if e < CUT]
        rows.append({"name": f"{d['strategy_name']} {d['symbol']}", "oos": [x for x, _, _ in oos],
                     "days": [int(xt // 86400) for _, _, xt in oos], "is_r": is_r,
                     "criteria": sum(criteria(d)), "approved": bool(d["tests"].get("approved"))})
    seen = defaultdict(int)
    for x in rows:
        seen[x["name"]] += 1
    dup = [k for k, v in seen.items() if v > 1]
    assert not dup, f"pairs read twice: {dup}"

    rng = random.Random(20261220)
    expected = 0.0
    for x in rows:
        x["m"] = metrics(x["oos"])
        if len(x["oos"]) >= 30:
            expected += sum(ready(metrics([v if rng.random() < 0.5 else -v for v in x["oos"]])) for _ in range(200)) / 200
    kept = sorted((x for x in rows if ready(x["m"])), key=lambda x: -x["m"][1])
    print(f"{len(rows)} pairs with trades; {sum(len(x['oos']) >= 30 for x in rows)} with >= 30 OOS trades; "
          f"Paper-Ready rule kept {len(kept)}; expected from zero edge (random signs) {expected:.1f}\n")
    print("| Pair | OOS trades | OOS Sharpe | PF | Max DD % at 0.5 % | IS trades, R, t | Criteria 1-11 | Approved |")
    print("|---|---|---|---|---|---|---|---|")
    for x in kept:
        n, sh, pf, dd = x["m"]
        ir = x["is_r"]
        print(f"| {x['name']} | {n} | {sh:.2f} | {pf:.2f} | {dd:.1f} | {len(ir)}, "
              f"{(sum(ir) / len(ir) if ir else 0):+.3f}, {t_stat(ir):+.2f} | {x['criteria']}/11 | "
              f"{'YES' if x['approved'] else 'no'} |")

    def daily(x):
        out = defaultdict(float)
        for v, day in zip(x["oos"], x["days"]):
            out[day] += v
        return out

    def corr(a, b):
        days = sorted(set(a) | set(b))
        u, v = [a.get(k, 0.0) for k in days], [b.get(k, 0.0) for k in days]
        mu, mv = sum(u) / len(u), sum(v) / len(v)
        cov = sum((p - mu) * (q - mv) for p, q in zip(u, v))
        su, sv = math.sqrt(sum((p - mu) ** 2 for p in u)), math.sqrt(sum((q - mv) ** 2 for q in v))
        return cov / (su * sv) if su > 0 and sv > 0 else 0.0

    chosen = []
    for x in kept:
        if len(chosen) == 5:
            break
        if all(abs(corr(daily(x), daily(c))) < 0.70 for c in chosen):
            chosen.append(x)
    print(f"\nChosen ({len(chosen)}): {[c['name'] for c in chosen]}")
    if chosen:
        allr = sorted((day, v) for c in chosen for v, day in zip(c["oos"], c["days"]))
        m = metrics([v for _, v in allr])
        print(f"Their OOS trades together (summed, no position cap): {m[0]} trades, Sharpe {m[1]:.2f}, PF {m[2]:.2f}, "
              f"max DD {m[3]:.1f} % at 0.5 %, total {sum(v for _, v in allr) * RISK:+.1f} %")


if __name__ == "__main__":
    main(sys.argv[1:])
