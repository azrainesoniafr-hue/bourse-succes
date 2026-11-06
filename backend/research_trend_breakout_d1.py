"""
One-shot test of TREND_BREAKOUT_D1: in-sample until 2023, out-of-sample after, costs and swap included.

The rules were written before this script first ran. Do not tune them on its output: each change is
another trial on the same data, and the out-of-sample period stops being one.

Runs the validator's own loop, then applies the live portfolio rules: 2 positions at most, no correlated
instruments, 1 % risk and 0.5 % below the capital. No database, no network, no order.
    python research_trend_breakout_d1.py
"""
import json
import logging
import sys
from concurrent.futures import ProcessPoolExecutor
from types import SimpleNamespace
from typing import Any, Dict, List

import numpy as np
import pandas as pd

import strategies.implementations  # noqa: F401  registers the strategies
from backtesting.engine import DEFAULT_EXECUTION, SYMBOL_EXECUTION, commission_per_lot, swap_amount
from config.ftmo_rules import build_rules
from config.settings import get_settings
from correlation_manager import correlation_manager
from strategies.strategy_factory import StrategyFactory
from strategy_validation.ftmo_simulation import challenge_attempts, simulate_ftmo
from strategy_validation.performance_calculator import deflated_sharpe, run_permutation_test
from strategy_validation.validator import N_VALIDATION_TRIALS, StrategyValidator

NAME = "TREND_BREAKOUT_D1"
SYMBOLS = ["EURUSD", "GBPUSD", "USDJPY", "EURJPY", "GBPJPY", "XAUUSD", "XAGUSD", "US100.cash", "US500.cash"]
OOS_START = pd.Timestamp("2024-01-01", tz="UTC")
RANDOM_DRAWS = 300
MAX_POSITIONS = 2


def run_symbol(symbol: str) -> List[Dict[str, Any]]:
    validator = StrategyValidator()
    df = validator.loader.load(symbol, "M15")
    if df is None or df.empty:
        return []
    strategy = StrategyFactory.create(NAME, symbol, 15, {"risk_per_trade": 1.0})
    context = validator._load_runtime_context(NAME, symbol)
    trades = validator._simulate(strategy=strategy, df_m15=df, strategy_name=NAME, runtime_context=context, symbol=symbol)
    for trade in trades:
        trade["risk_usd"] = _risk_usd(trade)
        trade["swap"] = swap_amount(symbol, trade["direction"], trade["lot_size"], trade["entry_time"], trade["exit_time"], trade["entry_price"])
    return trades


def _risk_usd(trade: Dict[str, Any]) -> float:
    spec = SYMBOL_EXECUTION.get(trade["symbol"], DEFAULT_EXECUTION)
    return abs(trade["entry_price"] - trade["stop_loss"]) / spec["pip_size"] * spec["pip_value_per_lot"] * trade["lot_size"]


def portfolio(trades: List[Dict[str, Any]], capital: float) -> List[Dict[str, Any]]:
    """Trades the live risk rules would have taken, re-sized on the account's balance at entry."""
    balance = capital
    open_trades: List[Dict[str, Any]] = []
    taken: List[Dict[str, Any]] = []
    for trade in sorted(trades, key=lambda t: t["entry_time"]):
        for done in [t for t in open_trades if t["exit_time"] <= trade["entry_time"]]:
            balance += done["pnl"]
            open_trades.remove(done)
        if len(open_trades) >= MAX_POSITIONS:
            continue
        if any(t["symbol"] == trade["symbol"] or abs(correlation_manager.get_correlation(trade["symbol"], t["symbol"])) > 0.70
               for t in open_trades):
            continue
        risk = min(balance, capital) * (0.01 if balance >= capital else 0.005)
        scale = risk / trade["risk_usd"]
        resized = {**trade, "pnl": trade["pnl"] * scale, "lot_size": trade["lot_size"] * scale, "swap": trade["swap"] * scale,
                   "r": trade["pnl"] / trade["risk_usd"]}
        taken.append(resized)
        open_trades.append(resized)
    return taken


def describe(trades: List[Dict[str, Any]], years: float, capital: float) -> Dict[str, Any]:
    if not trades:
        return {"trades": 0}
    r = np.array([t["r"] for t in trades])
    pnl = np.array([t["pnl"] for t in trades])
    returns = pnl / capital * 100.0
    sharpe = returns.mean() / returns.std(ddof=1) * np.sqrt(len(trades) / years) if len(trades) > 1 and returns.std(ddof=1) else 0.0
    wins, losses = pnl[pnl > 0].sum(), -pnl[pnl < 0].sum()
    return {
        "trades": len(trades),
        "win_rate": round(float((r > 0).mean() * 100), 1),
        "avg_r": round(float(r.mean()), 3),
        "profit": round(float(pnl.sum()), 2),
        "profit_factor": round(float(wins / losses), 2) if losses else None,
        "sharpe": round(float(sharpe), 2),
        "p_value": run_permutation_test(returns.tolist())["p_value"],
        "deflated_sharpe": deflated_sharpe(returns.tolist(), N_VALIDATION_TRIALS),
        "swap": round(float(sum(t["swap"] for t in trades)), 2),
        "avg_hold_days": round(float(np.mean([(t["exit_time"] - t["entry_time"]).total_seconds() / 86400 for t in trades])), 1),
    }


def random_direction_test(trades: List[Dict[str, Any]], bars: Dict[str, pd.DataFrame], draws: int) -> Dict[str, Any]:
    """Same entries, same stop distance, same costs, direction drawn at random: is the direction worth anything?"""
    rng = np.random.default_rng(7)
    paths = {}
    for i, trade in enumerate(trades):
        df = bars[trade["symbol"]]
        window = df[df.index > trade["entry_time"]]
        spec = SYMBOL_EXECUTION.get(trade["symbol"], DEFAULT_EXECUTION)
        risk = abs(trade["entry_price"] - trade["stop_loss"])
        cost = (spec["spread_pips"] + spec["slippage_pips"]) * spec["pip_size"] + commission_per_lot(trade["symbol"]) / spec["pip_value_per_lot"] * spec["pip_size"]
        entry = float(window["open"].iloc[0])
        high, low = window["high"].to_numpy(), window["low"].to_numpy()
        outcome = {}
        for side, stop_hit, target_hit in (
            ("buy", low <= entry - risk, high >= entry + 3 * risk),
            ("sell", high >= entry + risk, low <= entry - 3 * risk),
        ):
            first_stop = int(stop_hit.argmax()) if stop_hit.any() else len(window)
            first_target = int(target_hit.argmax()) if target_hit.any() else len(window)
            end = min(first_stop, first_target, len(window) - 1)
            gross = -1.0 if first_stop <= first_target else 3.0
            if first_stop == first_target == len(window):
                last = float(window["close"].iloc[-1])
                gross = (last - entry) / risk if side == "buy" else (entry - last) / risk
            swap = swap_amount(trade["symbol"], side, trade["lot_size"], trade["entry_time"], window.index[end], entry)
            outcome[side] = gross - cost / risk + swap / trade["risk_usd"]
        paths[i] = outcome
    actual = float(np.mean([t["r"] for t in trades]))
    means = []
    for _ in range(draws):
        sides = rng.integers(0, 2, len(trades))
        means.append(np.mean([paths[i]["buy" if s == 0 else "sell"] for i, s in enumerate(sides)]))
    means = np.array(means)
    return {
        "actual_avg_r": round(actual, 3),
        "random_avg_r_mean": round(float(means.mean()), 3),
        "random_avg_r_p95": round(float(np.percentile(means, 95)), 3),
        "share_of_random_draws_as_good": round(float((means >= actual).mean()), 3),
    }


def report(all_trades: List[Dict[str, Any]], bars: Dict[str, pd.DataFrame], rules) -> Dict[str, Any]:
    capital = rules.initial_capital
    taken = portfolio(all_trades, capital)
    first = min(t["entry_time"] for t in taken)
    last = max(t["exit_time"] for t in taken)
    insample = [t for t in taken if t["entry_time"] < OOS_START]
    outsample = [t for t in taken if t["entry_time"] >= OOS_START]
    years_is = (OOS_START - first).days / 365.25
    years_oos = (last - OOS_START).days / 365.25
    by_symbol = {s: describe([t for t in taken if t["symbol"] == s], (last - first).days / 365.25, capital) for s in SYMBOLS}
    by_year = {str(y): describe([t for t in taken if t["entry_time"].year == y], 1.0, capital) for y in range(first.year, last.year + 1)}
    by_side = {side: describe([t for t in taken if t["direction"] == side], (last - first).days / 365.25, capital) for side in ("buy", "sell")}
    return {
        "first_trade": str(first.date()),
        "last_exit": str(last.date()),
        "signals_before_portfolio_rules": len(all_trades),
        "in_sample": describe(insample, years_is, capital),
        "out_of_sample": describe(outsample, years_oos, capital),
        "by_symbol": by_symbol,
        "by_year": by_year,
        "by_side": by_side,
        "random_direction_in_sample": random_direction_test(insample, bars, RANDOM_DRAWS),
        "random_direction_out_of_sample": random_direction_test(outsample, bars, RANDOM_DRAWS),
        "ftmo_whole_period": simulate_ftmo(taken, bars, rules),
        "ftmo_out_of_sample": simulate_ftmo(outsample, bars, rules),
        "challenge_attempts_from_each_month": challenge_attempts(taken, bars, rules),
        "verification_attempts_from_each_month": challenge_attempts(
            taken, bars, build_rules(SimpleNamespace(**{**_settings(), "ftmo_phase": "verification"}))),
    }


def _settings() -> Dict[str, Any]:
    return {k: getattr(get_settings(), k) for k in (
        "ftmo_account_type", "ftmo_phase", "ftmo_account_style", "ftmo_initial_capital", "ftmo_daily_loss_pct",
        "ftmo_max_loss_pct", "ftmo_profit_target_pct", "ftmo_daily_kill_fraction", "ftmo_total_kill_fraction", "ftmo_stop_at_target")}


if __name__ == "__main__":
    logging.disable(logging.WARNING)
    with ProcessPoolExecutor(max_workers=len(SYMBOLS)) as pool:
        results = list(pool.map(run_symbol, SYMBOLS))
    trades = [t for r in results for t in r]
    loader = StrategyValidator().loader
    bars = {s: loader.load(s, "M15") for s in SYMBOLS if any(t["symbol"] == s for t in trades)}
    print(json.dumps(report(trades, bars, build_rules(get_settings())), indent=1, default=str))
    sys.stdout.flush()
