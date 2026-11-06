"""
MOMENTUM_CROSS_ASSET — Monthly rebalancing 12-1 month momentum strategy.

Symbols ranked:  EURUSD, GBPUSD, USDJPY, XAUUSD, NAS100, US30
Rebalance:       First weekday of each month at 01:00 server time only
Momentum:        (Price[t-21d] - Price[t-252d]) / Price[t-252d]
                 (12-month return, skipping last month = "12-1 momentum")
Selection:
  TOP 2   → LONG
  BOTTOM 2 → SHORT
  Middle  → HOLD

Risk per position: 0.5% of account (hardcoded in reason; paper engine uses account.risk_pct)
SL/TP:   3% stop, 9% take profit (3:1 RR)

FIX 4: Strict rebalance guard — first weekday AND REBALANCE_HOUR (server clock)
       MongoDB tracking prevents duplicate signals within same month.

Requires D1 data:
  • Main symbol: passed as `df_d1` via extra_kwargs from paper_monitor
  • All other basket symbols: passed as `df_basket` dict {symbol: df_d1}
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from ..base_strategy import BaseStrategy, Signal, StrategySignal
from ..strategy_factory import StrategyFactory


# ── Constants ─────────────────────────────────────────────────────────────────

MOMENTUM_SYMBOLS = [
    "EURUSD", "GBPUSD", "USDJPY", "XAUUSD", "US100.cash", "US30.cash",
    "GBPJPY", "EURJPY", "AUDUSD", "NZDUSD", "XAGUSD",
]
MOMENTUM_DAYS    = 252    # ~12 months of trading days
SKIP_DAYS        = 21     # skip last month (12-1 momentum = avoid reversal)
REBALANCE_HOUR   = 1
MIN_DAYS         = 80     # minimum bars required to compute a score


# ── Helpers ───────────────────────────────────────────────────────────────────

def _momentum_score(close: pd.Series) -> Optional[float]:
    """
    12-1 month momentum = (close[-21] - close[-252]) / close[-252]
    Falls back to longest available window if < 252 bars.
    """
    n = len(close)
    if n < MIN_DAYS:
        return None

    # Reference price: 12 months ago (or start of data)
    ref_idx = min(MOMENTUM_DAYS, n - 1)
    p_ref   = float(close.iloc[-ref_idx])

    # Current momentum point: 1 month ago (avoid last-month reversal)
    cur_idx = min(SKIP_DAYS, n - 1)
    p_cur   = float(close.iloc[-cur_idx])

    if p_ref <= 0:
        return None
    return (p_cur - p_ref) / p_ref


# ── Strategy ──────────────────────────────────────────────────────────────────

@StrategyFactory.register("MOMENTUM_CROSS_ASSET")
class MomentumCrossAssetStrategy(BaseStrategy):
    """
    Monthly cross-asset momentum portfolio.
    Long top-2 performers, short bottom-2 performers across 6 major instruments.

    D1 data required for all basket symbols via df_d1 + df_basket kwargs.
    Only generates signals during the first 5 days of each month.
    """

    MAX_SIGNALS_PER_DAY = 1  # monthly: never more than one a day

    SUPPORTED_SYMBOLS = MOMENTUM_SYMBOLS

    LONG_SLOTS    = 2
    SHORT_SLOTS   = 2
    SL_PCT        = 0.03   # 3% stop
    TP_PCT        = 0.09   # 9% TP → 3:1 RR
    MIN_CONF      = 50

    def analyze(
        self,
        df:           pd.DataFrame,
        symbol:       str = "",
        timeframe:    int = 15,
        index:        int = -1,
        indicators:   Optional[Dict] = None,
        df_d1:        Optional[pd.DataFrame] = None,
        df_basket:    Optional[Dict[str, pd.DataFrame]] = None,
        current_time: Optional[datetime] = None,
        **kwargs,
    ) -> StrategySignal:

        def _hold(reasons: List[str], conf: float = 0.0) -> StrategySignal:
            return StrategySignal(
                signal=Signal.HOLD, confidence=conf, reasons=reasons, metadata={}
            )

        sym     = symbol or self.symbol
        reasons: List[str] = []
        now     = current_time or datetime.now(timezone.utc)

        # ── Rebalance once a month: first weekday, 01:00 server. Hour 0 has no bar on gold, silver
        # and indices (daily break), and a 1st falling on a weekend skipped the whole month.
        # ── FIX 4: Strict rebalance guard ───────────────
        # This ensures rebalance only triggers once per month
        first_weekday = 1 + {5: 2, 6: 1}.get(now.replace(day=1).weekday(), 0)
        if now.day != first_weekday:
            return _hold(
                [f"MOM_CROSS: day {now.day} — rebalance only on the first weekday of the month ({first_weekday})"],
                conf=5,
            )
        # A daily bar carries hour 0 (the backtest page defaults to D1). Two gaps: a weekend alone is one.
        daily_bars = len(df) >= 3 and min(df.index[-1] - df.index[-2], df.index[-2] - df.index[-3]) >= pd.Timedelta(days=1)
        if now.hour != REBALANCE_HOUR and not daily_bars:
            return _hold(
                [f"MOM_CROSS: hour {now.hour} — rebalance only at {REBALANCE_HOUR}:00 server"],
                conf=5,
            )

        # Get last rebalance date from kwargs (set by paper_monitor)
        last_rebalance = kwargs.get("last_rebalance_date")
        current_month = f"{now.year}-{now.month:02d}"

        if last_rebalance == current_month:
            return _hold(
                [f"MOM_CROSS: already rebalanced this month ({current_month})"],
                conf=5,
            )

        reasons.append(f"MOM_CROSS: rebalance triggered — {now.day}/{now.month}/{now.year} @ {now.hour}:00 UTC")

        # ── Gather D1 data ────────────────────────────────────────────────────
        # Prefer dedicated D1 df if provided, else fall back to main df
        primary_d1 = (
            df_d1
            if df_d1 is not None and len(df_d1) >= MIN_DAYS
            else (df if len(df) >= MIN_DAYS else None)
        )

        all_data: Dict[str, pd.DataFrame] = {}
        if primary_d1 is not None:
            all_data[sym] = primary_d1

        if df_basket:
            for s, d in df_basket.items():
                if d is not None and len(d) >= MIN_DAYS:
                    all_data[s] = d

        if len(all_data) < 3:
            return _hold(
                reasons + [
                    f"MOM_CROSS: only {len(all_data)} symbol(s) with sufficient D1 data "
                    f"(need ≥3). Received basket: {list(df_basket.keys()) if df_basket else []}"
                ],
                conf=10,
            )

        # ── Compute momentum scores ───────────────────────────────────────────
        momentum_scores: Dict[str, float] = {}
        for s, d in all_data.items():
            score = _momentum_score(d["close"])
            if score is not None:
                momentum_scores[s] = score

        if sym not in momentum_scores:
            return _hold(reasons + [f"MOM_CROSS: {sym} not scoreable — insufficient D1 data"])

        if len(momentum_scores) < 3:
            return _hold(
                reasons + [f"MOM_CROSS: only {len(momentum_scores)} scored symbols — need ≥3"]
            )

        # ── Rank and select ───────────────────────────────────────────────────
        sorted_syms = sorted(momentum_scores, key=momentum_scores.get)
        top_long    = sorted_syms[-self.LONG_SLOTS:]
        top_short   = sorted_syms[:self.SHORT_SLOTS]
        rank        = sorted_syms.index(sym) + 1
        total       = len(sorted_syms)
        score       = momentum_scores[sym]

        reasons.append(
            f"MOM_CROSS: {sym} rank {rank}/{total}, momentum={score:+.2%}"
        )
        reasons.append(
            f"MOM_CROSS: LONG={top_long} | SHORT={top_short}"
        )

        # Log top scores for context
        top_str = " | ".join(
            f"{s}={v:+.1%}"
            for s, v in sorted(momentum_scores.items(), key=lambda x: x[1], reverse=True)
        )
        reasons.append(f"MOM_CROSS: all scores → {top_str}")

        entry = float(df["close"].iloc[-1])

        # ── Signal ────────────────────────────────────────────────────────────
        if sym in top_long and sym in top_short:
            return _hold(reasons + [f"MOM_CROSS: {sym} rank {rank}/{total} is in both lists — no edge"], conf=20)
        if sym in top_long:
            direction = "BUY"
            sl = entry * (1.0 - self.SL_PCT)
            tp = entry * (1.0 + self.TP_PCT)
        elif sym in top_short:
            direction = "SELL"
            sl = entry * (1.0 + self.SL_PCT)
            tp = entry * (1.0 - self.TP_PCT)
        else:
            return _hold(
                reasons + [f"MOM_CROSS: {sym} rank {rank}/{total} — not in top/bottom {self.LONG_SLOTS}"],
                conf=20,
            )

        # ── Confidence ────────────────────────────────────────────────────────
        rank_extreme = (rank / total) if direction == "BUY" else (1.0 - rank / total)
        score_bonus  = min(abs(score) * 100, 20)  # stronger momentum → more confident
        data_bonus   = min((len(momentum_scores) - 3) * 3, 9)

        confidence = round(
            min(45 + rank_extreme * 35 + score_bonus + data_bonus, 92), 1
        )

        if confidence < self.MIN_CONF:
            return _hold(
                reasons + [f"MOM_CROSS: confidence {confidence:.0f}% below threshold"],
                conf=confidence,
            )

        rr = self.TP_PCT / self.SL_PCT  # 3.0

        reasons.append(
            f"MOM_CROSS {direction}: entry={entry:.5g} SL={sl:.5g} TP={tp:.5g} "
            f"RR={rr:.1f} conf={confidence:.0f}%"
        )

        return StrategySignal(
            signal=Signal.BUY if direction == "BUY" else Signal.SELL,
            confidence=confidence,
            entry_price=entry,
            stop_loss=sl,
            take_profit=tp,
            risk_reward_ratio=rr,
            reasons=reasons,
            metadata={
                "momentum_score":  round(score, 5),
                "rank":            rank,
                "total_symbols":   total,
                "direction":       direction,
                "top_long":        top_long,
                "top_short":       top_short,
                "rebalance_month": f"{now.year}-{now.month:02d}",
                "all_momentum": {
                    s: round(v, 5)
                    for s, v in sorted(
                        momentum_scores.items(), key=lambda x: x[1], reverse=True
                    )
                },
            },
        )
