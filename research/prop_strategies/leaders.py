"""Ichimoku on gold, H1 and H4: the one codable method named on FTMO's leaderboard profiles. Research only.

Rule, window and decision rule were written in PLAN.md ("Second extension of 2026-11-10") and committed
(ff5b84f) before this file ran. Textbook settings (9, 26, 52), no grid. The trader's own rules are not published.
    python leaders.py [--check]
"""
import json
import sys

import numpy as np
import pandas as pd

from analysis import HERE, PERIODS, deflated_sharpe, save_json
from engine import Market, run, to_m15
from leads import row_of
from rules import _htf, _htf_entries, blank
from year2026 import describe

START, END = pd.Timestamp("2013-01-01"), pd.Timestamp("2026-10-31")
Y26 = (pd.Timestamp("2026-01-01"), pd.Timestamp("2026-11-01"))
ALPHA, N_TRIALS = 0.05 / 2, 2615
MIN_TRADES = {"1h": 200, "4h": 100}


def mid(h, l, n):
    return (pd.Series(h).rolling(n).max().to_numpy() + pd.Series(l).rolling(n).min().to_numpy()) / 2


def lag26(x):
    return np.r_[np.full(26, np.nan), x[:-26]]


def ichimoku(m: Market, tf: str):
    """Tenkan/Kijun cross on the right side of the cloud, confirmed by the close of 26 bars earlier."""
    sig = blank(m)
    b, nxt, o, h, l, c = _htf(m, tf)
    tenkan, kijun = mid(h, l, 9), mid(h, l, 26)
    span_a, span_b = lag26((tenkan + kijun) / 2), lag26(mid(h, l, 52))     # the cloud drawn over bar t
    ok = np.isfinite(tenkan) & np.isfinite(kijun)
    above = tenkan > kijun
    turn = np.r_[False, (above[1:] != above[:-1]) & ok[1:] & ok[:-1]]
    up, dn = turn & above, turn & ~above
    long_ = up & (c > np.maximum(span_a, span_b)) & (c > lag26(c))
    short = dn & (c < np.minimum(span_a, span_b)) & (c < lag26(c))
    ks = np.flatnonzero(long_ | short)
    d = np.where(long_[ks], 1, -1)
    lo26, hi26 = pd.Series(l).rolling(26).min().to_numpy(), pd.Series(h).rolling(26).max().to_numpy()
    _htf_entries(m, sig, nxt, ks, d, np.where(d > 0, lo26[ks], hi26[ks]), np.full(len(ks), np.nan), max_per_day=10)
    sig["exit_long"] = to_m15(m.n, nxt, dn).astype(bool)
    sig["exit_short"] = to_m15(m.n, nxt, up).astype(bool)
    sig["block"] = m.news_block()
    sig["_bars"] = (b, nxt, tenkan, kijun, span_a, span_b)
    return sig


def verdict(tf, tr, tr_costs):
    r, mm = row_of(tr, START, END)
    sub = [row_of(tr, max(a, START), b)[0]["expectancy_r"] for a, b in PERIODS.values()]
    costs = row_of(tr_costs, START, END)[0]["expectancy_r"]
    checks = {f"a_{MIN_TRADES[tf]}_trades": bool(r["trades"] >= MIN_TRADES[tf]),
              "b_positive_p_under_0.025": bool(r["expectancy_r"] > 0 and r["p_value"] < ALPHA),
              "c_positive_in_each_period": bool(all(x > 0 for x in sub)),
              "d_positive_with_costs_x1.5_x2": bool(costs > 0)}
    sr_std = json.load(open(HERE / "results" / "phase4_meta.json"))["sr_std_daily"]
    args = (mm["sr_daily"], N_TRIALS)
    return {"test": f"ichimoku XAUUSD {tf}", "window": f"{START.date()} to {END.date()}", **r,
            "parts_expectancy": [round(float(x), 4) for x in sub], "expectancy_costs_x1.5_x2": costs, **checks,
            "dsr_trial_dispersion": deflated_sharpe(*args, sr_std, mm["n_days"], mm["skew"], mm["kurt"]),
            "dsr_noise_only": deflated_sharpe(*args, 1 / np.sqrt(mm["n_days"]), mm["n_days"], mm["skew"], mm["kurt"]),
            "verdict": "lead for a paper forward test" if all(checks.values()) else "rejected"}


def check():
    for tf in ("1h", "4h"):
        full, part = Market("XAUUSD", "2019-01-01", "2022-07-01"), Market("XAUUSD", "2019-01-01", "2022-01-15")
        a, b = ichimoku(full, tf), ichimoku(part, tf)
        k = part.n - 40
        for key in ("entry", "sl", "exit_long", "exit_short"):
            assert np.allclose(a[key][:k].astype(float), b[key][:k].astype(float), equal_nan=True), (tf, key)
        tr = run(full, a)
        bars, nxt, tenkan, kijun, span_a, span_b = a["_bars"]
        h, l, c = (bars[x].to_numpy() for x in "hlc")
        for q in (3, len(tr) // 2, len(tr) - 3):                    # three trades rebuilt from the raw bars
            e, d = int(tr["e"].iloc[q]), int(tr["dir"].iloc[q])
            t = np.flatnonzero(nxt == e)[-1]                         # the signal bar closes where the entry bar opens
            tk = lambda j: (h[j - 8:j + 1].max() + l[j - 8:j + 1].min()) / 2      # noqa: E731
            kj = lambda j: (h[j - 25:j + 1].max() + l[j - 25:j + 1].min()) / 2    # noqa: E731
            sb = (h[t - 26 - 51:t - 26 + 1].max() + l[t - 26 - 51:t - 26 + 1].min()) / 2
            sa = (tk(t - 26) + kj(t - 26)) / 2
            assert (tk(t) > kj(t)) == (d > 0) and (tk(t - 1) > kj(t - 1)) != (d > 0), (tf, q)
            assert (c[t] > max(sa, sb) and c[t] > c[t - 26]) if d > 0 else (c[t] < min(sa, sb) and c[t] < c[t - 26]), (tf, q)
            stop = l[t - 25:t + 1].min() if d > 0 else h[t - 25:t + 1].max()
            assert abs(a["sl"][e] - stop) < 1e-9 and abs(span_a[t] - sa) < 1e-9 and abs(span_b[t] - sb) < 1e-9
        ov = (tr["entry_time"].to_numpy()[1:] < tr["exit_time"].to_numpy()[:-1]).sum()
        assert ov == 0 and (tr["risk"] > 0).all() and len(tr) > 30, (tf, ov, len(tr))
        print(f"ichimoku {tf}: look-ahead, three hand-built signals and one-position checks ok ({len(tr)} trades on the check span)")


def main():
    pd.set_option("display.width", 250)
    m = Market("XAUUSD")
    summary, years, verdicts, acct = [], [], [], []
    for tf in ("1h", "4h"):
        sig = ichimoku(m, tf)
        tr, stress = run(m, sig), run(m, sig, spread_mult=1.5, slip_mult=2.0)
        tr.to_pickle(HERE / "data" / "trades_leads" / f"ichimoku_{tf}.pkl")
        for vname, v in (("base", tr), ("costs_x1.5_x2", stress), ("long_only", tr[tr["dir"] > 0]), ("short_only", tr[tr["dir"] < 0])):
            for wname, (a, b) in {"verdict_window": (START, END), "study_test_2023-11_2026-10": PERIODS["TEST"],
                                  "year_2026": (Y26[0], END)}.items():
                summary.append({"test": f"ichimoku {tf}", "variant": vname, "window": wname, **row_of(v, a, b)[0]})
        g = tr.groupby(tr["entry_time"].dt.year)["r"]
        years += [{"test": f"ichimoku {tf}", "year": y, "trades": int(g.size()[y]), "expectancy_r": float(g.mean()[y]),
                   "net_r": float(g.sum()[y])} for y in g.groups]
        hold = (tr["exit_time"] - tr["entry_time"]).dt.total_seconds() / 3600
        verdicts.append({**verdict(tf, tr, stress), "median_hours_held": float(hold.median()),
                         "swap_r_per_trade": float(tr["swap_r"].mean()), "stops": int((tr["why"] == 1).sum())})
        y26 = tr[(tr["entry_time"] >= Y26[0]) & (tr["entry_time"] < Y26[1])].sort_values("entry_time")
        acct += [{"test": f"ichimoku {tf}", "risk_pct": risk, **describe(y26, risk)} for risk in (0.5, 1.0)]
    S, Y, A = pd.DataFrame(summary), pd.DataFrame(years), pd.DataFrame(acct)
    S.to_csv(HERE / "results" / "leaders_ichimoku_summary.csv", index=False)
    Y.to_csv(HERE / "results" / "leaders_ichimoku_years.csv", index=False)
    A.to_csv(HERE / "results" / "leaders_ichimoku_2026_account.csv", index=False)
    save_json(verdicts, HERE / "results" / "leaders_ichimoku_verdict.json")
    cols = ["test", "variant", "window", "trades", "expectancy_r", "profit_factor", "win_rate", "avg_rr", "net_r", "max_dd_r",
            "worst_day_r", "sharpe", "t_stat", "p_value"]
    print(S[cols].round(3).to_string(index=False))
    print("\nby year\n" + Y.pivot_table(index="year", columns="test", values=["trades", "expectancy_r", "net_r"]).round(3).to_string())
    print("\n2026-01 to 2026-10 under FTMO limits and the kill switch, % of the account\n" + A.round(2).to_string(index=False))
    print("\n" + json.dumps(verdicts, indent=1, default=str))


if __name__ == "__main__":
    check() if "--check" in sys.argv else main()
