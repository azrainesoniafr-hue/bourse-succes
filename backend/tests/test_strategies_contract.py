"""Every registered strategy on real bars: one valid signal, then a daily limit that really stops the next one.

The bars come from a run over 2024, on FTMO's own M1 bars since 2026-11-28 (backtest-data/m1). The day is replayed through the validator's own loop with the data cut just after
the bar, so a signal that needed later bars would fail here. No database, no network, no order.
"""
import importlib
import math

import numpy as np
import pandas as pd
import pytest

import strategies.implementations  # noqa: F401
from strategies.base_strategy import BaseStrategy, Signal
from strategies.strategy_factory import StrategyFactory
from strategy_validation.validator import StrategyValidator
from test_ftmo_rules import risk, set_account  # noqa: F401
from test_audit_2026_11 import run

VALIDATOR = StrategyValidator()  # keeps the loaded bars between tests
FIRST_BAR = pd.Timestamp("2023-08-04", tz="UTC")  # the run started here, 150 days before 2024

SIGNAL_BARS = {
    "ASIAN_RANGE_BREAKOUT": ("EURUSD", "2024-01-02 09:45"),
    "BB_SQUEEZE_SCALPING": ("EURUSD", "2024-01-02 03:45"),
    "CHOON_SCALP": ("EURUSD", "2024-01-02 09:15"),
    # Not 2024-01-19 16:00: that SELL came from an EMA200 on the whole history (1.091304 > EMA50 1.091220);
    # on live's 499 H4 bars it is 1.091211, no stack, no signal (2026-12-09).
    "EMA_PULLBACK_TREND": ("EURUSD", "2024-01-23 11:45"),
    "ICT_KILLZONE_JUDAS": ("EURUSD", "2025-04-21 09:30"),  # its only EURUSD signal on FTMO bars from 2024-05 to 2026-11
    "ICT_SILVER_BULLET": ("EURUSD", "2024-04-24 17:00"),
    "JUAN_SWING_FIB": ("EURUSD", "2024-01-04 19:45"),
    "KILLZONE_ORDER_BLOCK": ("EURUSD", "2024-01-15 09:00"),
    "LIQUIDITY_SWEEP_REVERSAL": ("EURUSD", "2024-01-02 19:15"),
    # Real release: first NFP of 2024, 08:30 New York = 15:30 on the bars. No news history exists for a longer run.
    "MACRO_NEWS_SNIPER": ("GBPUSD", "2024-01-05 15:30"),
    # Full basket since FTMO bars filled AUDUSD, NZDUSD and US30 (2026-11-26): on 2024-02-01 EURUSD ranks 3 of 11.
    "MOMENTUM_CROSS_ASSET": ("EURUSD", "2024-07-01 01:00"),
    "MovingAverage": ("EURUSD", "2024-01-02 08:00"),
    "ORB_LONDON_OPEN": ("EURUSD", "2024-04-29 07:15"),
    "PAUL_COT_FUNDAMENTAL": ("EURUSD", "2024-04-10 15:45"),
    "PEPIJN_PYRAMID": ("EURUSD", "2024-01-16 10:15"),
    "QNN_REGIME": ("EURUSD", "2024-10-28 19:15"),
    "RSI": ("EURUSD", "2024-01-02 14:00"),
    "TJR": ("EURUSD", "2024-01-04 15:45"),
    "SMC_ICT": ("EURUSD", "2024-01-02 01:00"),
    "SMC_ICT_BEST": ("EURUSD", "2024-01-02 01:00"),
    "SMC_ICT_BOOST": ("EURUSD", "2024-01-02 01:00"),
    "SMC_ICT_LIQUIDITY": ("EURUSD", "2024-01-02 01:00"),
    "STATISTICAL_ARBITRAGE": ("EURUSD", "2024-01-02 01:45"),
    "TRADING_SASHA": ("EURUSD", "2024-01-10 14:45"),
    "TREND_BREAKOUT_D1": ("EURUSD", "2024-02-06 10:00"),
    "LONDON_BREAKOUT_XAU": ("XAUUSD", "2024-01-08 13:00"),
    "ICHIMOKU_XAU_H1": ("XAUUSD", "2024-01-12 07:45"),
    "TREND_RSI_PULLBACK": ("EURUSD", "2024-01-02 09:15"),
    "TRIPLE_RSI_MEAN_REVERSION": ("EURUSD", "2024-01-16 23:45"),
    "VWAP_INSTITUTIONAL_REVERSAL": ("EURUSD", "2024-01-02 15:30"),
    "VolumeProfile_FTMO": ("EURUSD", "2024-01-08 16:15"),
    # Research rules in paper (research_rules_strategy), found by tests/find_research_bars.py
    "PROP_SILVER_BULLET": ("EURUSD", "2024-06-03 17:45"),
    "PROP_TURTLE_SOUP": ("EURUSD", "2024-06-20 12:45"),
    "PROP_ASIAN_BREAKOUT": ("EURUSD", "2024-06-03 09:15"),
    "PROP_NY_ORB": ("EURUSD", "2024-06-03 17:00"),
    "PROP_NR7": ("EURUSD", "2024-06-20 10:45"),
    "PROP_WILLIAMS_VB": ("EURUSD", "2024-06-03 17:15"),
    "PROP_EMA_CROSS_ADX": ("EURUSD", "2024-06-12 17:45"),
    "PROP_HOLY_GRAIL": ("EURUSD", "2024-06-17 02:30"),
    "PROP_DONCHIAN": ("EURUSD", "2024-06-03 19:45"),
    "PROP_SUPERTREND": ("EURUSD", "2024-06-03 12:45"),
    "PROP_RSI2": ("EURUSD", "2024-07-03 23:45"),
    "PROP_BOLLINGER_MR": ("EURUSD", "2024-06-03 13:45"),
    "PROP_IBS": ("EURUSD", "2024-06-10 00:00"),
    "PROP_NIGHT_MR": ("EURUSD", "2024-05-31 04:30"),
    "PROP_TTM_SQUEEZE": ("EURUSD", "2024-06-05 14:45"),
    "LEAD_OVERNIGHT_US100": ("US100", "2024-06-03 01:00"),
    "LEAD_NOISE_AREA_US100": ("US100", "2024-05-31 16:45"),
    "SCALP_VWAP_TREND_US100": ("US100", "2024-09-02 16:30"),
    "SCALP_EMA_STOCH": ("EURUSD", "2024-09-02 15:30"),
    "SCALP_EMA_RSI": ("EURUSD", "2024-09-02 13:15"),
}
# Their entry is 09:35 New York, never at the close of an M15 bar, the only moments the validation asks:
# they can only signal in paper, which asks them on every M1 bar (test_paper_research covers the rule).
M1_ONLY = {"LEAD_FORMED_ORB_US100", "SCALP_ORB5_US100"}
# The stated entry was a level the market order never saw, so the stated reward ratio was wrong.
MARKET_ENTRY = ("JUAN_SWING_FIB", "PEPIJN_PYRAMID", "TJR")

# Where each daily limit lives: a constant of the strategy's module, or an attribute of its class.
MODULE_LIMITS = {
    "ASIAN_RANGE_BREAKOUT": ("asian_range_strategy", "MAX_DAILY_SIGNALS"),
    "BB_SQUEEZE_SCALPING": ("gamma_scalping_strategy", "MAX_DAILY"),
    "EMA_PULLBACK_TREND": ("ema_pullback_strategy", "MAX_DAILY_SIGNALS"),
    "ICT_SILVER_BULLET": ("silver_bullet_strategy", "MAX_DAILY_TOTAL"),
    "KILLZONE_ORDER_BLOCK": ("killzone_ob_strategy", "MAX_DAILY_PER_SYMBOL"),
    "LIQUIDITY_SWEEP_REVERSAL": ("liquidity_sweep_strategy", "MAX_DAILY"),
    "MovingAverage": ("moving_average_strategy", "MAX_DAILY"),
    "QNN_REGIME": ("qnn_regime_strategy", "MAX_DAILY"),
    "RSI": ("rsi_strategy", "MAX_DAILY"),
    "TREND_BREAKOUT_D1": ("trend_breakout_d1_strategy", "MAX_DAILY"),
    "LONDON_BREAKOUT_XAU": ("london_breakout_xau_strategy", "MAX_DAILY"),
    "ICHIMOKU_XAU_H1": ("ichimoku_xau_h1_strategy", "MAX_DAILY"),
    "TREND_RSI_PULLBACK": ("trend_rsi_pullback_strategy", "MAX_DAILY"),
    "VolumeProfile_FTMO": ("volume_profile_strategy", "MAX_DAILY"),
    "VWAP_INSTITUTIONAL_REVERSAL": ("vwap_reversal_strategy", "MAX_DAILY"),
}
CLASS_LIMITS = {"CHOON_SCALP": "MAX_DAILY_TRADES"}
BUILT_IN_ONE_A_DAY = {"ORB_LONDON_OPEN"}  # its own flag; the strategy itself stays untouched


def news_of(name, when):
    if name != "MACRO_NEWS_SNIPER":
        return {}
    released = pd.Timestamp(when).tz_localize("Etc/GMT-2").tz_convert("UTC")  # winter: bars are UTC+2
    event = {"title": "Non-Farm Employment Change", "country": "USD", "impact": "High", "date": released.isoformat()}
    return {"news_events": [event], "wall_clock_utc": (released + pd.Timedelta(minutes=15)).to_pydatetime()}


@pytest.fixture(autouse=True)
def basket_with_data(monkeypatch):
    """A basket symbol without bars is left out here, so the signal mechanics are checked on the part that has data.
    Since 2026-11-26 AUDUSD, NZDUSD and US30.cash have FTMO bars (2022-11 on) and the momentum basket is complete."""
    for raw in StrategyFactory._RUNTIME_SPECS.values():
        basket = raw.get("basket")
        if basket:
            have = [s for s in basket["symbols"]
                    if isinstance(VALIDATOR.loader.load(s, basket["timeframe"]), pd.DataFrame)
                    and not VALIDATOR.loader.load(s, basket["timeframe"]).empty]
            monkeypatch.setitem(raw, "basket", {**basket, "symbols": have})


def replay(name, symbol=None, when=None):
    """The signal at the strategy's bar, and the answer when asked again: daily counters only exist inside a simulation."""
    from_bar = when is not None or name == "MACRO_NEWS_SNIPER"  # macro reads the clock of its one bar only
    if when is None:
        symbol, when = SIGNAL_BARS[name]
    bars = VALIDATOR.loader.load(symbol, "M15")
    if bars is None or bars.empty:
        pytest.skip(f"no backtest data for {symbol}")
    bar = pd.Timestamp(when, tz="UTC")
    window = bars.iloc[bars.index.searchsorted(FIRST_BAR): bars.index.get_loc(bar) + 2]  # one bar to fill on, no more
    extra = news_of(name, when)
    start = window.index.get_loc(bar) if from_bar else int(window.index.searchsorted(bar.normalize()))
    strategy = StrategyFactory.create(strategy_name=name, symbol=symbol, timeframe=15, parameters={"risk_per_trade": 0.5})
    analyze, seen = strategy.analyze, {}

    def spy(**kwargs):
        if kwargs["df"].index[-1] != bar:
            return analyze(**kwargs)
        seen["signal"], seen["again"] = analyze(**{**kwargs, **extra}), analyze(**{**kwargs, **extra})
        return seen["signal"]

    strategy.analyze = spy
    VALIDATOR._simulate(
        strategy=strategy, df_m15=window, strategy_name=name, runtime_context=VALIDATOR._load_runtime_context(name, symbol),
        symbol=symbol, start_idx=start,
    )
    assert "signal" in seen, f"the loop never asked {name} about {bar}"
    return seen["signal"], seen["again"]


def answers(validator, name, symbol, when, last, future):
    """Every answer of `name` from the start of `when`'s day to `last`, through the validator's own loop on
    `validator`'s bars, the M15 window followed by `future`. Same start, same state: only later data differs."""
    bars = validator.loader.load(symbol, "M15")
    signal_bar = pd.Timestamp(when, tz="UTC")
    window = pd.concat([bars.iloc[bars.index.searchsorted(FIRST_BAR): bars.index.get_loc(last) + 1], future])
    start = window.index.get_loc(signal_bar) if name == "MACRO_NEWS_SNIPER" else \
        int(window.index.searchsorted(signal_bar.normalize()))
    extra = news_of(name, when)
    strategy = StrategyFactory.create(strategy_name=name, symbol=symbol, timeframe=15, parameters={"risk_per_trade": 0.5})
    analyze, got = strategy.analyze, {}

    def spy(**kwargs):
        stamp = kwargs["df"].index[-1]
        out = analyze(**({**kwargs, **extra} if stamp == signal_bar else kwargs))
        if stamp <= last:
            got[stamp] = (getattr(out.signal, "value", out.signal), out.entry_price, out.stop_loss, out.take_profit)
        return out

    strategy.analyze = spy
    # columns are computed on the whole window, the loop stops after `last` (and its fill bar)
    validator._simulate(strategy=strategy, df_m15=window, strategy_name=name, symbol=symbol, start_idx=start,
                        end_idx=window.index.get_loc(last) + 2,
                        runtime_context=validator._load_runtime_context(name, symbol))
    return got


def _same(a, b):
    return a[0] == b[0] and all(x == y or (x is not None and y is not None and math.isclose(x, y, rel_tol=1e-9))
                                for x, y in zip(a[1:], b[1:]))


def later_bar_reads(name):
    """freqtrade's lookahead-analysis, here: the day replayed with the bars running 5 days on, and again with every
    symbol and timeframe cut after the bar (CutLoader) and the next M15 bar flat. Columns, models and series computed
    once on the whole frame must give the same answers on the cut one: at the signal bar, and an hour before it.
    Returns the answers that differ."""
    from strategy_lab.param_search import CutLoader

    symbol, when = SIGNAL_BARS[name]
    bars = VALIDATOR.loader.load(symbol, "M15")
    if bars is None or bars.empty:
        pytest.skip(f"no backtest data for {symbol}")
    signal_bar = pd.Timestamp(when, tz="UTC")
    after = bars.iloc[bars.index.get_loc(signal_bar) + 1:]
    full = answers(VALIDATOR, name, symbol, when, signal_bar, after[after.index < signal_bar + pd.Timedelta(days=5)])
    cuts = [signal_bar] + [t for t in (signal_bar - pd.Timedelta(hours=1),)
                           if t >= signal_bar.normalize() and t in bars.index and name != "MACRO_NEWS_SNIPER"]
    differ = {}
    for last in cuts:
        step = pd.Timedelta(minutes=15)
        flat = bars.loc[[last]].assign(open=bars.at[last, "close"], high=bars.at[last, "close"],
                                       low=bars.at[last, "close"])
        flat.index = flat.index + step
        cut = answers(StrategyValidator(CutLoader(last + step)), name, symbol, when, last, flat)
        assert (last in cut) == (last in full) and signal_bar in full, f"{name} was not asked at {last}"
        differ.update({t: (full[t], cut[t]) for t in cut if t in full and not _same(full[t], cut[t])})
    return differ


@pytest.mark.parametrize("name", sorted(SIGNAL_BARS))
def test_no_answer_reads_a_later_bar(name):
    differ = later_bar_reads(name)
    assert not differ, f"{name}: answers change when later bars are removed: {differ}"


def test_the_check_sees_a_column_that_reads_four_bars_ahead(monkeypatch):
    real = StrategyValidator._ensure_indicator_columns

    def leaking(df, *timeframe):
        out = real(df, *timeframe)
        return out if out is None or "atr" not in out.columns else out.assign(atr=out["atr"].shift(-4))

    monkeypatch.setattr(StrategyValidator, "_ensure_indicator_columns", staticmethod(leaking))
    assert later_bar_reads("RSI")   # RSI sizes its stop on the atr column when it has one


def test_ema_columns_are_the_ema_live_computes_on_its_bars():
    """Live reads its last 499 closed H4 bars, so its EMA200 starts there, not at the start of the history
    (LIQUIDITY_SWEEP and EMA_PULLBACK read these columns)."""
    close = pd.Series(100 + np.random.default_rng(7).normal(size=3000).cumsum())
    df = pd.DataFrame({"open": close, "high": close + 1, "low": close - 1, "close": close})
    out = StrategyValidator._ensure_indicator_columns(df, "H4")
    n = StrategyFactory.get_runtime_bar_count("H4") - 1
    for i in (n - 1, 1234, len(df) - 1):
        live = close.iloc[i - n + 1:i + 1]
        for span in (20, 50, 200):
            assert out[f"ema_{span}"].iloc[i] == pytest.approx(live.ewm(span=span, adjust=False).mean().iloc[-1],
                                                               rel=1e-12, abs=0)


def test_every_registered_strategy_is_covered():
    assert set(StrategyFactory.list_strategies()) == set(SIGNAL_BARS) | M1_ONLY


@pytest.mark.parametrize("name", sorted(SIGNAL_BARS))
def test_signal_is_valid(name):
    signal, _ = replay(name)
    assert signal.signal in (Signal.BUY, Signal.SELL), signal.reasons
    entry, stop, target = signal.entry_price, signal.stop_loss, signal.take_profit
    assert all(math.isfinite(float(x)) for x in (entry, stop, target))
    assert BaseStrategy.is_geometry_valid(signal.signal.value, entry, stop, target)
    assert signal.risk_reward_ratio == pytest.approx(abs(target - entry) / abs(entry - stop), rel=0.25)
    assert 0 <= signal.confidence <= 100
    if name in MARKET_ENTRY:
        symbol, when = SIGNAL_BARS[name]
        assert entry == pytest.approx(VALIDATOR.loader.load(symbol, "M15").loc[pd.Timestamp(when, tz="UTC"), "close"])


@pytest.mark.parametrize("name", sorted(SIGNAL_BARS))
def test_daily_limit_stops_the_next_signal(name, monkeypatch):
    if name in MODULE_LIMITS:
        module, constant = MODULE_LIMITS[name]
        monkeypatch.setattr(importlib.import_module(f"strategies.implementations.{module}"), constant, 1)
    elif name not in BUILT_IN_ONE_A_DAY:
        monkeypatch.setattr(StrategyFactory._strategy_registry[name], CLASS_LIMITS.get(name, "MAX_SIGNALS_PER_DAY"), 1)
    first, again = replay(name)
    assert first.signal in (Signal.BUY, Signal.SELL), first.reasons
    assert again.signal == Signal.HOLD


@pytest.mark.parametrize("name, symbol, when", [
    ("VolumeProfile_FTMO", "EURUSD", "2024-01-02 14:00"),  # BUY with its stop above the price
    ("TJR", "XAUUSD", "2024-09-12 19:30"),  # SELL with its stop below the price
    ("JUAN_SWING_FIB", "EURUSD", "2024-01-02 14:00"),  # announced 3.7, under 2 from the price
])
def test_a_signal_the_engines_would_throw_out_is_no_longer_sent(name, symbol, when):
    signal, _ = replay(name, symbol, when)
    assert signal.signal == Signal.HOLD, signal.reasons


def test_smc_variants_differ_only_by_their_confidence_threshold(monkeypatch):
    from smc_ict_liquidity_strategy import smc_ict_liquidity

    bars = pd.DataFrame({"close": [1.1]}, index=pd.date_range("2024-01-02 10:00", periods=1, tz="UTC"))
    answer = {}
    monkeypatch.setattr(smc_ict_liquidity, "get_signal", lambda **kwargs: ("BUY", answer["confidence"], {"stop_loss": 1.09, "take_profit": 1.13, "rr_ratio": 3.0}))

    def sides(confidence):
        answer["confidence"] = confidence
        StrategyFactory.reset_strategy_daily_state()
        return [StrategyFactory.create(n, "EURUSD", 15).analyze(df=bars, index=0, indicators={}).signal
                for n in ("SMC_ICT_BOOST", "SMC_ICT", "SMC_ICT_LIQUIDITY", "SMC_ICT_BEST")]

    assert sides(30) == [Signal.HOLD] * 4
    assert sides(38) == [Signal.BUY, Signal.HOLD, Signal.HOLD, Signal.HOLD]
    assert sides(45) == [Signal.BUY, Signal.BUY, Signal.BUY, Signal.HOLD]  # SMC_ICT and LIQUIDITY are the same strategy
    assert sides(55) == [Signal.BUY] * 4


def test_new_strategy_is_refused_by_the_kill_switch(risk):  # noqa: F811
    signal, _ = replay("TREND_BREAKOUT_D1")
    assert signal.signal in (Signal.BUY, Signal.SELL) and signal.stop_loss is not None
    manager = risk()
    assert run(manager.check_new_position("EURUSD", signal.signal.value))["allowed"] is True
    set_account(manager, 10_000.0, equity=9_590.0)  # 410 lost today: over 80 % of the 500 limit
    refused = run(manager.check_new_position("EURUSD", signal.signal.value))
    assert refused["allowed"] is False and "Kill switch" in refused["reason"]


def test_macro_waits_for_the_release_and_two_minutes_more():
    symbol, when = SIGNAL_BARS["MACRO_NEWS_SNIPER"]
    before = pd.Timestamp(when, tz="UTC") - pd.Timedelta(minutes=15)
    extra = news_of("MACRO_NEWS_SNIPER", when)
    extra["wall_clock_utc"] = pd.Timestamp(extra["news_events"][0]["date"]).to_pydatetime()  # at the release itself
    bars = VALIDATOR.loader.load(symbol, "M15")
    window = bars[bars.index <= before]
    strategy = StrategyFactory.create("MACRO_NEWS_SNIPER", symbol, 15)
    signal = strategy.analyze(df=window, symbol=symbol, index=len(window) - 1, indicators={}, **extra)
    assert signal.signal == Signal.HOLD and "2 minutes after" in signal.reasons[-1]


def test_momentum_also_rebalances_on_daily_bars():
    """The backtest page runs it on D1, where every bar carries hour 0."""
    day = pd.Timestamp("2024-07-01", tz="UTC")
    context = VALIDATOR._load_runtime_context("MOMENTUM_CROSS_ASSET", "EURUSD")
    daily = VALIDATOR.loader.load("EURUSD", "D1")
    daily = daily[daily.index <= day]
    basket = {symbol: frame[frame.index <= day] for symbol, frame in context["basket"].items()}
    signal = StrategyFactory.create("MOMENTUM_CROSS_ASSET", "EURUSD", 15).analyze(
        df=daily, symbol="EURUSD", index=len(daily) - 1, indicators={}, df_d1=daily, df_basket=basket, current_time=day,
    )
    assert signal.signal == Signal.SELL, signal.reasons  # same side as on the 01:00 M15 bar of that day


# -- Bars a strategy reads: live and paper fetch only the declared ones (2026-11-18) --------------

import inspect  # noqa: E402
import re  # noqa: E402
import sys  # noqa: E402
from datetime import datetime  # noqa: E402
from types import SimpleNamespace  # noqa: E402

FRAME = re.compile(r"\b(df_(?:h4|h1|d1|m5|m1|w1|basket|smt))\b")


@pytest.mark.parametrize("name", sorted(StrategyFactory.list_strategies()))
def test_strategy_declares_every_bar_frame_it_reads(name):
    """An undeclared frame is always None in live and paper: the strategy then decides on its fallback
    (MACRO_NEWS_SNIPER's H4 until 2026-11-18), and missing_runtime_inputs can only guard declared ones."""
    from strategies.implementations.research_rules_strategy import M1_RULES

    cls = StrategyFactory._strategy_registry[StrategyFactory.resolve_name(name)]
    spec = StrategyFactory.get_runtime_spec(name)
    declared = set(spec["timeframes"]) | {cfg["kwarg"] for cfg in (spec["basket"], spec["smt"]) if cfg}
    read = set(FRAME.findall(inspect.getsource(sys.modules[cls.__module__])))
    read |= {p for p in inspect.signature(cls.analyze).parameters if FRAME.fullmatch(p)}
    if getattr(cls, "RULE_NAME", "") and name not in M1_RULES:
        read.discard("df_m1")   # the adapter module reads it for its M1 rules only
    assert read <= declared, f"{name} reads {sorted(read - declared)}: declare it in StrategyFactory._RUNTIME_SPECS"


def test_every_declared_timeframe_can_be_fetched():
    """A timeframe without an MT5 constant or a bar count would be missing forever: no analysis at all."""
    for name in StrategyFactory.list_strategies():
        spec = StrategyFactory.get_runtime_spec(name)
        tfs = set(spec["timeframes"].values()) | {cfg["timeframe"] for cfg in (spec["basket"], spec["smt"]) if cfg}
        for tf in tfs:
            assert StrategyFactory.get_mt5_timeframe_constant(tf) is not None, (name, tf)
            assert StrategyFactory.get_runtime_bar_count(tf, None), (name, tf)


@pytest.mark.parametrize("timeframe, minutes", [("H4", 240), ("D1", 1440), ("H1", 60), ("M5", 5)])
def test_backtest_loads_the_bars_live_reads_before_the_first_day(timeframe, minutes):
    """60 days gave about 260 of the 499 H4 bars: the first months of a backtest were skipped."""
    from backtesting.engine import BacktestEngine

    asked = {}

    async def get_data(symbol, timeframe, start_date, end_date):
        asked["start"] = start_date
        return None

    engine = BacktestEngine.__new__(BacktestEngine)
    engine.data_provider = SimpleNamespace(get_data=get_data)
    engine.logger = SimpleNamespace(info=lambda *a: None, warning=lambda *a: None)
    first = datetime(2025, 1, 1)
    config = SimpleNamespace(start_date="2025-01-01", end_date="2025-12-31", strategy_name="JUAN_SWING_FIB")
    run(engine._load_context_dataframe(config, "EURUSD", timeframe, first, datetime(2025, 12, 31)))
    trading_minutes = (first - asked["start"]).total_seconds() / 60 * 5 / 7 / 1.15   # weekends, then holidays
    assert trading_minutes / minutes >= StrategyFactory.get_runtime_bar_count(timeframe) - 1
