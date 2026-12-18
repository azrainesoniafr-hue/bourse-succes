"""Read the 77 botcore validate outputs of PLAN.md once: verdict table + the prompt's mission-3 rule (descriptive only).

Usage: python read_results.py <folder of <RULE>_<SYMBOL>.json>
Thresholds mirror backend/strategy_validation/validator.py (2026-12-18); the verdict is the stored tests.approved.
"""
import json
import math
import sys
from pathlib import Path

RULES = ["PROP_TURTLE_SOUP", "PROP_ASIAN_BREAKOUT", "PROP_NR7", "PROP_DONCHIAN", "PROP_RSI2", "PROP_IBS", "PROP_TTM_SQUEEZE"]
SYMBOLS = ["EURJPY", "XAGUSD", "US30.cash", "USOIL.cash", "UKOIL.cash", "BTCUSD", "AUDUSD", "USDCAD", "USDCHF",
           "NZDUSD", "AUDJPY"]
YEAR = 365.25 * 86400


def criteria(d):
    """Pass/fail of backtest criteria 1-11 (10 and 11: some FTMO risk passes both)."""
    t = d["tests"]
    return [t["in_sample_sharpe"] >= 0.5, t["in_sample_p_value"] < 0.05,
            t["walk_forward_pass_rate"] >= 0.5 and t["walk_forward_windows_traded"] >= 12,
            t["walk_forward_p_value"] < 0.05, t["deflated_sharpe"] >= 0.95, t["years_positive_share"] >= 0.6,
            t["without_best5_pnl"] > 0, t["random_entries_p_value"] < 0.05, t["exits_20pct_positive_share"] >= 0.75,
            d["ftmo_risk_pct"] is not None, d["ftmo_risk_pct"] is not None]


def r_multiples(pt):
    """R of each trade from its % return, replaying the validator's sizing (1 %, 0.5 % under the start balance)."""
    cap, out = 10_000.0, []
    for ret in pt["ret"]:
        pnl = ret / 100 * 10_000
        out.append(pnl / (min(cap, 10_000) * (0.01 if cap >= 10_000 else 0.005)))
        cap += pnl
    return out


def mission3(pt):
    """Last 30 % of the trades: >= 80, PF >= 1.25, annual Sharpe > 0.8, max DD < 5 % at 0.5 % risk (10 R)."""
    r, entry = r_multiples(pt), pt["entry"]
    k = int(len(r) * 0.7)
    oos, span = r[k:], (entry[-1] - entry[k]) / YEAR if len(r) - k > 1 else 0
    if len(oos) < 2 or span <= 0:
        return len(oos), None, None, None, False
    mean = sum(oos) / len(oos)
    sd = math.sqrt(sum((x - mean) ** 2 for x in oos) / (len(oos) - 1))
    loss = -sum(x for x in oos if x < 0)
    pf = sum(x for x in oos if x > 0) / loss if loss > 0 else math.inf
    sharpe = mean / sd * math.sqrt(len(oos) / span) if sd > 0 else 0.0
    eq = peak = dd = 0.0
    for x in oos:
        eq += x * 0.5
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return len(oos), pf, sharpe, dd, len(oos) >= 80 and pf >= 1.25 and sharpe > 0.8 and dd < 5.0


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
            t, (n, mean, sd) = d["tests"], (d["controls"]["r_per_trade"] + [None, None, None])[:3]
            tstat = mean / sd * math.sqrt(n) if n and sd else 0.0
            m3 = mission3(d["portfolio_trades"]) if n else (0, None, None, None, False)
            rows.append((rule, sym, n, t["in_sample_win_rate"], mean, tstat, sum(criteria(d)) if n else 0,
                         t["deflated_sharpe"], t["approved"], d["ftmo_risk_pct"], m3))
    print("| Rule | Symbol | Trades | Win % | R/trade | t | Criteria 1-11 | DSR | FTMO risk | Approved | "
          "Last 30 %: trades, PF, Sharpe, DD % | Mission-3 rule |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for rule, sym, n, wr, mean, tstat, ok, dsr, app, risk, (k, pf, sh, dd, m3) in rows:
        last = f"{k}, {pf:.2f}, {sh:.2f}, {dd:.1f}" if pf is not None else f"{k}, -, -, -"
        print(f"| {rule[5:]} | {sym} | {n} | {wr:.0f} | {mean if mean is not None else 0:+.3f} | {tstat:+.2f} | {ok}/11 | "
              f"{dsr:.4f} | {risk if risk is not None else '-'} | {'YES' if app else 'no'} | {last} | {'pass' if m3 else '-'} |")
    approved = [r for r in rows if r[8]]
    traded = [r for r in rows if r[2] >= 30]
    print(f"\n{len(rows)} pairs read, {len(missing)} missing/errors {missing}")
    print(f"approved {len(approved)}; >= 30 trades {len(traded)}, of which positive {sum(r[4] > 0 for r in traded)}, "
          f"t > 1.645: {sum(r[5] > 1.645 for r in traded)}, best t {max((r[5] for r in rows), default=0):.2f}; "
          f"mission-3 rule passes {sum(r[10][4] for r in rows)}")
    mean_all = [r[4] for r in traded]
    if mean_all:
        print(f"mean R a trade over pairs with >= 30 trades: {sum(mean_all) / len(mean_all):+.3f}")


if __name__ == "__main__":
    main(sys.argv[1])
