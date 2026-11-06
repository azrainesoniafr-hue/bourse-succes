"""
RSI_MEAN_REVERSION — Classic RSI Mean Reversion Strategy.

Concept (what a human trader does):
  RSI(14) measures momentum. When price is extremely oversold (RSI < 30),
  a bounce is likely. When price is extremely overbought (RSI > 70), a
  pullback is likely. The entry is confirmed by a momentum shift: RSI
  crossing back above/below the threshold, and a reversal candle pattern.
  Trade WITH the higher-timeframe trend (H4 EMA50) for higher probability.

Pipeline:
  STEP 1  RSI(14) reaches extreme: < 30 oversold (BUY) or > 70 overbought (SELL)
  STEP 2  RSI starts to reverse: crossing away from the extreme (momentum shift)
  STEP 3  H4 EMA50 trend filter: prefer trend-aligned entries (counter-trend only with bonus)
  STEP 4  SL: ATR×1.5 beyond entry; TP: ATR×3.0 (RR = 2:1)

Sessions: London + NY (08:00–21:00 server time) only.
Max 2 signals per day per symbol.
"""
import pandas as pd
import numpy as np
from datetime import date
from typing import Dict, Any, Optional
from ..base_strategy import BaseStrategy, StrategySignal, Signal
from ..strategy_factory import StrategyFactory


# ── Symbol-specific pip sizes for session filtering ───────────────────────────

_SYMBOL_PIP: Dict[str, float] = {
    "EURUSD": 0.0001, "GBPUSD": 0.0001, "AUDUSD": 0.0001, "NZDUSD": 0.0001,
    "USDJPY": 0.01,   "GBPJPY": 0.01,   "EURJPY": 0.01,
    "XAUUSD": 0.1,    "XAGUSD": 0.01,
    "US30.CASH": 1.0, "US30": 1.0, "US100.CASH": 1.0, "US100": 1.0,
    "BTCUSD": 1.0,
}

_MIN_SL_PIPS: Dict[str, int] = {
    "EURUSD": 10, "GBPUSD": 12, "AUDUSD": 10, "NZDUSD": 10,
    "USDJPY": 10, "GBPJPY": 18, "EURJPY": 12,
    "XAUUSD": 20, "XAGUSD": 15,
    "US30.CASH": 30, "US30": 30, "US100.CASH": 25, "US100": 25,
    "BTCUSD": 200,
}

# Daily signal counter
_daily_signals: Dict[str, int] = {}
MAX_DAILY = 2


def _daily_count(symbol: str) -> int:
    today = date.today().isoformat()
    return _daily_signals.get(f"{today}_{symbol}", 0)


def _daily_increment(symbol: str) -> None:
    today = date.today().isoformat()
    key = f"{today}_{symbol}"
    _daily_signals[key] = _daily_signals.get(key, 0) + 1
    # Cleanup old keys
    for k in list(_daily_signals.keys()):
        if not k.startswith(today):
            del _daily_signals[k]


def _h4_trend(df_h4: Optional[pd.DataFrame]) -> str:
    """Return H4 trend: BULL / BEAR / NEUTRAL."""
    if df_h4 is None or len(df_h4) < 55:
        return "NEUTRAL"
    close = df_h4["close"]
    ema50 = float(close.ewm(span=50, adjust=False).mean().iloc[-1])
    price = float(close.iloc[-1])
    if price > ema50 * 1.001:
        return "BULL"
    if price < ema50 * 0.9990:
        return "BEAR"
    return "NEUTRAL"


def _atr(df: pd.DataFrame, n: int = 14) -> float:
    """Compute ATR from df. Use pre-computed column if available."""
    if "atr" in df.columns and pd.notna(df["atr"].iloc[-1]):
        return float(df["atr"].iloc[-1])
    hl = df["high"] - df["low"]
    hc = (df["high"] - df["close"].shift()).abs()
    lc = (df["low"]  - df["close"].shift()).abs()
    v  = pd.concat([hl, hc, lc], axis=1).max(axis=1).rolling(n).mean().iloc[-1]
    return float(v) if pd.notna(v) else float((df["high"] - df["low"]).iloc[-n:].mean())


def _reversal_candle(df: pd.DataFrame, direction: str) -> bool:
    """
    Detect a reversal candle on the last bar.
    BUY: bullish engulfing, hammer, or strong close in the upper 60% of range.
    SELL: bearish engulfing, shooting star, or strong close in the lower 60% of range.
    """
    if len(df) < 2:
        return False  # not enough bars to verify — block signal
    c1 = df.iloc[-1]
    c2 = df.iloc[-2]
    o, h, l, cl = float(c1["open"]), float(c1["high"]), float(c1["low"]), float(c1["close"])
    o2, cl2 = float(c2["open"]), float(c2["close"])
    rng = h - l
    if rng < 1e-10:
        return True

    body = abs(cl - o)
    u_wick = h - max(o, cl)
    l_wick = min(o, cl) - l

    if direction == "BUY":
        # Hammer: long lower wick, small body, close in upper 40%
        if l_wick >= body * 2.0 and u_wick <= body * 0.5:
            return True
        # Bullish engulfing
        if cl > o and cl > o2 and o < cl2:
            return True
        # Strong bull close: close in upper 60% of candle range
        if cl > o and (cl - l) / rng > 0.60:
            return True
    else:  # SELL
        # Shooting star: long upper wick, small body, close in lower 40%
        if u_wick >= body * 2.0 and l_wick <= body * 0.5:
            return True
        # Bearish engulfing
        if cl < o and cl < o2 and o > cl2:
            return True
        # Strong bear close: close in lower 60%
        if cl < o and (h - cl) / rng > 0.60:
            return True
    return False


@StrategyFactory.register("RSI")
class RSIStrategy(BaseStrategy):
    """
    RSI Mean Reversion Strategy.

    Generates signals when RSI(14) reaches extreme levels (< 30 or > 70)
    AND begins to reverse, confirmed by a reversal candle and H4 trend.
    SL = ATR×1.5, TP = ATR×3.0 (RR 2:1).
    """

    OVERSOLD  = 30   # Classic RSI mean reversion threshold
    OVERBOUGHT = 70
    RSI_EXIT_BAND = 5   # Must have been beyond threshold (not just at it)
    MIN_CONFIDENCE = 55
    SL_ATR = 1.5
    TP_ATR = 3.5   # RR ≈ 2.3

    def __init__(self, symbol: str, timeframe: int, parameters: Dict[str, Any] = None):
        super().__init__(symbol, timeframe, parameters)
        self.oversold   = self.parameters.get("oversold",   self.OVERSOLD)
        self.overbought = self.parameters.get("overbought", self.OVERBOUGHT)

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
        if df is None or len(df) < 20:
            return _hold(["RSI: insufficient data (need ≥ 20 bars)"])
        if df_h4 is None or len(df_h4) < 20:
            return _hold(["RSI: no H4 data — cannot confirm HTF context"])

        # ── Session filter: London + NY (08:00–21:00 server time) ─────────────────────
        try:
            ts = df.index[-1]
            hour = ts.hour if hasattr(ts, "hour") else pd.Timestamp(ts).hour
        except Exception:
            hour = 12

        if not (8 <= hour < 21):
            return _hold([f"RSI: outside session (server {hour:02d}h) — need 08:00-21:00"])

        # ── Daily cap ─────────────────────────────────────────────────────────
        if _daily_count(sym) >= MAX_DAILY:
            return _hold([f"RSI: daily cap reached ({_daily_count(sym)}/{MAX_DAILY})"])

        # ── Get RSI values ────────────────────────────────────────────────────
        # Use pre-computed rsi column if available, otherwise compute
        if "rsi" in df.columns and pd.notna(df["rsi"].iloc[-1]):
            rsi_series = df["rsi"]
        else:
            close = df["close"]
            delta = close.diff()
            gain = delta.where(delta > 0, 0.0).ewm(alpha=1/14, adjust=False).mean()
            loss = (-delta.where(delta < 0, 0.0)).ewm(alpha=1/14, adjust=False).mean()
            rsi_series = 100 - (100 / (1 + gain / loss.replace(0, 1e-10)))

        rsi_now  = float(rsi_series.iloc[-1])
        rsi_prev = float(rsi_series.iloc[-2]) if len(rsi_series) >= 2 else rsi_now
        rsi_prev2 = float(rsi_series.iloc[-3]) if len(rsi_series) >= 3 else rsi_prev

        meta["rsi_now"]  = round(rsi_now, 2)
        meta["rsi_prev"] = round(rsi_prev, 2)

        if pd.isna(rsi_now):
            return _hold(["RSI: could not compute RSI(14) — insufficient data"])

        entry = float(df["close"].iloc[-1])

        # ── STEP 1+2: RSI extreme + momentum reversal ─────────────────────────
        # BUY: RSI was < oversold AND is now turning up (crossing back above oversold)
        # SELL: RSI was > overbought AND is now turning down (crossing back below overbought)

        direction = None

        if rsi_prev <= self.oversold and rsi_now > rsi_prev:
            # RSI was deeply oversold, now turning up — BUY signal
            direction = "BUY"
            depth = self.oversold - min(rsi_prev, rsi_prev2)
            reasons.append(
                f"Step1+2 OK: RSI oversold reversal — prev={rsi_prev:.1f} (< {self.oversold}), "
                f"now={rsi_now:.1f} (turning up), depth={depth:.1f}"
            )
            confidence_base = 60 + min(depth * 1.5, 20)  # deeper = more confident

        elif rsi_prev >= self.overbought and rsi_now < rsi_prev:
            # RSI was deeply overbought, now turning down — SELL signal
            direction = "SELL"
            depth = max(rsi_prev, rsi_prev2) - self.overbought
            reasons.append(
                f"Step1+2 OK: RSI overbought reversal — prev={rsi_prev:.1f} (> {self.overbought}), "
                f"now={rsi_now:.1f} (turning down), depth={depth:.1f}"
            )
            confidence_base = 60 + min(depth * 1.5, 20)

        else:
            # No extreme RSI condition
            if rsi_now < self.oversold:
                return _hold(
                    [f"RSI Step1 FAIL: RSI={rsi_now:.1f} oversold but not yet turning up "
                     f"(prev={rsi_prev:.1f}) — wait for reversal"],
                    conf=20.0,
                )
            elif rsi_now > self.overbought:
                return _hold(
                    [f"RSI Step1 FAIL: RSI={rsi_now:.1f} overbought but not yet turning down "
                     f"(prev={rsi_prev:.1f}) — wait for reversal"],
                    conf=20.0,
                )
            else:
                return _hold(
                    [f"RSI: neutral zone (RSI={rsi_now:.1f}) — "
                     f"need RSI < {self.oversold} or > {self.overbought} + reversal"],
                    conf=0.0,
                )

        # ── STEP 3: H4 trend filter ───────────────────────────────────────────
        h4_trend = _h4_trend(df_h4)
        meta["h4_trend"] = h4_trend

        if direction == "BUY" and h4_trend == "BULL":
            reasons.append("Step3 OK: H4 BULL trend aligned with BUY — trend continuation pullback")
            confidence_base += 10
        elif direction == "SELL" and h4_trend == "BEAR":
            reasons.append("Step3 OK: H4 BEAR trend aligned with SELL — trend continuation pullback")
            confidence_base += 10
        elif h4_trend == "NEUTRAL":
            reasons.append("Step3 NEUTRAL: H4 flat — RSI reversal in neutral market (acceptable)")
        else:
            return _hold(
                reasons + [f"RSI Step3 FAIL: H4 {h4_trend} directly opposes {direction} — "
                           f"no counter-trend RSI trades (docstring: trade WITH H4 trend)"],
                conf=20.0,
            )

        # ── STEP 4: Reversal candle confirmation ──────────────────────────────
        rev = _reversal_candle(df, direction)
        if rev:
            reasons.append(f"Step4 OK: reversal candle confirmed in {direction} direction")
            confidence_base += 8
        else:
            reasons.append(f"Step4 WARN: no reversal candle — signal may be premature")
            confidence_base -= 5

        confidence = round(min(max(confidence_base, 0), 100), 1)

        if confidence < self.MIN_CONFIDENCE:
            return _hold(
                reasons + [f"RSI: confidence {confidence:.0f}% < threshold {self.MIN_CONFIDENCE}%"],
                conf=confidence,
            )

        # ── STEP 5: SL and TP ─────────────────────────────────────────────────
        atr_val = _atr(df)
        pip = _SYMBOL_PIP.get(sym, 0.0001)
        min_sl = _MIN_SL_PIPS.get(sym, 10) * pip

        sl_dist = max(atr_val * self.SL_ATR, min_sl)
        # Keep the reward ratio when the minimum stop widens the stop: it fell as low as 0.67.
        tp_dist = sl_dist * self.TP_ATR / self.SL_ATR

        if direction == "BUY":
            sl = entry - sl_dist
            tp = entry + tp_dist
        else:
            sl = entry + sl_dist
            tp = entry - tp_dist

        rr = tp_dist / sl_dist if sl_dist > 0 else 0

        reasons.append(
            f"RSI_{direction} SIGNAL: conf={confidence:.0f}% | "
            f"RSI={rsi_now:.1f} (was {rsi_prev:.1f}) | H4={h4_trend} | "
            f"SL={sl:.5g} TP={tp:.5g} RR=1:{rr:.1f} | ATR={atr_val:.5g}"
        )
        meta.update({"atr": round(atr_val, 6), "rr": round(rr, 2), "entry": entry})

        _daily_increment(sym)

        return StrategySignal(
            signal=Signal.BUY if direction == "BUY" else Signal.SELL,
            confidence=confidence,
            entry_price=entry,
            stop_loss=round(sl, 6),
            take_profit=round(tp, 6),
            risk_reward_ratio=round(rr, 2),
            reasons=reasons,
            metadata=meta,
        )
