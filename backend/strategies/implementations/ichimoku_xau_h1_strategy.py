"""
ICHIMOKU_XAU_H1 — Ichimoku trend entries on gold, hourly bars.

Why it is here: the one codable method named on FTMO's public leaderboard profiles (a gold trader of the
"Ichimoku cloud school"). His own rules are not published: these are the textbook ones, settings 9 / 26 / 52,
written down before the test (research/prop_strategies/PLAN.md, 2026-11-10).

Rules, on closed H1 bars of the server clock
  Long  : Tenkan crosses above Kijun, the close is above the cloud drawn over that bar and above the close
          of 26 bars earlier. Short: the mirror image.
  Entry : market, on the M15 bar that closes with that H1 bar. One answer per H1 bar.
  Stop  : lowest low (highest high) of the last 26 H1 bars.
  Exit  : the first closed H1 bar with Tenkan back on the other side of Kijun. Only paper applies it
          (paper_monitor); validation, BacktestEngine and live do not.
  Target: none in the rule. The engines want one: 20R, which no trade of the test reached (largest: 14R).
  Cap   : 3 signals a day, the most the test ever took.

NOT VALIDATED. research/prop_strategies/leaders.py, FTMO costs, measured 2026-11-10:
  2013 to Oct 2026   1 256 trades, +0.035 R per trade, p 0.15, negative from Nov 2020 to Nov 2023
  Jan to Oct 2026       67 trades, +0.247 R per trade, +16.5 % at 1 % risk
Rejected by the rule set before the test. The owner chose on 2026-11-10 to run it in paper as a forward test.

Paper only: LIVE_DISABLED_STRATEGIES lists it.
"""
from typing import Any, Dict, Optional

import pandas as pd

from ..base_strategy import BaseStrategy, Signal, StrategySignal
from ..strategy_factory import StrategyFactory

TENKAN = 9
KIJUN = 26
SENKOU_B = 52
SHIFT = 26
MIN_BARS = SENKOU_B + SHIFT  # the cloud over the last bar was computed 26 bars earlier, from 52 bars
RR = 20.0
MAX_DAILY = 3

_daily_signals: Dict[str, int] = {}


def _hold(reason: str) -> StrategySignal:
    return StrategySignal(signal=Signal.HOLD, confidence=0.0, reasons=[reason])


def _middle(df_h1: pd.DataFrame, bars: int, back: int = 0) -> float:
    """Middle of the range of `bars` H1 bars, the last of them `back` bars before the latest one."""
    end = len(df_h1) - back
    return (float(df_h1["high"].iloc[end - bars:end].max()) + float(df_h1["low"].iloc[end - bars:end].min())) / 2


def tenkan_above_kijun(df_h1: Optional[pd.DataFrame], back: int = 0) -> Optional[bool]:
    if df_h1 is None or len(df_h1) < KIJUN + back:
        return None
    return _middle(df_h1, TENKAN, back) > _middle(df_h1, KIJUN, back)


def exit_due(df_h1: Optional[pd.DataFrame], action: str) -> bool:
    """Has Tenkan gone back across Kijun on the last closed H1 bar, against an open position?"""
    above = tenkan_above_kijun(df_h1)
    return above is not None and above != (str(action).upper() == "BUY")


@StrategyFactory.register("ICHIMOKU_XAU_H1")
class IchimokuXauH1Strategy(BaseStrategy):
    """Tenkan/Kijun cross on the right side of the cloud, gold, H1."""

    def analyze(self, df: pd.DataFrame, index: int = -1, indicators: Optional[Dict[str, Any]] = None,
                df_h1: Optional[pd.DataFrame] = None, **kwargs) -> StrategySignal:
        symbol = kwargs.get("symbol") or self.symbol
        if "XAU" not in str(symbol).upper():
            return _hold("ICHIMOKU_XAU: gold only")
        if df is None or df.empty or not hasattr(df.index[-1], "hour"):
            return _hold("ICHIMOKU_XAU: no M15 data")
        if df_h1 is None or len(df_h1) < MIN_BARS:
            return _hold(f"ICHIMOKU_XAU: needs {MIN_BARS} closed H1 bars")
        closed_at = df.index[-1] + pd.Timedelta(minutes=15)
        if df_h1.index[-1] + pd.Timedelta(hours=1) != closed_at:
            return _hold("ICHIMOKU_XAU: waits for the close of an H1 bar")

        key = f"{closed_at.date().isoformat()}_{symbol}"
        if _daily_signals.get(key, 0) >= MAX_DAILY:
            return _hold(f"ICHIMOKU_XAU: daily cap reached ({MAX_DAILY}/{MAX_DAILY})")

        above = tenkan_above_kijun(df_h1)
        if above == tenkan_above_kijun(df_h1, back=1):
            return _hold("ICHIMOKU_XAU: no Tenkan/Kijun cross on this bar")
        span_a = (_middle(df_h1, TENKAN, SHIFT) + _middle(df_h1, KIJUN, SHIFT)) / 2
        span_b = _middle(df_h1, SENKOU_B, SHIFT)
        close, earlier = float(df_h1["close"].iloc[-1]), float(df_h1["close"].iloc[-1 - SHIFT])
        buying = above and close > max(span_a, span_b) and close > earlier
        if not buying and not (not above and close < min(span_a, span_b) and close < earlier):
            return _hold("ICHIMOKU_XAU: cross on the wrong side of the cloud or of the price 26 bars ago")

        entry = float(df["close"].iloc[-1])
        stop = float(df_h1["low"].iloc[-KIJUN:].min()) if buying else float(df_h1["high"].iloc[-KIJUN:].max())
        risk = entry - stop if buying else stop - entry
        if not risk > 0:
            return _hold("ICHIMOKU_XAU: price already beyond the 26-bar extreme")
        _daily_signals[key] = _daily_signals.get(key, 0) + 1
        return StrategySignal(
            signal=Signal.BUY if buying else Signal.SELL,
            confidence=60.0,  # no score: the rule is either met or not
            entry_price=entry,
            stop_loss=stop,
            take_profit=entry + RR * risk if buying else entry - RR * risk,
            risk_reward_ratio=RR,
            reasons=[f"ICHIMOKU_XAU: Tenkan crossed {'above' if buying else 'below'} Kijun, close {close:.2f} "
                     f"{'above' if buying else 'below'} the cloud {min(span_a, span_b):.2f}-{max(span_a, span_b):.2f}"],
            metadata={"cloud_top": max(span_a, span_b), "cloud_bottom": min(span_a, span_b),
                      "exit_rule": "Tenkan back across Kijun on a closed H1 bar"},
            symbol=symbol,
        )
