"""Errors fixed on 2026-12-05: daily caps restart at UTC midnight in the backtest as in live, live refuses signals
while the market is closed as paper does, a refused bridge client closes its session."""
import asyncio
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest


def test_utc_day_of_a_server_clock_bar():
    from config.ftmo_rules import utc_day
    assert utc_day(pd.Timestamp("2026-12-05 01:00")) == date(2026, 12, 4)    # winter: server = UTC + 2
    assert utc_day(pd.Timestamp("2026-12-05 02:00")) == date(2026, 12, 5)
    assert utc_day(pd.Timestamp("2026-07-01 02:30")) == date(2026, 6, 30)    # summer: server = UTC + 3
    assert utc_day(pd.Timestamp("2026-07-01 03:00", tz="UTC")) == date(2026, 7, 1)   # bars labelled UTC


def test_strategies_read_the_simulated_utc_day_only_in_a_simulation():
    from strategies.strategy_factory import StrategyFactory, in_simulation, set_simulated_today
    import strategies.implementations.rsi_strategy as rsi

    StrategyFactory._scope_daily_state()

    def simulated():
        set_simulated_today(date(2021, 3, 4))
        return rsi.date.today()

    assert in_simulation(simulated)() == date(2021, 3, 4)
    assert rsi.date.today() == date.today()   # live and paper keep the wall clock
    assert rsi.date(2020, 1, 2) == date(2020, 1, 2)


def test_validator_caps_restart_at_utc_midnight_as_in_live():
    """RSI's cap (date.today() key) restarted at server midnight in the backtest, 2 h before live's in winter."""
    import strategies.implementations.rsi_strategy as rsi
    from strategies.base_strategy import Signal, StrategySignal
    from strategy_validation.validator import StrategyValidator, WARMUP_BARS

    idx = pd.date_range("2025-01-05 00:00", periods=WARMUP_BARS + 4 * 96, freq="15min", tz="UTC")   # server clock
    n = len(idx)
    df = pd.DataFrame({"open": [1.1000] * n, "high": [1.1010] * n, "low": [1.0990] * n, "close": [1.1000] * n,
                       "volume": [1.0] * n}, index=idx)
    signalled = []

    class OnePerDay:
        symbol = "EURUSD"

        def analyze(self, df, **kwargs):
            if rsi._daily_count("EURUSD") >= 1:
                return StrategySignal(signal=Signal.HOLD, confidence=0)
            rsi._daily_increment("EURUSD")
            signalled.append(df.index[-1])
            return StrategySignal(signal=Signal.BUY, confidence=80, entry_price=1.1000, stop_loss=1.0900,
                                  take_profit=1.1005)

    context = {"runtime_spec": {}, "timeframes": {}, "basket": {}, "smt": None}
    StrategyValidator()._simulate(strategy=OnePerDay(), df_m15=df, strategy_name="TEST", runtime_context=context,
                                  symbol="EURUSD")
    later = [t for t in signalled[1:]]
    assert len(later) >= 3
    assert all(t.hour == 2 and t.minute == 0 for t in later), later   # 00:00 UTC = 02:00 server in January


def test_market_closed_is_the_old_paper_rule_and_live_uses_it():
    import inspect
    from config.ftmo_rules import market_closed
    from trading import live_trading_engine

    def old_rule(symbol, now):
        if any(c in symbol.upper() for c in ("BTC", "ETH", "LTC")):
            return False
        ny = pd.Timestamp(now).tz_convert("America/New_York")
        return ny.weekday() == 5 or (ny.weekday() == 4 and ny.hour >= 17) or (ny.weekday() == 6 and ny.hour < 17)

    for start in ("2026-03-02", "2026-10-26", "2026-12-01"):   # around both DST changes and in winter
        for h in range(0, 14 * 24):
            now = pd.Timestamp(start, tz="UTC") + pd.Timedelta(hours=h, minutes=30)
            for sym in ("EURUSD", "US100.cash", "BTCUSD"):
                assert market_closed(sym, now.to_pydatetime()) == old_rule(sym, now), (sym, now)
    assert "market_closed(symbol" in inspect.getsource(live_trading_engine.LiveTradingEngine._process_signal)


def test_refused_bridge_client_closes_its_session(monkeypatch):
    import mt5.bridge_client as bc
    from mt5.connection_manager import MT5ConnectionManager

    made = []

    class Fake:
        ok = False

        def __init__(self, **kwargs):
            self.closed = False
            made.append(self)

        async def connect(self, **kwargs):
            return Fake.ok

        async def disconnect(self):
            self.closed = True

    monkeypatch.setattr(bc, "MT5BridgeClient", Fake)
    mgr = MT5ConnectionManager()
    mgr._credentials = {"login": 1, "password": "x", "server": "s"}
    assert asyncio.run(mgr._initialize_bridge()) is False
    assert made[-1].closed   # was left open: 58 "Unclosed client session" in the logs

    Fake.ok = True
    assert asyncio.run(mgr._initialize_bridge()) is True
    first = made[-1]
    assert not first.closed and mgr._mt5_module is first
    assert asyncio.run(mgr._initialize_bridge()) is True
    assert first.closed and mgr._mt5_module is made[-1] and not made[-1].closed   # the replaced one is closed


def test_paper_keeps_only_bb_squeeze_own_cap():
    """The strategy caps 5 signals a server day everywhere; paper counted trades since UTC midnight on top."""
    import inspect
    from paper_trading import paper_monitor
    import strategies.implementations.gamma_scalping_strategy as bb
    assert "BB_SQUEEZE daily cap" not in inspect.getsource(paper_monitor)
    assert bb.MAX_DAILY == 5
