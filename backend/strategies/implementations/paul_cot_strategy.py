"""
PAUL_COT_FUNDAMENTAL — Macro Fundamental + Multi-TF Strategy.
Inspired by Paul ($500k+ total FTMO payout).

COT-Lite implementation (NO real CFTC/COT data — technical proxy only):
  Real Paul uses the Commitments of Traders report (non-commercials / large
  speculators) as his primary signal. This implementation approximates that
  bias using H4 price data only:
  - Net displacement: cumulative price change over ~5 weeks (25 H4 days)
  - Weekly RSI(14) from H4 (approx weekly = every 6 H4 bars)
  - MACD histogram on H4 weekly-equivalent
  NOTE: This is a purely technical approximation. No fundamental data is used.

Pipeline:
  STEP 1  Weekly-equivalent H4  → RSI(14) + MACD alignment + net displacement bias
  STEP 2  H4  → RSI divergence (price new H/L but RSI doesn't confirm)
  STEP 3  H1  → MACD cross in bias direction
  ENTRY   H4 candle close after divergence confirmed

TP system:
  TP1: 33% at 1:1.5
  TP2: 33% at 1:3
  TP3: 34% trailing SMA20 on H4

SL:  Last major swing H/L on H4
Risk: 0.75% per trade (conservative)
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from ..base_strategy import BaseStrategy, Signal, StrategySignal
from ..strategy_factory import StrategyFactory


# ─── Indicator helpers ────────────────────────────────────────────────────────

def _rsi(series: pd.Series, n: int) -> pd.Series:
    delta = series.diff()
    gain  = delta.where(delta > 0, 0.0).ewm(alpha=1 / n, adjust=False).mean()
    loss  = (-delta.where(delta < 0, 0.0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - (100 / (1 + gain / loss.replace(0, 1e-10)))


def _macd(series: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9
          ) -> Tuple[pd.Series, pd.Series, pd.Series]:
    ema_fast = series.ewm(span=fast, adjust=False).mean()
    ema_slow = series.ewm(span=slow, adjust=False).mean()
    macd_line = ema_fast - ema_slow
    signal_line = macd_line.ewm(span=signal, adjust=False).mean()
    histogram = macd_line - signal_line
    return macd_line, signal_line, histogram


def _sma(series: pd.Series, n: int) -> pd.Series:
    return series.rolling(n).mean()


def _atr(df: pd.DataFrame, n: int = 14) -> float:
    hl = df["high"] - df["low"]
    hc = (df["high"] - df["close"].shift()).abs()
    lc = (df["low"]  - df["close"].shift()).abs()
    v  = pd.concat([hl, hc, lc], axis=1).max(axis=1).rolling(n).mean().iloc[-1]
    return float(v) if pd.notna(v) else float(hl.iloc[-14:].mean())


def _swing_h_l(df: pd.DataFrame, lb: int = 5) -> Tuple[Optional[float], Optional[float]]:
    """Return last swing high and low."""
    highs, lows = [], []
    sub = df.iloc[-80:]
    for i in range(lb, len(sub) - lb):
        hi = sub["high"].iloc[i]
        lo = sub["low"].iloc[i]
        if all(hi >= sub["high"].iloc[i - j] for j in range(1, lb + 1)) and \
           all(hi >= sub["high"].iloc[i + j] for j in range(1, lb + 1)):
            highs.append(float(hi))
        if all(lo <= sub["low"].iloc[i - j] for j in range(1, lb + 1)) and \
           all(lo <= sub["low"].iloc[i + j] for j in range(1, lb + 1)):
            lows.append(float(lo))
    return (highs[-1] if highs else None, lows[-1] if lows else None)


def _rsi_divergence(df: pd.DataFrame, rsi_series: pd.Series, direction: str,
                    lookback: int = 30) -> bool:
    """
    Detect RSI divergence:
    BEARISH: price makes new high BUT RSI makes lower high → sell divergence
    BULLISH: price makes new low  BUT RSI makes higher low → buy divergence
    """
    sub_price = df["close"].iloc[-lookback:]
    sub_rsi   = rsi_series.iloc[-lookback:]
    if len(sub_price) < 10:
        return False

    half = len(sub_price) // 2
    if direction == "LONG":
        # Price makes new low, RSI does not
        price_lo_1 = sub_price.iloc[:half].min()
        price_lo_2 = sub_price.iloc[half:].min()
        rsi_lo_1   = sub_rsi.iloc[:half].min()
        rsi_lo_2   = sub_rsi.iloc[half:].min()
        return (price_lo_2 < price_lo_1) and (rsi_lo_2 > rsi_lo_1 + 2)
    else:
        price_hi_1 = sub_price.iloc[:half].max()
        price_hi_2 = sub_price.iloc[half:].max()
        rsi_hi_1   = sub_rsi.iloc[:half].max()
        rsi_hi_2   = sub_rsi.iloc[half:].max()
        return (price_hi_2 > price_hi_1) and (rsi_hi_2 < rsi_hi_1 - 2)


# ─── Strategy ─────────────────────────────────────────────────────────────────

@StrategyFactory.register("PAUL_COT_FUNDAMENTAL")
class PaulCOTStrategy(BaseStrategy):
    """
    COT-lite macro fundamental strategy.
    Weekly RSI + MACD bias → H4 RSI divergence → H1 MACD cross entry.
    """

    MAX_SIGNALS_PER_DAY = 2  # no cap of its own

    SUPPORTED_SYMBOLS = [
        "EURUSD", "GBPUSD", "USDJPY", "XAUUSD",
        "GBPJPY", "EURJPY", "AUDUSD", "NZDUSD", "XAGUSD",
    ]

    WEEKLY_BARS   = 6      # 6 H4 bars ≈ 1 trading day → ~33 data points from 200 bars
    MIN_CONFIDENCE = 55

    def analyze(
        self,
        df:           pd.DataFrame,
        symbol:       str = "",
        timeframe:    int = 15,
        index:        int = -1,
        indicators:   Optional[Dict] = None,
        df_h4:        Optional[pd.DataFrame] = None,
        df_h1:        Optional[pd.DataFrame] = None,
        current_time: Optional[datetime] = None,
        **kwargs,
    ) -> StrategySignal:

        def _hold(reasons: List[str], conf: float = 0.0) -> StrategySignal:
            return StrategySignal(signal=Signal.HOLD, confidence=conf,
                                  reasons=reasons, metadata={})

        reasons: List[str] = []
        meta:    Dict[str, Any] = {}

        h4 = df_h4 if df_h4 is not None and len(df_h4) >= 60 else df
        if len(h4) < 60:
            return _hold(["PAUL_COT: need 60+ H4 bars"])

        # ── STEP 1: Weekly-equivalent bias ────────────────────────────────
        # Resample to "weekly" using every 30 H4 bars
        weekly_close = h4["close"].iloc[:: self.WEEKLY_BARS].copy()
        if len(weekly_close) < 15:
            return _hold(["PAUL_COT Step1: insufficient history for weekly proxy"])

        w_rsi14   = _rsi(weekly_close, 14)
        _, _, w_macd_hist = _macd(weekly_close, fast=5, slow=13, signal=3)

        v_w_rsi   = float(w_rsi14.iloc[-1])
        v_w_macd  = float(w_macd_hist.iloc[-1])

        if pd.isna(v_w_rsi) or pd.isna(v_w_macd):
            return _hold(["PAUL_COT Step1: weekly indicators not ready"])

        # Net displacement over ~4 weeks (120 H4 bars ≈ 20 trading days)
        price_now    = float(h4["close"].iloc[-1])
        lookback_idx = min(120, len(h4) - 1)
        price_4w_ago = float(h4["close"].iloc[-lookback_idx])
        net_displacement = price_now - price_4w_ago

        # Bias logic
        cot_long  = net_displacement > 0 and v_w_rsi < 60 and v_w_macd > 0
        cot_short = net_displacement < 0 and v_w_rsi > 40 and v_w_macd < 0

        if not cot_long and not cot_short:
            return _hold(
                [
                    f"PAUL_COT Step1 FAIL: mixed signals — "
                    f"net_disp={net_displacement:.4g} RSI_W={v_w_rsi:.1f} MACD_H={v_w_macd:.5g}"
                ],
                conf=10,
            )

        direction = "LONG" if cot_long else "SHORT"
        meta["weekly_rsi"]           = round(v_w_rsi, 2)
        meta["weekly_macd_histogram"] = round(v_w_macd, 6)
        meta["net_displacement"]     = round(net_displacement, 5)
        meta["cot_proxy_displacement"] = round(net_displacement, 5)  # proxy — NOT real COT data

        reasons.append(
            f"Step1 OK: weekly proxy → {direction} | "
            f"RSI_W={v_w_rsi:.1f} MACD_H={v_w_macd:.5g} net={net_displacement:.4g}"
        )

        # ── STEP 2: H4 RSI divergence ─────────────────────────────────────
        h4_rsi = _rsi(h4["close"], 14)
        divergence = _rsi_divergence(h4, h4_rsi, direction, lookback=40)

        if not divergence:
            return _hold(
                reasons + [f"PAUL_COT Step2 FAIL: no H4 RSI divergence for {direction}"],
                conf=20,
            )

        v_h4_rsi = float(h4_rsi.iloc[-1])
        reasons.append(f"Step2 OK: H4 RSI divergence confirmed (RSI={v_h4_rsi:.1f})")
        meta["h4_rsi"] = round(v_h4_rsi, 2)

        # ── STEP 3: H1 MACD cross in bias direction ────────────────────────
        h1 = df_h1 if df_h1 is not None and len(df_h1) >= 30 else h4
        _, h1_sig_line, h1_hist = _macd(h1["close"])
        h1_cross = False
        if len(h1_hist) >= 3:
            h1_cross = (h1_hist.iloc[-1] > 0 and h1_hist.iloc[-2] <= 0) if direction == "LONG" \
                       else (h1_hist.iloc[-1] < 0 and h1_hist.iloc[-2] >= 0)
        if h1_cross:
            reasons.append(f"Step3 OK: H1 MACD cross → {direction}")
        else:
            reasons.append("Step3 PARTIAL: no H1 MACD cross yet")

        # ── Entry / SL / TP ────────────────────────────────────────────────
        entry = float(h4["close"].iloc[-1])
        atr_val = _atr(h4)
        swing_hi, swing_lo = _swing_h_l(h4, lb=5)

        if direction == "LONG":
            sl    = (swing_lo - atr_val * 0.3) if swing_lo else (entry - atr_val * 1.5)
        else:
            sl    = (swing_hi + atr_val * 0.3) if swing_hi else (entry + atr_val * 1.5)

        sl_dist = abs(entry - sl)
        if sl_dist < 1e-9:
            sl_dist = atr_val
            sl = (entry - sl_dist) if direction == "LONG" else (entry + sl_dist)

        tp1 = (entry + sl_dist * 1.5) if direction == "LONG" else (entry - sl_dist * 1.5)
        tp2 = (entry + sl_dist * 3.0) if direction == "LONG" else (entry - sl_dist * 3.0)
        tp3 = (entry + sl_dist * 4.5) if direction == "LONG" else (entry - sl_dist * 4.5)

        sma20_h4 = _sma(h4["close"], 20)
        meta["sma20_h4_trailing"] = round(float(sma20_h4.iloc[-1]), 5)

        rr = abs(tp1 - entry) / sl_dist

        confidence = (
            45
            + (20 if divergence else 0)
            + (15 if h1_cross else 5)
            + (10 if abs(v_w_rsi - 50) > 10 else 5)
            + min(rr * 5, 15)
        )
        confidence = round(min(confidence, 95.0), 1)

        # Garde-fou géométrie (audit P1) : le swing fractal H4 est âgé de ≥5
        # barres — en mouvement rapide, l'entrée (dernier close) peut avoir
        # dépassé swing_lo/swing_hi → SL du mauvais côté. Rejet explicite,
        # jamais d'inversion silencieuse des niveaux.
        if not BaseStrategy.is_geometry_valid(direction, entry, sl, tp1):
            return _hold(
                reasons + [
                    f"PAUL_COT: invalid geometry ({direction}) "
                    f"entry={entry:.5g} SL={sl:.5g} TP1={tp1:.5g} — rejected"
                ],
                conf=confidence,
            )

        if confidence < self.MIN_CONFIDENCE:
            return _hold(
                reasons + [f"PAUL_COT: confidence {confidence:.0f}% too low"],
                conf=confidence,
            )

        sig = Signal.BUY if direction == "LONG" else Signal.SELL
        reasons.append(
            f"PAUL_COT entry={entry:.4g} SL={sl:.4g} "
            f"TP1={tp1:.4g} TP2={tp2:.4g} conf={confidence:.0f}%"
        )

        return StrategySignal(
            signal=sig,
            confidence=confidence,
            entry_price=entry,
            stop_loss=sl,
            take_profit=tp1,
            risk_reward_ratio=round(rr, 2),
            reasons=reasons,
            metadata={
                **meta,
                "tp1": round(tp1, 5),
                "tp2": round(tp2, 5),
                "tp3": round(tp3, 5),
                "tp3_method": "trailing SMA20 H4",
                "h1_macd_cross": h1_cross,
            },
        )
