"""
LONDON_BREAKOUT_XAU — gold breakout of the range formed before the London open.

Public rule of the TradingTPSL repository, read as text and rewritten here, values unchanged. No code was taken.

Rules, on the server clock
  Range : high and low from 03:00 to 08:00. Skip the day under 0.3 % or over 1.6 % of price.
  Entry : first M15 close beyond the range by 0.2, from 08:00 to 21:00, one trade a day, at market.
          The source uses stop orders, which the engines cannot place.
  Stop  : the other side of the range, 0.6 % of price at most. Target: 2.5R.
  Exits : stop moved to the entry at +1.5R, position closed at 21:15, the close of the 21:00 bar.
          The signal carries both in its metadata: paper and validation apply them.

NOT VALIDATED. Measured on 2026-11-06, with the costs and sizing of the validator:
  2020 to Sep 2023    666 trades, -2 000 $, drawdown 24.1 %
  Oct 2023 to Feb 2026  473 trades, +1 210 $, drawdown 11.6 %
  Mar to Nov 2026     153 trades, +3 639 $, drawdown 5.4 %, Deflated Sharpe 0.43
Its author selected it on a period that covers 2026. Stop and target alone give -141 $ on Mar to Nov 2026.

Paper only: LIVE_DISABLED_STRATEGIES lists it, the live engines do not have these exits, nor does BacktestEngine.
"""
from typing import Any, Dict, Optional

import pandas as pd

from ..base_strategy import BaseStrategy, Signal, StrategySignal
from ..strategy_factory import StrategyFactory

RANGE_START_HOUR = 3
ENTRY_START_HOUR = 8
ENTRY_END_HOUR = 21
MIN_RANGE_BARS = 16
MIN_RANGE_PCT = 0.003
MAX_RANGE_PCT = 0.016
BREAKOUT_BUFFER = 0.2
MAX_STOP_PCT = 0.006
RR = 2.5
BREAKEVEN_R = 1.5
EXIT_TIME = "21:15:00"
MAX_DAILY = 1

_daily_signals: Dict[str, int] = {}


def _hold(reason: str) -> StrategySignal:
    return StrategySignal(signal=Signal.HOLD, confidence=0.0, reasons=[reason])


@StrategyFactory.register("LONDON_BREAKOUT_XAU")
class LondonBreakoutXauStrategy(BaseStrategy):
    """Breakout of the 03:00-08:00 gold range, closed the same day."""

    def analyze(self, df: pd.DataFrame, index: int = -1, indicators: Optional[Dict[str, Any]] = None,
                **kwargs) -> StrategySignal:
        symbol = kwargs.get("symbol") or self.symbol
        if "XAU" not in str(symbol).upper():
            return _hold("LONDON_XAU: gold only")
        if df is None or df.empty or not hasattr(df.index[-1], "hour"):
            return _hold("LONDON_XAU: no M15 data")
        bar = df.index[-1]
        if bar.weekday() >= 5 or not ENTRY_START_HOUR <= bar.hour < ENTRY_END_HOUR:
            return _hold(f"LONDON_XAU: entries only from {ENTRY_START_HOUR}:00 to {ENTRY_END_HOUR}:00 server")

        key = f"{bar.date().isoformat()}_{symbol}"
        if _daily_signals.get(key, 0) >= MAX_DAILY:
            return _hold(f"LONDON_XAU: daily cap reached ({MAX_DAILY}/{MAX_DAILY})")

        tail = df.iloc[-80:]  # 20 hours: back past 03:00 from the last entry bar
        hours = tail.index.hour
        rows = tail[(tail.index.date == bar.date()) & (hours >= RANGE_START_HOUR) & (hours < ENTRY_START_HOUR)]
        if len(rows) < MIN_RANGE_BARS:
            return _hold("LONDON_XAU: no complete range today")

        high, low = float(rows["high"].max()), float(rows["low"].min())
        close = float(df["close"].iloc[-1])
        if not MIN_RANGE_PCT <= (high - low) / close <= MAX_RANGE_PCT:
            return _hold(f"LONDON_XAU: range {high - low:.2f} outside the size limits")

        buying = close > high + BREAKOUT_BUFFER
        if not buying and not close < low - BREAKOUT_BUFFER:
            return _hold("LONDON_XAU: price inside the range")

        risk = min(abs(close - (low if buying else high)), MAX_STOP_PCT * close)
        _daily_signals[key] = _daily_signals.get(key, 0) + 1
        return StrategySignal(
            signal=Signal.BUY if buying else Signal.SELL,
            confidence=60.0,  # no score: the rule is either met or not
            entry_price=close,
            stop_loss=close - risk if buying else close + risk,
            take_profit=close + RR * risk if buying else close - RR * risk,
            risk_reward_ratio=RR,
            reasons=[f"LONDON_XAU: close {close:.2f} beyond the range {low:.2f}-{high:.2f}"],
            metadata={
                "range_high": high,
                "range_low": low,
                "breakeven_r": BREAKEVEN_R,
                "exit_server_time": f"{bar.date().isoformat()}T{EXIT_TIME}",
            },
            symbol=symbol,
        )
