"""
Research rules in paper: the 15 rules of the prop-firm study (PROP_*), the 3 US100 leads (LEAD_*) and the 4
published M1 scalping rules (SCALP_*), at the settings the research tested.

Why they are here: the owner asked on 2026-11-15 for every strategy discussed to run in paper. NONE IS
VALIDATED: research/prop_strategies/results/REPORT.md has each verdict (all rejected or unproven).

The rules are the research code itself (strategies/research/, copied), so a paper signal is the research
signal of the same bar. How one becomes a bot signal:
  - the rule runs on the closed bars plus flat future bars (the symbol's trading slots of the next two weeks),
    so that an entry decided for the next bar, and a time exit, land on real timestamps;
  - market entry decided for the next bar, or for the bar that just closed when the call comes late or when
    the market was shut before that bar (after a break or a weekend its open is not known): signal;
  - stop or limit order filled inside the bar that just closed: signal at market, one bar late (paper has
    no pending orders);
  - stop and target are the rule's; a rule without a target gets 20R, which the engines want;
  - time exit: metadata exit_server_time; exit on the rule's own signal: paper_monitor asks exit_due().
Differences with the research engine: entries are at the live price, the research news block (08:30, 10:00
New York, FOMC) is not applied (paper has its own), and future bars of BTCUSD skip weekends only if its last
four weeks did.

Paper only: LIVE_DISABLED_STRATEGIES lists every name of RULES.
"""
from typing import Any, Callable, Dict, Optional, Tuple

import numpy as np
import pandas as pd

from config.research_rules import INFO

from ..base_strategy import BaseStrategy, Signal, StrategySignal
from ..research import extra, rules
from ..research.market import Market
from ..strategy_factory import StrategyFactory

RR_PLACEHOLDER = 20.0
M15_BARS = 24_000          # 200 daily bars for the 200-day averages, and the averages settled
M1_BARS = 2_000

# research/prop_strategies/analysis.py DEFAULTS: the setting each rule was tested at
DEFAULTS = {
    "silver_bullet": dict(windows=(10,), rr=2.0, wait=4, hold=16),
    "turtle_soup": dict(session=(3, 6), rr=2.0, min_pen=0.0),
    "asian_breakout": dict(range=(3, 8), buffer=0.0, rr=2.0, sl="far"),
    "ny_orb": dict(or_min=30, sl="far", rr=2.0),
    "nr7": dict(setup="nr7", sl="far", rr=None, start=1),
    "williams_vb": dict(k=0.5, sl="open", rr=None, start=1),
    "ema_cross_adx": dict(fast=20, slow=50, adx=22, sl_atr=2.0, rr=None),
    "holy_grail": dict(adx=30, rr=2.0, tf="1h"),
    "donchian": dict(n=20, sl_atr=2.0, tf="4h"),
    "supertrend": dict(atr=10, mult=3.0, tf="1h"),
    "rsi2": dict(tf="1D", thr=10, sl_atr=3.0, sides="both"),
    "bollinger_mr": dict(tf="1h", n=20, k=2.0, sl_atr=2.5, session="all"),
    "ibs": dict(thr=0.2, exit="next", sl_atr=2.0, sides="long"),
    "night_mr": dict(n=20, k=2.0, sl_atr=2.0, window=(1, 7)),
    "ttm_squeeze": dict(kc=1.5, sl_atr=2.5, rr=None, tf="1h"),
}


def _prop(key: str) -> Callable:
    fn = rules.STRATEGIES[key][0]
    return lambda m, src: fn(m, DEFAULTS[key])


# rule(market, m15_history) -> research signal arrays
FUNCTIONS: Dict[str, Callable] = {
    **{f"PROP_{key.upper()}": _prop(key) for key in DEFAULTS},
    "LEAD_OVERNIGHT_US100": lambda m, src: extra.overnight(m),
    "LEAD_NOISE_AREA_US100": lambda m, src: extra.noise_area(m),
    "LEAD_FORMED_ORB_US100": lambda m, src: extra.formed_orb(m, src),
    "SCALP_VWAP_TREND_US100": lambda m, src: extra.vwap_trend(m, src),
    "SCALP_ORB5_US100": lambda m, src: extra.orb5(m),
    "SCALP_EMA_STOCH": lambda m, src: extra.ema_stoch(m),
    "SCALP_EMA_RSI": lambda m, src: extra.ema_rsi(m),
}
# name: (rule, bars it decides on (M15, M1, or M1C: cash session only, as the research files), symbols or None)
RULES: Dict[str, Tuple[Callable, str, Optional[Tuple[str, ...]]]] = {
    name: (FUNCTIONS[name], bars, only) for name, (bars, only, _) in INFO.items()}
assert set(FUNCTIONS) == set(INFO)
M1_RULES = {name for name, (_, bars, _) in RULES.items() if bars != "M15"}
LONG_M15 = {name for name, (_, bars, _) in RULES.items() if bars != "M1"}   # daily indicators: about 200 days of M15

# Names the factory scopes and clears per simulated day (StrategyFactory._scope_daily_state).
_daily_traded: Dict[Tuple[str, str, pd.Timestamp], bool] = {}   # entry bars already signalled
_daily_signals: Dict[Tuple[str, str, Any], int] = {}            # the research engine's max_per_day


def _naive(index) -> pd.DatetimeIndex:
    index = pd.DatetimeIndex(index)
    return index.tz_localize(None) if index.tz is not None else index


def _future(t: pd.DatetimeIndex, minutes: int, cash_only: bool) -> pd.DatetimeIndex:
    """The symbol's trading slots after its last bar: those seen in its last four weeks, else weekdays."""
    days = 15 if minutes >= 15 else 3
    grid = pd.date_range(t[-1] + pd.Timedelta(minutes=minutes), periods=days * 1440 // minutes, freq=f"{minutes}min")
    slot = lambda x: x.day_of_week * 1440 + x.hour * 60 + x.minute  # noqa: E731
    recent = t[t > t[-1] - pd.Timedelta(days=28)]
    if minutes >= 15 and t[-1] - t[0] >= pd.Timedelta(days=14):
        grid = grid[np.isin(slot(grid), np.unique(slot(recent)))]
    else:
        grid = grid[grid.day_of_week < 5]
    if cash_only:
        ny = grid - pd.Timedelta(hours=7)
        grid = grid[(ny.hour * 60 + ny.minute >= 570) & (ny.hour * 60 + ny.minute < 960)]
    return grid


def market_of(symbol: str, df: pd.DataFrame, minutes: int, cash_only: bool = False) -> Tuple[Market, int]:
    """Research Market of the closed bars plus flat future bars; and the number of real bars."""
    t = _naive(df.index)
    o, h, l, c = (df[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    if cash_only:
        ny = t - pd.Timedelta(hours=7)
        keep = ((ny.hour * 60 + ny.minute) >= 570) & ((ny.hour * 60 + ny.minute) < 960)
        t, o, h, l, c = t[keep], o[keep], h[keep], l[keep], c[keep]
    n = len(t)
    fut = _future(t, minutes, cash_only) if n else pd.DatetimeIndex([])
    flat = np.full(len(fut), c[-1] if n else np.nan)
    m = Market(symbol, t.append(fut), np.r_[o, flat], np.r_[h, flat], np.r_[l, flat], np.r_[c, flat])
    return m, n


def run_rule(name: str, symbol: str, df_m15: pd.DataFrame, df_m1: Optional[pd.DataFrame] = None):
    """The research signal arrays of a rule on the bot's bars: (sig, market, number of real bars)."""
    fn, bars, _ = RULES[name]
    src, n15 = market_of(symbol, df_m15, 15)
    if bars == "M15":
        return fn(src, src), src, n15
    m, n = market_of(symbol, df_m1, 1, cash_only=bars == "M1C")
    return fn(m, src), m, n


def exit_due(name: str, symbol: str, action: str, entry_bar: Optional[str], df_m15: pd.DataFrame,
             df_m1: Optional[pd.DataFrame] = None) -> bool:
    """Does the rule close a position opened at entry_bar, at the open of the next bar or of the one just closed?"""
    if df_m15 is None or len(df_m15) < 2 or (name in M1_RULES and (df_m1 is None or len(df_m1) < 2)):
        return False
    sig, m, n = run_rule(name, symbol, df_m15.iloc[-M15_BARS:], None if df_m1 is None else df_m1.iloc[-M1_BARS:])
    flags = sig["exit_long"] if str(action).upper() == "BUY" else sig["exit_short"]
    since = pd.Timestamp(entry_bar) if entry_bar else pd.Timestamp.min
    return any(0 <= j < len(flags) and flags[j] and m.t[j] > since for j in (n - 1, n))


def _hold(name: str, reason: str) -> StrategySignal:
    return StrategySignal(signal=Signal.HOLD, confidence=0.0, reasons=[f"{name}: {reason}"])


class ResearchRuleStrategy(BaseStrategy):
    """One research rule; RULE_NAME is set on each registered subclass."""

    RULE_NAME = ""

    def analyze(self, df: pd.DataFrame, index: int = -1, indicators: Optional[Dict[str, Any]] = None,
                df_m1: Optional[pd.DataFrame] = None, **kwargs) -> StrategySignal:
        name = self.RULE_NAME
        symbol = kwargs.get("symbol") or self.symbol
        _, bars, only = RULES[name]
        if only and symbol not in only:
            return _hold(name, f"runs on {', '.join(only)} only")
        if df is None or len(df) < 50 or not hasattr(df.index[-1], "hour"):
            return _hold(name, "not enough M15 bars")
        if bars != "M15" and (df_m1 is None or len(df_m1) < 50):
            return _hold(name, "not enough M1 bars")
        # what the paper fetches; the validation passes its whole history, which would be slow and no different
        df, df_m1 = df.iloc[-M15_BARS:], None if df_m1 is None else df_m1.iloc[-M1_BARS:]
        sig, m, n = run_rule(name, symbol, df, df_m1)
        entry, fill = sig["entry"], sig["entry_px"]
        # The next bar first, unless the market is shut until it opens (its open is unknown, the paper could not
        # fill): then the bar once closed. The bar just closed also when the call came late, or when its stop or
        # limit order filled inside it.
        step = pd.Timedelta(minutes=15 if bars == "M15" else 1)
        next_ok = 0 < n < m.n and m.t[n] - m.t[n - 1] <= step
        js = [j for j in (n, n - 1) if 0 <= j < len(entry) and entry[j] != 0
              and (j == n - 1 or (next_ok and np.isnan(fill[j])))]
        if not js:
            return _hold(name, "no entry on this bar")
        j = js[0]
        key = (name, symbol, m.t[j])
        if key in _daily_traded:
            return _hold(name, f"entry of {m.t[j]} already sent")
        day = (name, symbol, m.t[j].date())
        if _daily_signals.get(day, 0) >= int(sig.get("max_per_day", 1)):
            return _hold(name, f"daily cap of the rule reached ({sig.get('max_per_day', 1)})")

        d = int(entry[j])
        price = float((df_m1 if bars != "M15" else df)["close"].iloc[-1])
        stop, target = float(sig["sl"][j]), float(sig["tp"][j])
        risk = d * (price - stop)
        if not np.isfinite(stop) or not risk > 0:
            return _hold(name, "price already beyond the rule's stop")
        if np.isfinite(target) and d * (target - price) <= 0:
            return _hold(name, "price already beyond the rule's target")
        if not np.isfinite(target):
            target = price + d * RR_PLACEHOLDER * risk
        _daily_traded[key] = True
        _daily_signals[day] = _daily_signals.get(day, 0) + 1
        exit_at = int(sig["exit_at"][j])
        meta = {"research_rule": name, "entry_bar": m.t[j].isoformat(),
                "late_bars": n - j, "filled_inside_bar": bool(np.isfinite(fill[j]))}
        if exit_at < m.n:
            meta["exit_server_time"] = m.t[exit_at].isoformat()
        return StrategySignal(
            signal=Signal.BUY if d > 0 else Signal.SELL,
            confidence=60.0,  # no score: the rule is either met or not
            entry_price=price,
            stop_loss=stop,
            take_profit=target,
            risk_reward_ratio=abs(target - price) / risk,
            reasons=[f"{name}: research rule entry of the {m.t[j]} bar"
                     + (" (stop or limit filled in the bar just closed, taken at market)" if np.isfinite(fill[j]) else "")],
            metadata=meta,
            symbol=symbol,
        )


for _name, (_fn, _bars, _only) in RULES.items():
    StrategyFactory.register(_name)(type(f"Research_{_name}", (ResearchRuleStrategy,), {"RULE_NAME": _name}))
    StrategyFactory._RUNTIME_SPECS[_name] = {"timeframes": {"df_m1": "M1"}} if _bars != "M15" else {}
    StrategyFactory._STRATEGY_INDICATOR_MAP[_name] = {k: False for k in StrategyFactory._FALLBACK_INDICATOR_DEFAULTS}
StrategyFactory._MT5_TIMEFRAME_CONSTANTS.setdefault("M1", 1)
StrategyFactory._RUNTIME_BAR_COUNTS.setdefault("M1", M1_BARS)
