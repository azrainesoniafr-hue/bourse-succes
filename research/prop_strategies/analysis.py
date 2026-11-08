"""Metrics, periods and the statistics shared by phases 3 to 5. All P&L in R (1 R = the risk of a trade)."""
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

HERE = Path(__file__).resolve().parent
SYMBOLS = ["EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "XAUUSD", "US100", "US500"]
START, END = pd.Timestamp("2012-01-02"), pd.Timestamp("2026-10-31")
SPAN = END - START
IS_END = (START + SPAN * 0.6).normalize()          # 2020-11-24
VAL_END = (START + SPAN * 0.8).normalize()         # 2023-11-12
PERIODS = {"IS": (START, IS_END), "VAL": (IS_END, VAL_END), "TEST": (VAL_END, END)}

# Published or customary settings, chosen before any run (phase 3 baseline).
DEFAULTS = {
    "silver_bullet": dict(windows=(10,), rr=2.0, wait=4, hold=16),
    "turtle_soup": dict(session=(3, 6), rr=2.0, min_pen=0.0),
    "asian_breakout": dict(range=(3, 8), buffer=0.0, rr=2.0, sl="far"),
    "ny_orb": dict(or_min=30, sl="far", rr=2.0),
    "nr7": dict(setup="nr7", sl="far", rr=None, start=1),
    "williams_vb": dict(k=0.5, sl="open", rr=None, start=1),
    "ema_cross_adx": dict(fast=20, slow=50, adx=22, sl_atr=2.0, rr=None),
    "holy_grail": dict(adx=30, rr=2.0, tf="1h"),
    "donchian": dict(n=20, sl_atr=2.0, tf="4h"),
    "supertrend": dict(atr=10, mult=3.0, tf="1h"),
    "rsi2": dict(tf="1D", thr=10, sl_atr=3.0, sides="both"),
    "bollinger_mr": dict(tf="1h", n=20, k=2.0, sl_atr=2.5, session="all"),
    "ibs": dict(thr=0.2, exit="next", sl_atr=2.0, sides="long"),
    "night_mr": dict(n=20, k=2.0, sl_atr=2.0, window=(1, 7)),
    "ttm_squeeze": dict(kc=1.5, sl_atr=2.5, rr=None, tf="1h"),
}


def grids():
    from rules import STRATEGIES
    return {k: v[1] for k, v in STRATEGIES.items()}


def default_combo(name):
    g = grids()[name]
    return next(i for i, p in enumerate(g) if p == DEFAULTS[name])


def load_trades(name, symbol, tag=""):
    df = pd.read_pickle(HERE / "data" / ("trades" + (f"_{tag}" if tag else "")) / f"{name}_{symbol}.pkl")
    df["entry_time"] = pd.to_datetime(df["entry_time"])
    df["exit_time"] = pd.to_datetime(df["exit_time"])
    return df


def cut(tr, start, end):
    return tr[(tr["entry_time"] >= start) & (tr["entry_time"] < end)]


def ftmo_day(times):
    """FTMO resets its daily limit at midnight CE(S)T: the server clock runs one hour ahead of it."""
    return (pd.DatetimeIndex(times) - pd.Timedelta(hours=1)).normalize()


def daily_r(tr, start, end):
    days = pd.bdate_range(start, end - pd.Timedelta(days=1))
    if len(tr) == 0:
        return pd.Series(0.0, index=days)
    s = tr.groupby(ftmo_day(tr["exit_time"]))["r"].sum()
    return s.reindex(days, fill_value=0.0)


def max_drawdown(r):
    eq = np.concatenate([[0.0], np.cumsum(r)])
    return float(np.max(np.maximum.accumulate(eq) - eq))


def losing_streak(r):
    best = cur = 0
    for x in r:
        cur = cur + 1 if x <= 0 else 0
        best = max(best, cur)
    return best


def metrics(tr, start, end):
    r = tr["r"].to_numpy()
    n = len(r)
    years = max((end - start).days / 365.25, 1e-9)
    if n == 0:
        return {"trades": 0, "trades_per_year": 0.0}
    wins, losses = r[r > 0], r[r <= 0]
    d = daily_r(tr, start, end)
    neg = d[d < 0]
    dd = max_drawdown(r)
    sd = d.std(ddof=1)
    out = {
        "trades": n, "trades_per_year": n / years, "net_r": float(r.sum()),
        "profit_factor": float(wins.sum() / -losses.sum()) if losses.sum() < 0 else float("inf"),
        "expectancy_r": float(r.mean()), "win_rate": float(len(wins) / n),
        "avg_rr": float(wins.mean() / -losses.mean()) if len(wins) and len(losses) and losses.mean() < 0 else float("nan"),
        "max_dd_r": dd, "worst_day_r": float(d.min()), "max_losing_streak": losing_streak(r),
        "sharpe": float(d.mean() / sd * math.sqrt(252)) if sd > 0 else 0.0,
        "sortino": float(d.mean() / math.sqrt((neg ** 2).mean()) * math.sqrt(252)) if len(neg) else float("inf"),
        "calmar": float((r.sum() / years) / dd) if dd > 0 else float("inf"),
        "t_stat": float(r.mean() / (r.std(ddof=1) / math.sqrt(n))) if n > 2 and r.std(ddof=1) > 0 else 0.0,
        "gross_expectancy_r": float(tr["gross_r"].mean()), "sr_daily": float(d.mean() / sd) if sd > 0 else 0.0,
        "n_days": len(d), "skew": float(stats.skew(d)), "kurt": float(stats.kurtosis(d, fisher=False)),
    }
    out["p_value"] = float(stats.t.sf(out["t_stat"], n - 1)) if n > 2 else 1.0
    return out


def deflated_sharpe(sr, n_trials, sr_std, n_obs, skew, kurt):
    """Bailey and Lopez de Prado, per-period Sharpe. Probability that the true Sharpe beats the best of N nulls."""
    g = 0.5772156649
    e_max = sr_std * ((1 - g) * stats.norm.ppf(1 - 1 / n_trials) + g * stats.norm.ppf(1 - 1 / (n_trials * math.e)))
    se = math.sqrt(max(1e-12, (1 - skew * sr + (kurt - 1) / 4 * sr ** 2) / (n_obs - 1)))
    return float(stats.norm.cdf((sr - e_max) / se))


def save_json(obj, path):
    json.dump(obj, open(path, "w"), indent=1, default=str)


def self_check():
    t = pd.to_datetime(["2024-01-02 10:00", "2024-01-02 12:00", "2024-01-03 10:00", "2024-01-04 10:00"])
    tr = pd.DataFrame({"entry_time": t, "exit_time": t, "r": [1.0, -1.0, -1.0, 2.0], "gross_r": [1.0, -1.0, -1.0, 2.0]})
    m = metrics(tr, pd.Timestamp("2024-01-01"), pd.Timestamp("2024-01-08"))
    assert m["net_r"] == 1.0 and m["max_dd_r"] == 2.0 and m["profit_factor"] == 1.5 and m["max_losing_streak"] == 2
    assert m["worst_day_r"] == -1.0 and abs(m["win_rate"] - 0.5) < 1e-12 and m["avg_rr"] == 1.5
    assert str(IS_END.date()) == "2020-11-24" and str(VAL_END.date()) == "2023-11-12", (IS_END, VAL_END)
    print("analysis checks ok")


if __name__ == "__main__":
    self_check()
