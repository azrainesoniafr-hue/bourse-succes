"""
MA_TREND_PULLBACK — Moving Average Trend + Pullback Strategy.

Concept (what a human trader does):
  A human MA trader does NOT just wait for rare crossovers. Instead they:
  1. Identify the trend: Fast MA > Slow MA = uptrend, Fast < Slow = downtrend
  2. Wait for a PULLBACK: price dips to touch the fast MA in an uptrend (or
     rises back to the fast MA in a downtrend) — this is the entry zone
  3. Confirm the bounce: price resumes moving in the trend direction
     after touching the MA (reversal candle or slope confirmation)
  4. SL: beyond the slow MA (BUY) or above the slow MA (SELL)
  5. TP: ATR-based target (RR >= 2.5:1)

  Additionally, a golden/death crossover (fast MA crossing slow MA) is a
  valid HIGH-CONFIDENCE entry, signalling a major trend change.

Pipeline:
  MODE A — Trend Pullback (most common, higher frequency):
    STEP 1  SMA20 > SMA50 (uptrend) or SMA20 < SMA50 (downtrend)
    STEP 2  Price pulls back to SMA20 zone (within ATR x 0.6)
    STEP 3  Price is closing BACK in the trend direction
    STEP 4  SMA20 slope confirms trend (not flat)
    STEP 5  Entry; SL: beyond slow MA + ATR buffer; TP: RR 2.5

  MODE B — MA Crossover (rare, high conviction):
    SMA20 crosses above/below SMA50 -> entry at cross
    SL: ATR x 1.5; TP: RR 3.0 (higher RR for major trend change)

Sessions: London + NY (08:00-21:00 server time).
Max 3 signals per day per symbol.
"""
import pandas as pd
import numpy as np
from datetime import date
from typing import Dict, Any, Optional

from ..base_strategy import BaseStrategy, StrategySignal, Signal
from ..strategy_factory import StrategyFactory


# ── Helpers ───────────────────────────────────────────────────────────────────

_daily_signals: Dict[str, int] = {}
MAX_DAILY = 3


def _daily_count(symbol: str) -> int:
    today = date.today().isoformat()
    return _daily_signals.get(f"{today}_{symbol}", 0)


def _daily_increment(symbol: str) -> None:
    today = date.today().isoformat()
    key = f"{today}_{symbol}"
    _daily_signals[key] = _daily_signals.get(key, 0) + 1
    for k in list(_daily_signals.keys()):
        if not k.startswith(today):
            del _daily_signals[k]


def _atr(df: pd.DataFrame, n: int = 14) -> float:
    if "atr" in df.columns and pd.notna(df["atr"].iloc[-1]):
        return float(df["atr"].iloc[-1])
    hl = df["high"] - df["low"]
    hc = (df["high"] - df["close"].shift()).abs()
    lc = (df["low"]  - df["close"].shift()).abs()
    v  = pd.concat([hl, hc, lc], axis=1).max(axis=1).rolling(n).mean().iloc[-1]
    return float(v) if pd.notna(v) else float((df["high"] - df["low"]).iloc[-n:].mean())


def _slope(series: pd.Series, n: int = 5) -> float:
    """Return recent slope of a series (positive = rising)."""
    if len(series) < n:
        return 0.0
    sub = series.iloc[-n:].values
    x = np.arange(n, dtype=float)
    return float(np.polyfit(x, sub, 1)[0])


@StrategyFactory.register("MovingAverage")
class MovingAverageStrategy(BaseStrategy):
    """
    MA Trend Pullback Strategy.

    Mode A (pullback): Trades pullbacks to the fast MA in the direction of the trend.
    Mode B (crossover): Trades MA crossovers as high-conviction trend change signals.
    """

    MIN_CONFIDENCE = 55
    PULLBACK_ZONE_ATR = 0.6   # Price must be within ATR x 0.6 of the fast MA
    SL_SLOW_BUFFER_ATR = 0.3  # SL placed ATR x 0.3 beyond the slow MA

    def __init__(self, symbol: str, timeframe: int, parameters: Dict[str, Any] = None):
        super().__init__(symbol, timeframe, parameters)
        self.fast_period = self.parameters.get("fast_period", 20)
        self.slow_period = self.parameters.get("slow_period", 50)

    def analyze(
        self,
        df: pd.DataFrame,
        symbol: str = "",
        timeframe: int = 15,
        index: int = -1,
        indicators: Optional[Dict] = None,
        df_h4: Optional[pd.DataFrame] = None,
        **kwargs,
    ) -> StrategySignal:

        def _hold(reasons, conf=0.0):
            return StrategySignal(signal=Signal.HOLD, confidence=conf,
                                  reasons=reasons, metadata={})

        sym = (symbol or self.symbol or "").upper().replace(" ", "")
        reasons = []
        meta: Dict[str, Any] = {}

        # ── Data guard ────────────────────────────────────────────────────────
        if df is None or len(df) < self.slow_period + 5:
            return _hold([f"MA: insufficient data (need >= {self.slow_period + 5} bars)"])

        # ── Session filter (08:00-21:00 server time) ──────────────────────────────────
        try:
            ts = df.index[-1]
            hour = ts.hour if hasattr(ts, "hour") else pd.Timestamp(ts).hour
        except Exception:
            hour = 12

        if not (8 <= hour < 21):
            return _hold([f"MA: outside session (server {hour:02d}h) — need 08:00-21:00"])

        # ── Daily cap ─────────────────────────────────────────────────────────
        if _daily_count(sym) >= MAX_DAILY:
            return _hold([f"MA: daily cap reached ({_daily_count(sym)}/{MAX_DAILY})"])

        # ── Compute MAs ───────────────────────────────────────────────────────
        close = df["close"]

        # Use pre-computed columns if available
        if "ma_fast" in df.columns and pd.notna(df["ma_fast"].iloc[-1]):
            ma_fast_series = df["ma_fast"]
        else:
            ma_fast_series = close.rolling(self.fast_period).mean()

        if "ma_slow" in df.columns and pd.notna(df["ma_slow"].iloc[-1]):
            ma_slow_series = df["ma_slow"]
        else:
            ma_slow_series = close.rolling(self.slow_period).mean()

        ma_fast      = float(ma_fast_series.iloc[-1])
        ma_slow      = float(ma_slow_series.iloc[-1])
        ma_fast_prev = float(ma_fast_series.iloc[-2])
        ma_slow_prev = float(ma_slow_series.iloc[-2])

        if pd.isna(ma_fast) or pd.isna(ma_slow):
            return _hold(["MA: could not compute MAs — insufficient data"])

        entry       = float(close.iloc[-1])
        prev_close  = float(close.iloc[-2]) if len(close) >= 2 else entry
        atr_val     = _atr(df)
        fast_slope  = _slope(ma_fast_series, n=5)

        meta.update({
            "ma_fast":    round(ma_fast, 6),
            "ma_slow":    round(ma_slow, 6),
            "fast_slope": round(fast_slope, 8),
            "atr":        round(atr_val, 6),
        })

        # ════════════════════════════════════════════════════════════════════════
        # MODE B — MA CROSSOVER (high-conviction, rare)
        # ════════════════════════════════════════════════════════════════════════
        cross_atr_val = _atr(df_h4) if (df_h4 is not None and len(df_h4) > 15) else _atr(df)
        _ma_gap = abs(ma_fast - ma_slow)
        _min_gap = cross_atr_val * 0.05  # require at least 5% of ATR separation to confirm cross
        crossover_up   = ma_fast_prev <= ma_slow_prev and ma_fast > ma_slow and _ma_gap >= _min_gap
        crossover_down = ma_fast_prev >= ma_slow_prev and ma_fast < ma_slow and _ma_gap >= _min_gap

        if crossover_up:
            reasons.append(
                f"Mode B — Golden Cross: SMA{self.fast_period} ({ma_fast:.5g}) "
                f"crossed ABOVE SMA{self.slow_period} ({ma_slow:.5g})"
            )
            confidence = 75
            if entry > ma_fast and entry > ma_slow:
                reasons.append("Confirmation: price above both MAs")
                confidence += 7

            sl_dist = abs(entry - ma_slow) + cross_atr_val * 0.3
            sl = entry - max(sl_dist, cross_atr_val * 1.0)
            tp = entry + abs(entry - sl) * 3.0
            rr = 3.0

            reasons.append(f"MA_GOLDEN_CROSS SIGNAL: conf={confidence:.0f}% | SL={sl:.5g} TP={tp:.5g} RR=1:{rr:.1f}")
            meta.update({"mode": "crossover", "direction": "BUY", "rr": rr})
            _daily_increment(sym)
            return StrategySignal(
                signal=Signal.BUY, confidence=min(confidence, 100),
                entry_price=entry, stop_loss=round(sl, 6), take_profit=round(tp, 6),
                risk_reward_ratio=rr, reasons=reasons, metadata=meta,
            )

        if crossover_down:
            reasons.append(
                f"Mode B — Death Cross: SMA{self.fast_period} ({ma_fast:.5g}) "
                f"crossed BELOW SMA{self.slow_period} ({ma_slow:.5g})"
            )
            confidence = 75
            if entry < ma_fast and entry < ma_slow:
                reasons.append("Confirmation: price below both MAs")
                confidence += 7

            sl_dist = abs(ma_slow - entry) + cross_atr_val * 0.3
            sl = entry + max(sl_dist, cross_atr_val * 1.0)
            tp = entry - abs(sl - entry) * 3.0
            rr = 3.0

            reasons.append(f"MA_DEATH_CROSS SIGNAL: conf={confidence:.0f}% | SL={sl:.5g} TP={tp:.5g} RR=1:{rr:.1f}")
            meta.update({"mode": "crossover", "direction": "SELL", "rr": rr})
            _daily_increment(sym)
            return StrategySignal(
                signal=Signal.SELL, confidence=min(confidence, 100),
                entry_price=entry, stop_loss=round(sl, 6), take_profit=round(tp, 6),
                risk_reward_ratio=rr, reasons=reasons, metadata=meta,
            )

        # ════════════════════════════════════════════════════════════════════════
        # MODE A — TREND PULLBACK (common, higher frequency)
        # ════════════════════════════════════════════════════════════════════════

        # STEP 1: Identify trend from MA alignment
        uptrend   = ma_fast > ma_slow * 1.0001
        downtrend = ma_fast < ma_slow * 0.9999

        if not uptrend and not downtrend:
            return _hold(
                [f"MA Step1 FAIL: MAs too close (fast={ma_fast:.5g}, slow={ma_slow:.5g}) — no clear trend"],
                conf=10.0,
            )

        direction = "BUY" if uptrend else "SELL"
        reasons.append(
            f"Step1 OK: {'UPTREND' if uptrend else 'DOWNTREND'} — "
            f"SMA{self.fast_period}={ma_fast:.5g} {'>' if uptrend else '<'} "
            f"SMA{self.slow_period}={ma_slow:.5g}"
        )

        # STEP 2: Price pullback to fast MA zone
        dist_to_fast  = abs(entry - ma_fast)
        pullback_zone = atr_val * self.PULLBACK_ZONE_ATR

        # In uptrend: we want price at or below the fast MA (pullback into MA)
        # In downtrend: we want price at or above the fast MA (bounce into MA)
        price_near_fast = dist_to_fast <= pullback_zone
        price_in_zone   = (direction == "BUY"  and entry <= ma_fast * 1.001) or \
                          (direction == "SELL" and entry >= ma_fast * 0.999)

        if not (price_near_fast or price_in_zone):
            return _hold(
                [f"MA Step2 FAIL: price {entry:.5g} not near SMA{self.fast_period} ({ma_fast:.5g}) "
                 f"— dist={dist_to_fast:.5g} > zone={pullback_zone:.5g}. Wait for pullback."],
                conf=15.0,
            )

        reasons.append(
            f"Step2 OK: price in pullback zone (entry={entry:.5g}, "
            f"SMA{self.fast_period}={ma_fast:.5g}, dist={dist_to_fast:.5g})"
        )
        confidence = 58

        # STEP 3: Price resuming in trend direction (last candle confirms reversal)
        if (direction == "BUY" and entry > prev_close) or (direction == "SELL" and entry < prev_close):
            reasons.append(f"Step3 OK: price resuming {direction} from MA zone")
            confidence += 10
        else:
            reasons.append("Step3 WARN: price not yet resuming — may be too early")
            confidence -= 5

        # STEP 4: Fast MA slope confirms trend
        if (direction == "BUY" and fast_slope > 0) or (direction == "SELL" and fast_slope < 0):
            reasons.append(f"Step4 OK: SMA{self.fast_period} slope aligned ({fast_slope:.2e})")
            confidence += 7
        else:
            reasons.append(f"Step4 WARN: SMA{self.fast_period} slope not aligned ({fast_slope:.2e})")
            confidence -= 8

        confidence = round(min(max(confidence, 0), 100), 1)

        if confidence < self.MIN_CONFIDENCE:
            return _hold(
                reasons + [f"MA: confidence {confidence:.0f}% < threshold {self.MIN_CONFIDENCE}%"],
                conf=confidence,
            )

        # STEP 5: SL and TP
        if direction == "BUY":
            sl_below_slow = ma_slow - atr_val * self.SL_SLOW_BUFFER_ATR
            sl = min(sl_below_slow, entry - atr_val * 1.2)  # at least 1.2x ATR SL
            sl_dist = entry - sl
            tp = entry + sl_dist * 2.5
        else:
            sl_above_slow = ma_slow + atr_val * self.SL_SLOW_BUFFER_ATR
            sl = max(sl_above_slow, entry + atr_val * 1.2)
            sl_dist = sl - entry
            tp = entry - sl_dist * 2.5

        rr = 2.5
        reasons.append(
            f"MA_PULLBACK_{direction} SIGNAL: conf={confidence:.0f}% | "
            f"SMA{self.fast_period}={ma_fast:.5g} SMA{self.slow_period}={ma_slow:.5g} | "
            f"SL={sl:.5g} TP={tp:.5g} RR=1:{rr:.1f} ATR={atr_val:.5g}"
        )
        meta.update({"mode": "pullback", "direction": direction, "rr": rr})

        _daily_increment(sym)

        return StrategySignal(
            signal=Signal.BUY if direction == "BUY" else Signal.SELL,
            confidence=confidence,
            entry_price=entry,
            stop_loss=round(sl, 6),
            take_profit=round(tp, 6),
            risk_reward_ratio=rr,
            reasons=reasons,
            metadata=meta,
        )
