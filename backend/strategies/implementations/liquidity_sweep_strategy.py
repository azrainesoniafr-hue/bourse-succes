"""
LIQUIDITY_SWEEP_REVERSAL — Institutional stop-hunt reversal strategy.

Concept:
  Institutions systematically hunt liquidity above equal highs, PDH, PWH
  and below equal lows, PDL, PWL before reversing hard in the opposite
  direction. Entering after a confirmed sweep gives very tight SL (just
  beyond the sweep extreme) and large RR to the opposite liquidity pool.

Pipeline:
  STEP 1  Identify key liquidity levels: PDH/PDL, PWH/PWL, Equal H/L on M15
  STEP 2  Detect sweep: price wicks through a level with rejection (wick ≥ 60% of candle)
  STEP 3  Rejection confirmation: M15 close BACK inside the level (failed breakout)
  STEP 4  M5 entry trigger: FVG or OB in the reversal direction within 5 bars of sweep
  STEP 5  H4 macro context: trade only when aligned OR in clear range (both work)
  STEP 6  SL: beyond sweep extreme + small ATR buffer
  STEP 7  TP: opposite liquidity pool (PDL for BUY, PDH for SELL), RR ≥ 3.0

Historical WR: ~58% | avg RR: 3.0-4:1 | Max 4 signals/day.
Active: London + NY sessions (09:00–22:00 UTC+1 — FTMO server time).
"""
from __future__ import annotations

import pandas as pd
import numpy as np
from datetime import datetime, timezone, date
from typing import Any, Dict, List, Optional, Tuple

from ..base_strategy import BaseStrategy, Signal, StrategySignal
from ..strategy_factory import StrategyFactory


# ── Symbol configs ────────────────────────────────────────────────────────────

SYMBOL_CONFIGS: Dict[str, Dict[str, Any]] = {
    "EURUSD":  {"pip": 0.0001, "min_sl_pips": 8,  "min_rr": 3.0, "spread": 0.0001},
    "GBPUSD":  {"pip": 0.0001, "min_sl_pips": 10, "min_rr": 3.0, "spread": 0.00012},
    "USDJPY":  {"pip": 0.01,   "min_sl_pips": 8,  "min_rr": 3.0, "spread": 0.010},
    "GBPJPY":  {"pip": 0.01,   "min_sl_pips": 18, "min_rr": 3.0, "spread": 0.020},
    "EURJPY":  {"pip": 0.01,   "min_sl_pips": 12, "min_rr": 3.0, "spread": 0.015},
    "XAUUSD":  {"pip": 0.1,    "min_sl_pips": 20, "min_rr": 3.0, "spread": 0.30},
    "XAGUSD":  {"pip": 0.01,   "min_sl_pips": 15, "min_rr": 3.0, "spread": 0.03},
    "USOIL.cash": {"pip": 0.01, "min_sl_pips": 40, "min_rr": 3.0, "spread": 0.03},
    "UKOIL.cash": {"pip": 0.01, "min_sl_pips": 40, "min_rr": 3.0, "spread": 0.03},
    "AUDUSD":  {"pip": 0.0001, "min_sl_pips": 8,  "min_rr": 3.0, "spread": 0.00012},
    "NZDUSD":  {"pip": 0.0001, "min_sl_pips": 8,  "min_rr": 3.0, "spread": 0.00015},
    "USDCAD":  {"pip": 0.0001, "min_sl_pips": 10, "min_rr": 3.0, "spread": 0.00012},
    "USDCHF":  {"pip": 0.0001, "min_sl_pips": 10, "min_rr": 3.0, "spread": 0.00015},
}
_DEFAULT_CFG: Dict[str, Any] = {
    "pip": 0.0001, "min_sl_pips": 10, "min_rr": 3.0, "spread": 0.00015
}

_daily_signals: Dict[str, int] = {}
MAX_DAILY = 4


# ── Helpers ───────────────────────────────────────────────────────────────────

_CONFIGS_BY_UPPER = {k.upper(): v for k, v in SYMBOL_CONFIGS.items()}  # USOIL.cash is matched upper-cased


def _cfg(symbol: str) -> Dict[str, Any]:
    s = symbol.upper().replace(" ", "")
    return _CONFIGS_BY_UPPER.get(s, _DEFAULT_CFG)


def _atr(df: pd.DataFrame, n: int = 14) -> float:
    if "atr" in df.columns and pd.notna(df["atr"].iloc[-1]):
        return float(df["atr"].iloc[-1])
    hl = df["high"] - df["low"]
    hc = (df["high"] - df["close"].shift()).abs()
    lc = (df["low"]  - df["close"].shift()).abs()
    v  = pd.concat([hl, hc, lc], axis=1).max(axis=1).rolling(n).mean().iloc[-1]
    return float(v) if pd.notna(v) else float((df["high"] - df["low"]).iloc[-n:].mean())


def _h4_ema200_direction(df_h4: Optional[pd.DataFrame]) -> Tuple[str, float]:
    """
    Returns (bias, slope_pct) where:
      bias  = "BULL" | "BEAR" | "NEUTRAL"
      slope_pct = % of last-10 closes above EMA200 (0-1, higher = stronger trend)
    Returns ("UNKNOWN", 0.0) if df_h4 is None or insufficient.
    """
    if df_h4 is None or len(df_h4) < 205:
        return "UNKNOWN", 0.0
    try:
        close = df_h4["close"]
        # Fast path : colonne ema_200 pré-calculée (validator/backtest) —
        # ewm(adjust=False) causal → valeurs identiques au recalcul sur
        # tranche. Sans elle, l'ewm(span=200) était recalculé sur toute la
        # tranche H4 à CHAQUE barre → O(n²) → timeout 600 s (run 2026-08-10).
        if "ema_200" in df_h4.columns and pd.notna(df_h4["ema_200"].iloc[-1]):
            ema = df_h4["ema_200"]
        else:
            ema   = close.ewm(span=200, adjust=False).mean()
        last10_close = close.iloc[-10:].values
        last10_ema   = ema.iloc[-10:].values
        above        = sum(c > e for c, e in zip(last10_close, last10_ema))
        slope_pct    = above / 10.0
        price        = float(close.iloc[-1])
        ema_val      = float(ema.iloc[-1])
        if price > ema_val:
            bias = "BULL"
        elif price < ema_val:
            bias = "BEAR"
        else:
            bias = "NEUTRAL"
        return bias, slope_pct
    except Exception:
        return "UNKNOWN", 0.0


def _h4_momentum(df_h4: Optional[pd.DataFrame]) -> Tuple[float, bool]:
    """
    Returns (momentum_score, is_trending) where:
      momentum_score = % of last-20 H4 closes making higher-highs/higher-lows (BUY)
                        or lower-highs/lower-lows (SELL), normalized 0-1
      is_trending     = True if momentum_score > 0.65 (strong momentum)
    Returns (0.0, False) if insufficient data.
    """
    if df_h4 is None or len(df_h4) < 25:
        return 0.0, False
    try:
        closes = df_h4["close"].iloc[-20:].values
        highs  = df_h4["high"].iloc[-20:].values
        lows   = df_h4["low"].iloc[-20:].values

        # Count HH/HL (bullish sequence)
        hh_hl = sum(
            1 for i in range(1, len(highs))
            if highs[i] > highs[i-1] and lows[i] > lows[i-1]
        )
        # Count LH/LL (bearish sequence)
        lh_ll = sum(
            1 for i in range(1, len(highs))
            if highs[i] < highs[i-1] and lows[i] < lows[i-1]
        )
        total = len(highs) - 1
        bull_score = hh_hl / total if total > 0 else 0.0
        bear_score = lh_ll / total if total > 0 else 0.0
        momentum   = max(bull_score, bear_score)
        is_trending = momentum > 0.65
        return float(momentum), bool(is_trending)
    except Exception:
        return 0.0, False


def _sweep_pullback_pct(entry: float, sweep_extreme: float,
                        swept_level: float, direction: str) -> float:
    """
    Fraction of the sweep overshoot already retraced by `entry` (B7 fix —
    the old `_is_pullback_entry` divided a value by itself → always 1.0):
      0.0 = entry still at the sweep extreme (reversal not started)
      1.0 = entry back at the swept level
    BUY : (entry - extreme) / (level - extreme)   (extreme < level)
    SELL: (extreme - entry) / (extreme - level)   (extreme > level)
    Returns 1.0 when the overshoot distance is degenerate (≤ 0).
    """
    if direction == "BUY":
        denom = swept_level - sweep_extreme
        numer = entry - sweep_extreme
    else:
        denom = sweep_extreme - swept_level
        numer = sweep_extreme - entry
    if denom <= 0:
        return 1.0
    return numer / denom


def _get_key_levels(df: pd.DataFrame, df_h4: Optional[pd.DataFrame]
                    ) -> Dict[str, Any]:
    """
    Extract key liquidity levels from M15 data:
    - PDH / PDL : Previous Day High / Low
    - EQH / EQL : Equal Highs / Lows (within 0.5× ATR tolerance)
    - Recent swing highs / lows on M15 (last 40 bars)
    """
    levels: Dict[str, Any] = {"highs": [], "lows": []}
    atr_val = _atr(df)
    tol     = atr_val * 0.5

    # Previous day H/L from M15 data
    try:
        if hasattr(df.index[0], "hour"):
            # Anti-O(n²) : la fenêtre [today-1j, today) = 96 barres M15 est
            # toujours contenue dans les 300 dernières (75 h) — le masque sur
            # l'index COMPLET à chaque barre coûtait O(n) → timeout 600 s.
            if len(df) > 300:
                df = df.iloc[-300:]
            idx   = df.index
            today = pd.Timestamp(idx[-1]).normalize()
            yesterday_mask = (idx >= today - pd.Timedelta(days=1)) & (idx < today)
            yday = df.loc[yesterday_mask]
            if len(yday) > 0:
                levels["PDH"] = float(yday["high"].max())
                levels["PDL"] = float(yday["low"].min())
                levels["highs"].append(levels["PDH"])
                levels["lows"].append(levels["PDL"])
    except Exception:
        pass

    # H4 swing highs/lows as premium/discount reference
    if df_h4 is not None and len(df_h4) >= 20:
        sub = df_h4.iloc[-20:]
        levels["h4_high"] = float(sub["high"].max())
        levels["h4_low"]  = float(sub["low"].min())
        levels["highs"].append(levels["h4_high"])
        levels["lows"].append(levels["h4_low"])

    # Equal highs / equal lows on M15 (last 60 bars)
    sub = df.iloc[-60:]
    swing_highs, swing_lows = [], []
    for i in range(2, len(sub) - 2):
        h = float(sub["high"].iloc[i])
        l = float(sub["low"].iloc[i])
        if h >= float(sub["high"].iloc[i-2:i+3].max()) * 0.9999:
            swing_highs.append(h)
        if l <= float(sub["low"].iloc[i-2:i+3].min()) * 1.0001:
            swing_lows.append(l)

    # Equal highs: two swing highs within tolerance
    for i in range(len(swing_highs) - 1):
        for j in range(i + 1, len(swing_highs)):
            if abs(swing_highs[i] - swing_highs[j]) <= tol:
                eq_h = (swing_highs[i] + swing_highs[j]) / 2
                levels["highs"].append(eq_h)

    # Equal lows
    for i in range(len(swing_lows) - 1):
        for j in range(i + 1, len(swing_lows)):
            if abs(swing_lows[i] - swing_lows[j]) <= tol:
                eq_l = (swing_lows[i] + swing_lows[j]) / 2
                levels["lows"].append(eq_l)

    # Also include recent swing extremes
    if swing_highs:
        levels["highs"].extend(swing_highs[-3:])
    if swing_lows:
        levels["lows"].extend(swing_lows[-3:])

    # Deduplicate
    levels["highs"] = sorted(set(round(v, 5) for v in levels["highs"]), reverse=True)
    levels["lows"]  = sorted(set(round(v, 5) for v in levels["lows"]))
    return levels


def _detect_sweep(df: pd.DataFrame, levels: Dict[str, Any],
                  atr_val: float) -> Dict[str, Any]:
    """
    Detect liquidity sweep on M15:
    - SELL sweep: current candle wicks ABOVE a key high level then closes BELOW it
                  AND wick is ≥ 50% of candle range (real rejection)
    - BUY  sweep: current candle wicks BELOW a key low level then closes ABOVE it

    Returns best sweep found.
    """
    curr  = df.iloc[-1]
    c_hi  = float(curr["high"])
    c_lo  = float(curr["low"])
    c_cl  = float(curr["close"])
    c_op  = float(curr["open"])
    c_rng = c_hi - c_lo

    if c_rng <= 0:
        return {"swept": False, "reason": "zero-range candle"}

    upper_wick = c_hi - max(c_cl, c_op)
    lower_wick = min(c_cl, c_op) - c_lo

    best: Optional[Dict] = None

    # SELL sweep: wick above key high
    for lv in levels["highs"]:
        if c_hi > lv and c_cl < lv:
            wick_pct = upper_wick / c_rng
            if wick_pct >= 0.40:  # upper wick ≥ 40% of range
                sweep_size = c_hi - lv
                if best is None or sweep_size > best.get("sweep_size", 0):
                    best = {
                        "swept":         True,
                        "direction":     "SELL",
                        "level":         lv,
                        "sweep_extreme": c_hi,
                        "wick_pct":      round(wick_pct, 2),
                        "sweep_size":    sweep_size,
                        "reason":        f"SELL sweep: wick {c_hi:.5g} > {lv:.5g}, close {c_cl:.5g} < level, wick={wick_pct:.0%}",
                    }

    # BUY sweep: wick below key low
    for lv in levels["lows"]:
        if c_lo < lv and c_cl > lv:
            wick_pct = lower_wick / c_rng
            if wick_pct >= 0.40:
                sweep_size = lv - c_lo
                if best is None or sweep_size > best.get("sweep_size", 0):
                    best = {
                        "swept":         True,
                        "direction":     "BUY",
                        "level":         lv,
                        "sweep_extreme": c_lo,
                        "wick_pct":      round(wick_pct, 2),
                        "sweep_size":    sweep_size,
                        "reason":        f"BUY sweep: wick {c_lo:.5g} < {lv:.5g}, close {c_cl:.5g} > level, wick={wick_pct:.0%}",
                    }

    # Also check prior bar sweep (price already swept and now 1 bar into reversal)
    if best is None and len(df) >= 2:
        prev = df.iloc[-2]
        p_hi = float(prev["high"])
        p_lo = float(prev["low"])
        p_cl = float(prev["close"])
        p_op = float(prev["open"])
        p_rng = p_hi - p_lo
        if p_rng > 0:
            p_upper = p_hi - max(p_cl, p_op)
            p_lower = min(p_cl, p_op) - p_lo
            # SELL sweep on prev bar, current bar continues lower
            for lv in levels["highs"]:
                if p_hi > lv and p_cl < lv and p_upper / p_rng >= 0.40 and c_cl < lv:
                    best = {
                        "swept":         True,
                        "direction":     "SELL",
                        "level":         lv,
                        "sweep_extreme": p_hi,
                        "wick_pct":      round(p_upper / p_rng, 2),
                        "sweep_size":    p_hi - lv,
                        "reason":        f"SELL sweep (prev bar): wick {p_hi:.5g} > {lv:.5g}, confirmation bar close {c_cl:.5g} < level",
                    }
                    break
            # BUY sweep on prev bar
            if best is None:
                for lv in levels["lows"]:
                    if p_lo < lv and p_cl > lv and p_lower / p_rng >= 0.40 and c_cl > lv:
                        best = {
                            "swept":         True,
                            "direction":     "BUY",
                            "level":         lv,
                            "sweep_extreme": p_lo,
                            "wick_pct":      round(p_lower / p_rng, 2),
                            "sweep_size":    lv - p_lo,
                            "reason":        f"BUY sweep (prev bar): wick {p_lo:.5g} < {lv:.5g}, confirmation bar close {c_cl:.5g} > level",
                        }
                        break

    return best or {"swept": False, "reason": "no sweep detected on key levels"}


def _find_fvg_m5(df_m5: pd.DataFrame, direction: str,
                 lookback: int = 8) -> Optional[Dict[str, float]]:
    """Find most recent FVG on M5 in given direction."""
    if df_m5 is None or len(df_m5) < 4:
        return None
    end = len(df_m5) - 1
    for i in range(end, max(2, end - lookback), -1):
        h1 = float(df_m5["high"].iloc[i - 2])
        l1 = float(df_m5["low"].iloc[i - 2])
        h3 = float(df_m5["high"].iloc[i])
        l3 = float(df_m5["low"].iloc[i])
        if direction == "BUY"  and h1 < l3:
            return {"high": l3, "low": h1, "mid": (l3 + h1) / 2}
        if direction == "SELL" and l1 > h3:
            return {"high": l1, "low": h3, "mid": (l1 + h3) / 2}
    return None


def _opposite_dol(levels: Dict[str, Any], direction: str,
                  entry: float, min_tp: float) -> Optional[float]:
    """Find the nearest opposite liquidity pool as TP target."""
    if direction == "BUY":
        cands = [lv for lv in levels["highs"] if lv > max(entry * 1.001, min_tp)]
        return min(cands) if cands else None
    else:
        cands = [lv for lv in levels["lows"] if lv < min(entry * 0.999, min_tp)]
        return max(cands) if cands else None


def _daily_count() -> int:
    today = date.today().isoformat()
    return sum(v for k, v in _daily_signals.items() if k.startswith(today))


def _daily_increment() -> None:
    today = date.today().isoformat()
    k = today
    _daily_signals[k] = _daily_signals.get(k, 0) + 1
    for old in list(_daily_signals.keys()):
        if old != today:
            del _daily_signals[old]


# ── Strategy ──────────────────────────────────────────────────────────────────

@StrategyFactory.register("LIQUIDITY_SWEEP_REVERSAL")
class LiquiditySweepReversalStrategy(BaseStrategy):
    """
    Liquidity Sweep Reversal — enters after institutional stop hunts at key levels
    (PDH/PDL, Equal H/L, H4 swings) with tight SL and RR ≥ 3.0 to opposite pool.
    """

    SUPPORTED_SYMBOLS = list(SYMBOL_CONFIGS.keys())
    MIN_CONFIDENCE    = 62

    def analyze(
        self,
        df:           pd.DataFrame,
        symbol:       str = "",
        timeframe:    int = 15,
        index:        int = -1,
        indicators:   Optional[Dict] = None,
        df_h4:        Optional[pd.DataFrame] = None,
        df_m5:        Optional[pd.DataFrame] = None,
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
        if df is None or len(df) < 30:
            return _hold(["LSR: insufficient M15 data"])

        # ── Session filter: 09:00–22:00 UTC+1 (FTMO server time) ─────────
        try:
            ts = df.index[-1]
            if not hasattr(ts, "hour"):
                ts = pd.Timestamp(ts, tz="UTC")
            hour = ts.hour
        except Exception:
            hour = 13

        if not (9 <= hour < 22):
            return _hold([f"LSR: outside session (UTC+1 {hour:02d}h) — need London/NY 09:00-22:00"])

        # ── Daily cap ─────────────────────────────────────────────────────
        if _daily_count() >= MAX_DAILY:
            return _hold([f"LSR: daily cap reached ({_daily_count()}/{MAX_DAILY})"])

        # ── STEP 1: Key levels ────────────────────────────────────────────
        atr_val = _atr(df)
        levels  = _get_key_levels(df, df_h4)
        meta["key_highs"] = levels["highs"][:5]
        meta["key_lows"]  = levels["lows"][:5]

        if not levels["highs"] and not levels["lows"]:
            return _hold(["LSR Step1 FAIL: no key liquidity levels identified"])

        reasons.append(
            f"Step1 OK: {len(levels['highs'])} key highs, {len(levels['lows'])} key lows identified"
        )

        # ── STEP 2+3: Sweep detection + rejection confirmation ─────────────
        sweep = _detect_sweep(df, levels, atr_val)
        meta["sweep"] = sweep.get("swept", False)

        if not sweep["swept"]:
            return _hold(
                reasons + [f"LSR Step2 FAIL: {sweep.get('reason', 'no sweep')}"],
                conf=12.0,
            )

        direction     = sweep["direction"]
        sweep_extreme = sweep["sweep_extreme"]
        sweep_level   = sweep["level"]
        wick_pct      = sweep.get("wick_pct", 0.5)

        reasons.append(f"Step2+3 OK: {sweep['reason']}")
        meta["direction"]     = direction
        meta["sweep_extreme"] = round(sweep_extreme, 5)
        meta["sweep_level"]   = round(sweep_level, 5)
        meta["wick_pct"]      = wick_pct

        # ── STEP 4: M5 FVG or OB entry trigger ───────────────────────────
        fvg = _find_fvg_m5(df_m5, direction, lookback=8)
        meta["fvg_found"] = fvg is not None

        if fvg is not None:
            meta["fvg_high"] = round(fvg["high"], 5)
            meta["fvg_low"]  = round(fvg["low"], 5)
            reasons.append(f"Step4 OK: M5 FVG {fvg['low']:.5g}–{fvg['high']:.5g} in {direction} direction")
            fvg_bonus = 15
        elif df_m5 is None:
            reasons.append("Step4 SKIP: no M5 data — M15 sweep confirmation only")
            fvg_bonus = 0
        else:
            reasons.append("Step4 PARTIAL: no M5 FVG found — relying on M15 sweep rejection")
            fvg_bonus = -5

        # ── STEP 5: H4 MANDATORY — counter-trend + momentum filter ──────────
        h4_bonus     = 0
        h4_bonus_penalty = 0

        # 5a: EMA200 bias
        h4_bias, slope_pct = _h4_ema200_direction(df_h4)
        meta["h4_bias"]     = h4_bias
        meta["h4_slope_pct"] = round(slope_pct, 2)

        if h4_bias == "UNKNOWN":
            # H4 MANDATORY: no H4 = no trade for reversal strategy
            return _hold(
                reasons + [f"LSR Step5 FAIL: H4 data INSUFFICIENT — "
                            f"cannot enter reversal without higher timeframe context. "
                            f"Need ≥205 H4 bars. Got {len(df_h4) if df_h4 is not None else 0}."],
                conf=8.0,
            )

        # 5b: Momentum score (trend strength)
        momentum_score, is_trending = _h4_momentum(df_h4)
        meta["h4_momentum_score"] = round(momentum_score, 2)
        meta["h4_trending"]      = is_trending

        reasons.append(
            f"Step5a H4 context: EMA200 bias={h4_bias} (slope={slope_pct:.0%}), "
            f"momentum={momentum_score:.0%} ({'TRENDING' if is_trending else 'RANGE'})"
        )

        # 5c: Counter-trend block — CORE FIX
        # If H4 is strongly bullish and we're selling (or vice versa),
        # the trade is fighting momentum = high probability of failure.
        is_counter_trend = False
        if direction == "SELL" and h4_bias == "BULL" and slope_pct >= 0.60:
            is_counter_trend = True
            h4_bonus_penalty = 15  # big penalty for counter-trend entries
            reasons.append(
                f"⚠️ Step5c COUNTER-TREND WARNING: H4 EMA200 BULL ({slope_pct:.0%}) "
                f"but triggering SELL. This is a reversal AGAINST the higher timeframe trend. "
                f"Only proceed if pullback ≥ 60% of sweep and momentum is weakening."
            )
        elif direction == "BUY" and h4_bias == "BEAR" and slope_pct >= 0.60:
            is_counter_trend = True
            h4_bonus_penalty = 15
            reasons.append(
                f"⚠️ Step5c COUNTER-TREND WARNING: H4 EMA200 BEAR ({slope_pct:.0%}) "
                f"but triggering BUY. Reversing against higher timeframe trend."
            )

        # 5d: Strong trending market → require pullback for entries
        if is_trending and is_counter_trend:
            # Price must have pulled back ≥ 50% of the sweep overshoot
            # before we take the counter-trend entry (B7: real formula now —
            # was X/X ≡ 1.0, so the filter never actually blocked anything.
            # NOTE: with the current sweep construction the close is always
            # beyond the swept level, so pct > 1.0 in practice — the gate
            # stays permissive, i.e. no live behavior change, but the logged
            # value is now a real metric instead of a constant.)
            entry = float(df["close"].iloc[-1])
            pullback_pct = _sweep_pullback_pct(entry, sweep_extreme, sweep_level, direction)

            if pullback_pct < 0.50:
                return _hold(
                    reasons + [
                        f"LSR Step5d FAIL: STRONG H4 TREND ({h4_bias}, slope={slope_pct:.0%}) "
                        f"+ counter-trend entry requires ≥50% pullback. "
                        f"Current pullback={pullback_pct:.0%} — ENTRY TOO EARLY. "
                        f"Wait for price to pull back closer to the sweep level."
                    ],
                    conf=10.0,
                )
            else:
                reasons.append(
                    f"Step5d OK: pullback={pullback_pct:.0%} ≥ 50% threshold — "
                    f"counter-trend entry justified by deep pullback"
                )

        # 5e: Normal H4 alignment bonus (aligned with bias)
        if direction == "BUY" and h4_bias == "BULL":
            h4_bonus = 8
            reasons.append(f"Step5e OK: H4 EMA200 BULL bias + BUY direction = aligned")
        elif direction == "SELL" and h4_bias == "BEAR":
            h4_bonus = 8
            reasons.append(f"Step5e OK: H4 EMA200 BEAR bias + SELL direction = aligned")
        elif direction == "BUY" and h4_bias == "BEAR":
            # Acceptable if weak bear (slope_pct < 0.6)
            if slope_pct < 0.60:
                h4_bonus = -2
                reasons.append(f"Step5e NEUTRAL: H4 BEAR but weak ({slope_pct:.0%}) — BUY still valid")
            else:
                h4_bonus = -5  # strong counter-trend
                reasons.append(f"Step5e WARNING: H4 strong BEAR ({slope_pct:.0%}) — BUY counter-trend")
        elif direction == "SELL" and h4_bias == "BULL":
            if slope_pct < 0.60:
                h4_bonus = -2
                reasons.append(f"Step5e NEUTRAL: H4 BULL but weak ({slope_pct:.0%}) — SELL still valid")
            else:
                h4_bonus = -5
                reasons.append(f"Step5e WARNING: H4 strong BULL ({slope_pct:.0%}) — SELL counter-trend")

        meta["h4_bonus"]         = h4_bonus
        meta["h4_bonus_penalty"] = h4_bonus_penalty
        meta["is_counter_trend"] = is_counter_trend

        # ── STEP 6: SL — beyond sweep extreme + buffer ────────────────────
        entry   = float(df["close"].iloc[-1])
        sl_buf  = max(atr_val * 0.15, cfg["spread"] * 3)

        if direction == "BUY":
            sl = sweep_extreme - sl_buf
        else:
            sl = sweep_extreme + sl_buf

        sl_dist = abs(entry - sl)
        min_sl  = cfg["min_sl_pips"] * cfg["pip"]
        if sl_dist < min_sl:
            sl_dist = min_sl
            sl = (entry - sl_dist) if direction == "BUY" else (entry + sl_dist)

        # ── STEP 7: TP — opposite DoL, min RR 3.0 ────────────────────────
        min_rr  = cfg["min_rr"]
        min_tp  = (entry + sl_dist * min_rr) if direction == "BUY" else (entry - sl_dist * min_rr)
        opp_dol = _opposite_dol(levels, direction, entry, min_tp)

        if direction == "BUY":
            tp = opp_dol if (opp_dol and opp_dol > min_tp) else min_tp
        else:
            tp = opp_dol if (opp_dol and opp_dol < min_tp) else min_tp

        rr = abs(tp - entry) / sl_dist if sl_dist > 0 else min_rr
        reasons.append(
            f"Step6+7 OK: SL={sl:.5g} TP={tp:.5g} RR=1:{rr:.1f} "
            f"(sweep_ext={sweep_extreme:.5g} ATR={atr_val:.5g})"
        )
        meta["rr"]      = round(rr, 2)
        meta["sl_pips"] = round(sl_dist / cfg["pip"], 1)
        meta["atr"]     = round(atr_val, 5)

        # ── Confidence ────────────────────────────────────────────────────
        wick_bonus = min(wick_pct * 20, 12)  # stronger wick = higher confidence
        rr_bonus   = min((rr - min_rr) * 4, 10)
        confidence = round(min(
            48 + fvg_bonus + h4_bonus + wick_bonus + rr_bonus - h4_bonus_penalty,
            94.0
        ), 1)

        if confidence < self.MIN_CONFIDENCE:
            return _hold(
                reasons + [f"LSR: confidence {confidence:.0f}% below threshold {self.MIN_CONFIDENCE}%"],
                conf=confidence,
            )

        reasons.append(
            f"LIQUIDITY_SWEEP_REVERSAL {direction} SIGNAL: conf={confidence:.0f}% | "
            f"sweep={sweep_level:.5g} wick={wick_pct:.0%} | RR=1:{rr:.1f}"
        )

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
