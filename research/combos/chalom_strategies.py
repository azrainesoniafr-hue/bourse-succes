"""
Chalom rules of research/combos/PLAN.md (pre-registered 2026-11-30, commit 02fb231). Research only: registered in
StrategyFactory when this module is imported by run_validation.py, never by the bot.

Each rule decides once a day on one M15 bar (server clock = New York + 7 h) and holds until a time exit carried in
the signal's metadata (the validator and paper apply it, live does not). Every other bar answers HOLD at once.
"""
from datetime import timedelta
from typing import Any, Dict, Optional

import numpy as np
import pandas as pd

from strategies.base_strategy import BaseStrategy, Signal, StrategySignal
from strategies.strategy_factory import StrategyFactory

INDICES = ("US100", "US500", "US30")
RTH_FIRST, RTH_LAST = (16, 30), (22, 45)   # M15 bars of the 09:30-16:00 New York session
PLACEHOLDER_R = 20.0
CONFIDENCE = 60.0


def _hold(reason: str) -> StrategySignal:
    return StrategySignal(signal=Signal.HOLD, confidence=0.0, reasons=[reason])


def _at(bar: pd.Timestamp, hm) -> bool:
    return (bar.hour, bar.minute) == hm


def _next_weekday(day: pd.Timestamp) -> pd.Timestamp:
    d = day + timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def rth_daily(df: pd.DataFrame) -> pd.DataFrame:
    """Cash-session daily bars (open of 16:30, high, low, close of 22:45) from M15 bars; days missing a bar dropped."""
    minutes = df.index.hour * 60 + df.index.minute
    rth = df[(minutes >= RTH_FIRST[0] * 60 + RTH_FIRST[1]) & (minutes <= RTH_LAST[0] * 60 + RTH_LAST[1])]
    g = rth.groupby(rth.index.normalize())
    days = pd.DataFrame({"open": g["open"].first(), "high": g["high"].max(), "low": g["low"].min(),
                         "close": g["close"].last(), "n": g["close"].size(),
                         "last": g.apply(lambda x: _at(x.index[-1], RTH_LAST))})
    return days[(days["n"] >= 20) & days["last"]]   # 26 bars on a full day; half days end before 22:45


def atr14(days: pd.DataFrame) -> float:
    prev = days["close"].shift()
    tr = pd.concat([days["high"] - days["low"], (days["high"] - prev).abs(), (days["low"] - prev).abs()], axis=1).max(axis=1)
    return float(tr.iloc[-14:].mean())


def _buy(symbol: str, close: float, stop: float, exit_at: str, why: str) -> StrategySignal:
    risk = close - stop
    return StrategySignal(signal=Signal.BUY, confidence=CONFIDENCE, entry_price=close, stop_loss=stop,
                          take_profit=close + PLACEHOLDER_R * risk, risk_reward_ratio=PLACEHOLDER_R,
                          reasons=[why], metadata={"exit_server_time": exit_at}, symbol=symbol)


def ibs_rule(df: pd.DataFrame, symbol: str) -> Optional[StrategySignal]:
    bar = df.index[-1]
    if not _at(bar, RTH_LAST) or bar.weekday() >= 5:
        return None
    days = rth_daily(df.iloc[-3_000:])                  # about 32 server days
    if len(days) < 15 or days.index[-1] != bar.normalize():
        return None
    h, l, c = (float(days[k].iloc[-1]) for k in ("high", "low", "close"))
    if h <= l or (c - l) / (h - l) >= 0.2:
        return None
    exit_at = f"{_next_weekday(bar.normalize()).date().isoformat()}T23:00:00"
    return _buy(symbol, c, c - 2.0 * atr14(days), exit_at, f"IBS_CHALOM: IBS {(c - l) / (h - l):.2f} < 0.2")


def turnaround_rule(df: pd.DataFrame, symbol: str) -> Optional[StrategySignal]:
    bar = df.index[-1]
    if not _at(bar, RTH_LAST) or bar.weekday() != 0:
        return None
    days = rth_daily(df.iloc[-3_000:])
    if len(days) < 15 or days.index[-1] != bar.normalize():
        return None
    c, prev = float(days["close"].iloc[-1]), float(days["close"].iloc[-2])
    if not c < prev:
        return None
    exit_at = f"{(bar.normalize() + timedelta(days=1)).date().isoformat()}T23:00:00"
    return _buy(symbol, c, c - 2.0 * atr14(days), exit_at, f"TURNAROUND_TUESDAY_CHALOM: Monday {c:.1f} < {prev:.1f}")


def overnight_rule(df: pd.DataFrame, symbol: str) -> Optional[StrategySignal]:
    bar = df.index[-1]
    if not _at(bar, (23, 45)) or bar.weekday() not in (4, 1, 2, 3):
        return None
    days = rth_daily(df.iloc[-22_000:])                 # 200 RTH days and some
    if len(days) < 200 or days.index[-1] != bar.normalize():
        return None
    last, s200 = float(days["close"].iloc[-1]), float(days["close"].iloc[-200:].mean())
    if not last > s200:
        return None
    close = float(df["close"].iloc[-1])
    exit_at = f"{_next_weekday(bar.normalize()).date().isoformat()}T16:30:00"
    return _buy(symbol, close, close - 0.5 * atr14(days), exit_at, f"OVERNIGHT_CHALOM: RTH close {last:.1f} > SMA200 {s200:.1f}")


def gold_evening_rule(df: pd.DataFrame, symbol: str) -> Optional[StrategySignal]:
    bar = df.index[-1]
    if not _at(bar, (23, 45)) or bar.weekday() > 3:
        return None
    close = float(df["close"].iloc[-1])
    exit_at = f"{(bar.normalize() + timedelta(days=1)).date().isoformat()}T10:00:00"
    return _buy(symbol, close, close * (1 - 0.023), exit_at, "GOLD_EVENING_CHALOM: 18:05 New York reopen, out 03:00")


class _ChalomBase(BaseStrategy):
    RULES: tuple = ()
    MARKETS: tuple = INDICES

    def analyze(self, df: pd.DataFrame, index: int = -1, indicators: Optional[Dict[str, Any]] = None,
                **kwargs) -> StrategySignal:
        symbol = str(kwargs.get("symbol") or self.symbol)
        if not any(m in symbol.upper() for m in self.MARKETS):
            return _hold(f"{type(self).__name__}: not for {symbol}")
        if df is None or df.empty or not hasattr(df.index[-1], "hour"):
            return _hold("no M15 data")
        for rule in self.RULES:
            sig = rule(df, symbol)
            if sig is not None:
                return sig
        return _hold("no rule fires on this bar")


@StrategyFactory.register("IBS_CHALOM")
class IbsChalom(_ChalomBase):
    RULES = (ibs_rule,)


@StrategyFactory.register("TURNAROUND_TUESDAY_CHALOM")
class TurnaroundTuesdayChalom(_ChalomBase):
    RULES = (turnaround_rule,)


@StrategyFactory.register("OVERNIGHT_CHALOM")
class OvernightChalom(_ChalomBase):
    RULES = (overnight_rule,)


@StrategyFactory.register("INDEX_MR_COMBO_CHALOM")
class IndexMrComboChalom(_ChalomBase):
    RULES = (ibs_rule, turnaround_rule, overnight_rule)   # IBS first when two fire (PLAN.md)


@StrategyFactory.register("GOLD_EVENING_CHALOM")
class GoldEveningChalom(_ChalomBase):
    RULES = (gold_evening_rule,)
    MARKETS = ("XAU",)


@StrategyFactory.register("GOLD_COMBO_CHALOM")
class GoldComboChalom(_ChalomBase):
    """EMA_PULLBACK unchanged (asked on every bar, its own caps), then the gold evening rule."""
    MARKETS = ("XAU",)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._ema = StrategyFactory.create("EMA_PULLBACK", symbol=self.symbol, timeframe=15,
                                           parameters=dict(getattr(self, "parameters", {}) or {}))

    def analyze(self, df, index=-1, indicators=None, **kwargs):
        symbol = str(kwargs.get("symbol") or self.symbol)
        if "XAU" not in symbol.upper():
            return _hold("GOLD_COMBO_CHALOM: gold only")
        sig = self._ema.analyze(df, index=index, indicators=indicators, **kwargs)
        if getattr(sig.signal, "value", str(sig.signal)).upper() != "HOLD":
            return sig
        return gold_evening_rule(df, symbol) or sig


# The combo reads what EMA_PULLBACK reads.
StrategyFactory._RUNTIME_SPECS["GOLD_COMBO_CHALOM"] = StrategyFactory._RUNTIME_SPECS["EMA_PULLBACK_TREND"]
