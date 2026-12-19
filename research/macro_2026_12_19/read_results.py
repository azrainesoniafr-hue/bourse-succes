"""Read the 36 botcore validate outputs of PLAN.md once: verdict + split at 2024-10-17 (descriptive only).

Usage: python read_results.py <folder of <RULE>_<SYMBOL>.json>
Thresholds mirror backend/strategy_validation/validator.py (2026-12-19); the verdict is the stored tests.approved.
"""
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "prop_rules_ftmo_2026_12_18"))
from read_results import criteria, r_multiples  # noqa: E402  same thresholds and sizing replay as the 77

RULES = ["MACRO_RATE_DOLLAR", "MACRO_RELEASE_DRIFT"]
SYMBOLS = ["EURUSD", "GBPUSD", "USDJPY", "EURJPY", "GBPJPY", "XAUUSD", "XAGUSD", "US30.cash", "US100.cash",
           "AUDUSD", "NZDUSD", "US500.cash", "USDCAD", "USDCHF", "AUDJPY", "BTCUSD", "USOIL.cash", "UKOIL.cash"]
CUT = datetime(2024, 10, 17, tzinfo=timezone.utc).timestamp()


def stats(r):
    """(trades, mean R, t)"""
    if len(r) < 2:
        return len(r), (r[0] if r else 0.0), 0.0
    mean = sum(r) / len(r)
    sd = math.sqrt(sum((x - mean) ** 2 for x in r) / (len(r) - 1))
    return len(r), mean, mean / sd * math.sqrt(len(r)) if sd > 0 else 0.0


def main(folder):
    rows, missing = [], []
    for rule in RULES:
        for sym in SYMBOLS:
            p = Path(folder) / f"{rule}_{sym}.json"
            try:
                d = json.loads(p.read_text())
            except (OSError, ValueError):
                missing.append(p.name)
                continue
            if d.get("error"):
                missing.append(f"{p.name}: {d['error']}")
                continue
            t, pt = d["tests"], d["portfolio_trades"]
            r = r_multiples(pt) if pt["ret"] else []
            split = [stats([x for x, e in zip(r, pt["entry"]) if (e < CUT) == is_]) for is_ in (True, False)]
            rows.append((rule, sym, stats(r), t["in_sample_win_rate"], sum(criteria(d)) if r else 0,
                         t["deflated_sharpe"], d["ftmo_risk_pct"], t["approved"], split))
    print("| Rule | Symbol | Trades | Win % | R/trade | t | IS to 2024-10-17: trades, R, t | OOS after: trades, R, t "
          "| Criteria 1-11 | DSR | FTMO risk | Approved |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for rule, sym, (n, mean, tt), wr, ok, dsr, risk, app, (a, b) in rows:
        print(f"| {rule[6:]} | {sym} | {n} | {wr:.0f} | {mean:+.3f} | {tt:+.2f} | {a[0]}, {a[1]:+.3f}, {a[2]:+.2f} | "
              f"{b[0]}, {b[1]:+.3f}, {b[2]:+.2f} | {ok}/11 | {dsr:.4f} | {risk if risk is not None else '-'} | "
              f"{'YES' if app else 'no'} |")
    traded = [x for x in rows if x[2][0] >= 30]
    print(f"\n{len(rows)} pairs read, {len(missing)} missing/errors {missing}")
    print(f"approved {sum(x[7] for x in rows)}; >= 30 trades {len(traded)}, positive {sum(x[2][1] > 0 for x in traded)}, "
          f"t > 1.645 {sum(x[2][2] > 1.645 for x in traded)}, best t {max((x[2][2] for x in rows), default=0):.2f}")
    both = [x for x in traded if x[8][0][2] > 1.645 and x[8][1][1] > 0]
    print(f"IS t > 1.645 and OOS R > 0: {len(both)} {[(x[0], x[1]) for x in both]}")
    for rule in RULES:
        m = [x[2][1] for x in traded if x[0] == rule]
        if m:
            print(f"{rule}: mean R a trade over its pairs with >= 30 trades {sum(m) / len(m):+.3f} ({len(m)} pairs)")


if __name__ == "__main__":
    main(sys.argv[1])
