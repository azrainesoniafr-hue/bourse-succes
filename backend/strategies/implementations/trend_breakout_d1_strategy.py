"""
TREND_BREAKOUT_D1 — daily time-series momentum (Donchian breakout in the direction of the long trend).

Hypothesis
  Prices keep drifting after a large move: news is absorbed slowly, central banks and corporates hedge
  against the trend, investors chase it (Moskowitz, Ooi, Pedersen 2012; Hurst, Ooi, Pedersen 2017).
  Why here: most of the others aim at tight stops on M5-M15 bars, where spread, slippage and commission eat a
  large share of the stop, and only MOMENTUM_CROSS_ASSET holds for weeks. On daily bars the same costs weigh little.

Works in persistent macro trends. Fails in ranges (false breakouts, many small losses) and on sudden
reversals. Profits come from a few large winners, so expect a low win rate and long flat periods.

Rules, textbook values chosen before any test (Turtle system: 20-day channel, 2N stop). None was tuned.
  Long  : yesterday's D1 close breaks above the highest high of the 20 days before it, for the first time,
          and is above its SMA(200). Short: the mirror image.
  Entry : market, on the bar opening at 10:00 server time: away from the rollover spreads and the
          daily breaks, and more than two hours before any market closure.
  Stop  : 2 x ATR(20) daily. Target: 3R, the highest reward the engines can hold without a trailing exit.
  Size  : never here. The risk module sizes the trade and applies the FTMO limits.
  Cap   : one signal per symbol per day.

Not on by default: LIVE_DISABLED_STRATEGIES lists it. Holds over weekends, which a funded Standard FTMO
account may not do (a Swing account may, as may Challenge and Verification).
"""
from typing import Any, Dict, Optional

import pandas as pd

from ..base_strategy import BaseStrategy, Signal, StrategySignal
from ..strategy_factory import StrategyFactory

CHANNEL_DAYS = 20
TREND_DAYS = 200
ATR_DAYS = 20
SL_ATR = 2.0
RR = 3.0
ENTRY_HOUR = 10
MAX_DAILY = 1

_daily_signals: Dict[str, int] = {}


def _hold(reason: str) -> StrategySignal:
    return StrategySignal(signal=Signal.HOLD, confidence=0.0, reasons=[reason])


def daily_setup(df_d1: Optional[pd.DataFrame]) -> Optional[Dict[str, Any]]:
    """Direction and levels from closed daily bars, or None. Only yesterday's close can trigger."""
    if df_d1 is None or len(df_d1) < TREND_DAYS + 2:
        return None
    high, low, close = df_d1["high"], df_d1["low"], df_d1["close"]
    channel_high = float(high.iloc[-CHANNEL_DAYS - 1:-1].max())
    channel_low = float(low.iloc[-CHANNEL_DAYS - 1:-1].min())
    previous_high = float(high.iloc[-CHANNEL_DAYS - 2:-2].max())
    previous_low = float(low.iloc[-CHANNEL_DAYS - 2:-2].min())
    last, before = float(close.iloc[-1]), float(close.iloc[-2])
    sma = float(close.iloc[-TREND_DAYS:].mean())
    true_range = pd.concat(
        [high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1
    ).max(axis=1)
    atr = float(true_range.iloc[-ATR_DAYS:].mean())
    if not atr > 0:
        return None
    if last > channel_high and before <= previous_high and last > sma:
        return {"direction": "BUY", "level": channel_high, "atr": atr, "sma": sma}
    if last < channel_low and before >= previous_low and last < sma:
        return {"direction": "SELL", "level": channel_low, "atr": atr, "sma": sma}
    return None


@StrategyFactory.register("TREND_BREAKOUT_D1")
class TrendBreakoutD1Strategy(BaseStrategy):
    """Daily Donchian breakout with the long trend, entered once a day at a quiet hour."""

    def analyze(self, df: pd.DataFrame, index: int = -1, indicators: Optional[Dict[str, Any]] = None,
                df_d1: Optional[pd.DataFrame] = None, **kwargs) -> StrategySignal:
        symbol = kwargs.get("symbol") or self.symbol
        if df is None or df.empty or not hasattr(df.index[-1], "hour"):
            return _hold("TREND_D1: no M15 data")
        bar = df.index[-1]
        if bar.hour != ENTRY_HOUR or bar.minute != 0 or bar.weekday() >= 5:
            return _hold(f"TREND_D1: entries only on the {ENTRY_HOUR}:00 server bar")

        key = f"{bar.date().isoformat()}_{symbol}"
        if _daily_signals.get(key, 0) >= MAX_DAILY:
            return _hold(f"TREND_D1: daily cap reached ({MAX_DAILY}/{MAX_DAILY})")

        setup = daily_setup(df_d1)
        if setup is None:
            return _hold("TREND_D1: no fresh breakout with the 200-day trend")

        entry = float(df["close"].iloc[-1])
        buying = setup["direction"] == "BUY"
        if (entry <= setup["level"]) if buying else (entry >= setup["level"]):
            return _hold("TREND_D1: price is back inside the channel")

        risk = setup["atr"] * SL_ATR
        stop = entry - risk if buying else entry + risk
        target = entry + risk * RR if buying else entry - risk * RR
        _daily_signals[key] = _daily_signals.get(key, 0) + 1
        return StrategySignal(
            signal=Signal.BUY if buying else Signal.SELL,
            confidence=60.0,  # no score: the rule is either met or not
            entry_price=entry,
            stop_loss=stop,
            take_profit=target,
            risk_reward_ratio=RR,
            reasons=[f"TREND_D1: {setup['direction']} close beyond the {CHANNEL_DAYS}-day channel "
                     f"{setup['level']:.5g}, on the right side of SMA{TREND_DAYS} {setup['sma']:.5g}"],
            metadata={"channel_level": setup["level"], "atr_d1": setup["atr"], "sma200": setup["sma"]},
            symbol=symbol,
        )
