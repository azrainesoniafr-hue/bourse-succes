"""
CHOON_SCALP — High-Frequency Scalping Strategy.
Inspired by Choon Chiat (Top FTMO Asia trader).

Rules:
  - Max 3 trades per day — HARD LIMIT
  - Daily pip target: +200 pips → stop immediately
  - Daily loss limit: -100 pips → stop immediately

Pipeline:
  STEP 1  H1  → EMA20 bias (LONG/SHORT)
  STEP 2  H1  → 2 nearest S/R levels (previous H/L, round numbers)
  STEP 3  M5  → Bollinger Bands (20,2) outer touch + RSI(14) divergence
  STEP 4  M5  → Bounce confirmation (next candle body in reversal direction)

Entry:  Market at next candle open after signal
SL:     10-15 pips beyond S/R level
TP:     10-15 pips (RRR 1:1, high win-rate compounding)
Risk:   0.5% per trade
Sessions: London Open (8-12:30 UTC+1) / NY Open (13-17:30 UTC+1) — FTMO server time
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from datetime import datetime, date, timezone
from typing import Any, Dict, List, Optional, Tuple

from ..base_strategy import BaseStrategy, Signal, StrategySignal
from ..strategy_factory import StrategyFactory


# ─── Daily state tracker (class-level, shared) ────────────────────────────────

class _DailyState:
    """Tracks per-symbol daily trade count and pip accumulation."""
    _data: Dict[str, Dict] = {}

    @classmethod
    def get(cls, symbol: str, day: Optional[str] = None) -> Dict:
        # Audit P2 : la clé de jour vient des DONNÉES (passée par analyze via
        # `day`) — pas de l'horloge murale, qui figeait le cap en backtest
        # (tout l'historique compté sous un seul jour calendaire).
        today = day or date.today().isoformat()
        key   = f"{symbol}_{today}"
        if key not in cls._data:
            cls._data[key] = {"date": today, "trades": 0, "pips": 0.0}
        return cls._data[key]

    @classmethod
    def record_trade(cls, symbol: str, pips: float = 0.0, day: Optional[str] = None) -> None:
        state = cls.get(symbol, day)
        state["trades"] += 1
        state["pips"]   += pips

    @classmethod
    def cleanup_old(cls, day: Optional[str] = None) -> None:
        today = day or date.today().isoformat()
        for k in [k for k, v in cls._data.items() if v["date"] != today]:
            del cls._data[k]


# ─── Indicator helpers ────────────────────────────────────────────────────────

def _ema(series: pd.Series, n: int) -> pd.Series:
    return series.ewm(span=n, adjust=False).mean()


def _bollinger(series: pd.Series, n: int = 20, k: float = 2.0
               ) -> Tuple[pd.Series, pd.Series, pd.Series]:
    mid   = series.rolling(n).mean()
    std   = series.rolling(n).std()
    upper = mid + k * std
    lower = mid - k * std
    return upper, mid, lower


def _rsi(series: pd.Series, n: int = 14) -> pd.Series:
    delta = series.diff()
    gain  = delta.where(delta > 0, 0.0).ewm(alpha=1 / n, adjust=False).mean()
    loss  = (-delta.where(delta < 0, 0.0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - (100 / (1 + gain / loss.replace(0, 1e-10)))


def _atr(df: pd.DataFrame, n: int = 14) -> float:
    hl = df["high"] - df["low"]
    hc = (df["high"] - df["close"].shift()).abs()
    lc = (df["low"]  - df["close"].shift()).abs()
    v  = pd.concat([hl, hc, lc], axis=1).max(axis=1).rolling(n).mean().iloc[-1]
    return float(v) if pd.notna(v) else float(hl.iloc[-14:].mean())


def _pip_size(symbol: str) -> float:
    s = symbol.upper()
    if "JPY" in s:       return 0.01
    if "XAU" in s:       return 0.1
    if "XAG" in s:       return 0.01
    if "US30" in s or "NAS" in s or "US100" in s: return 1.0
    return 0.0001


def _nearest_round_levels(price: float, pip: float, n: int = 3) -> List[float]:
    """Round number levels near current price (every 50 or 100 pips)."""
    step = pip * 100
    base = round(price / step) * step
    return [base + step * i for i in range(-n, n + 1)]


def _sr_levels(df: pd.DataFrame, lb: int = 5) -> List[float]:
    levels: List[float] = []
    sub = df.iloc[-50:]
    for i in range(lb, len(sub) - lb):
        hi = float(sub["high"].iloc[i])
        lo = float(sub["low"].iloc[i])
        if all(hi >= sub["high"].iloc[i - j] for j in range(1, lb + 1)) and \
           all(hi >= sub["high"].iloc[i + j] for j in range(1, lb + 1)):
            levels.append(hi)
        if all(lo <= sub["low"].iloc[i - j] for j in range(1, lb + 1)) and \
           all(lo <= sub["low"].iloc[i + j] for j in range(1, lb + 1)):
            levels.append(lo)
    return levels


def _rsi_divergence_scalp(df_m5: pd.DataFrame, rsi_ser: pd.Series,
                           direction: str, lb: int = 10) -> bool:
    """Quick RSI divergence: 10-bar window."""
    sub_p = df_m5["close"].iloc[-lb:]
    sub_r = rsi_ser.iloc[-lb:]
    if len(sub_p) < 5:
        return False
    half = len(sub_p) // 2
    if direction == "LONG":
        return sub_p.iloc[half:].min() < sub_p.iloc[:half].min() and \
               sub_r.iloc[half:].min() > sub_r.iloc[:half].min() + 1
    else:
        return sub_p.iloc[half:].max() > sub_p.iloc[:half].max() and \
               sub_r.iloc[half:].max() < sub_r.iloc[:half].max() - 1


def _session_ok_scalp(ts) -> Tuple[bool, str]:
    try:
        h = ts.hour if hasattr(ts, "hour") else pd.Timestamp(ts).hour
        m = ts.minute if hasattr(ts, "minute") else pd.Timestamp(ts).minute
    except Exception:
        return True, "unknown"
    minutes = h * 60 + m
    # UTC+1 (FTMO server time): London = 08:00-12:30, NY = 13:00-17:30
    if 480 <= minutes < 750:    # 8:00-12:30 UTC+1  (London killzone)
        return True, "london_open"
    if 780 <= minutes < 1050:   # 13:00-17:30 UTC+1 (NY open + London/NY overlap)
        return True, "ny_open"
    return False, "off_hours"


# ─── Strategy ─────────────────────────────────────────────────────────────────

@StrategyFactory.register("CHOON_SCALP")
class ChoonScalpStrategy(BaseStrategy):
    """
    High-frequency scalping with Bollinger Bands + RSI divergence at S/R levels.
    Hard daily limits: 3 trades max, +200 pip target, -100 pip stop.
    """

    SUPPORTED_SYMBOLS = [
        "XAUUSD", "EURUSD", "GBPUSD", "USDJPY", "GBPJPY",
        "EURJPY", "AUDUSD", "NZDUSD", "XAGUSD",
        "US30.cash", "US100.cash",
    ]

    MAX_DAILY_TRADES = 3
    MAX_DAILY_PIPS   = 200.0
    MIN_DAILY_PIPS   = -100.0
    SR_TOL_PIPS      = 5       # within 5 pips of S/R level
    SL_PIPS          = 12
    TP_PIPS          = 12
    MIN_CONFIDENCE   = 60

    def analyze(
        self,
        df:           pd.DataFrame,
        symbol:       str = "",
        timeframe:    int = 15,
        index:        int = -1,
        indicators:   Optional[Dict] = None,
        df_h4:        Optional[pd.DataFrame] = None,
        df_h1:        Optional[pd.DataFrame] = None,
        df_m5:        Optional[pd.DataFrame] = None,
        current_time: Optional[datetime] = None,
        **kwargs,
    ) -> StrategySignal:

        def _hold(reasons: List[str], conf: float = 0.0) -> StrategySignal:
            return StrategySignal(signal=Signal.HOLD, confidence=conf,
                                  reasons=reasons, metadata={})

        # Jour de référence = date des données (audit P2), pas l'horloge murale
        try:
            _ts = df.index[-1]
            day_iso = (
                _ts.date().isoformat()
                if hasattr(_ts, "date")
                else pd.Timestamp(_ts).date().isoformat()
            )
        except Exception:
            day_iso = date.today().isoformat()

        _DailyState.cleanup_old(day_iso)
        state = _DailyState.get(symbol, day_iso)
        pip   = _pip_size(symbol)

        # ── Daily limits ──────────────────────────────────────────────────
        if state["trades"] >= self.MAX_DAILY_TRADES:
            return _hold([f"CHOON: daily trade limit reached ({self.MAX_DAILY_TRADES})"])
        if state["pips"] >= self.MAX_DAILY_PIPS:
            return _hold([f"CHOON: daily pip target hit (+{state['pips']:.0f} pips)"])
        if state["pips"] <= self.MIN_DAILY_PIPS:
            return _hold([f"CHOON: daily loss limit hit ({state['pips']:.0f} pips)"])

        # ── Session check ─────────────────────────────────────────────────
        ts = df.index[-1] if hasattr(df.index[-1], "hour") else datetime.now(timezone.utc)
        ok, sess = _session_ok_scalp(ts)
        if not ok:
            return _hold([f"CHOON: off-hours ({sess}) — only London/NY open"])

        # ── STEP 1: H1 EMA20 bias ─────────────────────────────────────────
        h1 = df_h1 if df_h1 is not None and len(df_h1) >= 25 else \
             (df_h4 if df_h4 is not None else df)
        ema20_h1    = _ema(h1["close"], 20)
        v_ema20     = float(ema20_h1.iloc[-1])
        close_h1    = float(h1["close"].iloc[-1])
        direction   = "LONG" if close_h1 > v_ema20 else "SHORT"
        reasons: List[str] = []

        reasons.append(f"Step1 OK: H1 EMA20={v_ema20:.4g} price={close_h1:.4g} → {direction}")

        # ── STEP 2: Nearest S/R level ─────────────────────────────────────
        sr_from_h1  = _sr_levels(h1, lb=5)
        round_levels = _nearest_round_levels(close_h1, pip)
        all_levels  = sorted(set(sr_from_h1 + round_levels))
        tol         = pip * self.SR_TOL_PIPS
        current_m5  = float(df["close"].iloc[-1])

        nearest_sr: Optional[float] = None
        for lvl in all_levels:
            if abs(current_m5 - lvl) <= tol:
                nearest_sr = lvl
                break
        # More relaxed: find closest level within 3× tolerance
        if nearest_sr is None and all_levels:
            nearest_sr = min(all_levels, key=lambda x: abs(x - current_m5))
            if abs(current_m5 - nearest_sr) > tol * 3:
                return _hold(
                    reasons + [f"CHOON Step2: price {current_m5:.4g} not near any S/R level"],
                    conf=15,
                )

        reasons.append(f"Step2 OK: S/R level at {nearest_sr:.4g} (within {tol / pip:.0f} pips)")

        # ── STEP 3: BB + RSI divergence on M5 ────────────────────────────
        m5 = df_m5 if df_m5 is not None and len(df_m5) >= 25 else df
        close_m5 = m5["close"]
        bb_up, bb_mid, bb_lo = _bollinger(close_m5, n=20, k=2.0)
        rsi_m5               = _rsi(close_m5, 14)

        v_bb_up  = float(bb_up.iloc[-1])
        v_bb_lo  = float(bb_lo.iloc[-1])
        v_rsi    = float(rsi_m5.iloc[-1])
        v_close  = float(close_m5.iloc[-1])

        # BB touch
        bb_touch = (direction == "SHORT" and v_close >= v_bb_up * 0.999) or \
                   (direction == "LONG"  and v_close <= v_bb_lo * 1.001)

        # RSI divergence
        rsi_div = _rsi_divergence_scalp(m5, rsi_m5, direction, lb=12)

        if not bb_touch:
            return _hold(
                reasons + [
                    f"CHOON Step3: BB not touched (price={v_close:.4g} "
                    f"BB_up={v_bb_up:.4g} BB_lo={v_bb_lo:.4g})"
                ],
                conf=25,
            )

        if not rsi_div:
            return _hold(
                reasons + [f"CHOON Step3: no RSI divergence (RSI={v_rsi:.1f})"],
                conf=35,
            )

        reasons.append(
            f"Step3 OK: BB touch + RSI divergence (RSI={v_rsi:.1f} "
            f"BB_up={v_bb_up:.4g} BB_lo={v_bb_lo:.4g})"
        )

        # ── STEP 4: Bounce confirmation (last candle in reversal direction) ──
        if len(m5) >= 2:
            last_body = float(m5["close"].iloc[-1]) - float(m5["open"].iloc[-1])
            bounce = (direction == "LONG"  and last_body > 0) or \
                     (direction == "SHORT" and last_body < 0)
            if bounce:
                reasons.append(f"Step4 OK: bounce candle confirmed ({direction})")
            else:
                reasons.append("Step4 PARTIAL: waiting for bounce candle")
        else:
            bounce = False

        # ── Entry / SL / TP ────────────────────────────────────────────────
        entry    = current_m5
        sl_dist  = pip * self.SL_PIPS
        tp_dist  = pip * self.TP_PIPS

        sl = (entry - sl_dist) if direction == "LONG" else (entry + sl_dist)
        tp = (entry + tp_dist) if direction == "LONG" else (entry - tp_dist)
        rr = tp_dist / sl_dist

        confidence = (
            55
            + (10 if rsi_div else 0)
            + (10 if bb_touch else 0)
            + (10 if bounce else 0)
            + (5  if abs(current_m5 - nearest_sr) < tol else 0)
        )
        confidence = round(min(confidence, 95.0), 1)

        if confidence < self.MIN_CONFIDENCE:
            return _hold(
                reasons + [f"CHOON: confidence {confidence:.0f}% too low"],
                conf=confidence,
            )

        sig = Signal.BUY if direction == "LONG" else Signal.SELL
        reasons.append(
            f"CHOON {direction} entry={entry:.4g} SL={sl:.4g} TP={tp:.4g} "
            f"conf={confidence:.0f}% daily_trades={state['trades']}"
        )

        # Audit P2 : le cap journalier était mort — record_trade n'était jamais
        # appelé (state["trades"] restait 0 → MAX_DAILY_TRADES jamais atteint).
        # Compté à l'émission du signal (même sémantique que TREND_RSI).
        _DailyState.record_trade(symbol, day=day_iso)

        return StrategySignal(
            signal=sig,
            confidence=confidence,
            entry_price=entry,
            stop_loss=sl,
            take_profit=tp,
            risk_reward_ratio=round(rr, 2),
            reasons=reasons,
            metadata={
                "sr_level":          round(nearest_sr, 5),
                "bb_upper":          round(v_bb_up, 5),
                "bb_lower":          round(v_bb_lo, 5),
                "rsi_divergence":    rsi_div,
                "daily_trades_count": state["trades"],
                "daily_pips":         state["pips"],
                "session":            sess,
            },
        )
