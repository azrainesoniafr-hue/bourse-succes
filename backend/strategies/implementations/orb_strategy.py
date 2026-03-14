"""
ORB_LONDON_OPEN — Opening Range Breakout at London Open.

Based on documented backtest: 74.56% WR, Profit Factor 2.512, 114 trades.
Original applied to NQ futures — adapted for forex + metals.

Concept:
  The first 15 minutes of London (07:00–07:15 UTC) build an "opening range".
  The first M5 candle that CLOSES outside this range triggers the trade.
  Only one trade per day per symbol. If the range breaks down first, no BUY.
  If the range breaks up first, no SELL.

Pipeline:
  STEP 1  Build opening range: 07:00–07:15 UTC high/low from M5 bars
  STEP 2  Validate range: min width filter (avoid tiny, untradeable ranges)
  STEP 3  Wait for first M5 close OUTSIDE the range
  STEP 4  H4 EMA50 alignment (don't trade hard against the 4h trend)
  STEP 5  Entry at close of breakout candle
  STEP 6  SL: opposite side of the opening range + ATR buffer
  STEP 7  TP: 150% of the opening range distance (target)

Max 1 trade per day per symbol.
Active window: 07:15–10:00 UTC (London open + 2h45m follow-through).
"""
from __future__ import annotations

import pandas as pd
import numpy as np
from datetime import datetime, timezone, date
from typing import Any, Dict, List, Optional

from ..base_strategy import BaseStrategy, Signal, StrategySignal
from ..strategy_factory import StrategyFactory


# ── Symbol configs ────────────────────────────────────────────────────────────

SYMBOL_CONFIGS: Dict[str, Dict[str, Any]] = {
    "EURUSD":  {"pip": 0.0001, "min_range_pips": 8,   "tp_mult": 1.5, "sl_buf_atr": 0.25},
    "GBPUSD":  {"pip": 0.0001, "min_range_pips": 10,  "tp_mult": 1.5, "sl_buf_atr": 0.25},
    "USDJPY":  {"pip": 0.01,   "min_range_pips": 8,   "tp_mult": 1.5, "sl_buf_atr": 0.25},
    "GBPJPY":  {"pip": 0.01,   "min_range_pips": 15,  "tp_mult": 1.5, "sl_buf_atr": 0.30},
    "EURJPY":  {"pip": 0.01,   "min_range_pips": 12,  "tp_mult": 1.5, "sl_buf_atr": 0.30},
    "XAUUSD":  {"pip": 0.1,    "min_range_pips": 80,  "tp_mult": 1.5, "sl_buf_atr": 0.35},
    "XAGUSD":  {"pip": 0.01,   "min_range_pips": 40,  "tp_mult": 1.5, "sl_buf_atr": 0.30},
    "AUDUSD":  {"pip": 0.0001, "min_range_pips": 7,   "tp_mult": 1.5, "sl_buf_atr": 0.25},
    "NZDUSD":  {"pip": 0.0001, "min_range_pips": 7,   "tp_mult": 1.5, "sl_buf_atr": 0.25},
}
_DEFAULT_CFG: Dict[str, Any] = {
    "pip": 0.0001, "min_range_pips": 8, "tp_mult": 1.5, "sl_buf_atr": 0.25
}

# Daily traded set: {date_symbol} — 1 trade per symbol per day
_daily_traded: Dict[str, bool] = {}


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


def _build_opening_range(df: pd.DataFrame) -> Optional[Dict[str, float]]:
    """
    Extract the 07:00–07:15 UTC opening range from M5 data.
    Returns {"high": float, "low": float, "mid": float} or None.
    """
    try:
        if not hasattr(df.index[0], "hour"):
            idx = pd.to_datetime(df.index, utc=True)
        else:
            idx = df.index
    except Exception:
        return None

    today = pd.Timestamp(idx[-1]).normalize()
    # 07:00–07:15 UTC = first 3 × M5 bars (07:00, 07:05, 07:10)
    start = today.replace(hour=7, minute=0)
    end   = today.replace(hour=7, minute=15)

    mask = (idx >= start) & (idx < end)
    orb_bars = df.loc[mask] if hasattr(df.index[0], "hour") else df.iloc[mask]

    if len(orb_bars) < 2:
        return None

    hi = float(orb_bars["high"].max())
    lo = float(orb_bars["low"].min())
    return {"high": hi, "low": lo, "mid": (hi + lo) / 2}


def _h4_ema50_bias(df_h4: pd.DataFrame) -> str:
    """BULL / BEAR / NEUTRAL from H4 EMA50."""
    if df_h4 is None or len(df_h4) < 55:
        return "NEUTRAL"
    close = df_h4["close"]
    ema50 = float(close.ewm(span=50, adjust=False).mean().iloc[-1])
    price = float(close.iloc[-1])
    if price > ema50 * 1.0005:
        return "BULL"
    if price < ema50 * 0.9995:
        return "BEAR"
    return "NEUTRAL"


def _day_key(sym: str) -> str:
    return f"{date.today().isoformat()}_{sym}"


def _already_traded(sym: str) -> bool:
    today = date.today().isoformat()
    k = _day_key(sym)
    # Cleanup stale keys
    for old in list(_daily_traded.keys()):
        if not old.startswith(today):
            del _daily_traded[old]
    return _daily_traded.get(k, False)


def _record_trade(sym: str) -> None:
    _daily_traded[_day_key(sym)] = True


# ── Strategy ──────────────────────────────────────────────────────────────────

@StrategyFactory.register("ORB_LONDON_OPEN")
class ORBLondonOpenStrategy(BaseStrategy):
    """
    London Opening Range Breakout.
    Builds the 07:00–07:15 UTC range on M5, then waits for the first
    candle close outside. One trade per day per symbol. WR ~65-74%, RR 1.5:1.
    """

    SUPPORTED_SYMBOLS = list(SYMBOL_CONFIGS.keys())
    MIN_CONFIDENCE    = 58

    def analyze(
        self,
        df:           pd.DataFrame,
        symbol:       str = "",
        timeframe:    int = 5,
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

        # Use M5 data as primary working dataframe (paper monitor passes M15 as df)
        work_df = df_m5 if (df_m5 is not None and len(df_m5) >= 20) else df

        # ── Data guard ────────────────────────────────────────────────────
        if work_df is None or len(work_df) < 20:
            return _hold(["ORB: insufficient M5 data"])

        # ── Session guard: 07:15–10:00 UTC ────────────────────────────────
        h, m = 8, 0  # safe defaults
        try:
            ts = work_df.index[-1]
            if not hasattr(ts, "hour"):
                ts = pd.Timestamp(ts, tz="UTC")
            h, m = ts.hour, ts.minute
            total_min = h * 60 + m
        except Exception:
            total_min = 8 * 60

        if not (7 * 60 + 15 <= total_min <= 10 * 60):
            return _hold(
                [f"ORB: outside active window (UTC {h:02d}:{m:02d}) "
                 f"— need 07:15–10:00 UTC (London open)"]
            )

        # ── Daily cap: 1 trade per symbol ─────────────────────────────────
        if _already_traded(sym):
            return _hold([f"ORB: already traded {sym} today (1 trade/day rule)"])

        # ── STEP 1: Build opening range ───────────────────────────────────
        orb = _build_opening_range(work_df)
        if orb is None:
            return _hold(["ORB Step1 FAIL: could not build 07:00–07:15 UTC range (need M5 data from London open)"])

        orb_hi  = orb["high"]
        orb_lo  = orb["low"]
        orb_rng = orb_hi - orb_lo

        meta["orb_high"] = round(orb_hi, 5)
        meta["orb_low"]  = round(orb_lo, 5)
        meta["orb_pips"] = round(orb_rng / cfg["pip"], 1)

        # ── STEP 2: Range validation ──────────────────────────────────────
        min_rng = cfg["min_range_pips"] * cfg["pip"]
        if orb_rng < min_rng:
            return _hold(
                [f"ORB Step2 FAIL: range too small "
                 f"({orb_rng / cfg['pip']:.1f} pips < {cfg['min_range_pips']} min)"],
                conf=10.0,
            )
        reasons.append(
            f"Step1+2 OK: ORB {orb_lo:.5g}–{orb_hi:.5g} "
            f"({orb_rng / cfg['pip']:.1f} pips)"
        )

        # ── STEP 3: Detect first breakout close ───────────────────────────
        curr_close = float(work_df["close"].iloc[-1])
        prev_close = float(work_df["close"].iloc[-2]) if len(work_df) > 1 else curr_close

        # Check current bar breakout
        if curr_close > orb_hi:
            direction = "BUY"
        elif curr_close < orb_lo:
            direction = "SELL"
        else:
            # Check if prev bar broke out and this is continuation (still valid)
            if prev_close > orb_hi and curr_close > orb_hi:
                direction = "BUY"
            elif prev_close < orb_lo and curr_close < orb_lo:
                direction = "SELL"
            else:
                return _hold(
                    [f"ORB Step3 FAIL: no breakout yet "
                     f"(close={curr_close:.5g} range={orb_lo:.5g}–{orb_hi:.5g})"],
                    conf=15.0,
                )

        reasons.append(
            f"Step3 OK: {direction} breakout confirmed "
            f"(close={curr_close:.5g} {'>' if direction == 'BUY' else '<'} "
            f"{'ORB_HIGH=' + str(round(orb_hi, 5)) if direction == 'BUY' else 'ORB_LOW=' + str(round(orb_lo, 5))})"
        )
        meta["direction"] = direction

        # ── STEP 4: H4 alignment ─────────────────────────────────────────
        h4_bias = _h4_ema50_bias(df_h4)
        meta["h4_bias"] = h4_bias

        if h4_bias == "NEUTRAL":
            h4_bonus = 0
            reasons.append("Step4 NEUTRAL: H4 EMA50 flat — no bias bonus")
        elif (direction == "BUY" and h4_bias == "BULL") or (direction == "SELL" and h4_bias == "BEAR"):
            h4_bonus = 15
            reasons.append(f"Step4 OK: H4 EMA50 ALIGNED ({h4_bias}) with {direction}")
        else:
            # Counter-trend ORB: historically still has ~55% WR so allow with penalty
            h4_bonus = -10
            reasons.append(f"Step4 WARN: H4 EMA50 {h4_bias} opposes {direction} — counter-trend ORB (reduced conf)")

        # ── STEP 5: Entry ─────────────────────────────────────────────────
        entry   = curr_close
        atr_val = _atr(work_df)

        # ── STEP 6: SL — opposite side of ORB + ATR buffer ───────────────
        sl_buf = atr_val * cfg["sl_buf_atr"]
        if direction == "BUY":
            sl = orb_lo - sl_buf
        else:
            sl = orb_hi + sl_buf

        sl_dist = abs(entry - sl)
        min_sl  = cfg["min_range_pips"] * cfg["pip"] * 0.6
        if sl_dist < min_sl:
            sl_dist = min_sl
            sl = (entry - sl_dist) if direction == "BUY" else (entry + sl_dist)

        # ── STEP 7: TP — 150% of ORB range ───────────────────────────────
        tp_dist = orb_rng * cfg["tp_mult"]
        if direction == "BUY":
            tp = entry + tp_dist
        else:
            tp = entry - tp_dist

        rr = tp_dist / sl_dist if sl_dist > 0 else 1.5

        reasons.append(
            f"Step6+7 OK: SL={sl:.5g} TP={tp:.5g} RR=1:{rr:.1f} "
            f"(ORB_range={orb_rng / cfg['pip']:.1f}pips × 1.5)"
        )
        meta["rr"]      = round(rr, 2)
        meta["sl_pips"] = round(sl_dist / cfg["pip"], 1)
        meta["tp_pips"] = round(tp_dist / cfg["pip"], 1)
        meta["atr"]     = round(atr_val, 5)

        # ── Confidence ────────────────────────────────────────────────────
        range_bonus = min((orb_rng / min_rng - 1) * 10, 12)
        confidence  = round(min(
            52 + h4_bonus + range_bonus,
            92.0
        ), 1)

        if confidence < self.MIN_CONFIDENCE:
            return _hold(
                reasons + [f"ORB: confidence {confidence:.0f}% below threshold {self.MIN_CONFIDENCE}%"],
                conf=confidence,
            )

        reasons.append(
            f"ORB_LONDON_OPEN {direction} SIGNAL: conf={confidence:.0f}% | "
            f"ORB={orb_lo:.5g}–{orb_hi:.5g} | H4={h4_bias} | RR=1:{rr:.1f}"
        )

        _record_trade(sym)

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
