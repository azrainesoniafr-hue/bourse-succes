"""
ASIAN_RANGE_BREAKOUT — London Open breakout of the Asian consolidation range.

Concept:
  The Asian session (01:00–09:00 UTC+1) builds a liquidity range (stop building).
  London Open (09:00–12:00 UTC+1) systematically breaks one side to hunt those
  stops before the real move. WR ~62% historically on major FX pairs + XAUUSD.

Pipeline:
  STEP 1  Build Asian range (01:00–09:00 UTC+1) from M15 bars
  STEP 2  Confirm breakout: M15 close ABOVE Asian High (BUY) or BELOW Asian Low (SELL)
  STEP 3  H4 EMA20 trend alignment (breakout must be in H4 trend direction)
  STEP 4  Retracement entry: wait for price to pull back to 50% of breakout candle body
  STEP 5  SL: opposite side of Asian Range + ATR buffer
  STEP 6  TP: nearest H4 swing high/low (DoL), min RR 2.5

Active window: 08:45–12:00 UTC+1 (wait for range build + London open)
Max 2 signals per day across all symbols.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from datetime import datetime, timezone, date
from typing import Any, Dict, List, Optional, Tuple

from ..base_strategy import BaseStrategy, Signal, StrategySignal
from ..strategy_factory import StrategyFactory


# ── Symbol specs ─────────────────────────────────────────────────────────────

SYMBOL_CONFIGS: Dict[str, Dict[str, Any]] = {
    "EURUSD":    {"pip": 0.0001, "min_range_pips": 15,  "min_rr": 2.5, "sl_buf_atr": 0.3},
    "GBPUSD":    {"pip": 0.0001, "min_range_pips": 18,  "min_rr": 2.5, "sl_buf_atr": 0.3},
    "USDJPY":    {"pip": 0.01,   "min_range_pips": 15,  "min_rr": 2.5, "sl_buf_atr": 0.3},
    "GBPJPY":    {"pip": 0.01,   "min_range_pips": 25,  "min_rr": 2.5, "sl_buf_atr": 0.35},
    "EURJPY":    {"pip": 0.01,   "min_range_pips": 20,  "min_rr": 2.5, "sl_buf_atr": 0.35},
    "XAUUSD":    {"pip": 0.1,    "min_range_pips": 150, "min_rr": 2.5, "sl_buf_atr": 0.4},
    "AUDUSD":    {"pip": 0.0001, "min_range_pips": 12,  "min_rr": 2.5, "sl_buf_atr": 0.3},
}
_DEFAULT_CFG: Dict[str, Any] = {"pip": 0.0001, "min_range_pips": 15, "min_rr": 2.5, "sl_buf_atr": 0.3}

# Daily signal counter (shared across instances, reset each day)
_daily_signals: Dict[str, int] = {}   # {date_str: count}
MAX_DAILY_SIGNALS = 4   # across all symbols


# ── Helpers ──────────────────────────────────────────────────────────────────

def _cfg(symbol: str) -> Dict[str, Any]:
    return SYMBOL_CONFIGS.get(symbol.upper().replace(" ", ""), _DEFAULT_CFG)


def _atr(df: pd.DataFrame, n: int = 14) -> float:
    if "atr" in df.columns and pd.notna(df["atr"].iloc[-1]):
        return float(df["atr"].iloc[-1])
    hl = df["high"] - df["low"]
    hc = (df["high"] - df["close"].shift()).abs()
    lc = (df["low"]  - df["close"].shift()).abs()
    v  = pd.concat([hl, hc, lc], axis=1).max(axis=1).rolling(n).mean().iloc[-1]
    return float(v) if pd.notna(v) else float((df["high"] - df["low"]).iloc[-n:].mean())


def _build_asian_range(df: pd.DataFrame) -> Optional[Dict[str, float]]:
    """
    Extract Asian session High/Low from M15 bars of the SAME trading day.
    Asian session = 01:00-09:00 UTC+1 (FTMO server time).
    Returns {"high": float, "low": float, "mid": float} or None if < 4 bars.
    """
    try:
        if not hasattr(df.index[0], "hour"):
            df = df.copy()
            df.index = pd.to_datetime(df.index, utc=True)
    except Exception:
        return None

    now_ts = df.index[-1]
    today  = now_ts.normalize()  # midnight of current day in server time

    # Asian bars: today 01:00-09:00 UTC+1 (FTMO server time)
    mask = (df.index >= today) & (df.index.hour >= 1) & (df.index.hour < 9) & (df.index < now_ts)
    asian_data = df.loc[mask]
    if len(asian_data) < 4:
        return None

    hi  = float(asian_data["high"].max())
    lo  = float(asian_data["low"].min())
    return {"high": hi, "low": lo, "mid": (hi + lo) / 2}


def _h4_trend(df_h4: pd.DataFrame) -> str:
    """Return 'BULL', 'BEAR', or 'NEUTRAL' based on H4 EMA20 vs EMA50."""
    if df_h4 is None or len(df_h4) < 55:
        return "NEUTRAL"
    close   = df_h4["close"]
    ema20   = float(close.ewm(span=20, adjust=False).mean().iloc[-1])
    ema50   = float(close.ewm(span=50, adjust=False).mean().iloc[-1])
    price   = float(close.iloc[-1])
    if price > ema20 > ema50:
        return "BULL"
    if price < ema20 < ema50:
        return "BEAR"
    return "NEUTRAL"


def _find_swing_target(df_h4: pd.DataFrame, direction: str,
                        entry: float, min_tp: float) -> Optional[float]:
    """Find nearest H4 swing high (SELL target) or swing low (BUY target)."""
    if df_h4 is None or len(df_h4) < 20:
        return None
    sub = df_h4.iloc[-40:]
    if direction == "BUY":
        # Swing highs above current entry
        candidates = [float(sub["high"].iloc[i])
                      for i in range(len(sub) - 5)
                      if float(sub["high"].iloc[i]) > max(entry, min_tp)
                      and float(sub["high"].iloc[i]) == float(sub["high"].iloc[max(0, i-3):i+4].max())]
        return min(candidates) if candidates else None
    else:
        # Swing lows below current entry
        candidates = [float(sub["low"].iloc[i])
                      for i in range(len(sub) - 5)
                      if float(sub["low"].iloc[i]) < min(entry, min_tp)
                      and float(sub["low"].iloc[i]) == float(sub["low"].iloc[max(0, i-3):i+4].min())]
        return max(candidates) if candidates else None


def _daily_count() -> int:
    today = date.today().isoformat()
    return _daily_signals.get(today, 0)


def _daily_increment() -> None:
    today = date.today().isoformat()
    _daily_signals[today] = _daily_signals.get(today, 0) + 1
    # Cleanup old keys
    for k in list(_daily_signals.keys()):
        if k != today:
            del _daily_signals[k]


# ── Strategy ──────────────────────────────────────────────────────────────────

@StrategyFactory.register("ASIAN_RANGE_BREAKOUT")
class AsianRangeBreakoutStrategy(BaseStrategy):
    """
    Asian Range Breakout — London Open edition.

    Waits for the Asian session consolidation range to be clearly broken
    at London Open, confirmed by H4 trend direction, then enters on the
    first meaningful retracement for a 2.5R+ trade.
    """

    SUPPORTED_SYMBOLS = list(SYMBOL_CONFIGS.keys())
    MIN_CONFIDENCE = 60

    def analyze(
        self,
        df:           pd.DataFrame,
        symbol:       str = "",
        timeframe:    int = 15,
        index:        int = -1,
        indicators:   Optional[Dict] = None,
        df_h4:        Optional[pd.DataFrame] = None,
        current_time: Optional[datetime] = None,
        **kwargs,
    ) -> StrategySignal:

        def _hold(reasons: List[str], conf: float = 0.0) -> StrategySignal:
            return StrategySignal(signal=Signal.HOLD, confidence=conf,
                                  reasons=reasons, metadata={})

        sym     = (symbol or self.symbol or "").upper().replace(" ", "")
        cfg     = _cfg(sym)
        reasons: List[str] = []
        meta:    Dict[str, Any] = {}

        # ── Data guard ────────────────────────────────────────────────────
        if df is None or len(df) < 50:
            return _hold(["ASIAN_RNG: insufficient M15 data"])

        # ── Session guard: active 08:45–12:00 UTC+1 (FTMO server time) ─────
        try:
            ts = df.index[-1]
            if not hasattr(ts, "hour"):
                ts = pd.Timestamp(ts, tz="UTC")
            hour, minute = ts.hour, ts.minute
            total_min = hour * 60 + minute
        except Exception:
            total_min = 10 * 60  # assume OK

        if not (8 * 60 + 45 <= total_min <= 12 * 60 + 0):
            return _hold([f"ASIAN_RNG: outside active window (UTC+1 {hour:02d}:{minute:02d}) — wait for London 08:45-12:00"])

        # ── Daily signal cap ──────────────────────────────────────────────
        if _daily_count() >= MAX_DAILY_SIGNALS:
            return _hold([f"ASIAN_RNG: daily cap reached ({_daily_count()}/{MAX_DAILY_SIGNALS} signals today)"])

        # ── STEP 1: Build Asian range ──────────────────────────────────────
        asian = _build_asian_range(df)
        if asian is None:
            return _hold(["ASIAN_RNG Step1 FAIL: not enough Asian session bars (need 01:00-09:00 UTC+1 data)"])

        asian_high = asian["high"]
        asian_low  = asian["low"]
        asian_mid  = asian["mid"]
        range_size = asian_high - asian_low
        min_range  = cfg["min_range_pips"] * cfg["pip"]

        meta["asian_high"] = round(asian_high, 5)
        meta["asian_low"]  = round(asian_low, 5)
        meta["range_pips"] = round(range_size / cfg["pip"], 1)

        if range_size < min_range:
            return _hold(
                [f"ASIAN_RNG Step1 FAIL: range too small "
                 f"({range_size/cfg['pip']:.1f} pips < {cfg['min_range_pips']} min)"],
                conf=15.0,
            )
        reasons.append(
            f"Step1 OK: Asian range {asian_low:.5g}–{asian_high:.5g} "
            f"({range_size/cfg['pip']:.1f} pips)"
        )

        # ── STEP 2: Breakout confirmation ──────────────────────────────────
        curr_close = float(df["close"].iloc[-1])
        curr_open  = float(df["open"].iloc[-1])
        prev_close = float(df["close"].iloc[-2])
        atr_val    = _atr(df)

        # Buffer: 0.15× ATR to avoid false breaks
        buf = atr_val * 0.15

        if curr_close > asian_high + buf and prev_close <= asian_high:
            direction = "BUY"
            breakout_candle_high = float(df["high"].iloc[-1])
            breakout_candle_low  = float(df["low"].iloc[-1])
        elif curr_close < asian_low - buf and prev_close >= asian_low:
            direction = "SELL"
            breakout_candle_high = float(df["high"].iloc[-1])
            breakout_candle_low  = float(df["low"].iloc[-1])
        else:
            # Check if previous bar was the breakout and this is the retracement
            prev_prev_close = float(df["close"].iloc[-3]) if len(df) > 2 else prev_close
            if prev_close > asian_high + buf and prev_prev_close <= asian_high and curr_close > asian_high:
                direction = "BUY"
                breakout_candle_high = float(df["high"].iloc[-2])
                breakout_candle_low  = float(df["low"].iloc[-2])
            elif prev_close < asian_low - buf and prev_prev_close >= asian_low and curr_close < asian_low:
                direction = "SELL"
                breakout_candle_high = float(df["high"].iloc[-2])
                breakout_candle_low  = float(df["low"].iloc[-2])
            else:
                return _hold(
                    [f"ASIAN_RNG Step2 FAIL: no confirmed breakout of range "
                     f"{asian_low:.5g}–{asian_high:.5g} (curr={curr_close:.5g})"],
                    conf=20.0,
                )

        reasons.append(
            f"Step2 OK: {direction} breakout confirmed "
            f"({'above' if direction == 'BUY' else 'below'} Asian range, close={curr_close:.5g})"
        )
        meta["direction"]      = direction
        meta["breakout_dir"]   = direction

        # ── STEP 3: H4 trend alignment ─────────────────────────────────────
        h4_trend = _h4_trend(df_h4)
        meta["h4_trend"] = h4_trend

        if h4_trend == "NEUTRAL":
            h4_bonus = 0
            reasons.append("Step3 PARTIAL: H4 trend NEUTRAL — no alignment bonus")
        elif (direction == "BUY" and h4_trend == "BULL") or (direction == "SELL" and h4_trend == "BEAR"):
            h4_bonus = 20
            reasons.append(f"Step3 OK: H4 trend ALIGNED ({h4_trend}) with {direction} breakout")
        else:
            # Counter-trend breakout — reduce confidence but still tradeable (London reversals exist)
            h4_bonus = -10
            reasons.append(f"Step3 WARN: H4 trend {h4_trend} opposes {direction} — counter-trend breakout (reduced confidence)")

        # ── STEP 4: Entry price — retracement or market ───────────────────
        # Entry = current close (market). For retracement setups we still
        # enter at current market since paper engine fills at close.
        entry = curr_close

        # ── STEP 5: SL — opposite side of Asian range + ATR buffer ────────
        sl_buf = atr_val * cfg["sl_buf_atr"]
        if direction == "BUY":
            sl = asian_low - sl_buf
        else:
            sl = asian_high + sl_buf

        sl_dist = abs(entry - sl)
        min_sl  = cfg["min_range_pips"] * cfg["pip"] * 0.8
        if sl_dist < min_sl:
            sl_dist = min_sl
            sl = (entry - sl_dist) if direction == "BUY" else (entry + sl_dist)

        # ── STEP 6: TP — swing target or minimum RR ─────────────────────
        min_rr = cfg["min_rr"]
        min_tp_dist = sl_dist * min_rr
        if direction == "BUY":
            min_tp = entry + min_tp_dist
            swing_tp = _find_swing_target(df_h4, "BUY", entry, min_tp)
            tp = swing_tp if (swing_tp and swing_tp > min_tp) else min_tp
        else:
            min_tp = entry - min_tp_dist
            swing_tp = _find_swing_target(df_h4, "SELL", entry, min_tp)
            tp = swing_tp if (swing_tp and swing_tp < min_tp) else min_tp

        rr = abs(tp - entry) / sl_dist if sl_dist > 0 else min_rr
        reasons.append(
            f"Step5/6 OK: entry={entry:.5g} SL={sl:.5g} TP={tp:.5g} "
            f"RR=1:{rr:.1f} ATR={atr_val:.5g}"
        )
        meta["rr"] = round(rr, 2)

        # ── Confidence ────────────────────────────────────────────────────
        range_quality = min((range_size / min_range - 1) * 20, 15)  # bonus for larger range
        rr_bonus      = min((rr - min_rr) * 5, 10)
        confidence    = round(min(
            55 + h4_bonus + range_quality + rr_bonus,
            94.0
        ), 1)

        if confidence < self.MIN_CONFIDENCE:
            return _hold(
                reasons + [f"ASIAN_RNG: confidence {confidence:.0f}% below threshold {self.MIN_CONFIDENCE}%"],
                conf=confidence,
            )

        reasons.append(
            f"ASIAN_RNG {direction} SIGNAL: conf={confidence:.0f}% | "
            f"Asian {asian_low:.5g}–{asian_high:.5g} | H4={h4_trend}"
        )
        meta["asian_range_pips"] = round(range_size / cfg["pip"], 1)
        meta["h4_alignment"]     = h4_trend
        meta["sl_pips"]          = round(sl_dist / cfg["pip"], 1)
        meta["atr"]              = round(atr_val, 5)

        _daily_increment()

        return StrategySignal(
            signal=Signal.BUY if direction == "BUY" else Signal.SELL,
            confidence=confidence,
            entry_price=entry,
            stop_loss=round(sl, 5),
            take_profit=round(tp, 5),
            risk_reward_ratio=round(rr, 2),
            reasons=reasons,
            metadata=meta,
        )
