"""
Point 8 of the Discord list (2026-11-25): the nightly validation judges each pair alone, but a paper account trades
one strategy on all its symbols at once under paper_monitor._position_rule (3 positions, 2 JPY, 1 GBP, no symbol
correlated above 0.70 with a held one in the bot's table). This replays each strategy's stored pair trades as that
account.

- Window: the bars all its symbols cover (latest first bar to earliest last bar), so the account never trades a
  symbol that had no data yet. Trades opened before it or closed after it are left out.
- First come, first served on the entry time (ties: symbol order). A position closed at or before an entry frees
  its slot. A refused signal is dropped, not queued, as paper and live do.
- Each trade keeps the lot of its own pair's simulation (1 % or 0.5 % by that pair's balance): it is not resized on
  the account's balance.
- Information only: the approval stays per pair. "Passes" holds the account to the pair thresholds a trade list can
  be held to (Sharpe, bootstrap p, Deflated Sharpe, years, without the 5 best). Walk-forward, random entries and
  stop/target ±20 % need the bars and are not run here.
"""
import asyncio
from collections import Counter
from typing import Any, Dict, List

import pandas as pd

from .ftmo_simulation import cest_days
from .performance_calculator import compute_metrics, deflated_sharpe, run_permutation_test, year_controls
from .validator import (
    EXCLUDED_PERIOD, INITIAL_CAPITAL, MIN_TRADES_FOR_SHARPE, N_VALIDATION_TRIALS, THRESHOLD_DEFLATED_SHARPE,
    THRESHOLD_IS_PVALUE, THRESHOLD_IS_SHARPE, THRESHOLD_YEARS_POSITIVE, _finite,
)

YEAR_SECONDS = 365.25 * 86400


def replay_account(pairs: Dict[str, Dict[str, list]], start: float, end: float) -> Dict[str, Any]:
    """pairs: {symbol: performance_calculator.pack_trades(...)}; start, end: the window in epoch seconds."""
    from paper_trading.paper_monitor import PaperPositionMonitor   # the paper account's own rule, not a copy

    signals = sorted(
        (entry, symbol, exit_, buy, ret)
        for symbol, p in pairs.items()
        for entry, exit_, buy, ret in zip(p["entry"], p["exit"], p["buy"], p["ret"])
        if entry >= start and exit_ <= end
    )
    held: List[Dict[str, Any]] = []
    taken: List[tuple] = []
    refused: Counter = Counter()
    for entry, symbol, exit_, buy, ret in signals:
        held = [p for p in held if p["exit"] > entry]
        action = "BUY" if buy else "SELL"
        rule = PaperPositionMonitor._position_rule(symbol, action, held)
        if rule["allowed"]:
            held.append({"symbol": symbol, "action": action, "exit": exit_})
            taken.append((entry, exit_, ret))
        else:   # "Max total positions", "Max JPY positions", "Max GBP positions", "High correlation with"
            refused[" ".join(rule["reason"].split()[:3])] += 1
    return {"signals": len(signals), "taken": taken, "refused": dict(refused)}


def judge(taken: List[tuple], start: float, end: float) -> Dict[str, Any]:
    """The account's trades held to the pair thresholds a trade list can be held to."""
    trades = [{"entry_time": pd.Timestamp(e, unit="s", tz="UTC"), "exit_time": pd.Timestamp(x, unit="s", tz="UTC"),
               "return_pct": r, "pnl": r * INITIAL_CAPITAL / 100.0} for e, x, r in taken]
    excluded = max(min(EXCLUDED_PERIOD[1].timestamp(), end) - max(EXCLUDED_PERIOD[0].timestamp(), start), 0.0)
    metrics = compute_metrics(trades, INITIAL_CAPITAL, period_years=max((end - start - excluded) / YEAR_SECONDS, 1 / 12))
    p_value = run_permutation_test(metrics["trade_returns"])["p_value"]
    dsr = deflated_sharpe(metrics["trade_returns"], N_VALIDATION_TRIALS)
    years = year_controls(trades)
    worst_day = 0.0
    if trades:   # closed trades only, on FTMO's day: a floor of what the daily limit would see
        exits = pd.DatetimeIndex([t["exit_time"] for t in trades])
        worst_day = float(pd.Series([t["return_pct"] for t in trades]).groupby(cest_days(exits)).sum().min())
    sharpe = metrics["sharpe"] if len(trades) >= MIN_TRADES_FOR_SHARPE else 0.0
    return {
        "trades": len(trades),
        "return_pct": metrics["total_return"],
        "max_drawdown_pct": metrics["max_drawdown"],
        "worst_day_closed_pct": _finite(min(worst_day, 0.0)),
        "win_rate": metrics["win_rate"],
        "sharpe": sharpe,
        "p_value": p_value,
        "deflated_sharpe": dsr,
        **years,
        "passes": bool(
            sharpe >= THRESHOLD_IS_SHARPE and p_value < THRESHOLD_IS_PVALUE and dsr >= THRESHOLD_DEFLATED_SHARPE
            and years["years_positive_share"] >= THRESHOLD_YEARS_POSITIVE and years["without_best5_pnl"] > 0
        ),
    }


def account(docs: List[Dict[str, Any]]) -> Dict[str, Any]:
    """One strategy's stored pairs replayed as one account."""
    start = max(pd.Timestamp(d["data_range"][0]) for d in docs).timestamp()
    end = min(pd.Timestamp(d["data_range"][1]) for d in docs).timestamp()
    replay = replay_account({d["symbol"]: d["portfolio_trades"] for d in docs}, start, end)
    return {
        "strategy_name": docs[0]["strategy_name"],
        "symbols": sorted(d["symbol"] for d in docs),
        "window": [pd.Timestamp(start, unit="s", tz="UTC").isoformat(), pd.Timestamp(end, unit="s", tz="UTC").isoformat()],
        "validated_at": min(d.get("validated_at") or "" for d in docs),
        "signals": replay["signals"],
        "refused": replay["refused"],
        **judge(replay["taken"], start, end),
    }


async def portfolio_report(db) -> Dict[str, Any]:
    docs = await db["strategy_validations"].find(
        {"portfolio_trades": {"$exists": True}, "error": None},
        {"_id": 0, "strategy_name": 1, "symbol": 1, "validated_at": 1, "data_range": 1, "portfolio_trades": 1},
    ).to_list(None)
    by_strategy: Dict[str, List[Dict[str, Any]]] = {}
    for doc in docs:
        by_strategy.setdefault(doc["strategy_name"], []).append(doc)
    accounts = await asyncio.to_thread(lambda: [account(group) for group in by_strategy.values()])
    return {
        "rule": {"max_positions": 3, "max_jpy": 2, "max_gbp": 1, "max_correlation": 0.70,
                 "min_sharpe": THRESHOLD_IS_SHARPE, "max_p_value": THRESHOLD_IS_PVALUE,
                 "min_deflated_sharpe": THRESHOLD_DEFLATED_SHARPE, "min_years_positive": THRESHOLD_YEARS_POSITIVE},
        "accounts": sorted(accounts, key=lambda a: a["sharpe"], reverse=True),
    }
