"""
A list of trades against the FTMO limits: floating losses included, day boundaries at midnight CE(S)T.

Input trades need: symbol, direction, entry_time, exit_time, entry_price, lot_size, pnl. Times are on the
server clock, like the historical files. Floating is marked at the worst price of each M15 bar, so a day's
low is slightly pessimistic. Swap and commission are booked when the trade closes.
"""
from typing import Any, Dict, Iterable, List, Optional

import numpy as np
import pandas as pd

from backtesting.engine import DEFAULT_EXECUTION, SYMBOL_EXECUTION
from config.ftmo_rules import FtmoRules

SERVER_HOURS_FROM_NEW_YORK = 7


def cest_days(server_index: pd.DatetimeIndex) -> np.ndarray:
    """CE(S)T date of each server-clock stamp."""
    wall = server_index.tz_localize(None) - pd.Timedelta(hours=SERVER_HOURS_FROM_NEW_YORK)
    new_york = wall.tz_localize("America/New_York", ambiguous=np.ones(len(wall), dtype=bool), nonexistent="shift_forward")
    return new_york.tz_convert("Europe/Prague").strftime("%Y-%m-%d").to_numpy()


def _account_path(trades: List[Dict[str, Any]], bars: Dict[str, pd.DataFrame]) -> pd.DataFrame:
    grid = None
    for trade in trades:
        df = bars[trade["symbol"]]
        window = df.index[(df.index >= trade["entry_time"]) & (df.index <= trade["exit_time"])]
        grid = window if grid is None else grid.union(window)
    closed = np.zeros(len(grid))
    floating = np.zeros(len(grid))
    for trade in trades:
        spec = SYMBOL_EXECUTION.get(trade["symbol"], DEFAULT_EXECUTION)
        df = bars[trade["symbol"]]
        window = df[(df.index >= trade["entry_time"]) & (df.index < trade["exit_time"])]
        if len(window):
            buying = trade["direction"] == "buy"
            worst = window["low"].to_numpy() if buying else window["high"].to_numpy()
            move = (worst - trade["entry_price"]) if buying else (trade["entry_price"] - worst)
            floating[grid.get_indexer(window.index)] += move / spec["pip_size"] * spec["pip_value_per_lot"] * trade["lot_size"]
        closed[grid.searchsorted(trade["exit_time"], side="left")] += trade["pnl"]
    return pd.DataFrame({"closed": closed, "floating": floating, "day": cest_days(grid)}, index=grid)


def simulate_ftmo(trades: Iterable[Dict[str, Any]], bars: Dict[str, pd.DataFrame], rules: FtmoRules,
                  start_balance: Optional[float] = None) -> Dict[str, Any]:
    """Limits, worst day, drawdown, trading days and profit concentration of one trade list."""
    trades = sorted(trades, key=lambda t: t["entry_time"])
    capital = rules.initial_capital
    start = capital if start_balance is None else start_balance
    if not trades:
        return {"trades": 0, "trading_days": 0, "breached": False}
    path = _account_path(trades, bars)
    balance = start + path["closed"].cumsum()
    low = balance + path["floating"]

    entry_days = set(cest_days(pd.DatetimeIndex([t["entry_time"] for t in trades])))
    days = path.assign(balance=balance, low=low).groupby("day", sort=True)
    day_start = days["balance"].last().shift(1).fillna(start)
    day_low = days["low"].min()
    day_loss = (day_start - day_low).clip(lower=0.0)
    day_pnl = days["closed"].sum()

    daily_breaches = day_loss[day_loss >= rules.daily_limit]
    below_floor = low[low <= capital - rules.total_limit]
    peak = np.maximum.accumulate(np.maximum(balance.to_numpy(), start))
    positive = day_pnl[day_pnl > 0]
    worst_day = day_loss.idxmax()
    return {
        "trades": len(trades),
        "final_balance": round(float(balance.iloc[-1]), 2),
        "worst_day": worst_day,
        "worst_day_loss": round(float(day_loss.max()), 2),
        "worst_day_pct_of_capital": round(float(day_loss.max()) / capital * 100.0, 2),
        "days_over_kill_switch": int((day_loss >= rules.daily_limit * rules.daily_kill_fraction).sum()),
        "daily_limit_breaches": len(daily_breaches),
        "first_daily_breach": daily_breaches.index[0] if len(daily_breaches) else None,
        "lowest_equity": round(float(low.min()), 2),
        "total_limit_breached": bool(len(below_floor)),
        "first_total_breach": str(below_floor.index[0].date()) if len(below_floor) else None,
        "max_drawdown_pct_of_capital": round(float((peak - low.to_numpy()).max()) / capital * 100.0, 2),
        "trading_days": len(entry_days),
        "positive_days": int(len(positive)),
        "best_day_profit": round(float(positive.max()), 2) if len(positive) else 0.0,
        "best_day_share_pct": round(float(positive.max() / positive.sum() * 100.0), 1) if len(positive) else 0.0,
        "breached": bool(len(daily_breaches)) or bool(len(below_floor)),
    }


def challenge_attempts(trades: Iterable[Dict[str, Any]], bars: Dict[str, pd.DataFrame], rules: FtmoRules) -> Dict[str, Any]:
    """
    A fresh account started at each month: does it reach the target with the minimum days before a limit?
    Attempts overlap, so they are not independent: read this as a description, not a probability.
    P&L is taken as simulated, not resized for the fresh account.
    """
    trades = sorted(trades, key=lambda t: t["entry_time"])
    if not trades or rules.profit_target is None:
        return {"attempts": 0}
    path = _account_path(trades, bars)
    months = pd.date_range(path.index[0].normalize().replace(day=1), path.index[-1], freq="MS")
    entry_days = pd.Series(cest_days(pd.DatetimeIndex([t["entry_time"] for t in trades])),
                           index=pd.DatetimeIndex([t["entry_time"] for t in trades]))
    results = {"passed": 0, "failed": 0, "unfinished": 0}
    durations: List[int] = []
    capital = rules.initial_capital
    for month in months:
        part = path[path.index >= month]
        if part.empty:
            continue
        balance = capital + part["closed"].cumsum()
        low = balance + part["floating"]
        day_start = balance.groupby(part["day"]).transform("first") - part["closed"].groupby(part["day"]).transform("first")
        breach = (low <= capital - rules.total_limit) | (day_start - low >= rules.daily_limit)
        first_breach = breach.idxmax() if breach.any() else None
        reached = balance[balance - capital >= rules.profit_target]
        outcome = "unfinished"
        for moment in reached.index:
            if first_breach is not None and moment >= first_breach:
                break
            opened = entry_days[(entry_days.index >= month) & (entry_days.index <= moment)].nunique()
            if opened >= rules.min_trading_days:
                outcome = "passed"
                durations.append((moment - month).days)
                break
        if outcome == "unfinished" and first_breach is not None:
            outcome = "failed"
        results[outcome] += 1
    return {
        "attempts": sum(results.values()),
        **results,
        "median_days_to_pass": int(np.median(durations)) if durations else None,
    }
