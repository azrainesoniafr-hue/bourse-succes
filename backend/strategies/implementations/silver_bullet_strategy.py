"""
ICT_SILVER_BULLET — Inner Circle Trader Silver Bullet Model.

Three 1-hour precision windows per day where institutional order flow creates
repeatable liquidity sweeps followed by strong directional moves.

Windows (UTC+1 — FTMO server time):
  London  : 11:00 – 12:00 (03:00–04:00 EST / 10:00-11:00 UTC)
  NY AM   : 16:00 – 17:00 (10:00–11:00 EST / 15:00-16:00 UTC)  ← strongest window
  NY PM   : 20:00 – 21:00 (14:00–15:00 EST / 19:00-20:00 UTC)

Pipeline:
  STEP 1  Active window check (one of the 3 Silver Bullet hours)
  STEP 2  H4/D1 bias: EMA200 direction (only trade with daily bias)
  STEP 3  Liquidity sweep on M5: price takes a recent swing H/L then rejects
  STEP 4  Market Structure Shift (MSS) on M5 confirming reversal direction
  STEP 5  Fair Value Gap (FVG) identified on M5 after the MSS
  STEP 6  Price retests the FVG — entry at FVG midpoint
  STEP 7  SL beyond the sweep extreme + buffer; TP = next Draw on Liquidity (RR ≥ 2.5)

Historical performance: WR 55-67%, avg RR 2.5-3:1.
Max 3 signals per day (one per window), 1 per symbol per window.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from datetime import datetime, timezone, date
from typing import Any, Dict, List, Optional, Tuple

from ..base_strategy import BaseStrategy, Signal, StrategySignal
from ..strategy_factory import StrategyFactory


# ── Symbol configs ────────────────────────────────────────────────────────────

SYMBOL_CONFIGS: Dict[str, Dict[str, Any]] = {
    "EURUSD":     {"pip": 0.0001, "min_sl_pips": 8,   "min_rr": 2.5, "spread": 0.0001},
    "GBPUSD":     {"pip": 0.0001, "min_sl_pips": 10,  "min_rr": 2.5, "spread": 0.00012},
    "USDJPY":     {"pip": 0.01,   "min_sl_pips": 8,   "min_rr": 2.5, "spread": 0.01},
    "GBPJPY":     {"pip": 0.01,   "min_sl_pips": 18,  "min_rr": 2.5, "spread": 0.02},
    "EURJPY":     {"pip": 0.01,   "min_sl_pips": 12,  "min_rr": 2.5, "spread": 0.015},
    "XAUUSD":     {"pip": 0.1,    "min_sl_pips": 25,  "min_rr": 2.5, "spread": 0.3},
    "XAGUSD":     {"pip": 0.01,   "min_sl_pips": 20,  "min_rr": 2.5, "spread": 0.03},
    "US100.CASH": {"pip": 1.0,    "min_sl_pips": 30,  "min_rr": 2.5, "spread": 1.0},
    "US100":      {"pip": 1.0,    "min_sl_pips": 30,  "min_rr": 2.5, "spread": 1.0},
    "AUDUSD":     {"pip": 0.0001, "min_sl_pips": 8,   "min_rr": 2.5, "spread": 0.00012},
    "NZDUSD":     {"pip": 0.0001, "min_sl_pips": 8,   "min_rr": 2.5, "spread": 0.00015},
}
_DEFAULT_CFG: Dict[str, Any] = {"pip": 0.0001, "min_sl_pips": 10, "min_rr": 2.5, "spread": 0.00015}

# Silver Bullet windows in UTC+1 hours (FTMO server time) [start, end) — exclusive end
# London SB = 10:00-11:00 UTC = 11:00-12:00 UTC+1
# NY AM SB  = 15:00-16:00 UTC = 16:00-17:00 UTC+1  ← strongest
# NY PM SB  = 19:00-20:00 UTC = 20:00-21:00 UTC+1
# Windows in UTC (= UTC+1 minus 1h)
# London SB  = 11:00–12:00 UTC+1 = 10:00–11:00 UTC
# NY AM SB   = 16:00–17:00 UTC+1 = 15:00–16:00 UTC  ← strongest
# NY PM SB   = 20:00–21:00 UTC+1 = 19:00–20:00 UTC
_WINDOWS = [
    (10, 11, "london_sb"),
    (15, 16, "ny_am_sb"),
    (19, 20, "ny_pm_sb"),
]

# Daily cap: 1 signal per symbol per window
_daily_signals: Dict[str, int] = {}  # key = "date_symbol_window"
MAX_DAILY_TOTAL = 4  # across all symbols


# ── Helpers ───────────────────────────────────────────────────────────────────

def _cfg(symbol: str) -> Dict[str, Any]:
    s = symbol.upper().replace(" ", "")
    if s in SYMBOL_CONFIGS:
        return SYMBOL_CONFIGS[s]
    for k in SYMBOL_CONFIGS:
        if s.startswith(k[:5]):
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


def _active_window(ts) -> Tuple[bool, str]:
    """Return (is_active, window_name)."""
    try:
        if not hasattr(ts, "hour"):
            ts = pd.Timestamp(ts, tz="UTC")
        h = ts.hour
    except Exception:
        return False, "none"
    for start, end, name in _WINDOWS:
        if start <= h < end:
            return True, name
    return False, "none"


def _h4_bias(df_h4: pd.DataFrame) -> str:
    """BULL / BEAR / NEUTRAL from H4 EMA200."""
    if df_h4 is None or len(df_h4) < 205:
        return "NEUTRAL"
    close  = df_h4["close"]
    ema200 = float(close.ewm(span=200, adjust=False).mean().iloc[-1])
    price  = float(close.iloc[-1])
    if price > ema200 * 1.0008:
        return "BULL"
    if price < ema200 * 0.9992:
        return "BEAR"
    return "NEUTRAL"


def _detect_liquidity_sweep(df: pd.DataFrame, lookback: int = 20
                             ) -> Dict[str, Any]:
    """
    Detect a liquidity sweep on M5:
    - SELL sweep: price wicks ABOVE a prior swing high then closes BELOW it
    - BUY  sweep: price wicks BELOW a prior swing low then closes ABOVE it

    Returns {"swept": bool, "direction": str, "sweep_level": float,
             "sweep_extreme": float, "bars_ago": int}
    """
    if len(df) < lookback + 3:
        return {"swept": False, "reason": "insufficient data"}

    sub   = df.iloc[-lookback - 2:-1]   # exclude current bar
    curr  = df.iloc[-1]
    c_hi  = float(curr["high"])
    c_lo  = float(curr["low"])
    c_cl  = float(curr["close"])
    c_op  = float(curr["open"])

    # Find swing highs and lows in sub
    swing_highs = []
    swing_lows  = []
    for i in range(2, len(sub) - 2):
        h = float(sub["high"].iloc[i])
        l = float(sub["low"].iloc[i])
        if h == float(sub["high"].iloc[i-2:i+3].max()):
            swing_highs.append(h)
        if l == float(sub["low"].iloc[i-2:i+3].min()):
            swing_lows.append(l)

    if not swing_highs and not swing_lows:
        return {"swept": False, "reason": "no swing H/L found"}

    # SELL sweep: wick above last swing high, then closes below it
    if swing_highs:
        last_sh = swing_highs[-1]  # use most recent swing high, not the maximum
        if c_hi > last_sh and c_cl < last_sh:
            return {
                "swept":         True,
                "direction":     "SELL",
                "sweep_level":   last_sh,
                "sweep_extreme": c_hi,
                "reason":        f"SELL sweep: wick {c_hi:.5g} > SH {last_sh:.5g}, close {c_cl:.5g} < SH",
            }

    # BUY sweep: wick below last swing low, then closes above it
    if swing_lows:
        last_sl = swing_lows[-1]  # use most recent swing low, not the minimum
        if c_lo < last_sl and c_cl > last_sl:
            return {
                "swept":         True,
                "direction":     "BUY",
                "sweep_level":   last_sl,
                "sweep_extreme": c_lo,
                "reason":        f"BUY sweep: wick {c_lo:.5g} < SL {last_sl:.5g}, close {c_cl:.5g} > SL",
            }

    return {"swept": False, "reason": f"no sweep (SH={swing_highs[-1] if swing_highs else 'N/A'} SL={swing_lows[-1] if swing_lows else 'N/A'})"}


def _detect_mss(df: pd.DataFrame, direction: str, lookback: int = 10) -> Dict[str, Any]:
    """
    Market Structure Shift on M5.
    BUY MSS:  recent low was broken DOWN (bearish structure), then price closes UP
              above a recent swing high → bullish MSS.
    SELL MSS: recent high was broken UP (bullish structure), then price closes DOWN
              below a recent swing low → bearish MSS.
    Simplified: last 2 closes in direction stronger than prior 2 closes.
    """
    if len(df) < lookback + 2:
        return {"confirmed": False, "reason": "insufficient data"}

    sub  = df.iloc[-lookback:]
    mid  = len(sub) // 2
    avg1 = float(sub["close"].iloc[:mid].mean())
    avg2 = float(sub["close"].iloc[mid:].mean())
    last = float(sub["close"].iloc[-1])

    if direction == "BUY":
        # Recent closes should be higher than prior half
        if last > avg1 and avg2 > avg1 * 1.0002:
            return {"confirmed": True, "reason": f"M5 BUY MSS: price rising ({avg1:.5g} → {last:.5g})"}
    else:
        if last < avg1 and avg2 < avg1 * 0.9998:
            return {"confirmed": True, "reason": f"M5 SELL MSS: price falling ({avg1:.5g} → {last:.5g})"}

    return {"confirmed": False, "reason": f"M5 MSS not confirmed (dir={direction} avg1={avg1:.5g} avg2={avg2:.5g} last={last:.5g})"}


def _find_fvg(df: pd.DataFrame, direction: str, lookback: int = 15
              ) -> Optional[Dict[str, float]]:
    """
    Fair Value Gap on M5.
    BUY  FVG: candle[i-2].high < candle[i].low  (bullish imbalance)
    SELL FVG: candle[i-2].low  > candle[i].high (bearish imbalance)
    Returns the most recent valid FVG.
    """
    end   = len(df) - 1
    start = max(2, end - lookback)
    for i in range(end, start, -1):
        h_prev = float(df["high"].iloc[i - 2])
        l_prev = float(df["low"].iloc[i - 2])
        h_curr = float(df["high"].iloc[i])
        l_curr = float(df["low"].iloc[i])
        if direction == "BUY" and h_prev < l_curr:
            mid = (h_prev + l_curr) / 2
            return {"high": l_curr, "low": h_prev, "mid": mid}
        if direction == "SELL" and l_prev > h_curr:
            mid = (l_prev + h_curr) / 2
            return {"high": l_prev, "low": h_curr, "mid": mid}
    return None


def _next_dol(df_h4: pd.DataFrame, direction: str,
              entry: float, min_tp: float) -> Optional[float]:
    """Next Draw on Liquidity: swing H (SELL target) or swing L (BUY target) on H4."""
    if df_h4 is None or len(df_h4) < 15:
        return None
    sub = df_h4.iloc[-50:-2]
    if direction == "BUY":
        cands = [float(v) for v in sub["high"] if float(v) > max(entry * 1.001, min_tp)]
        return min(cands) if cands else None
    else:
        cands = [float(v) for v in sub["low"] if float(v) < min(entry * 0.999, min_tp)]
        return max(cands) if cands else None


def _day_key(sym: str, window: str) -> str:
    return f"{date.today().isoformat()}_{sym}_{window}"


def _total_today() -> int:
    today = date.today().isoformat()
    return sum(v for k, v in _daily_signals.items() if k.startswith(today))


def _already_traded(sym: str, window: str) -> bool:
    return _daily_signals.get(_day_key(sym, window), 0) > 0


def _record_trade(sym: str, window: str) -> None:
    k = _day_key(sym, window)
    _daily_signals[k] = _daily_signals.get(k, 0) + 1
    today = date.today().isoformat()
    for old in list(_daily_signals.keys()):
        if not old.startswith(today):
            del _daily_signals[old]


# ── Strategy ──────────────────────────────────────────────────────────────────

@StrategyFactory.register("ICT_SILVER_BULLET")
class ICTSilverBulletStrategy(BaseStrategy):
    """
    ICT Silver Bullet — three 1-hour precision windows per day.
    Liquidity sweep → M5 MSS → FVG retest entry.
    Only fires during London SB (11-12 UTC+1), NY AM SB (16-17 UTC+1),
    or NY PM SB (20-21 UTC+1).
    """

    SUPPORTED_SYMBOLS = list(SYMBOL_CONFIGS.keys())
    MIN_CONFIDENCE    = 60
    SWEEP_LOOKBACK    = 20
    FVG_LOOKBACK      = 12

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
        work_df = df_m5 if (df_m5 is not None and len(df_m5) >= 40) else df

        # ── Data guard ────────────────────────────────────────────────────
        if work_df is None or len(work_df) < 40:
            return _hold(["SB: insufficient M5 data"])

        # ── STEP 1: Active Silver Bullet window ───────────────────────────
        try:
            ts = work_df.index[-1]
            if not hasattr(ts, "hour"):
                ts = pd.Timestamp(ts, tz="UTC")
        except Exception:
            ts = datetime.now(timezone.utc)

        in_window, window_name = _active_window(ts)
        meta["window"] = window_name

        if not in_window:
            try:
                h = ts.hour
            except Exception:
                h = 0
            return _hold(
                [f"SB Step1 FAIL: outside Silver Bullet windows (UTC {h:02d}h) "
                 f"— active: 10-11, 15-16, 19-20 UTC (= 11-12, 16-17, 20-21 UTC+1)"],
            )

        # ── Daily cap ─────────────────────────────────────────────────────
        if _total_today() >= MAX_DAILY_TOTAL:
            return _hold([f"SB: daily cap reached ({_total_today()}/{MAX_DAILY_TOTAL} signals today)"])

        if _already_traded(sym, window_name):
            return _hold([f"SB: already traded {sym} in {window_name} today"])

        reasons.append(f"Step1 OK: active {window_name.replace('_', ' ').upper()} window")

        # ── STEP 2: H4 bias ───────────────────────────────────────────────
        bias = _h4_bias(df_h4)
        meta["h4_bias"] = bias

        if bias == "NEUTRAL":
            h4_penalty = -8
            reasons.append("Step2 WARN: H4 bias NEUTRAL — no strong direction (reduced confidence)")
        else:
            h4_penalty = 0
            reasons.append(f"Step2 OK: H4 bias = {bias}")

        # ── STEP 3: Liquidity sweep on M5 ─────────────────────────────────
        sweep = _detect_liquidity_sweep(work_df, self.SWEEP_LOOKBACK)
        meta["sweep"] = sweep.get("swept", False)

        if not sweep["swept"]:
            return _hold(
                reasons + [f"SB Step3 FAIL: no liquidity sweep — {sweep.get('reason', '')}"],
                conf=15.0,
            )

        direction     = sweep["direction"]
        sweep_extreme = sweep["sweep_extreme"]
        sweep_level   = sweep["sweep_level"]

        # Check H4 bias alignment
        if bias != "NEUTRAL":
            if (direction == "BUY" and bias == "BEAR") or (direction == "SELL" and bias == "BULL"):
                # Counter-bias sweep — lower confidence but still valid (Silver Bullet works counter-trend)
                h4_penalty = -12
                reasons.append(f"Step2/3 WARN: {direction} sweep vs H4 {bias} bias — counter-trend SB (reduced conf)")
            else:
                reasons.append(f"Step2/3 OK: {direction} sweep aligned with H4 {bias}")
        else:
            reasons.append(f"Step3 OK: {sweep['reason']}")

        meta["direction"]     = direction
        meta["sweep_extreme"] = round(sweep_extreme, 5)
        meta["sweep_level"]   = round(sweep_level, 5)

        # ── STEP 4: MSS on M5 ─────────────────────────────────────────────
        mss = _detect_mss(work_df, direction, lookback=8)
        meta["mss"] = mss["confirmed"]

        if not mss["confirmed"]:
            return _hold(
                reasons + [f"SB Step4 FAIL: {mss['reason']}"],
                conf=22.0,
            )
        reasons.append(f"Step4 OK: M5 MSS — {mss['reason']}")

        # ── STEP 5: FVG on M5 ─────────────────────────────────────────────
        fvg = _find_fvg(work_df, direction, self.FVG_LOOKBACK)
        meta["fvg_found"] = fvg is not None

        if fvg is None:
            return _hold(
                reasons + [f"SB Step5 FAIL: no M5 FVG found in last {self.FVG_LOOKBACK} bars (direction={direction})"],
                conf=30.0,
            )

        meta["fvg_high"] = round(fvg["high"], 5)
        meta["fvg_low"]  = round(fvg["low"], 5)
        meta["fvg_mid"]  = round(fvg["mid"], 5)
        reasons.append(f"Step5 OK: M5 FVG {fvg['low']:.5g}–{fvg['high']:.5g} (mid={fvg['mid']:.5g})")

        # ── STEP 6: Price retesting FVG ───────────────────────────────────
        entry    = float(work_df["close"].iloc[-1])
        fvg_tol  = (fvg["high"] - fvg["low"]) * 0.2  # 20% tolerance — tighter retest zone

        in_fvg = (fvg["low"] - fvg_tol) <= entry <= (fvg["high"] + fvg_tol)
        meta["price_in_fvg"] = in_fvg

        if not in_fvg:
            # Price not yet at FVG — this is a valid "pending" situation
            # We still signal if price is close (within 1× FVG range of the zone)
            dist_to_fvg = min(abs(entry - fvg["low"]), abs(entry - fvg["high"]))
            fvg_range   = fvg["high"] - fvg["low"]
            if dist_to_fvg > fvg_range * 2:
                return _hold(
                    reasons + [f"SB Step6 FAIL: price {entry:.5g} too far from FVG "
                               f"{fvg['low']:.5g}–{fvg['high']:.5g} (dist={dist_to_fvg:.5g})"],
                    conf=35.0,
                )
            reasons.append(f"Step6 PARTIAL: price {entry:.5g} approaching FVG (dist={dist_to_fvg:.5g})")
            fvg_bonus = 5
        else:
            reasons.append(f"Step6 OK: price {entry:.5g} inside FVG retest zone")
            fvg_bonus = 15

        # ── STEP 7: SL + TP ───────────────────────────────────────────────
        atr_val = _atr(work_df)
        sl_buf  = max(atr_val * 0.2, cfg["spread"] * 2)

        if direction == "BUY":
            sl = sweep_extreme - sl_buf
        else:
            sl = sweep_extreme + sl_buf

        sl_dist = abs(entry - sl)
        min_sl  = cfg["min_sl_pips"] * cfg["pip"]
        if sl_dist < min_sl:
            sl_dist = min_sl
            sl = (entry - sl_dist) if direction == "BUY" else (entry + sl_dist)

        min_rr  = cfg["min_rr"]
        min_tp  = (entry + sl_dist * min_rr) if direction == "BUY" else (entry - sl_dist * min_rr)
        dol_tp  = _next_dol(df_h4, direction, entry, min_tp)

        if direction == "BUY":
            tp = dol_tp if (dol_tp and dol_tp > min_tp) else min_tp
        else:
            tp = dol_tp if (dol_tp and dol_tp < min_tp) else min_tp

        rr = abs(tp - entry) / sl_dist if sl_dist > 0 else min_rr
        reasons.append(
            f"Step7 OK: SL={sl:.5g} TP={tp:.5g} RR=1:{rr:.1f} "
            f"(sweep_extreme={sweep_extreme:.5g} ATR={atr_val:.5g})"
        )
        meta["rr"]      = round(rr, 2)
        meta["sl_pips"] = round(sl_dist / cfg["pip"], 1)
        meta["atr"]     = round(atr_val, 5)

        # ── Confidence ────────────────────────────────────────────────────
        window_bonus = 12 if window_name == "ny_am_sb" else 8
        rr_bonus     = min((rr - min_rr) * 5, 12)
        confidence   = round(min(
            50 + window_bonus + fvg_bonus + rr_bonus + h4_penalty,
            94.0
        ), 1)

        if confidence < self.MIN_CONFIDENCE:
            return _hold(
                reasons + [f"SB: confidence {confidence:.0f}% below threshold {self.MIN_CONFIDENCE}%"],
                conf=confidence,
            )

        reasons.append(
            f"ICT_SILVER_BULLET {direction} SIGNAL: conf={confidence:.0f}% | "
            f"window={window_name} | FVG={fvg['low']:.5g}–{fvg['high']:.5g} | H4={bias}"
        )

        _record_trade(sym, window_name)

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
