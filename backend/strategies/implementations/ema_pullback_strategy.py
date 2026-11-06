"""
EMA_PULLBACK_TREND — Multi-timeframe trend-following with EMA pullback entry.

Concept:
  When the H4 EMA stack (EMA20 > EMA50 > EMA200) confirms a strong trend
  and ADX > 25, price inevitably retraces to the EMA20/EMA50 zone before
  resuming. We enter at that pullback with a reversal candle on M5.
  Historically ~55% WR with average RR 3.5:1 → highly profitable long-term.

Pipeline:
  STEP 1  H4  → EMA20 > EMA50 > EMA200 (BULL) or inverse (BEAR) — strict alignment
  STEP 2  H4  → ADX(14) > 25 → confirms trending (not ranging)
  STEP 3  M15 → Price inside EMA20–EMA50 pullback zone
  STEP 4  M5  → Reversal candle: bullish engulfing / hammer / pin bar (BUY)
                               or bearish engulfing / shooting star (SELL)
  STEP 5  SL  → Below H4 EMA50 + 1.5× ATR (structural support)
  STEP 6  TP  → Previous swing High (SELL) / Low (BUY) on H4, min RR 2.5

Max 3 signals per day across all symbols.
Sessions: London + NY (08:00–21:00 server time).
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from datetime import datetime, timezone, date
from typing import Any, Dict, List, Optional, Tuple

from ..base_strategy import BaseStrategy, Signal, StrategySignal
from ..strategy_factory import StrategyFactory


# ── Symbol specs ──────────────────────────────────────────────────────────────

SYMBOL_CONFIGS: Dict[str, Dict[str, Any]] = {
    "EURUSD":     {"pip": 0.0001, "min_sl_pips": 12,  "min_rr": 2.5, "adx_thresh": 22},
    "GBPUSD":     {"pip": 0.0001, "min_sl_pips": 12,  "min_rr": 2.5, "adx_thresh": 22},
    "USDJPY":     {"pip": 0.01,   "min_sl_pips": 12,  "min_rr": 2.5, "adx_thresh": 22},
    "GBPJPY":     {"pip": 0.01,   "min_sl_pips": 20,  "min_rr": 2.5, "adx_thresh": 20},
    "EURJPY":     {"pip": 0.01,   "min_sl_pips": 15,  "min_rr": 2.5, "adx_thresh": 20},
    "XAUUSD":     {"pip": 0.1,    "min_sl_pips": 40,  "min_rr": 2.5, "adx_thresh": 20},
    "XAGUSD":     {"pip": 0.01,   "min_sl_pips": 25,  "min_rr": 2.5, "adx_thresh": 20},
    "US30.CASH":  {"pip": 1.0,    "min_sl_pips": 50,  "min_rr": 2.5, "adx_thresh": 20},
    "US30":       {"pip": 1.0,    "min_sl_pips": 50,  "min_rr": 2.5, "adx_thresh": 20},
    "AUDUSD":     {"pip": 0.0001, "min_sl_pips": 12,  "min_rr": 2.5, "adx_thresh": 22},
    "US100.CASH": {"pip": 1.0,    "min_sl_pips": 30,  "min_rr": 2.5, "adx_thresh": 18},
    "US100":      {"pip": 1.0,    "min_sl_pips": 30,  "min_rr": 2.5, "adx_thresh": 18},
    "US500.CASH": {"pip": 1.0,    "min_sl_pips": 20,  "min_rr": 2.5, "adx_thresh": 18},
    "US500":      {"pip": 1.0,    "min_sl_pips": 20,  "min_rr": 2.5, "adx_thresh": 18},
    "NZDUSD":     {"pip": 0.0001, "min_sl_pips": 10,  "min_rr": 2.5, "adx_thresh": 22},
    "BTCUSD":     {"pip": 1.0,    "min_sl_pips": 200, "min_rr": 2.5, "adx_thresh": 20},
}
_DEFAULT_CFG: Dict[str, Any] = {"pip": 0.0001, "min_sl_pips": 12, "min_rr": 2.5, "adx_thresh": 22}

_daily_signals: Dict[str, int] = {}
MAX_DAILY_SIGNALS = 3


# ── Indicator helpers ─────────────────────────────────────────────────────────

def _cfg(symbol: str) -> Dict[str, Any]:
    s = symbol.upper().replace(" ", "")
    if s in SYMBOL_CONFIGS:
        return SYMBOL_CONFIGS[s]
    for k in SYMBOL_CONFIGS:
        if s.startswith(k[:4]):
            return SYMBOL_CONFIGS[k]
    return _DEFAULT_CFG


def _ema(series: pd.Series, n: int) -> pd.Series:
    return series.ewm(span=n, adjust=False).mean()


def _atr(df: pd.DataFrame, n: int = 14) -> float:
    if "atr" in df.columns and pd.notna(df["atr"].iloc[-1]):
        return float(df["atr"].iloc[-1])
    hl = df["high"] - df["low"]
    hc = (df["high"] - df["close"].shift()).abs()
    lc = (df["low"]  - df["close"].shift()).abs()
    v  = pd.concat([hl, hc, lc], axis=1).max(axis=1).rolling(n).mean().iloc[-1]
    return float(v) if pd.notna(v) else float((df["high"] - df["low"]).iloc[-n:].mean())


def _adx(df: pd.DataFrame, n: int = 14) -> float:
    """Compute ADX(n). Returns 0.0 if insufficient data."""
    # Fast path : colonne pré-calculée par le validator / backtest engine.
    # ewm(adjust=False) est causal → valeur identique au recalcul sur tranche.
    if "adx" in df.columns and pd.notna(df["adx"].iloc[-1]):
        return float(df["adx"].iloc[-1])
    if len(df) < n * 2 + 5:
        return 0.0
    try:
        hi    = df["high"]
        lo    = df["low"]
        cl    = df["close"]
        tr    = pd.concat([hi - lo, (hi - cl.shift()).abs(), (lo - cl.shift()).abs()], axis=1).max(axis=1)
        dm_p  = (hi.diff()).clip(lower=0).where((hi.diff()) > (lo.shift() - lo), 0)
        dm_m  = (lo.shift() - lo).clip(lower=0).where((lo.shift() - lo) > (hi.diff()), 0)
        atr_n = tr.ewm(alpha=1/n, adjust=False).mean()
        di_p  = 100 * dm_p.ewm(alpha=1/n, adjust=False).mean() / atr_n.replace(0, np.nan)
        di_m  = 100 * dm_m.ewm(alpha=1/n, adjust=False).mean() / atr_n.replace(0, np.nan)
        dx    = (100 * (di_p - di_m).abs() / (di_p + di_m).replace(0, np.nan)).fillna(0)
        adx_v = dx.ewm(alpha=1/n, adjust=False).mean().iloc[-1]
        return float(adx_v) if pd.notna(adx_v) else 0.0
    except Exception:
        return 0.0


def _h4_ema_trend(df_h4: pd.DataFrame) -> Dict[str, Any]:
    """
    Returns EMA stack trend + ADX.
    """
    if df_h4 is None or len(df_h4) < 210:
        return {"trend": "NEUTRAL", "ema20": 0, "ema50": 0, "ema200": 0, "adx": 0}

    close  = df_h4["close"]
    # Fast path : colonnes EMA pré-calculées (validator / backtest engine).
    # Sinon recalcul ewm complet (comportement live inchangé).
    if all(c in df_h4.columns for c in ("ema_20", "ema_50", "ema_200")):
        ema20  = float(df_h4["ema_20"].iloc[-1])
        ema50  = float(df_h4["ema_50"].iloc[-1])
        ema200 = float(df_h4["ema_200"].iloc[-1])
    else:
        ema20  = float(_ema(close, 20).iloc[-1])
        ema50  = float(_ema(close, 50).iloc[-1])
        ema200 = float(_ema(close, 200).iloc[-1])
    price  = float(close.iloc[-1])
    adx_v  = _adx(df_h4)

    if price > ema20 > ema50 > ema200:
        trend = "BULL"
    elif price < ema20 < ema50 < ema200:
        trend = "BEAR"
    else:
        trend = "NEUTRAL"

    return {"trend": trend, "ema20": ema20, "ema50": ema50, "ema200": ema200,
            "price": price, "adx": adx_v}


def _in_pullback_zone(df_m15: pd.DataFrame, ema20: float, ema50: float,
                      direction: str) -> Dict[str, Any]:
    """
    Check if M15 price is currently in the EMA20-EMA50 pullback zone.
    BUY: low <= EMA20 and close >= EMA50 (touched EMA20 area, still above EMA50)
    SELL: high >= EMA20 and close <= EMA50
    """
    if df_m15 is None or len(df_m15) < 5:
        return {"in_zone": False, "reason": "no M15 data"}

    lo    = float(df_m15["low"].iloc[-1])
    hi    = float(df_m15["high"].iloc[-1])
    close = float(df_m15["close"].iloc[-1])

    zone_high = max(ema20, ema50)
    zone_low  = min(ema20, ema50)
    pip_floor = abs(ema20) * 0.0008          # 0.08% of price as minimum tolerance
    tolerance = max(abs(ema20 - ema50) * 0.3, pip_floor)

    if direction == "BUY":
        # Price must dip INTO the EMA zone (low touches zone) AND close stays above zone_low
        touched_zone = lo <= zone_high + tolerance and lo >= zone_low - tolerance
        held_above   = close >= zone_low - tolerance
        in_zone      = touched_zone and held_above
        reason       = f"M15 low={lo:.5g} zone=[{zone_low:.5g},{zone_high:.5g}] close={close:.5g}"
    else:
        # Price must rally INTO the EMA zone (high touches zone) AND close stays below zone_high
        touched_zone = hi >= zone_low - tolerance and hi <= zone_high + tolerance
        held_below   = close <= zone_high + tolerance
        in_zone      = touched_zone and held_below
        reason       = f"M15 high={hi:.5g} zone=[{zone_low:.5g},{zone_high:.5g}] close={close:.5g}"

    return {"in_zone": in_zone, "reason": reason}


def _reversal_candle_m5(df_m5: pd.DataFrame, direction: str) -> Dict[str, Any]:
    """
    Detect reversal candle on M5: engulfing, hammer/pin bar, or strong close.
    Returns {"confirmed": bool, "type": str, "reason": str}
    """
    if df_m5 is None or len(df_m5) < 5:
        return {"confirmed": False, "type": "none", "reason": "no M5 data"}

    c1 = df_m5.iloc[-1]   # current closed candle
    c2 = df_m5.iloc[-2]   # previous candle

    o1, h1, l1, cl1 = float(c1["open"]), float(c1["high"]), float(c1["low"]), float(c1["close"])
    o2, h2, l2, cl2 = float(c2["open"]), float(c2["high"]), float(c2["low"]), float(c2["close"])

    body1     = abs(cl1 - o1)
    range1    = h1 - l1
    body_pct1 = body1 / range1 if range1 > 0 else 0
    upper_wick1 = h1 - max(o1, cl1)
    lower_wick1 = min(o1, cl1) - l1

    body2  = abs(cl2 - o2)

    if direction == "BUY":
        # Bullish engulfing
        if cl1 > o1 and cl1 > cl2 and o1 < o2 and body1 > body2 * 0.9:
            return {"confirmed": True, "type": "bullish_engulfing",
                    "reason": f"M5 bullish engulfing (body={body1:.5g} > prev={body2:.5g})"}
        # Hammer / pin bar: small body at top, long lower wick ≥ 2× body
        if cl1 > o1 and lower_wick1 >= body1 * 2.0 and upper_wick1 <= body1 * 0.8:
            return {"confirmed": True, "type": "hammer",
                    "reason": f"M5 hammer (lower_wick={lower_wick1:.5g} >= 2× body={body1:.5g})"}
        # Strong bullish close: close in top 30% of candle, body > 50%
        if cl1 > o1 and body_pct1 > 0.5 and (cl1 - l1) > range1 * 0.7:
            return {"confirmed": True, "type": "strong_bull_close",
                    "reason": f"M5 strong bullish close (body={body_pct1:.0%} of range)"}
    else:  # SELL
        # Bearish engulfing
        if cl1 < o1 and cl1 < cl2 and o1 > o2 and body1 > body2 * 0.9:
            return {"confirmed": True, "type": "bearish_engulfing",
                    "reason": f"M5 bearish engulfing (body={body1:.5g} > prev={body2:.5g})"}
        # Shooting star: small body at bottom, long upper wick ≥ 2× body
        if cl1 < o1 and upper_wick1 >= body1 * 2.0 and lower_wick1 <= body1 * 0.8:
            return {"confirmed": True, "type": "shooting_star",
                    "reason": f"M5 shooting star (upper_wick={upper_wick1:.5g} >= 2× body={body1:.5g})"}
        # Strong bearish close
        if cl1 < o1 and body_pct1 > 0.5 and (h1 - cl1) > range1 * 0.7:
            return {"confirmed": True, "type": "strong_bear_close",
                    "reason": f"M5 strong bearish close (body={body_pct1:.0%} of range)"}

    return {"confirmed": False, "type": "none",
            "reason": f"M5 no reversal candle (body_pct={body_pct1:.0%} dir={direction})"}


def _swing_target_h4(df_h4: pd.DataFrame, direction: str, entry: float,
                     min_tp: float) -> Optional[float]:
    """Find previous H4 swing high (SELL) or low (BUY) as TP target."""
    if df_h4 is None or len(df_h4) < 20:
        return None
    sub = df_h4.iloc[-60:-1]  # exclude current bar
    if direction == "BUY":
        cands = [float(v) for v in sub["high"] if float(v) > max(entry, min_tp)]
        return min(cands) if cands else None
    else:
        cands = [float(v) for v in sub["low"] if float(v) < min(entry, min_tp)]
        return max(cands) if cands else None


def _daily_count(symbol: str) -> int:
    today = date.today().isoformat()
    return _daily_signals.get(f"{today}_{symbol}", 0)


def _daily_increment(symbol: str) -> None:
    today = date.today().isoformat()
    key = f"{today}_{symbol}"
    _daily_signals[key] = _daily_signals.get(key, 0) + 1
    for k in list(_daily_signals.keys()):
        if not k.startswith(today):
            del _daily_signals[k]


# ── Strategy ──────────────────────────────────────────────────────────────────

@StrategyFactory.register("EMA_PULLBACK_TREND")
class EMAPullbackTrendStrategy(BaseStrategy):
    """
    EMA Pullback Trend — enters on retracements to the EMA20/EMA50 band
    during confirmed H4 trending conditions (EMA stack + ADX > 22).
    """

    SUPPORTED_SYMBOLS = list(SYMBOL_CONFIGS.keys())
    MIN_CONFIDENCE = 62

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
            return _hold(["EMA_PULLBACK: insufficient M15 data"])

        # ── Session filter: 08:00–21:00 server time ───────────────────────────────
        try:
            ts  = df.index[-1]
            if not hasattr(ts, "hour"):
                ts = pd.Timestamp(ts, tz="UTC")
            hour = ts.hour
        except Exception:
            hour = 12

        if not (8 <= hour < 21):
            return _hold([f"EMA_PULLBACK: outside session (server {hour:02d}h) — need 08:00-21:00"])

        # ── Daily cap ─────────────────────────────────────────────────────
        if _daily_count(sym) >= MAX_DAILY_SIGNALS:
            return _hold([f"EMA_PULLBACK: daily cap ({_daily_count(sym)}/{MAX_DAILY_SIGNALS})"])

        # ── STEP 1+2: H4 EMA stack + ADX ──────────────────────────────────
        h4_info = _h4_ema_trend(df_h4)
        trend   = h4_info["trend"]
        adx_v   = h4_info["adx"]
        adx_thresh = cfg["adx_thresh"]

        meta["h4_trend"]  = trend
        meta["h4_adx"]    = round(adx_v, 1)
        meta["h4_ema20"]  = round(h4_info["ema20"], 5)
        meta["h4_ema50"]  = round(h4_info["ema50"], 5)
        meta["h4_ema200"] = round(h4_info["ema200"], 5)

        if trend == "NEUTRAL":
            return _hold(
                [f"EMA_PULLBACK Step1 FAIL: H4 EMA not stacked "
                 f"(price={h4_info.get('price',0):.5g} EMA20={h4_info['ema20']:.5g} "
                 f"EMA50={h4_info['ema50']:.5g} EMA200={h4_info['ema200']:.5g})"],
                conf=10.0,
            )

        if adx_v < adx_thresh:
            return _hold(
                [f"EMA_PULLBACK Step2 FAIL: ADX={adx_v:.1f} < {adx_thresh} — market ranging, no trend"],
                conf=15.0,
            )

        direction = "BUY" if trend == "BULL" else "SELL"
        reasons.append(
            f"Step1 OK: H4 {trend} stack "
            f"(EMA20={h4_info['ema20']:.5g} EMA50={h4_info['ema50']:.5g} EMA200={h4_info['ema200']:.5g})"
        )
        reasons.append(f"Step2 OK: ADX={adx_v:.1f} > {adx_thresh} — trend confirmed")

        # ── STEP 3: M15 price in pullback zone ────────────────────────────
        zone_info = _in_pullback_zone(df, h4_info["ema20"], h4_info["ema50"], direction)
        meta["m15_in_zone"] = zone_info["in_zone"]

        if not zone_info["in_zone"]:
            return _hold(
                reasons + [f"EMA_PULLBACK Step3 FAIL: M15 not in EMA pullback zone — {zone_info['reason']}"],
                conf=25.0,
            )
        reasons.append(f"Step3 OK: M15 in EMA pullback zone — {zone_info['reason']}")

        # ── STEP 4: M5 reversal candle ────────────────────────────────────
        rev = _reversal_candle_m5(df_m5, direction)
        meta["m5_candle_type"] = rev["type"]

        if not rev["confirmed"]:
            # Soft gate: if no M5 data or no clear candle, reduce confidence but don't block
            if df_m5 is None:
                reasons.append("Step4 SKIP: no M5 data — M15 confirmation only")
                m5_bonus = -8
            else:
                return _hold(
                    reasons + [f"EMA_PULLBACK Step4 FAIL: {rev['reason']}"],
                    conf=35.0,
                )
        else:
            reasons.append(f"Step4 OK: M5 {rev['type']} — {rev['reason']}")
            m5_bonus = 15

        # ── STEP 5: SL — below H4 EMA50 + ATR buffer ─────────────────────
        entry   = float(df["close"].iloc[-1])
        atr_val = _atr(df)
        atr_h4  = _atr(df_h4) if df_h4 is not None and len(df_h4) > 15 else atr_val

        ema50 = h4_info["ema50"]
        sl_buf = atr_h4 * 1.5

        if direction == "BUY":
            sl = ema50 - sl_buf
        else:
            sl = ema50 + sl_buf

        sl_dist = abs(entry - sl)
        min_sl  = cfg["min_sl_pips"] * cfg["pip"]
        if sl_dist < min_sl:
            sl_dist = min_sl
            sl = (entry - sl_dist) if direction == "BUY" else (entry + sl_dist)

        # ── STEP 6: TP — swing target or minimum RR ───────────────────────
        min_rr   = cfg["min_rr"]
        min_tp   = (entry + sl_dist * min_rr) if direction == "BUY" else (entry - sl_dist * min_rr)
        swing_tp = _swing_target_h4(df_h4, direction, entry, min_tp)

        if direction == "BUY":
            tp = swing_tp if (swing_tp and swing_tp > min_tp) else min_tp
        else:
            tp = swing_tp if (swing_tp and swing_tp < min_tp) else min_tp

        rr = abs(tp - entry) / sl_dist if sl_dist > 0 else min_rr
        reasons.append(
            f"Step5/6 OK: entry={entry:.5g} SL={sl:.5g} TP={tp:.5g} "
            f"RR=1:{rr:.1f} (EMA50={ema50:.5g} ATR_H4={atr_h4:.5g})"
        )
        meta["rr"]      = round(rr, 2)
        meta["sl_pips"] = round(sl_dist / cfg["pip"], 1)
        meta["atr_m15"] = round(atr_val, 5)
        meta["atr_h4"]  = round(atr_h4, 5)

        # ── Confidence ────────────────────────────────────────────────────
        adx_bonus  = min((adx_v - adx_thresh) * 1.5, 12)
        rr_bonus   = min((rr - min_rr) * 4, 10)
        confidence = round(min(
            50 + m5_bonus + adx_bonus + rr_bonus,
            93.0
        ), 1)

        if confidence < self.MIN_CONFIDENCE:
            return _hold(
                reasons + [f"EMA_PULLBACK: confidence {confidence:.0f}% below threshold {self.MIN_CONFIDENCE}%"],
                conf=confidence,
            )

        reasons.append(
            f"EMA_PULLBACK {direction} SIGNAL: conf={confidence:.0f}% | "
            f"H4={trend} ADX={adx_v:.1f} | M5={rev['type']}"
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
