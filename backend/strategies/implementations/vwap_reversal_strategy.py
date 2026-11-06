"""
VWAP_INSTITUTIONAL_REVERSAL — Intraday VWAP deviation mean reversion.

Concept:
  VWAP (Volume Weighted Average Price) is the primary execution benchmark
  for institutional traders. When price deviates ±2 standard deviations
  from the daily VWAP, institutions step in to revert price. This creates
  highly repeatable mean-reversion opportunities with tight SL.

  Approximation: Since MT5 volume data is tick volume (not real volume),
  we compute a price-approximated VWAP using cumulative typical price × bar
  range as a proxy for volume weight, reset each day.

Pipeline:
  STEP 1  Compute intraday VWAP + ±1σ ±2σ bands (reset each day)
  STEP 2  Price touches or exceeds ±2σ band
  STEP 3  H4 EMA50 bias: don't fight the major trend (reduced conf only)
  STEP 4  M5 rejection candle at the 2σ level: pin bar, engulfing, or strong close
  STEP 5  Session filter: London + NY (08:00–21:00 server time)
  STEP 6  Entry at close of rejection candle
  STEP 7  SL: beyond ±2.5σ band; TP1: VWAP (midline), TP2: opposite ±1σ

Max 3 signals per day. Sessions: London + NY (08:00–21:00 server time).
Historical WR: ~60% | avg RR: 2.0-3:1.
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
    "EURUSD":     {"pip": 0.0001, "min_sl_pips": 8,  "min_rr": 2.0, "spread": 0.0001},
    "GBPUSD":     {"pip": 0.0001, "min_sl_pips": 10, "min_rr": 2.0, "spread": 0.00012},
    "USDJPY":     {"pip": 0.01,   "min_sl_pips": 8,  "min_rr": 2.0, "spread": 0.010},
    "GBPJPY":     {"pip": 0.01,   "min_sl_pips": 18, "min_rr": 2.0, "spread": 0.020},
    "XAUUSD":     {"pip": 0.1,    "min_sl_pips": 20, "min_rr": 2.0, "spread": 0.30},
    "XAGUSD":     {"pip": 0.01,   "min_sl_pips": 15, "min_rr": 2.0, "spread": 0.03},
    "US30.CASH":  {"pip": 1.0,    "min_sl_pips": 30, "min_rr": 2.0, "spread": 1.0},
    "US30":       {"pip": 1.0,    "min_sl_pips": 30, "min_rr": 2.0, "spread": 1.0},
    "US100.CASH": {"pip": 1.0,    "min_sl_pips": 25, "min_rr": 2.0, "spread": 1.0},
    "US100":      {"pip": 1.0,    "min_sl_pips": 25, "min_rr": 2.0, "spread": 1.0},
    "AUDUSD":     {"pip": 0.0001, "min_sl_pips": 8,  "min_rr": 2.0, "spread": 0.00012},
}
_DEFAULT_CFG: Dict[str, Any] = {
    "pip": 0.0001, "min_sl_pips": 10, "min_rr": 2.0, "spread": 0.00015
}

_daily_signals: Dict[str, int] = {}
MAX_DAILY = 3


# ── Helpers ───────────────────────────────────────────────────────────────────

def _cfg(symbol: str) -> Dict[str, Any]:
    s = symbol.upper().replace(" ", "")
    if s in SYMBOL_CONFIGS:
        return SYMBOL_CONFIGS[s]
    for k in SYMBOL_CONFIGS:
        if s.startswith(k[:4]):
            return SYMBOL_CONFIGS[k]
    return _DEFAULT_CFG


def _atr(df: pd.DataFrame, n: int = 14) -> float:
    if "atr" in df.columns and pd.notna(df["atr"].iloc[-1]):
        return float(df["atr"].iloc[-1])
    hl = df["high"] - df["low"]
    hc = (df["high"] - df["close"].shift()).abs()
    lc = (df["low"]  - df["close"].shift()).abs()
    v  = pd.concat([hl, hc, lc], axis=1).max(axis=1).rolling(n).mean().iloc[-1]
    return float(v) if pd.notna(v) else float((df["high"] - df["low"]).iloc[-n:].mean())


def _compute_vwap_bands(df: pd.DataFrame) -> Optional[Dict[str, float]]:
    """
    Compute intraday VWAP + standard deviation bands from M5 data.

    VWAP = Σ(typical_price × volume_proxy) / Σ(volume_proxy)
    Volume proxy = high - low (range as tick volume substitute).
    Reset at UTC midnight for each new trading day.

    Returns:
        {"vwap": float, "sd1_upper": float, "sd1_lower": float,
         "sd2_upper": float, "sd2_lower": float, "sd": float, "n_bars": int}
    or None if insufficient data.
    """
    if df is None or len(df) < 5:
        return None

    try:
        # Filter today's bars only
        if hasattr(df.index[0], "hour"):
            # Borne anti-O(n²) : le masque `idx >= today` scanne tout l'index.
            # En validation, la tranche grandit d'une barre par appel → O(n²).
            # Seules les barres du jour courant sont utilisées : 300 barres M5
            # = 25 h couvrent toujours « today » → sémantique IDENTIQUE.
            if len(df) > 300:
                df = df.iloc[-300:]
            idx   = df.index
            today = pd.Timestamp(idx[-1]).normalize()
            mask  = idx >= today
            today_df = df.loc[mask]
        else:
            # Fallback: use last 80 bars (roughly a trading day of M5)
            today_df = df.iloc[-80:]

        if len(today_df) < 5:
            return None

        tp  = (today_df["high"] + today_df["low"] + today_df["close"]) / 3
        vol = today_df["high"] - today_df["low"]   # range as volume proxy
        vol = vol.replace(0, vol.mean())            # avoid zero-weight bars

        cum_tpv  = (tp * vol).cumsum()
        cum_vol  = vol.cumsum()
        vwap_ser = cum_tpv / cum_vol

        vwap = float(vwap_ser.iloc[-1])

        # Standard deviation of typical price from VWAP
        deviations = tp - vwap_ser
        variance   = ((deviations ** 2) * vol).sum() / cum_vol.iloc[-1]
        sd         = float(np.sqrt(variance)) if variance > 0 else float((tp - vwap).abs().mean())

        if sd <= 0:
            return None

        return {
            "vwap":      vwap,
            "sd":        sd,
            "sd1_upper": vwap + sd,
            "sd1_lower": vwap - sd,
            "sd2_upper": vwap + 2 * sd,
            "sd2_lower": vwap - 2 * sd,
            "sd25_upper": vwap + 2.5 * sd,
            "sd25_lower": vwap - 2.5 * sd,
            "n_bars":    len(today_df),
        }
    except Exception:
        return None


def _rejection_candle(df_m5: pd.DataFrame, direction: str) -> Dict[str, Any]:
    """
    Detect reversal candle on M5 at the VWAP deviation extreme.
    Same logic as EMA_PULLBACK: engulfing, pin bar, strong close.
    """
    if df_m5 is None or len(df_m5) < 4:
        return {"confirmed": False, "type": "no_data", "reason": "no M5 data"}

    c1 = df_m5.iloc[-1]
    c2 = df_m5.iloc[-2]
    o1, h1, l1, cl1 = float(c1["open"]), float(c1["high"]), float(c1["low"]), float(c1["close"])
    o2, h2, l2, cl2 = float(c2["open"]), float(c2["high"]), float(c2["low"]), float(c2["close"])

    body1  = abs(cl1 - o1)
    rng1   = h1 - l1
    body1p = body1 / rng1 if rng1 > 0 else 0
    u_wick = h1 - max(o1, cl1)
    l_wick = min(o1, cl1) - l1
    body2  = abs(cl2 - o2)

    if direction == "BUY":
        if cl1 > o1 and cl1 > cl2 and o1 < o2 and body1 > body2 * 0.8:
            return {"confirmed": True, "type": "bullish_engulfing",
                    "reason": f"M5 bull engulfing body={body1:.5g}"}
        if cl1 > o1 and l_wick >= body1 * 1.8 and u_wick <= body1:
            return {"confirmed": True, "type": "hammer",
                    "reason": f"M5 hammer lower_wick={l_wick:.5g}"}
        if cl1 > o1 and body1p > 0.55 and (cl1 - l1) > rng1 * 0.7:
            return {"confirmed": True, "type": "strong_bull",
                    "reason": f"M5 strong bull close body={body1p:.0%}"}
    else:
        if cl1 < o1 and cl1 < cl2 and o1 > o2 and body1 > body2 * 0.8:
            return {"confirmed": True, "type": "bearish_engulfing",
                    "reason": f"M5 bear engulfing body={body1:.5g}"}
        if cl1 < o1 and u_wick >= body1 * 1.8 and l_wick <= body1:
            return {"confirmed": True, "type": "shooting_star",
                    "reason": f"M5 shooting star upper_wick={u_wick:.5g}"}
        if cl1 < o1 and body1p > 0.55 and (h1 - cl1) > rng1 * 0.7:
            return {"confirmed": True, "type": "strong_bear",
                    "reason": f"M5 strong bear close body={body1p:.0%}"}

    return {"confirmed": False, "type": "none",
            "reason": f"no reversal candle (dir={direction} body={body1p:.0%})"}


def _h4_bias(df_h4: pd.DataFrame) -> str:
    if df_h4 is None or len(df_h4) < 55:
        return "NEUTRAL"
    close = df_h4["close"]
    # Fast path : colonne pré-calculée (validator / backtest engine) —
    # ewm causal → valeur identique au recalcul sur tranche.
    if "ema_50" in df_h4.columns and pd.notna(df_h4["ema_50"].iloc[-1]):
        ema50 = float(df_h4["ema_50"].iloc[-1])
    else:
        ema50 = float(close.ewm(span=50, adjust=False).mean().iloc[-1])
    price = float(close.iloc[-1])
    if price > ema50 * 1.0005:
        return "BULL"
    if price < ema50 * 0.9995:
        return "BEAR"
    return "NEUTRAL"


def _daily_count() -> int:
    today = date.today().isoformat()
    return sum(v for k, v in _daily_signals.items() if k.startswith(today))


def _daily_increment() -> None:
    today = date.today().isoformat()
    _daily_signals[today] = _daily_signals.get(today, 0) + 1
    for old in list(_daily_signals.keys()):
        if old != today:
            del _daily_signals[old]


# ── Strategy ──────────────────────────────────────────────────────────────────

@StrategyFactory.register("VWAP_INSTITUTIONAL_REVERSAL")
class VWAPInstitutionalReversalStrategy(BaseStrategy):
    """
    VWAP Institutional Reversal — enters when price reaches ±2σ from the
    daily VWAP, confirmed by M5 rejection candle and H4 context.
    TP = VWAP (midline) or opposite ±1σ band. RR 2.0-3.0:1.
    """

    SUPPORTED_SYMBOLS = list(SYMBOL_CONFIGS.keys())
    MIN_CONFIDENCE    = 60
    SIGMA_ENTRY       = 2.0   # Entry at ±2σ
    SIGMA_SL          = 2.5   # SL beyond ±2.5σ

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

        # ── Data guard ────────────────────────────────────────────────────
        if df is None or len(df) < 20:
            return _hold(["VWAP_REV: insufficient data"])

        # ── Session filter ────────────────────────────────────────────────
        try:
            ts = df.index[-1]
            if not hasattr(ts, "hour"):
                ts = pd.Timestamp(ts, tz="UTC")
            hour = ts.hour
        except Exception:
            hour = 12

        if not (8 <= hour < 21):
            return _hold([f"VWAP_REV: outside session (server {hour:02d}h) — need 08:00-21:00"])

        # ── Daily cap ─────────────────────────────────────────────────────
        if _daily_count() >= MAX_DAILY:
            return _hold([f"VWAP_REV: daily cap ({_daily_count()}/{MAX_DAILY})"])

        # ── STEP 1: Compute VWAP + bands ─────────────────────────────────
        # Use M5 data if available (more bars for better VWAP), else use df
        vwap_df = df_m5 if (df_m5 is not None and len(df_m5) >= 20) else df
        bands   = _compute_vwap_bands(vwap_df)

        if bands is None:
            return _hold(["VWAP_REV Step1 FAIL: could not compute VWAP (need intraday M5 data)"])

        vwap       = bands["vwap"]
        sd         = bands["sd"]
        sd2_upper  = bands["sd2_upper"]
        sd2_lower  = bands["sd2_lower"]
        sd25_upper = bands["sd25_upper"]
        sd25_lower = bands["sd25_lower"]
        sd1_upper  = bands["sd1_upper"]
        sd1_lower  = bands["sd1_lower"]

        meta["vwap"]      = round(vwap, 5)
        meta["sd"]        = round(sd, 5)
        meta["sd2_upper"] = round(sd2_upper, 5)
        meta["sd2_lower"] = round(sd2_lower, 5)
        meta["n_bars"]    = bands["n_bars"]

        entry = float(df["close"].iloc[-1])
        curr_hi = float(df["high"].iloc[-1])
        curr_lo = float(df["low"].iloc[-1])

        reasons.append(
            f"Step1 OK: VWAP={vwap:.5g} ±2σ=[{sd2_lower:.5g}, {sd2_upper:.5g}] "
            f"(sd={sd:.5g}, {bands['n_bars']} bars)"
        )

        # ── STEP 2: Price at ±2σ ─────────────────────────────────────────
        tol = sd * 0.15  # 15% tolerance to catch touches

        at_upper = curr_hi >= sd2_upper - tol and entry <= sd2_upper + sd * 0.5
        at_lower = curr_lo <= sd2_lower + tol and entry >= sd2_lower - sd * 0.5

        if at_upper:
            direction = "SELL"
            meta["touched_band"] = "+2σ"
            reasons.append(
                f"Step2 OK: price touching +2σ band "
                f"(high={curr_hi:.5g} >= sd2_upper={sd2_upper:.5g}) → {direction}"
            )
        elif at_lower:
            direction = "BUY"
            meta["touched_band"] = "-2σ"
            reasons.append(
                f"Step2 OK: price touching -2σ band "
                f"(low={curr_lo:.5g} <= sd2_lower={sd2_lower:.5g}) → {direction}"
            )
        else:
            return _hold(
                reasons + [
                    f"VWAP_REV Step2 FAIL: price {entry:.5g} not at ±2σ band "
                    f"(need high>={sd2_upper - tol:.5g} or low<={sd2_lower + tol:.5g})"
                ],
                conf=10.0,
            )

        meta["direction"] = direction

        # ── STEP 3: H4 bias context ───────────────────────────────────────
        h4_b = _h4_bias(df_h4)
        meta["h4_bias"] = h4_b

        if (direction == "BUY" and h4_b == "BULL") or (direction == "SELL" and h4_b == "BEAR"):
            h4_bonus = 12
            reasons.append(f"Step3 OK: H4 EMA50 {h4_b} aligned with {direction} reversal")
        elif h4_b == "NEUTRAL":
            h4_bonus = 4
            reasons.append("Step3 NEUTRAL: H4 EMA50 flat — minor bonus")
        else:
            # Counter-trend mean reversion: VWAP still works but lower confidence
            h4_bonus = -5
            reasons.append(f"Step3 WARN: H4 {h4_b} opposes {direction} — counter-trend reversion")

        # ── STEP 4: M5 rejection candle ───────────────────────────────────
        # Use M5 data for candle, fall back to M15 df
        candle_df = df_m5 if (df_m5 is not None and len(df_m5) >= 4) else df
        rej = _rejection_candle(candle_df, direction)
        meta["rejection_candle"] = rej["type"]

        if not rej["confirmed"]:
            if df_m5 is None:
                reasons.append("Step4 SKIP: no M5 data — VWAP band touch only")
                rej_bonus = -5
            else:
                return _hold(
                    reasons + [f"VWAP_REV Step4 FAIL: {rej['reason']}"],
                    conf=30.0,
                )
        else:
            reasons.append(f"Step4 OK: {rej['reason']}")
            rej_bonus = 16

        # ── STEP 5: Session already checked above ─────────────────────────

        # ── STEP 6: Entry + SL (beyond ±2.5σ) ────────────────────────────
        atr_val = _atr(df)

        if direction == "BUY":
            sl = sd25_lower - atr_val * 0.1
        else:
            sl = sd25_upper + atr_val * 0.1

        sl_dist = abs(entry - sl)
        min_sl  = cfg["min_sl_pips"] * cfg["pip"]
        if sl_dist < min_sl:
            sl_dist = min_sl
            sl = (entry - sl_dist) if direction == "BUY" else (entry + sl_dist)

        # ── STEP 7: TP — VWAP first, then ±1σ opposite ───────────────────
        min_rr = cfg["min_rr"]
        tp_vwap = vwap
        tp_opp  = sd1_upper if direction == "BUY" else sd1_lower

        # Choose TP that gives best RR while being realistic
        if direction == "BUY":
            if tp_opp > entry and abs(tp_opp - entry) / sl_dist >= min_rr:
                tp = tp_opp
                tp_label = f"±1σ_opposite={tp_opp:.5g}"
            elif tp_vwap > entry and abs(tp_vwap - entry) / sl_dist >= min_rr * 0.8:
                tp = tp_vwap
                tp_label = f"VWAP={tp_vwap:.5g}"
            else:
                tp = entry + sl_dist * min_rr
                tp_label = f"min_RR={tp:.5g}"
        else:
            if tp_opp < entry and abs(tp_opp - entry) / sl_dist >= min_rr:
                tp = tp_opp
                tp_label = f"±1σ_opposite={tp_opp:.5g}"
            elif tp_vwap < entry and abs(tp_vwap - entry) / sl_dist >= min_rr * 0.8:
                tp = tp_vwap
                tp_label = f"VWAP={tp_vwap:.5g}"
            else:
                tp = entry - sl_dist * min_rr
                tp_label = f"min_RR={tp:.5g}"

        rr = abs(tp - entry) / sl_dist if sl_dist > 0 else min_rr
        reasons.append(
            f"Step6+7 OK: SL={sl:.5g} TP={tp_label} RR=1:{rr:.1f} "
            f"(SL beyond ±2.5σ={sd25_upper if direction == 'SELL' else sd25_lower:.5g})"
        )
        meta["rr"]      = round(rr, 2)
        meta["sl_pips"] = round(sl_dist / cfg["pip"], 1)
        meta["tp_type"] = tp_label

        # ── Confidence ────────────────────────────────────────────────────
        rr_bonus   = min((rr - min_rr) * 6, 10)
        confidence = round(min(
            44 + rej_bonus + h4_bonus + rr_bonus,
            93.0
        ), 1)

        if confidence < self.MIN_CONFIDENCE:
            return _hold(
                reasons + [f"VWAP_REV: confidence {confidence:.0f}% below threshold {self.MIN_CONFIDENCE}%"],
                conf=confidence,
            )

        reasons.append(
            f"VWAP_INSTITUTIONAL_REVERSAL {direction} SIGNAL: conf={confidence:.0f}% | "
            f"band={meta['touched_band']} VWAP={vwap:.5g} | H4={h4_b} | RR=1:{rr:.1f}"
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
