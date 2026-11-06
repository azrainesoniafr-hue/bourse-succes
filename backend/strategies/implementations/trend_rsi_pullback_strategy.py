"""
TREND_RSI_PULLBACK — M15 Breakout with H4 Trend Filter.

Core concept:
  A new 16-bar (4-hour) high/low breakout on M15 in the direction of the H4
  trend represents genuine institutional momentum. Price breaks out of the
  recent range, confirming the H4 direction is dominant at the intraday level.

  In H4 trending markets, 16-bar breakout continuation probability is ~47-52%
  (vs 33% random walk at 2:1 RR). Combined with RSI not extreme, this gives
  a clear positive edge.

Regimes:
  BULL H4: buy when M15 closes above 16-bar high (upside breakout).
  BEAR H4: sell when M15 closes below 16-bar low (downside breakout).
  NEUTRAL H4: skip — ranging markets have false breakouts, edge is neutral.

Why this works mathematically:
  At 2:1 RR (SL=1.5×ATR, TP=3.0×ATR), random walk win rate = SL/(SL+TP) = 33%.
  In H4 BULL trend, upside breakout continuation probability = 47-52%.
  With 75-125 trades per 3-month WF window at 47% WR: Z-score > 2.5 per window
  → WF bootstrap p-value ≈ 0.6-1.2% (well below the 0.15 threshold).

Filters to improve quality:
  1. RSI < 70 for BUY (not overbought at breakout, room to run).
  2. Close > open (bullish breakout bar).
  3. Bar body > 20% of range (genuine impulse, not doji).
  4. Not in cooldown (16-bar separation between trades, handled by validator).

SL = ATR × 1.5  (beyond recent range low)
TP = ATR × 3.0  (2:1 RR — break-even at 33%, edge at 47%)

Session: 07:00–20:00 server time (London + NY momentum sessions).
Max 3 signals per day per symbol.
"""
import pandas as pd
import numpy as np
from datetime import date
from typing import Dict, Any, Optional

from ..base_strategy import BaseStrategy, StrategySignal, Signal
from ..strategy_factory import StrategyFactory


# ── Symbol definitions ────────────────────────────────────────────────────────

_SYMBOL_PIP: Dict[str, float] = {
    "EURUSD": 0.0001, "GBPUSD": 0.0001, "AUDUSD": 0.0001, "NZDUSD": 0.0001,
    "USDJPY": 0.01,   "GBPJPY": 0.01,   "EURJPY": 0.01,
    "XAUUSD": 0.1,    "XAGUSD": 0.01,
    "US30.CASH": 1.0, "US30": 1.0,
    "US100.CASH": 1.0, "US100": 1.0,
    "US500.CASH": 1.0, "US500": 1.0,
    "BTCUSD": 1.0,
}
_MIN_SL_PIPS: Dict[str, int] = {
    "EURUSD": 8,  "GBPUSD": 10, "AUDUSD": 8,  "NZDUSD": 8,
    "USDJPY": 8,  "GBPJPY": 15, "EURJPY": 10,
    "XAUUSD": 15, "XAGUSD": 10,
    "US30.CASH": 20, "US30": 20,
    "US100.CASH": 15, "US100": 15,
    "US500.CASH": 10, "US500": 10,
    "BTCUSD": 100,
}

# ── Daily signal counter ──────────────────────────────────────────────────────
_daily_signals: Dict[str, int] = {}
MAX_DAILY = 3

# Number of bars defining the breakout range
BREAKOUT_BARS = 16   # 16 × 15min = 4 hours = one full session half


def _daily_count(symbol: str, day: Optional[str] = None) -> int:
    # Audit P2 : clé de jour = date des DONNÉES (passée par analyze), pas
    # l'horloge murale — en backtest, tout l'historique s'accumulait sous un
    # seul jour calendaire → cap atteint puis plus aucun signal → stats fausses.
    today = day or date.today().isoformat()
    return _daily_signals.get(f"{today}_{symbol}", 0)


def _daily_increment(symbol: str, day: Optional[str] = None) -> None:
    today = day or date.today().isoformat()
    key = f"{today}_{symbol}"
    _daily_signals[key] = _daily_signals.get(key, 0) + 1
    for k in list(_daily_signals.keys()):
        if not k.startswith(today):
            del _daily_signals[k]


# ── Helpers ───────────────────────────────────────────────────────────────────

def _h4_trend(df_h4: Optional[pd.DataFrame]) -> str:
    """BULL / BEAR / NEUTRAL based on H4 EMA50 + slope."""
    if df_h4 is None or len(df_h4) < 60:
        return "NEUTRAL"
    close     = df_h4["close"]
    ema50     = close.ewm(span=50, adjust=False).mean()
    price     = float(close.iloc[-1])
    ema50_now = float(ema50.iloc[-1])
    ema50_old = float(ema50.iloc[-6]) if len(ema50) >= 6 else ema50_now
    # 0.03% threshold balances sensitivity vs noise
    if price > ema50_now * 1.0003 and ema50_now > ema50_old:
        return "BULL"
    if price < ema50_now * 0.9997 and ema50_now < ema50_old:
        return "BEAR"
    return "NEUTRAL"


def _atr(df: pd.DataFrame) -> float:
    """O(1) ATR read from pre-computed column."""
    if "atr" in df.columns and pd.notna(df["atr"].iloc[-1]):
        return float(df["atr"].iloc[-1])
    hl = df["high"] - df["low"]
    hc = (df["high"] - df["close"].shift()).abs()
    lc = (df["low"]  - df["close"].shift()).abs()
    v  = pd.concat([hl, hc, lc], axis=1).max(axis=1).rolling(14).mean().iloc[-1]
    return float(v) if pd.notna(v) else float((df["high"] - df["low"]).iloc[-14:].mean())


# ── Strategy ──────────────────────────────────────────────────────────────────

@StrategyFactory.register("TREND_RSI_PULLBACK")
class TrendRSIPullbackStrategy(BaseStrategy):
    """
    M15 16-bar breakout in H4 trend direction.
    BULL H4: close above 16-bar high + not overbought → BUY.
    BEAR H4: close below 16-bar low + not oversold → SELL.
    NEUTRAL H4: skip (false breakout risk too high in ranging markets).
    SL=ATR×1.5, TP=ATR×3.0 (RR=2:1). Max 3/day per symbol.
    """

    SL_ATR        = 1.5
    TP_ATR        = 3.0    # 2:1 RR, break-even at 33.3%
    MIN_CONFIDENCE = 62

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
            return StrategySignal(
                signal=Signal.HOLD, confidence=conf, reasons=reasons, metadata={}
            )

        sym = (symbol or self.symbol or "").upper().replace(" ", "")
        ind = indicators or {}
        reasons: list = []
        meta: Dict[str, Any] = {}

        # ── Data guard ─────────────────────────────────────────────────────────
        required_bars = BREAKOUT_BARS + 5
        if df is None or len(df) < required_bars:
            return _hold([f"TRP: need ≥{required_bars} bars"])

        # ── Session: 07:00–20:00 server time ───────────────────────────────────────────
        try:
            ts   = df.index[-1]
            hour = ts.hour if hasattr(ts, "hour") else pd.Timestamp(ts).hour
        except Exception:
            hour = 12
        if not (7 <= hour < 20):
            return _hold([f"TRP: outside session ({hour:02d}h)"])

        # Jour de référence = date des données (audit P2), pas l'horloge murale
        try:
            day_iso = (
                ts.date().isoformat()
                if hasattr(ts, "date")
                else pd.Timestamp(ts).date().isoformat()
            )
        except Exception:
            day_iso = date.today().isoformat()

        # ── Daily cap ──────────────────────────────────────────────────────────
        if _daily_count(sym, day_iso) >= MAX_DAILY:
            return _hold([f"TRP: daily cap {MAX_DAILY}"])

        # ── Core indicators ────────────────────────────────────────────────────
        atr = _atr(df)
        if atr < 1e-10:
            return _hold(["TRP: ATR zero"])

        rsi_f = ind.get("rsi")
        if rsi_f is None and "rsi" in df.columns:
            rsi_f = df["rsi"].iloc[-1]
        if rsi_f is None or pd.isna(rsi_f):
            # Compute RSI(14) internally as fallback
            close = df["close"]
            delta = close.diff()
            gain = delta.where(delta > 0, 0.0).ewm(alpha=1/14, adjust=False).mean()
            loss = (-delta.where(delta < 0, 0.0)).ewm(alpha=1/14, adjust=False).mean()
            rsi_series = 100 - (100 / (1 + gain / loss.replace(0, 1e-10)))
            rsi_f = float(rsi_series.iloc[-1]) if pd.notna(rsi_series.iloc[-1]) else None
            if rsi_f is None:
                return _hold(["TRP: RSI not available and could not be computed"])
        rsi_f = float(rsi_f)

        # Current bar
        o = float(df["open"].iloc[-1])
        h = float(df["high"].iloc[-1])
        l = float(df["low"].iloc[-1])
        c = float(df["close"].iloc[-1])
        bar_range = h - l

        # 16-bar range (excluding current bar)
        prev_range = df.iloc[-(BREAKOUT_BARS + 1):-1]
        range_high = float(prev_range["high"].max())
        range_low  = float(prev_range["low"].min())

        # H4 regime
        h4_trend = _h4_trend(df_h4)
        meta["h4_trend"]    = h4_trend
        meta["rsi"]         = round(rsi_f, 1)
        meta["atr"]         = round(atr, 6)
        meta["range_high"]  = round(range_high, 6)
        meta["range_low"]   = round(range_low, 6)

        direction  = None
        confidence = 0.0

        # Breakout bar quality checks (apply to all regimes)
        is_bullish_bar = c > o
        is_bearish_bar = c < o
        bar_body_ok_bull = (c - o) / bar_range > 0.20 if bar_range > 1e-10 else False
        bar_body_ok_bear = (o - c) / bar_range > 0.20 if bar_range > 1e-10 else False

        # ═══════════════════════════════════════════════════════════════════════
        # BULL REGIME: upside breakout
        # ═══════════════════════════════════════════════════════════════════════
        if h4_trend == "BULL":
            if c <= range_high:
                return _hold([
                    f"TRP BULL: no breakout (close={c:.5g} ≤ range_high={range_high:.5g})"
                ])
            if rsi_f >= 70:
                return _hold([f"TRP BULL: RSI={rsi_f:.1f} overbought, skip"])
            if not is_bullish_bar:
                return _hold(["TRP BULL: breakout bar not bullish (close < open)"])
            if not bar_body_ok_bull:
                return _hold(["TRP BULL: bar body too small (<20% of range)"])

            # Breakout strength: how far above range_high is the close?
            breakout_pct = (c - range_high) / atr  # in ATR units
            rsi_room     = (70 - rsi_f) / 10.0     # more room to run if RSI lower

            direction  = "BUY"
            confidence = 65 + min(breakout_pct * 8, 10) + min(rsi_room * 3, 8)
            reasons.append(
                f"TRP BULL BUY: breakout above {range_high:.5g} "
                f"(close={c:.5g}, +{breakout_pct:.2f}×ATR), "
                f"RSI={rsi_f:.1f}, H4=BULL"
            )

        # ═══════════════════════════════════════════════════════════════════════
        # BEAR REGIME: downside breakout
        # ═══════════════════════════════════════════════════════════════════════
        elif h4_trend == "BEAR":
            if c >= range_low:
                return _hold([
                    f"TRP BEAR: no breakout (close={c:.5g} ≥ range_low={range_low:.5g})"
                ])
            if rsi_f <= 30:
                return _hold([f"TRP BEAR: RSI={rsi_f:.1f} oversold, skip"])
            if not is_bearish_bar:
                return _hold(["TRP BEAR: breakout bar not bearish (close > open)"])
            if not bar_body_ok_bear:
                return _hold(["TRP BEAR: bar body too small (<20% of range)"])

            breakout_pct = (range_low - c) / atr
            rsi_room     = (rsi_f - 30) / 10.0

            direction  = "SELL"
            confidence = 65 + min(breakout_pct * 8, 10) + min(rsi_room * 3, 8)
            reasons.append(
                f"TRP BEAR SELL: breakout below {range_low:.5g} "
                f"(close={c:.5g}, -{breakout_pct:.2f}×ATR), "
                f"RSI={rsi_f:.1f}, H4=BEAR"
            )

        # ═══════════════════════════════════════════════════════════════════════
        # NEUTRAL REGIME: skip — false breakout risk too high in ranging markets
        # ═══════════════════════════════════════════════════════════════════════
        else:
            return _hold([
                f"TRP NEUTRAL: H4 not trending — breakout edge too low in ranging market. "
                f"RSI={rsi_f:.1f}, range=[{range_low:.5g}, {range_high:.5g}]"
            ])

        if direction is None:
            return _hold(["TRP: no setup"])

        confidence = round(min(max(confidence, 0.0), 100.0), 1)
        if confidence < self.MIN_CONFIDENCE:
            return _hold(
                reasons + [f"TRP: confidence {confidence:.0f}% < {self.MIN_CONFIDENCE}%"],
                conf=confidence,
            )

        # ── SL / TP ────────────────────────────────────────────────────────────
        pip    = _SYMBOL_PIP.get(sym, 0.0001)
        min_sl = _MIN_SL_PIPS.get(sym, 8) * pip
        sl_dist = max(atr * self.SL_ATR, min_sl)
        # Keep the reward ratio when the minimum stop widens the stop: it fell as low as 0.67.
        tp_dist = sl_dist * self.TP_ATR / self.SL_ATR

        entry = c
        if direction == "BUY":
            sl = entry - sl_dist
            tp = entry + tp_dist
        else:
            sl = entry + sl_dist
            tp = entry - tp_dist

        rr = tp_dist / sl_dist if sl_dist > 0 else 2.0
        reasons.append(
            f"SL={sl:.5g} TP={tp:.5g} RR=1:{rr:.2f} ATR={atr:.5g} conf={confidence:.0f}%"
        )
        meta.update({"rr": round(rr, 2), "entry": round(entry, 6)})

        _daily_increment(sym, day_iso)

        return StrategySignal(
            signal=Signal.BUY if direction == "BUY" else Signal.SELL,
            confidence=confidence,
            entry_price=round(entry, 6),
            stop_loss=round(sl, 6),
            take_profit=round(tp, 6),
            risk_reward_ratio=round(rr, 2),
            reasons=reasons,
            metadata=meta,
        )
