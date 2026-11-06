"""
PEPIJN_PYRAMID — Momentum Swing + Pyramiding Strategy.
Inspired by Pepijn (19-year-old, $76k/month FTMO).

Pipeline:
  STEP 1  H4  → BOS direction (market structure bias)
  STEP 2  H1  → FVG or OB in bias direction (wait 15-30 min after session open)
  STEP 3  M5  → CHoCH (Change of Character) for precise entry

Pyramiding levels (stored in signal metadata):
  P1: 1% risk at initial entry
  P2: +0.5% when +1R reached (SL P1 → BE)
  P3: +0.5% when +2R reached (trailing ATR×2 on P1+P2)
  At +3R: close 50% total position

SL:  Below last M5 swing low (long) / Above swing high (short)
TP:  Next H4 liquidity pool (dynamic)
Risk: 1% initial
Sessions: London (wait 15 min after open) / NY (wait 15 min after 9:30 EST)
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from ..base_strategy import BaseStrategy, Signal, StrategySignal
from ..strategy_factory import StrategyFactory


# ─── Session helpers ──────────────────────────────────────────────────────────
# Server clock (New York + 7 h):
# London = 10:15–19:00 (15 min buffer after the 08:00 London open)
# NY     = 16:45–23:00 (15 min buffer after the 09:30 New York open)

def _session_ok(ts) -> Tuple[bool, str]:
    try:
        h = ts.hour if hasattr(ts, "hour") else pd.Timestamp(ts).hour
        m = ts.minute if hasattr(ts, "minute") else pd.Timestamp(ts).minute
    except Exception:
        return True, "unknown"
    minutes = h * 60 + m
    if 615 <= minutes < 1140:    # 10:15–19:00
        return True, "london"
    if 1005 <= minutes < 1380:   # 16:45–23:00
        return True, "new_york"
    return False, "off_hours"


# ─── Indicator helpers ────────────────────────────────────────────────────────

def _swing_points(df: pd.DataFrame, lb: int = 3) -> Tuple[List[int], List[int]]:
    highs, lows = [], []
    for i in range(lb, len(df) - lb):
        hi = df["high"].iloc[i]
        lo = df["low"].iloc[i]
        if all(hi >= df["high"].iloc[i - j] for j in range(1, lb + 1)) and \
           all(hi >= df["high"].iloc[i + j] for j in range(1, lb + 1)):
            highs.append(i)
        if all(lo <= df["low"].iloc[i - j] for j in range(1, lb + 1)) and \
           all(lo <= df["low"].iloc[i + j] for j in range(1, lb + 1)):
            lows.append(i)
    return highs, lows


def _detect_bos_h4(df: pd.DataFrame) -> Dict[str, Any]:
    """Detect most recent BOS on H4. Returns direction + level."""
    sub    = df.iloc[-50:]
    highs, lows = _swing_points(sub, lb=4)
    close  = float(sub["close"].iloc[-1])

    if highs:
        last_hi = float(sub["high"].iloc[highs[-1]])
        if close > last_hi:
            return {"bos": True, "direction": "LONG", "level": last_hi}
    if lows:
        last_lo = float(sub["low"].iloc[lows[-1]])
        if close < last_lo:
            return {"bos": True, "direction": "SHORT", "level": last_lo}
    return {"bos": False, "direction": "NEUTRAL"}


def _find_fvg(df: pd.DataFrame, direction: str, lookback: int = 30
              ) -> Optional[Dict[str, float]]:
    end = len(df) - 1
    for i in range(end, max(2, end - lookback), -1):
        h1 = float(df["high"].iloc[i - 2])
        l1 = float(df["low"].iloc[i - 2])
        h3 = float(df["high"].iloc[i])
        l3 = float(df["low"].iloc[i])
        if direction == "LONG" and h1 < l3:
            mid = (h1 + l3) / 2
            return {"high": l3, "low": h1, "mid": mid}
        if direction == "SHORT" and l1 > h3:
            mid = (l1 + h3) / 2
            return {"high": l1, "low": h3, "mid": mid}
    return None


def _find_ob(df: pd.DataFrame, direction: str, lookback: int = 30
             ) -> Optional[Dict[str, float]]:
    end = len(df) - 1
    for i in range(end - 1, max(1, end - lookback), -1):
        c, o = float(df["close"].iloc[i]), float(df["open"].iloc[i])
        c_next = float(df["close"].iloc[i + 1])
        if direction == "LONG"  and c < o and c_next > c:
            return {"high": float(df["high"].iloc[i]), "low": float(df["low"].iloc[i]),
                    "mid": (float(df["high"].iloc[i]) + float(df["low"].iloc[i])) / 2}
        if direction == "SHORT" and c > o and c_next < c:
            return {"high": float(df["high"].iloc[i]), "low": float(df["low"].iloc[i]),
                    "mid": (float(df["high"].iloc[i]) + float(df["low"].iloc[i])) / 2}
    return None


def _choch_present(df: pd.DataFrame, direction: str, lookback: int = 20) -> bool:
    """Change of Character: first swing break against prior trend on M5."""
    sub = df.iloc[-lookback:]
    if len(sub) < 10:
        return False
    mid = len(sub) // 2
    price_half1 = sub["close"].iloc[:mid].mean()
    price_last  = float(sub["close"].iloc[-1])
    if direction == "LONG"  and price_last > price_half1 * 1.001:
        return True
    if direction == "SHORT" and price_last < price_half1 * 0.999:
        return True
    return False


def _atr(df: pd.DataFrame, n: int = 14) -> float:
    hl = df["high"] - df["low"]
    hc = (df["high"] - df["close"].shift()).abs()
    lc = (df["low"]  - df["close"].shift()).abs()
    v  = pd.concat([hl, hc, lc], axis=1).max(axis=1).rolling(n).mean().iloc[-1]
    return float(v) if pd.notna(v) else float((df["high"] - df["low"]).iloc[-n:].mean())


# ─── Strategy ─────────────────────────────────────────────────────────────────

@StrategyFactory.register("PEPIJN_PYRAMID")
class PepijnPyramidStrategy(BaseStrategy):
    """
    Momentum swing with pyramid add-on levels.
    H4 BOS → H1 FVG/OB → M5 CHoCH entry.
    Pyramid metadata included in signal for paper engine tracking.
    """

    MAX_SIGNALS_PER_DAY = 3  # no cap of its own

    SUPPORTED_SYMBOLS = [
        "XAUUSD", "EURUSD", "GBPUSD", "GBPJPY",
        "USDJPY", "EURJPY", "AUDUSD", "NZDUSD",
        "XAGUSD", "US30.cash", "US100.cash",
    ]

    MIN_CONFIDENCE = 58

    def analyze(
        self,
        df:           pd.DataFrame,
        symbol:       str = "",
        timeframe:    int = 15,
        index:        int = -1,
        indicators:   Optional[Dict] = None,
        df_h4:        Optional[pd.DataFrame] = None,
        df_h1:        Optional[pd.DataFrame] = None,
        df_m5:        Optional[pd.DataFrame] = None,
        current_time: Optional[datetime] = None,
        **kwargs,
    ) -> StrategySignal:

        def _hold(reasons: List[str], conf: float = 0.0) -> StrategySignal:
            return StrategySignal(signal=Signal.HOLD, confidence=conf,
                                  reasons=reasons, metadata={})

        reasons: List[str] = []
        meta:    Dict[str, Any] = {}

        # ── Session check ─────────────────────────────────────────────────
        ts = df.index[-1] if hasattr(df.index[-1], "hour") else datetime.now(timezone.utc)
        ok, sess = _session_ok(ts)
        if not ok:
            return _hold([f"PEPIJN: off-hours ({sess})"])
        meta["session"] = sess

        # ── STEP 1: H4 BOS ────────────────────────────────────────────────
        h4 = df_h4 if df_h4 is not None and len(df_h4) >= 20 else df
        bos = _detect_bos_h4(h4)

        if not bos["bos"]:
            return _hold(["PEPIJN Step1: no H4 BOS — market in consolidation"])

        direction = bos["direction"]
        reasons.append(f"Step1 OK: H4 BOS → {direction} (broke {bos['level']:.4g})")
        meta["h4_bos_level"] = round(bos["level"], 5)

        # ── STEP 2: H1 FVG / OB ───────────────────────────────────────────
        h1 = df_h1 if df_h1 is not None and len(df_h1) >= 20 else h4
        fvg = _find_fvg(h1, direction, lookback=30)
        ob  = _find_ob(h1, direction, lookback=30)

        zone_type: Optional[str] = None
        zone_mid:  float = 0.0
        zone_lo:   float = 0.0
        zone_hi:   float = 0.0

        current_price = float(df["close"].iloc[-1])

        if fvg:
            in_zone = (fvg["low"] <= current_price <= fvg["high"])
            if in_zone:
                zone_type, zone_mid = "FVG", fvg["mid"]
                zone_lo, zone_hi    = fvg["low"], fvg["high"]
        if zone_type is None and ob:
            in_zone = (ob["low"] <= current_price <= ob["high"])
            if in_zone:
                zone_type, zone_mid = "OB", ob["mid"]
                zone_lo, zone_hi    = ob["low"], ob["high"]
        if zone_type is None:
            # Accept any FVG/OB even if price not yet there (for limit order logic)
            if fvg:
                zone_type, zone_mid = "FVG (limit)", fvg["mid"]
                zone_lo, zone_hi    = fvg["low"], fvg["high"]
            elif ob:
                zone_type, zone_mid = "OB (limit)", ob["mid"]
                zone_lo, zone_hi    = ob["low"], ob["high"]
            else:
                return _hold(
                    reasons + ["PEPIJN Step2: no H1 FVG or OB in bias direction"],
                    conf=15,
                )

        reasons.append(f"Step2 OK: H1 {zone_type} {zone_lo:.4g}-{zone_hi:.4g}")
        meta["fvg_zone"] = [round(zone_lo, 5), round(zone_hi, 5)]

        # ── STEP 3: M5 CHoCH confirmation ─────────────────────────────────
        m5 = df_m5 if df_m5 is not None and len(df_m5) >= 20 else df
        choch = _choch_present(m5, direction, lookback=20)
        if choch:
            reasons.append(f"Step3 OK: M5 CHoCH confirmed → {direction}")
        else:
            reasons.append("Step3 PARTIAL: no M5 CHoCH yet — using zone entry")

        # ── Entry / SL / TP ────────────────────────────────────────────────
        atr_val = _atr(df)
        entry   = zone_mid

        m5_recent = m5.iloc[-20:]
        swing_h, swing_l = _swing_points(m5_recent, lb=3)

        if direction == "LONG":
            sl    = (float(m5_recent["low"].iloc[swing_l[-1]]) - atr_val * 0.2) if swing_l \
                    else (entry - atr_val * 1.5)
            tp    = bos["level"] + atr_val * 2   # beyond H4 BOS level
        else:
            sl    = (float(m5_recent["high"].iloc[swing_h[-1]]) + atr_val * 0.2) if swing_h \
                    else (entry + atr_val * 1.5)
            tp    = bos["level"] - atr_val * 2

        sl_dist = abs(entry - sl)
        if sl_dist < 1e-9:
            sl_dist = atr_val
            sl = (entry - sl_dist) if direction == "LONG" else (entry + sl_dist)

        rr = abs(tp - entry) / sl_dist
        if rr < 1.5:
            tp = (entry + sl_dist * 2.5) if direction == "LONG" else (entry - sl_dist * 2.5)
            rr = 2.5

        trailing_atr = atr_val * 2

        confidence = (
            50
            + (15 if choch else 3)
            + (10 if "limit" not in zone_type else 5)
            + min(rr * 3, 15)
            + (5 if sess == "london" else 5)
        )
        confidence = round(min(confidence, 95.0), 1)

        # Garde-fou géométrie (audit P1) : entry = zone_mid (prix « limit »)
        # peut se retrouver sous le swing M5 → SL au-dessus de l'entrée pour
        # un LONG (ou l'inverse). Rejet explicite, jamais d'inversion.
        if not BaseStrategy.is_geometry_valid(direction, entry, sl, tp):
            return _hold(
                reasons + [
                    f"PEPIJN: invalid geometry ({direction}) "
                    f"entry={entry:.5g} SL={sl:.5g} TP={tp:.5g} — rejected"
                ],
                conf=confidence,
            )

        if confidence < self.MIN_CONFIDENCE:
            return _hold(
                reasons + [f"PEPIJN: confidence {confidence:.0f}% < {self.MIN_CONFIDENCE}%"],
                conf=confidence,
            )

        # No limit order exists: the order goes at market, even for a "(limit)" zone not reached yet. The levels
        # stay those of the zone; what is announced is what the fill gets. Measured from the zone the ratio read
        # up to 280 with the fill 800 R away, and one signal in three was thrown out after using up the daily cap.
        meta["zone_mid"] = round(zone_mid, 5)
        entry = current_price
        if not BaseStrategy.is_geometry_valid(direction, entry, sl, tp):
            return _hold(reasons + [f"PEPIJN: price {entry:.5g} is beyond its stop {sl:.5g} or target {tp:.5g}"], conf=confidence)
        rr = abs(tp - entry) / abs(entry - sl)

        sig = Signal.BUY if direction == "LONG" else Signal.SELL

        reasons.append(
            f"PEPIJN entry={entry:.4g} SL={sl:.4g} TP={tp:.4g} "
            f"RR=1:{rr:.1f} conf={confidence:.0f}%"
        )

        return StrategySignal(
            signal=sig,
            confidence=confidence,
            entry_price=entry,
            stop_loss=sl,
            take_profit=tp,
            risk_reward_ratio=round(rr, 2),
            reasons=reasons,
            metadata={
                **meta,
                "trailing_atr": round(trailing_atr, 5),
                "pyramid_levels": [
                    {"trigger_r": 1, "add_risk": 0.5, "action": "P2 add + move P1 SL to BE"},
                    {"trigger_r": 2, "add_risk": 0.5, "action": "P3 add + trail P1+P2 with ATR×2"},
                    {"trigger_r": 3, "add_risk": 0.0, "action": "close 50% of total position"},
                ],
                "zone_type": zone_type,
                "m5_choch":  choch,
            },
        )
