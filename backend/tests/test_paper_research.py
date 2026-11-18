"""Paper: bar replay of exits (touches between checks, PC off) and the research rules (2026-11-15).

No database, no network, no order. The research rule check reads the validation's bars of /backtest-data.
"""
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from paper_trading.paper_monitor import from_server_time, replay_exit


def bars(rows, start="2025-03-04 10:00"):
    """M1 bid bars (open, high, low, close) on the server clock, labelled UTC like the bridge's."""
    t = pd.date_range(start, periods=len(rows), freq="1min", tz="UTC")
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=t)


BUY = {"action": "BUY", "entry_price": 1.1000, "stop_loss": 1.0990, "take_profit": 1.1030}
SELL = {"action": "SELL", "entry_price": 1.1000, "stop_loss": 1.1010, "take_profit": 1.0970}


def test_stop_touched_between_two_checks_fills_at_the_stop():
    hit = replay_exit(BUY, bars([(1.1000, 1.1005, 1.0995, 1.1001), (1.1001, 1.1002, 1.0988, 1.0996)]), 0.0)
    assert hit[0] == "SL" and hit[1] == pytest.approx(1.0990) and hit[2] == pd.Timestamp("2025-03-04 10:01")


def test_bar_opening_through_the_stop_fills_at_its_open():
    assert replay_exit(BUY, bars([(1.0980, 1.0985, 1.0975, 1.0982)]), 0.0)[:2] == ("SL", 1.0980)


def test_stop_before_target_in_the_same_bar():
    assert replay_exit(BUY, bars([(1.1000, 1.1040, 1.0980, 1.1000)]), 0.0)[0] == "SL"


def test_target_fills_at_the_target_not_beyond():
    assert replay_exit(BUY, bars([(1.1010, 1.1050, 1.1005, 1.1045)]), 0.0)[:2] == ("TP", 1.1030)


def test_short_exits_are_read_on_the_ask():
    # bid high 1.1007 + spread 0.0004 = ask 1.1011 >= stop 1.1010
    assert replay_exit(SELL, bars([(1.1000, 1.1007, 1.0995, 1.1000)]), 0.0004)[:2] == ("SL", 1.1010)
    assert replay_exit(SELL, bars([(1.1000, 1.1007, 1.0995, 1.1000)]), 0.0) is None


def test_time_exit_at_the_open_of_its_bar():
    pos = {**BUY, "signal_metadata": {"exit_server_time": "2025-03-04T10:01:00"}}
    assert replay_exit(pos, bars([(1.1000, 1.1002, 1.0998, 1.1001), (1.1004, 1.1006, 1.1001, 1.1005)]), 0.0) == \
        ("TIME_EXIT", 1.1004, pd.Timestamp("2025-03-04 10:01"))


def test_breakeven_moves_the_stop_after_the_bar_that_reached_it():
    pos = {**BUY, "signal_metadata": {"breakeven_r": 1.0}}
    hit = replay_exit(pos, bars([(1.1000, 1.1012, 1.0998, 1.1010), (1.1010, 1.1011, 1.0999, 1.1000)]), 0.0)
    assert hit[:2] == ("SL", 1.1000)   # stopped at the entry, not at the original stop


def test_nothing_hit():
    assert replay_exit(BUY, bars([(1.1000, 1.1010, 1.0995, 1.1005)]), 0.0) is None


def test_server_clock_back_to_utc_winter_and_summer():
    assert from_server_time(pd.Timestamp("2025-01-15 10:00")) == datetime(2025, 1, 15, 8, 0, tzinfo=timezone.utc)
    assert from_server_time(pd.Timestamp("2025-07-15 10:00")) == datetime(2025, 7, 15, 7, 0, tzinfo=timezone.utc)


# -- research rules -------------------------------------------------------------

def test_every_research_rule_is_registered_and_off_in_live():
    from config.research_rules import INFO
    from config.settings import Settings
    import strategies.implementations  # noqa: F401
    from strategies.strategy_factory import StrategyFactory

    disabled = Settings.model_fields["live_disabled_strategies"].default.split(",")
    assert set(INFO) <= set(StrategyFactory.list_strategies())
    assert set(INFO) <= set(disabled)


@pytest.mark.parametrize("name, symbol", [("PROP_IBS", "US100"), ("PROP_WILLIAMS_VB", "EURUSD"),
                                          ("LEAD_OVERNIGHT_US100", "US100"), ("PROP_DONCHIAN", "EURUSD")])
def test_research_rule_signals_are_the_rule_entries_bar_by_bar(name, symbol):
    """On cut data, the strategy sends exactly the entries the rule finds on the whole history, on their bar,
    with the rule's stop (one bar late after a market break, or for a stop order filled inside the bar)."""
    from strategy_validation.data_loader import CSVDataLoader
    from strategies.implementations import research_rules_strategy as R
    from strategies.strategy_factory import StrategyFactory

    df = CSVDataLoader().load(symbol, "M15")
    if df is None or df.empty:
        pytest.skip(f"no backtest data for {symbol}")
    df = df[(df.index >= pd.Timestamp("2023-06-01", tz="UTC")) & (df.index < pd.Timestamp("2024-07-01", tz="UTC"))]
    sig, m, n = R.run_rule(name, symbol, df)
    t = m.t[:n]
    window = (t >= pd.Timestamp("2024-05-01")) & (t < pd.Timestamp("2024-06-15"))
    strategy = StrategyFactory.create(name, symbol, 15)
    stamps = df.index.tz_localize(None)
    sent = {}
    for i in np.flatnonzero(window):            # every bar of the window, as the paper monitor calls it
        R._daily_traded.clear()
        R._daily_signals.clear()
        out = strategy.analyze(df=df[stamps < t[i]].iloc[-R.M15_BARS:], symbol=symbol)
        if out.signal.value != "HOLD":
            sent.setdefault(pd.Timestamp(out.metadata["entry_bar"]), out)
    want = np.flatnonzero((sig["entry"][:n] != 0) & window)
    assert len(want) > 0
    for j in want:
        if t[j] not in sent:   # a stop order filled and the bar closed beyond its stop: paper cannot enter any more
            R._daily_traded.clear()
            R._daily_signals.clear()
            late = strategy.analyze(df=df[stamps <= t[j]].iloc[-R.M15_BARS:], symbol=symbol)
            assert np.isfinite(sig["entry_px"][j]) and "already beyond" in late.reasons[0], f"{name} missed {t[j]}"
            continue
        assert (1 if sent[t[j]].signal.value == "BUY" else -1) == sig["entry"][j]
        if not name.startswith("LEAD_"):        # the leads' stops follow the fill: set from the last close
            assert sent[t[j]].stop_loss == pytest.approx(sig["sl"][j])
    assert set(sent) <= set(t[sig["entry"][:n] != 0]), "a signal the rule does not have"


def test_long_history_is_read_in_pages_of_the_bridge_cap():
    """The bridge gives 5 000 bars a request: 12 000 closed bars come from 3 pages, in order, without the forming bar."""
    import asyncio

    from paper_trading.paper_monitor import PaperPositionMonitor

    t = pd.date_range("2025-01-01", periods=13_000, freq="15min", tz="UTC")   # the last one is still forming
    series = pd.DataFrame({"open": np.arange(13_000.0), "high": 0.0, "low": 0.0, "close": 0.0}, index=t)

    async def fake(symbol, timeframe, count=300, start_pos=0):
        end = len(series) - start_pos                       # position 0 = the newest bar
        page = series.iloc[max(0, end - min(count, 5000)):end]
        return page.iloc[:-1] if start_pos == 0 else page   # as _get_candles: the forming bar dropped

    monitor = PaperPositionMonitor()
    monitor._get_candles = fake
    df = asyncio.run(monitor._get_candles_long("EURUSD", 15, 12_000))
    assert len(df) == 12_000 and df.index.is_monotonic_increasing and not df.index.duplicated().any()
    assert df.index[-1] == t[-2] and df["open"].iloc[0] == 12_998 - 11_999


def test_research_rules_never_decide_on_the_short_history():
    """Without the 24 000 M15 bars the rules decided on the last 300: other entries and exits than the research's."""
    import asyncio
    import inspect

    from paper_trading.paper_monitor import PaperPositionMonitor

    short = pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0},
                         index=pd.date_range("2025-03-04", periods=300, freq="15min", tz="UTC"))

    async def unreadable(*args, **kwargs):
        return None

    async def candles(symbol, timeframe, count=300, start_pos=0):
        return short

    monitor = PaperPositionMonitor()
    monitor._get_candles_long, monitor._get_candles = unreadable, candles
    assert asyncio.run(monitor._research_m15("EURUSD", short)) is None
    pos = {"ticket": 7, "strategy": "PROP_DONCHIAN", "symbol": "EURUSD", "action": "BUY", "signal_metadata": {}}
    assert asyncio.run(monitor._research_exit_due(pos)) is False
    assert monitor._research_exit_seen == {}   # the bar is asked again next cycle
    source = inspect.getsource(PaperPositionMonitor._check_signals)
    after = source[source.index("df_m15 = await self._research_m15(symbol, df_m15)"):]
    assert after.index("if df_m15 is None:") < after.index("market_data = {")
