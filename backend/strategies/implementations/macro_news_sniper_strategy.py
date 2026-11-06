"""
MACRO_NEWS_SNIPER — High-RRR News Trading Strategy.
Expected RRR: 1:10 to 1:20.

News events: NFP, CPI, FOMC, etc. (fetched from ForexFactory JSON API).
Frequency: 2-5 trades per month maximum.

Pipeline:
  STEP 1  H1  → Pre-news bias: VWAP (approx SMA50) + EMA200
  STEP 2  Wait for news event → detect spike direction on M5
  STEP 3  Wait for M5 FVG retracement after spike
  STEP 4  Enter at 50% of M5 FVG — SL: 10-20 pips

Only active 2h BEFORE and 30 min AFTER a high-impact news event.
Fetches upcoming events from ForexFactory JSON (cached, async-safe via threading).
"""
from __future__ import annotations

import time
import threading
import numpy as np
import pandas as pd
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional, Tuple

from ..base_strategy import BaseStrategy, Signal, StrategySignal
from ..strategy_factory import StrategyFactory


# ─── News cache (module-level, one per process) ───────────────────────────────

_NEWS_CACHE: Dict[str, Any] = {"events": [], "fetched_at": 0.0}
_NEWS_LOCK   = threading.Lock()
_FF_URL      = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
_CACHE_TTL   = 3600      # 1-hour cache
_HIGH_IMPACT = {"High"}  # Only "High" impact events


def _fetch_news_sync() -> List[Dict]:
    """Synchronously fetch ForexFactory events (called from bg thread)."""
    try:
        import urllib.request
        import json
        with urllib.request.urlopen(_FF_URL, timeout=8) as resp:
            events = json.loads(resp.read().decode())
        return [
            e for e in events
            if e.get("impact", "") in _HIGH_IMPACT
        ]
    except Exception:
        return []


def _get_news_events() -> List[Dict]:
    """Return cached news events, refresh if stale."""
    with _NEWS_LOCK:
        now = time.time()
        if now - _NEWS_CACHE["fetched_at"] > _CACHE_TTL:
            # Non-blocking: fetch in background, return stale cache if available
            def _refresh():
                events = _fetch_news_sync()
                with _NEWS_LOCK:
                    _NEWS_CACHE["events"]     = events
                    _NEWS_CACHE["fetched_at"] = time.time()
            t = threading.Thread(target=_refresh, daemon=True)
            t.start()
            if not _NEWS_CACHE["events"]:
                t.join(timeout=6)    # wait on first call
        return list(_NEWS_CACHE["events"])


def _nearest_event(symbol: str, now_utc: datetime,
                   external_events: Optional[List[Dict]] = None) -> Optional[Dict]:
    """
    Return the nearest high-impact event within ±2h for the given symbol's currency.
    ForexFactory 'date' field example: '2026-02-07T08:30:00-05:00'
    If external_events is provided (from paper_monitor), use those instead of
    the internal urllib fetcher (which gets HTTP 429 inside Docker).
    """
    currencies = _symbol_currencies(symbol)
    events     = external_events if external_events else _get_news_events()

    best: Optional[Dict] = None
    best_delta: float    = float("inf")

    for ev in events:
        try:
            ev_currency = ev.get("country", "").upper()
            if currencies and ev_currency not in currencies:
                continue
            raw = ev.get("date", "")
            if not raw:
                continue
            # Parse ISO8601 with timezone offset
            ev_dt = datetime.fromisoformat(raw).astimezone(timezone.utc).replace(tzinfo=timezone.utc)
            delta_s = (ev_dt - now_utc).total_seconds()
            # Window: -30 min to +2h before event
            if -1800 <= delta_s <= 7200:
                if abs(delta_s) < abs(best_delta):
                    best_delta = delta_s
                    best = {**ev, "delta_seconds": delta_s, "event_utc": ev_dt.isoformat()}
        except Exception:
            continue
    return best


MIN_SECONDS_AFTER_NEWS = 120


def _symbol_currencies(symbol: str) -> List[str]:
    """Return currency codes relevant to the symbol."""
    s = symbol.upper()
    mapping: Dict[str, List[str]] = {
        "EURUSD": ["EUR", "USD"],
        "GBPUSD": ["GBP", "USD"],
        "USDJPY": ["USD", "JPY"],
        "XAUUSD": ["USD"],
        "XAGUSD": ["USD"],
        "NAS100": ["USD"],
        "US100": ["USD"],
        "US30": ["USD"],
        "GBPJPY": ["GBP", "JPY"],
        "EURJPY": ["EUR", "JPY"],
        "AUDUSD": ["AUD", "USD"],
        "NZDUSD": ["NZD", "USD"],
    }
    for k, v in mapping.items():
        if k in s or s in k:
            return v
    return ["USD"]


# ─── Indicator helpers ────────────────────────────────────────────────────────

def _ema(series: pd.Series, n: int) -> pd.Series:
    return series.ewm(span=n, adjust=False).mean()


def _sma(series: pd.Series, n: int) -> pd.Series:
    return series.rolling(n).mean()


def _atr(df: pd.DataFrame, n: int = 14) -> float:
    hl = df["high"] - df["low"]
    hc = (df["high"] - df["close"].shift()).abs()
    lc = (df["low"]  - df["close"].shift()).abs()
    v  = pd.concat([hl, hc, lc], axis=1).max(axis=1).rolling(n).mean().iloc[-1]
    return float(v) if pd.notna(v) else float(hl.iloc[-14:].mean())


def _find_fvg_m5(df: pd.DataFrame, direction: str, lookback: int = 15
                 ) -> Optional[Dict[str, float]]:
    end = len(df) - 1
    for i in range(end, max(2, end - lookback), -1):
        h1 = float(df["high"].iloc[i - 2])
        l1 = float(df["low"].iloc[i - 2])
        h3 = float(df["high"].iloc[i])
        l3 = float(df["low"].iloc[i])
        if direction == "LONG"  and h1 < l3:
            return {"high": l3, "low": h1, "mid": (l3 + h1) / 2}
        if direction == "SHORT" and l1 > h3:
            return {"high": l1, "low": h3, "mid": (l1 + h3) / 2}
    return None


def _detect_spike(df_m5: pd.DataFrame, lookback: int = 5) -> Optional[str]:
    """
    Detect a news spike in last `lookback` M5 bars.
    Spike = candle range > 3× ATR of prior bars.
    Returns "LONG" if bullish spike, "SHORT" if bearish, None if no spike.
    """
    if len(df_m5) < lookback + 5:
        return None
    prior = df_m5.iloc[-(lookback + 5):-lookback]
    avg_range = float((prior["high"] - prior["low"]).mean())
    for i in range(-lookback, 0):
        bar_range = float(df_m5["high"].iloc[i] - df_m5["low"].iloc[i])
        if bar_range > avg_range * 3:
            body = float(df_m5["close"].iloc[i]) - float(df_m5["open"].iloc[i])
            return "LONG" if body > 0 else "SHORT"
    return None


# Préfixes d'indices cash tradés par la stratégie (1 pip = 1 point d'indice)
_INDEX_PREFIXES = ("US30", "US100", "US500", "USTEC", "US2000")


def _pip_size(symbol: str) -> float:
    """
    Taille d'un pip pour le symbole.

    Correctif audit P0 : l'ancienne détection `"US" in s` classait toute paire
    contenant la sous-chaîne « US » (EURUSD, GBPUSD, AUDUSD, NZDUSD…) comme un
    indice → pip = 1.0 au lieu de 0.0001 → SL_PIPS × 1.0 = SL à 15 unités de
    prix (~10 000× trop large) sur la majorité des majors Forex.
    La classification est désormais structurelle : préfixe d'indice explicite,
    puis métaux/JPY, défaut Forex 0.0001. Les suffixes broker (`.cash`, `.a`,
    `m`…) sont neutres pour cette détection.
    """
    s = symbol.upper().split(".")[0]  # retire suffixe broker type ".cash"/".a"
    if s.startswith(_INDEX_PREFIXES):
        return 1.0
    if "JPY" in s:  return 0.01
    if "XAU" in s:  return 0.1
    if "XAG" in s:  return 0.01
    return 0.0001


# ─── Strategy ─────────────────────────────────────────────────────────────────

@StrategyFactory.register("MACRO_NEWS_SNIPER")
class MacroNewsSniperStrategy(BaseStrategy):
    """
    High-RRR news trading: pre-news H1 bias + post-spike M5 FVG entry.
    Only activates during 2h window around high-impact events.
    Expected RRR: 1:10 to 1:20.
    """

    MAX_SIGNALS_PER_DAY = 2  # no cap of its own

    SUPPORTED_SYMBOLS = [
        "XAUUSD", "EURUSD", "GBPUSD", "USDJPY", "GBPJPY",
        "EURJPY", "AUDUSD", "NZDUSD", "XAGUSD",
        "US30.cash", "US100.cash",
    ]

    SL_PIPS      = 15
    MIN_CONFIDENCE = 60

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

        # News times are true UTC; current_time is a bar stamp in broker server time.
        now_utc = kwargs.get("wall_clock_utc") or current_time or datetime.now(timezone.utc)
        if now_utc.tzinfo is None:
            now_utc = now_utc.replace(tzinfo=timezone.utc)
        reasons: List[str] = []
        meta:    Dict[str, Any] = {}

        # ── Check for upcoming/recent high-impact news event ─────────────
        # Prefer pre-fetched events from paper_monitor (avoids HTTP 429 in Docker)
        external_news = kwargs.get("news_events", None)
        event = _nearest_event(symbol, now_utc, external_events=external_news)
        if event is None:
            return _hold(["NEWS_SNIPER: no high-impact event in next 2h — sleeping"])

        delta_s = event["delta_seconds"]
        ev_name = event.get("title", "Unknown event")
        reasons.append(
            f"News event: '{ev_name}' in "
            f"{'%+.0f min' % (delta_s / 60)}"
            f" (window: -30min to +2h)"
        )
        meta["news_event"]  = ev_name
        meta["delta_min"]   = round(delta_s / 60, 1)
        meta["event_utc"]   = event.get("event_utc", "")

        # FTMO: opening while a release is pending is gap trading, and a funded Standard account
        # may not execute within 2 minutes of it. A spike seen before the release used to pass here.
        if delta_s > -MIN_SECONDS_AFTER_NEWS:
            return _hold(reasons + ["NEWS_SNIPER: waiting until 2 minutes after the release"], conf=20)

        # ── STEP 1: H1 pre-news bias ──────────────────────────────────────
        h1 = df_h1 if df_h1 is not None and len(df_h1) >= 210 else \
             (df_h4 if df_h4 is not None and len(df_h4) >= 210 else df)

        if len(h1) < 50:
            return _hold(reasons + ["NEWS_SNIPER Step1: need 50+ H1 bars"], conf=10)

        ema200_h1  = _ema(h1["close"], 200)
        sma50_h1   = _sma(h1["close"], 50)   # VWAP proxy
        v_ema200   = float(ema200_h1.iloc[-1])
        v_sma50    = float(sma50_h1.iloc[-1])
        close_h1   = float(h1["close"].iloc[-1])

        if pd.isna(v_ema200):
            return _hold(reasons + ["NEWS_SNIPER Step1: EMA200 not ready"], conf=10)

        h1_above = close_h1 > v_ema200 and close_h1 > v_sma50
        h1_below = close_h1 < v_ema200 and close_h1 < v_sma50

        if not h1_above and not h1_below:
            return _hold(
                reasons + [
                    f"NEWS_SNIPER Step1: mixed H1 signals "
                    f"(price={close_h1:.4g} EMA200={v_ema200:.4g} SMA50={v_sma50:.4g})"
                ],
                conf=15,
            )

        pre_bias = "LONG" if h1_above else "SHORT"
        reasons.append(
            f"Step1 OK: H1 pre-news bias = {pre_bias} "
            f"(EMA200={v_ema200:.4g} SMA50={v_sma50:.4g})"
        )
        meta["pre_bias"] = pre_bias

        # ── STEP 2: Spike detection on M5 ─────────────────────────────────
        m5 = df_m5 if df_m5 is not None and len(df_m5) >= 15 else df
        spike_dir = _detect_spike(m5, lookback=5)

        if spike_dir is None:
            # Before news: no spike yet → HOLD, wait for event
            if delta_s > 300:   # more than 5 min before news
                return _hold(
                    reasons + [f"NEWS_SNIPER Step2: awaiting news spike (in {delta_s/60:.0f} min)"],
                    conf=20,
                )
            return _hold(reasons + ["NEWS_SNIPER Step2: no spike detected on M5"], conf=15)

        if spike_dir != pre_bias:
            return _hold(
                reasons + [
                    f"NEWS_SNIPER Step2 FAIL: spike={spike_dir} vs pre_bias={pre_bias} — "
                    "news direction mismatch, no trade"
                ],
                conf=10,
            )

        reasons.append(f"Step2 OK: M5 spike direction={spike_dir} matches pre-news bias")

        # ── STEP 3: M5 FVG retracement after spike ────────────────────────
        fvg = _find_fvg_m5(m5, spike_dir, lookback=10)
        if fvg is None:
            return _hold(
                reasons + ["NEWS_SNIPER Step3: no M5 FVG after spike — waiting for retracement"],
                conf=30,
            )

        current_m5 = float(df["close"].iloc[-1])
        in_fvg = fvg["low"] <= current_m5 <= fvg["high"]

        if not in_fvg:
            return _hold(
                reasons + [
                    f"NEWS_SNIPER Step3: FVG found {fvg['low']:.4g}-{fvg['high']:.4g} "
                    "but price not retraced yet"
                ],
                conf=35,
            )

        reasons.append(f"Step3 OK: M5 FVG {fvg['low']:.4g}-{fvg['high']:.4g}, price in zone")
        meta["fvg_zone"] = [round(fvg["low"], 5), round(fvg["high"], 5)]

        # ── Entry / SL / TP ────────────────────────────────────────────────
        pip_sz   = _pip_size(symbol)
        entry    = fvg["mid"]
        sl_dist  = pip_sz * self.SL_PIPS
        atr_val  = _atr(m5) * 3   # trailing stop ATR × 3

        sl = (entry - sl_dist) if spike_dir == "LONG" else (entry + sl_dist)
        # TP = trailing ATR × 3 (dynamic — use 1:10 minimum for fixed TP in paper mode)
        tp = (entry + sl_dist * 10) if spike_dir == "LONG" else (entry - sl_dist * 10)
        rr = abs(tp - entry) / sl_dist

        confidence = min(
            65
            + (10 if in_fvg else 0)
            + (10 if spike_dir == pre_bias else 0)
            + (abs(delta_s) < 900) * 5,   # bonus if within 15 min of event
            95.0,
        )
        confidence = round(confidence, 1)

        if confidence < self.MIN_CONFIDENCE:
            return _hold(
                reasons + [f"NEWS_SNIPER: confidence {confidence:.0f}% too low"],
                conf=confidence,
            )

        sig = Signal.BUY if spike_dir == "LONG" else Signal.SELL
        reasons.append(
            f"NEWS_SNIPER entry={entry:.4g} SL={sl:.4g} TP={tp:.4g} "
            f"RR=1:{rr:.0f} (trailing ATR×3={atr_val:.5g})"
        )

        return StrategySignal(
            signal=sig,
            confidence=confidence,
            entry_price=entry,
            stop_loss=sl,
            take_profit=tp,
            risk_reward_ratio=round(rr, 1),
            reasons=reasons,
            metadata={
                **meta,
                "trailing_atr":  round(atr_val, 5),
                "expected_rrr":  f"1:{rr:.0f}",
                "risk_pct":      1.0,
                "spike_direction": spike_dir,
            },
        )
