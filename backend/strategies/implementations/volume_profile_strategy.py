"""
VOLUME_PROFILE_FTMO — Volume Profile Mean Reversion Strategy.

Concept (what a human trader does):
  A Volume Profile trader identifies the POINT OF CONTROL (POC) — the price
  where the most volume traded during the session. The VALUE AREA (VAH/VAL)
  represents 70% of all volume. Key principles:
  - Price tends to RETURN to the POC (mean reversion toward high-volume nodes)
  - VAL (Value Area Low) is a BUY zone — price accepts value there
  - VAH (Value Area High) is a SELL zone — price rejects above value
  - Trade rejections FROM the value area extremes WITH trend

  A human trader watches:
  1. Is price at VAL or VAH?
  2. Does the candle REJECT from that level? (wick + body confirmation)
  3. Is the trade WITH or against the H4 trend?
  4. Is there POC confluence nearby?

Pipeline:
  STEP 1  Compute Volume Profile (last 100 M15 bars): POC, VAH, VAL
  STEP 2  Is price near VAL (BUY zone) or VAH (SELL zone)? (within ATR x 0.5)
  STEP 3  Candle rejection at that level (wick ratio + body direction)
  STEP 4  H4 EMA50 trend filter (prefer aligned entries)
  STEP 5  Entry at close of rejection candle; SL: ATR x 1.5 beyond level; TP: POC
          (or opposite value area boundary for minimum RR 2:1)

Sessions: London + NY (08:00-21:00 server time).
Max 2 signals per day per symbol.
"""
import pandas as pd
import numpy as np
from datetime import date
from typing import Dict, Any, Optional, Tuple

from ..base_strategy import BaseStrategy, StrategySignal, Signal
from ..strategy_factory import StrategyFactory


# ── Symbol configs ─────────────────────────────────────────────────────────────

SYMBOL_CONFIGS: Dict[str, Dict[str, Any]] = {
    "EURUSD":    {"pip": 0.0001, "min_sl_pips": 10, "min_rr": 2.0},
    "GBPUSD":    {"pip": 0.0001, "min_sl_pips": 12, "min_rr": 2.0},
    "USDJPY":    {"pip": 0.01,   "min_sl_pips": 10, "min_rr": 2.0},
    "GBPJPY":    {"pip": 0.01,   "min_sl_pips": 18, "min_rr": 2.0},
    "EURJPY":    {"pip": 0.01,   "min_sl_pips": 12, "min_rr": 2.0},
    "XAUUSD":    {"pip": 0.1,    "min_sl_pips": 20, "min_rr": 2.0},
    "XAGUSD":    {"pip": 0.01,   "min_sl_pips": 15, "min_rr": 2.0},
    "AUDUSD":    {"pip": 0.0001, "min_sl_pips": 10, "min_rr": 2.0},
    "NZDUSD":    {"pip": 0.0001, "min_sl_pips": 10, "min_rr": 2.0},
    "US30.CASH": {"pip": 1.0,    "min_sl_pips": 30, "min_rr": 2.0},
    "US30":      {"pip": 1.0,    "min_sl_pips": 30, "min_rr": 2.0},
    "US100.CASH":{"pip": 1.0,    "min_sl_pips": 25, "min_rr": 2.0},
    "US100":     {"pip": 1.0,    "min_sl_pips": 25, "min_rr": 2.0},
    "BTCUSD":    {"pip": 1.0,    "min_sl_pips": 200,"min_rr": 2.0},
}
_DEFAULT_CFG: Dict[str, Any] = {"pip": 0.0001, "min_sl_pips": 10, "min_rr": 2.0}

_daily_signals: Dict[str, int] = {}
MAX_DAILY = 2


def _cfg(symbol: str) -> Dict[str, Any]:
    s = symbol.upper().replace(" ", "")
    return SYMBOL_CONFIGS.get(s, _DEFAULT_CFG)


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


def _atr(df: pd.DataFrame, n: int = 14) -> float:
    if "atr" in df.columns and pd.notna(df["atr"].iloc[-1]):
        return float(df["atr"].iloc[-1])
    hl = df["high"] - df["low"]
    hc = (df["high"] - df["close"].shift()).abs()
    lc = (df["low"]  - df["close"].shift()).abs()
    v  = pd.concat([hl, hc, lc], axis=1).max(axis=1).rolling(n).mean().iloc[-1]
    return float(v) if pd.notna(v) else float((df["high"] - df["low"]).iloc[-n:].mean())


def _h4_trend(df_h4: Optional[pd.DataFrame]) -> str:
    """H4 EMA50 trend: BULL / BEAR / NEUTRAL."""
    if df_h4 is None or len(df_h4) < 55:
        return "NEUTRAL"
    close = df_h4["close"]
    ema50 = float(close.ewm(span=50, adjust=False).mean().iloc[-1])
    price = float(close.iloc[-1])
    if price > ema50 * 1.001:
        return "BULL"
    if price < ema50 * 0.999:
        return "BEAR"
    return "NEUTRAL"


def _compute_volume_profile(df: pd.DataFrame, lookback: int = 100) -> Optional[Dict[str, float]]:
    """
    Compute Point of Control (POC), Value Area High (VAH), Value Area Low (VAL)
    from the last `lookback` bars.

    Volume proxy = tick_volume or high-low range (if volume not available).

    Returns: {"poc": float, "vah": float, "val": float} or None.
    """
    try:
        n = min(lookback, len(df))
        if n < 20:
            return None

        sub = df.iloc[-n:]
        price_high = float(sub["high"].max())
        price_low  = float(sub["low"].min())
        price_range = price_high - price_low
        if price_range <= 0:
            return None

        # Volume: prefer tick_volume or volume column, else use candle range as proxy
        if "tick_volume" in sub.columns:
            vol = sub["tick_volume"].clip(lower=0.01)
        elif "volume" in sub.columns:
            vol = sub["volume"].clip(lower=0.01)
        else:
            vol = (sub["high"] - sub["low"]).clip(lower=1e-10)

        # Build 40-bucket histogram — vectorised (avoids slow sub.iloc[i] loop)
        num_buckets = 40
        bucket_width = price_range / num_buckets
        buckets = np.zeros(num_buckets)
        bucket_prices = np.linspace(price_low, price_high, num_buckets)

        lows  = sub["low"].to_numpy(dtype=float)
        highs = sub["high"].to_numpy(dtype=float)
        vols  = vol.to_numpy(dtype=float)

        b_lo_arr = np.clip(((lows  - price_low) / bucket_width).astype(int), 0, num_buckets - 1)
        b_hi_arr = np.clip(((highs - price_low) / bucket_width).astype(int), 0, num_buckets - 1)
        n_b_arr  = (b_hi_arr - b_lo_arr + 1).astype(float)
        n_b_arr[n_b_arr < 1] = 1.0
        vpb_arr  = vols / n_b_arr

        for idx in range(len(sub)):
            buckets[b_lo_arr[idx] : b_hi_arr[idx] + 1] += vpb_arr[idx]

        # POC = bucket with max volume
        poc_idx = int(np.argmax(buckets))
        poc = float(bucket_prices[poc_idx])

        # Value Area = 70% of total volume, expanding from POC
        total = buckets.sum()
        if total <= 0:
            return None

        target = total * 0.70
        current = buckets[poc_idx]
        va_lo = poc_idx
        va_hi = poc_idx

        while current < target and (va_lo > 0 or va_hi < num_buckets - 1):
            v_below = buckets[va_lo - 1] if va_lo > 0 else 0
            v_above = buckets[va_hi + 1] if va_hi < num_buckets - 1 else 0
            if v_below >= v_above and va_lo > 0:
                va_lo -= 1
                current += v_below
            elif va_hi < num_buckets - 1:
                va_hi += 1
                current += v_above
            else:
                break

        val = float(bucket_prices[max(va_lo, 0)])
        vah = float(bucket_prices[min(va_hi, num_buckets - 1)])

        return {"poc": poc, "vah": vah, "val": val}

    except Exception:
        return None


def _rejection_candle(row: pd.Series, direction: str) -> Tuple[bool, float]:
    """
    Detect a rejection candle: wick >= 1.5x body, close in reversal direction.
    Returns (confirmed, wick_ratio).
    """
    o, h, l, cl = float(row["open"]), float(row["high"]), float(row["low"]), float(row["close"])
    rng = h - l
    if rng < 1e-10:
        return False, 0.0
    body = abs(cl - o)
    if body < 1e-10:
        body = rng * 0.05

    if direction == "BUY":
        wick = min(o, cl) - l   # lower wick
        is_reversal = cl > o    # close bullish
        wick_ratio  = wick / body
        confirmed   = wick_ratio >= 1.5 and is_reversal
        return confirmed, round(wick_ratio, 2)
    else:
        wick = h - max(o, cl)   # upper wick
        is_reversal = cl < o    # close bearish
        wick_ratio  = wick / body
        confirmed   = wick_ratio >= 1.5 and is_reversal
        return confirmed, round(wick_ratio, 2)


@StrategyFactory.register("VolumeProfile_FTMO")
class VolumeProfileStrategy(BaseStrategy):
    """
    Volume Profile Mean Reversion Strategy.

    Trades rejections from the Value Area extremes (VAL/VAH),
    targeting the POC as TP1 and the opposite value area boundary as TP2.
    Requires a rejection candle (wick) at the level and optional H4 trend alignment.
    """

    MIN_CONFIDENCE = 65   # raised from 55 — blocks counter-trend rejection candle trades (conf=59)
    VP_LOOKBACK    = 100   # bars for VP calculation

    def __init__(self, symbol: str, timeframe: int, parameters: Dict[str, Any] = None):
        super().__init__(symbol, timeframe, parameters)
        self.vp_lookback    = self.parameters.get("vp_lookback", self.VP_LOOKBACK)
        self.min_confidence = self.parameters.get("min_confidence", self.MIN_CONFIDENCE)

    def analyze(
        self,
        df: pd.DataFrame,
        symbol: str = "",
        timeframe: int = 15,
        index: int = -1,
        indicators: Optional[Dict] = None,
        df_h4: Optional[pd.DataFrame] = None,
        **kwargs,
    ) -> StrategySignal:

        def _hold(reasons, conf=0.0):
            return StrategySignal(signal=Signal.HOLD, confidence=conf,
                                  reasons=reasons, metadata={})

        sym = (symbol or self.symbol or "").upper().replace(" ", "")
        cfg = _cfg(sym)
        reasons = []
        meta: Dict[str, Any] = {}

        # ── Data guard ────────────────────────────────────────────────────────
        if df is None or len(df) < 30:
            return _hold(["VP: insufficient data (need >= 30 bars)"])

        # ── Session filter (08:00-21:00 server time) ──────────────────────────────────
        try:
            ts   = df.index[-1]
            hour = ts.hour if hasattr(ts, "hour") else pd.Timestamp(ts).hour
        except Exception:
            hour = 12

        if not (8 <= hour < 21):
            return _hold([f"VP: outside session (server {hour:02d}h) — need 08:00-21:00"])

        # ── Daily cap ─────────────────────────────────────────────────────────
        if _daily_count(sym) >= MAX_DAILY:
            return _hold([f"VP: daily cap reached ({_daily_count(sym)}/{MAX_DAILY})"])

        # ── STEP 1: Compute Volume Profile ────────────────────────────────────
        vp = _compute_volume_profile(df, lookback=self.vp_lookback)
        if vp is None:
            return _hold(["VP Step1 FAIL: could not compute volume profile — insufficient data"])

        poc = vp["poc"]
        vah = vp["vah"]
        val = vp["val"]
        va_range = vah - val

        if va_range < 1e-10:
            return _hold(["VP Step1 FAIL: value area range is zero"])

        meta.update({"poc": round(poc, 6), "vah": round(vah, 6), "val": round(val, 6)})

        atr_val  = _atr(df)
        entry    = float(df["close"].iloc[-1])
        last_row = df.iloc[-1]
        near_tol = atr_val * 0.5   # within 0.5x ATR of the level

        reasons.append(
            f"Step1 OK: VP computed — POC={poc:.5g} VAH={vah:.5g} VAL={val:.5g} "
            f"(range={va_range:.5g}, {self.vp_lookback} bars)"
        )

        # ── STEP 2: Is price near VAL (BUY) or VAH (SELL)? ───────────────────
        near_val = abs(entry - val) <= near_tol or float(last_row["low"]) <= val + near_tol
        near_vah = abs(entry - vah) <= near_tol or float(last_row["high"]) >= vah - near_tol

        if near_val and entry < poc:
            direction = "BUY"
            level_name = "VAL"
            level_price = val
            reasons.append(
                f"Step2 OK: price at/near VAL={val:.5g} (entry={entry:.5g}, "
                f"dist={abs(entry - val):.5g}) — BUY zone (price below POC)"
            )
        elif near_vah and entry > poc:
            direction = "SELL"
            level_name = "VAH"
            level_price = vah
            reasons.append(
                f"Step2 OK: price at/near VAH={vah:.5g} (entry={entry:.5g}, "
                f"dist={abs(entry - vah):.5g}) — SELL zone (price above POC)"
            )
        else:
            return _hold(
                reasons + [
                    f"VP Step2 FAIL: price {entry:.5g} not at VAL ({val:.5g}) or VAH ({vah:.5g}) "
                    f"— inside value area or wrong side of POC ({poc:.5g})"
                ],
                conf=10.0,
            )

        confidence = 52

        # ── STEP 3: Rejection candle ──────────────────────────────────────────
        rej_confirmed, wick_ratio = _rejection_candle(last_row, direction)
        if rej_confirmed:
            reasons.append(f"Step3 OK: rejection candle at {level_name} (wick/body={wick_ratio:.1f}x)")
            confidence += 15
        else:
            reasons.append(f"Step3 WARN: no strong rejection candle at {level_name} (wick/body={wick_ratio:.1f}x)")
            confidence -= 5

        # ── STEP 4: H4 trend filter ───────────────────────────────────────────
        h4_trend = _h4_trend(df_h4)
        meta["h4_trend"] = h4_trend

        if direction == "BUY" and h4_trend == "BULL":
            reasons.append("Step4 OK: H4 BULL trend aligned with BUY at VAL")
            confidence += 12
        elif direction == "SELL" and h4_trend == "BEAR":
            reasons.append("Step4 OK: H4 BEAR trend aligned with SELL at VAH")
            confidence += 12
        elif h4_trend == "NEUTRAL":
            reasons.append("Step4 NEUTRAL: H4 flat — mean reversion in range (acceptable)")
            confidence += 3
        else:
            # Hard block: no counter-trend VP trades — trend alignment is required
            return _hold(
                reasons + [f"Step4 BLOCK: H4 {h4_trend} opposes {direction} — counter-trend rejected"],
                conf=confidence,
            )

        confidence = round(min(max(confidence, 0), 100), 1)

        if confidence < self.min_confidence:
            return _hold(
                reasons + [f"VP: confidence {confidence:.0f}% < threshold {self.min_confidence}%"],
                conf=confidence,
            )

        # ── STEP 5: SL and TP ─────────────────────────────────────────────────
        min_sl  = cfg["min_sl_pips"] * cfg["pip"]
        min_rr  = cfg["min_rr"]

        if direction == "BUY":
            # SL: ATR x 1.5 below VAL (or ATR x 1.5 below entry)
            sl = val - max(atr_val * 1.5, min_sl)
            sl_dist = abs(entry - sl)
            # TP1: POC; TP2: VAH or forced minimum RR
            if abs(poc - entry) / sl_dist >= min_rr:
                tp = poc
            elif abs(vah - entry) / sl_dist >= min_rr:
                tp = vah
            else:
                tp = entry + sl_dist * min_rr
        else:
            # SL: ATR x 1.5 above VAH
            sl = vah + max(atr_val * 1.5, min_sl)
            sl_dist = abs(sl - entry)
            # TP1: POC; TP2: VAL or forced minimum RR
            if abs(entry - poc) / sl_dist >= min_rr:
                tp = poc
            elif abs(entry - val) / sl_dist >= min_rr:
                tp = val
            else:
                tp = entry - sl_dist * min_rr

        # Price can be well past the level: the stop then sits on the wrong side, or a pip away. One signal in
        # five was thrown out by the engines this way, after using up the daily cap.
        if sl_dist < min_sl or not self.is_geometry_valid(direction, entry, sl, tp):
            return _hold(reasons + [f"VP: price {entry:.5g} is too far past {level_name} for its stop {sl:.5g}"], conf=confidence)

        rr = abs(tp - entry) / sl_dist if sl_dist > 0 else min_rr

        reasons.append(
            f"VP_{direction} at {level_name}: conf={confidence:.0f}% | "
            f"entry={entry:.5g} SL={sl:.5g} TP={tp:.5g} (POC={poc:.5g}) RR=1:{rr:.1f}"
        )
        meta.update({"direction": direction, "level": level_name, "rr": round(rr, 2),
                     "atr": round(atr_val, 6)})

        _daily_increment(sym)

        return StrategySignal(
            signal=Signal.BUY if direction == "BUY" else Signal.SELL,
            confidence=confidence,
            entry_price=entry,
            stop_loss=round(sl, 6),
            take_profit=round(tp, 6),
            risk_reward_ratio=round(rr, 2),
            reasons=reasons,
            metadata=meta,
        )
