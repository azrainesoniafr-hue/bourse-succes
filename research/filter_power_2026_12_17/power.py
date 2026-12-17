"""How often the validator, unchanged, approves a strategy whose real edge is known (synthetic trades on EURUSD's
FTMO bars, 2020-2026). Read-only: nothing stored. Only the 3 price-replay controls (random entries, stop/target
+-20 %, shuffled prices) are set to "passed": they ask whether the edge sits in the price path, which synthetic
trades cannot have, and a real entry edge passes them by construction."""
import json, logging, sys, time
import numpy as np, pandas as pd
sys.path.insert(0, "/app"); logging.disable(logging.WARNING)
from strategy_validation import validator as V
from strategy_validation.validator import StrategyValidator

COST_R = 0.05   # cost a trade in R, the bar of research/combos (memory): already netted in the mean below
sv = StrategyValidator()
prep = sv._prepare("RSI", "EURUSD")
df = prep[0]
sv._prepare = lambda name, sym: prep
sv._shuffled_prices = lambda *a, **k: 1.0
sv._optimise = lambda *a, **k: {"verdict": "not_run"}
sv._ftmo_attempts = lambda *a, **k: {}
state = {}

def simulate(**kw):
    trades = state["trades"]
    if kw.get("start_idx") is None:
        return list(trades)
    lo, hi = df.index[kw["start_idx"]], df.index[min(kw["end_idx"], len(df.index)) - 1]
    return [t for t in trades if lo <= t["entry_time"] <= hi]
sv._simulate = simulate

def controls(trades, df_m15, symbol):
    r = np.array([t["pnl"] / (t["lot_size"] * sum(V.stop_value_per_lot(symbol, t["entry_price"], t["initial_stop"]))) for t in trades])
    ret = np.array([t["return_pct"] for t in trades])
    return {"return_per_trade": [len(ret), float(ret.mean()), float(ret.std(ddof=1))],
            "r_per_trade": [len(r), float(r.mean()), float(r.std(ddof=1))], **V.year_controls(trades),
            "random_entries_p_value": 0.0, "exits_20pct_positive_share": 1.0}
sv._trade_controls = controls

def make(mean_r, per_year, seed, rr=2.0):
    rng = np.random.default_rng(seed)
    years = (df.index[-1] - df.index[0]).days / 365.25
    n = int(per_year * years)
    idx = np.sort(rng.choice(len(df.index) - 20, n, replace=False))
    p = (mean_r + 1 + COST_R) / (rr + 1)          # win rate giving that net mean at rr:1
    r = np.where(rng.random(n) < p, rr, -1.0) - COST_R
    lot, risk = 0.5, 100.0                          # 20 pips x 10 $ x 0.5 lot = 100 $ = 1 % of 10 000 $
    out = []
    for k, i in enumerate(idx):
        t = df.index[i]
        out.append({"entry_time": t, "exit_time": t + pd.Timedelta(hours=4), "pnl": float(r[k] * risk),
                    "return_pct": float(r[k] * risk / 100.0), "lot_size": lot, "entry_price": 1.1, "initial_stop": 1.098,
                    "stop_loss": 1.098, "take_profit": 1.1 + 0.002 * rr, "direction": "buy", "symbol": "EURUSD"})
    return out

names = ["IS Sharpe", "IS p", "WF months", "12 months", "WF p", "DSR", "years", "w/o best5", "FTMO breach", "loss p99"]
def verdict(res):
    t, c, f = res["tests"], res["controls"], res.get("ftmo_risk_paths") or {}
    ok = [t["in_sample_sharpe"] >= V.THRESHOLD_IS_SHARPE, t["in_sample_p_value"] < V.THRESHOLD_IS_PVALUE,
          t["walk_forward_pass_rate"] >= V.THRESHOLD_WF_PASS_RATE, t["walk_forward_windows_traded"] >= V.WF_MIN_TRADED_WINDOWS,
          t["walk_forward_p_value"] < V.THRESHOLD_WF_PVALUE, t["deflated_sharpe"] >= V.THRESHOLD_DEFLATED_SHARPE,
          c["years_positive_share"] >= V.THRESHOLD_YEARS_POSITIVE, c["without_best5_pnl"] > 0,
          f.get("p_breach", 1.0) < V.THRESHOLD_FTMO_BREACH, (f.get("loss_from_start_pct") or {}).get("p99", 100.0) < V.THRESHOLD_FTMO_LOSS_P99]
    return ok, bool(t["approved"])

if __name__ == "__main__":
    grid_m = [float(x) for x in sys.argv[1].split(",")]
    grid_n = [int(x) for x in sys.argv[2].split(",")]
    seeds = int(sys.argv[3])
    print("N trials", V.N_VALIDATION_TRIALS, "data", df.index[0], df.index[-1], flush=True)
    for m in grid_m:
        for n in grid_n:
            t0, approved, fails = time.time(), 0, np.zeros(len(names))
            for s in range(seeds):
                state["trades"] = make(m, n, 1000 * n + s)
                res = sv.validate("RSI", "EURUSD")
                ok, app = verdict(res)
                approved += app
                fails += [not x for x in ok]
            row = {"mean_r": m, "per_year": n, "approved": f"{approved}/{seeds}",
                   "fail_rate": {k: round(v / seeds, 2) for k, v in zip(names, fails) if v}, "s": round(time.time() - t0)}
            print(json.dumps(row), flush=True)
