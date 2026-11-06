"""
TJR Strategy — 6-Step Institutional Daytrading Framework.

Architecture:
  STEP 1  H4   → Liquidity sweep detection (wick above/below swing H/L + close back inside)
  STEP 2  M15  → First confirmation: BOS / CHoCH / FVG / IFVG / 79% extension
  STEP 3  M15  → Continuation zone: FVG / Order Block / Breaker Block / EQ (50%)
  STEP 4  M5   → Micro-confirmation: BOS / CHoCH / FVG on lower TF
  STEP 5  Entry logic: SL beyond invalidation point, 1% risk
  STEP 6  Target: nearest draw on liquidity at min 2.0 RR

SMT Divergence pairs (detected when second symbol data is passed via kwargs):
  EURUSD <-> GBPUSD
  USDJPY <-> GBPJPY
  XAUUSD <-> XAGUSD

Symbols: EURUSD GBPUSD USDJPY GBPJPY XAUUSD XAGUSD US30.cash EURJPY
"""
from __future__ import annotations

import pandas as pd
import numpy as np
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from ..base_strategy import BaseStrategy, Signal, StrategySignal
from ..strategy_factory import StrategyFactory


# ═══════════════════════════════════════════════════════════════════════════════
#  SYMBOL CONFIGS
# ═══════════════════════════════════════════════════════════════════════════════

SYMBOL_CONFIGS: Dict[str, Dict[str, Any]] = {
    "EURUSD":   {"pip_size": 0.0001, "min_sl_pips": 12, "min_rr": 2.0, "spread_pips": 1.0},
    "GBPUSD":   {"pip_size": 0.0001, "min_sl_pips": 12, "min_rr": 2.0, "spread_pips": 1.2},
    "USDJPY":   {"pip_size": 0.01,   "min_sl_pips": 12, "min_rr": 2.0, "spread_pips": 1.0},
    "GBPJPY":   {"pip_size": 0.01,   "min_sl_pips": 20, "min_rr": 2.0, "spread_pips": 2.0},
    "EURJPY":   {"pip_size": 0.01,   "min_sl_pips": 15, "min_rr": 2.0, "spread_pips": 1.5},
    "XAUUSD":   {"pip_size": 0.1,    "min_sl_pips": 40, "min_rr": 2.0, "spread_pips": 3.0},
    "XAGUSD":   {"pip_size": 0.01,   "min_sl_pips": 25, "min_rr": 2.0, "spread_pips": 3.0},
    "US30.CASH":{"pip_size": 1.0,    "min_sl_pips": 40, "min_rr": 2.0, "spread_pips": 2.0},
    "AUDUSD":   {"pip_size": 0.0001, "min_sl_pips": 12, "min_rr": 2.0, "spread_pips": 1.2},
    "NZDUSD":   {"pip_size": 0.0001, "min_sl_pips": 12, "min_rr": 2.0, "spread_pips": 1.5},
    "US100.CASH":{"pip_size": 1.0,   "min_sl_pips": 40, "min_rr": 2.0, "spread_pips": 2.0},
}
_DEFAULT_CFG: Dict[str, Any] = {"pip_size": 0.0001, "min_sl_pips": 12, "min_rr": 2.0, "spread_pips": 1.5}

SMT_PAIRS: Dict[str, str] = {
    "EURUSD": "GBPUSD",
    "GBPUSD": "EURUSD",
    "USDJPY": "GBPJPY",
    "GBPJPY": "USDJPY",
    "XAUUSD": "XAGUSD",
    "XAGUSD": "XAUUSD",
}

# Server clock (New York + 7 h). London 08:00-17:00 London, New York 08:00-16:00 New York.
_LONDON_START, _LONDON_END    = 10, 19
_NY_START,     _NY_END        = 15, 23
_PREMARKET_START, _PREMARKET_END = 14, 15


# ═══════════════════════════════════════════════════════════════════════════════
#  HELPER FUNCTIONS
# ═══════════════════════════════════════════════════════════════════════════════

def _cfg(symbol: str) -> Dict[str, Any]:
    return SYMBOL_CONFIGS.get(symbol.upper(), _DEFAULT_CFG)


def _swing_highs_lows(df: pd.DataFrame, lookback: int = 5
                      ) -> Tuple[List[int], List[int]]:
    """Return indices of swing highs and lows."""
    highs, lows = [], []
    for i in range(lookback, len(df) - lookback):
        hi = df["high"].iloc[i]
        lo = df["low"].iloc[i]
        if all(hi >= df["high"].iloc[i - j] for j in range(1, lookback + 1)) and \
           all(hi >= df["high"].iloc[i + j] for j in range(1, lookback + 1)):
            highs.append(i)
        if all(lo <= df["low"].iloc[i - j] for j in range(1, lookback + 1)) and \
           all(lo <= df["low"].iloc[i + j] for j in range(1, lookback + 1)):
            lows.append(i)
    return highs, lows


def _atr(df: pd.DataFrame, period: int = 14) -> float:
    if "atr" in df.columns and pd.notna(df["atr"].iloc[-1]):
        return float(df["atr"].iloc[-1])
    hl  = df["high"] - df["low"]
    hc  = (df["high"] - df["close"].shift()).abs()
    lc  = (df["low"]  - df["close"].shift()).abs()
    tr  = pd.concat([hl, hc, lc], axis=1).max(axis=1)
    val = tr.rolling(period).mean().iloc[-1]
    return float(val) if pd.notna(val) else float(hl.iloc[-period:].mean())


def _find_fvg(df: pd.DataFrame, direction: str, lookback: int = 30
              ) -> Optional[Dict[str, float]]:
    """
    Return the most recent 3-candle Fair Value Gap in given direction.
    BUY FVG: df[i-2].high < df[i].low  (bullish imbalance)
    SELL FVG: df[i-2].low > df[i].high  (bearish imbalance)
    """
    end = len(df) - 1
    start = max(2, end - lookback)
    for i in range(end, start, -1):
        h1 = df["high"].iloc[i - 2]
        l1 = df["low"].iloc[i - 2]
        h3 = df["high"].iloc[i]
        l3 = df["low"].iloc[i]
        if direction == "BUY" and h1 < l3:
            return {"high": l3, "low": h1, "mid": (l3 + h1) / 2}
        if direction == "SELL" and l1 > h3:
            return {"high": l1, "low": h3, "mid": (l1 + h3) / 2}
    return None


def _find_order_block(df: pd.DataFrame, direction: str, lookback: int = 30
                      ) -> Optional[Dict[str, float]]:
    """
    Last opposing candle before the most recent impulse in given direction.
    BUY OB: last bearish candle (close < open) before bullish impulse
    SELL OB: last bullish candle (close > open) before bearish impulse
    """
    end = len(df) - 1
    start = max(1, end - lookback)
    for i in range(end - 1, start, -1):
        c = df["close"].iloc[i]
        o = df["open"].iloc[i]
        c_next = df["close"].iloc[i + 1]
        if direction == "BUY" and c < o:          # bearish OB
            impulse = c_next - c
            if impulse > 0:
                return {"high": df["high"].iloc[i], "low": df["low"].iloc[i],
                        "mid": (df["high"].iloc[i] + df["low"].iloc[i]) / 2}
        if direction == "SELL" and c > o:         # bullish OB
            impulse = c_next - c
            if impulse < 0:
                return {"high": df["high"].iloc[i], "low": df["low"].iloc[i],
                        "mid": (df["high"].iloc[i] + df["low"].iloc[i]) / 2}
    return None


def _find_bos(df: pd.DataFrame, direction: str, lookback: int = 50
              ) -> bool:
    """
    Check if there is a Break of Structure in given direction in last `lookback` bars.
    BUY BOS: recent close breaks above a prior swing high
    SELL BOS: recent close breaks below a prior swing low
    """
    end = len(df)
    sub = df.iloc[max(0, end - lookback):]
    swing_h, swing_l = _swing_highs_lows(sub, lookback=3)
    if direction == "BUY" and swing_h:
        pivot = sub["high"].iloc[swing_h[-1]]
        return bool(sub["close"].iloc[-1] > pivot)
    if direction == "SELL" and swing_l:
        pivot = sub["low"].iloc[swing_l[-1]]
        return bool(sub["close"].iloc[-1] < pivot)
    return False


def _find_choch(df: pd.DataFrame, direction: str, lookback: int = 30
                ) -> bool:
    """
    CHoCH = first Break of Structure against the prior trend.
    We approximate: last significant swing was in the opposite direction,
    and current close has now broken back.
    """
    sub = df.iloc[max(0, len(df) - lookback):]
    if len(sub) < 10:
        return False
    # Prior trend = simple: was price falling (for BUY) or rising (for SELL)?
    mid = len(sub) // 2
    prior_close = sub["close"].iloc[mid]
    current_close = sub["close"].iloc[-1]
    if direction == "BUY" and current_close > prior_close:
        # Price rising after a decline = CHoCH bullish
        return sub["close"].iloc[:mid].mean() > current_close * 0.998
    if direction == "SELL" and current_close < prior_close:
        return sub["close"].iloc[:mid].mean() < current_close * 1.002
    return False


def _session_of(ts) -> str:
    """Return session label for a timestamp."""
    try:
        if hasattr(ts, "hour"):
            h = ts.hour
        else:
            h = pd.Timestamp(ts).hour
    except Exception:
        return "unknown"
    if _PREMARKET_START <= h < _PREMARKET_END:
        return "premarket"
    if _NY_START <= h < _NY_END:
        return "new_york"
    if _LONDON_START <= h < _LONDON_END:
        return "london"
    return "off_hours"


def _detect_smt_divergence(
    df_primary: pd.DataFrame,
    df_smt:     pd.DataFrame,
    direction:  str,
    lookback:   int = 10,
) -> Dict[str, Any]:
    """
    SMT (Smart Money Technique) Divergence detection.

    Compares the last swing extreme of the primary symbol vs its correlated pair.
    Bearish SMT (SELL setup): primary makes a NEW swing high but correlated pair does NOT
                              → institutional divergence → confirms SELL sweep.
    Bullish SMT (BUY setup):  primary makes a NEW swing low but correlated pair does NOT
                              → institutional divergence → confirms BUY sweep.

    Returns {"confirmed": bool, "reason": str}
    """
    if df_smt is None or len(df_smt) < lookback + 2:
        return {"confirmed": False, "reason": "SMT: no correlated pair data"}

    sub_p = df_primary.iloc[-lookback:]
    sub_s = df_smt.iloc[-lookback:]

    if direction == "SELL":
        hi_p = float(sub_p["high"].max())
        hi_s = float(sub_s["high"].max())
        prev_hi_p = float(df_primary.iloc[-(lookback * 2):-lookback]["high"].max()) \
            if len(df_primary) >= lookback * 2 else hi_p * 0.999
        prev_hi_s = float(df_smt.iloc[-(lookback * 2):-lookback]["high"].max()) \
            if len(df_smt) >= lookback * 2 else hi_s * 1.001
        # Primary makes new high, correlated pair does NOT → bearish SMT
        if hi_p > prev_hi_p and hi_s <= prev_hi_s:
            return {
                "confirmed": True,
                "reason": f"SMT SELL: primary new high {hi_p:.5g} but pair failed ({hi_s:.5g} <= {prev_hi_s:.5g})",
            }
        return {"confirmed": False, "reason": f"SMT SELL: no divergence (primary={hi_p:.5g} pair={hi_s:.5g})"}

    else:  # BUY
        lo_p = float(sub_p["low"].min())
        lo_s = float(sub_s["low"].min())
        prev_lo_p = float(df_primary.iloc[-(lookback * 2):-lookback]["low"].min()) \
            if len(df_primary) >= lookback * 2 else lo_p * 1.001
        prev_lo_s = float(df_smt.iloc[-(lookback * 2):-lookback]["low"].min()) \
            if len(df_smt) >= lookback * 2 else lo_s * 0.999
        # Primary makes new low, correlated pair does NOT → bullish SMT
        if lo_p < prev_lo_p and lo_s >= prev_lo_s:
            return {
                "confirmed": True,
                "reason": f"SMT BUY: primary new low {lo_p:.5g} but pair held ({lo_s:.5g} >= {prev_lo_s:.5g})",
            }
        return {"confirmed": False, "reason": f"SMT BUY: no divergence (primary={lo_p:.5g} pair={lo_s:.5g})"}


# ═══════════════════════════════════════════════════════════════════════════════
#  TJR STRATEGY
# ═══════════════════════════════════════════════════════════════════════════════

@StrategyFactory.register("TJR")
class TJRStrategy(BaseStrategy):
    """
    TJR Strategy — 6-step institutional daytrading based on liquidity sweeps.

    Steps:
      1  H4  liquidity sweep (rejection wick above/below swing H/L)
      2  M15 first confirmation (BOS / CHoCH / FVG / IFVG / 79% extension)
      3  M15 continuation zone (FVG / OB / Breaker / EQ 50%)
      4  M5  micro-confirmation (BOS / CHoCH / FVG)
      5  Entry: SL beyond invalidation, position sized at 1% risk
      6  Target: nearest Draw on Liquidity, RR >= 2.0
    """

    MAX_SIGNALS_PER_DAY = 3  # no cap of its own

    SUPPORTED_SYMBOLS = [
        "EURUSD", "GBPUSD", "USDJPY", "GBPJPY",
        "XAUUSD", "XAGUSD", "US30.cash", "EURJPY",
        "AUDUSD", "NZDUSD", "US100.cash",
    ]

    # ── Entry parameters ──────────────────────────────────────────────────────
    H4_SWEEP_LOOKBACK    = 10   # H4 candles to scan for sweep
    H4_SWEEP_WICK_MIN    = 0.3  # min wick/body ratio to qualify as sweep
    M15_LOOKBACK         = 60   # M15 bars for structure analysis
    M5_LOOKBACK          = 40   # M5 bars for micro confirmation
    DOL_LOOKBACK         = 20   # H4 bars to search for draw on liquidity
    MIN_CONFIDENCE_ENTRY = 55   # minimum confidence to generate a signal

    # ── Public API ────────────────────────────────────────────────────────────

    def analyze(
        self,
        df:           pd.DataFrame,
        symbol:       str = "",
        timeframe:    int = 15,
        df_h4:        Optional[pd.DataFrame] = None,
        df_m5:        Optional[pd.DataFrame] = None,
        df_smt:       Optional[pd.DataFrame] = None,
        current_time: Optional[datetime] = None,
        **kwargs,
    ) -> StrategySignal:
        """Run the 6-step TJR pipeline and return a StrategySignal."""

        def _hold(reasons: List[str], conf: float = 0.0) -> StrategySignal:
            return StrategySignal(
                signal=Signal.HOLD, confidence=conf, reasons=reasons, metadata={}
            )

        reasons: List[str] = []
        meta:    Dict[str, Any] = {}
        cfg = _cfg(symbol)

        # ── Data guards ────────────────────────────────────────────────────
        if df is None or len(df) < 50:
            return _hold(["TJR: insufficient M15 data"])
        if df_h4 is None or len(df_h4) < self.H4_SWEEP_LOOKBACK + 5:
            return _hold(["TJR: insufficient H4 data"])

        # ── Session filter ─────────────────────────────────────────────────
        ts   = df.index[-1] if hasattr(df.index[-1], "hour") else df["time"].iloc[-1]
        sess = _session_of(ts)
        meta["session"] = sess
        if sess == "off_hours":
            return _hold([f"TJR: off-hours session ({sess}) — waiting for London/NY"])

        # ════════════════════════════════════════════════════════════════════
        # STEP 1 — H4 Liquidity Sweep
        # ════════════════════════════════════════════════════════════════════
        sweep = self._detect_h4_sweep(df_h4)
        if not sweep["swept"]:
            return _hold(["TJR Step1 FAIL: no H4 liquidity sweep in recent bars"])

        direction:    str   = sweep["direction"]   # "BUY" or "SELL"
        swept_level:  float = sweep["level"]
        invalidation: float = sweep["invalidation"]

        reasons.append(
            f"Step1 OK: H4 {sweep['sweep_type']} swept {swept_level:.5g} "
            f"-> {direction} reversal (session={sess})"
        )
        meta["h4_sweep"] = sweep

        # ── SMT Divergence check (confidence bonus, not a hard gate) ───────
        smt_pair = SMT_PAIRS.get(symbol.upper())
        smt_result = _detect_smt_divergence(df_h4, df_smt, direction, lookback=10)
        meta["smt_divergence"] = smt_result
        if smt_result["confirmed"]:
            reasons.append(f"SMT OK: {smt_result['reason']}")
        else:
            reasons.append(f"SMT SKIP: {smt_result['reason']}"
                           + (f" (pair={smt_pair})" if smt_pair else " (no pair defined)"))

        # ════════════════════════════════════════════════════════════════════
        # STEP 2 — M15 First Confirmation
        # ════════════════════════════════════════════════════════════════════
        conf = self._m15_confirmation(df, direction)
        if not conf["confirmed"]:
            return _hold(
                reasons + [f"TJR Step2 FAIL: {conf['reason']}"],
                conf=15.0,
            )
        reasons.append(f"Step2 OK: {conf['type']}")
        meta["m15_conf"] = conf

        # ════════════════════════════════════════════════════════════════════
        # STEP 3 — M15 Continuation Zone
        # ════════════════════════════════════════════════════════════════════
        zone = self._find_continuation_zone(df, direction, cfg)
        if not zone["found"]:
            return _hold(
                reasons + [f"TJR Step3 FAIL: {zone['reason']}"],
                conf=25.0,
            )
        reasons.append(
            f"Step3 OK: {zone['type']} zone "
            f"{zone['zone_low']:.5g} - {zone['zone_high']:.5g}"
        )
        meta["entry_zone"] = zone

        # ════════════════════════════════════════════════════════════════════
        # STEP 4 — M5 Micro-Confirmation (optional gate)
        # ════════════════════════════════════════════════════════════════════
        m5_ok = False
        if df_m5 is not None and len(df_m5) >= 20:
            micro = self._m5_micro_confirmation(df_m5, direction)
            m5_ok = micro["confirmed"]
            reasons.append(
                f"Step4 {'OK: ' + micro['type'] if m5_ok else 'PARTIAL: ' + micro['reason']}"
            )
            meta["m5_micro"] = micro
        else:
            reasons.append("Step4 SKIP: no M5 data — relying on M15 confirmation")
            meta["m5_micro"] = None

        # ════════════════════════════════════════════════════════════════════
        # STEP 5 — Entry + SL
        # ════════════════════════════════════════════════════════════════════
        entry = zone["entry"]
        pip   = cfg["pip_size"]

        # SL: beyond the invalidation level + small ATR buffer
        atr_val  = _atr(df)
        sl_buf   = atr_val * 0.15
        if direction == "BUY":
            sl = invalidation - sl_buf
        else:
            sl = invalidation + sl_buf

        sl_dist = abs(entry - sl)
        min_sl  = cfg["min_sl_pips"] * pip
        if sl_dist < min_sl:
            sl_dist = min_sl
            sl = (entry - sl_dist) if direction == "BUY" else (entry + sl_dist)

        # ════════════════════════════════════════════════════════════════════
        # STEP 6 — Target: Draw on Liquidity
        # ════════════════════════════════════════════════════════════════════
        min_rr  = cfg["min_rr"]
        min_tp  = (entry + sl_dist * min_rr) if direction == "BUY" else (entry - sl_dist * min_rr)
        dol     = self._find_draw_on_liquidity(df_h4, direction, entry, min_tp)

        if dol["found"]:
            tp = dol["level"]
            reasons.append(f"Step6 OK: DoL {dol['dol_type']} at {tp:.5g}")
        else:
            tp = min_tp
            reasons.append(f"Step6: ATR-based TP {tp:.5g} (RR {min_rr:.1f})")

        # The order goes at market. The levels stay those of the zone; its minimum ratio is the one the fill gets.
        entry = float(df["close"].iloc[-1])
        if not self.is_geometry_valid(direction, entry, sl, tp):
            return _hold(reasons + [f"TJR: price {entry:.5g} is beyond its stop {sl:.5g} or target {tp:.5g}"], conf=35.0)

        rr = abs(tp - entry) / abs(entry - sl)
        if rr < min_rr:
            return _hold(
                reasons + [f"TJR Step6 FAIL: RR {rr:.2f} < min {min_rr:.1f}"],
                conf=35.0,
            )

        # ── Confidence scoring ─────────────────────────────────────────────
        confidence = self._score(sweep, conf, zone, m5_ok, dol, rr)
        if smt_result["confirmed"]:
            confidence = round(min(confidence + 10, 100.0), 1)
        reasons.append(f"TJR confidence={confidence:.0f}%  RR=1:{rr:.1f}")
        meta.update({
            "direction":   direction,
            "rr":          round(rr, 2),
            "session":     sess,
            "m5_ok":       m5_ok,
            "dol_found":   dol["found"],
            "smt_confirmed": smt_result["confirmed"],
        })

        if confidence < self.MIN_CONFIDENCE_ENTRY:
            return _hold(
                reasons + [f"TJR: confidence {confidence:.0f}% < threshold {self.MIN_CONFIDENCE_ENTRY}%"],
                conf=confidence,
            )

        sig = Signal.BUY if direction == "BUY" else Signal.SELL
        return StrategySignal(
            signal=sig,
            confidence=confidence,
            entry_price=entry,
            stop_loss=sl,
            take_profit=tp,
            risk_reward_ratio=round(rr, 2),
            reasons=reasons,
            metadata=meta,
        )

    # ══════════════════════════════════════════════════════════════════════════
    #  STEP 1 — H4 LIQUIDITY SWEEP
    # ══════════════════════════════════════════════════════════════════════════

    def _detect_h4_sweep(self, df: pd.DataFrame) -> Dict[str, Any]:
        """
        Detect a liquidity sweep on H4.
        A valid sweep: candle wicks beyond a prior swing H/L then closes back inside.
        Returns: {swept, direction, level, invalidation, sweep_type}
        """
        n      = len(df)
        window = min(self.H4_SWEEP_LOOKBACK, n - 2)
        sub    = df.iloc[-(window + 1):]  # live, paper and validator only pass closed candles

        swing_h, swing_l = _swing_highs_lows(sub, lookback=3)

        last = df.iloc[-1]  # last closed H4 candle

        # ── Bearish sweep: wick above prior swing high then close back below ──
        for hi in reversed(swing_h):
            level = sub["high"].iloc[hi]
            if last["high"] > level and last["close"] < level:
                # Confirmed bearish sweep → expect SELL reversal
                body_top = max(last["open"], last["close"])
                wick_top = last["high"] - body_top
                body     = abs(last["close"] - last["open"])
                if body > 0 and wick_top / body >= self.H4_SWEEP_WICK_MIN:
                    return {
                        "swept":        True,
                        "direction":    "SELL",
                        "level":        level,
                        "invalidation": last["high"],
                        "sweep_type":   "bearish_high_sweep",
                    }

        # ── Bullish sweep: wick below prior swing low then close back above ──
        for li in reversed(swing_l):
            level = sub["low"].iloc[li]
            if last["low"] < level and last["close"] > level:
                body_bot = min(last["open"], last["close"])
                wick_bot = body_bot - last["low"]
                body     = abs(last["close"] - last["open"])
                if body > 0 and wick_bot / body >= self.H4_SWEEP_WICK_MIN:
                    return {
                        "swept":        True,
                        "direction":    "BUY",
                        "level":        level,
                        "invalidation": last["low"],
                        "sweep_type":   "bullish_low_sweep",
                    }

        # ── Relaxed scan: engulfing wick without strict body ratio ─────────
        for hi in reversed(swing_h[-3:]) if swing_h else []:
            level = sub["high"].iloc[hi]
            if last["high"] > level and last["close"] < level:
                return {
                    "swept":        True,
                    "direction":    "SELL",
                    "level":        level,
                    "invalidation": last["high"],
                    "sweep_type":   "bearish_sweep_relaxed",
                }
        for li in reversed(swing_l[-3:]) if swing_l else []:
            level = sub["low"].iloc[li]
            if last["low"] < level and last["close"] > level:
                return {
                    "swept":        True,
                    "direction":    "BUY",
                    "level":        level,
                    "invalidation": last["low"],
                    "sweep_type":   "bullish_sweep_relaxed",
                }

        return {"swept": False}

    # ══════════════════════════════════════════════════════════════════════════
    #  STEP 2 — M15 FIRST CONFIRMATION
    # ══════════════════════════════════════════════════════════════════════════

    def _m15_confirmation(self, df: pd.DataFrame, direction: str) -> Dict[str, Any]:
        """
        Check for at least one M15 confirmation signal in the reversal direction.
        Checks in order: CHoCH, BOS, IFVG, FVG, 79% Fibonacci extension.
        """
        sub = df.iloc[-self.M15_LOOKBACK:]

        # ── CHoCH (most reliable) ─────────────────────────────────────────
        if _find_choch(sub, direction):
            return {"confirmed": True, "type": "M15 CHoCH (Change of Character)"}

        # ── BOS ────────────────────────────────────────────────────────────
        if _find_bos(sub, direction):
            return {"confirmed": True, "type": "M15 BOS (Break of Structure)"}

        # ── IFVG — previously opposing FVG now tapped and flipped ─────────
        opp_dir = "SELL" if direction == "BUY" else "BUY"
        ifvg    = _find_fvg(sub, opp_dir, lookback=20)
        current = sub["close"].iloc[-1]
        if ifvg:
            tapped = (direction == "BUY"  and current >= ifvg["low"]  and current <= ifvg["high"]) or \
                     (direction == "SELL" and current <= ifvg["high"] and current >= ifvg["low"])
            if tapped:
                return {"confirmed": True, "type": f"M15 IFVG tap ({ifvg['low']:.5g}-{ifvg['high']:.5g})"}

        # ── FVG in reversal direction ──────────────────────────────────────
        fvg = _find_fvg(sub, direction, lookback=20)
        if fvg:
            return {"confirmed": True, "type": f"M15 FVG ({fvg['low']:.5g}-{fvg['high']:.5g})"}

        # ── 79% Fibonacci extension of recent leg ─────────────────────────
        if self._is_at_79_extension(sub, direction):
            return {"confirmed": True, "type": "M15 79% Fibonacci extension"}

        return {"confirmed": False, "reason": "no CHoCH / BOS / FVG / IFVG / 79% on M15"}

    # ══════════════════════════════════════════════════════════════════════════
    #  STEP 3 — M15 CONTINUATION ZONE
    # ══════════════════════════════════════════════════════════════════════════

    def _find_continuation_zone(
        self, df: pd.DataFrame, direction: str, cfg: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Look for a valid entry zone in the reversal direction.
        Priority: FVG → Order Block → Equilibrium (50% fib)
        """
        sub    = df.iloc[-self.M15_LOOKBACK:]
        close  = sub["close"].iloc[-1]

        # ── FVG ───────────────────────────────────────────────────────────
        fvg = _find_fvg(sub, direction, lookback=40)
        if fvg:
            entry = fvg["mid"]
            if direction == "BUY" and close > fvg["low"]:   # price has entered FVG
                return {"found": True, "type": "FVG",
                        "zone_low": fvg["low"], "zone_high": fvg["high"], "entry": entry}
            if direction == "SELL" and close < fvg["high"]:
                return {"found": True, "type": "FVG",
                        "zone_low": fvg["low"], "zone_high": fvg["high"], "entry": entry}

        # ── Order Block ───────────────────────────────────────────────────
        ob = _find_order_block(sub, direction, lookback=40)
        if ob:
            entry = ob["mid"]
            if direction == "BUY" and close >= ob["low"] and close <= ob["high"]:
                return {"found": True, "type": "OB",
                        "zone_low": ob["low"], "zone_high": ob["high"], "entry": entry}
            if direction == "SELL" and close <= ob["high"] and close >= ob["low"]:
                return {"found": True, "type": "OB",
                        "zone_low": ob["low"], "zone_high": ob["high"], "entry": entry}

        # ── Equilibrium (50% retracement of recent impulse) ───────────────
        eq = self._find_equilibrium(sub, direction)
        if eq["found"]:
            return {"found": True, "type": "EQ (50%)",
                    "zone_low": eq["low"], "zone_high": eq["high"],
                    "entry": eq["eq"]}

        # ── Relaxed: use current price as entry if BOS/CHoCH confirmed ────
        # (price is already in discount/premium area)
        atr_val = _atr(sub)
        if direction == "BUY":
            zone_lo = close - atr_val * 0.5
            zone_hi = close + atr_val * 0.2
        else:
            zone_lo = close - atr_val * 0.2
            zone_hi = close + atr_val * 0.5

        return {"found": True, "type": "Market entry (no clean zone)",
                "zone_low": zone_lo, "zone_high": zone_hi, "entry": close}

    # ══════════════════════════════════════════════════════════════════════════
    #  STEP 4 — M5 MICRO CONFIRMATION
    # ══════════════════════════════════════════════════════════════════════════

    def _m5_micro_confirmation(self, df: pd.DataFrame, direction: str) -> Dict[str, Any]:
        """Micro-confirmation on M5: BOS / CHoCH / FVG."""
        sub = df.iloc[-self.M5_LOOKBACK:]

        if _find_choch(sub, direction, lookback=20):
            return {"confirmed": True, "type": "M5 CHoCH"}

        if _find_bos(sub, direction, lookback=20):
            return {"confirmed": True, "type": "M5 BOS"}

        fvg = _find_fvg(sub, direction, lookback=15)
        if fvg:
            c = sub["close"].iloc[-1]
            in_fvg = (fvg["low"] <= c <= fvg["high"])
            if in_fvg:
                return {"confirmed": True, "type": f"M5 FVG ({fvg['low']:.5g}-{fvg['high']:.5g})"}

        return {"confirmed": False, "reason": "no M5 BOS / CHoCH / FVG"}

    # ══════════════════════════════════════════════════════════════════════════
    #  STEP 6 — DRAW ON LIQUIDITY
    # ══════════════════════════════════════════════════════════════════════════

    def _find_draw_on_liquidity(
        self,
        df_h4:     pd.DataFrame,
        direction: str,
        entry:     float,
        min_tp:    float,
    ) -> Dict[str, Any]:
        """
        Find the nearest previous draw on liquidity beyond entry in the trade direction.
        Candidates: swing H/L on H4, equal H/L within 0.05% tolerance.
        """
        sub = df_h4.iloc[-self.DOL_LOOKBACK:]
        swing_h, swing_l = _swing_highs_lows(sub, lookback=3)

        tol = entry * 0.0005  # 0.05% for equal H/L detection

        candidates: List[Tuple[float, str]] = []

        if direction == "BUY":
            for hi in swing_h:
                lvl = sub["high"].iloc[hi]
                if lvl > min_tp:
                    candidates.append((lvl, "swing_high"))
            # Equal highs: multiple highs within tolerance band
            for hi in swing_h:
                for hj in swing_h:
                    if hi != hj:
                        a = sub["high"].iloc[hi]
                        b = sub["high"].iloc[hj]
                        if abs(a - b) < tol and a > min_tp:
                            candidates.append((a, "equal_highs"))

        if direction == "SELL":
            for li in swing_l:
                lvl = sub["low"].iloc[li]
                if lvl < min_tp:
                    candidates.append((lvl, "swing_low"))
            for li in swing_l:
                for lj in swing_l:
                    if li != lj:
                        a = sub["low"].iloc[li]
                        b = sub["low"].iloc[lj]
                        if abs(a - b) < tol and a < min_tp:
                            candidates.append((a, "equal_lows"))

        if not candidates:
            return {"found": False}

        # Nearest valid target
        if direction == "BUY":
            best = min(candidates, key=lambda x: x[0])
        else:
            best = max(candidates, key=lambda x: x[0])

        return {"found": True, "level": best[0], "dol_type": best[1]}

    # ══════════════════════════════════════════════════════════════════════════
    #  HELPERS
    # ══════════════════════════════════════════════════════════════════════════

    @staticmethod
    def _is_at_79_extension(df: pd.DataFrame, direction: str) -> bool:
        """True if the last close is near the 79% Fibonacci extension of the impulse leg."""
        if len(df) < 20:
            return False
        recent = df.iloc[-20:]
        hi  = recent["high"].max()
        lo  = recent["low"].min()
        rng = hi - lo
        if rng == 0:
            return False
        ext_79 = lo + rng * 0.79 if direction == "SELL" else hi - rng * 0.79
        close  = recent["close"].iloc[-1]
        return abs(close - ext_79) / rng < 0.05

    @staticmethod
    def _find_equilibrium(df: pd.DataFrame, direction: str) -> Dict[str, Any]:
        """50% retracement level of the most recent impulse leg."""
        if len(df) < 20:
            return {"found": False}
        recent = df.iloc[-20:]
        hi  = recent["high"].max()
        lo  = recent["low"].min()
        rng = hi - lo
        if rng == 0:
            return {"found": False}
        eq  = (hi + lo) / 2
        tol = rng * 0.05
        close = recent["close"].iloc[-1]
        if abs(close - eq) <= tol:
            return {"found": True, "eq": eq, "low": eq - tol, "high": eq + tol}
        return {"found": False}

    @staticmethod
    def _score(
        sweep:  Dict,
        conf:   Dict,
        zone:   Dict,
        m5_ok:  bool,
        dol:    Dict,
        rr:     float,
    ) -> float:
        """Confidence score 0-100."""
        score = 0.0

        # Step 1: sweep quality
        if "relaxed" in sweep.get("sweep_type", ""):
            score += 15
        else:
            score += 25

        # Step 2: confirmation quality
        type_scores = {
            "CHoCH": 25, "BOS": 18, "IFVG": 20, "FVG": 15, "79%": 12,
        }
        for k, v in type_scores.items():
            if k in conf.get("type", ""):
                score += v
                break
        else:
            score += 8

        # Step 3: zone quality
        zone_scores = {"FVG": 18, "OB": 15, "Breaker": 15, "EQ": 12, "Market": 5}
        for k, v in zone_scores.items():
            if k in zone.get("type", ""):
                score += v
                break
        else:
            score += 5

        # Step 4: M5 micro
        score += 10 if m5_ok else 3

        # Step 6: DoL found
        score += 8 if dol.get("found") else 0

        # RR bonus
        if rr >= 3.0:
            score += 8
        elif rr >= 2.5:
            score += 5
        elif rr >= 2.0:
            score += 2

        return round(min(score, 100.0), 1)
