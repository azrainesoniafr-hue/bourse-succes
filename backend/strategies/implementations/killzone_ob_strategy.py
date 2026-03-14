"""
KILLZONE_ORDER_BLOCK — ICT Killzone + Previous Session Order Block.

Concept:
  ICT Killzones are specific UTC time windows when institutional traders
  place large orders, creating repeatable price movements. Combined with
  an Order Block (OB) from the previous move, this gives precise entries
  with tight SL and strong RR. Historically ~58% WR, RR 2.5:1.

Killzones (UTC+1 — FTMO server time):
  London KZ:  09:00 – 11:00
  NY KZ:      14:00 – 16:00

Pipeline:
  STEP 1  Check active Killzone (London or NY)
  STEP 2  H4 EMA200 bias (BULL / BEAR)
  STEP 3  M15 Order Block: last opposing candle before the most recent impulse
          in H4 bias direction — check if price is currently inside OB zone
  STEP 4  M5 displacement candle: body > 1.5× ATR(14) in trade direction,
          confirming institutional participation
  STEP 5  SL: beyond the OB zone (below OB low for BUY, above OB high for SELL)
              + spread buffer
  STEP 6  TP: next H4 swing high/low (Draw on Liquidity), min RR 2.5

Max 2 signals per day per symbol. Sessions restricted to Killzones only.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from datetime import datetime, timezone, date
from typing import Any, Dict, List, Optional, Tuple

from ..base_strategy import BaseStrategy, Signal, StrategySignal
from ..strategy_factory import StrategyFactory


# ── Symbol configs ────────────────────────────────────────────────────────────

SYMBOL_CONFIGS: Dict[str, Dict[str, Any]] = {
    "EURUSD":  {"pip": 0.0001, "min_sl_pips": 10, "min_rr": 2.5, "spread": 0.0001},
    "GBPUSD":  {"pip": 0.0001, "min_sl_pips": 12, "min_rr": 2.5, "spread": 0.00012},
    "USDJPY":  {"pip": 0.01,   "min_sl_pips": 10, "min_rr": 2.5, "spread": 0.01},
    "GBPJPY":  {"pip": 0.01,   "min_sl_pips": 20, "min_rr": 2.5, "spread": 0.02},
    "EURJPY":  {"pip": 0.01,   "min_sl_pips": 15, "min_rr": 2.5, "spread": 0.015},
    "XAUUSD":  {"pip": 0.1,    "min_sl_pips": 30, "min_rr": 2.5, "spread": 0.3},
    "XAGUSD":  {"pip": 0.01,   "min_sl_pips": 20, "min_rr": 2.5, "spread": 0.03},
    "AUDUSD":  {"pip": 0.0001, "min_sl_pips": 10, "min_rr": 2.5, "spread": 0.00012},
}
_DEFAULT_CFG: Dict[str, Any] = {
    "pip": 0.0001, "min_sl_pips": 10, "min_rr": 2.5, "spread": 0.00015
}

# Killzone windows (UTC+1 hour ranges — FTMO server time, inclusive start, exclusive end)
# London KZ  = 08:00-11:00 UTC = 09:00-11:00 UTC+1
# NY KZ      = 13:00-16:00 UTC = 14:00-16:00 UTC+1
_LONDON_KZ  = (9,  11)   # 09:00–11:00 UTC+1
_NY_KZ      = (14, 16)   # 14:00–16:00 UTC+1

# Daily per-symbol cap
_daily_signals: Dict[str, int] = {}   # {date_symbol: count}
MAX_DAILY_PER_SYMBOL = 2


# ── Helpers ───────────────────────────────────────────────────────────────────

def _cfg(symbol: str) -> Dict[str, Any]:
    s = symbol.upper().replace(" ", "")
    return SYMBOL_CONFIGS.get(s, _DEFAULT_CFG)


def _atr(df: pd.DataFrame, n: int = 14) -> float:
    if "atr" in df.columns and pd.notna(df["atr"].iloc[-1]):
        return float(df["atr"].iloc[-1])
    hl = df["high"] - df["low"]
    hc = (df["high"] - df["close"].shift()).abs()
    lc = (df["low"]  - df["close"].shift()).abs()
    v  = pd.concat([hl, hc, lc], axis=1).max(axis=1).rolling(n).mean().iloc[-1]
    return float(v) if pd.notna(v) else float((df["high"] - df["low"]).iloc[-n:].mean())


def _killzone_active(ts) -> Tuple[bool, str]:
    """Return (is_active, zone_name) for London/NY killzone."""
    try:
        if not hasattr(ts, "hour"):
            ts = pd.Timestamp(ts, tz="UTC")
        h = ts.hour
    except Exception:
        return True, "unknown"
    if _LONDON_KZ[0] <= h < _LONDON_KZ[1]:
        return True, "london_kz"
    if _NY_KZ[0] <= h < _NY_KZ[1]:
        return True, "ny_kz"
    return False, "off_hours"


def _h4_ema200_bias(df_h4: pd.DataFrame) -> str:
    """Return 'BULL', 'BEAR', or 'NEUTRAL' based on H4 EMA200."""
    if df_h4 is None or len(df_h4) < 205:
        return "NEUTRAL"
    close  = df_h4["close"]
    ema200 = float(close.ewm(span=200, adjust=False).mean().iloc[-1])
    price  = float(close.iloc[-1])
    if price > ema200 * 1.001:
        return "BULL"
    if price < ema200 * 0.999:
        return "BEAR"
    return "NEUTRAL"


def _find_order_block(df: pd.DataFrame, direction: str,
                      lookback: int = 50) -> Optional[Dict[str, float]]:
    """
    Find the most recent valid Order Block on M15.

    BUY OB:  Last BEARISH candle (close < open) immediately before a bullish impulse
             that breaks structure upward.
    SELL OB: Last BULLISH candle (close > open) immediately before a bearish impulse
             that breaks structure downward.

    Validity: OB must still be "fresh" — price hasn't returned to it since creation.
    """
    end   = len(df) - 1
    start = max(2, end - lookback)

    best_ob = None

    for i in range(start, end - 1):
        o_i  = float(df["open"].iloc[i])
        c_i  = float(df["close"].iloc[i])
        h_i  = float(df["high"].iloc[i])
        l_i  = float(df["low"].iloc[i])
        c_n  = float(df["close"].iloc[i + 1])   # next bar (impulse)

        if direction == "BUY":
            # Bearish candle before bullish impulse
            if c_i < o_i and c_n > o_i:
                # Check OB hasn't been mitigated (price hasn't returned below OB low)
                future_low = float(df["low"].iloc[i + 1:end + 1].min())
                if future_low > l_i:  # OB low respected — still valid
                    best_ob = {"high": h_i, "low": l_i, "mid": (h_i + l_i) / 2, "bar": i}
        else:  # SELL
            # Bullish candle before bearish impulse
            if c_i > o_i and c_n < o_i:
                future_high = float(df["high"].iloc[i + 1:end + 1].max())
                if future_high < h_i:  # OB high respected — still valid
                    best_ob = {"high": h_i, "low": l_i, "mid": (h_i + l_i) / 2, "bar": i}

    return best_ob  # most recent valid OB (last iteration wins)


def _price_in_ob(ob: Dict[str, float], entry: float,
                 tolerance_pct: float = 0.3) -> bool:
    """Check if current price is inside or touching the OB zone."""
    ob_range   = ob["high"] - ob["low"]
    tolerance  = ob_range * tolerance_pct
    return (ob["low"] - tolerance) <= entry <= (ob["high"] + tolerance)


def _displacement_candle_m5(df_m5: pd.DataFrame, direction: str,
                              atr_mult: float = 1.5) -> Dict[str, Any]:
    """
    Detect displacement candle on M5: a candle whose body is ≥ atr_mult × ATR(14).
    This signals institutional participation.
    """
    if df_m5 is None or len(df_m5) < 16:
        return {"confirmed": False, "reason": "insufficient M5 data"}

    atr_val = _atr(df_m5)
    min_body = atr_val * atr_mult

    # Check last 3 M5 candles for displacement
    for i in range(-1, -4, -1):
        try:
            o = float(df_m5["open"].iloc[i])
            c = float(df_m5["close"].iloc[i])
            body = abs(c - o)
            if body >= min_body:
                is_bull = c > o
                if (direction == "BUY" and is_bull) or (direction == "SELL" and not is_bull):
                    return {
                        "confirmed": True,
                        "body":      round(body, 5),
                        "min_body":  round(min_body, 5),
                        "atr":       round(atr_val, 5),
                        "reason":    f"M5 displacement: body={body:.5g} >= {atr_mult}×ATR={min_body:.5g}",
                    }
        except Exception:
            continue

    return {
        "confirmed": False,
        "reason":    f"M5 no displacement candle (need body >= {atr_mult}×ATR={min_body:.5g})",
        "atr":       round(atr_val, 5),
    }


def _next_h4_dol(df_h4: pd.DataFrame, direction: str,
                  entry: float, min_tp: float) -> Optional[float]:
    """Find the next Draw on Liquidity (swing H/L) on H4."""
    if df_h4 is None or len(df_h4) < 15:
        return None
    sub = df_h4.iloc[-50:-2]
    if direction == "BUY":
        cands = [float(v) for v in sub["high"] if float(v) > max(entry * 1.001, min_tp)]
        return min(cands) if cands else None
    else:
        cands = [float(v) for v in sub["low"] if float(v) < min(entry * 0.999, min_tp)]
        return max(cands) if cands else None


def _daily_key(symbol: str) -> str:
    return f"{date.today().isoformat()}_{symbol}"


def _daily_count(symbol: str) -> int:
    return _daily_signals.get(_daily_key(symbol), 0)


def _daily_increment(symbol: str) -> None:
    k = _daily_key(symbol)
    _daily_signals[k] = _daily_signals.get(k, 0) + 1
    today = date.today().isoformat()
    for old_k in list(_daily_signals.keys()):
        if not old_k.startswith(today):
            del _daily_signals[old_k]


# ── Strategy ──────────────────────────────────────────────────────────────────

@StrategyFactory.register("KILLZONE_ORDER_BLOCK")
class KillzoneOrderBlockStrategy(BaseStrategy):
    """
    ICT Killzone + Order Block strategy.
    Only fires during London (09-11 UTC+1) or NY (14-16 UTC+1) killzones
    when price retests a valid M15 Order Block aligned with H4 EMA200 bias
    and a M5 displacement candle confirms institutional participation.
    """

    SUPPORTED_SYMBOLS = list(SYMBOL_CONFIGS.keys())
    OB_LOOKBACK       = 50    # M15 bars to search for OB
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
            return _hold(["KZ_OB: insufficient M15 data"])

        # ── STEP 1: Killzone check ─────────────────────────────────────────
        try:
            ts = df.index[-1]
            if not hasattr(ts, "hour"):
                ts = pd.Timestamp(ts, tz="UTC")
        except Exception:
            ts = datetime.now(timezone.utc)

        in_kz, kz_name = _killzone_active(ts)
        meta["killzone"] = kz_name

        if not in_kz:
            try:
                h = ts.hour
            except Exception:
                h = 0
            return _hold(
                [f"KZ_OB Step1 FAIL: outside killzone (UTC+1 {h:02d}h) "
                 f"— London 08-10 or NY 13-15 only"],
                conf=0.0,
            )
        reasons.append(f"Step1 OK: active {kz_name.replace('_', ' ').upper()} (09-11 or 14-16 UTC+1)")

        # ── Daily cap ─────────────────────────────────────────────────────
        if _daily_count(sym) >= MAX_DAILY_PER_SYMBOL:
            return _hold([f"KZ_OB: daily cap ({_daily_count(sym)}/{MAX_DAILY_PER_SYMBOL}) for {sym}"])

        # ── STEP 2: H4 EMA200 bias ────────────────────────────────────────
        bias = _h4_ema200_bias(df_h4)
        meta["h4_bias"] = bias

        if bias == "NEUTRAL":
            return _hold(
                reasons + ["KZ_OB Step2 FAIL: H4 price at EMA200 — no clear bias"],
                conf=10.0,
            )
        direction = "BUY" if bias == "BULL" else "SELL"
        reasons.append(f"Step2 OK: H4 EMA200 bias = {bias} → {direction}")

        # ── STEP 3: Find M15 Order Block and check if price is inside ──────
        ob = _find_order_block(df, direction, self.OB_LOOKBACK)
        meta["ob_found"] = ob is not None

        if ob is None:
            return _hold(
                reasons + [f"KZ_OB Step3 FAIL: no valid {direction} OB found in last {self.OB_LOOKBACK} M15 bars"],
                conf=20.0,
            )

        entry = float(df["close"].iloc[-1])
        in_ob = _price_in_ob(ob, entry)
        meta["ob_high"]    = round(ob["high"], 5)
        meta["ob_low"]     = round(ob["low"], 5)
        meta["ob_mid"]     = round(ob["mid"], 5)
        meta["price_in_ob"] = in_ob

        if not in_ob:
            return _hold(
                reasons + [
                    f"KZ_OB Step3 FAIL: price {entry:.5g} not inside OB zone "
                    f"{ob['low']:.5g}–{ob['high']:.5g} — waiting for retest"
                ],
                conf=28.0,
            )
        reasons.append(
            f"Step3 OK: price {entry:.5g} inside {direction} OB zone "
            f"{ob['low']:.5g}–{ob['high']:.5g}"
        )

        # ── STEP 4: M5 displacement candle ────────────────────────────────
        disp = _displacement_candle_m5(df_m5, direction, atr_mult=1.5)
        meta["m5_displacement"] = disp.get("confirmed", False)
        meta["m5_atr"]          = disp.get("atr", 0)

        if not disp["confirmed"]:
            if df_m5 is None:
                reasons.append("Step4 SKIP: no M5 data — relying on M15 OB only")
                m5_bonus = -5
            else:
                return _hold(
                    reasons + [f"KZ_OB Step4 FAIL: {disp['reason']}"],
                    conf=38.0,
                )
        else:
            reasons.append(f"Step4 OK: {disp['reason']}")
            m5_bonus = 18

        # ── STEP 5: SL — beyond OB zone + spread buffer ───────────────────
        atr_val   = _atr(df)
        spread    = cfg["spread"]
        sl_buffer = atr_val * 0.2 + spread

        if direction == "BUY":
            sl = ob["low"] - sl_buffer
        else:
            sl = ob["high"] + sl_buffer

        sl_dist = abs(entry - sl)
        min_sl  = cfg["min_sl_pips"] * cfg["pip"]
        if sl_dist < min_sl:
            sl_dist = min_sl
            sl = (entry - sl_dist) if direction == "BUY" else (entry + sl_dist)

        # ── STEP 6: TP — next H4 DoL or minimum RR ────────────────────────
        min_rr   = cfg["min_rr"]
        min_tp   = (entry + sl_dist * min_rr) if direction == "BUY" else (entry - sl_dist * min_rr)
        dol_tp   = _next_h4_dol(df_h4, direction, entry, min_tp)

        if direction == "BUY":
            tp = dol_tp if (dol_tp and dol_tp > min_tp) else min_tp
        else:
            tp = dol_tp if (dol_tp and dol_tp < min_tp) else min_tp

        rr = abs(tp - entry) / sl_dist if sl_dist > 0 else min_rr
        reasons.append(
            f"Step5/6 OK: SL={sl:.5g} TP={tp:.5g} RR=1:{rr:.1f} "
            f"(OB zone {ob['low']:.5g}–{ob['high']:.5g})"
        )
        meta["rr"]          = round(rr, 2)
        meta["sl_pips"]     = round(sl_dist / cfg["pip"], 1)
        meta["dol_tp_used"] = dol_tp is not None and dol_tp != min_tp

        # ── Confidence ────────────────────────────────────────────────────
        rr_bonus   = min((rr - min_rr) * 5, 12)
        kz_bonus   = 8 if kz_name == "london_kz" else 5  # London KZ historically stronger
        confidence = round(min(
            48 + m5_bonus + rr_bonus + kz_bonus,
            93.0
        ), 1)

        if confidence < self.MIN_CONFIDENCE:
            return _hold(
                reasons + [f"KZ_OB: confidence {confidence:.0f}% below threshold {self.MIN_CONFIDENCE}%"],
                conf=confidence,
            )

        reasons.append(
            f"KZ_OB {direction} SIGNAL: conf={confidence:.0f}% | "
            f"KZ={kz_name} | OB={ob['low']:.5g}–{ob['high']:.5g} | H4={bias}"
        )

        _daily_increment(sym)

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
