"""
JUAN_SWING_FIB — Fibonacci Swing Trading Strategy.
Inspired by Juan (15× FTMO payout, $400k account).

Pipeline:
  STEP 1  D1  → SMA200 long-term bias (LONG/SHORT)
  STEP 2  H4  → Last major swing → Fibonacci levels (50%, 61.8%, 78.6%)
  STEP 3  H1  → Equal H/L liquidity sweep near Fib zone
  STEP 4  M15 → BOS in bias direction or price inside 61.8% zone

Entry:  Limit at 61.8% Fib | or market after M15 BOS
SL:     Beyond 78.6% Fib + ATR buffer
TP1:    Previous swing H/L (1:2 min)
TP2:    Next H4 liquidity level (1:4)
Risk:   1% per trade
Sessions: London + NY only
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from ..base_strategy import BaseStrategy, Signal, StrategySignal
from ..strategy_factory import StrategyFactory


# ─── Helpers ─────────────────────────────────────────────────────────────────

_NY_H = range(14, 23)  # server clock, 07:00-16:00 New York — Juan trades NY session only


def _in_session(ts) -> bool:
    try:
        h = ts.hour if hasattr(ts, "hour") else pd.Timestamp(ts).hour
    except Exception:
        return True
    return h in _NY_H


def _swing_points(df: pd.DataFrame, lb: int = 5) -> Tuple[List[float], List[float]]:
    highs, lows = [], []
    for i in range(lb, len(df) - lb):
        hi = df["high"].iloc[i]
        lo = df["low"].iloc[i]
        if all(hi >= df["high"].iloc[i - j] for j in range(1, lb + 1)) and \
           all(hi >= df["high"].iloc[i + j] for j in range(1, lb + 1)):
            highs.append(float(hi))
        if all(lo <= df["low"].iloc[i - j] for j in range(1, lb + 1)) and \
           all(lo <= df["low"].iloc[i + j] for j in range(1, lb + 1)):
            lows.append(float(lo))
    return highs, lows


def _sma(series: pd.Series, n: int) -> pd.Series:
    return series.rolling(n).mean()


def _atr(df: pd.DataFrame, n: int = 14) -> float:
    hl = df["high"] - df["low"]
    hc = (df["high"] - df["close"].shift()).abs()
    lc = (df["low"]  - df["close"].shift()).abs()
    v  = pd.concat([hl, hc, lc], axis=1).max(axis=1).rolling(n).mean().iloc[-1]
    return float(v) if pd.notna(v) else float(hl.iloc[-n:].mean())


def _fib_levels(swing_lo: float, swing_hi: float, direction: str) -> Dict[str, float]:
    rng = swing_hi - swing_lo
    if direction == "LONG":
        return {
            "fib_50":  swing_hi - rng * 0.50,
            "fib_618": swing_hi - rng * 0.618,
            "fib_786": swing_hi - rng * 0.786,
            "swing_lo": swing_lo,
            "swing_hi": swing_hi,
        }
    else:
        return {
            "fib_50":  swing_lo + rng * 0.50,
            "fib_618": swing_lo + rng * 0.618,
            "fib_786": swing_lo + rng * 0.786,
            "swing_lo": swing_lo,
            "swing_hi": swing_hi,
        }


def _equal_hl_swept(df: pd.DataFrame, level: float, tolerance: float) -> bool:
    """Return True if price recently wicked beyond `level` then closed back."""
    if len(df) < 5:
        return False
    recent = df.iloc[-10:]
    for i in range(1, len(recent)):
        prev_c = recent["close"].iloc[i - 1]
        curr_h = recent["high"].iloc[i]
        curr_l = recent["low"].iloc[i]
        curr_c = recent["close"].iloc[i]
        # Bullish sweep below level
        if curr_l < level - tolerance and curr_c > level:
            return True
        # Bearish sweep above level
        if curr_h > level + tolerance and curr_c < level:
            return True
    return False


def _bos_present(df: pd.DataFrame, direction: str, lb: int = 30) -> bool:
    """True if a Break of Structure occurred in `direction` in last `lb` bars."""
    sub = df.iloc[-lb:]
    highs, lows = _swing_points(sub, lb=3)
    close = float(sub["close"].iloc[-1])
    if direction == "LONG"  and highs and close > max(highs):
        return True
    if direction == "SHORT" and lows  and close < min(lows):
        return True
    return False


# ─── Strategy ────────────────────────────────────────────────────────────────

@StrategyFactory.register("JUAN_SWING_FIB")
class JuanSwingFibStrategy(BaseStrategy):
    """
    Fibonacci swing strategy: SMA200 Daily bias + 61.8% Fib entry
    with H1 liquidity sweep confirmation and M15 BOS trigger.
    """

    MAX_SIGNALS_PER_DAY = 3  # up to 36 signals a day without it

    SUPPORTED_SYMBOLS = [
        "GBPJPY", "XAUUSD", "EURUSD", "GBPUSD",
        "USDJPY", "EURJPY", "AUDUSD", "NZDUSD",
        "XAGUSD", "US30.cash", "US100.cash",
    ]

    SMA200_PERIOD = 200
    FIB_ZONE_TOL  = 0.003    # 0.3% tolerance around 61.8% level
    MIN_RR        = 2.0

    def analyze(
        self,
        df:           pd.DataFrame,
        symbol:       str = "",
        timeframe:    int = 15,
        index:        int = -1,
        indicators:   Optional[Dict] = None,
        df_h4:        Optional[pd.DataFrame] = None,
        df_h1:        Optional[pd.DataFrame] = None,
        df_d1:        Optional[pd.DataFrame] = None,
        current_time: Optional[datetime] = None,
        **kwargs,
    ) -> StrategySignal:

        def _hold(reasons: List[str], conf: float = 0.0) -> StrategySignal:
            return StrategySignal(signal=Signal.HOLD, confidence=conf,
                                  reasons=reasons, metadata={})

        reasons: List[str] = []
        meta:    Dict[str, Any] = {}

        # ── Session check ─────────────────────────────────────────────────
        ts = df.index[-1] if hasattr(df.index[-1], "hour") else \
             (df["time"].iloc[-1] if "time" in df.columns else datetime.now(timezone.utc))
        if not _in_session(ts):
            return _hold(["JUAN: off-hours — NY session only (14-23 server)"])

        # ── STEP 1: D1 SMA200 bias ────────────────────────────────────────
        if df_d1 is None or len(df_d1) < 205:
            # Fallback: use H4 with 200-bar lookback (~33 days of H4)
            d1_like = df_h4 if df_h4 is not None and len(df_h4) >= 205 else df
        else:
            d1_like = df_d1

        if len(d1_like) < 205:
            return _hold(["JUAN Step1: need 205+ bars for SMA200"])

        sma200_ser = _sma(d1_like["close"], self.SMA200_PERIOD)
        v_sma200   = float(sma200_ser.iloc[-1])
        close_d1   = float(d1_like["close"].iloc[-1])

        if pd.isna(v_sma200):
            return _hold(["JUAN Step1: SMA200 not yet computed"])

        direction = "LONG" if close_d1 > v_sma200 else "SHORT"
        reasons.append(f"Step1 OK: D1 SMA200={v_sma200:.4g} price={close_d1:.4g} → bias {direction}")
        meta["sma200"] = round(v_sma200, 5)
        meta["direction"] = direction

        # ── STEP 2: H4 swing + Fibonacci levels ───────────────────────────
        h4 = df_h4 if df_h4 is not None and len(df_h4) >= 30 else df
        highs_h4, lows_h4 = _swing_points(h4.iloc[-60:], lb=5)

        if not highs_h4 or not lows_h4:
            return _hold(reasons + ["JUAN Step2: no swing H/L detected on H4"], conf=10)

        swing_hi = max(highs_h4[-5:])
        swing_lo = min(lows_h4[-5:])

        if swing_hi <= swing_lo:
            return _hold(reasons + ["JUAN Step2: invalid swing range"], conf=10)

        fib = _fib_levels(swing_lo, swing_hi, direction)
        reasons.append(
            f"Step2 OK: swing {swing_lo:.4g}-{swing_hi:.4g} | "
            f"61.8%={fib['fib_618']:.4g} 78.6%={fib['fib_786']:.4g}"
        )
        meta.update({k: round(v, 5) for k, v in fib.items()})

        # ── STEP 3: H1 near-Fib liquidity sweep ──────────────────────────
        h1 = df_h1 if df_h1 is not None and len(df_h1) >= 10 else h4
        current_price = float(df["close"].iloc[-1])
        tol = abs(fib["fib_618"]) * self.FIB_ZONE_TOL

        in_fib_zone = abs(current_price - fib["fib_618"]) < tol * 3

        eq_sweep = _equal_hl_swept(h1, fib["fib_618"], tolerance=tol)
        meta["h1_eq_sweep"] = eq_sweep

        if not in_fib_zone and not eq_sweep:
            return _hold(
                reasons + [
                    f"JUAN Step3: price {current_price:.4g} not in 61.8% zone "
                    f"({fib['fib_618']:.4g} ± {tol * 3:.4g}) and no sweep"
                ],
                conf=20,
            )

        step3_label = "price in 61.8% zone" if in_fib_zone else "equal H/L sweep near 61.8%"
        reasons.append(f"Step3 OK: {step3_label}")

        # ── STEP 4: M15 BOS confirmation ──────────────────────────────────
        bos = _bos_present(df, direction, lb=30)
        meta["m15_bos"] = bos
        if bos:
            reasons.append(f"Step4 OK: M15 BOS confirmed in {direction} direction")
        else:
            reasons.append("Step4 PARTIAL: no M15 BOS — using Fib zone entry")

        # ── Entry / SL / TP ────────────────────────────────────────────────
        atr_val = _atr(df)
        entry   = fib["fib_618"]

        if direction == "LONG":
            sl    = fib["fib_786"] - atr_val * 0.5
            sl_d  = abs(entry - sl)
            tp1   = swing_hi + sl_d * 0.5         # approx previous high
            tp2   = swing_hi + sl_d * 2.0          # next liquidity
        else:
            sl    = fib["fib_786"] + atr_val * 0.5
            sl_d  = abs(entry - sl)
            tp1   = swing_lo - sl_d * 0.5
            tp2   = swing_lo - sl_d * 2.0

        if sl_d < 1e-9:
            return _hold(reasons + ["JUAN: SL distance near zero"], conf=30)

        # The order goes at market, up to 0.9 % away from the level: the reward ratio is the one from
        # the price. Measured from the level it read 3-4 while the fill was a median 2 R further.
        entry = current_price
        if not self.is_geometry_valid("buy" if direction == "LONG" else "sell", entry, sl, tp1):
            return _hold(reasons + ["JUAN: price already beyond the stop or the target"], conf=30)
        rr = abs(tp1 - entry) / abs(entry - sl)
        if rr < self.MIN_RR:
            return _hold(reasons + [f"JUAN: RR {rr:.2f} from the price is below {self.MIN_RR}"], conf=30)

        confidence = (
            50
            + (15 if eq_sweep else 0)
            + (20 if bos else 5)
            + (10 if in_fib_zone else 0)
            + min(rr * 3, 15)
        )
        confidence = round(min(confidence, 95.0), 1)

        if confidence < 55:
            return _hold(reasons + [f"JUAN: confidence {confidence:.0f}% too low"], conf=confidence)

        sig = Signal.BUY if direction == "LONG" else Signal.SELL
        reasons.append(f"JUAN entry={entry:.4g} SL={sl:.4g} TP1={tp1:.4g} TP2={tp2:.4g} conf={confidence:.0f}%")

        return StrategySignal(
            signal=sig,
            confidence=confidence,
            entry_price=entry,
            stop_loss=sl,
            take_profit=tp1,
            risk_reward_ratio=round(rr, 2),
            reasons=reasons,
            metadata={**meta, "tp2": round(tp2, 5), "fib_618": round(fib["fib_618"], 5),
                      "fib_786": round(fib["fib_786"], 5), "session": "london_ny"},
        )
