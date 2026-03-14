"""
VOLATILITY_REGIME_FILTER — ATR-based volatility regime detector.

Standalone utility used by:
  • paper_monitor._calc_volume  (automatic position size adjustment)
  • GAMMA_SCALPING strategy     (regime gate)
  • Any strategy that imports it directly

Logic (ATR 14-period on H4 data):
  ratio = ATR_current / ATR_100bar_mean

  ratio > 1.5  → HIGH_VOL  → multiplier = 0.50  (reduce position 50%)
  ratio < 0.70 → LOW_VOL   → multiplier = 1.25  (increase position 25%)
  else         → NORMAL     → multiplier = 1.00

Returns:
  get_regime_multiplier(df_4h)  → float
  get_regime_label(df_4h)       → "HIGH_VOL" | "LOW_VOL" | "NORMAL_VOL"
  get_regime_info(df_4h)        → dict with full diagnostics
"""
from __future__ import annotations

import pandas as pd
from typing import Dict, Optional


# ── ATR helper (pure pandas, no external deps) ────────────────────────────────

def _atr_series(df: pd.DataFrame, n: int = 14) -> pd.Series:
    hl = df["high"] - df["low"]
    hc = (df["high"] - df["close"].shift()).abs()
    lc = (df["low"]  - df["close"].shift()).abs()
    return pd.concat([hl, hc, lc], axis=1).max(axis=1).rolling(n).mean()


# ── Public API ────────────────────────────────────────────────────────────────

def get_regime_multiplier(df_4h: Optional[pd.DataFrame]) -> float:
    """
    Returns a float multiplier to scale position size based on vol regime.

    Safe: returns 1.0 (neutral) on any error or missing data.
    """
    if df_4h is None or len(df_4h) < 20:
        return 1.0
    try:
        atr = _atr_series(df_4h)
        atr_current = float(atr.iloc[-1])
        if pd.isna(atr_current):
            return 1.0

        lookback    = min(100, len(atr.dropna()))
        atr_mean    = float(atr.dropna().iloc[-lookback:].mean())
        if atr_mean < 1e-10:
            return 1.0

        ratio = atr_current / atr_mean

        if ratio > 1.5:
            return 0.50   # High volatility → reduce exposure
        elif ratio < 0.70:
            return 1.25   # Low volatility → increase exposure
        else:
            return 1.00   # Normal regime
    except Exception:
        return 1.0


def get_regime_label(df_4h: Optional[pd.DataFrame]) -> str:
    """Human-readable label for the current ATR volatility regime."""
    m = get_regime_multiplier(df_4h)
    if m <= 0.5:
        return "HIGH_VOL"
    elif m >= 1.25:
        return "LOW_VOL"
    return "NORMAL_VOL"


def get_regime_info(df_4h: Optional[pd.DataFrame]) -> Dict:
    """
    Full diagnostic dict — useful for metadata / logging.

    Returns:
      {
        "label":      "NORMAL_VOL",
        "multiplier": 1.0,
        "atr_current": 0.00234,
        "atr_mean100": 0.00210,
        "ratio":       1.11,
      }
    """
    if df_4h is None or len(df_4h) < 20:
        return {"label": "UNKNOWN", "multiplier": 1.0, "atr_current": None,
                "atr_mean100": None, "ratio": None}
    try:
        atr         = _atr_series(df_4h)
        atr_current = float(atr.iloc[-1]) if pd.notna(atr.iloc[-1]) else None
        lookback    = min(100, len(atr.dropna()))
        atr_mean    = float(atr.dropna().iloc[-lookback:].mean()) if lookback > 0 else None

        ratio = (atr_current / atr_mean) if (atr_current and atr_mean and atr_mean > 1e-10) else None
        mult  = get_regime_multiplier(df_4h)

        return {
            "label":       get_regime_label(df_4h),
            "multiplier":  mult,
            "atr_current": round(atr_current, 6) if atr_current else None,
            "atr_mean100": round(atr_mean,    6) if atr_mean    else None,
            "ratio":       round(ratio,        3) if ratio       else None,
        }
    except Exception:
        return {"label": "ERROR", "multiplier": 1.0, "atr_current": None,
                "atr_mean100": None, "ratio": None}
