"""
TRADING_SASHA v3 — Directional Pipeline SMC/ICT Strategy.

Rewritten: 2026-02-11
Architecture: 3-GATE DIRECTIONAL PIPELINE (no contradictory signals)

  GATE 1  H4  → ONE directional bias (BULLISH / BEARISH / NEUTRAL)
                + Premium/Discount zone of H4 range
                If NEUTRAL → HOLD immediately.

  GATE 2  M15 → Search for setups ONLY in H4 direction
                BUY only in DISCOUNT, SELL only in PREMIUM
                Need min_confluence confirmations in SAME direction
                Opposing signals are NEGATIVE filters, not extra points.

  GATE 3  M5  → Confirmation on CLOSED candle only
                ICT OTE (62-79% fib) + MSS + momentum candle
                Or engulfing / pin bar in the zone.

  SL  → Behind nearest SMC zone + buffer, with MINIMUM enforced
  TP  → First opposing liquidity zone at min 2.0 RR

Symbols: EURUSD  USDJPY  GBPJPY  XAUUSD  GBPUSD  XAGUSD  US30.cash  EURJPY  AUDUSD  NZDUSD  US100.cash  BTCUSD
"""
import pandas as pd
import numpy as np
from datetime import datetime, timezone
from typing import Dict, Any, Optional, List, Tuple
from ..base_strategy import BaseStrategy, StrategySignal, Signal
from ..strategy_factory import StrategyFactory


# ═══════════════════════════════════════════════════════════════════════════
# SYMBOL CONFIGURATIONS
# ═══════════════════════════════════════════════════════════════════════════

SYMBOL_CONFIGS: Dict[str, Dict[str, Any]] = {
    "EURUSD": {
        "pip_size": 0.0001, "pip_value_per_lot": 10.0, "spread_pips": 1.0,
        "min_confluence": 2, "min_rr": 2.0, "max_rr": 5.0,
        "sl_buffer_atr_pct": 0.15, "min_sl_pips": 15,
        "swing_lookback": 5, "ob_lookback": 25, "fvg_lookback": 20,
        "session_filter": "london_newyork",
        "h4_trend_bars": 20, "m15_structure_bars": 50, "m5_confirm_bars": 20,
    },
    "USDJPY": {
        "pip_size": 0.01, "pip_value_per_lot": 6.7, "spread_pips": 1.0,
        "min_confluence": 2, "min_rr": 2.0, "max_rr": 5.0,
        "sl_buffer_atr_pct": 0.15, "min_sl_pips": 15,
        "swing_lookback": 5, "ob_lookback": 30, "fvg_lookback": 20,
        "session_filter": "london_newyork",
        "h4_trend_bars": 20, "m15_structure_bars": 50, "m5_confirm_bars": 20,
    },
    "GBPJPY": {
        "pip_size": 0.01, "pip_value_per_lot": 6.7, "spread_pips": 2.0,
        "min_confluence": 2, "min_rr": 2.0, "max_rr": 6.0,
        "sl_buffer_atr_pct": 0.20, "min_sl_pips": 25,
        "swing_lookback": 5, "ob_lookback": 30, "fvg_lookback": 20,
        "session_filter": "london_newyork",
        "h4_trend_bars": 20, "m15_structure_bars": 50, "m5_confirm_bars": 20,
    },
    "XAUUSD": {
        "pip_size": 0.1, "pip_value_per_lot": 10.0, "spread_pips": 3.0,
        "min_confluence": 3, "min_rr": 2.0, "max_rr": 5.0,
        "sl_buffer_atr_pct": 0.20, "min_sl_pips": 50,
        "swing_lookback": 5, "ob_lookback": 30, "fvg_lookback": 25,
        "session_filter": "all",
        "h4_trend_bars": 20, "m15_structure_bars": 50, "m5_confirm_bars": 20,
    },
    "GBPUSD": {
        "pip_size": 0.0001, "pip_value_per_lot": 10.0, "spread_pips": 1.2,
        "min_confluence": 3, "min_rr": 2.0, "max_rr": 5.0,
        "sl_buffer_atr_pct": 0.15, "min_sl_pips": 15,
        "swing_lookback": 5, "ob_lookback": 25, "fvg_lookback": 20,
        "session_filter": "london_newyork",
        "h4_trend_bars": 20, "m15_structure_bars": 50, "m5_confirm_bars": 20,
    },
    "XAGUSD": {
        "pip_size": 0.01, "pip_value_per_lot": 50.0, "spread_pips": 3.0,
        "min_confluence": 2, "min_rr": 2.0, "max_rr": 5.0,
        "sl_buffer_atr_pct": 0.20, "min_sl_pips": 30,
        "swing_lookback": 5, "ob_lookback": 30, "fvg_lookback": 25,
        "session_filter": "london_newyork",
        "h4_trend_bars": 20, "m15_structure_bars": 50, "m5_confirm_bars": 20,
    },
    "US30.cash": {
        "pip_size": 1.0, "pip_value_per_lot": 1.0, "spread_pips": 2.0,
        "min_confluence": 2, "min_rr": 2.0, "max_rr": 4.0,
        "sl_buffer_atr_pct": 0.20, "min_sl_pips": 50,
        "swing_lookback": 5, "ob_lookback": 30, "fvg_lookback": 20,
        "session_filter": "newyork",
        "h4_trend_bars": 20, "m15_structure_bars": 50, "m5_confirm_bars": 20,
    },
    "EURJPY": {
        "pip_size": 0.01, "pip_value_per_lot": 6.7, "spread_pips": 1.5,
        "min_confluence": 2, "min_rr": 2.0, "max_rr": 5.0,
        "sl_buffer_atr_pct": 0.15, "min_sl_pips": 20,
        "swing_lookback": 5, "ob_lookback": 30, "fvg_lookback": 20,
        "session_filter": "london_newyork",
        "h4_trend_bars": 20, "m15_structure_bars": 50, "m5_confirm_bars": 20,
    },
    "AUDUSD": {
        "pip_size": 0.0001, "pip_value_per_lot": 10.0, "spread_pips": 1.2,
        "min_confluence": 2, "min_rr": 2.0, "max_rr": 5.0,
        "sl_buffer_atr_pct": 0.15, "min_sl_pips": 15,
        "swing_lookback": 5, "ob_lookback": 25, "fvg_lookback": 20,
        "session_filter": "london_newyork",
        "h4_trend_bars": 20, "m15_structure_bars": 50, "m5_confirm_bars": 20,
    },
    "NZDUSD": {
        "pip_size": 0.0001, "pip_value_per_lot": 10.0, "spread_pips": 1.5,
        "min_confluence": 2, "min_rr": 2.0, "max_rr": 5.0,
        "sl_buffer_atr_pct": 0.15, "min_sl_pips": 15,
        "swing_lookback": 5, "ob_lookback": 25, "fvg_lookback": 20,
        "session_filter": "london_newyork",
        "h4_trend_bars": 20, "m15_structure_bars": 50, "m5_confirm_bars": 20,
    },
    "US100.cash": {
        "pip_size": 1.0, "pip_value_per_lot": 1.0, "spread_pips": 2.0,
        "min_confluence": 2, "min_rr": 2.0, "max_rr": 4.0,
        "sl_buffer_atr_pct": 0.20, "min_sl_pips": 50,
        "swing_lookback": 5, "ob_lookback": 30, "fvg_lookback": 20,
        "session_filter": "newyork",
        "h4_trend_bars": 20, "m15_structure_bars": 50, "m5_confirm_bars": 20,
    },
    "BTCUSD": {
        "pip_size": 1.0, "pip_value_per_lot": 1.0, "spread_pips": 30.0,
        "min_confluence": 2, "min_rr": 2.0, "max_rr": 4.0,
        "sl_buffer_atr_pct": 0.20, "min_sl_pips": 200,
        "swing_lookback": 5, "ob_lookback": 30, "fvg_lookback": 20,
        "session_filter": "all",
        "h4_trend_bars": 20, "m15_structure_bars": 50, "m5_confirm_bars": 20,
    },
}

DEFAULT_CONFIG: Dict[str, Any] = {
    "pip_size": 0.0001, "pip_value_per_lot": 10.0, "spread_pips": 1.5,
    "min_confluence": 2, "min_rr": 2.0, "max_rr": 5.0,
    "sl_buffer_atr_pct": 0.15, "min_sl_pips": 15,
    "swing_lookback": 5, "ob_lookback": 30, "fvg_lookback": 20,
    "session_filter": "london_newyork",
    "h4_trend_bars": 20, "m15_structure_bars": 50, "m5_confirm_bars": 20,
}


# ═══════════════════════════════════════════════════════════════════════════
# HELPERS — Low-level SMC detection (pure functions on lists)
# ═══════════════════════════════════════════════════════════════════════════

def _calc_atr(highs, lows, closes, period: int = 14) -> float:
    n = len(closes)
    if n < period + 1:
        return abs(highs[-1] - lows[-1]) if n > 0 else 0
    trs = []
    for i in range(1, n):
        tr = max(highs[i] - lows[i],
                 abs(highs[i] - closes[i - 1]),
                 abs(lows[i] - closes[i - 1]))
        trs.append(tr)
    return float(np.mean(trs[-period:])) if len(trs) >= period else (np.mean(trs) if trs else 0)


def _detect_swing_points(highs: list, lows: list, lb: int = 5):
    n = len(highs)
    swing_highs, swing_lows = [], []
    for i in range(lb, n - lb):
        if all(highs[i] >= highs[i - j] for j in range(1, lb + 1)) and \
           all(highs[i] >= highs[i + j] for j in range(1, lb + 1)):
            swing_highs.append({"price": highs[i], "index": i})
        if all(lows[i] <= lows[i - j] for j in range(1, lb + 1)) and \
           all(lows[i] <= lows[i + j] for j in range(1, lb + 1)):
            swing_lows.append({"price": lows[i], "index": i})
    return swing_highs, swing_lows


def _detect_order_blocks(opens, highs, lows, closes, atr_val: float,
                         lookback: int = 30):
    n = len(closes)
    ob_bull, ob_bear = [], []
    start = max(3, n - lookback)
    for i in range(start, n - 1):
        body = abs(closes[i] - opens[i])
        if body < atr_val * 0.3:
            continue
        if closes[i] < opens[i]:
            for j in range(i + 1, min(i + 6, n)):
                if closes[j] > opens[i]:
                    ob_bull.append({"upper": float(opens[i]), "lower": float(lows[i]), "index": i})
                    break
        if closes[i] > opens[i]:
            for j in range(i + 1, min(i + 6, n)):
                if closes[j] < opens[i]:
                    ob_bear.append({"upper": float(highs[i]), "lower": float(opens[i]), "index": i})
                    break
    return ob_bull, ob_bear


def _detect_fvg(highs, lows, lookback: int = 20):
    n = len(highs)
    fvg_bull, fvg_bear = [], []
    start = max(2, n - lookback)
    for i in range(start, n):
        if highs[i - 2] < lows[i]:
            gap_lo, gap_hi = float(highs[i - 2]), float(lows[i])
            unfilled = all(lows[j] > gap_lo for j in range(i + 1, n))
            if unfilled and (gap_hi - gap_lo) > 0:
                fvg_bull.append({"upper": gap_hi, "lower": gap_lo, "index": i})
        if lows[i - 2] > highs[i]:
            gap_hi, gap_lo = float(lows[i - 2]), float(highs[i])
            unfilled = all(highs[j] < gap_hi for j in range(i + 1, n))
            if unfilled and (gap_hi - gap_lo) > 0:
                fvg_bear.append({"upper": gap_hi, "lower": gap_lo, "index": i})
    return fvg_bull, fvg_bear


def _detect_sweeps(highs, lows, closes, lookback: int = 10) -> list:
    n = len(closes)
    sweeps = []
    for i in range(lookback, n):
        window_high = max(highs[i - lookback:i])
        window_low = min(lows[i - lookback:i])
        if lows[i] < window_low and closes[i] > window_low:
            sweeps.append({"direction": "bullish", "price": float(window_low), "index": i})
        if highs[i] > window_high and closes[i] < window_high:
            sweeps.append({"direction": "bearish", "price": float(window_high), "index": i})
    return sweeps


def _session_ok(hour: int, session_filter: str) -> bool:
    """hour is on the server clock (New York + 7 h)."""
    if session_filter == "all":
        return True
    if session_filter == "london":
        return 10 <= hour < 19
    if session_filter == "newyork":
        return 15 <= hour < 23
    if session_filter == "london_newyork":
        return 10 <= hour < 23
    return True


def _safe_filter_by_time(df, current_time):
    """Filter DataFrame to rows <= current_time, handling tz mismatch."""
    if df is None or len(df) == 0:
        return df
    if not hasattr(df, 'index'):
        return df
    # Anti-O(n²) : les 2 appelants (_gate1_h4_bias, _check_mtf_confirmation)
    # ne lisent que les ~21 dernières barres du résultat. Le masque booléen
    # sur l'index COMPLET à chaque barre de simulation coûtait O(n) → O(n²)
    # (M5 = 450k barres → timeout 600 s, run 2026-08-10). 1000 barres
    # couvrent très largement les lectures en queue.
    if len(df) > 1000:
        df = df.iloc[-1000:]
    idx0 = df.index[0]
    if isinstance(idx0, (int, float, np.integer)):
        ts = int(current_time.timestamp()) if hasattr(current_time, 'timestamp') else current_time
        return df[df.index <= ts]
    ct = pd.Timestamp(current_time)
    if ct.tzinfo is not None and (not hasattr(df.index, 'tz') or df.index.tz is None):
        ct = ct.tz_localize(None)
    return df[df.index <= ct]


# ═══════════════════════════════════════════════════════════════════════════
# GATE 1 — H4 Directional Bias
#
# Returns ONE direction: "BULLISH", "BEARISH", or "NEUTRAL"
# plus the Premium/Discount zone percentage (0-100).
# NO dual scoring. If structure is unclear → NEUTRAL → HOLD.
# ═══════════════════════════════════════════════════════════════════════════

def _gate1_h4_bias(df_h4, current_time, current_price: float,
                   cfg: dict) -> Dict[str, Any]:
    result = {
        "direction": "NEUTRAL",
        "premium_discount_pct": 50.0,
        "reasons": [],
    }

    if df_h4 is None or len(df_h4) < 10:
        result["reasons"].append("H4 data insufficient")
        return result

    h4_data = _safe_filter_by_time(df_h4, current_time)
    n_bars = cfg.get("h4_trend_bars", 20)
    if h4_data is None or len(h4_data) < min(n_bars, 10):
        result["reasons"].append("H4 filtered data too short")
        return result

    h4 = h4_data.iloc[-n_bars:] if len(h4_data) >= n_bars else h4_data
    highs = h4["high"].values.tolist()
    lows = h4["low"].values.tolist()
    closes = h4["close"].values.tolist()

    # --- Detect HH/HL (bullish) or LH/LL (bearish) via swing points ---
    sh, sl_pts = _detect_swing_points(highs, lows, lb=2)

    bullish_structure = False
    bearish_structure = False

    if len(sh) >= 2 and len(sl_pts) >= 2:
        # Check last 2 swing highs and lows
        hh = sh[-1]["price"] > sh[-2]["price"]  # Higher High
        hl = sl_pts[-1]["price"] > sl_pts[-2]["price"]  # Higher Low
        lh = sh[-1]["price"] < sh[-2]["price"]  # Lower High
        ll = sl_pts[-1]["price"] < sl_pts[-2]["price"]  # Lower Low

        if hh and hl:
            bullish_structure = True
        elif lh and ll:
            bearish_structure = True

    # Fallback: simple MA cross if no clear structure
    if not bullish_structure and not bearish_structure and len(closes) >= 20:
        ma_fast = np.mean(closes[-8:])
        ma_slow = np.mean(closes[-20:])
        recent_momentum = (closes[-1] - closes[-4]) if len(closes) >= 4 else 0
        if ma_fast > ma_slow and recent_momentum > 0:
            bullish_structure = True
        elif ma_fast < ma_slow and recent_momentum < 0:
            bearish_structure = True

    # --- Premium / Discount zone ---
    range_high = max(highs)
    range_low = min(lows)
    h4_range = range_high - range_low
    if h4_range > 0:
        pct = (current_price - range_low) / h4_range * 100
        result["premium_discount_pct"] = round(pct, 1)

    # --- Determine direction ---
    if bullish_structure:
        result["direction"] = "BULLISH"
        result["reasons"].append(f"H4 bullish structure (HH+HL)")
    elif bearish_structure:
        result["direction"] = "BEARISH"
        result["reasons"].append(f"H4 bearish structure (LH+LL)")
    else:
        result["direction"] = "NEUTRAL"
        result["reasons"].append("H4 no clear structure")

    # --- Critical rule: direction must ALIGN with Premium/Discount ---
    pd_pct = result["premium_discount_pct"]
    if result["direction"] == "BULLISH" and pd_pct > 75:
        # Bullish but price is deep in premium → don't buy here, wait for pullback
        result["direction"] = "NEUTRAL"
        result["reasons"].append(f"H4 bullish but price in DEEP PREMIUM ({pd_pct:.0f}%) - wait for discount")
    elif result["direction"] == "BEARISH" and pd_pct < 25:
        # Bearish but price is deep in discount → don't sell here, wait for rally
        result["direction"] = "NEUTRAL"
        result["reasons"].append(f"H4 bearish but price in DEEP DISCOUNT ({pd_pct:.0f}%) - wait for premium")

    return result


# ═══════════════════════════════════════════════════════════════════════════
# GATE 2 — M15 Structure (directional)
#
# Searches for setups ONLY in the direction given by H4.
# BUY: price must be in discount (< 50% of M15 range), find bullish OB/FVG/sweep
# SELL: price must be in premium (> 50% of M15 range), find bearish OB/FVG/sweep
# Opposing signals are NEGATIVE (reduce confluence or block).
# ═══════════════════════════════════════════════════════════════════════════

def _gate2_m15_structure(direction: str, df_m15, idx: int,
                         current_price: float, atr_val: float,
                         cfg: dict) -> Dict[str, Any]:
    result = {
        "passed": False,
        "confluence": 0,
        "reasons": [],
        "sl_zones": [],      # zones for SL calculation
        "tp_zones": [],      # zones for TP calculation
        "opposing_count": 0,  # bearish signals when looking for BUY (and vice versa)
    }

    n_bars = cfg.get("m15_structure_bars", 50)
    start = max(0, idx - n_bars)
    window = df_m15.iloc[start:idx + 1]
    if len(window) < 20:
        result["reasons"].append("M15 insufficient data")
        return result

    opens = window["open"].values.tolist()
    highs = window["high"].values.tolist()
    lows = window["low"].values.tolist()
    closes = window["close"].values.tolist()
    lb = cfg.get("swing_lookback", 5)

    # --- Detect all SMC structures ---
    swing_highs, swing_lows = _detect_swing_points(highs, lows, lb=lb)
    ob_bull, ob_bear = _detect_order_blocks(opens, highs, lows, closes, atr_val,
                                             lookback=cfg.get("ob_lookback", 30))
    fvg_bull, fvg_bear = _detect_fvg(highs, lows, lookback=cfg.get("fvg_lookback", 20))
    sweeps = _detect_sweeps(highs, lows, closes, lookback=10)

    # --- Premium / Discount of M15 range ---
    r_hi = max(highs[-30:]) if len(highs) >= 30 else max(highs)
    r_lo = min(lows[-30:]) if len(lows) >= 30 else min(lows)
    m15_range = r_hi - r_lo
    if m15_range <= 0:
        result["reasons"].append("M15 no range")
        return result

    price_pct = (current_price - r_lo) / m15_range * 100

    # --- BOS detection (simple: close above last swing high or below last swing low) ---
    has_bullish_bos = False
    has_bearish_bos = False
    if swing_highs and closes[-1] > swing_highs[-1]["price"]:
        has_bullish_bos = True
    if swing_lows and closes[-1] < swing_lows[-1]["price"]:
        has_bearish_bos = True

    # ====== DIRECTIONAL SEARCH ======
    confluence = 0
    opposing = 0

    if direction == "BUY":
        # --- RULE: price must be in discount (< 50%) to buy ---
        if price_pct > 55:
            result["reasons"].append(f"M15 price in premium ({price_pct:.0f}%) - cannot BUY here")
            return result

        # Check bullish Order Block (price inside or just above)
        for ob in ob_bull[-3:]:
            if ob["lower"] <= current_price <= ob["upper"] * 1.002:
                confluence += 1
                result["reasons"].append(f"M15 price in bullish OB [{ob['lower']:.5f}-{ob['upper']:.5f}]")
                result["sl_zones"].append(ob["lower"])
                break

        # Check bullish FVG
        for fvg in fvg_bull[-3:]:
            if fvg["lower"] <= current_price <= fvg["upper"] * 1.002:
                confluence += 1
                result["reasons"].append(f"M15 price in bullish FVG [{fvg['lower']:.5f}-{fvg['upper']:.5f}]")
                result["sl_zones"].append(fvg["lower"])
                break

        # Check bullish liquidity sweep (recent)
        for s in sweeps[-5:]:
            if s["direction"] == "bullish":
                confluence += 1
                result["reasons"].append("M15 bullish liquidity sweep")
                result["sl_zones"].append(s["price"])
                break

        # BOS bullish
        if has_bullish_bos:
            confluence += 1
            result["reasons"].append("M15 bullish BOS")

        # Swing lows for SL
        for sl_pt in swing_lows[-3:]:
            result["sl_zones"].append(sl_pt["price"])

        # TP targets: swing highs, bearish OB, bearish FVG
        for sh in swing_highs[-3:]:
            result["tp_zones"].append(sh["price"])
        for ob in ob_bear[-3:]:
            result["tp_zones"].append(ob["lower"])
        for fvg in fvg_bear[-3:]:
            result["tp_zones"].append(fvg["lower"])

        # --- OPPOSING signals (bearish while looking for BUY) ---
        if has_bearish_bos:
            opposing += 1
            result["reasons"].append("WARNING: M15 bearish BOS detected (opposing)")
        for s in sweeps[-5:]:
            if s["direction"] == "bearish":
                opposing += 1
                result["reasons"].append("WARNING: M15 bearish sweep (opposing)")
                break

    elif direction == "SELL":
        # --- RULE: price must be in premium (> 50%) to sell ---
        if price_pct < 45:
            result["reasons"].append(f"M15 price in discount ({price_pct:.0f}%) - cannot SELL here")
            return result

        # Check bearish Order Block
        for ob in ob_bear[-3:]:
            if ob["lower"] * 0.998 <= current_price <= ob["upper"]:
                confluence += 1
                result["reasons"].append(f"M15 price in bearish OB [{ob['lower']:.5f}-{ob['upper']:.5f}]")
                result["sl_zones"].append(ob["upper"])
                break

        # Check bearish FVG
        for fvg in fvg_bear[-3:]:
            if fvg["lower"] * 0.998 <= current_price <= fvg["upper"]:
                confluence += 1
                result["reasons"].append(f"M15 price in bearish FVG [{fvg['lower']:.5f}-{fvg['upper']:.5f}]")
                result["sl_zones"].append(fvg["upper"])
                break

        # Bearish liquidity sweep
        for s in sweeps[-5:]:
            if s["direction"] == "bearish":
                confluence += 1
                result["reasons"].append("M15 bearish liquidity sweep")
                result["sl_zones"].append(s["price"])
                break

        # BOS bearish
        if has_bearish_bos:
            confluence += 1
            result["reasons"].append("M15 bearish BOS")

        # Swing highs for SL
        for sh in swing_highs[-3:]:
            result["sl_zones"].append(sh["price"])

        # TP targets: swing lows, bullish OB, bullish FVG
        for sl_pt in swing_lows[-3:]:
            result["tp_zones"].append(sl_pt["price"])
        for ob in ob_bull[-3:]:
            result["tp_zones"].append(ob["upper"])
        for fvg in fvg_bull[-3:]:
            result["tp_zones"].append(fvg["upper"])

        # --- OPPOSING signals ---
        if has_bullish_bos:
            opposing += 1
            result["reasons"].append("WARNING: M15 bullish BOS detected (opposing)")
        for s in sweeps[-5:]:
            if s["direction"] == "bullish":
                opposing += 1
                result["reasons"].append("WARNING: M15 bullish sweep (opposing)")
                break

    # --- Track last BOS direction for H4 alignment check ---
    last_bos_direction = None
    if has_bullish_bos and not has_bearish_bos:
        last_bos_direction = "BULLISH"
    elif has_bearish_bos and not has_bullish_bos:
        last_bos_direction = "BEARISH"
    elif has_bullish_bos and has_bearish_bos:
        last_bos_direction = "MIXED"

    # --- Decision ---
    min_conf = cfg.get("min_confluence", 2)

    # NEW: Block if opposing ratio > 30% (even if opposing < confluence)
    if opposing > 0 and confluence > 0:
        opposing_ratio = opposing / confluence
        if opposing_ratio > 0.30:
            result["reasons"].append(
                f"M15 opposing ratio too high: {opposing}/{confluence} = {opposing_ratio:.0%} (max 30%)"
            )
            result["confluence"] = confluence
            result["opposing_count"] = opposing
            result["last_bos_direction"] = last_bos_direction
            return result

    # Original check: opposing >= confluence is too messy
    if opposing >= confluence and confluence > 0:
        result["reasons"].append(f"M15 opposing signals ({opposing}) >= confluence ({confluence}) - too messy")
        result["last_bos_direction"] = last_bos_direction
        return result

    result["confluence"] = confluence
    result["opposing_count"] = opposing
    result["last_bos_direction"] = last_bos_direction
    result["passed"] = confluence >= min_conf

    if not result["passed"]:
        result["reasons"].append(f"M15 confluence {confluence} < min {min_conf}")

    return result


# ═══════════════════════════════════════════════════════════════════════════
# GATE 3 — M5 Confirmation (CLOSED candle only)
#
# Checks ICT OTE, MSS, momentum, engulfing, or pin bar.
# Enhanced: Strong MSS (multi-candle) + rejection wick filter.
# ═══════════════════════════════════════════════════════════════════════════

def _check_mss_strong(lows: list, highs: list, direction: str,
                      lookback: int = 5, min_confirmations: int = 3) -> bool:
    """
    Check for a STRONG MSS (Market Structure Shift) over multiple candles.

    For BUY:  count how many consecutive lows are higher than the previous (higher lows)
    For SELL: count how many consecutive highs are lower than the previous (lower highs)

    Requires at least `min_confirmations` confirmations out of `lookback` candles.
    """
    n = len(lows)
    if n < lookback:
        return False

    recent_lows = lows[-lookback:]
    recent_highs = highs[-lookback:]

    if direction == "BUY":
        count = sum(1 for i in range(1, len(recent_lows)) if recent_lows[i] > recent_lows[i - 1])
        return count >= min_confirmations
    elif direction == "SELL":
        count = sum(1 for i in range(1, len(recent_highs)) if recent_highs[i] < recent_highs[i - 1])
        return count >= min_confirmations
    return False


def _has_rejection_wick(candle_high: float, candle_low: float,
                        candle_open: float, candle_close: float,
                        direction: str, threshold: float = 0.5) -> bool:
    """
    Detect a rejection wick that invalidates the pattern.

    For BUY:  upper wick > threshold * body  -> sellers rejecting
    For SELL: lower wick > threshold * body  -> buyers rejecting
    """
    body = abs(candle_close - candle_open)
    if body < 1e-8:
        return False  # doji — skip

    if direction == "BUY":
        upper_wick = candle_high - max(candle_open, candle_close)
        return upper_wick > body * threshold
    elif direction == "SELL":
        lower_wick = min(candle_open, candle_close) - candle_low
        return lower_wick > body * threshold
    return False


def _gate3_m5_confirm(direction: str, df_m5, current_time,
                      cfg: dict) -> Tuple[bool, List[str]]:
    reasons = []
    if df_m5 is None or len(df_m5) < 20:
        return False, ["M5 data insufficient"]

    m5_data = df_m5
    if m5_data is None or len(m5_data) < 22:
        return False, ["M5 not enough bars after time filter"]

    n_bars = cfg.get("m5_confirm_bars", 20)
    # Every engine passes closed bars only: the last row is the last closed candle
    m5_closed = m5_data.iloc[-n_bars:]
    if len(m5_closed) < 10:
        return False, ["M5 closed candles insufficient"]

    last = m5_closed.iloc[-1]
    prev = m5_closed.iloc[-2]

    highs = m5_closed["high"].values.tolist()
    lows = m5_closed["low"].values.tolist()
    opens = m5_closed["open"].values.tolist()
    closes = m5_closed["close"].values.tolist()

    # Body stats
    bodies = [abs(closes[i] - opens[i]) for i in range(len(closes))]
    avg_body = np.mean(bodies) if bodies else 0
    last_body = abs(float(last["close"]) - float(last["open"]))

    # Doji filter
    if last_body < avg_body * 0.2:
        return False, ["M5 doji candle - no momentum"]

    # Swing range for OTE
    swing_high = max(highs)
    swing_low = min(lows)
    swing_range = swing_high - swing_low
    if swing_range <= 0:
        return False, ["M5 no range"]

    price = float(last["close"])
    candle_range = float(last["high"]) - float(last["low"])
    strong_body = last_body > candle_range * 0.35 if candle_range > 0 else False

    # Last candle values for rejection wick check
    l_high = float(last["high"])
    l_low = float(last["low"])
    l_open = float(last["open"])
    l_close = float(last["close"])

    if direction == "BUY":
        # OTE zone: 62-79% retracement from high
        ote_upper = swing_high - swing_range * 0.62
        ote_lower = swing_high - swing_range * 0.79
        in_ote = ote_lower <= price <= ote_upper
        near_ote = price > ote_upper and float(prev["low"]) <= ote_upper

        # STRONG MSS: 3+ higher lows over last 5 candles (replaces simple 1-candle MSS)
        mss = _check_mss_strong(lows, highs, "BUY", lookback=5, min_confirmations=3)
        is_bull = l_close > l_open
        close_above_mid = price > (l_high + l_low) / 2

        # Engulfing: last candle body fully engulfs previous
        engulfing = (is_bull and
                     l_close > float(prev["high"]) and
                     l_open < float(prev["low"]))

        # Pin bar: long lower wick, small body at top
        lower_wick = l_open - l_low if is_bull else l_close - l_low
        pin_bar = lower_wick > candle_range * 0.6 if candle_range > 0 else False

        # Rejection wick filter (sellers rejecting above)
        has_rejection = _has_rejection_wick(l_high, l_low, l_open, l_close, "BUY", 0.5)

        if (in_ote or near_ote) and mss and is_bull and strong_body:
            if has_rejection:
                reasons.append("M5 bullish OTE+MSS but rejection wick detected")
            else:
                return True, ["M5 bullish OTE + MSS confirmed"]
        if is_bull and mss and close_above_mid and strong_body:
            if has_rejection:
                reasons.append("M5 bullish momentum+MSS but rejection wick detected")
            else:
                return True, ["M5 bullish momentum + MSS"]
        if engulfing and mss:
            if has_rejection:
                reasons.append("M5 bullish engulfing+MSS but rejection wick detected")
            else:
                return True, ["M5 bullish engulfing + MSS"]
        if pin_bar and is_bull and mss:
            # Pin bar patterns are inherently wick-based, skip rejection check
            return True, ["M5 bullish pin bar + MSS"]

    elif direction == "SELL":
        ote_lower = swing_low + swing_range * 0.62
        ote_upper = swing_low + swing_range * 0.79
        in_ote = ote_lower <= price <= ote_upper
        near_ote = price < ote_lower and float(prev["high"]) >= ote_lower

        # STRONG MSS: 3+ lower highs over last 5 candles
        mss = _check_mss_strong(lows, highs, "SELL", lookback=5, min_confirmations=3)
        is_bear = l_close < l_open
        close_below_mid = price < (l_high + l_low) / 2

        engulfing = (is_bear and
                     l_close < float(prev["low"]) and
                     l_open > float(prev["high"]))

        upper_wick = l_high - l_open if is_bear else l_high - l_close
        pin_bar = upper_wick > candle_range * 0.6 if candle_range > 0 else False

        # Rejection wick filter (buyers rejecting below)
        has_rejection = _has_rejection_wick(l_high, l_low, l_open, l_close, "SELL", 0.5)

        if (in_ote or near_ote) and mss and is_bear and strong_body:
            if has_rejection:
                reasons.append("M5 bearish OTE+MSS but rejection wick detected")
            else:
                return True, ["M5 bearish OTE + MSS confirmed"]
        if is_bear and mss and close_below_mid and strong_body:
            if has_rejection:
                reasons.append("M5 bearish momentum+MSS but rejection wick detected")
            else:
                return True, ["M5 bearish momentum + MSS"]
        if engulfing and mss:
            if has_rejection:
                reasons.append("M5 bearish engulfing+MSS but rejection wick detected")
            else:
                return True, ["M5 bearish engulfing + MSS"]
        if pin_bar and is_bear and mss:
            # Pin bar patterns are inherently wick-based, skip rejection check
            return True, ["M5 bearish pin bar + MSS"]

    if not reasons:
        reasons.append("M5 no valid confirmation pattern")
    return False, reasons


# ═══════════════════════════════════════════════════════════════════════════
# SL / TP — Zone-based with minimum enforcement
# ═══════════════════════════════════════════════════════════════════════════

def _calc_sl(direction: str, current_price: float, sl_zones: list,
             atr_val: float, buffer_pct: float, min_sl_pips: float,
             pip_size: float) -> Optional[float]:
    """Find SL behind the best zone, enforcing minimum distance."""
    buffer = atr_val * buffer_pct
    min_sl_dist = min_sl_pips * pip_size

    if direction == "BUY":
        candidates = [z for z in sl_zones if z < current_price]
        if candidates:
            best = max(candidates)  # nearest support below
            sl = best - buffer
        else:
            sl = current_price - atr_val * 1.5
        # Enforce minimum
        if abs(current_price - sl) < min_sl_dist:
            sl = current_price - min_sl_dist
        if sl >= current_price:
            sl = current_price - min_sl_dist
        return sl

    else:  # SELL
        candidates = [z for z in sl_zones if z > current_price]
        if candidates:
            best = min(candidates)  # nearest resistance above
            sl = best + buffer
        else:
            sl = current_price + atr_val * 1.5
        if abs(sl - current_price) < min_sl_dist:
            sl = current_price + min_sl_dist
        if sl <= current_price:
            sl = current_price + min_sl_dist
        return sl


def _calc_tp(direction: str, entry: float, sl: float,
             tp_zones: list, min_rr: float, max_rr: float) -> float:
    """Find TP at first opposing zone respecting min RR."""
    sl_dist = abs(entry - sl)
    min_tp_dist = sl_dist * min_rr
    max_tp_dist = sl_dist * max_rr

    if direction == "BUY":
        min_tp = entry + min_tp_dist
        max_tp = entry + max_tp_dist
        candidates = [z for z in tp_zones if min_tp <= z <= max_tp]
        return min(candidates) if candidates else entry + min_tp_dist
    else:
        min_tp = entry - min_tp_dist
        max_tp = entry - max_tp_dist
        candidates = [z for z in tp_zones if max_tp <= z <= min_tp]
        return max(candidates) if candidates else entry - min_tp_dist


# ═══════════════════════════════════════════════════════════════════════════
# MAIN STRATEGY CLASS
# ═══════════════════════════════════════════════════════════════════════════

@StrategyFactory.register("TRADING_SASHA")
class TradingSashaStrategy(BaseStrategy):
    """
    TRADING_SASHA v3 — 3-Gate Directional Pipeline SMC/ICT.

    GATE 1 (H4)  : ONE direction + Premium/Discount filter
    GATE 2 (M15) : Directional confluences only, no contradictions
    GATE 3 (M5)  : OTE + MSS + momentum/engulfing/pin bar on CLOSED candle

    SL: zone-based with minimum enforced per symbol.
    TP: first opposing zone at min 2.0 RR.
    Risk: 1% normal, 0.5% drawdown (handled by risk_manager).
    """

    MAX_SIGNALS_PER_DAY = 3  # no cap of its own

    def __init__(self, symbol: str, timeframe: int, parameters: Dict[str, Any] = None):
        super().__init__(symbol, timeframe, parameters)
        by_upper = {k.upper(): v for k, v in SYMBOL_CONFIGS.items()}
        self.config = by_upper.get(str(symbol).upper(), DEFAULT_CONFIG).copy()
        if parameters:
            self.config.update(parameters)
        self.min_confidence = 40

    def analyze(
        self,
        df: pd.DataFrame,
        index: int,
        indicators: Dict[str, Any],
        **kwargs
    ) -> StrategySignal:
        cfg = self.config
        # Normalise negative index (e.g. -1 → last bar)
        if index < 0:
            index = max(0, len(df) + index)
        index = min(index, len(df) - 1)
        current_price = float(df.iloc[index]["close"])
        all_reasons = []

        # ── Session filter ──
        current_time = kwargs.get("current_time")
        # Priority: bar timestamp > current_time kwarg > wall clock (backtest-safe)
        if hasattr(df.iloc[index], "name") and hasattr(df.iloc[index].name, "hour"):
            hour = df.iloc[index].name.hour
        elif current_time is not None and hasattr(current_time, "hour"):
            hour = current_time.hour
        else:
            hour = datetime.now(timezone.utc).hour  # live trading fallback only

        if not _session_ok(hour, cfg.get("session_filter", "all")):
            return StrategySignal(signal=Signal.HOLD, confidence=0,
                                  entry_price=current_price,
                                  reasons=["Outside trading session"])

        # ── ATR ──
        atr_val = indicators.get("atr", 0) or 0
        if atr_val <= 0:
            if "atr" in df.columns and pd.notna(df["atr"].iloc[index]):
                atr_val = float(df["atr"].iloc[index])
            else:
                s = max(0, index - 20)
                h = df.iloc[s:index + 1]["high"].values.tolist()
                l = df.iloc[s:index + 1]["low"].values.tolist()
                c = df.iloc[s:index + 1]["close"].values.tolist()
                atr_val = _calc_atr(h, l, c, period=14)
        if atr_val <= 0:
            atr_val = current_price * 0.005

        # ══════════════════════════════════════════════════════════════
        # GATE 1 : H4 BIAS
        # ══════════════════════════════════════════════════════════════
        df_h4 = kwargs.get("df_h4")
        if df_h4 is None:
            df_h4 = indicators.get("df_h4")
        ct = current_time
        if ct is None:
            ct = df.iloc[index].name if hasattr(df.iloc[index], "name") else datetime.now(timezone.utc)

        h4 = _gate1_h4_bias(df_h4, ct, current_price, cfg)
        direction = h4["direction"]
        all_reasons.extend(h4["reasons"])

        if direction == "NEUTRAL":
            return StrategySignal(
                signal=Signal.HOLD, confidence=0, entry_price=current_price,
                reasons=all_reasons
            )

        # ══════════════════════════════════════════════════════════════
        # GATE 2 : M15 STRUCTURE (directional)
        # ══════════════════════════════════════════════════════════════
        trade_dir = "BUY" if direction == "BULLISH" else "SELL"

        m15 = _gate2_m15_structure(trade_dir, df, index, current_price, atr_val, cfg)
        all_reasons.extend(m15["reasons"])

        if not m15["passed"]:
            return StrategySignal(
                signal=Signal.HOLD, confidence=0, entry_price=current_price,
                reasons=all_reasons
            )

        # ── NEW: Check last BOS M15 alignment with H4 direction ──
        last_bos = m15.get("last_bos_direction")
        if last_bos is not None and last_bos != "MIXED":
            if direction == "BULLISH" and last_bos == "BEARISH":
                all_reasons.append(f"Last M15 BOS is BEARISH (opposing H4 bullish) - contre-tendance")
                return StrategySignal(
                    signal=Signal.HOLD, confidence=0, entry_price=current_price,
                    reasons=all_reasons
                )
            if direction == "BEARISH" and last_bos == "BULLISH":
                all_reasons.append(f"Last M15 BOS is BULLISH (opposing H4 bearish) - contre-tendance")
                return StrategySignal(
                    signal=Signal.HOLD, confidence=0, entry_price=current_price,
                    reasons=all_reasons
                )

        # ══════════════════════════════════════════════════════════════
        # GATE 3 : M5 CONFIRMATION (closed candle)
        # ══════════════════════════════════════════════════════════════
        df_m5 = kwargs.get("df_m5")
        if df_m5 is None:
            df_m5 = indicators.get("df_m5")

        m5_ok, m5_reasons = _gate3_m5_confirm(trade_dir, df_m5, ct, cfg)
        all_reasons.extend(m5_reasons)

        if not m5_ok:
            return StrategySignal(
                signal=Signal.HOLD, confidence=0, entry_price=current_price,
                reasons=[f"{trade_dir} passed H4+M15 but M5 not confirmed"] + m5_reasons
            )

        # ══════════════════════════════════════════════════════════════
        # SL / TP — Zone-based with minimum
        # ══════════════════════════════════════════════════════════════
        pip_size = cfg.get("pip_size", 0.0001)
        min_sl_pips = cfg.get("min_sl_pips", 15)
        buffer_pct = cfg.get("sl_buffer_atr_pct", 0.15)
        min_rr = cfg.get("min_rr", 2.0)
        max_rr = cfg.get("max_rr", 5.0)

        sl_price = _calc_sl(trade_dir, current_price, m15["sl_zones"],
                            atr_val, buffer_pct, min_sl_pips, pip_size)

        # Final SL distance check
        sl_dist = abs(current_price - sl_price)
        sl_pips = sl_dist / pip_size if pip_size > 0 else 0

        if sl_pips < min_sl_pips:
            return StrategySignal(
                signal=Signal.HOLD, confidence=0, entry_price=current_price,
                reasons=[f"SL too tight: {sl_pips:.1f} pips < min {min_sl_pips} pips"]
            )

        tp_price = _calc_tp(trade_dir, current_price, sl_price,
                            m15["tp_zones"], min_rr, max_rr)

        # RR check
        tp_dist = abs(tp_price - current_price)
        actual_rr = tp_dist / sl_dist if sl_dist > 0 else 0
        if actual_rr < min_rr:
            return StrategySignal(
                signal=Signal.HOLD, confidence=0, entry_price=current_price,
                reasons=[f"RR too low: {actual_rr:.2f} < {min_rr}"]
            )

        # ══════════════════════════════════════════════════════════════
        # BUILD SIGNAL
        # ══════════════════════════════════════════════════════════════
        signal_enum = Signal.BUY if trade_dir == "BUY" else Signal.SELL
        confidence = min(90, 40 + m15["confluence"] * 12)

        all_reasons.insert(0,
            f"TRADING_SASHA v3 [{self.symbol}] {trade_dir} "
            f"conf={m15['confluence']} RR={actual_rr:.2f} SL={sl_pips:.0f}pips"
        )

        return StrategySignal(
            signal=signal_enum,
            confidence=confidence,
            entry_price=current_price,
            stop_loss=round(sl_price, 6),
            take_profit=round(tp_price, 6),
            risk_reward_ratio=round(actual_rr, 2),
            reasons=all_reasons[:8],
            metadata={
                "strategy": "TRADING_SASHA_v3",
                "symbol": self.symbol,
                "h4_direction": direction,
                "h4_pd_pct": h4["premium_discount_pct"],
                "m15_confluence": m15["confluence"],
                "m15_opposing": m15["opposing_count"],
                "opposing_ratio": round(m15["opposing_count"] / m15["confluence"], 2) if m15["confluence"] > 0 else 0,
                "last_bos_direction": m15.get("last_bos_direction"),
                "sl_pips": round(sl_pips, 1),
                "actual_rr": round(actual_rr, 2),
                "m5_confirmed": True,
            }
        )
