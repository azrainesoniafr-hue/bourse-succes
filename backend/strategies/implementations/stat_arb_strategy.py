"""
STATISTICAL_ARBITRAGE — Market-neutral basket correlation strategy.

Baskets:
  forex   = EURUSD, GBPUSD, AUDUSD, NZDUSD
  metals  = XAUUSD, XAGUSD
  indices = NAS100, US30

Logic:
  1. For each symbol in the basket, compute 20-period pct_change returns.
  2. Build a rolling z-score for each member vs the basket mean return.
  3. If the current symbol's z-score > +Z_ENTRY → overperformer → SELL (mean-revert).
     If z-score < -Z_ENTRY → underperformer → BUY (mean-revert).
  4. SL/TP sized with ATR×1.5 / ATR×3.0 (1:2 RR).

Operates in two modes:
  • Multi-symbol: basket DataFrames passed via df_basket kwarg (H1 preferred).
  • Single-symbol fallback: rolling z-score of the symbol's own return series.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from ..base_strategy import BaseStrategy, Signal, StrategySignal
from ..strategy_factory import StrategyFactory


# ── Basket definitions ────────────────────────────────────────────────────────

BASKETS: Dict[str, List[str]] = {
    "forex":   ["EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "USDJPY", "GBPJPY", "EURJPY"],
    "metals":  ["XAUUSD", "XAGUSD"],
    "indices": ["US100.cash", "US30.cash"],
}

# All symbols across all baskets
ALL_BASKET_SYMBOLS: List[str] = [s for members in BASKETS.values() for s in members]


# ── Helpers ───────────────────────────────────────────────────────────────────

def _atr(df: pd.DataFrame, n: int = 14) -> float:
    hl  = df["high"] - df["low"]
    hc  = (df["high"] - df["close"].shift()).abs()
    lc  = (df["low"]  - df["close"].shift()).abs()
    v   = pd.concat([hl, hc, lc], axis=1).max(axis=1).rolling(n).mean().iloc[-1]
    return float(v) if pd.notna(v) else float((df["high"] - df["low"]).iloc[-n:].mean())


def _compute_zscores(
    returns_dict: Dict[str, pd.Series],
    window: int = 20,
) -> Dict[str, float]:
    """
    Align all return series and compute each symbol's z-score
    relative to the basket mean return over the last `window` bars.
    """
    aligned = pd.DataFrame(returns_dict).dropna()
    if len(aligned) < window + 2:
        return {}

    basket_mean  = aligned.mean(axis=1)
    z_scores: Dict[str, float] = {}

    for col in aligned.columns:
        spread = aligned[col] - basket_mean
        rolling_mean = spread.rolling(60, min_periods=20).mean()
        rolling_std  = spread.rolling(60, min_periods=20).std().replace(0, np.nan)
        z_ser = (spread - rolling_mean) / rolling_std
        z_scores[col] = float(z_ser.iloc[-1]) if pd.notna(z_ser.iloc[-1]) else 0.0
    return z_scores


def _basket_for(symbol: str) -> Optional[str]:
    """Return the basket name that contains this symbol, or None."""
    sym_up = symbol.upper()
    for bname, members in BASKETS.items():
        for m in members:
            if sym_up == m or sym_up.startswith(m[:6]) or m.startswith(sym_up[:6]):
                return bname
    return None


# ── Strategy ──────────────────────────────────────────────────────────────────

@StrategyFactory.register("STATISTICAL_ARBITRAGE")
class StatisticalArbitrageStrategy(BaseStrategy):
    """
    Market-neutral mean-reversion strategy using rolling z-scores within
    correlated baskets (Forex majors, Metals, Indices).

    Signal when z-score > 2.0 → trade reversion back to basket mean.
    Uses H1 data (via df_h1 / df_basket kwargs) for stable return series.
    """

    MAX_SIGNALS_PER_DAY = 3  # no cap of its own

    SUPPORTED_SYMBOLS = ALL_BASKET_SYMBOLS

    Z_ENTRY      = 2.0    # z-score threshold to trigger a signal
    CORR_WINDOW  = 20     # rolling window for z-score calculation
    SL_ATR_MULT  = 1.5
    TP_ATR_MULT  = 3.0
    MIN_CONF     = 55

    def analyze(
        self,
        df:           pd.DataFrame,
        symbol:       str = "",
        timeframe:    int = 15,
        index:        int = -1,
        indicators:   Optional[Dict] = None,
        df_h1:        Optional[pd.DataFrame] = None,
        df_basket:    Optional[Dict[str, pd.DataFrame]] = None,
        current_time: Optional[datetime] = None,
        **kwargs,
    ) -> StrategySignal:

        def _hold(reasons: List[str], conf: float = 0.0) -> StrategySignal:
            return StrategySignal(
                signal=Signal.HOLD, confidence=conf, reasons=reasons, metadata={}
            )

        sym     = symbol or self.symbol
        reasons: List[str] = []

        # ── Find basket ───────────────────────────────────────────────────────
        basket_name = _basket_for(sym)
        if basket_name is None:
            return _hold([f"STAT_ARB: {sym} not in any configured basket"])

        basket_members = BASKETS[basket_name]
        reasons.append(f"STAT_ARB: {sym} in basket '{basket_name}' ({basket_members})")

        # Use H1 data for this symbol if available (better for cross-symbol comparison)
        primary_df = (
            df_h1
            if df_h1 is not None and len(df_h1) >= self.CORR_WINDOW + 5
            else df
        )

        # ── Mode 1: full basket comparison ───────────────────────────────────
        if df_basket and len(df_basket) >= 1:
            returns_dict: Dict[str, pd.Series] = {}

            # Add data from basket dict
            for s, d in df_basket.items():
                if d is not None and len(d) >= self.CORR_WINDOW + 5:
                    returns_dict[s] = d["close"].pct_change()

            # Add current symbol if not already there
            if sym not in returns_dict and len(primary_df) >= self.CORR_WINDOW + 5:
                returns_dict[sym] = primary_df["close"].pct_change()

            if len(returns_dict) < 2:
                return _hold(
                    reasons + [f"STAT_ARB: basket too small ({len(returns_dict)} symbol(s) with data)"],
                    conf=10,
                )

            z_scores = _compute_zscores(returns_dict, self.CORR_WINDOW)
            reasons.append(f"STAT_ARB: basket mode — {len(returns_dict)} symbol(s) loaded")

        # ── Mode 2: single-symbol rolling z-score ────────────────────────────
        else:
            if len(primary_df) < self.CORR_WINDOW + 8:
                return _hold(reasons + ["STAT_ARB: insufficient data for self-z-score"])

            returns = primary_df["close"].pct_change().iloc[-68:]
            rolling_mean = returns.rolling(60, min_periods=20).mean()
            rolling_std  = returns.rolling(60, min_periods=20).std().replace(0, np.nan)
            z_ser   = (returns - rolling_mean) / rolling_std
            z_scores = {sym: float(z_ser.iloc[-1]) if pd.notna(z_ser.iloc[-1]) else 0.0}
            reasons.append("STAT_ARB: single-symbol self-z-score mode")

        if sym not in z_scores:
            return _hold(reasons + [f"STAT_ARB: {sym} missing from z-score result"])

        z_now = z_scores[sym]
        basket_mean_abs_z = float(np.mean([abs(v) for v in z_scores.values()]))
        reasons.append(
            f"STAT_ARB: z({sym})={z_now:+.3f} | basket mean |z|={basket_mean_abs_z:.2f}"
        )

        # ── Signal gate ───────────────────────────────────────────────────────
        if abs(z_now) < self.Z_ENTRY:
            return _hold(
                reasons + [f"STAT_ARB: |z|={abs(z_now):.2f} < threshold {self.Z_ENTRY}"],
                conf=max(0, abs(z_now) / self.Z_ENTRY * 30),
            )

        # ── ATR-based SL/TP ───────────────────────────────────────────────────
        entry   = float(df["close"].iloc[-1])
        atr_val = _atr(primary_df)

        if z_now > 0:          # overperformer → SELL (expect mean reversion down)
            direction = "SELL"
            sl = entry + atr_val * self.SL_ATR_MULT
            tp = entry - atr_val * self.TP_ATR_MULT
        else:                  # underperformer → BUY (expect mean reversion up)
            direction = "BUY"
            sl = entry - atr_val * self.SL_ATR_MULT
            tp = entry + atr_val * self.TP_ATR_MULT

        # Best counterpart (opposite z extreme)
        other_z = {k: v for k, v in z_scores.items() if k != sym}
        if other_z:
            counterpart = (
                min(other_z, key=other_z.get) if z_now > 0
                else max(other_z, key=other_z.get)
            )
            reasons.append(
                f"STAT_ARB: best counterpart = {counterpart} "
                f"(z={other_z[counterpart]:+.3f})"
            )
        else:
            counterpart = "basket_mean"

        # ── Confidence ────────────────────────────────────────────────────────
        z_strength_bonus  = min(abs(z_now) * 12, 30)
        basket_conf_bonus = min(basket_mean_abs_z * 5, 10)
        multi_sym_bonus   = 5 if len(z_scores) >= 3 else 0

        confidence = round(
            min(40 + z_strength_bonus + basket_conf_bonus + multi_sym_bonus, 92), 1
        )

        if confidence < self.MIN_CONF:
            return _hold(
                reasons + [f"STAT_ARB: confidence {confidence:.0f}% below threshold"],
                conf=confidence,
            )

        rr = self.TP_ATR_MULT / self.SL_ATR_MULT  # 2.0

        reasons.append(
            f"STAT_ARB {direction}: z={z_now:+.3f} entry={entry:.5g} "
            f"SL={sl:.5g} TP={tp:.5g} RR={rr:.1f} conf={confidence:.0f}%"
        )

        return StrategySignal(
            signal=Signal.BUY if direction == "BUY" else Signal.SELL,
            confidence=confidence,
            entry_price=entry,
            stop_loss=sl,
            take_profit=tp,
            risk_reward_ratio=rr,
            reasons=reasons,
            metadata={
                "z_score":          round(z_now, 4),
                "basket_name":      basket_name,
                "counterpart":      counterpart,
                "basket_mean_abs_z": round(basket_mean_abs_z, 3),
                "all_z_scores":     {k: round(v, 4) for k, v in z_scores.items()},
                "atr":              round(atr_val, 5),
            },
        )
