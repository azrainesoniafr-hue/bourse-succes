"""
BB_SQUEEZE_SCALPING — Volatility squeeze → expansion breakout scalp (XAUUSD only).

Bollinger Band squeeze-and-release strategy adapted from volatility expansion concepts.

Pipeline:
  STEP 1  H4   → Volatility regime check (VolRegimeFilter): skip in LOW_VOL
  STEP 2  M5   → Detect BB(20,2) squeeze: current width < 60% of 20-bar mean width
  STEP 3  M5   → Confirm expansion: latest width > previous width × 1.05
  STEP 4  M5   → Direction: price vs BB midline + RSI(14) filter
  STEP 5  H4   → Trend alignment bonus (EMA20 on H4)

Entry:  Current M5 close (market order)
SL:     ATR(14) × 0.5 (tight — momentum scalp)
TP:     ATR(14) × 1.5 → RR = 3.0
Risk:   0.5% per trade (account.risk_pct via paper engine)
Symbol: XAUUSD only
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional

from ..base_strategy import BaseStrategy, Signal, StrategySignal
from ..strategy_factory import StrategyFactory

try:
    from .volatility_regime_filter import get_regime_multiplier, get_regime_label
except ImportError:
    def get_regime_multiplier(df):  return 1.0  # type: ignore[misc]
    def get_regime_label(df):       return "NORMAL_VOL"  # type: ignore[misc]


# ── Indicator helpers ─────────────────────────────────────────────────────────

def _bollinger(
    close: pd.Series, n: int = 20, k: float = 2.0
) -> tuple[pd.Series, pd.Series, pd.Series]:
    mid   = close.rolling(n).mean()
    std   = close.rolling(n).std()
    return mid + k * std, mid, mid - k * std


def _rsi(series: pd.Series, n: int = 14) -> pd.Series:
    delta = series.diff()
    gain  = delta.where(delta > 0, 0.0).ewm(alpha=1 / n, adjust=False).mean()
    loss  = (-delta.where(delta < 0, 0.0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - (100 / (1 + gain / loss.replace(0, 1e-10)))


def _atr(df: pd.DataFrame, n: int = 14) -> float:
    hl  = df["high"] - df["low"]
    hc  = (df["high"] - df["close"].shift()).abs()
    lc  = (df["low"]  - df["close"].shift()).abs()
    v   = pd.concat([hl, hc, lc], axis=1).max(axis=1).rolling(n).mean().iloc[-1]
    return float(v) if pd.notna(v) else float((df["high"] - df["low"]).iloc[-n:].mean())


# ── Strategy ──────────────────────────────────────────────────────────────────

MAX_DAILY = 5  # per symbol
_daily_signals: Dict[str, int] = {}


@StrategyFactory.register("BB_SQUEEZE_SCALPING")
class BBSqueezeScalpingStrategy(BaseStrategy):
    """
    Bollinger Band squeeze → expansion breakout scalp for XAUUSD.

    Exploits volatility contraction/expansion cycles:
    enter when a volatility squeeze resolves and price breaks directionally.

    Key parameters:
      BB_PERIOD        = 20   (standard BB period)
      BB_STD           = 2.0
      SQUEEZE_LOOKBACK = 20   (bars to evaluate squeeze depth)
      SQUEEZE_RATIO    = 0.65 (BB width must be < 65% of mean → squeeze confirmed)
      EXPANSION_RATIO  = 1.04 (width expanding at least 4% vs last bar)
      SL_ATR_MULT      = 0.5
      TP_ATR_MULT      = 1.5  → RR = 3.0
    """

    SUPPORTED_SYMBOLS  = [
        "XAUUSD", "EURUSD", "GBPUSD", "USDJPY", "GBPJPY",
        "EURJPY", "AUDUSD", "NZDUSD", "XAGUSD",
        "US30.cash", "US100.cash",
    ]
    BB_PERIOD          = 20
    BB_STD             = 2.0
    SQUEEZE_LOOKBACK   = 20
    SQUEEZE_RATIO      = 0.65   # width < 65% of mean → squeeze
    EXPANSION_RATIO    = 1.04   # width growing ≥ 4% → expanding
    SL_ATR_MULT        = 0.5
    TP_ATR_MULT        = 1.5
    MIN_CONF           = 52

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
            return StrategySignal(
                signal=Signal.HOLD, confidence=conf, reasons=reasons, metadata={}
            )

        sym     = symbol or self.symbol
        reasons: List[str] = []

        # The cap of 5 a day existed only in the paper monitor: backtest and live went past it.
        bar = df.index[-1]
        day_key = f"{bar.date().isoformat() if hasattr(bar, 'date') else date.today().isoformat()}_{sym}"
        if _daily_signals.get(day_key, 0) >= MAX_DAILY:
            return _hold([f"BB_SQUEEZE: daily cap reached ({MAX_DAILY}/{MAX_DAILY}) for {sym}"])

        # ── Symbol validation ─────────────────────────────────────────────────
        sym_up = sym.upper()
        if not any(sym_up.startswith(s.upper()) or s.upper().startswith(sym_up[:4])
                   for s in self.SUPPORTED_SYMBOLS):
            return _hold([f"BB_SQUEEZE: unsupported symbol (got {sym})"])

        # ── STEP 1: Volatility regime (H4) ───────────────────────────────────
        regime_mult  = get_regime_multiplier(df_h4)
        regime_label = get_regime_label(df_h4)

        # Skip in low volatility — squeeze breakouts are weak / non-existent
        if regime_mult > 1.10:
            return _hold(
                [f"BB_SQUEEZE Step1 FAIL: {regime_label} (mult={regime_mult:.2f}) — no scalp edge in low vol"],
                conf=10,
            )
        reasons.append(f"BB_SQUEEZE Step1 OK: regime={regime_label} (mult={regime_mult:.2f})")

        # ── STEP 2: Select working timeframe (prefer M5) ─────────────────────
        work_df = (
            df_m5
            if df_m5 is not None and len(df_m5) >= self.BB_PERIOD + self.SQUEEZE_LOOKBACK + 5
            else df
        )

        if len(work_df) < self.BB_PERIOD + self.SQUEEZE_LOOKBACK + 5:
            return _hold(reasons + ["BB_SQUEEZE Step2 FAIL: insufficient candle data"])

        close      = work_df["close"]
        atr_val    = _atr(work_df)
        bb_up, bb_mid, bb_lo = _bollinger(close, self.BB_PERIOD, self.BB_STD)
        bb_width   = bb_up - bb_lo

        # ── STEP 2: BB squeeze detection ─────────────────────────────────────
        # Reference: width over [-(LOOKBACK+5) : -5] bars (exclude most recent for stability)
        ref_slice         = bb_width.iloc[-(self.SQUEEZE_LOOKBACK + 5) : -5]
        bb_width_mean     = float(ref_slice.mean()) if len(ref_slice) > 0 else float(bb_width.mean())
        current_width     = float(bb_width.iloc[-1])
        prev_widths       = bb_width.iloc[-(self.SQUEEZE_LOOKBACK + 1) : -1]
        min_width_recent  = float(prev_widths.min()) if len(prev_widths) > 0 else current_width

        was_squeezed = min_width_recent < bb_width_mean * self.SQUEEZE_RATIO

        if not was_squeezed:
            return _hold(
                reasons + [
                    f"BB_SQUEEZE Step2 FAIL: no BB squeeze "
                    f"(min_width={min_width_recent:.3f}, mean={bb_width_mean:.3f}, "
                    f"threshold={bb_width_mean * self.SQUEEZE_RATIO:.3f})"
                ],
                conf=20,
            )

        squeeze_depth = (bb_width_mean - min_width_recent) / (bb_width_mean + 1e-10)
        reasons.append(
            f"BB_SQUEEZE Step2 OK: squeeze detected "
            f"(depth={squeeze_depth:.1%}, min={min_width_recent:.3f}, mean={bb_width_mean:.3f})"
        )

        # ── STEP 3: Expansion confirmation ────────────────────────────────────
        prev_width   = float(prev_widths.iloc[-1]) if len(prev_widths) > 0 else 0.0
        is_expanding = current_width > prev_width * self.EXPANSION_RATIO

        if not is_expanding:
            return _hold(
                reasons + [
                    f"BB_SQUEEZE Step3 FAIL: BB not yet expanding "
                    f"(curr={current_width:.3f}, prev={prev_width:.3f})"
                ],
                conf=28,
            )

        reasons.append(
            f"BB_SQUEEZE Step3 OK: BB expanding "
            f"({prev_width:.3f} → {current_width:.3f})"
        )

        # ── STEP 4: Direction via price vs BB midline + RSI ───────────────────
        curr_close  = float(close.iloc[-1])
        bb_mid_val  = float(bb_mid.iloc[-1])
        bb_up_val   = float(bb_up.iloc[-1])
        bb_lo_val   = float(bb_lo.iloc[-1])
        rsi_series  = _rsi(close, 14)
        rsi_now     = float(rsi_series.iloc[-1])

        if curr_close >= bb_mid_val and rsi_now > 48:
            direction = "BUY"
            sl = curr_close - atr_val * self.SL_ATR_MULT
            tp = curr_close + atr_val * self.TP_ATR_MULT
            reasons.append(
                f"BB_SQUEEZE Step4 OK: LONG (price={curr_close:.2f} > mid={bb_mid_val:.2f}, RSI={rsi_now:.1f})"
            )
        elif curr_close < bb_mid_val and rsi_now < 52:
            direction = "SELL"
            sl = curr_close + atr_val * self.SL_ATR_MULT
            tp = curr_close - atr_val * self.TP_ATR_MULT
            reasons.append(
                f"BB_SQUEEZE Step4 OK: SHORT (price={curr_close:.2f} < mid={bb_mid_val:.2f}, RSI={rsi_now:.1f})"
            )
        else:
            return _hold(
                reasons + [
                    f"BB_SQUEEZE Step4 FAIL: ambiguous direction "
                    f"(price={curr_close:.2f} mid={bb_mid_val:.2f} RSI={rsi_now:.1f})"
                ],
                conf=32,
            )

        # ── STEP 5: H4 trend alignment (bonus confidence) ────────────────────
        h4_bonus = 0
        if df_h4 is not None and len(df_h4) >= 22:
            ema20_h4 = df_h4["close"].ewm(span=20, adjust=False).mean()
            h4_close = float(df_h4["close"].iloc[-1])
            h4_ema20 = float(ema20_h4.iloc[-1])
            aligned  = (direction == "BUY" and h4_close > h4_ema20) or \
                       (direction == "SELL" and h4_close < h4_ema20)
            if aligned:
                h4_bonus = 12
                reasons.append(
                    f"BB_SQUEEZE Step5 OK: H4 trend aligned "
                    f"(close={h4_close:.2f} EMA20={h4_ema20:.2f})"
                )
            else:
                reasons.append(
                    f"BB_SQUEEZE Step5 WARN: H4 trend diverges "
                    f"(close={h4_close:.2f} EMA20={h4_ema20:.2f})"
                )

        # ── Confidence ────────────────────────────────────────────────────────
        squeeze_bonus   = min(squeeze_depth * 40, 18)
        high_vol_bonus  = 8 if regime_mult <= 0.5 else 0

        confidence = round(
            min(
                40
                + squeeze_bonus
                + h4_bonus
                + high_vol_bonus
                + (5 if is_expanding else 0),
                92,
            ),
            1,
        )

        if confidence < self.MIN_CONF:
            return _hold(
                reasons + [f"BB_SQUEEZE: confidence {confidence:.0f}% below threshold"],
                conf=confidence,
            )

        rr = self.TP_ATR_MULT / self.SL_ATR_MULT  # 3.0
        _daily_signals[day_key] = _daily_signals.get(day_key, 0) + 1

        reasons.append(
            f"BB_SQUEEZE {direction}: entry={curr_close:.2f} SL={sl:.2f} "
            f"TP={tp:.2f} RR={rr:.1f} ATR={atr_val:.2f} conf={confidence:.0f}%"
        )

        return StrategySignal(
            signal=Signal.BUY if direction == "BUY" else Signal.SELL,
            confidence=confidence,
            entry_price=curr_close,
            stop_loss=sl,
            take_profit=tp,
            risk_reward_ratio=rr,
            reasons=reasons,
            metadata={
                "bb_width_current":  round(current_width, 4),
                "bb_width_mean":     round(bb_width_mean, 4),
                "bb_squeeze_depth":  round(squeeze_depth, 4),
                "bb_upper":          round(bb_up_val, 3),
                "bb_lower":          round(bb_lo_val, 3),
                "rsi":               round(rsi_now, 2),
                "atr":               round(atr_val, 3),
                "regime":            regime_label,
                "regime_multiplier": round(regime_mult, 2),
                "h4_alignment_bonus": h4_bonus,
            },
        )
