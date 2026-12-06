"""
Performance metrics for strategy validation.

Provides stateless functions for Sharpe ratio, max drawdown, win rate,
profit factor, and permutation p-value computation.
All inputs/outputs are plain Python / numpy — no external dependencies.
"""
from collections import defaultdict
from datetime import timedelta
from itertools import combinations
from typing import List, Dict, Any, Optional
from statistics import NormalDist
import math
import numpy as np
import pandas as pd


# ── Constants ────────────────────────────────────────────────────────────────
TRADING_DAYS_PER_YEAR = 252
N_PERMUTATIONS_DEFAULT = 1000


# ── Core metrics ─────────────────────────────────────────────────────────────

def compute_sharpe(returns: np.ndarray, annualize_factor: float = TRADING_DAYS_PER_YEAR) -> float:
    """
    Annualised Sharpe ratio (risk-free = 0).
    Mirrors BacktestMetrics._calculate_sharpe_ratio().
    """
    if len(returns) < 2:
        return 0.0
    arr = np.asarray(returns, dtype=float)
    arr = arr[np.isfinite(arr)]
    if len(arr) < 2:
        return 0.0
    std = arr.std(ddof=1)
    if std == 0.0:
        return 0.0
    return float(arr.mean() / std * math.sqrt(annualize_factor))


def compute_max_drawdown(equity: np.ndarray) -> float:
    """Maximum drawdown as a positive percentage (0–100)."""
    eq = np.asarray(equity, dtype=float)
    if len(eq) < 2:
        return 0.0
    peak = np.maximum.accumulate(eq)
    drawdown = (peak - eq) / peak.clip(min=1e-10) * 100.0
    return float(drawdown.max())


def compute_permutation_pvalue(
    actual_sharpe: float,
    permuted_sharpes: np.ndarray
) -> float:
    """
    Two-sided p-value: fraction of permuted Sharpes >= actual Sharpe.
    Lower p-value → strategy is less likely to be random.
    """
    arr = np.asarray(permuted_sharpes, dtype=float)
    if len(arr) == 0:
        return 1.0
    return float(np.mean(arr >= actual_sharpe))


def run_permutation_test(
    trade_returns: List[float],
    n_permutations: int = N_PERMUTATIONS_DEFAULT,
    rng_seed: int = 42
) -> Dict[str, float]:
    """
    Bootstrap significance test: resample trade_returns WITH replacement, in runs of about
    n^(1/3) consecutive trades, and compute Sharpe for each sample. Runs keep the losing streaks
    that drawing trades one by one would break up, which made the p-value too kind.

    p_value = (bootstrapped Sharpes <= 0, plus one) / (draws plus one): never 0 from a finite number of draws.
    Interpretation: probability that the strategy Sharpe is NOT above zero.
    A low p_value (< 0.05) means the Sharpe is statistically significant.

    NOTE: Classic permutation (shuffling) is invariant for Sharpe ratio
    because mean/std don't change with order — bootstrap resampling is used
    instead to capture genuine sampling uncertainty.
    """
    arr = np.asarray(trade_returns, dtype=float)
    arr = arr[np.isfinite(arr)]
    actual = compute_sharpe(arr)

    if len(arr) < 2:
        return {"actual_sharpe": 0.0, "p_value": 1.0,
                "permuted_mean": 0.0, "permuted_std": 0.0}

    rng = np.random.default_rng(rng_seed)
    n = len(arr)
    run = max(1, round(n ** (1 / 3)))
    offsets = np.arange(run)
    bootstrap_sharpes = np.empty(n_permutations)
    for k in range(n_permutations):
        starts = rng.integers(0, n, size=math.ceil(n / run))
        sample = arr[((starts[:, None] + offsets) % n).ravel()[:n]]  # circular, with replacement
        bootstrap_sharpes[k] = compute_sharpe(sample)

    # one-sided H0: Sharpe <= 0; the +1 counts the observed sample, so p is never 0
    p_value = float((np.sum(bootstrap_sharpes <= 0) + 1) / (n_permutations + 1))
    return {
        "actual_sharpe": round(actual, 4),
        "p_value": round(p_value, 4),
        "permuted_mean": round(float(bootstrap_sharpes.mean()), 4),
        "permuted_std": round(float(bootstrap_sharpes.std()), 4),
    }


def deflated_sharpe(returns: List[float], n_trials: int) -> float:
    """
    Deflated Sharpe Ratio (Bailey & Lopez de Prado): probability that the per-trade Sharpe
    beats the best result expected from n_trials strategies with no edge, given sample size,
    skew and fat tails. Spread across trials is approximated by the null variance of one
    Sharpe estimate, 1/(n-1), since each validation only sees its own trades.
    """
    arr = np.asarray(returns, dtype=float)
    arr = arr[np.isfinite(arr)]
    n = len(arr)
    if n < 30 or n_trials < 2:
        return 0.0
    std = arr.std(ddof=1)
    if std == 0.0:
        return 0.0
    sr = arr.mean() / std
    z = (arr - arr.mean()) / std
    skew, kurtosis = float(np.mean(z ** 3)), float(np.mean(z ** 4))
    nd = NormalDist()
    gamma = 0.5772156649
    e_max = math.sqrt(1 / (n - 1)) * (
        (1 - gamma) * nd.inv_cdf(1 - 1 / n_trials)
        + gamma * nd.inv_cdf(1 - 1 / (n_trials * math.e))
    )
    se = math.sqrt(max(1 - skew * sr + (kurtosis - 1) / 4 * sr * sr, 1e-12) / (n - 1))
    return round(nd.cdf((sr - e_max) / se), 4)


def weekly_returns(trades: List[Dict[str, Any]]) -> Dict[str, float]:
    """Percent return per week, by the Monday of each exit. What compute_pbo reads."""
    weeks: Dict[str, float] = defaultdict(float)
    for trade in trades:
        day = trade["exit_time"]
        weeks[(day - timedelta(days=day.weekday())).strftime("%Y-%m-%d")] += float(trade.get("return_pct", 0.0))
    return {week: round(value, 4) for week, value in sorted(weeks.items())}


def pack_trades(trades: List[Dict[str, Any]]) -> Dict[str, list]:
    """Entry and exit (epoch seconds), side and percent return of each trade. What portfolio.replay_account reads."""
    return {
        "entry": [int(pd.Timestamp(t["entry_time"]).timestamp()) for t in trades],
        "exit": [int(pd.Timestamp(t["exit_time"]).timestamp()) for t in trades],
        "buy": [t["direction"] == "buy" for t in trades],
        "ret": [round(float(t["return_pct"]), 6) for t in trades],
    }


def year_controls(trades: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Mean trade per entry year, the share of years (10 trades or more) above zero, P&L without the 5 best trades."""
    by_year: Dict[int, List[float]] = {}
    for trade in trades:
        by_year.setdefault(pd.Timestamp(trade["entry_time"]).year, []).append(float(trade["return_pct"]))
    year_means = [np.mean(v) for v in by_year.values() if len(v) >= 10]
    pnl = sorted(float(trade["pnl"]) for trade in trades)
    return {
        "years": {str(y): [len(v), round(float(np.mean(v)), 6)] for y, v in sorted(by_year.items())},
        "years_positive_share": round(float(np.mean([m > 0 for m in year_means])), 4) if year_means else 0.0,
        "without_best5_pnl": round(sum(pnl[:-5]), 2) if len(pnl) > 5 else 0.0,
    }


def compute_pbo(returns: np.ndarray, n_parts: int = 16) -> Dict[str, Any]:
    """
    Probability of Backtest Overfitting, by combinatorially symmetric cross-validation
    (Bailey, Borwein, Lopez de Prado, Zhu). One row per period, one column per pair tried.
    Every half of the periods picks its best pair: how often does that pair end in the lower
    half of the pairs on the other half? About 0.5 means the ranking says nothing. One measure is
    noisy: on pure noise it ranged from 0.26 to 0.74 with 200 pairs and 320 weeks, so a value under
    0.5 proves nothing alone. Nor does a low one: losers staying losers keep the ranking stable while
    the best pair still loses money, which best_loses_out_of_sample shows (0.06 and 0.63 on 2026-11-07).
    """
    arr = np.asarray(returns, dtype=float)
    periods, trials = arr.shape
    if trials < 2 or periods < 2 * n_parts:
        return {"pbo": None, "best_loses_out_of_sample": None, "trials": trials, "periods": periods, "splits": 0}
    parts = np.array_split(np.arange(periods), n_parts)
    count = np.array([len(p) for p in parts], dtype=float)
    total = np.array([arr[p].sum(axis=0) for p in parts])
    squares = np.array([(arr[p] ** 2).sum(axis=0) for p in parts])

    def sharpe(mask: np.ndarray) -> np.ndarray:
        n = count[mask].sum()
        mean = total[mask].sum(axis=0) / n
        var = squares[mask].sum(axis=0) / n - mean * mean
        return np.divide(mean, np.sqrt(np.maximum(var, 0.0)), out=np.zeros(trials), where=var > 1e-18)

    below, losing, splits = 0, 0, 0
    for chosen in combinations(range(n_parts), n_parts // 2):
        mask = np.zeros(n_parts, dtype=bool)
        mask[list(chosen)] = True
        best = int(np.argmax(sharpe(mask)))
        other = sharpe(~mask)
        rank = (other < other[best]).sum() + 0.5 * ((other == other[best]).sum() - 1) + 1
        below += rank / (trials + 1) <= 0.5
        losing += other[best] <= 0
        splits += 1
    return {
        "pbo": round(float(below / splits), 4),
        "best_loses_out_of_sample": round(float(losing / splits), 4),
        "trials": trials,
        "periods": periods,
        "splits": splits,
    }


def compute_metrics(
    trades: List[Dict[str, Any]],
    initial_capital: float,
    period_years: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Compute all metrics from a list of trade dicts.

    Each trade dict must have at least:
      "pnl"        (float) — profit/loss in currency
      "return_pct" (float) — percent return

    Returns dict with: sharpe, max_drawdown, win_rate, profit_factor,
                        total_return, total_trades, winning_trades, losing_trades
    """
    if not trades:
        return _empty_metrics(initial_capital)

    pnls = np.array([float(t.get("pnl", 0.0)) for t in trades])
    rets = np.array([float(t.get("return_pct", 0.0)) for t in trades])

    wins   = pnls[pnls > 0]
    losses = pnls[pnls < 0]

    equity = np.cumsum(pnls) + initial_capital
    equity = np.insert(equity, 0, initial_capital)

    gross_profit = float(wins.sum()) if len(wins) > 0 else 0.0
    gross_loss   = float(abs(losses.sum())) if len(losses) > 0 else 0.0
    profit_factor = (gross_profit / gross_loss) if gross_loss > 0.0 else (
        999.0 if gross_profit > 0.0 else 0.0
    )

    final_capital = float(equity[-1])
    total_return  = (final_capital - initial_capital) / initial_capital * 100.0

    return {
        # Returns are per trade: annualize by trades per year, not 252 (one trade a day).
        "sharpe":          round(compute_sharpe(
            rets, len(trades) / period_years if period_years else TRADING_DAYS_PER_YEAR
        ), 4),
        "max_drawdown":    round(compute_max_drawdown(equity), 4),
        "win_rate":        round(len(wins) / len(trades) * 100.0, 2),
        "profit_factor":   round(profit_factor, 4),
        "total_return":    round(total_return, 4),
        "total_trades":    len(trades),
        "winning_trades":  len(wins),
        "losing_trades":   len(losses),
        "final_capital":   round(final_capital, 2),
        "equity_curve":    equity.tolist(),
        "trade_returns":   rets.tolist(),
    }


def _empty_metrics(initial_capital: float) -> Dict[str, Any]:
    return {
        "sharpe":         0.0,
        "max_drawdown":   0.0,
        "win_rate":       0.0,
        "profit_factor":  0.0,
        "total_return":   0.0,
        "total_trades":   0,
        "winning_trades": 0,
        "losing_trades":  0,
        "final_capital":  initial_capital,
        "equity_curve":   [initial_capital],
        "trade_returns":  [],
    }
