"""Regression tests for the 2026-11 audit: order safety, risk fail-closed, backtest biases.

No network, no broker: everything talks to fakes that fail the test if an order goes out.
"""
import asyncio
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from backtesting.engine import BacktestConfig, BacktestEngine, commission_per_lot
from backtesting.metrics import BacktestMetrics
from mt5.order_executor import MT5OrderExecutor
from mt5.position_manager import PositionManager, PositionsUnavailableError
from strategy_validation.performance_calculator import compute_metrics
from strategy_validation.validator import StrategyValidator
from trading import risk_manager as rm
from trading.trade_executor import TradeExecutor
from utils.constants import OrderType


def SWAP_CFG(enabled):
    return BacktestConfig(strategy_name="RSI", symbol="EURUSD", timeframe="M15", start_date="2024-01-01",
                          end_date="2024-02-01", enable_swap=enabled)


def run(coro):
    # Each test gets its own loop; restore one so later sync tests can still get_event_loop().
    try:
        return asyncio.run(coro)
    finally:
        asyncio.set_event_loop(asyncio.new_event_loop())


class FakeBridge:
    """Bridge-mode MT5 that records anything that would reach the broker."""

    def __init__(self, positions=(), account=None):
        self.sent = []
        self.positions = positions
        self.account = account

    async def order_send(self, request):
        self.sent.append(("order_send", request))
        return SimpleNamespace(retcode=10009, order=1, deal=1, volume=request.get("volume"), price=1.1)

    async def close_position(self, ticket):
        self.sent.append(("close_position", ticket))
        return {"success": True, "ticket": ticket}

    async def positions_get(self, symbol=None):
        return self.positions

    async def account_info(self):
        return self.account

    async def symbol_info(self, symbol):
        return None


def conn(fake, connected=True):
    return SimpleNamespace(mt5=fake, is_bridge_mode=True, is_connected=connected)


def executor(fake, dry_run):
    ex = MT5OrderExecutor(conn(fake))
    ex._settings = SimpleNamespace(dry_run=dry_run)
    return ex


ENTRY = dict(symbol="EURUSD", action=OrderType.BUY, volume=0.1, price=1.10, sl=1.09, tp=1.12)


# ── DRY_RUN ───────────────────────────────────────────────────────────────────

def test_dry_run_is_the_default():
    from config.settings import Settings
    assert Settings.model_fields["dry_run"].default is True


def test_dry_run_blocks_entry_close_and_modify():
    fake = FakeBridge()
    ex = executor(fake, dry_run=True)
    results = [
        run(ex.execute_order(**ENTRY)),
        run(ex.close_position(ticket=7, symbol="EURUSD", volume=0.1, position_type=0)),
        run(ex.modify_position(ticket=7, sl=1.09)),
    ]
    assert fake.sent == []
    assert all(r["success"] is False and r["dry_run"] is True for r in results)


def test_order_goes_out_only_with_dry_run_off():
    fake = FakeBridge()
    assert run(executor(fake, dry_run=False).execute_order(**ENTRY))["success"] is True
    assert len(fake.sent) == 1


# ── Order validation ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("override", [
    {"sl": 0.0},                                      # no stop
    {"sl": None},                                     # no stop
    {"sl": 1.11},                                     # BUY stop above price
    {"action": OrderType.SELL, "sl": 1.09, "tp": 1.08},  # SELL stop below price
    {"tp": 1.05},                                     # BUY target below price
    {"volume": 0.0},                                  # refused size must not become 0.01
])
def test_invalid_entries_never_reach_mt5(override):
    fake = FakeBridge()
    result = run(executor(fake, dry_run=False).execute_order(**{**ENTRY, **override}))
    assert result["success"] is False
    assert fake.sent == []


def test_close_targets_the_ticket_instead_of_sending_an_opposite_order():
    fake = FakeBridge()
    run(executor(fake, dry_run=False).close_position(ticket=42, symbol="EURUSD", volume=0.1, position_type=0))
    assert fake.sent == [("close_position", 42)]


# ── Bridge gate (second layer, for scripts that skip the backend) ─────────────

@pytest.fixture
def bridge(monkeypatch):
    path = Path(__file__).resolve().parents[2] / "mt5_bridge_service.py"
    if not path.exists() or importlib.util.find_spec("fastapi") is None:
        pytest.skip("bridge file not mounted")
    monkeypatch.delenv("DRY_RUN", raising=False)
    spec = importlib.util.spec_from_file_location("bridge_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    class Forbidden:
        def __getattr__(self, name):
            raise AssertionError(f"MT5 touched in DRY_RUN: {name}")

    module.mt5 = Forbidden()
    module.MT5_AVAILABLE = True
    module._mt5_connected = True
    return module


def test_bridge_defaults_to_dry_run_on_every_write_route(bridge):
    assert bridge.DRY_RUN is True
    order = bridge.MT5OrderRequest(symbol="EURUSD", order_type="BUY", volume=0.1, sl=1.09)
    for result in (
        run(bridge.send_order(order)),
        run(bridge.place_trade({"symbol": "EURUSD", "type": "BUY", "lot_size": 0.1, "sl": 1.09})),
        run(bridge.close_position(bridge.ClosePositionRequest(ticket=1))),
        run(bridge.modify_position(bridge.ModifyPositionRequest(ticket=1, sl=1.09))),
    ):
        assert result["dry_run"] is True and result["success"] is False


@pytest.mark.parametrize("payload", [
    {"symbol": "EURUSD", "lot_size": 0.1},             # no stop
    {"symbol": "EURUSD", "lot_size": 500, "sl": 1.0},  # absurd size
    {"symbol": "EURUSD", "lot_size": "x", "sl": 1.0},  # not a number
])
def test_bridge_refuses_unsafe_entries(bridge, payload):
    with pytest.raises(bridge.HTTPException):
        run(bridge.place_trade(payload))


# ── Exposure unknown = blocked ────────────────────────────────────────────────

def test_positions_failure_raises_in_strict_mode_only():
    pm = PositionManager(conn(FakeBridge(positions=None)))
    assert run(pm.get_open_positions()) == []
    with pytest.raises(PositionsUnavailableError):
        run(pm.get_open_positions(strict=True))


@pytest.fixture
def risk(tmp_path, monkeypatch):
    monkeypatch.setattr(rm, "RISK_STATE_PATH", tmp_path / "risk_state.json")

    def make(account=None, positions=()):
        return rm.RiskManager(conn(FakeBridge(positions=positions, account=account)))

    make.path = tmp_path / "risk_state.json"
    return make


ACCOUNT = SimpleNamespace(balance=10_000.0, equity=10_000.0, login=1)


def test_new_position_blocked_when_exposure_unknown(risk):
    result = run(risk(account=ACCOUNT, positions=None).check_new_position("EURUSD", "BUY"))
    assert result["allowed"] is False and "unavailable" in result["reason"]


def test_correlation_failure_blocks(risk, monkeypatch):
    import correlation_manager as cm
    monkeypatch.setattr(cm.correlation_manager, "can_open_position_advanced",
                        lambda **k: (_ for _ in ()).throw(RuntimeError("boom")))
    assert risk(account=ACCOUNT)._check_correlation("EURUSD", "BUY", [])["allowed"] is False


# ── Sizing ────────────────────────────────────────────────────────────────────

def test_size_is_one_percent_of_balance(risk):
    # 100 pips on EURUSD = $1000 per lot plus $6 of commission; 1 % of 10k = $100 -> 0.0994 lot, floored
    assert run(risk(account=ACCOUNT).calculate_position_size("EURUSD", 0.0100)) == pytest.approx(0.09)


@pytest.mark.parametrize("distance", [0.0, -0.01, float("nan"), float("inf")])
def test_invalid_stop_distance_gives_no_size(risk, distance):
    assert run(risk(account=ACCOUNT).calculate_position_size("EURUSD", distance)) == 0.0


def test_no_account_gives_no_size(risk):
    assert run(risk(account=None).calculate_position_size("EURUSD", 0.01)) == 0.0


def test_minimum_lot_above_risk_cap_is_refused(risk):
    small = SimpleNamespace(balance=100.0, equity=100.0, login=1)
    # 0.01 lot with a 500 pip stop risks $5 = 5 % of a $100 account
    assert run(risk(account=small).calculate_position_size("EURUSD", 0.05)) == 0.0


def test_oil_minimum_stop_applies(risk):
    assert risk(account=ACCOUNT)._get_min_sl_pips("USOIL.cash") == 60


@pytest.mark.parametrize("signal", [
    SimpleNamespace(signal="BUY", entry_price=1.10, stop_loss=None, take_profit=1.12, confidence=80),
    SimpleNamespace(signal="BUY", entry_price=1.10, stop_loss=1.10, take_profit=1.12, confidence=80),
])
def test_executor_refuses_signal_without_real_stop(signal):
    fake = FakeBridge()
    risk_manager = SimpleNamespace(calculate_position_size=None)
    ex = TradeExecutor(executor(fake, dry_run=False), None, risk_manager=risk_manager)
    assert run(ex.execute_signal("EURUSD", "T", signal))["success"] is False
    assert fake.sent == []


def test_executor_refuses_when_sizing_fails_or_is_zero():
    signal = SimpleNamespace(signal="BUY", entry_price=1.10, stop_loss=1.09, take_profit=1.12, confidence=80)

    async def boom(**k):
        raise RuntimeError("no specs")

    async def zero(**k):
        return 0.0

    for sizing in (boom, zero):
        fake = FakeBridge()
        ex = TradeExecutor(executor(fake, dry_run=False), None,
                           risk_manager=SimpleNamespace(calculate_position_size=sizing))
        assert run(ex.execute_signal("EURUSD", "T", signal))["success"] is False
        assert fake.sent == []


# ── Kill-switch survives a restart ────────────────────────────────────────────

def test_drawdown_references_survive_restart(risk):
    run(risk(account=ACCOUNT).check_drawdown_limits())
    after_loss = SimpleNamespace(balance=8_900.0, equity=8_900.0, login=1)
    result = run(risk(account=after_loss).check_drawdown_limits())  # new instance = restart
    assert result["allowed"] is False


def test_other_account_does_not_inherit_references(risk):
    run(risk(account=ACCOUNT).check_drawdown_limits())
    # Its own day start is 9 600: a loss of 300, under the kill switch. Against the first account's 10 000 it would trip.
    other = SimpleNamespace(balance=9_600.0, equity=9_300.0, login=2)
    assert run(risk(account=other).check_drawdown_limits())["allowed"] is True


def test_trade_count_survives_restart(risk):
    first = risk(account=ACCOUNT)
    run(first.check_drawdown_limits())
    for _ in range(rm.MAX_TRADES_PER_HOUR):
        first.record_trade()
    assert risk(account=ACCOUNT)._check_trade_frequency()[0] is False


# ── Backtest engine ───────────────────────────────────────────────────────────

def bars(rows, start="2024-01-08 10:00"):
    index = pd.date_range(start, periods=len(rows), freq="15min", tz="UTC")
    df = pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=index)
    df["volume"] = 0
    df["time"] = df.index
    return df


def engine():
    return BacktestEngine(data_provider=None)


def config(**k):
    return BacktestConfig(strategy_name="X", symbol="EURUSD", timeframe="M15",
                          start_date="2024-01-01", end_date="2024-12-31", **k)


def long_position(**k):
    return {"type": "buy", "entry_price": 1.1000, "entry_time": pd.Timestamp("2024-01-08"),
            "lot_size": 1.0, "stop_loss": 1.0950, "take_profit": 1.1100, "risk_amount": 50.0,
            "symbol": "EURUSD", "active_from": 0, **k}


def test_gap_through_stop_fills_at_open():
    bar = bars([(1.0900, 1.0920, 1.0890, 1.0910)]).iloc[0]
    cfg = config(enable_spread=False, enable_slippage=False, enable_commission=False)
    trade, pnl = engine()._check_exit_realistic(long_position(), bar, bar.name, cfg)
    assert trade.exit_reason == "stop_loss"
    assert pnl == pytest.approx(-100 * 10.0)  # 100 pips, not the 50 of the stop


def test_commission_is_charged_once_per_round_trip():
    cfg = config(enable_spread=False, enable_slippage=False, enable_swap=False)
    trade, pnl = engine()._close_position_realistic(long_position(), 1.1100, pd.Timestamp("2024-01-09"), "take_profit", cfg)
    assert trade.commission_cost == pytest.approx(5.0)
    assert pnl == pytest.approx(100 * 10.0 - 5.0)
    assert commission_per_lot("US100.cash") == 0.0 and commission_per_lot("USOIL.cash") == 0.0
    assert commission_per_lot("EURUSD") == 5.0 and commission_per_lot("XAUUSD") == 6.0 and commission_per_lot("BTCUSD") == 6.0


def test_spread_cost_is_reported_in_dollars():
    # Bars are Bid prices: the buy side pays the whole spread, 0.1 pip × $10, the sell side nothing
    assert engine()._apply_spread(1.1, "buy", "EURUSD", True) == (pytest.approx(1.1 + 0.1 * 0.0001), pytest.approx(1.0))
    assert engine()._apply_spread(1.1, "sell", "EURUSD", True) == (1.1, 0.0)


def test_bars_are_bid_so_a_sell_is_stopped_on_the_ask():
    """MT5 bars are Bid prices and the broker sets off a sell's stop on the Ask. Replayed against the paper on
    2026-11-29, 20 sells were stopped there (Ask) and reached their target here (Bid bars read as mid prices)."""
    from strategies.base_strategy import Signal, StrategySignal
    from strategy_validation.validator import StrategyValidator, _SYMBOL_SPECS

    spec = _SYMBOL_SPECS["EURUSD"]
    spread = spec["spread"] * spec["pip"]
    idx = pd.date_range(end="2025-03-05 20:00", periods=70, freq="15min", tz="UTC")
    n = len(idx)
    df = pd.DataFrame({"open": 1.1, "high": 1.1002, "low": 1.0998, "close": 1.1, "volume": 1.0}, index=idx)
    df.iloc[n - 5, df.columns.get_loc("high")] = 1.1050 - spread / 2   # the Bid stays under the stop, the Ask does not

    class Sells:
        symbol = "EURUSD"

        def analyze(self, df, **kwargs):
            if len(df) - 1 == n - 10:
                return StrategySignal(signal=Signal.SELL, confidence=80, entry_price=1.1, stop_loss=1.1050, take_profit=1.0900)
            return StrategySignal(signal=Signal.HOLD, confidence=0)

    context = {"runtime_spec": {}, "timeframes": {}, "basket": {}, "smt": None}
    trade, = StrategyValidator()._simulate(strategy=Sells(), df_m15=df, strategy_name="TEST", runtime_context=context, symbol="EURUSD")
    assert (trade["exit_reason"], trade["exit_time"]) == ("stop_loss", idx[n - 5])
    assert trade["entry_price"] == pytest.approx(1.1 - spec["slippage"] * spec["pip"] / 2)   # sold at the Bid
    cfg = config(enable_slippage=False, enable_commission=False, enable_swap=False)
    found, = run(engine()._simulate_trading(df.assign(time=df.index), {}, Sells(), {}, cfg, 15))
    assert found.exit_reason == "stop_loss" and found.entry_price == pytest.approx(1.1)
    assert found.exit_price == pytest.approx(1.1050)   # bought back at the stop, an Ask price


def test_slippage_is_reproducible_with_a_seed():
    def draw():
        e = engine()
        return [e._apply_slippage(1.1, "buy", "EURUSD", "random")[0] for _ in range(5)]
    assert draw() == draw()


def test_oil_has_its_own_specs():
    params = engine()._get_execution_params("USOIL.cash")
    assert params["pip_size"] == 0.1 and params["pip_value_per_lot"] == 10.0


def test_sharpe_is_annualized_by_real_trade_frequency():
    trades = [SimpleNamespace(pnl=p) for p in (100, -50, 80, -20, 60, -30)]
    per_year_6 = BacktestMetrics(trades, 10_000, period_years=1.0).calculate()["sharpe_ratio"]
    assumed_252 = BacktestMetrics(trades, 10_000).calculate()["sharpe_ratio"]
    assert per_year_6 == pytest.approx(assumed_252 * (6 / 252) ** 0.5, abs=0.02)


# ── Validator ─────────────────────────────────────────────────────────────────

def test_validator_never_sees_the_forming_higher_timeframe_bar():
    index = pd.date_range("2024-01-08 00:00", periods=4, freq="4h", tz="UTC")
    h4 = pd.DataFrame({"close": [1.0, 2.0, 3.0, 4.0]}, index=index)
    state = dict(positions={"H4": 0}, indexes={"H4": h4.index}, lengths={"H4": 4})
    at = pd.Timestamp("2024-01-08 05:00", tz="UTC")  # the 04:00 bar closes at 08:00
    sliced = StrategyValidator._slice_named_dataframe_until(h4, "H4", at, timeframe="H4", **state)
    assert list(sliced["close"]) == [1.0]


def test_other_timeframes_are_live_s_last_closed_bars_only():
    from strategies.strategy_factory import StrategyFactory
    n = StrategyFactory.get_runtime_bar_count("H4") - 1
    index = pd.date_range("2024-01-01", periods=n + 50, freq="4h", tz="UTC")
    h4 = pd.DataFrame({"close": np.arange(n + 50.0)}, index=index)
    at = index[-1]   # the last bar is still forming
    state = dict(positions={"H4": 0}, indexes={"H4": h4.index}, lengths={"H4": len(h4)})
    v = StrategyValidator._slice_named_dataframe_until(h4, "H4", at, timeframe="H4", **state)
    e = engine()._slice_timeframe_until(h4, "H4", at, {"H4": 0}, {"H4": h4.index}, {"H4": len(h4)})
    for sliced in (v, e):
        assert len(sliced) == n and sliced.index[-1] == index[-2]


def _m5_frame():
    idx = pd.date_range("2024-01-08 10:00", periods=8, freq="5min", tz="UTC")
    return pd.DataFrame({"close": range(8)}, index=idx)


def test_validator_reads_other_timeframes_up_to_the_m15_close_like_live():
    m5 = _m5_frame()
    v = StrategyValidator.__new__(StrategyValidator)
    bar = pd.Timestamp("2024-01-08 10:15", tz="UTC")  # the signal is known at 10:30
    kwargs = v._build_runtime_kwargs(
        {"runtime_spec": {"timeframes": {"df_m5": "M5"}}, "timeframes": {"M5": m5}}, bar,
        {"M5": 0}, {"M5": m5.index}, {"M5": len(m5)}, {}, {}, {},
        {"key": "__smt__", "positions": {}, "indexes": {}, "lengths": {}},
    )
    assert kwargs["current_time"] == bar
    assert kwargs["df_m5"].index[-1] == pd.Timestamp("2024-01-08 10:25", tz="UTC")  # closes at 10:30


def test_backtest_reads_other_timeframes_up_to_the_primary_close_like_live(monkeypatch):
    from types import SimpleNamespace
    from backtesting.engine import BacktestEngine
    from strategies.strategy_factory import StrategyFactory

    monkeypatch.setattr(StrategyFactory, "get_runtime_spec", lambda name: {"timeframes": {"df_m5": "M5"}})
    m5 = _m5_frame()
    engine = BacktestEngine.__new__(BacktestEngine)
    bar = pd.Timestamp("2024-01-08 10:15", tz="UTC")
    kwargs = engine._build_runtime_kwargs(
        SimpleNamespace(strategy_name="X", timeframe="M15"), bar, {"M5": m5},
        {"M5": 0}, {"M5": m5.index}, {"M5": len(m5)}, {},
    )
    assert kwargs["current_time"] == bar
    assert kwargs["df_m5"].index[-1] == pd.Timestamp("2024-01-08 10:25", tz="UTC")
    # A timeframe name the data provider does not know loads H1: same duration, no crash.
    kwargs = engine._build_runtime_kwargs(
        SimpleNamespace(strategy_name="X", timeframe="M10"), bar, {"M5": m5},
        {"M5": 0}, {"M5": m5.index}, {"M5": len(m5)}, {},
    )
    assert kwargs["df_m5"].index[-1] == pd.Timestamp("2024-01-08 10:35", tz="UTC")


def test_validator_charges_exit_costs_and_commission():
    v = StrategyValidator.__new__(StrategyValidator)
    position = {"direction": "buy", "entry_price": 1.1000, "lots": 1.0, "pip": 0.0001,
                "exit_cost": 0.0001, "commission": 7.0}
    pnl, _ = v._calc_pnl(position, 1.1010, 10.0)
    assert pnl == pytest.approx(9 * 10.0 - 7.0)  # 10 pips less 1 pip of exit cost, less commission


def test_validator_sharpe_uses_trade_frequency():
    trades = [{"pnl": p, "return_pct": p / 100} for p in (10, -5, 8, -2, 6, -3)]
    with_period = compute_metrics(trades, 10_000, period_years=1.0)["sharpe"]
    without = compute_metrics(trades, 10_000)["sharpe"]
    assert with_period == pytest.approx(without * (6 / 252) ** 0.5, abs=0.01)




def test_qnn_validation_model_is_separate_from_live():
    import numpy as np
    from strategies.implementations import qnn_regime_strategy as q
    n = 400
    close = np.cumsum(np.random.default_rng(0).normal(0, 1, n)) + 1000
    df = pd.DataFrame({"open": close, "high": close + 1, "low": close - 1, "close": close, "volume": 1},
                      index=pd.date_range("2024-01-01", periods=n, freq="4h", tz="UTC"))
    q._MODEL_CACHE.clear()
    live, _, _ = q._train_or_load("T", df)
    validation, _, _ = q._train_or_load("T", df.iloc[:300], cache_ns="val:")
    assert validation is not live
    assert q._train_or_load("T", df)[0] is live
    q._set_validation_h4_context("T", df)
    assert "val:T" not in q._MODEL_CACHE and "T" in q._MODEL_CACHE
    q._MODEL_CACHE.clear()
    q._FULL_H4_CTX.clear()


# ── Decisions of 2026-11-03 ───────────────────────────────────────────────────

def demo_mt5(mode=0):
    return SimpleNamespace(account_info=lambda: SimpleNamespace(trade_mode=mode), ACCOUNT_TRADE_MODE_DEMO=0)


def test_bridge_arms_a_demo_account_only(bridge):
    bridge.mt5 = demo_mt5(mode=2)  # real account
    assert run(bridge.set_arming(bridge.ArmRequest(armed=True)))["success"] is False
    assert bridge._orders_blocked() is True

    bridge.mt5 = demo_mt5(mode=0)
    assert run(bridge.set_arming(bridge.ArmRequest(armed=True)))["success"] is True
    assert bridge._orders_blocked() is False

    run(bridge.set_arming(bridge.ArmRequest(armed=False)))
    assert bridge._orders_blocked() is True


def test_bridge_blocks_again_when_account_changes_or_arming_expires(bridge):
    bridge.mt5 = demo_mt5(mode=0)
    run(bridge.set_arming(bridge.ArmRequest(armed=True)))
    bridge.mt5 = demo_mt5(mode=2)  # terminal switched to a real account after arming
    assert bridge._orders_blocked() is True

    bridge.mt5 = demo_mt5(mode=0)
    bridge._demo_armed_until = 0.0  # TTL elapsed: the trading loop stopped renewing
    assert bridge._orders_blocked() is True


def live_engine(arming_result):
    from trading.live_trading_engine import LiveTradingEngine

    calls = []

    class Fake(FakeBridge):
        async def set_arming(self, armed):
            calls.append(armed)
            return arming_result

    engine = LiveTradingEngine.__new__(LiveTradingEngine)
    engine.mt5_conn = conn(Fake())
    engine.settings = SimpleNamespace(dry_run=True)
    engine.order_executor = executor(engine.mt5_conn.mt5, dry_run=True)
    engine.order_executor.mt5 = engine.mt5_conn
    engine._last_status_message = None
    return engine, calls


def test_unvalidated_strategies_trade_only_on_a_demo_account():
    engine, _ = live_engine({"success": True})
    assert engine._demo_trades_unvalidated() is False  # not started

    run(engine._set_order_arming(True))
    assert engine._demo_trades_unvalidated() is True

    run(engine._set_order_arming(False))
    assert engine._demo_trades_unvalidated() is False

    refused, _ = live_engine({"success": False, "error": "Not a demo account"})
    run(refused._set_order_arming(True))
    assert refused._demo_trades_unvalidated() is False

    real, _ = live_engine({"success": True})
    real.settings = SimpleNamespace(dry_run=False)
    run(real._set_order_arming(True))
    assert real._demo_trades_unvalidated() is False


@pytest.mark.parametrize("arming, passes_the_gate", [(True, True), (False, False)])
def test_validation_gate_lets_an_unvalidated_strategy_through_on_demo_only(arming, passes_the_gate, monkeypatch):
    import trading.live_trading_engine as lte
    monkeypatch.setattr(lte, "market_closed", lambda *args: False)   # the gate comes later: any day of the week
    engine, _ = live_engine({"success": True})
    run(engine._set_order_arming(arming))
    logged = []

    async def positions(strict=True):
        return []

    async def not_approved(name, symbol):
        return None

    async def log_signal(symbol, strategy, signal, executed, reason):
        logged.append(reason)

    engine._processed_signals = set()
    engine.position_manager = SimpleNamespace(get_open_positions=positions)
    engine.economic_calendar = SimpleNamespace(can_trade_now=lambda symbol: (True, "ok"))
    engine.validation_repo = SimpleNamespace(approved_risk_pct=not_approved)
    engine._log_signal = log_signal
    # validate_signal refuses, so the run stops right after the gate
    strategy = SimpleNamespace(get_name=lambda: "RSI", validate_signal=lambda signal: False, min_confidence=0)
    signal = SimpleNamespace(signal=SimpleNamespace(value="BUY"), confidence=70.0, stop_loss=1.0, take_profit=2.0)

    assert run(engine._process_signal("EURUSD", strategy, signal, {})) is False
    assert ("not validated" in logged[0]) is not passes_the_gate


def test_start_arms_orders_and_stop_disarms():
    engine, calls = live_engine({"success": True})
    assert run(engine._set_order_arming(True)) is True
    result = run(engine.order_executor.execute_order(**ENTRY))
    assert result["success"] is True and len(engine.mt5_conn.mt5.sent) == 1

    run(engine._set_order_arming(False))
    assert run(engine.order_executor.execute_order(**ENTRY))["dry_run"] is True
    assert len(engine.mt5_conn.mt5.sent) == 1 and calls == [True, False]


def test_refused_arming_keeps_orders_blocked():
    engine, _ = live_engine({"success": False, "error": "Not a demo account"})
    assert run(engine._set_order_arming(True)) is False
    assert "demo" in engine._last_status_message
    assert run(engine.order_executor.execute_order(**ENTRY))["dry_run"] is True
    assert engine.mt5_conn.mt5.sent == []


def test_d1_risk_is_one_percent_then_half_in_drawdown(tmp_path, monkeypatch):
    import d1_signal_engine as d1
    monkeypatch.setattr(d1, "D1_RISK_STATE", tmp_path / "state.json")
    assert d1.d1_risk_fraction(10_000.0) == 0.01
    assert d1.d1_risk_fraction(10_500.0) == 0.01
    assert d1.d1_risk_fraction(9_999.0) == 0.005
    (tmp_path / "state.json").write_text("corrupt")
    assert d1.d1_risk_fraction(10_000.0) == 0.005


def test_sentiment_blocks_when_the_feed_is_down():
    from sentiment_filter.filter import SentimentFilter
    from sentiment_filter.news_provider import NewsProvider, NewsUnavailableError

    provider = NewsProvider()

    async def dead():
        return []

    provider._fetch_raw = dead
    with pytest.raises(NewsUnavailableError):
        run(provider._get_articles())
    result = run(SentimentFilter(provider=provider).evaluate("EURUSD", "BUY", "RSI"))
    assert result["decision"] == "BLOCK" and result["volume_multiplier"] == 0.0


def calendar():
    path = Path(__file__).resolve().parents[1] / "mitnick-economic_calendar.py"
    spec = importlib.util.spec_from_file_location("calendar_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_calendar_blocks_without_fresh_data(monkeypatch):
    from datetime import datetime as real, timedelta, timezone

    module = calendar()

    class Tuesday(real):
        @classmethod
        def now(cls, tz=None):
            return real(2026, 11, 3, 12, 0, tzinfo=timezone.utc)

    monkeypatch.setattr(module, "datetime", Tuesday)
    cal = module.EconomicCalendar.__new__(module.EconomicCalendar)
    cal.last_update = None
    assert cal.can_trade_now("EURUSD")[0] is False
    cal.last_update = Tuesday.now() - timedelta(hours=3)
    assert cal.can_trade_now("EURUSD")[0] is False


def _calendar_at(monkeypatch, when):
    from datetime import datetime as real

    module = calendar()

    class Frozen(real):
        @classmethod
        def now(cls, tz=None):
            return when

    monkeypatch.setattr(module, "datetime", Frozen)
    return module, module.EconomicCalendar()


def _news(when, currency="USD", impact="High"):
    return {"title": "News", "currency": currency, "time": when, "impact": impact}


def test_calendar_keeps_blocking_after_a_refresh(monkeypatch):
    from datetime import datetime, timedelta, timezone

    now = datetime(2026, 11, 3, 14, 35, tzinfo=timezone.utc)
    module, cal = _calendar_at(monkeypatch, now)

    async def fetch():
        return [_news(now - timedelta(minutes=5)), _news(now + timedelta(hours=100))]

    cal.fetch_events = fetch
    assert run(cal.update_events(force=True)) is True

    allowed, reason = cal.can_trade_now("EURUSD")
    assert allowed is False and "occurred" in reason
    # The News page asks for 7 days, past events are not "upcoming"
    assert len(cal.get_upcoming_events(hours=168)) == 1


def test_calendar_waits_before_asking_again_after_a_failure(monkeypatch):
    from datetime import datetime, timezone

    _, cal = _calendar_at(monkeypatch, datetime(2026, 11, 3, 12, 0, tzinfo=timezone.utc))
    calls = []

    async def fetch():
        calls.append(1)
        return []

    cal.fetch_events = fetch
    assert run(cal.update_events()) is False
    assert run(cal.update_events()) is False
    assert len(calls) == 1
    # The start of the trading loop still asks
    run(cal.update_events(force=True))
    assert len(calls) == 2


def test_calendar_blocks_news_on_sunday_evening_only(monkeypatch):
    from datetime import datetime, timedelta, timezone

    evening = datetime(2026, 11, 8, 23, 40, tzinfo=timezone.utc)
    module, cal = _calendar_at(monkeypatch, evening)

    async def fetch():
        return [_news(evening + timedelta(minutes=10), currency="JPY")]

    cal.fetch_events = fetch
    run(cal.update_events(force=True))
    assert cal.can_trade_now("USDJPY")[0] is False
    assert cal.can_trade_now("EURUSD")[0] is True

    for closed in (datetime(2026, 11, 7, 12, 0, tzinfo=timezone.utc),
                   datetime(2026, 11, 8, 20, 59, tzinfo=timezone.utc)):
        _, off = _calendar_at(monkeypatch, closed)
        assert off.can_trade_now("USDJPY")[0] is True


@pytest.mark.parametrize("symbol", ["US100.cash", "US30.cash", "US500.cash", "NAS100", "US2000", "GER40.cash", "USOIL.cash", "UKOIL.cash"])
def test_calendar_blocks_indices_and_oil_on_usd_news_only(monkeypatch, symbol):
    from datetime import datetime, timedelta, timezone

    now = datetime(2026, 11, 6, 13, 25, tzinfo=timezone.utc)
    _, cal = _calendar_at(monkeypatch, now)
    news = {"currency": "USD"}

    async def fetch():
        return [_news(now + timedelta(minutes=5), currency=news["currency"])]

    cal.fetch_events = fetch
    run(cal.update_events(force=True))
    assert cal.can_trade_now(symbol)[0] is False

    news["currency"] = "EUR"
    run(cal.update_events(force=True))
    assert cal.can_trade_now(symbol)[0] is True


def test_calendar_keeps_events_for_all_currencies(monkeypatch):
    from datetime import datetime, timezone

    now = datetime(2026, 11, 3, 12, 0, tzinfo=timezone.utc)
    _, cal = _calendar_at(monkeypatch, now)
    item = {"title": "G7", "country": "All", "date": "2026-11-03T12:05:00+00:00", "impact": "High"}
    event = cal._parse_event(item, now)
    assert event["currency"] == "All"
    cal.last_update = now
    cal._events_by_currency = {"All": [event]}
    assert cal.can_trade_now("EURUSD")[0] is False


def test_deflated_sharpe_rewards_edge_and_punishes_many_trials():
    import numpy as np
    from strategy_validation.performance_calculator import deflated_sharpe

    rng = np.random.default_rng(1)
    noise = rng.normal(0.0, 1.0, 1000)
    edge = rng.normal(0.4, 1.0, 1000)
    assert deflated_sharpe(noise, 190) < 0.5
    assert deflated_sharpe(edge, 190) > 0.95
    weak = rng.normal(0.08, 1.0, 1000)
    assert deflated_sharpe(weak, 190) < deflated_sharpe(weak, 2)
    assert deflated_sharpe(edge[:10], 190) == 0.0  # too few trades to say anything


def test_trial_count_counts_every_trial_ever_made(tmp_path, monkeypatch):
    """Discord study, 2026-11-26: the Deflated Sharpe counts the research's trials too, not only tonight's pairs."""
    from strategy_validation.validation_engine import STRATEGIES, SYMBOLS
    from strategy_lab import registry
    from strategy_validation.validator import N_VALIDATION_TRIALS, RESEARCH_TRIALS, validation_trials
    assert RESEARCH_TRIALS >= 5_560
    base = RESEARCH_TRIALS + len(STRATEGIES) * len(SYMBOLS)
    assert N_VALIDATION_TRIALS >= base   # plus the strategy lab's settings (owner, 2026-12-01), counted at load
    monkeypatch.setattr(registry, "REGISTRY_DIR", tmp_path / "registry")   # a lab with no trial yet
    monkeypatch.setattr(registry, "TUNE_DIR", tmp_path / "tune")
    assert validation_trials() == base


def test_night_validates_every_live_symbol_in_two_lanes_of_their_own():
    from strategy_validation import validation_engine as ve

    live = {"EURUSD", "GBPUSD", "USDJPY", "EURJPY", "GBPJPY", "XAUUSD", "XAGUSD", "US100.cash", "US500.cash", "USOIL.cash",
            "UKOIL.cash", "US30.cash", "BTCUSD", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD", "AUDJPY"}
    assert set(ve.SYMBOLS) == live and len(ve.SYMBOLS) == len(live)
    seen = {0: [], 1: []}

    def runner(lane):
        async def run(name, symbol, timeout, on_progress=None):
            seen[lane].append((name, symbol))
            await asyncio.sleep(0)   # the other lane runs meanwhile
            return {}
        return SimpleNamespace(run=run, stop=lambda: None)

    engine = ve.ValidationEngine.__new__(ve.ValidationEngine)
    engine._new_runners = lambda n_symbols: [runner(0), runner(1)]
    asyncio.run(engine.run_all(None, strategies=["RSI_STRATEGY", "EMA_PULLBACK"]))
    symbols = [{s for _, s in seen[k]} for k in (0, 1)]
    assert not symbols[0] & symbols[1] and symbols[0] | symbols[1] == live   # a symbol's bars live in one child only
    assert len(seen[0]) + len(seen[1]) == 2 * len(live) and ve.ValidationEngine._progress["done"] == 2 * len(live)


def test_lanes_fill_the_cores_while_the_memory_holds_them():
    """Owner, 2026-11-29: use the PC to the full by itself. One lane per core left over, fewer while their memory
    (0.5 GB + 0.17 GB a symbol each) would not fit in what is free, less 1 GB kept for MongoDB, paper and live."""
    from strategy_validation.validation_engine import lane_count

    assert lane_count(18, cores=16, available=6.0e9) == 3     # this PC: Docker's 8 GB, backend and MongoDB running
    assert lane_count(18, cores=16, available=20e9) == 14     # given more memory, every core but two
    assert lane_count(18, cores=16, available=3.0e9) == 1 and lane_count(18, cores=2, available=20e9) == 1
    assert lane_count(1, cores=16, available=20e9) == 1       # never more lanes than symbols


def test_default_run_skips_the_slow_strategies_and_a_named_run_gets_them():
    from strategy_validation import validation_engine as ve
    seen, waits = [], []

    async def run(name, symbol, timeout, on_progress=None):
        seen.append(name), waits.append(timeout)
        return {}

    engine = ve.ValidationEngine.__new__(ve.ValidationEngine)
    engine._new_runners = lambda n_symbols: [SimpleNamespace(run=run, stop=lambda: None)]
    asyncio.run(engine.run_all(None, symbols=["EURUSD"]))
    assert seen == [s for s in ve.STRATEGIES if s not in ve.SLOW_STRATEGIES]
    assert set(waits) == {ve.PER_TEST_TIMEOUT}
    seen.clear(), waits.clear()
    asyncio.run(engine.run_all(None, strategies=["CHOON_SCALP"], symbols=["EURUSD"]))
    assert seen == ["CHOON_SCALP"] and waits == [ve.SLOW_TEST_TIMEOUT]


def test_validation_runs_in_its_own_process_and_is_killed_at_the_limit():
    """In the backend's process the tests shared the GIL with paper and live: 387-422 s alone, timeouts at night."""
    from strategy_validation.validation_engine import _ValidationProcess

    runner = _ValidationProcess()
    try:
        result = asyncio.run(runner.run("RSI_STRATEGY", "NOSUCHSYMBOL", 300))   # no data: answers at once
        assert result["error"] == "Insufficient M15 data" and runner._proc.is_alive()
        child = runner._proc
        with pytest.raises(asyncio.TimeoutError):
            asyncio.run(runner.run("JUAN_SWING_FIB", "EURUSD", 1))   # minutes of work: killed after 1 s
        child.join(5)
        assert runner._proc is None and not child.is_alive()
    finally:
        runner.stop()


def test_validation_applies_the_exits_a_signal_asks_for():
    v = StrategyValidator.__new__(StrategyValidator)
    pos = {"direction": "buy", "entry_price": 100.0, "sl": 90.0, "tp": 125.0, "breakeven_r": 1.5,
           "exit_server_time": "2026-03-02T21:15:00"}
    bar = lambda t, hi, lo: pd.Series({"high": hi, "low": lo}, name=pd.Timestamp(t, tz="UTC"))
    assert v._check_exit(pos, bar("2026-03-02 10:00", 114.0, 95.0)) is None and pos["sl"] == 90.0
    assert v._check_exit(pos, bar("2026-03-02 10:15", 115.0, 95.0)) is None and pos["sl"] == 100.0
    assert v._check_exit(pos, bar("2026-03-02 10:30", 116.0, 99.0)) == "stop_loss"  # the moved stop
    pos["sl"] = 90.0
    assert v._check_exit(pos, bar("2026-03-02 20:45", 101.0, 99.0)) is None
    assert v._check_exit(pos, bar("2026-03-02 21:00", 101.0, 99.0)) == "time_exit"
    plain = {"direction": "buy", "entry_price": 100.0, "sl": 90.0, "tp": 125.0}
    assert v._check_exit(plain, bar("2026-03-02 21:00", 115.0, 95.0)) is None and plain["sl"] == 90.0


def test_paper_applies_the_exits_a_signal_asks_for():
    from datetime import datetime, timezone
    from paper_trading import paper_monitor as pm
    from paper_trading.paper_engine import paper_engine

    monitor = next(v for v in vars(pm).values() if isinstance(v, type) and hasattr(v, "_check_sl_tp"))
    meta = {"breakeven_r": 1.5, "exit_server_time": "2026-03-02T21:15:00"}
    pos = {"ticket": 7, "account_id": "A", "symbol": "XAUUSD", "action": "SELL", "entry_price": 100.0,
           "stop_loss": 110.0, "take_profit": 75.0, "signal_metadata": meta}
    # Server clock = New York + 7 h: 19:14 UTC is 21:14 in winter, 19:15 UTC is 21:15.
    assert not monitor._time_exit_due(pos, datetime(2026, 3, 2, 19, 14, tzinfo=timezone.utc))
    assert monitor._time_exit_due(pos, datetime(2026, 3, 2, 19, 15, tzinfo=timezone.utc))
    assert not monitor._time_exit_due({**pos, "signal_metadata": {}})
    assert not monitor._breakeven_due(pos, 85.5, 85.1)  # a SELL exits at the ask: 14.9 of the 15 needed
    assert monitor._breakeven_due(pos, 85.0, 85.0)
    assert not monitor._breakeven_due({**pos, "stop_loss": 100.0}, 85.0, 85.0)  # already moved
    assert not monitor._breakeven_due({**pos, "signal_metadata": {}}, 85.0, 85.0)

    calls = []

    async def record(*args, **kwargs):
        calls.append(args)

    async def positions(db):
        return [pos]

    self = monitor.__new__(monitor)
    self._db = object()

    async def tick(symbol):
        return {"bid": 85.0, "ask": 85.0}

    self._get_tick, self._close_and_notify = tick, record
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(paper_engine, "get_all_open_positions", positions)
        mp.setattr(paper_engine, "update_unrealized_pnl", record)
        mp.setattr(paper_engine, "move_stop", record)
        mp.setattr(monitor, "_time_exit_due", staticmethod(lambda p, now: False))
        run(self._check_all_positions())
        assert (self._db, 7, 100.0) in calls and not any("TIME_EXIT" in c for c in calls)
        calls.clear()
        mp.setattr(monitor, "_time_exit_due", staticmethod(lambda p, now: True))
        run(self._check_all_positions())
        assert any("TIME_EXIT" in c for c in calls)


def test_ichimoku_gives_the_signals_of_its_research_rule(monkeypatch):
    """Asked bar by bar, the strategy must answer like the whole-series rule tested in research/prop_strategies."""
    import strategies.implementations.ichimoku_xau_h1_strategy as ichi
    from strategies.base_strategy import Signal
    from strategies.strategy_factory import StrategyFactory

    loader = StrategyValidator().loader
    m15, h1 = loader.load("XAUUSD", "M15"), loader.load("XAUUSD", "H1")
    if m15 is None or h1 is None or m15.empty or h1.empty:
        pytest.skip("no backtest data for XAUUSD")
    h1 = h1[(h1.index >= "2023-11-01") & (h1.index < "2024-05-01")]
    mid = lambda n: (h1["high"].rolling(n).max() + h1["low"].rolling(n).min()) / 2  # noqa: E731
    tenkan, kijun, close = mid(9), mid(26), h1["close"]
    span_a, span_b = ((tenkan + kijun) / 2).shift(26), mid(52).shift(26)
    above = tenkan > kijun
    turned = above.ne(above.shift(1)) & kijun.shift(1).notna()
    buy = turned & above & (close > np.maximum(span_a, span_b)) & (close > close.shift(26))
    sell = turned & ~above & (close < np.minimum(span_a, span_b)) & (close < close.shift(26))
    low26, high26 = h1["low"].rolling(26).min(), h1["high"].rolling(26).max()

    monkeypatch.setattr(ichi, "MAX_DAILY", 99)
    StrategyFactory.reset_strategy_daily_state()
    strategy = StrategyFactory.create("ICHIMOKU_XAU_H1", "XAUUSD", 15)
    expected, got = {}, {}
    for pos in range(ichi.MIN_BARS, len(h1) + 1):
        stamp = h1.index[pos - 1] + pd.Timedelta(minutes=45)  # the M15 bar that closes with this H1 bar
        if stamp not in m15.index:
            continue
        i = m15.index.get_loc(stamp)
        entry = float(m15["close"].iloc[i])
        if buy.iloc[pos - 1] and entry > low26.iloc[pos - 1]:
            expected[stamp] = ("BUY", float(low26.iloc[pos - 1]))
        elif sell.iloc[pos - 1] and entry < high26.iloc[pos - 1]:
            expected[stamp] = ("SELL", float(high26.iloc[pos - 1]))
        signal = strategy.analyze(df=m15.iloc[i - 4:i + 1], df_h1=h1.iloc[:pos], symbol="XAUUSD", index=-1, indicators={})
        if signal.signal != Signal.HOLD:
            got[stamp] = (signal.signal.value, signal.stop_loss)
            assert signal.take_profit == pytest.approx(entry + ichi.RR * (entry - signal.stop_loss))
        if i > 0:  # between two H1 closes the strategy says nothing, whatever the bars show
            early = strategy.analyze(df=m15.iloc[i - 5:i], df_h1=h1.iloc[:pos], symbol="XAUUSD", index=-1, indicators={})
            assert early.signal == Signal.HOLD
    StrategyFactory.reset_strategy_daily_state()
    assert len(expected) >= 20 and {"BUY", "SELL"} == {side for side, _ in expected.values()}
    assert got.keys() == expected.keys()
    for stamp, (side, stop) in expected.items():
        assert got[stamp][0] == side and got[stamp][1] == pytest.approx(stop), stamp


def test_paper_closes_ichimoku_when_tenkan_goes_back_across_kijun():
    from paper_trading import paper_monitor as pm
    from paper_trading.paper_engine import paper_engine
    from strategies.implementations.ichimoku_xau_h1_strategy import exit_due

    def bars(last):  # 30 flat H1 bars at 100, then 9 at `last`: Tenkan sits on them, Kijun halfway
        price = [100.0] * 30 + [last] * 9
        return pd.DataFrame({"high": [p + 1 for p in price], "low": [p - 1 for p in price], "close": price},
                            index=pd.date_range("2026-03-02", periods=39, freq="h", tz="UTC"))

    assert exit_due(bars(90.0), "BUY") and not exit_due(bars(110.0), "BUY")
    assert exit_due(bars(110.0), "SELL") and not exit_due(bars(90.0), "SELL")
    assert not exit_due(None, "BUY") and not exit_due(bars(90.0).iloc[-10:], "BUY")  # no bars: the stop stays in charge

    monitor = next(v for v in vars(pm).values() if isinstance(v, type) and hasattr(v, "_check_sl_tp"))
    pos = {"ticket": 9, "account_id": "A", "symbol": "XAUUSD", "action": "BUY", "strategy": "ICHIMOKU_XAU_H1",
           "entry_price": 100.0, "stop_loss": 80.0, "take_profit": 500.0, "signal_metadata": {}}
    calls, frames = [], {}

    async def record(*args, **kwargs):
        calls.append(args)

    async def positions(db):
        return [pos]

    async def tick(symbol):
        return {"bid": 100.0, "ask": 100.0}

    async def candles(symbol, timeframe, count=300):
        return frames["h1"]

    self = monitor.__new__(monitor)
    self._db = object()
    self._get_tick, self._close_and_notify, self._get_candles = tick, record, candles
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(paper_engine, "get_all_open_positions", positions)
        mp.setattr(paper_engine, "update_unrealized_pnl", record)
        frames["h1"] = bars(110.0)
        run(self._check_all_positions())
        assert not any("TK_CROSS" in c for c in calls)
        frames["h1"] = bars(90.0)
        run(self._check_all_positions())
        assert any("TK_CROSS" in c for c in calls)
        calls.clear()
        pos["strategy"] = "RSI"  # the exit belongs to this strategy only
        run(self._check_all_positions())
        assert not any("TK_CROSS" in c for c in calls)


def test_paper_applies_the_live_position_rule_to_each_account():
    from paper_trading import paper_monitor as pm

    monitor = next(v for v in vars(pm).values() if isinstance(v, type) and hasattr(v, "_position_rule"))
    held = lambda *syms: [{"symbol": s, "action": "BUY", "unrealized_pnl": 0.0} for s in syms]  # noqa: E731
    ok = lambda sym, *open_: monitor._position_rule(sym, "BUY", held(*open_))["allowed"]  # noqa: E731
    assert ok("XAUUSD") and ok("USDJPY", "XAUUSD", "US100.cash")
    assert not ok("AUDUSD", "XAUUSD", "US100.cash", "USOIL.cash")       # three already open
    assert not ok("GBPUSD", "EURUSD") and not ok("US500.cash", "US100.cash") and not ok("UKOIL.cash", "USOIL.cash")
    assert not ok("XAGUSD", "XAUUSD") and not ok("NZDUSD", "AUDUSD") and not ok("US30.cash", "US500.cash")
    assert not ok("GBPJPY", "GBPUSD")                                    # one GBP pair at most
    assert not ok("AUDJPY", "USDJPY")                                    # table: 0.82
    assert ok("BTCUSD", "XAUUSD", "EURUSD") and monitor.PAPER_MAX_POSITIONS == 3


def test_paper_api_refuses_an_empty_account_id():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from api.routes import paper_trading_routes as routes

    app = FastAPI()
    app.include_router(routes.router)
    client = TestClient(app)
    body = {"symbols": ["XAUUSD"], "risk_pct": 1.0}
    for bad in ("", "   "):
        assert client.post("/paper/strategies/RSI/start", json={**body, "account_id": bad}).status_code == 422
        assert client.post("/paper/strategies/RSI/stop", json={"account_id": bad}).status_code == 422
        assert client.post("/paper/accounts", json={"strategy": "RSI", "account_id": bad}).status_code == 422
    assert routes.StartStrategyRequest(account_id="PAPER_RSI_1", symbols=["EURUSD"]).account_id == "PAPER_RSI_1"
    assert routes.CreateAccountRequest(strategy="RSI").account_id is None  # the engine names it


def test_bootstrap_keeps_the_losing_streaks():
    from strategy_validation.performance_calculator import compute_sharpe, run_permutation_test

    streaks = np.tile(np.r_[np.full(60, 1.0), np.full(60, -0.8)], 6)
    rng = np.random.default_rng(42)
    one_by_one = np.mean([compute_sharpe(streaks[rng.integers(0, len(streaks), len(streaks))]) <= 0 for _ in range(1000)])
    assert run_permutation_test(streaks.tolist())["p_value"] > one_by_one + 0.03
    noise = np.random.default_rng(1).normal(0.1, 1.0, 900)
    one_by_one = np.mean([compute_sharpe(noise[rng.integers(0, 900, 900)]) <= 0 for _ in range(1000)])
    assert abs(run_permutation_test(noise.tolist())["p_value"] - one_by_one) < 0.03  # no streak, no change


def test_monte_carlo_block_bootstrap_resamples_runs_of_trades():
    from optimization.monte_carlo import MonteCarloSimulator

    pnls = [float(i) for i in range(27)]
    sample = MonteCarloSimulator(seed=1)._block_bootstrap_method(pnls)
    assert len(sample) == 27 and sample[1] == (sample[0] + 1) % 27 and sample[2] == (sample[0] + 2) % 27
    result = MonteCarloSimulator(seed=1).run_simulations([{"pnl": p - 13} for p in pnls], n_simulations=20, methods=["block_bootstrap"])
    assert result["n_simulations"] == 20


def test_pbo_separates_a_real_edge_from_noise():
    from strategy_validation.performance_calculator import compute_pbo

    average = np.mean([compute_pbo(np.random.default_rng(s).normal(0, 1, (320, 40)), n_parts=10)["pbo"] for s in range(30)])
    assert 0.4 < average < 0.6
    noise = np.random.default_rng(7).normal(0, 1, (320, 40))
    edge = noise.copy()
    edge[:, 3] += 1.0
    found = compute_pbo(edge)
    assert found["pbo"] == 0.0 and found["best_loses_out_of_sample"] == 0.0
    assert found["trials"] == 40 and found["periods"] == 320 and found["splits"] == 12870
    assert compute_pbo(noise[:10])["pbo"] is None
    assert compute_pbo(np.zeros((320, 1)))["pbo"] is None


def test_weekly_returns_group_on_the_monday_of_the_exit():
    from strategy_validation.performance_calculator import weekly_returns

    trades = [{"exit_time": pd.Timestamp(d, tz="UTC"), "return_pct": r}
              for d, r in (("2026-03-02", 1.0), ("2026-03-06", -0.25), ("2026-03-09", 0.5))]
    assert weekly_returns(trades) == {"2026-03-02": 0.75, "2026-03-09": 0.5}


def test_pbo_route_reads_the_weekly_returns():
    from collections import defaultdict
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from api.routes import validation_routes as routes
    from database.connection import get_database

    rng = np.random.default_rng(3)
    weeks = [f"w{i:03d}" for i in range(64)]
    rows = [{w: float(x) for w, x in zip(weeks, rng.normal(0, 1, 64))} for _ in range(6)]

    async def stored(self, min_trades=30):
        return rows

    async def nothing(self, min_trades=30):
        return []

    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[get_database] = lambda: defaultdict(object)
    client = TestClient(app)
    url = f"{routes.router.prefix}/pbo"
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(routes.ValidationRepository, "get_weekly_returns", stored)
        body = client.get(url).json()
        assert body["trials"] == 6 and body["periods"] == 64 and 0.0 <= body["pbo"] <= 1.0
        mp.setattr(routes.ValidationRepository, "get_weekly_returns", nothing)
        assert client.get(url).json()["pbo"] is None


class _Minutes:
    """Loader with one M15 bar of M1 extremes."""

    def __init__(self, highs, lows):
        self.minutes = (np.array(highs, dtype=float), np.array(lows, dtype=float))

    def m1_extremes(self, symbol, start, end):
        return self.minutes


def test_m1_bars_say_whether_the_stop_or_the_target_came_first():
    v = StrategyValidator.__new__(StrategyValidator)
    bar = pd.Series({"high": 125.0, "low": 90.0}, name=pd.Timestamp("2026-03-02 10:00", tz="UTC"))
    buy = {"symbol": "XAUUSD", "direction": "buy", "entry_price": 100.0, "sl": 90.0, "tp": 125.0}
    sell = {"symbol": "XAUUSD", "direction": "sell", "entry_price": 110.0, "sl": 125.0, "tp": 90.0}
    assert v._check_exit(buy, bar) == "stop_loss"  # no loader, as before
    v.loader = _Minutes([105, 125, 110], [99, 100, 90])
    assert v._check_exit(buy, bar) == "take_profit"
    assert v._check_exit(sell, bar) == "stop_loss"  # the same minutes reach its stop at 125 first
    v.loader = _Minutes([105, 110, 125], [90, 100, 100])
    assert v._check_exit(buy, bar) == "stop_loss"
    assert v._check_exit(sell, bar) == "take_profit"
    v.loader = _Minutes([125, 110], [90, 100])
    assert v._check_exit(buy, bar) == "stop_loss"  # same minute: the worst case stays
    v.loader = _Minutes([110, 125], [100, 101])
    assert v._check_exit(buy, bar) == "take_profit"  # the stop was never touched on M1


def test_loader_keeps_only_the_m1_extremes_and_cuts_them_by_time():
    from strategy_validation.data_loader import CSVDataLoader

    index = pd.date_range("2026-03-02 10:00", periods=30, freq="1min", tz="UTC")
    frame = pd.DataFrame({"high": np.arange(30.0), "low": -np.arange(30.0)}, index=index)
    loader = CSVDataLoader()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(CSVDataLoader, "_m1_arrays", {})
        mp.setattr(loader, "_load_m1", lambda symbol: frame)
        highs, lows = loader.m1_extremes("TEST", index[15], index[15] + pd.Timedelta(minutes=15))
        assert highs.tolist() == list(np.arange(15.0, 30.0)) and lows[0] == -15.0
        assert loader.m1_extremes("TEST", index[-1] + pd.Timedelta(hours=1), index[-1] + pd.Timedelta(hours=2)) is None
        mp.setattr(loader, "_load_m1", lambda symbol: None)
        assert loader.m1_extremes("NONE", index[0], index[1]) is None


def test_loader_falls_back_on_ftmo_m15_bars_and_never_invents_finer_ones(tmp_path):
    """Symbols HistData lacks: FTMO's M15 bars, on the server clock as they are; no M1, no M5, no minute tie-break."""
    from strategy_validation import data_loader as dl

    (tmp_path / "ftmo").mkdir()
    t = pd.date_range("2026-03-02 00:00", periods=96 * 3, freq="15min")
    price = 100.0 + np.arange(len(t)) * 0.01
    pd.DataFrame({"time": t.strftime("%Y%m%d %H%M%S"), "open": price, "high": price + 0.5, "low": price - 0.5,
                  "close": price + 0.005, "volume": 0}).to_csv(tmp_path / "ftmo" / "US30_M15MT5.csv", index=False)
    (tmp_path / "ftmo" / "UKOIL_M15MT5.csv").write_bytes((tmp_path / "ftmo" / "US30_M15MT5.csv").read_bytes())
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(dl, "DATA_PATH", str(tmp_path))
        mp.setattr(dl.CSVDataLoader, "_cache", {})
        mp.setattr(dl.CSVDataLoader, "_m1_arrays", {})
        loader = dl.CSVDataLoader()
        m15, h4, d1 = loader.load("US30.cash", "M15"), loader.load("US30.cash", "H4"), loader.load("US30.cash", "D1")
        assert len(m15) == len(t) and m15.index[0] == pd.Timestamp("2026-03-02 00:00", tz="UTC")   # no clock shift
        assert len(h4) == 18 and h4["high"].iloc[0] == pytest.approx(price[:16].max() + 0.5)
        assert len(d1) == 3 and d1["close"].iloc[0] == pytest.approx(price[95] + 0.005)
        assert loader.load("US30.cash", "M5") is None and loader.load("US30.cash", "M1") is None
        assert loader.m1_extremes("US30.cash", t[0].tz_localize("UTC"), t[1].tz_localize("UTC")) is None
        assert len(loader.load("UKOIL.cash", "M15")) == len(t)   # the .cash names find their file
        assert loader.load("NZDUSD", "M15") is None   # no file: still no data


def test_ftmo_m1_file_gives_every_timeframe_and_wins_over_the_other_sources(tmp_path):
    from strategy_validation import data_loader as dl

    (tmp_path / "ftmo").mkdir()
    (tmp_path / "m1").mkdir()
    (tmp_path / "US30").mkdir()   # a HistData folder that must be ignored
    (tmp_path / "US30" / "US30.csv").write_text("time,open,high,low,close,volume\n20260302 000000,1,1,1,1,0\n")
    t = pd.date_range("2026-03-02 00:00", periods=96, freq="15min")
    price = 100.0 + np.arange(len(t)) * 0.01
    pd.DataFrame({"time": t.strftime("%Y%m%d %H%M%S"), "open": price, "high": price + 0.5, "low": price - 0.5,
                  "close": price + 0.005, "volume": 0}).to_csv(tmp_path / "ftmo" / "US30_M15MT5.csv", index=False)
    m = pd.date_range("2026-03-02 00:00", periods=96 * 15, freq="1min")
    minute = 200.0 + np.arange(len(m)) * 0.001   # another level: proves which feed each frame comes from
    pd.DataFrame({"time": m.strftime("%Y%m%d %H%M%S"), "open": minute, "high": minute + 0.1, "low": minute - 0.1,
                  "close": minute, "volume": 1.0}).to_csv(tmp_path / "m1" / "US30_M1.csv.gz", index=False)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(dl, "DATA_PATH", str(tmp_path))
        mp.setattr(dl.CSVDataLoader, "_cache", {})
        mp.setattr(dl.CSVDataLoader, "_m1_arrays", {})
        loader = dl.CSVDataLoader()
        m15 = loader.load("US30.cash", "M15")
        assert len(m15) == 96 and m15["close"].iloc[0] == pytest.approx(minute[14])   # from the minutes, not the M15 file
        m5 = loader.load("US30.cash", "M5")
        assert len(m5) == 96 * 3 and m5.index[0] == pd.Timestamp("2026-03-02 00:00", tz="UTC")   # no clock shift
        assert m5["high"].iloc[0] == pytest.approx(minute[4] + 0.1) and m5["close"].iloc[0] == pytest.approx(minute[4])
        highs, lows = loader.m1_extremes("US30.cash", pd.Timestamp("2026-03-02 00:15", tz="UTC"),
                                         pd.Timestamp("2026-03-02 00:30", tz="UTC"))
        assert len(highs) == 15 and lows[0] == pytest.approx(minute[15] - 0.1)
        shuffled = dl.ShuffledLoader(loader, "US30.cash", pd.Timestamp("2026-03-02", tz="UTC"), seed=3)
        assert shuffled._is_m1 and shuffled.load("US30.cash", "M15")["close"].iloc[0] > 150   # built from the minutes
        (tmp_path / "ftmo" / "UKOIL_M15MT5.csv").write_bytes((tmp_path / "ftmo" / "US30_M15MT5.csv").read_bytes())
        assert loader.load("UKOIL.cash", "M15")["close"].iloc[0] == pytest.approx(100.005)   # no M1 file: FTMO M15
        assert loader.load("UKOIL.cash", "M5") is None


def test_cost_stress_pays_spread_and_slippage_twice():
    from strategy_validation.validator import _SYMBOL_SPECS

    spec = _SYMBOL_SPECS["EURUSD"]
    trades = [{"pnl": 100.0, "lot_size": 1.0}, {"pnl": -50.0, "lot_size": 0.5}]
    extra = (spec["spread"] + spec["slippage"]) * spec["pip_val"]
    stressed = StrategyValidator._stress_costs(trades, "EURUSD", 1.0)
    assert stressed["total_return"] == pytest.approx((50.0 - 1.5 * extra) / 100.0, abs=1e-3)
    assert stressed["profit_factor"] == pytest.approx((100.0 - extra) / (50.0 + 0.5 * extra), abs=1e-3)


def test_validator_sizes_like_the_live_policy():
    import inspect
    from config.risk_config import D1_DRAWDOWN_RISK_FRACTION, D1_MAX_RISK_FRACTION, M15_RISK_DRAWDOWN_PCT, M15_RISK_NORMAL_PCT
    assert (M15_RISK_NORMAL_PCT, M15_RISK_DRAWDOWN_PCT) == (1.0, 0.5)
    assert (D1_MAX_RISK_FRACTION, D1_DRAWDOWN_RISK_FRACTION) == (0.01, 0.005)
    assert "M15_RISK_DRAWDOWN_PCT" in inspect.getsource(StrategyValidator._simulate)


def test_rss_feed_is_parsed_and_a_dead_feed_is_skipped(monkeypatch):
    import io
    import urllib.request
    from sentiment_filter.news_provider import NewsProvider

    xml = b"<rss><channel><item><title>ECB holds</title><description>&lt;p&gt;Euro firm&lt;/p&gt;</description></item></channel></rss>"

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout: (
        (_ for _ in ()).throw(OSError("down")) if "dead" in req.full_url else Resp(xml)
    ))
    assert NewsProvider._read_rss_sync("https://dead.example", 1) == []
    assert NewsProvider._read_rss_sync("https://ok.example", 1) == [{"title": "ECB holds", "body": "Euro firm"}]


# ── Pair-aware sentiment ──────────────────────────────────────────────────────

@pytest.mark.parametrize("symbol, title, expected", [
    ("EURUSD", "Euro climbs on strong German data", 1),
    ("EURUSD", "US Dollar gains on solid jobs report", -1),
    ("EURUSD", "Dollar weakens across the board", -1),
    ("EURUSD", "EUR/USD rallies above 1.10", 1),
    ("EURUSD", "Dollar gains against the euro", -1),            # the first one named is the subject
    ("USDJPY", "USD/JPY faces a 160 ceiling", 1),
    ("USDJPY", "Yen surges on intervention talk", -1),
    ("GBPUSD", "British Pound: resistance caps recovery against US Dollar", 1),
    ("XAUUSD", "Gold falls near $3,900 amid rising US yields", 1),
    ("XAUUSD", "Dollar slips as yields ease", -1),
    ("AUDUSD", "Australian Dollar rises after RBA", 1),         # not read as the US dollar
    ("EURUSD", "Mexican Peso tumbles against US Dollar", 0),    # someone else's news
    ("EURUSD", "Singapore Dollar: range-bound against US Dollar", 0),
    ("EURUSD", "British Pound: resistance caps recovery against US Dollar", 0),
    ("EURUSD", "Gold falls as dollar firms", 0),
    ("EURUSD", "USD/JPY faces a ceiling as hikes threaten carry trades", 0),  # another pair
    ("USDJPY", "US Dollar slides as RBA hike lifts the Aussie", 0),
    ("EURUSD", "European gas: tensions keep TTF near EUR 100", 0),
    ("XAUUSD", "Gold turns lower as volatile oil keeps traders cautious", 1),  # oil is secondary here
    ("EURUSD", "U.S. dollar slides on weak data", -1),
    ("AUDUSD", "Regulator probes fraud at audit firm", None),   # AUD must not match inside words
    ("EURUSD", "Fed signals a hawkish path", None),             # central banks: tone is not direction
    ("EURUSD", "Europe stocks open higher", None),              # euro must not match Europe
    ("US100.cash", "Nasdaq falls on chip selloff", None),       # no legs: tone applies directly
])
def test_orientation(symbol, title, expected):
    from sentiment_filter.pair_orientation import orientation
    assert orientation(symbol, title) == expected


def sentiment_filter_for(headlines):
    from sentiment_filter.filter import SentimentFilter

    class Provider:
        async def get_symbol_headlines(self, symbol):
            return list(headlines)

    class Scorer:
        def score(self, text):
            return 0.8 if "up" in text else -0.8

    return SentimentFilter(scorer=Scorer(), provider=Provider())


def test_bullish_dollar_news_supports_selling_eurusd():
    good_usd = ["US Dollar up on jobs", "Dollar up on yields"]
    assert run(sentiment_filter_for(good_usd).evaluate("EURUSD", "SELL", "RSI"))["decision"] == "ALLOW"
    assert run(sentiment_filter_for(good_usd).evaluate("EURUSD", "BUY", "RSI"))["decision"] == "BLOCK"
    # The same headlines point the other way for a pair quoted the other way round.
    assert run(sentiment_filter_for(good_usd).evaluate("USDJPY", "BUY", "RSI"))["decision"] == "ALLOW"
    assert run(sentiment_filter_for(good_usd).evaluate("USDJPY", "SELL", "RSI"))["decision"] == "BLOCK"


def test_news_about_other_assets_does_not_count():
    other = ["Mexican Peso up on Banxico", "Gold up on dollar", "Singapore Dollar up"]
    result = run(sentiment_filter_for(other).evaluate("EURUSD", "SELL", "RSI"))
    assert result["decision"] == "ALLOW" and result["n_articles"] == 0


def test_provider_judges_relevance_on_the_title():
    from sentiment_filter.news_provider import NewsProvider

    articles = [
        {"title": "Copper: supply risks grow", "body": "The US dollar and the euro barely moved."},
        {"title": "Euro firm on PMI", "body": "Details."},
        {"title": "Nasdaq drops", "body": "Euro unchanged."},
    ]
    assert NewsProvider().get_headlines(articles, "EURUSD") == ["Euro firm on PMI"]
    assert NewsProvider().get_headlines(articles, "US100.cash") == ["Nasdaq drops"]


# ── Whole-repo pass, 2026-11-04 ──────────────────────────────────────────────

@pytest.mark.parametrize("symbol,per_price_unit", [
    ("USOIL.cash", 100.0), ("UKOIL.cash", 100.0), ("EURUSD", 100_000.0),
    ("XAUUSD", 100.0), ("US100.cash", 1.0), ("usoil.CASH", 100.0),
])
def test_paper_pnl_per_price_unit_per_lot(symbol, per_price_unit):
    from paper_trading.paper_engine import _pip_size, _pip_value_per_lot
    assert _pip_value_per_lot(symbol) / _pip_size(symbol) == pytest.approx(per_price_unit)


def test_paper_has_no_fixed_lot_cap_like_live():
    """Owner, 2026-11-18: 1 % of the account, 0.5 % in drawdown, no fixed cap. US500 was held at 2 lots."""
    from paper_trading.paper_monitor import PaperPositionMonitor as M
    sig = SimpleNamespace(symbol="US500.cash", entry_price=7400.0, stop_loss=7380.0)
    account = {"initial_balance": 10_000.0, "balance": 10_000.0, "risk_pct": 1.0}
    volume = M._calc_volume(SimpleNamespace(), account, sig, None, current_symbol="US500.cash", actual_entry=7400.0)
    assert volume == pytest.approx(5.0)   # $100 / (20 points x $1 per lot)


def _paper_volume(balance, atr_ratio_low=False):
    from paper_trading.paper_monitor import PaperPositionMonitor as M
    n = 130
    rng = [0.010] * n
    if atr_ratio_low:
        rng = [0.010] * (n - 20) + [0.001] * 20  # current ATR far below its mean: LOW_VOL
    h4 = pd.DataFrame({
        "open": [1.10] * n, "close": [1.10] * n,
        "high": [1.10 + r / 2 for r in rng], "low": [1.10 - r / 2 for r in rng],
    })
    account = {"initial_balance": 10_000.0, "balance": balance, "risk_pct": 1.0}
    sig = SimpleNamespace(symbol="EURUSD", entry_price=1.10, stop_loss=1.09)  # 100 pips, $10/pip
    me = SimpleNamespace()
    return M._calc_volume(me, account, sig, h4, current_symbol="EURUSD", actual_entry=1.10)


def test_paper_risk_is_on_the_capital_and_half_in_drawdown():
    assert _paper_volume(10_000.0) == pytest.approx(0.09)  # $100 / ($1000 + $6 of commission), floored
    assert _paper_volume(12_000.0) == pytest.approx(0.09)  # on the capital, not on gains, like live
    assert _paper_volume(9_000.0) == pytest.approx(0.04)   # 0.5 % of 9 000 = 45 $, 0.045 lot floored


def test_low_volatility_never_raises_the_risk():
    from strategies.implementations.volatility_regime_filter import get_regime_multiplier
    assert _paper_volume(10_000.0, atr_ratio_low=True) == pytest.approx(0.09)
    n = 130
    rng = [0.010] * (n - 20) + [0.001] * 20
    h4 = pd.DataFrame({"open": [1.1] * n, "close": [1.1] * n,
                       "high": [1.1 + r / 2 for r in rng], "low": [1.1 - r / 2 for r in rng]})
    assert get_regime_multiplier(h4) == 1.25  # the filter still reports it, sizing ignores it


def test_every_engine_tells_the_strategy_its_symbol():
    import inspect
    from trading.live_trading_engine import LiveTradingEngine
    assert "symbol=strategy.symbol" in inspect.getsource(StrategyValidator._simulate)
    assert "symbol=strategy.symbol" in inspect.getsource(BacktestEngine._simulate_trading)
    assert "symbol=symbol" in inspect.getsource(LiveTradingEngine._check_signals)


def test_choon_uses_the_right_pip_when_told_the_symbol():
    from strategies.implementations.choon_scalp_strategy import _pip_size
    assert _pip_size("XAUUSD") == 0.1 and _pip_size("") == 0.0001


def test_strategies_accept_the_runtime_kwargs():
    import inspect
    import strategies.implementations  # noqa: F401
    from strategies.strategy_factory import StrategyFactory
    assert StrategyFactory._strategy_registry
    for name, cls in StrategyFactory._strategy_registry.items():
        params = inspect.signature(cls.analyze).parameters
        assert any(p.kind is p.VAR_KEYWORD for p in params.values()), name


def test_news_sniper_prefers_the_true_clock():
    import inspect
    from strategies.implementations.macro_news_sniper_strategy import MacroNewsSniperStrategy as S
    assert 'kwargs.get("wall_clock_utc")' in inspect.getsource(S.analyze)


def test_rsi_is_the_same_in_every_engine():
    import inspect
    from paper_trading.paper_monitor import PaperPositionMonitor
    from strategy_validation.data_loader import CSVDataLoader as Loader
    for src in (inspect.getsource(BacktestEngine), inspect.getsource(Loader), inspect.getsource(PaperPositionMonitor)):
        assert "ewm(com=13, adjust=False)" in src


def test_approval_is_found_under_its_alias():
    from database.repositories.validation_repository import ValidationRepository

    class Coll:
        async def find_one(self, query, projection=None, sort=None):
            names = query["strategy_name"]["$in"]
            if "TREND_RSI_PULLBACK" in names:   # approved since 2026-12-17: at the risk its FTMO check passed
                return {"tests": {"approved": True}, "ftmo_risk_pct": 0.25}
            return {"tests": {"approved": True}} if "RSI_STRATEGY" in names else None

    repo = ValidationRepository.__new__(ValidationRepository)
    repo.collection = Coll()
    repo.settings = SimpleNamespace(allow_unvalidated_strategies=False)
    assert asyncio.run(repo.is_strategy_approved("RSI", "EURUSD")) is True
    assert asyncio.run(repo.is_strategy_approved("RSI_STRATEGY", "EURUSD")) is True
    assert asyncio.run(repo.is_strategy_approved("TJR", "EURUSD")) is False
    assert asyncio.run(repo.approved_risk_pct("RSI", "EURUSD")) == 1.0             # approved before 2026-12-17: 1 %
    assert asyncio.run(repo.approved_risk_pct("TREND_RSI_PULLBACK", "EURUSD")) == 0.25
    assert asyncio.run(repo.approved_risk_pct("TJR", "EURUSD")) is None


def test_synthetic_walk_forward_is_refused():
    from fastapi import HTTPException
    from api.routes.backtest_routes import run_walk_forward_backtest
    with pytest.raises(HTTPException) as e:
        asyncio.run(run_walk_forward_backtest(SimpleNamespace(), SimpleNamespace(), None))
    assert e.value.status_code == 503


# --- second pass: D1 balance, AI analysis, bridge filling, backtest scripts ---
def test_d1_never_sizes_lots_without_a_real_balance(monkeypatch):
    import d1_signal_engine as d1

    async def no_answer(session, path):
        return None

    async def forbidden(*a, **k):
        raise AssertionError("scan went on without a real balance")

    monkeypatch.setattr(d1, "_get", no_answer)
    monkeypatch.setattr(d1, "is_dangerous_session", lambda: False)
    monkeypatch.setattr(d1, "check_ftmo_daily_dd", forbidden)
    assert asyncio.run(d1.fetch_account_balance(None)) is None
    assert asyncio.run(d1.scan_once(None, d1.DailyState(), {})) == 0


def test_d1_balance_zero_is_not_replaced_by_a_default(monkeypatch):
    import d1_signal_engine as d1

    async def zero(session, path):
        return {"success": True, "balance": 0}

    monkeypatch.setattr(d1, "_get", zero)
    assert asyncio.run(d1.fetch_account_balance(None)) is None


def test_ai_analysis_absent_sends_nothing(monkeypatch):
    import ai_analysis_scheduler as sched
    import ai_post_trade_analyzer as analyzer

    monkeypatch.setattr(analyzer, "_call_workspace", lambda slug, msg: None)
    monkeypatch.setattr(sched, "_DELAY_SECONDS", 0)
    monkeypatch.setattr(sched, "_save_ai_json", lambda *a: (_ for _ in ()).throw(AssertionError("saved")))
    monkeypatch.setattr(sched, "_telegram_message_url", lambda: (_ for _ in ()).throw(AssertionError("sent")))
    result = analyzer.AIPostTradeAnalyzer().analyze({"symbol": "EURUSD", "ticket": 1, "outcome": "SL"})
    assert result["unavailable"] is True
    sched._background_worker({"symbol": "EURUSD", "ticket": 1, "outcome": "SL"})


def test_bridge_filling_mode_reads_the_symbol_flags(bridge):
    bridge.mt5 = SimpleNamespace(ORDER_FILLING_FOK=0, ORDER_FILLING_IOC=1, ORDER_FILLING_RETURN=2)
    pick = lambda flags: bridge._filling_mode(SimpleNamespace(filling_mode=flags))
    assert pick(3) == 1  # FOK+IOC: the FTMO symbols, IOC as before
    assert pick(2) == 1
    assert pick(1) == 0  # FOK only was sent as IOC, which the broker refuses
    assert pick(0) == 2


def test_backtest_scripts_do_not_use_random_prices():
    root = Path(__file__).resolve().parents[2]
    scripts = ["run_all_strategies_backtest.py", "run_all_strategies_backtest_1y_advanced.py", "optimize_all_strategies_for_trades.py"]
    if not (root / scripts[0]).exists():
        pytest.skip("root scripts not mounted")
    for name in scripts:
        text = (root / name).read_text(encoding="utf-8")
        assert "use_mock=True" not in text and "make_backtest_data_provider()" in text


def test_signal_metadata_can_be_stored_in_mongodb():
    import bson
    import numpy as np
    from strategies.base_strategy import Signal, StrategySignal

    sig = StrategySignal(signal=Signal.BUY, confidence=70, metadata={"a": np.True_, "b": [np.float64(1.5)], "c": {"d": np.int64(2)}})
    assert sig.metadata == {"a": True, "b": [1.5], "c": {"d": 2}}
    bson.encode(sig.metadata)
    assert StrategySignal(signal=Signal.HOLD, confidence=0).metadata == {}


def test_simulation_keeps_its_own_daily_caps():
    from strategies.strategy_factory import StrategyFactory, in_simulation
    import strategies.implementations.rsi_strategy as rsi
    import strategies.implementations.choon_scalp_strategy as choon

    StrategyFactory._scope_daily_state()
    rsi._daily_signals["live"] = 3
    choon._DailyState.get("EURUSD", "2026-01-01")["trades"] = 2

    def simulated_day():
        assert "live" not in rsi._daily_signals
        rsi._daily_signals["simulated"] = 1
        choon._DailyState.get("EURUSD", "2020-01-01")
        choon._DailyState.cleanup_old("2020-01-01")
        StrategyFactory.reset_strategy_daily_state()
        assert len(rsi._daily_signals) == 0

    in_simulation(simulated_day)()
    assert rsi._daily_signals["live"] == 3 and "simulated" not in rsi._daily_signals
    assert choon._DailyState.get("EURUSD", "2026-01-01")["trades"] == 2
    del rsi._daily_signals["live"]


def test_paper_keeps_its_own_daily_caps():
    """Paper's signals used up live's caps: live VWAP started at 3/3 on 2026-11-16."""
    from strategies.strategy_factory import paper_caps
    import strategies.implementations.vwap_reversal_strategy as vwap

    saved = dict(vwap._daily_signals)
    live = vwap._daily_count()
    with paper_caps():
        paper = vwap._daily_count()
        for _ in range(vwap.MAX_DAILY):
            vwap._daily_increment()
        assert vwap._daily_count() == paper + vwap.MAX_DAILY
    assert vwap._daily_count() == live          # paper's three leave live's cap untouched
    vwap._daily_increment()
    with paper_caps():
        assert vwap._daily_count() == paper + vwap.MAX_DAILY   # and live's signal is not paper's
        vwap._daily_signals.clear()
    vwap._daily_signals.clear()
    vwap._daily_signals.update(saved)


def test_each_paper_account_keeps_its_own_daily_caps():
    """PAPER_ASIAN_RANGE_BREAKOUT (18 symbols) used up ASIAN's 4 a day before PAPER_BEST_PER_SYMBOL read
    USDJPY: Best missed the trades live took on 2026-12-01 and 03."""
    from strategies.strategy_factory import paper_caps
    import strategies.implementations.vwap_reversal_strategy as vwap

    saved, live = dict(vwap._daily_signals), vwap._daily_count()
    with paper_caps("PAPER_A"):
        for _ in range(vwap.MAX_DAILY):
            vwap._daily_increment()
        assert vwap._daily_count() == vwap.MAX_DAILY
    with paper_caps("PAPER_B"):
        assert vwap._daily_count() == 0          # A's signals leave B's cap untouched
        vwap._daily_increment()
    with paper_caps("PAPER_A"):
        assert vwap._daily_count() == vwap.MAX_DAILY
    assert vwap._daily_count() == live           # and live's
    for account in ("PAPER_A", "PAPER_B"):
        with paper_caps(account):
            vwap._daily_signals.clear()
    vwap._daily_signals.clear()
    vwap._daily_signals.update(saved)


def test_live_does_not_analyse_a_bar_without_the_timeframes_it_needs():
    """JUAN traded GBPUSD (2026-11-17) and AUDUSD (2026-11-18) on M15 bars when the bridge lost the H4 ones."""
    from strategies.base_strategy import Signal, StrategySignal
    from trading.live_trading_engine import LiveTradingEngine

    bars = pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0},
                        index=pd.date_range("2026-11-18 10:00", periods=600, freq="15min", tz="UTC"))
    lost = {16388}   # H4
    seen = []

    class Juan:
        timeframe = 15

        def get_name(self):
            return "JUAN_SWING_FIB"

        def analyze(self, **kw):
            seen.append(sorted(k for k in kw if k.startswith("df_")))
            return StrategySignal(signal=Signal.HOLD, confidence=0, reasons=["hold"])

    async def market(symbol, timeframe=15):
        return None if timeframe in lost else {"df": bars, "indicators": {}}

    async def log(**kw):
        pass

    engine = LiveTradingEngine.__new__(LiveTradingEngine)
    engine._active_strategies, engine._last_analyzed_bar = {"AUDUSD": [Juan()]}, {}
    engine._check_cooldown, engine._get_market_data, engine._log_signal = (lambda symbol: True), market, log

    run(engine._check_signals())
    assert seen == [] and engine._last_analyzed_bar == {}   # not analysed, and asked again next cycle
    lost.clear()
    run(engine._check_signals())
    assert seen == [["df_d1", "df_h1", "df_h4"]]


def test_paper_does_not_analyse_a_bar_without_the_timeframes_it_needs():
    import inspect
    from paper_trading.paper_monitor import PaperPositionMonitor as M
    from strategies.strategy_factory import StrategyFactory

    need = StrategyFactory.missing_runtime_inputs
    assert need("JUAN_SWING_FIB", "EURUSD", {"df_h1": 1, "df_d1": 1}) == ["H4"]
    assert need("JUAN_SWING_FIB", "EURUSD", {"df_h1": 1, "df_d1": 1, "df_h4": 1}) == []
    basket = StrategyFactory.get_runtime_spec("MOMENTUM_CROSS_ASSET")["basket"]["symbols"]
    partial = {s: 1 for s in basket if s not in ("EURUSD", "XAGUSD")}   # a smaller basket ranks differently
    assert need("MOMENTUM_CROSS_ASSET", "EURUSD", {"df_d1": 1, "df_basket": partial}) == ["XAGUSD D1"]
    assert need("MOMENTUM_CROSS_ASSET", "EURUSD", {"df_d1": 1, "df_basket": {**partial, "XAGUSD": 1}}) == []
    assert need("TJR", "EURUSD", {"df_h4": 1, "df_m5": 1}) == ["GBPUSD H4"]   # SMT bonus missing: other trades
    assert need("TJR", "US500.cash", {"df_h4": 1, "df_m5": 1}) == []          # no SMT pair for it
    # fewer closed bars than live reads (309 D1): JUAN took its 200-day average on H4 instead
    assert need("JUAN_SWING_FIB", "EURUSD", {"df_h1": [0] * 259, "df_d1": [0] * 100, "df_h4": [0] * 499}) == ["D1"]
    assert need("JUAN_SWING_FIB", "EURUSD", {"df_h1": [0] * 259, "df_d1": [0] * 309, "df_h4": [0] * 499}) == []
    source = inspect.getsource(M._check_signals)
    assert source.index("missing_runtime_inputs(strategy_name, symbol, extra_kwargs)") < source.index("_analyze_as_paper")
    assert "self._last_analyzed_bar.pop(bar_key, None)" in source


def test_paper_analyses_off_the_event_loop_with_its_own_caps():
    """Each paper analysis held the event loop live shares: live took 2.6 s a symbol at the M15 close (2026-11-22)."""
    import inspect
    import threading
    import time
    import strategies.implementations.vwap_reversal_strategy as vwap
    from paper_trading.paper_monitor import PaperPositionMonitor as M, _analyze_as_paper
    from strategies.strategy_factory import StrategyFactory, paper_caps

    class Busy:
        def analyze(self, **kw):
            end = time.perf_counter() + 0.3   # CPU-bound, like a research rule on 24 000 bars
            while time.perf_counter() < end:
                pass
            vwap._daily_increment()           # from the worker thread: must count on paper's caps
            return threading.current_thread()

    async def cycle():
        ticks = 0

        async def live():
            nonlocal ticks
            while True:
                ticks += 1
                await asyncio.sleep(0.01)

        task = asyncio.create_task(live())
        await asyncio.sleep(0)
        worker = await asyncio.to_thread(_analyze_as_paper, Busy(), {}, {}, "PAPER_TEST")
        task.cancel()
        return worker, ticks

    StrategyFactory._scope_daily_state()
    saved, live_count = dict(vwap._daily_signals), vwap._daily_count()
    worker, ticks = run(cycle())
    assert worker is not threading.main_thread() and ticks >= 5   # live kept its turns during the analysis
    assert vwap._daily_count() == live_count                      # paper's signal left live's cap alone
    with paper_caps("PAPER_TEST"):
        vwap._daily_signals.clear()
    vwap._daily_signals.clear()
    vwap._daily_signals.update(saved)
    assert "asyncio.to_thread(_analyze_as_paper" in inspect.getsource(M._check_signals)
    assert "asyncio.to_thread(" in inspect.getsource(M._research_exit_due)


def test_validation_skips_bars_without_the_bars_live_reads():
    """Live reads 499 closed H4 bars: the validation analyses no bar before it has as many."""
    from strategies.base_strategy import Signal, StrategySignal
    from strategies.strategy_factory import StrategyFactory
    from strategy_validation.validator import StrategyValidator

    idx = pd.date_range("2023-02-01", "2023-08-15", freq="15min", tz="UTC")
    close = 1.10 + 0.0005 * np.sin(np.arange(len(idx)) / 50)
    df = pd.DataFrame({"open": close, "high": close + 0.0002, "low": close - 0.0002, "close": close, "volume": 1.0}, index=idx)
    h4 = df.resample("4h").agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
    h4 = h4[h4.index >= "2023-03-01"]   # H4 history starts a month after M15
    seen = []

    class AlwaysBuy:
        symbol = "EURUSD"

        def analyze(self, df, **kwargs):
            seen.append((df.index[-1], len(kwargs["df_h4"])))
            c = float(df["close"].iloc[-1])
            return StrategySignal(signal=Signal.BUY, confidence=80, entry_price=c, stop_loss=c - 0.05, take_profit=c + 0.05)

    context = {"runtime_spec": StrategyFactory.get_runtime_spec("RSI"), "timeframes": {"H4": h4}, "basket": {}, "smt": None}
    trades = StrategyValidator()._simulate(strategy=AlwaysBuy(), df_m15=df, strategy_name="RSI",
                                           runtime_context=context, symbol="EURUSD")
    assert trades and seen and min(n for _, n in seen) >= 499
    # The first bar analysed is the M15 bar that closes with the 499th H4 bar (it once passed only because these
    # dates fell in the old excluded period, which pushed the first analysis to August).
    assert seen[0][0] + pd.Timedelta(minutes=15) == h4.index[0] + pd.Timedelta(hours=4 * 499)


def test_validation_says_which_backtest_data_is_missing():
    """AUDUSD and US30.cash have no backtest files: MOMENTUM_CROSS_ASSET ranked a smaller basket than live."""
    from strategy_validation.validator import StrategyValidator

    idx = pd.date_range("2023-01-01", "2023-06-01", freq="15min", tz="UTC")
    df = pd.DataFrame({"open": 1.1, "high": 1.101, "low": 1.099, "close": 1.1, "volume": 1.0}, index=idx)
    loader = SimpleNamespace(load=lambda symbol, timeframe, **kw: None if symbol in ("AUDUSD", "US30.cash") else df)
    result = StrategyValidator(data_loader=loader).validate("MOMENTUM_CROSS_ASSET", "EURUSD")
    assert result["error"] == "No backtest data for AUDUSD D1, US30.cash D1"


def _paper_on_a_mute_bridge():
    """A paper monitor whose bridge never answers, counting what it asks."""
    from paper_trading.paper_monitor import PaperPositionMonitor

    asked = []

    class Mute:
        async def symbol_info_tick(self, symbol):
            asked.append("tick")
            return None

        async def copy_rates_from_pos(self, symbol, timeframe, start, count):
            asked.append(("rates", timeframe))
            return None

    monitor = PaperPositionMonitor()
    monitor._mt5_conn = SimpleNamespace(mt5=Mute(), is_bridge_mode=True)
    return monitor, asked


def test_paper_asks_a_silent_bridge_once(monkeypatch):
    """Bridge timeouts, 2026-11-22: each failed tick became up to 8 requests (2 retries at once, 3 through
    another path to the same bridge, then M5 bars for a synthetic price), each failed candle read 2."""
    import aiohttp

    monkeypatch.setattr(aiohttp, "ClientSession", lambda *a, **k: (_ for _ in ()).throw(AssertionError("second path")))
    monitor, asked = _paper_on_a_mute_bridge()
    assert run(monitor._get_tick("EURUSD")) is None and asked == ["tick"]
    asked.clear()
    assert run(monitor._get_candles("EURUSD", 15, 300)) is None and asked == [("rates", 15)]


def test_paper_reads_each_symbol_once_per_signal_cycle():
    import inspect
    from paper_trading.paper_monitor import PaperPositionMonitor as M

    source = inspect.getsource(M._check_signals)
    assert "_get_candles(symbol, 15, 300)" not in source   # 31 accounts read the same bars: ~540 requests a minute
    assert 'self._get_cached_candles_for_runtime(symbol, "M15", runtime_candle_cache)' in source


def test_research_history_grows_by_the_new_bars_without_reading_it_again():
    """Reading the 24 000 bars again was 90 requests of 5 000 bars at each M15 close."""
    from paper_trading.paper_monitor import PaperPositionMonitor
    from strategies.implementations.research_rules_strategy import M15_BARS

    t = pd.date_range("2025-01-01", periods=M15_BARS + 1, freq="15min", tz="UTC")
    full = pd.DataFrame({"open": np.arange(len(t), dtype=float), "high": 0.0, "low": 0.0, "close": 0.0}, index=t)
    monitor = PaperPositionMonitor()
    monitor._research_long["EURUSD"] = (t[-2], full.iloc[:-1])

    async def no_long_read(*a, **k):
        raise AssertionError("read again")

    monitor._get_candles_long = no_long_read
    df = run(monitor._research_m15("EURUSD", full.iloc[-300:]))
    assert len(df) == M15_BARS and df.index[-1] == t[-1] and df["open"].iloc[0] == 1.0   # oldest bar dropped
    assert df.index.is_monotonic_increasing and not df.index.duplicated().any()


def test_bridge_client_keeps_connections_less_long_than_the_bridge():
    """Reusing a connection the bridge closed after 5 s failed ("Can not write request body"); a new connection per
    request made Docker's link to the host stall 20-60 s (one kept connection: no stall in 1 185 requests)."""
    from mt5.bridge_client import MT5BridgeClient

    async def connector():
        session = await MT5BridgeClient(base_url="http://bridge.invalid", timeout=5)._get_session()
        try:
            return session.connector.force_close, session.connector._keepalive_timeout
        finally:
            await session.close()

    force_close, keepalive = run(connector())
    assert force_close is False and 0 < keepalive < 5


@pytest.mark.parametrize("endpoint, sends", [("/mt5/copy_rates_from_pos", 2), ("/mt5/arming", 2), ("/mt5/order_send", 1)])
def test_bridge_client_sends_a_read_again_once_never_an_order(endpoint, sends):
    import aiohttp
    from mt5.bridge_client import MT5BridgeClient

    sent = []

    class Answer:
        async def __aenter__(self):
            if len(sent) == 1:
                raise aiohttp.ServerDisconnectedError()
            return SimpleNamespace(status=200, json=self.json)

        async def __aexit__(self, *a):
            return False

        async def json(self):
            return {"success": True}

    class Session:
        def post(self, url, json=None):
            sent.append(url)
            return Answer()

    client = MT5BridgeClient(base_url="http://bridge.invalid", timeout=5)

    async def session():
        return Session()

    client._get_session = session
    result = run(client._post(endpoint, {"symbol": "EURUSD"}))
    assert len(sent) == sends and result["success"] is (sends == 2)


def test_live_sizes_on_mt5_specs_with_no_fixed_lot_cap(risk):
    """Owner, 2026-11-18: the risk alone sizes the lot. BTC was held at 0.1 lot, oil at 0.2."""
    class Mt5Specs(FakeBridge):
        async def symbol_info(self, symbol):   # BTCUSD as FTMO's MT5 gives it: $1 a point a lot
            return SimpleNamespace(trade_tick_value=0.01, trade_tick_size=0.01, volume_min=0.01,
                                   volume_max=5.0, volume_step=0.01, point=0.01, digits=2)

    on_mt5 = rm.RiskManager(conn(Mt5Specs(account=ACCOUNT)))
    assert run(on_mt5.calculate_position_size("BTCUSD", 250.0)) == pytest.approx(0.39)   # $100 / ($250 + $6)
    # With the price the real commission counts, 0.065 % of $63 700 = $41.4: $100 / $291.4
    assert run(on_mt5.calculate_position_size("BTCUSD", 250.0, price=63_700.0)) == pytest.approx(0.34)
    assert run(risk(account=ACCOUNT).calculate_position_size("BTCUSD", 250.0)) <= 0.10     # fallback specs: capped


def test_tjr_h4_sweep_reads_the_last_closed_candle():
    import pandas as pd
    from strategies.strategy_factory import StrategyFactory

    tjr = StrategyFactory.create("TJR", "EURUSD", 15)
    rows = [(1.10, 1.1010, 1.0990, 1.1000)] * 30
    rows[20] = (1.10, 1.1050, 1.0990, 1.1000)  # swing high
    rows[-1] = (1.1000, 1.1060, 1.0999, 1.1001)  # closed candle: wick above it, close back below
    df = pd.DataFrame(rows, columns=["open", "high", "low", "close"],
                      index=pd.date_range("2024-01-01", periods=30, freq="4h"))
    sweep = tjr._detect_h4_sweep(df)
    assert sweep["swept"] and sweep["direction"] == "SELL" and sweep["invalidation"] == 1.1060


def test_momentum_median_of_three_symbols_holds():
    import numpy as np
    import pandas as pd
    from datetime import datetime, timezone
    from strategies.strategy_factory import StrategyFactory

    idx = pd.date_range("2023-01-01", periods=400, freq="1D")
    frame = lambda slope: pd.DataFrame({"close": 100 * np.exp(slope * np.arange(400))}, index=idx)
    mom = StrategyFactory.create("MOMENTUM_CROSS_ASSET", "B", 15)
    sig = mom.analyze(
        frame(0.001), symbol="B", df_d1=frame(0.001),
        df_basket={"A": frame(0.0), "C": frame(0.002)},
        current_time=datetime(2024, 6, 3, 1, tzinfo=timezone.utc),  # 1 June was a Saturday
    )
    assert sig.signal.value == "HOLD" and any("both lists" in r for r in sig.reasons)


def test_qnn_one_class_model_stays_neutral(monkeypatch):
    import numpy as np
    import pandas as pd
    from strategies.implementations import qnn_regime_strategy as q

    rng = np.random.default_rng(1)
    close = 1.1 + np.cumsum(rng.normal(0, 0.001, 600))
    df = pd.DataFrame({"open": close, "high": close + 0.002, "low": close - 0.002, "close": close, "tick_volume": 100.0},
                      index=pd.date_range("2024-01-01", periods=600, freq="4h"))
    monkeypatch.setattr(q, "_train_or_load", lambda *a, **k: (object(), 0.5, [0]))
    assert q._predict_regime_uncached("EURUSD", df, precomputed=False) == (0, 0.5)


def test_vwap_resets_each_day_and_weights_by_tick_volume():
    from api.routes.live_trading_routes import _vwap_series

    day = 86400
    candles = [
        {"time": day, "high": 10.0, "low": 10.0, "close": 10.0, "tick_volume": 1},
        {"time": day + 900, "high": 20.0, "low": 20.0, "close": 20.0, "tick_volume": 3},
        {"time": 2 * day, "high": 30.0, "low": 30.0, "close": 30.0, "tick_volume": 5},
    ]
    values, stds = _vwap_series(candles)
    assert values == [10.0, 17.5, 30.0]
    assert stds[0] == 0.0 and abs(stds[1] - 18.75 ** 0.5) < 1e-9 and stds[2] == 0.0


def test_volume_profile_finds_where_the_volume_traded():
    from api.routes.live_trading_routes import _volume_profile

    bar = lambda low, high, vol: {"low": low, "high": high, "tick_volume": vol}
    vp = _volume_profile([bar(100.0, 124.0, 24)] + [bar(110.0, 110.5, 100)] * 5)
    assert 110.0 <= vp["poc"] <= 111.0
    assert vp["val"] <= vp["poc"] <= vp["vah"]
    assert _volume_profile([]) == {"poc": None, "vah": None, "val": None}


def test_settings_routes_refuse_unknown_keys_and_keep_the_password_out():
    import asyncio
    import pytest
    from fastapi import HTTPException
    from api.routes import settings_routes as r

    with pytest.raises(HTTPException) as e:
        asyncio.run(r.save_settings_simple({"mt5_password": "x"}, None))
    assert e.value.status_code == 400

    saved = {}

    class Repo:
        def __init__(self, db):
            pass

        async def set_setting(self, key, value):
            saved[key] = value

    original = r.SettingsRepository
    r.SettingsRepository = Repo
    try:
        req = type("R", (), {"login": 1, "password": "secret", "server": "s"})()
        asyncio.run(r.set_mt5_credentials(req, object()))
        with pytest.raises(HTTPException) as e:
            asyncio.run(r.update_settings({"mt5_credentials": {"password": "x"}}, object()))
        assert e.value.status_code == 400
    finally:
        r.SettingsRepository = original
    assert saved == {"mt5_credentials": {"login": 1, "server": "s"}}


def test_bridge_keeps_its_own_password_when_already_connected():
    from pathlib import Path

    src = (Path(__file__).resolve().parents[2] / "mt5_bridge_service.py").read_text(encoding="utf-8")
    branch = src[src.index("if account_info and account_info.login == request.account"):src.index('"message": "Already connected"')]
    assert "= request.password" not in branch  # never verified on this path, it would replace the good one
    assert "time.time() >= _login_retry_at" in src



def test_swap_counts_nights_with_the_triple_day():
    from backtesting.engine import rollover_charges as nights

    assert nights("EURUSD", "2026-11-02 10:00", "2026-11-02 23:00") == 0   # same day
    assert nights("EURUSD", "2026-11-02 23:00", "2026-11-03 01:00") == 1   # Monday night
    assert nights("EURUSD", "2026-11-04 10:00", "2026-11-05 10:00") == 3   # Wednesday night, forex
    assert nights("US30.cash", "2026-11-04 10:00", "2026-11-05 10:00") == 1
    assert nights("US30.cash", "2026-11-06 10:00", "2026-11-09 10:00") == 3  # Friday night, indices
    assert nights("EURUSD", "2026-11-06 10:00", "2026-11-09 10:00") == 1   # weekend nights are free
    assert nights("EURUSD", "2026-11-02 10:00", "2026-11-09 10:00") == 7   # full week


def test_swap_amount_follows_side_lots_and_mode():
    from backtesting.engine import swap_amount

    night = ("2026-11-02 10:00", "2026-11-03 10:00")
    assert swap_amount("XAUUSD", "buy", 0.5, *night) == -32.5
    assert swap_amount("EURUSD", "SELL", 1.0, *night) == 0.52
    assert swap_amount("BTCUSD", "buy", 1.0, *night, price=72000.0) == -60.0
    assert swap_amount("NOT_LISTED", "buy", 1.0, *night) == 0.0


def test_swap_follows_the_price_and_the_rates_of_the_time():
    from backtesting.engine import SWAP_REF_PRICE, _policy_rate, swap_amount

    night = ("2026-11-03 12:00", "2026-11-04 12:00")  # a Tuesday night, rates as known when the table was read
    ref = SWAP_REF_PRICE["XAUUSD"]
    assert swap_amount("XAUUSD", "buy", 1.0, *night, price=ref) == -65.0
    assert swap_amount("XAUUSD", "buy", 1.0, *night, price=ref / 2) == -32.5
    assert swap_amount("XAUUSD", "buy", 1.0, *night) == -65.0  # no price: the table, as before
    assert _policy_rate("USD", "2021-06-15") == 0.00125 and _policy_rate("USD", "2026-11-04") == 0.03875
    assert _policy_rate("XAU", "2021-06-15") is None
    old = ("2021-06-15 12:00", "2021-06-16 12:00")  # the dollar at 0.125 % instead of 3.875 %
    carry = 1800.0 * 100 / 360 * (0.03875 - 0.00125)  # a lot of 100 oz at 1 800 $
    assert swap_amount("XAUUSD", "buy", 1.0, *old, price=1800.0) == pytest.approx(-65.0 * 1800 / ref + carry, abs=0.01)
    assert swap_amount("XAUUSD", "sell", 1.0, *old, price=1800.0) == pytest.approx(-30.0 * 1800 / ref - carry, abs=0.01)
    eur = swap_amount("EURUSD", "buy", 1.0, *old, price=1.2)
    assert eur == pytest.approx(-10.11 * 1.2 / SWAP_REF_PRICE["EURUSD"] + 1.2e5 / 360 * ((0.0 - 0.00125) - (0.025 - 0.03875)), abs=0.01)


def test_server_midnight_is_the_new_york_rollover_in_winter_and_summer():
    from datetime import datetime, timezone
    from backtesting.engine import server_time

    assert server_time(datetime(2026, 11, 5, 22, 0, tzinfo=timezone.utc)) == datetime(2026, 11, 6, 0, 0)
    assert server_time(datetime(2026, 7, 6, 21, 0, tzinfo=timezone.utc)) == datetime(2026, 7, 7, 0, 0)


def test_validation_and_backtest_book_the_swap():
    validator = StrategyValidator()
    position = {"symbol": "XAUUSD", "direction": "buy", "entry_price": 2000.0, "lots": 1.0, "pip": 0.1,
                "entry_time": pd.Timestamp("2024-01-08 10:00", tz="UTC")}
    flat, _ = validator._calc_pnl(position, 2000.0, 10.0)
    held, _ = validator._calc_pnl(position, 2000.0, 10.0, pd.Timestamp("2024-01-09 10:00", tz="UTC"))
    from backtesting.engine import swap_amount
    night = (position["entry_time"], pd.Timestamp("2024-01-09 10:00", tz="UTC"))
    assert flat == 0.0 and held == swap_amount("XAUUSD", "buy", 1.0, *night, 2000.0) < 0

    pos = long_position()
    pos["entry_time"] = pd.Timestamp("2024-01-08 10:00")
    with_swap, _ = engine()._close_position_realistic(dict(pos), 1.1100, pd.Timestamp("2024-01-09 10:00"), "tp", SWAP_CFG(True))
    without, _ = engine()._close_position_realistic(dict(pos), 1.1100, pd.Timestamp("2024-01-09 10:00"), "tp", SWAP_CFG(False))
    assert with_swap.swap == swap_amount("EURUSD", "buy", pos["lot_size"], pos["entry_time"], pd.Timestamp("2024-01-09 10:00"), pos["entry_price"]) < 0
    assert with_swap.pnl == pytest.approx(without.pnl + with_swap.swap)


def test_paper_close_charges_the_swap_to_balance_and_trade():
    from datetime import datetime, timedelta, timezone
    from paper_trading.paper_engine import _position_swap

    now = datetime(2026, 11, 3, 12, 0, tzinfo=timezone.utc)  # Tuesday
    pos = {"symbol": "EURUSD", "action": "BUY", "volume": 2.0, "entry_price": 1.1,
           "opened_at": (now - timedelta(days=1)).isoformat()}
    assert _position_swap(pos, now) == round(-10.11 * 1.1 / 1.09319 * 2, 2)  # today's rates, at its own price
    assert _position_swap({**pos, "opened_at": None}, now) == 0.0


# -- Forward test --------------------------------------------------------------

def _forward(trades, frozen=None, name="RSI"):
    from strategy_validation.forward_test import strategy_fingerprint, strategy_report

    frozen = {name: strategy_fingerprint(name)} if frozen is None else frozen
    return strategy_report(name, trades, 10_000.0, 28, 1.0, frozen)


def test_forward_waits_for_enough_trades_then_applies_the_rule():
    rng = np.random.default_rng(3)
    assert _forward([{"profit": 50.0}] * 5)["status"] == "waiting"
    assert _forward([{"profit": 50.0}] * 5)["sharpe"] is None

    edge = _forward([{"profit": float(p)} for p in rng.normal(60, 40, 300)])
    assert edge["status"] == "passed" and edge["trades"] == 300
    noise = _forward([{"profit": float(p)} for p in rng.normal(0, 40, 300)])
    assert noise["status"] == "not_proven"


def test_forward_marks_a_changed_strategy():
    assert _forward([{"profit": 50.0}] * 40, frozen={"RSI": "old hash"})["status"] == "modified"
    assert _forward([{"profit": 50.0}] * 40, frozen={})["status"] == "modified"


def test_every_strategy_is_frozen_on_its_current_code():
    from strategies.strategy_factory import StrategyFactory
    from strategy_validation.forward_test import load_manifest, strategy_fingerprint

    frozen = load_manifest()
    names = StrategyFactory.list_strategies()
    assert len(names) == 53 and all(frozen.get(n) == strategy_fingerprint(n) for n in names)   # 31 + 22 research rules


def test_forward_report_ignores_trades_opened_before_the_freeze():
    from datetime import datetime, timezone
    from strategy_validation.forward_test import FORWARD_START, forward_report

    class Cursor:
        def __init__(self, rows):
            self.rows = rows

        def sort(self, *a):
            return self

        async def to_list(self, _):
            return self.rows

    class Collection:
        def __init__(self, rows):
            self.rows = rows
            self.query = None

        def find(self, query, projection=None):
            self.query = query
            return Cursor(self.rows)

    db = {"paper_accounts": Collection([{"strategy": "RSI", "initial_balance": 10000.0}]),
          "paper_trades": Collection([{"strategy": "RSI", "symbol": "EURUSD", "profit": 10.0}]),
          "strategy_validations": Collection([]), "paper_signal_outcomes": Collection([]),
          "trade_excursions": Collection([{"source": "paper", "strategy": "RSI", "mae_r": -0.5, "mfe_r": 1.0, "r": 1.0},
                                          {"source": "live", "strategy": "JUAN", "mae_r": -1.0, "mfe_r": 1.2, "r": -1.0}])}
    report = run(forward_report(db, now=datetime(2026, 12, 1, tzinfo=timezone.utc)))
    assert db["paper_trades"].query == {"opened_at": {"$gte": FORWARD_START}}
    assert report["strategies"][0]["trades"] == 1 and report["started"] is True
    assert report["strategies"][0]["drift"] == {"trades": 0, "status": "no_backtest"} and report["signals"] == []
    assert report["strategies"][0]["excursions"]["mae"] == -0.5
    assert report["live_excursions"] == [{"strategy": "JUAN", "trades": 1, "missing": 0, "mae": -1.0, "mfe": 1.2,
                                          "winners_mae": None, "losers_past_1r": 100.0}]


def test_validation_never_reads_the_forward_period():
    seen = {}
    index = pd.date_range("2026-08-01", "2026-12-01", freq="15min", tz="UTC")
    df = pd.DataFrame({"open": 1.1, "high": 1.101, "low": 1.099, "close": 1.1, "volume": 1.0}, index=index)
    validator = StrategyValidator(data_loader=SimpleNamespace(load=lambda *a, **k: df))
    validator._load_runtime_context = lambda *a, **k: {}

    def simulate(**kw):
        seen["last"] = kw["df_m15"].index[-1]
        return []

    validator._simulate = simulate
    validator.validate("RSI", "EURUSD")
    from strategy_validation.forward_test import FORWARD_START
    assert seen["last"] < pd.Timestamp(FORWARD_START)


# -- Validation page -----------------------------------------------------------

def _validate_with_trades(trades, end="2024-08-01"):
    index = pd.date_range("2024-01-01", end, freq="15min", tz="UTC")
    price = 1.1 + 0.001 * np.sin(np.arange(len(index)) / 50)
    df = pd.DataFrame({"open": price, "high": price + 0.001, "low": price - 0.001, "close": price,
                       "volume": 100.0}, index=index)
    validator = StrategyValidator(data_loader=SimpleNamespace(load=lambda symbol, timeframe, **kw: df))
    validator._load_runtime_context = lambda *a, **kw: {}
    # The fields the controls read; stop on the entry: not replayed.
    full = [{"entry_time": t["exit_time"], "entry_price": 1.1, "direction": "buy", "stop_loss": 1.1, "take_profit": 1.2,
             "symbol": "EURUSD", "initial_stop": 1.1, "lot_size": 0.1, **t} for t in trades]
    validator._simulate = lambda **kw: list(full)
    return validator.validate("RSI", "EURUSD")


def test_validation_returns_monte_carlo_and_a_sampled_curve():
    rng = np.random.default_rng(1)
    pnls = rng.normal(5, 50, 1500)
    stamp = pd.Timestamp("2024-03-04", tz="UTC")
    trades = [{"pnl": float(p), "return_pct": float(p) / 100, "lot_size": 0.1, "exit_time": stamp} for p in pnls]
    first = _validate_with_trades(trades)
    second = _validate_with_trades(trades)

    mc = first["monte_carlo"]
    assert mc["n_trades"] == 1500 and mc == second["monte_carlo"]
    assert mc["max_drawdown_distribution"]["p5"] < 0
    assert mc["final_equity_distribution"]["p5"] < mc["final_equity_distribution"]["p95"]
    assert 0 <= mc["loss_probability"] <= 1 and "histogram_data" not in mc

    curve, step = first["equity_curve"], first["equity_curve_step"]
    assert len(curve) <= 500 and step == 4
    assert curve[-1] == pytest.approx(10000 + pnls[: (len(curve) - 1) * step].sum())


def test_validation_reports_no_sharpe_on_a_handful_of_trades():
    stamp = pd.Timestamp("2024-03-04", tz="UTC")
    result = _validate_with_trades([{"pnl": -10.0, "return_pct": -0.1, "lot_size": 0.1, "exit_time": stamp},
                                    {"pnl": -10.001, "return_pct": -0.10001, "lot_size": 0.1, "exit_time": stamp}])
    assert result["tests"]["in_sample_sharpe"] == 0.0
    assert result["walk_forward_windows"] > 0 and result["tests"]["walk_forward_sharpe"] == 0.0


def test_paper_total_pnl_is_what_left_the_balance():
    from paper_trading.paper_engine import PaperTradingEngine

    engine = PaperTradingEngine.__new__(PaperTradingEngine)
    trade = {"profit": -36.0, "closed_at": "2026-11-01T00:00:00+00:00"}  # old record: opening commission left out

    async def account(db, account_id):
        return {"account_id": account_id, "balance": 9960.0, "initial_balance": 10000.0}

    async def nothing(db, account_id, limit=None):
        return []

    async def history(db, account_id, limit=None):
        return [trade]

    engine.get_account, engine.get_open_positions, engine.get_trade_history = account, nothing, history
    db = {engine.COL_ACCOUNTS: SimpleNamespace(update_one=lambda *a, **kw: asyncio.sleep(0))}
    assert run(engine.get_account_stats(db, "A"))["total_pnl"] == -40.0


# -- Prompts, legacy scripts ---------------------------------------------------

def test_ai_prompt_uses_the_config_of_every_registered_strategy():
    from strategies.strategy_factory import StrategyFactory
    from strategies_prompt_config import STRATEGIES_CONFIG, STRATEGY_TIMEFRAMES

    names = StrategyFactory.list_strategies()
    assert "MovingAverage" in names and "VolumeProfile_FTMO" in names
    assert [n for n in names if n.upper() not in STRATEGIES_CONFIG] == []
    assert [n for n in names if n.upper() not in STRATEGY_TIMEFRAMES] == []


def test_ai_prompt_falls_back_to_the_second_key():
    from strategies_prompt_config import build_analysis_prompt

    prompt = build_analysis_prompt({"strategy": "RSI", "error_message": "broker said no", "regime": "TREND_X"})
    assert "broker said no" in prompt and "TREND_X" in prompt


def test_ai_prompt_reads_the_fields_of_a_closed_trade():
    from post_trade_notifier import build_analysis
    from strategies_prompt_config import build_analysis_prompt

    analysis = build_analysis({
        "ticket": 7, "symbol": "EURUSD", "action": "BUY", "strategy": "TRADING_SASHA", "volume": 0.05,
        "entry_price": 1.1, "exit_price": 1.12, "stop_loss": 1.09, "take_profit": 1.12, "profit": 40.0,
        "signal_metadata": {"session": "london", "h4_direction": "BULL", "htf_analysis": {"zone": "DISCOUNT"},
                            "g1_score": 8, "g2_score": 7, "g3_score": 6},
        "signal_reasons": ["bullish FVG"],
    })
    prompt = build_analysis_prompt(analysis)
    assert "NOT EXECUTED" not in prompt and "✅ EXECUTED" in prompt
    assert "Signal      : BUY" in prompt and "Lots        : 0.05" in prompt
    assert "Session     : london" in prompt and "Zone      : DISCOUNT" in prompt
    assert f"  {analysis['main_reason']}" in prompt
    assert "/30" in prompt and "?/30" not in prompt
    assert "NOT EXECUTED" in build_analysis_prompt({"strategy": "RSI", "ticket": 7, "signal_executed": False})


def test_optimizer_refuses_to_run_without_real_data(tmp_path, monkeypatch):
    import optimize_trading_sasha as opt

    monkeypatch.chdir(tmp_path)
    assert not hasattr(opt, "generate_synthetic_data")
    with pytest.raises(SystemExit, match="no real"):
        opt.optimize_symbol("EURUSD")


# -- Last closed candle --------------------------------------------------------

def _m5_bars(n, body=0.001):
    idx = pd.date_range("2025-03-03 08:00", periods=n, freq="5min", tz="UTC")
    closes = [1.1 + i * 0.0001 for i in range(n)]
    return pd.DataFrame({
        "open": [c - body for c in closes],
        "high": [c + body for c in closes],
        "low": [c - 2 * body for c in closes],
        "close": closes,
    }, index=idx)


def test_sasha_reads_the_last_closed_m5_candle():
    from strategies.implementations.trading_sasha_strategy import _gate3_m5_confirm

    df = _m5_bars(30)
    df.iloc[-1, df.columns.get_loc("open")] = df["close"].iloc[-1]  # doji on the last closed bar
    ok, reasons = _gate3_m5_confirm("BUY", df, df.index[-1], {})
    assert not ok and reasons == ["M5 doji candle - no momentum"]


def test_sasha_keeps_the_m5_candles_closed_inside_the_m15_bar():
    from strategies.implementations.trading_sasha_strategy import _gate3_m5_confirm

    df = _m5_bars(30)
    df.iloc[-1, df.columns.get_loc("open")] = df["close"].iloc[-1]  # doji on the last closed bar
    # current_time is the M15 open, as live passes it: the two M5 after it are closed.
    ok, reasons = _gate3_m5_confirm("BUY", df, df.index[-3], {})
    assert not ok and reasons == ["M5 doji candle - no momentum"]


def test_qnn_reads_the_last_closed_bar():
    from strategies.implementations.qnn_regime_strategy import _displacement_candle, _qwi_crossover

    df = _m5_bars(30)
    df["qnn_atr"] = 0.001
    df.iloc[-2, df.columns.get_loc("open")] = df["close"].iloc[-2]  # the bar before it has no body
    assert _displacement_candle(df, 1) is True
    df = _m5_bars(30)
    df["qnn_atr"] = 0.001
    df.iloc[-1, df.columns.get_loc("open")] = df["close"].iloc[-1]
    assert _displacement_candle(df, 1) is False

    cross = pd.DataFrame({"qnn_qwi": [0.0, 0.0, 1.0], "qnn_qwi_sig": [0.5, 0.5, 0.5]})
    assert _qwi_crossover(cross) == 1


# -- Paper trade profit, fallback pip value ------------------------------------

class _PaperColl:
    def __init__(self, docs=()):
        self.docs = [dict(d) for d in docs]

    async def find_one(self, query, *a, **k):
        return next((d for d in self.docs if all(d.get(x) == v for x, v in query.items())), None)

    async def insert_one(self, doc):
        self.docs.append(dict(doc))

    async def delete_one(self, query):
        self.docs = [d for d in self.docs if not all(d.get(x) == v for x, v in query.items())]

    async def update_one(self, query, update, **k):
        for d in self.docs:
            if all(d.get(x) == v for x, v in query.items()):
                d.update(update.get("$set", {}))

    def find(self, query, *a, **k):
        docs = [d for d in self.docs if all(d.get(x) == v for x, v in query.items())]

        class _Cursor:
            async def to_list(self, length=None):
                return docs

        return _Cursor()


def test_paper_trade_profit_matches_the_balance_change(monkeypatch):
    from paper_trading import paper_engine
    from paper_trading.paper_engine import PaperTradingEngine as Engine

    monkeypatch.setattr(paper_engine, "_ticket_initialized", True)
    eng = Engine()
    db = {
        eng.COL_ACCOUNTS: _PaperColl([{"account_id": "a", "balance": 10_000.0}]),
        eng.COL_POSITIONS: _PaperColl(),
        eng.COL_TRADES: _PaperColl(),
    }
    signal = {"symbol": "EURUSD", "action": "BUY", "entry_price": 1.1, "stop_loss": 1.09,
              "take_profit": 1.12, "volume": 1.0, "strategy": "T"}
    pos = run(eng.open_position(db, "a", signal))
    trade = run(eng.close_position(db, pos["ticket"], 1.101, "TP", account_id_hint="a"))
    balance = db[eng.COL_ACCOUNTS].docs[0]["balance"]
    assert trade["profit"] == pytest.approx(100.0 - 5.0)  # 10 pips on 1 lot, full round-trip commission
    assert balance - 10_000.0 == pytest.approx(trade["profit"])


def test_bitcoin_pays_its_commission_on_the_price_in_paper_and_backtests(monkeypatch):
    """Account deals, 2026-11-25: 0.0325 % of the price a side. Paper and the backtests charged $6 a lot."""
    from paper_trading import paper_engine
    from paper_trading.paper_engine import PaperTradingEngine as Engine
    from strategies.base_strategy import Signal, StrategySignal
    from strategy_validation import validator

    cfg = config(enable_spread=False, enable_slippage=False, enable_swap=False)
    position = long_position(symbol="BTCUSD", entry_price=60_000.0, stop_loss=59_000.0, take_profit=61_200.0)
    trade, _ = engine()._close_position_realistic(position, 61_200.0, pd.Timestamp("2024-01-09"), "take_profit", cfg)
    assert trade.commission_cost == pytest.approx(39.0)

    monkeypatch.setattr(paper_engine, "_ticket_initialized", True)
    eng = Engine()
    db = {
        eng.COL_ACCOUNTS: _PaperColl([{"account_id": "a", "balance": 10_000.0}]),
        eng.COL_POSITIONS: _PaperColl(),
        eng.COL_TRADES: _PaperColl(),
    }
    signal = {"symbol": "BTCUSD", "action": "BUY", "entry_price": 60_000.0, "stop_loss": 59_000.0,
              "take_profit": 61_200.0, "volume": 1.0, "strategy": "T"}
    pos = run(eng.open_position(db, "a", signal))
    closed = run(eng.close_position(db, pos["ticket"], 61_200.0, "TP", account_id_hint="a"))
    assert closed["commission"] == pytest.approx(19.50 + 19.89)  # half on the entry price, half on the exit price
    assert closed["profit"] == pytest.approx(1_200.0 - 39.39)

    asked = []
    monkeypatch.setattr(validator, "commission_per_lot", lambda s, price=0.0: asked.append((s, price)) or 40.0)
    idx = pd.date_range("2025-03-03", periods=validator.WARMUP_BARS + 6, freq="15min", tz="UTC")
    df = pd.DataFrame({"open": 60_000.0, "high": 60_001.0, "low": 59_999.0, "close": 60_000.0, "volume": 0.0}, index=idx)
    df.iloc[-2, df.columns.get_loc("low")] = 58_000.0

    class BuyOnce:
        symbol = "BTCUSD"
        done = False

        def analyze(self, df, **kwargs):
            if BuyOnce.done:
                return StrategySignal(signal=Signal.HOLD, confidence=0)
            BuyOnce.done = True
            return StrategySignal(signal=Signal.BUY, confidence=80, entry_price=60_000.0, stop_loss=59_000.0,
                                  take_profit=63_000.0)

    context = {"runtime_spec": {}, "timeframes": {}, "basket": {}, "smt": None}
    trades = validator.StrategyValidator()._simulate(strategy=BuyOnce(), df_m15=df, strategy_name="TEST",
                                                     runtime_context=context, symbol="BTCUSD")
    # the Ask: FTMO's BTC spread at that hour, about 10.7 $ since audit P6 (was a flat 1 $), and the slippage
    assert len(trades) == 1 and asked == [("BTCUSD", pytest.approx(60_000.0, abs=15.0))]


def test_usdchf_fallback_pip_value_is_not_undersized():
    from trading.risk_manager import FALLBACK_SYMBOL_SPECS

    tick_value, tick_size, _ = FALLBACK_SYMBOL_SPECS["USDCHF"]
    assert tick_value / tick_size == pytest.approx(121_800)


def test_validator_checks_stops_on_sunday_bars():
    from strategies.base_strategy import Signal, StrategySignal
    from strategy_validation.validator import StrategyValidator, WARMUP_BARS

    friday = pd.date_range(end="2025-03-07 20:00", periods=WARMUP_BARS + 3, freq="15min", tz="UTC")
    idx = friday.append(pd.date_range("2025-03-09 23:00", periods=2, freq="15min", tz="UTC"))
    n = len(idx)
    df = pd.DataFrame({"open": [1.1] * n, "high": [1.1002] * n, "low": [1.0998] * n, "close": [1.1] * n, "volume": [0.0] * n}, index=idx)
    df.iloc[-2, df.columns.get_loc("low")] = 1.05  # only the first Sunday bar reaches the stop

    class BuyOnce:
        symbol = "EURUSD"
        done = False

        def analyze(self, df, **kwargs):
            if BuyOnce.done:
                return StrategySignal(signal=Signal.HOLD, confidence=0)
            BuyOnce.done = True
            return StrategySignal(signal=Signal.BUY, confidence=80, entry_price=1.1, stop_loss=1.09, take_profit=1.2)

    context = {"runtime_spec": {}, "timeframes": {}, "basket": {}, "smt": None}
    trades = StrategyValidator()._simulate(strategy=BuyOnce(), df_m15=df, strategy_name="TEST", runtime_context=context, symbol="EURUSD")
    assert [t["exit_reason"] for t in trades] == ["stop_loss"]


def test_entries_follow_live_confidence_40_no_pause_after_a_trade_and_every_day():
    """Live refuses confidence under 40 (BaseStrategy.validate_signal), waits only 5 min per symbol and trades BTCUSD on
    Sunday: both simulators do the same since 2026-11-28 (they waited 4 h after each exit and skipped Sunday)."""
    from strategies.base_strategy import Signal, StrategySignal
    from strategy_validation.validator import StrategyValidator, WARMUP_BARS

    idx = pd.date_range(end="2025-03-09 12:00", periods=WARMUP_BARS + 12, freq="15min", tz="UTC")   # ends on a Sunday
    n = len(idx)
    df = pd.DataFrame({"open": [60_000.0] * n, "high": [60_010.0] * n, "low": [59_990.0] * n, "close": [60_000.0] * n,
                       "volume": [1.0] * n}, index=idx)
    stop_bar = n - 8
    df.iloc[stop_bar, df.columns.get_loc("low")] = 58_000.0   # the first trade is stopped here

    class Asks:
        symbol = "BTCUSD"

        def analyze(self, df, **kwargs):
            k = len(df) - 1
            if k == n - 10:
                return StrategySignal(signal=Signal.BUY, confidence=35, entry_price=60_000.0, stop_loss=59_000.0, take_profit=63_000.0)
            if k in (n - 9, stop_bar + 1):   # the second one comes the bar after the stop, a Sunday
                return StrategySignal(signal=Signal.BUY, confidence=80, entry_price=60_000.0, stop_loss=59_000.0, take_profit=63_000.0)
            return StrategySignal(signal=Signal.HOLD, confidence=0)

    assert idx[stop_bar + 1].weekday() == 6
    context = {"runtime_spec": {}, "timeframes": {}, "basket": {}, "smt": None}
    trades = StrategyValidator()._simulate(strategy=Asks(), df_m15=df, strategy_name="TEST", runtime_context=context, symbol="BTCUSD")
    assert [t["entry_time"] for t in trades] == [idx[n - 9], idx[stop_bar + 1]]   # not the 35, then right after the stop
    assert trades[0]["exit_reason"] == "stop_loss"
    import inspect
    import backtesting.engine as engine_module
    source = inspect.getsource(engine_module)
    assert "cooldown_bars" not in source and "weekday() == 6" not in source and ".confidence < 40" in source


def test_strategy_is_asked_in_a_position_too_as_live():
    """Live asks the strategy at every closed bar and refuses after: position open, the same side under 15 min after
    an order. So a daily cap counts the signals given in a position, and a stop hit inside a bar lets the strategy
    trade at its close. Both simulators skipped those bars until 2026-11-29: replayed against the paper forward test,
    the backtest took trades the paper's "daily cap reached" had blocked."""
    from strategies.base_strategy import Signal, StrategySignal
    from strategy_validation.validator import StrategyValidator

    idx = pd.date_range(end="2025-03-05 20:00", periods=90, freq="15min", tz="UTC")   # a Wednesday afternoon
    n = len(idx)
    df = pd.DataFrame({"open": 1.1, "high": 1.1005, "low": 1.0995, "close": 1.1, "volume": 1.0}, index=idx)
    for stop_bar in (n - 19, n - 6):
        df.iloc[stop_bar, df.columns.get_loc("low")] = 1.08
    buy = StrategySignal(signal=Signal.BUY, confidence=80, entry_price=1.1, stop_loss=1.09, take_profit=1.13)
    hold = StrategySignal(signal=Signal.HOLD, confidence=0)

    class Asks:
        symbol = "EURUSD"

        def __init__(self, bars, cap=99):
            self.bars, self.cap, self.given = bars, cap, 0

        def analyze(self, df, **kwargs):
            if len(df) - 1 in self.bars and self.given < self.cap:   # counts what it gives, as the module caps do
                self.given += 1
                return buy
            return hold

    capped = lambda: Asks(range(n - 12, n), cap=2)        # its second signal comes while the first trade is open
    at_the_stop = lambda: Asks({n - 12, n - 6})           # again at the close of the bar that stops the first
    twice = lambda: Asks({n - 20, n - 19, n - 18})        # stopped on its fill bar: the next bar is a duplicate
    context = {"runtime_spec": {}, "timeframes": {}, "basket": {}, "smt": None}
    expected = {capped: [n - 12], at_the_stop: [n - 12, n - 6], twice: [n - 20, n - 18]}
    for make, signal_bars in expected.items():
        trades = StrategyValidator()._simulate(strategy=make(), df_m15=df, strategy_name="TEST", runtime_context=context, symbol="EURUSD")
        assert [t["entry_time"] for t in trades] == [idx[k] for k in signal_bars]
        cfg = config(enable_spread=False, enable_slippage=False, enable_commission=False, enable_swap=False)
        found = run(engine()._simulate_trading(df.assign(time=df.index), {}, make(), {}, cfg, 15))
        assert [pd.Timestamp(t.entry_time) for t in found] == [idx[k + 1] for k in signal_bars]   # it stamps the fill bar


# ── The risk cap is a cap: second review, 2026-11-05 ──────────────────────────

def test_live_size_rounds_down(risk):
    # 510 pips = $5100 per lot, so 0.0196 lot: rounding to 0.02 risked 1.02 %
    assert run(risk(account=ACCOUNT).calculate_position_size("EURUSD", 0.0510)) == pytest.approx(0.01)


def test_approved_risk_scales_the_lot_and_its_cap(risk):
    # owner 2026-12-17: a pair approved at 0.5 % or 0.25 % is sized there; 100 pips = $1000 a lot plus the round-trip
    # commission on 10k: $100, $50, $25 of risk give 0.0995, 0.0497, 0.0249 lot, rounded down
    assert run(risk(account=ACCOUNT).calculate_position_size("EURUSD", 0.0100)) == pytest.approx(0.09)
    assert run(risk(account=ACCOUNT).calculate_position_size("EURUSD", 0.0100, risk_scale=0.5)) == pytest.approx(0.04)
    assert run(risk(account=ACCOUNT).calculate_position_size("EURUSD", 0.0100, risk_scale=0.25)) == pytest.approx(0.02)
    # 0.01 lot with a 510 pip stop risks 0.51 %: fine at 1 %, refused at 0.5 %
    assert run(risk(account=ACCOUNT).calculate_position_size("EURUSD", 0.0510, risk_scale=0.5)) == 0.0


def test_minimum_lot_just_above_the_cap_is_refused(risk):
    # 0.01 lot with a 1020 pip stop risks 1.02 %: the old 5 % tolerance let it through
    assert run(risk(account=ACCOUNT).calculate_position_size("EURUSD", 0.1020)) == 0.0


def test_minimum_lot_above_the_drawdown_cap_is_refused(risk):
    first = risk(account=ACCOUNT)
    run(first.check_drawdown_limits())  # initial balance: 10k
    down = SimpleNamespace(balance=9_000.0, equity=9_000.0, login=1)
    # 0.01 lot with a 600 pip stop risks $60 = 0.67 % of 9k, above the 0.5 % drawdown cap
    assert run(risk(account=down).calculate_position_size("EURUSD", 0.0600)) == 0.0


def _executor_distance(tick):
    """Stop distance handed to the sizing, and the orders sent, for a BUY 1.10 with SL 1.09."""
    seen, fake = [], FakeBridge()

    async def symbol_info_tick(symbol):
        return tick

    async def sizing(symbol, stop_loss_distance, df_h4=None, price=0.0, risk_scale=1.0):
        assert price == tick.ask  # Bitcoin's commission is a share of it
        assert risk_scale == 0.5  # the pair's approved risk reaches the sizing
        seen.append(stop_loss_distance)
        return 0.1

    fake.symbol_info_tick = symbol_info_tick
    signal = SimpleNamespace(signal="BUY", entry_price=1.10, stop_loss=1.09, take_profit=1.12, confidence=80)
    ex = TradeExecutor(executor(fake, dry_run=False), None, risk_manager=SimpleNamespace(calculate_position_size=sizing))
    return seen, fake.sent, run(ex.execute_signal("EURUSD", "T", signal, risk_scale=0.5))


def test_live_size_uses_the_market_when_it_is_further_from_the_stop():
    seen, sent, result = _executor_distance(SimpleNamespace(bid=1.1048, ask=1.105))
    assert seen == [pytest.approx(0.015)] and result["success"] is True and len(sent) == 1


def test_live_size_is_not_enlarged_when_the_market_is_closer_to_the_stop():
    seen, _, _ = _executor_distance(SimpleNamespace(bid=1.0948, ask=1.095))
    assert seen == [pytest.approx(0.01)]


@pytest.mark.parametrize("tick", [None, SimpleNamespace(bid=1.0848, ask=1.085)])
def test_live_order_refused_without_price_or_past_the_stop(tick):
    seen, sent, result = _executor_distance(tick)
    assert seen == [] and sent == [] and result["success"] is False


def test_paper_size_rounds_down():
    from paper_trading.paper_monitor import PaperPositionMonitor as M
    # 510 pips at $10: 0.0196 lot, rounded up to 0.02 it risked 1.02 %
    sig = SimpleNamespace(symbol="EURUSD", entry_price=1.10, stop_loss=1.049)
    me = SimpleNamespace()
    account = {"initial_balance": 10_000.0, "balance": 10_000.0, "risk_pct": 1.0}
    assert M._calc_volume(me, account, sig, None, current_symbol="EURUSD", actual_entry=1.10) == pytest.approx(0.01)


@pytest.mark.parametrize("symbol, when, closed", [
    ("EURUSD", "2026-11-06 21:59", False),  # Friday, winter: 16:59 New York
    ("EURUSD", "2026-11-06 22:00", True),
    ("EURUSD", "2026-08-07 20:59", False),  # Friday, summer: 16:59 New York
    ("EURUSD", "2026-08-07 21:00", True),
    ("XAUUSD", "2026-08-15 19:38", True),   # the Saturday the paper bought at a dead price
    ("EURUSD", "2026-11-08 21:59", True),   # Sunday, winter
    ("EURUSD", "2026-11-08 22:00", False),
    ("EURUSD", "2026-11-04 12:00", False),  # Wednesday
    ("BTCUSD", "2026-08-15 19:38", False),  # crypto trades through the weekend
])
def test_paper_knows_the_market_is_closed(symbol, when, closed):
    from paper_trading.paper_monitor import _market_closed
    assert _market_closed(symbol, pd.Timestamp(when, tz="UTC")) is closed


def test_paper_refuses_entries_while_the_market_is_closed():
    import inspect
    from paper_trading.paper_monitor import PaperPositionMonitor as M
    assert "_market_closed(symbol, now)" in inspect.getsource(M._check_signals)


# ── Paper routes and sentiment: second review, 2026-11-05 ─────────────────────

def test_diagnostic_route_does_not_disconnect_the_paper_monitor():
    from paper_trading.paper_monitor import PaperPositionMonitor
    m = PaperPositionMonitor()
    m.set_dependencies("db", "conn")
    m.set_dependencies(None, "conn2")  # what POST /paper/test-symbols does
    assert m._db == "db" and m._mt5_conn == "conn2"


def test_paper_risk_is_capped_whatever_the_account_says():
    from paper_trading.paper_monitor import PaperPositionMonitor as M
    sig = SimpleNamespace(symbol="EURUSD", entry_price=1.10, stop_loss=1.09)
    me = SimpleNamespace()
    account = {"initial_balance": 10_000.0, "balance": 10_000.0, "risk_pct": 5.0}
    assert M._calc_volume(me, account, sig, None, current_symbol="EURUSD", actual_entry=1.10) == pytest.approx(0.09)


class _RouteEngine:
    COL_ACCOUNTS, COL_TRADES = "accounts", "trades"

    def __init__(self, positions):
        self.positions = positions
        self.closed = []

    async def set_running(self, *a, **k):
        pass

    async def list_accounts(self, db):
        return [{"account_id": "A", "is_running": False}]

    async def get_all_open_positions(self, db):
        return self.positions

    async def get_open_positions(self, db, account_id):
        return self.positions

    async def close_position(self, *a, **k):
        self.closed.append(a)
        return {"ticket": 1}


class _RouteMonitor:
    def __init__(self, tick=None):
        self.stopped, self.tick = False, tick

    async def stop(self):
        self.stopped = True

    def set_dependencies(self, db, conn):
        pass

    async def get_tick(self, symbol):
        return self.tick


def _routes(monkeypatch, engine, monitor):
    from api.routes import paper_trading_routes as r
    monkeypatch.setattr(r, "_get_engine", lambda: engine)
    monkeypatch.setattr(r, "_get_monitor", lambda: monitor)
    return r


@pytest.mark.parametrize("positions, stopped", [([{"ticket": 1}], False), ([], True)])
def test_stopping_the_last_strategy_keeps_stops_checked(monkeypatch, positions, stopped):
    monitor = _RouteMonitor()
    r = _routes(monkeypatch, _RouteEngine(positions), monitor)
    run(r.stop_paper_strategy("X", r.StopStrategyRequest(account_id="A"), db=object()))
    assert monitor.stopped is stopped


def test_manual_close_without_a_price_keeps_the_position_open(monkeypatch):
    from fastapi import HTTPException
    engine = _RouteEngine([{"ticket": 1, "symbol": "EURUSD", "action": "BUY", "entry_price": 1.1}])
    r = _routes(monkeypatch, engine, _RouteMonitor(tick=None))
    with pytest.raises(HTTPException) as e:
        run(r.close_manual_paper_trade("A", 1, db=object(), mt5_conn=None))
    assert e.value.status_code == 503 and engine.closed == []


def test_equity_curve_keeps_trades_older_than_the_chart(monkeypatch):
    from datetime import datetime, timedelta, timezone

    day = lambda n: (datetime.now(timezone.utc) - timedelta(days=n)).isoformat()  # noqa: E731
    trades = [{"closed_at": day(60), "profit": -500.0}, {"closed_at": day(1), "profit": 100.0}]

    class Cursor:
        def sort(self, *a):
            return self

        async def to_list(self, length=None):
            return trades

    class Trades:
        def find(self, query, projection=None):
            return Cursor()

    class Accounts:
        async def find_one(self, query, projection=None):
            return {"account_id": "A", "initial_balance": 10_000.0}

    r = _routes(monkeypatch, _RouteEngine([]), _RouteMonitor())
    out = run(r.get_equity_curve("A", days=30, db={"accounts": Accounts(), "trades": Trades()}))
    assert out["current_equity"] == 9_600.0
    assert [p["equity"] for p in out["curve"]][0] == 9_600.0  # the 60-day-old trade is not drawn


def test_sentiment_opposite_directions_do_not_freeze_each_other():
    from sentiment_filter.filter import SentimentFilter

    class Provider:
        async def get_symbol_headlines(self, symbol):
            return ["a", "b", "c"]

    f = SentimentFilter(scorer=SimpleNamespace(score=lambda h: 0.6), provider=Provider())
    decisions = [run(f.evaluate("US100.cash", d, "T"))["decision"] for d in ("SELL", "BUY") * 6]
    assert decisions == ["BLOCK", "ALLOW"] * 6


# ── D1 engine: second review, 2026-11-05 ──────────────────────────────────────

D1_EURUSD = {"trade_tick_value": 1.0, "trade_tick_size": 0.00001, "volume_min": 0.01, "volume_step": 0.01}


def test_d1_lot_rounds_down_and_refuses_what_it_cannot_size():
    import d1_signal_engine as d1
    assert d1.calc_lot_size(1.10, 1.049, D1_EURUSD, 100.0) == pytest.approx(0.01)  # 0.0196 lot, not 0.02
    assert d1.calc_lot_size(1.10, 0.998, D1_EURUSD, 100.0) == 0.0  # minimum lot would risk 1.02 %
    assert d1.calc_lot_size(1.10, 1.10, D1_EURUSD, 100.0) == 0.0  # no stop distance
    assert d1.calc_lot_size(1.10, 1.09, {**D1_EURUSD, "trade_tick_value": 0}, 100.0) == 0.0  # no specs


def _d1_scan(monkeypatch, positions, quote):
    import numpy as np
    import d1_signal_engine as d1
    import sentiment_filter
    state, sent, sizes = d1.DailyState(), [], []
    sig = d1.Signal("EURUSD", "BUY", 1.10, 1.09, 1.12, 0.0, "T", "r")

    async def balance(session):
        return 10_000.0

    async def dd(session, state):
        return True

    async def open_pos(session):
        return positions

    async def rates(session, symbol, timeframe, count=250):
        fields = [("time", np.int64), ("open", float), ("high", float), ("low", float), ("close", float), ("volume", float)]
        return np.array([(1, 1.1, 1.1, 1.1, 1.1, 0.0)], dtype=fields)

    async def post(session, path, payload):
        return {"success": True, **D1_EURUSD, **quote}

    async def tg(session, text):
        pass

    async def execute(session, s, state, dry_run=False):
        sent.append(s)
        return True

    real_size = d1.calc_lot_size

    def size(entry, sl, info, risk):
        sizes.append(abs(entry - sl))
        return real_size(entry, sl, info, risk)

    class Filter:
        async def evaluate(self, **k):
            return {"decision": "ALLOW", "volume_multiplier": 1.0, "score": 0.0}

    for name, value in (("is_dangerous_session", lambda: False), ("fetch_account_balance", balance), ("check_ftmo_daily_dd", dd),
                        ("fetch_open_positions", open_pos), ("fetch_rates", rates), ("_post", post), ("telegram_send", tg),
                        ("execute_signal", execute), ("compute_signal", lambda *a: sig), ("calc_lot_size", size),
                        ("d1_risk_fraction", lambda b: 0.01)):
        monkeypatch.setattr(d1, name, value)
    monkeypatch.setattr(sentiment_filter, "get_sentiment_filter", lambda: Filter())
    run(d1.scan_once(object(), state, {"EURUSD": {"timeframe": "D1", "max_concurrent": 1}}))
    return sent, sizes


def test_d1_scan_stops_when_exposure_is_unknown(monkeypatch):
    sent, sizes = _d1_scan(monkeypatch, None, {"bid": 1.10, "ask": 1.10})
    assert sent == [] and sizes == []


def test_d1_sizes_on_the_market_when_it_is_further_from_the_stop(monkeypatch):
    sent, sizes = _d1_scan(monkeypatch, [], {"bid": 1.1048, "ask": 1.105})
    assert sizes == [pytest.approx(0.015)] and len(sent) == 1


@pytest.mark.parametrize("quote", [{"bid": 0, "ask": 0}, {"bid": 1.0848, "ask": 1.085}])
def test_d1_refuses_without_price_or_past_the_stop(monkeypatch, quote):
    sent, sizes = _d1_scan(monkeypatch, [], quote)
    assert sent == [] and sizes == []


# ── Paper sizing follows the live rules (owner's decision, 2026-11-05) ────────

@pytest.mark.parametrize("symbol, entry, stop, lots", [
    ("EURUSD", 1.10, 1.099, 0.64),       # 10 pips, sized on the 15 pip minimum: $100 / ($150 + $6) per lot
    ("EURUSD", 1.10, 1.08, 0.04),        # 200 pips, wider than the minimum: the real stop, $100 / $2006
    ("XAUUSD", 2700.0, 2698.0, 0.19),    # $2, sized on the $5 minimum: $100 / ($500 + $6) per lot
    ("US100.cash", 20000.0, 19990.0, 2.0),  # 10 points, sized on the 50 point minimum: $100 / $50, no commission
    ("EURUSD", 1.10, 0.80, 0.0),         # 3 000 pips: the minimum lot would risk 3 %, refused like live
])
def test_paper_tight_stop_is_sized_like_live(symbol, entry, stop, lots):
    from paper_trading.paper_monitor import PaperPositionMonitor as M
    sig = SimpleNamespace(symbol=symbol, entry_price=entry, stop_loss=stop)
    me = SimpleNamespace()
    account = {"initial_balance": 10_000.0, "balance": 10_000.0, "risk_pct": 1.0}
    assert M._calc_volume(me, account, sig, None, current_symbol=symbol, actual_entry=entry) == pytest.approx(lots)


@pytest.mark.parametrize("symbol, entry, distance, tick_value, tick_size", [
    ("EURUSD", 1.10, 0.0020, 1.0, 0.00001),
    ("XAUUSD", 4000.0, 12.0, 1.0, 0.01),
    ("BTCUSD", 63_700.0, 300.0, 0.01, 0.01),
    ("US100.cash", 25_000.0, 80.0, 0.01, 0.01),
])
def test_stop_plus_commission_stays_inside_the_risk_and_paper_equals_live(symbol, entry, distance, tick_value, tick_size):
    from paper_trading.paper_monitor import PaperPositionMonitor as M

    class Mt5Specs(FakeBridge):
        async def symbol_info(self, name):
            return SimpleNamespace(trade_tick_value=tick_value, trade_tick_size=tick_size, volume_min=0.01,
                                   volume_max=50.0, volume_step=0.01, point=tick_size, digits=5)

    live = run(rm.RiskManager(conn(Mt5Specs(account=ACCOUNT))).calculate_position_size(symbol, distance, price=entry))
    sig = SimpleNamespace(symbol=symbol, entry_price=entry, stop_loss=entry - distance)
    account = {"initial_balance": 10_000.0, "balance": 10_000.0, "risk_pct": 1.0}
    paper = M._calc_volume(SimpleNamespace(), account, sig, None, current_symbol=symbol, actual_entry=entry)
    assert paper == pytest.approx(live)
    per_lot = distance / tick_size * tick_value + commission_per_lot(symbol, entry)
    assert 100.0 - 0.01 * per_lot < live * per_lot <= 100.0 * (1 + 1e-6)  # the largest lot inside 1 %


@pytest.mark.parametrize("symbol, entry, distance, usd_per_price", [
    ("EURUSD", 1.10, 0.0004, 100_000.0),   # 4 pips, under the 15 pip floor: the backtests took 2 lots, live 0.64
    ("EURUSD", 1.10, 0.0100, 100_000.0),
    ("AUDUSD", 0.66, 0.0200, 100_000.0),
    ("XAUUSD", 4000.0, 2.0, 100.0),
    ("XAGUSD", 38.0, 0.8, 5000.0),
    ("BTCUSD", 63_700.0, 300.0, 1.0),
    ("US500.cash", 7000.0, 16.0, 1.0),     # 6.25 lots: the validator stopped at 2
    ("US100.cash", 25_000.0, 400.0, 1.0),
    ("EURUSD", 1.10, 0.3000, 100_000.0),   # 3 000 pips: 0.01 lot would risk 3 %, live refuses
])
def test_backtests_size_like_live(symbol, entry, distance, usd_per_price):
    """Owner, 2026-11-25: the validator and the BacktestEngine take the lot live takes."""
    from backtesting.sizing import live_lots

    tick = {100_000.0: 0.00001, 100.0: 0.01, 5000.0: 0.001, 1.0: 0.01}[usd_per_price]

    class Mt5Specs(FakeBridge):
        async def symbol_info(self, name):
            return SimpleNamespace(trade_tick_value=usd_per_price * tick, trade_tick_size=tick, volume_min=0.01,
                                   volume_max=50.0, volume_step=0.01, point=tick, digits=5)

    live = run(rm.RiskManager(conn(Mt5Specs(account=ACCOUNT))).calculate_position_size(symbol, distance, price=entry))
    assert live_lots(symbol, entry, entry - distance, 100.0, usd_per_price) == pytest.approx(live)


def test_backtest_size_halves_in_high_volatility_and_never_grows():
    from backtesting.sizing import live_lots

    def h4(last):
        rng = [0.010] * 140 + [last] * 20
        return pd.DataFrame({"open": [1.1] * 160, "close": [1.1] * 160,
                             "high": [1.1 + r / 2 for r in rng], "low": [1.1 - r / 2 for r in rng]})

    def lots(df):
        return live_lots("EURUSD", 1.10, 1.09, 100.0, 100_000.0, df)

    assert lots(None) == pytest.approx(0.09)
    assert lots(h4(0.040)) == pytest.approx(0.04)   # half of 0.0994, floored
    assert lots(h4(0.001)) == pytest.approx(0.09)   # the filter says 1.25: ignored, like live


def test_backtest_engine_opens_the_live_lot_and_refuses_what_live_refuses():
    from strategies.base_strategy import Signal

    cfg = config(enable_spread=False, enable_slippage=False, initial_capital=10_000.0)

    def opened(stop, capital=10_000.0, risk=1.0):
        signal = SimpleNamespace(signal=Signal.BUY, stop_loss=stop, take_profit=1.20)
        return engine()._open_position_realistic(signal, 1.10, pd.Timestamp("2024-01-08"), capital, risk, "EURUSD", cfg)

    assert opened(1.0996)["lot_size"] == pytest.approx(0.64)           # 4 pips, sized on the 15 pip floor
    assert opened(1.09, capital=9_000.0)["lot_size"] == pytest.approx(0.04)   # 0.5 % of 9 000 in drawdown
    assert opened(1.09, risk=5.0)["lot_size"] == pytest.approx(0.09)   # never above 1 %, whatever the form sent
    assert opened(0.80) is None


def test_validator_opens_the_live_lot():
    from strategies.base_strategy import Signal, StrategySignal
    from strategy_validation.validator import StrategyValidator, WARMUP_BARS

    idx = pd.date_range("2025-03-03", periods=WARMUP_BARS + 6, freq="15min", tz="UTC")
    df = pd.DataFrame({"open": 1.1, "high": 1.1002, "low": 1.0998, "close": 1.1, "volume": 0.0}, index=idx)
    df.iloc[-2, df.columns.get_loc("low")] = 1.05

    def lots(stop):
        class BuyOnce:
            symbol = "EURUSD"
            done = False

            def analyze(self, df, **kwargs):
                if BuyOnce.done:
                    return StrategySignal(signal=Signal.HOLD, confidence=0)
                BuyOnce.done = True
                return StrategySignal(signal=Signal.BUY, confidence=80, entry_price=1.1, stop_loss=stop, take_profit=1.2)

        context = {"runtime_spec": {}, "timeframes": {}, "basket": {}, "smt": None}
        trades = StrategyValidator()._simulate(strategy=BuyOnce(), df_m15=df, strategy_name="TEST",
                                               runtime_context=context, symbol="EURUSD")
        return [t["lot_size"] for t in trades]

    assert lots(1.0990) == [pytest.approx(0.64)]   # 10 pips, sized on the floor: it took 1.0 lot
    assert lots(0.80) == []                        # 0.01 lot would risk 3 %: refused, like live


def test_paper_refuses_a_minimum_lot_above_the_limit():
    assert _paper_volume(2_100.0) == pytest.approx(0.01)  # 0.5 % = $10.50, 0.01 lot risks $10
    assert _paper_volume(1_474.43) == 0.0  # 0.5 % = $7.37, 0.01 lot risks $10
    assert _paper_volume(0.0) == 0.0


def test_paper_does_not_open_a_refused_size():
    import inspect
    from paper_trading.paper_monitor import PaperPositionMonitor as M
    source = inspect.getsource(M._check_signals)
    assert source.index("if volume <= 0:") < source.index("volume * volume_multiplier")  # the multiplier floors at 0.01


def _h4_uptrend(rows):
    index = pd.date_range("2024-01-01", periods=rows, freq="4h", tz="UTC")
    close = np.linspace(1.0, 1.5, rows)
    return pd.DataFrame({"open": close, "high": close + 0.001, "low": close - 0.001, "close": close}, index=index)


def test_runtime_h4_bars_feed_the_ema200_filters():
    """With 200 H4 bars, live and paper could never trade EMA_PULLBACK, LIQUIDITY_SWEEP and KILLZONE_OB."""
    from strategies.strategy_factory import StrategyFactory
    from strategies.implementations import ema_pullback_strategy, killzone_ob_strategy, liquidity_sweep_strategy, silver_bullet_strategy

    closed = _h4_uptrend(StrategyFactory.get_runtime_bar_count("H4") - 1)  # the forming bar is dropped
    assert liquidity_sweep_strategy._h4_ema200_direction(closed)[0] == "BULL"
    assert ema_pullback_strategy._h4_ema_trend(closed)["trend"] == "BULL"
    assert killzone_ob_strategy._h4_ema200_bias(closed) == "BULL"
    assert silver_bullet_strategy._h4_bias(closed) == "BULL"


def test_live_reads_as_many_bars_as_paper():
    """Every timeframe at paper's count, the one missing_runtime_inputs expects (only H4 was shared before)."""
    from strategies.strategy_factory import StrategyFactory
    from trading.live_trading_engine import LiveTradingEngine

    asked = {}

    class Bridge:
        async def copy_rates_from_pos(self, symbol, timeframe, start, count):
            asked[timeframe] = count
            return None

    engine = LiveTradingEngine.__new__(LiveTradingEngine)
    engine.mt5_conn = SimpleNamespace(is_bridge_mode=True, mt5=Bridge())
    for name, const in StrategyFactory._MT5_TIMEFRAME_CONSTANTS.items():
        run(engine._get_market_data("EURUSD", const))
        assert asked[const] == StrategyFactory.get_runtime_bar_count(name), name


def test_live_prepares_bars_without_holding_the_event_loop():
    """Unused SMC lists, built row by row, took ~0.6 s a frame on the event loop: 2.6 s a symbol (2026-11-22)."""
    import time
    from trading.live_trading_engine import LiveTradingEngine

    rng = np.random.default_rng(1)
    close = 1.10 + np.cumsum(rng.normal(0, 0.001, 500))
    rates = [{"time": 1_700_000_000 + 14_400 * i, "open": c, "high": c + 0.002, "low": c - 0.002, "close": c,
              "tick_volume": 1} for i, c in enumerate(close)]

    class Bridge:
        async def copy_rates_from_pos(self, symbol, timeframe, start, count):
            return rates

    engine = LiveTradingEngine.__new__(LiveTradingEngine)
    engine.mt5_conn = SimpleNamespace(is_bridge_mode=True, mt5=Bridge())
    t = time.perf_counter()
    data = run(engine._get_market_data("EURUSD", 16388))
    assert time.perf_counter() - t < 0.3
    assert len(data["df"]) == 500 and data["indicators"]["atr"] > 0   # strategies read atr, the closed bar's
    assert data["indicators"]["atr"] == data["df"]["atr"].iloc[-2]


def test_gemini_report_cannot_break_telegram_html():
    import telegram_bot

    text = telegram_bot._gemini_to_telegram_html("**Verdict**: RR < 2 & stop > entry\n" + "x" * 5000)
    assert text.startswith("<b>Verdict</b>: RR &lt; 2 &amp; stop &gt; entry")
    assert len(text) <= 3100


def test_telegram_bot_survives_a_long_network_cut(monkeypatch):
    import telegram_bot

    polls = []

    async def fake_api_call(method, data=None, files=None):
        if method == "getMe":
            return {"ok": True, "result": {"username": "x"}}
        if method == "getUpdates":
            polls.append(1)
            if len(polls) > 15:
                raise asyncio.CancelledError
            return {"ok": False, "description": "no network"}
        return {"ok": True}

    async def no_wait(seconds):
        return None

    monkeypatch.setattr(telegram_bot, "api_call", fake_api_call)
    monkeypatch.setattr(telegram_bot, "API_BASE", "http://telegram.invalid")
    monkeypatch.setattr(telegram_bot.settings, "telegram_bot_token", "fake", raising=False)
    monkeypatch.setattr(type(telegram_bot.settings), "telegram_bot_enabled", True, raising=False)
    monkeypatch.setattr(telegram_bot.asyncio, "sleep", no_wait)
    asyncio.run(telegram_bot.run_telegram_bot())
    assert len(polls) == 16  # the old loop gave up after 10 errors


def test_test_trade_route_keeps_the_smallest_lot_and_refuses_odd_stops():
    from types import SimpleNamespace
    from fastapi import HTTPException
    from api.routes.live_trading_routes import execute_test_trade

    sent = {}

    async def execute_order(**kwargs):
        sent.update(kwargs)
        return {"success": True, "ticket": 1}

    tick = SimpleNamespace(ask=1.1, bid=1.0999)
    engine = SimpleNamespace(
        mt5_conn=SimpleNamespace(is_connected=True, is_bridge_mode=False, mt5=SimpleNamespace(symbol_info_tick=lambda s: tick)),
        order_executor=SimpleNamespace(execute_order=execute_order),
        is_running=False,
    )

    async def set_arming(armed):
        return True

    engine._set_order_arming = set_arming
    assert asyncio.run(execute_test_trade({"volume": 1.0}, engine))["success"] is True
    assert sent["volume"] == 0.01
    for bad in ({"sl_percent": 0}, {"sl_percent": 50}, {"tp_percent": -1}):
        with pytest.raises(HTTPException):
            asyncio.run(execute_test_trade(bad, engine))


@pytest.mark.parametrize("running", [False, True])
def test_test_trade_sends_one_order_on_demo_and_restores_the_arming(running):
    from api.routes.live_trading_routes import execute_test_trade

    engine, calls = live_engine({"success": True})
    engine._is_running = running

    async def tick(symbol):
        return SimpleNamespace(ask=1.1, bid=1.0999)

    engine.mt5_conn.mt5.symbol_info_tick = tick
    assert run(execute_test_trade({}, engine))["success"] is True
    assert len(engine.mt5_conn.mt5.sent) == 1
    assert calls == ([True] if running else [True, False])
    assert engine.order_executor.armed is running


def test_test_trade_sends_nothing_when_the_account_is_not_demo():
    from api.routes.live_trading_routes import execute_test_trade

    engine, _ = live_engine({"success": False, "error": "Not a demo account"})
    engine._is_running = False

    async def tick(symbol):
        return SimpleNamespace(ask=1.1, bid=1.0999)

    engine.mt5_conn.mt5.symbol_info_tick = tick
    result = run(execute_test_trade({}, engine))
    assert result["success"] is False and "Not a demo account" in result["error"]
    assert engine.mt5_conn.mt5.sent == []


def test_bridge_positions_get_honours_the_symbol():
    from mt5.bridge_client import MT5BridgeClient

    client = MT5BridgeClient.__new__(MT5BridgeClient)

    async def fake_post(endpoint, data):
        return {"success": True, "positions": [{"symbol": "EURUSD", "ticket": 1}, {"symbol": "XAUUSD", "ticket": 2}]}

    client._post = fake_post
    assert [p.ticket for p in run(client.positions_get("XAUUSD"))] == [2]
    assert len(run(client.positions_get())) == 2


def test_post_trade_message_cannot_break_telegram_html():
    from post_trade_notifier import build_analysis, build_telegram_message

    analysis = build_analysis({"symbol": "EURUSD", "action": "SELL", "profit": -5.0, "signal_reasons": ["wick 1.1 > 1.09, close 1.08 < 1.09"]})
    message = build_telegram_message(analysis)
    assert "close 1.08 &lt; 1.09" in message
    assert "<b>" in message


def test_replay_exits_at_stop_target_gap_and_last_usable_close():
    """Point 3 of the Discord list (2026-11-26): the replay behind random entries and the ±20 % exits."""
    from strategy_validation.validator import _replay

    o = np.array([100.0, 100.0, 100.0, 100.0, 100.0, 95.0, 100.0])
    h = np.array([100.5, 101.0, 102.5, 100.5, 100.5, 95.5, 100.5])
    l = np.array([99.5, 99.0, 99.5, 97.0, 99.5, 94.5, 99.5])
    c = np.array([100.0, 100.0, 100.0, 100.0, 100.0, 95.0, 100.0])
    unusable = np.zeros(7, bool)
    unusable[4] = True

    def r(fill, d, stop, target, cap=5, cost=0.0, bad=unusable):
        return _replay(o, h, l, c, bad, np.array([fill]), np.array([d]), np.array([stop]), np.array([target]), cap, cost)[0]

    assert r(1, 1, 0.02, 0.02) == pytest.approx(1.0)                 # target 102 reached on bar 2
    assert r(1, 1, 0.01, 0.02) == pytest.approx(-1.0)                # stop 99 touched first, on the fill bar
    assert r(2, 1, 0.02, 0.025) == pytest.approx(1.25)               # target 102.5 touched on the fill bar itself
    assert r(2, 1, 0.02, 0.03) == pytest.approx(-1.0)                # target 103 never: bar 3 falls through stop 98
    assert r(3, -1, 0.02, 0.02) == pytest.approx(1.0)                # short: target 98 on bar 3, stop 102 untouched
    assert r(2, -1, 0.02, 0.02) == pytest.approx(-1.0)               # short from bar 2: its high 102.5 stops it
    assert r(1, 1, 0.10, 0.10) == pytest.approx(0.0)                 # nothing hit: out at bar 3's close, before bar 4
    assert np.isnan(r(4, 1, 0.01, 0.01))                             # fill bar unusable
    gap = np.zeros(7, bool)
    assert r(4, 1, 0.02, 0.10, bad=gap) == pytest.approx(-2.5)        # opened at 100, stop 98, bar 5 opens at 95
    assert r(1, 1, 0.02, 0.015, cost=0.5) == pytest.approx((100.5 * 1.015 - 100.5 - 0.5) / (0.02 * 100.5))   # both sides


def _random_walk(days=120, seed=3):
    idx = pd.date_range("2024-01-01", periods=96 * days, freq="15min", tz="UTC")
    idx = idx[idx.day_of_week < 5]
    rng = np.random.default_rng(seed)
    close = 1.10 * np.exp(np.cumsum(rng.normal(0, 0.0008, len(idx))))
    open_ = np.r_[1.10, close[:-1]]
    spread = np.abs(rng.normal(0, 0.0004, len(idx)))
    return pd.DataFrame({"open": open_, "high": np.maximum(open_, close) + spread,
                         "low": np.minimum(open_, close) - spread, "close": close, "volume": 0.0}, index=idx)


def _trades_at(df, bars, direction):
    out = []
    for i in bars:
        entry = float(df["open"].iloc[i + 1])
        d = 1 if direction(i) == "buy" else -1
        out.append({"entry_time": df.index[i], "exit_time": df.index[i + 8], "entry_price": entry, "pnl": 1.0,
                    "return_pct": 0.01, "direction": direction(i), "stop_loss": entry - d * 0.002,
                    "take_profit": entry + d * 0.002, "symbol": "EURUSD", "initial_stop": entry - d * 0.002,
                    "lot_size": 0.1})
    return out


def test_random_entries_catch_foresight_and_pass_chance():
    df = _random_walk()
    future = df["close"].shift(-8).to_numpy() - df["open"].shift(-1).to_numpy()
    bars = list(range(100, len(df) - 20, 37))
    cheat = StrategyValidator._trade_controls(_trades_at(df, bars, lambda i: "buy" if future[i] > 0 else "sell"), df, "EURUSD")
    blind = StrategyValidator._trade_controls(_trades_at(df, bars, lambda i: "buy" if i % 2 else "sell"), df, "EURUSD")
    assert cheat["random_entries_p_value"] < 0.05 and cheat["random_draws"] >= 150
    assert blind["random_entries_p_value"] > 0.05
    assert cheat["exits_20pct_positive_share"] == 1.0
    assert len(cheat["exits_20pct_mean_r"]) == 4


def test_years_and_best_five_trades():
    def trade(year, ret):
        t = pd.Timestamp(f"{year}-03-01", tz="UTC")
        return {"entry_time": t, "exit_time": t, "return_pct": ret, "pnl": ret * 100, "entry_price": 1.1,
                "stop_loss": 1.1, "take_profit": 1.2, "direction": "buy", "symbol": "EURUSD", "initial_stop": 1.1,
                "lot_size": 0.1}

    trades = [trade(2022, 0.1)] * 12 + [trade(2023, -0.1)] * 12 + [trade(2024, 0.2)] * 12 + [trade(2025, 5.0)] * 3
    out = StrategyValidator._trade_controls(trades, _random_walk(days=10), "EURUSD")
    assert out["years_positive_share"] == pytest.approx(2 / 3, abs=1e-4)   # 2025 has under 10 trades: not counted
    assert out["without_best5_pnl"] == pytest.approx(12 * 10 - 12 * 10 + 12 * 20 - 2 * 20)
    assert out["random_entries_p_value"] == 1.0 and out["exits_20pct_positive_share"] == 0.0   # no stop: not replayed


def test_shuffled_prices_keep_each_clock_time_and_lose_the_order():
    from strategy_validation.data_loader import shuffled_bars

    df = _random_walk(days=30)
    df["close"] = df["close"] + np.linspace(0, 0.2, len(df))   # a trend for the shuffle to break
    df["open"] = np.r_[df["open"].iloc[0], df["close"].iloc[:-1]]
    df["high"] = np.maximum(df[["open", "close"]].max(axis=1), df["high"])
    df["low"] = np.minimum(df[["open", "close"]].min(axis=1), df["low"])
    out = shuffled_bars(df, seed=1)
    assert out.index.equals(df.index) and out["close"].iloc[-1] == pytest.approx(df["close"].iloc[-1])
    assert (out["high"] >= out[["open", "close"]].max(axis=1) - 1e-12).all()
    assert (out["low"] <= out[["open", "close"]].min(axis=1) + 1e-12).all()

    def moves(x):
        prev = np.r_[x["open"].iloc[0], x["close"].iloc[:-1]]
        return pd.Series(np.log(x["close"].to_numpy() / prev), index=x.index)

    m_in, m_out = moves(df), moves(out)
    for slot in ("10:15", "16:30"):   # the same moves at each clock time, in another order
        a, b = m_in.between_time(slot, slot), m_out.between_time(slot, slot)
        assert np.allclose(np.sort(a), np.sort(b)) and not np.allclose(a, b)
    assert abs(np.corrcoef(m_out.iloc[:-1], m_out.iloc[1:])[0, 1]) < 0.05


def test_shuffled_loader_shuffles_one_symbol_and_builds_every_timeframe_from_it():
    from strategy_validation.data_loader import CSVDataLoader, ShuffledLoader

    m1 = _random_walk(days=20)
    m1 = m1.reindex(pd.date_range(m1.index[0], m1.index[-1], freq="1min", tz="UTC")).ffill()   # fake M1
    other = _random_walk(days=20, seed=9)

    class Base(CSVDataLoader):
        _cache, _m1_arrays = {}, {}

        def _load_m1(self, symbol):
            return m1.copy() if symbol == "EURUSD" else None

        def load(self, symbol, timeframe="M15"):
            return other if symbol == "GBPUSD" else super().load(symbol, timeframe)

    base = Base()
    shuffled = ShuffledLoader(base, "EURUSD", m1.index[0] + pd.Timedelta(days=5), seed=2)
    m15, h4 = shuffled.load("EURUSD", "M15"), shuffled.load("EURUSD", "H4")
    assert m15.index[0] >= m1.index[0] + pd.Timedelta(days=5) and "atr" in m15.columns
    assert not np.allclose(m15["close"].to_numpy(), base.load("EURUSD", "M15")["close"].loc[m15.index].to_numpy())
    assert h4["high"].iloc[0] == pytest.approx(m15["high"].iloc[:16].max())   # built from the shuffled bars
    lo, hi = shuffled.m1_extremes("EURUSD", m15.index[0], m15.index[1])[1].min(), None
    assert lo == pytest.approx(m15["low"].iloc[0])
    assert shuffled.load("GBPUSD", "M15") is other                       # the other symbols stay real
    assert "EURUSD_M15" not in CSVDataLoader._cache or CSVDataLoader._cache["EURUSD_M15"] is not m15


def test_approval_needs_every_control_and_shuffles_prices_only_for_a_pair_nothing_else_rejects():
    rng = np.random.default_rng(4)
    stamp = pd.Timestamp("2024-03-04", tz="UTC")
    strong = [{"pnl": float(p), "return_pct": float(p) / 100, "lot_size": 0.1, "exit_time": stamp}
              for p in rng.normal(60, 20, 400)]
    calls = []
    passing = {"years_positive_share": 1.0, "without_best5_pnl": 1.0, "random_entries_p_value": 0.01,
               "exits_20pct_positive_share": 1.0}
    safe = {"p_breach": 0.01, "loss_from_start_pct": {"p99": 5.0}, "max_dd_pct": {"p99": 9.0}}   # from the peak: shown only

    def run_with(controls, shuffled, ftmo=safe):
        with pytest.MonkeyPatch.context() as mp:
            if controls is not None:
                mp.setattr(StrategyValidator, "_trade_controls", staticmethod(lambda *a: dict(controls)))
            mp.setattr(StrategyValidator, "_shuffled_prices", lambda self, *a: calls.append(a) or shuffled)
            mp.setattr(StrategyValidator, "_ftmo_paths", staticmethod(lambda *a: dict(ftmo)))
            return _validate_with_trades(strong, end="2025-06-01")["tests"]   # 14 walk-forward months

    alone = run_with(None, 0.5)   # stops on the entry: no replay, so random entries cannot pass
    assert alone["deflated_sharpe"] >= 0.95 and alone["random_entries_p_value"] == 1.0
    assert not alone["approved"] and calls == []
    assert not run_with({**passing, "without_best5_pnl": -1.0}, 0.5)["approved"] and calls == []
    assert run_with(passing, 0.5)["approved"] and len(calls) == 1
    # the FTMO Monte Carlo: breaks the account too often, too deep a drawdown, or not computed
    assert not run_with(passing, 0.5, {**safe, "p_breach": 0.05})["approved"]
    assert not run_with(passing, 0.5, {**safe, "loss_from_start_pct": {"p99": 8.0}})["approved"]
    assert not run_with(passing, 0.5, {"paths": 0, "days": 12})["approved"]
    assert len(calls) == 1                                  # refused before the shuffled prices
    assert not run_with(passing, 0.01)["approved"]          # gains on shuffled prices: something looks ahead
    assert run_with(passing, None)["shuffled_prices_p_value"] is None
    assert not run_with(passing, None)["approved"]          # not run: not approved


def test_ftmo_criteria_try_lower_risks_and_keep_the_first_that_passes():
    # owner 2026-12-17 (A): 1 %, then 0.5 %, then 0.25 % a trade; live trades the pair at the risk kept
    rng = np.random.default_rng(4)
    stamp = pd.Timestamp("2024-03-04", tz="UTC")
    strong = [{"pnl": float(p), "return_pct": float(p) / 100, "lot_size": 0.1, "exit_time": stamp}
              for p in rng.normal(60, 20, 400)]
    passing = {"years_positive_share": 1.0, "without_best5_pnl": 1.0, "random_entries_p_value": 0.01,
               "exits_20pct_positive_share": 1.0}

    def run_with(passes_at):
        tried = []

        def paths(trades, symbol, risk_pct=1.0):
            tried.append(risk_pct)
            ok = risk_pct <= passes_at
            return {"p_breach": 0.01 if ok else 0.2, "loss_from_start_pct": {"p99": 5.0 if ok else 12.0}}

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(StrategyValidator, "_trade_controls", staticmethod(lambda *a: dict(passing)))
            mp.setattr(StrategyValidator, "_shuffled_prices", lambda self, *a: 0.5)
            mp.setattr(StrategyValidator, "_ftmo_paths", staticmethod(paths))
            res = _validate_with_trades(strong, end="2025-06-01")
        return res["tests"]["approved"], res["ftmo_risk_pct"], res["ftmo_risk_paths"]["loss_from_start_pct"]["p99"], tried

    assert run_with(1.0) == (True, 1.0, 5.0, [1.0])
    assert run_with(0.25) == (True, 0.25, 5.0, [1.0, 0.5, 0.25])
    assert run_with(0.1) == (False, None, 12.0, [1.0, 0.5, 0.25])   # shown at the last risk tried


def test_walk_forward_counts_only_the_months_with_two_trades_and_needs_twelve():
    index = pd.date_range("2023-01-01", "2025-01-01", freq="15min", tz="UTC")   # 21 months tested: Apr 2023 - Dec 2024
    df = pd.DataFrame({"open": 1.1, "high": 1.101, "low": 1.099, "close": 1.1, "volume": 100.0}, index=index)
    validator = StrategyValidator(data_loader=SimpleNamespace(load=lambda *a, **kw: df))
    month = lambda trade_returns: [{"pnl": r * 100, "return_pct": r} for r in trade_returns]
    # 10 months with one winning trade (left out), 4 losing months, 7 winning ones (Sharpe 0: identical trades)
    plan = [month([1.0])] * 10 + [month([-1.0, 0.5])] * 4 + [month([1.0, 1.0])] * 7
    validator._simulate = lambda **kw: plan.pop(0) if plan else []
    wf = validator._walk_forward("RSI", df, {}, "EURUSD")
    assert wf["n_windows"] == 21 and wf["windows_traded"] == 11 and wf["pass_rate"] == 0.6364
    assert sorted(set(wf["window_sharpes"][14:])) == [0.0]   # what counted every one of them as a losing month


def test_validation_keeps_the_return_a_trade_for_the_drift_check():
    t = pd.Timestamp("2024-03-01", tz="UTC")
    trades = [{"entry_time": t, "exit_time": t, "return_pct": r, "pnl": r * 100, "entry_price": 1.1,
               "stop_loss": 1.1, "take_profit": 1.2, "direction": "buy", "symbol": "EURUSD", "initial_stop": 1.1,
               "lot_size": 0.1} for r in (1.0, -1.0, 2.0)]
    n, mean, sd = StrategyValidator._trade_controls(trades, _random_walk(days=10), "EURUSD")["return_per_trade"]
    assert (n, mean, sd) == (3, pytest.approx(2 / 3, abs=1e-4), pytest.approx(np.std([1, -1, 2], ddof=1), abs=1e-4))


def test_drift_holds_each_trade_against_its_own_pairs_backtest():
    from strategy_validation.forward_test import drift

    ref = {"EURUSD": (0.1, 1.0), "GBPUSD": (-0.2, 1.0)}
    trades = lambda sym, ret, n: [{"symbol": sym, "profit": ret * 100.0}] * n   # % of a 10 000 $ account
    assert drift(trades("EURUSD", 0.1, 10), 10_000.0, ref)["status"] == "waiting"
    assert drift(trades("EURUSD", 0.1, 30), 10_000.0, ref)["status"] == "in_line"
    worse = drift(trades("EURUSD", -0.5, 30), 10_000.0, ref)
    assert worse["status"] == "worse" and worse["z"] == pytest.approx((-15 - 3) / np.sqrt(30), abs=0.01)
    assert drift(trades("EURUSD", 0.5, 30), 10_000.0, ref)["status"] == "better"
    mixed = drift(trades("EURUSD", 0.1, 15) + trades("GBPUSD", -0.2, 15) + trades("USDJPY", 9.0, 50), 10_000.0, ref)
    assert (mixed["trades"], mixed["status"], mixed["z"]) == (30, "in_line", 0.0)   # USDJPY: no backtest, left out
    assert mixed["expected"] == pytest.approx(-0.05)
    assert drift(trades("USDJPY", 1.0, 40), 10_000.0, ref) == {"trades": 0, "status": "no_backtest"}


def test_backtest_references_take_the_latest_usable_validation_under_the_registered_name():
    from strategy_validation.forward_test import backtest_references

    v = lambda name, sym, at, rpt: {"strategy_name": name, "symbol": sym, "validated_at": at,
                                    "controls": {"return_per_trade": rpt}}
    refs = backtest_references([
        v("RSI_STRATEGY", "EURUSD", "2026-11-28", [200, 0.05, 1.1]),
        v("RSI_STRATEGY", "EURUSD", "2026-11-27", [200, -0.3, 1.0]),
        v("RSI_STRATEGY", "GBPUSD", "2026-11-27", [5, 0.2, 1.0]),      # too few trades
        v("TJR_STRATEGY", "EURUSD", "2026-11-27", [100, 0.1, None]),   # no spread
    ])
    assert refs == {"RSI": {"EURUSD": (0.05, 1.1)}}


def test_signal_outcomes_put_taken_first_and_refused_groups_after():
    from strategy_validation.forward_test import signal_outcomes

    docs = ([{"gate": "position_rule", "closed_at": "x", "r": r} for r in (2.0, -1.0, -1.0)]
            + [{"gate": "taken", "closed_at": "x", "r": -1.0}, {"gate": "taken", "closed_at": None}]
            + [{"gate": "sentiment", "closed_at": None}])
    rows = signal_outcomes(docs)
    assert [r["gate"] for r in rows] == ["taken", "position_rule", "sentiment"]
    assert rows[0] == {"gate": "taken", "signals": 2, "open": 1, "closed": 1, "mean_r": -1.0, "win_rate": 0.0,
                       "total_r": -1.0}
    assert rows[1]["mean_r"] == 0.0 and rows[1]["win_rate"] == pytest.approx(33.3) and rows[1]["total_r"] == 0.0
    assert rows[2]["closed"] == 0 and rows[2]["mean_r"] is None


def test_followed_signals_exit_like_the_gap_replay():
    from paper_trading.paper_monitor import PaperPositionMonitor as M, from_server_time

    def m1(rows, start="2026-11-27 10:00"):
        idx = pd.date_range(start, periods=len(rows), freq="1min", tz="UTC")   # bridge bars: server clock labelled UTC
        return pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=idx)

    buy = {"_id": 1, "action": "BUY", "entry_price": 1.1000, "stop_loss": 1.0990, "initial_stop": 1.0990,
           "take_profit": 1.1020, "spread": 0.0001, "next_bar": "2026-11-27T10:01:00"}
    sell = {"_id": 2, "action": "SELL", "entry_price": 1.1000, "stop_loss": 1.1030, "initial_stop": 1.1030,
            "take_profit": 1.0980, "spread": 0.0002, "next_bar": "2026-11-27T10:01:00"}
    bars = m1([(1.1, 1.1, 1.0980, 1.1),            # 10:00, before the signal: its low is not a stop
               (1.1, 1.1005, 1.0995, 1.1), (1.1, 1.1021, 1.1000, 1.1)])
    out = dict(M._followed_updates([buy, sell], bars))
    assert out[1]["exit_reason"] == "TP" and out[1]["r"] == pytest.approx(2.0)
    assert out[1]["closed_at"] == from_server_time(pd.Timestamp("2026-11-27 10:02")).isoformat()
    assert out[2] == {"next_bar": "2026-11-27T10:03:00"}   # nothing hit: next pass from the next minute
    # 10:02 still forming: not read, the next pass reads it whole (the buy's target is reached in it)
    forming = dict(M._followed_updates([buy, sell], bars, before=pd.Timestamp("2026-11-27 10:02")))
    assert forming == {1: {"next_bar": "2026-11-27T10:02:00"}, 2: {"next_bar": "2026-11-27T10:02:00"}}

    sell_hit = m1([(1.0990, 1.0995, 1.0975, 1.0980)], "2026-11-27 10:03")
    assert dict(M._followed_updates([{**sell, "next_bar": "2026-11-27T10:03:00"}], sell_hit))[2]["r"] == pytest.approx(2 / 3, abs=1e-4)

    be = {**buy, "_id": 3, "take_profit": 1.1050, "signal_metadata": {"breakeven_r": 1.0}}
    first = dict(M._followed_updates([be], m1([(1.1, 1.1012, 1.1001, 1.1010)], "2026-11-27 10:01")))
    assert first[3] == {"next_bar": "2026-11-27T10:02:00", "stop_loss": 1.1000}
    second = dict(M._followed_updates([{**be, **first[3]}], m1([(1.1005, 1.1006, 1.0999, 1.1)], "2026-11-27 10:02")))
    assert second[3]["exit_reason"] == "SL" and second[3]["r"] == pytest.approx(0.0)   # out at the entry, R on the first stop


def test_follow_signal_records_a_trade_once_per_window_and_not_past_its_levels():
    from paper_trading.paper_monitor import PaperPositionMonitor

    stored = []

    class Coll:
        async def insert_one(self, doc):
            stored.append(doc)

    db = {"paper_signal_outcomes": Coll()}
    monitor = PaperPositionMonitor()
    tick = {"bid": 1.1000, "ask": 1.1002}
    sig = lambda side, sl, tp: SimpleNamespace(signal=SimpleNamespace(value=side), stop_loss=sl, take_profit=tp,
                                               metadata={"breakeven_r": 1.0, "other": [1]})
    asyncio.run(monitor._follow_signal(db, "A", "RSI", "EURUSD", sig("BUY", 1.0990, 1.1020), "position_rule", tick))
    asyncio.run(monitor._follow_signal(db, "A", "RSI", "EURUSD", sig("BUY", 1.0990, 1.1020), "position_rule", tick))
    asyncio.run(monitor._follow_signal(db, "A", "RSI", "EURUSD", sig("SELL", 1.0990, 1.0980), "sentiment", tick))  # stop below a sell
    assert len(stored) == 1
    doc = stored[0]
    assert (doc["entry_price"], doc["spread"], doc["gate"], doc["closed_at"]) == (1.1002, pytest.approx(0.0002), "position_rule", None)
    assert doc["signal_metadata"] == {"breakeven_r": 1.0} and doc["initial_stop"] == 1.0990


def _excursion_bars():
    # server clock labelled UTC; a trade opened 08:00:30 UTC on 2026-11-20 is in the 10:00 bar (New York + 7 h)
    idx = pd.date_range("2026-11-20 10:00", periods=5, freq="1min", tz="UTC")
    rows = [(1.1, 1.1000, 1.0980, 1.1),    # 10:00, the entry minute: holds prices from before the trade
            (1.1, 1.1005, 1.0994, 1.1), (1.1, 1.1012, 1.0997, 1.1), (1.1, 1.1015, 1.1001, 1.1),
            (1.1, 1.1030, 1.1000, 1.1)]    # 10:04, the exit minute: prices from after it
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=idx)


def _excursion_trade(**kw):
    return {"source": "paper", "account_id": "A", "ticket": 1, "strategy": "RSI", "symbol": "EURUSD",
            "action": "BUY", "entry": 1.1000, "stop": 1.0990, "exit": 1.1020,
            "opened_at": "2026-11-20T08:00:30+00:00", "closed_at": "2026-11-20T08:04:10+00:00", **kw}


def test_excursions_read_the_minutes_inside_the_trade_and_its_exit():
    from paper_trading.paper_monitor import PaperPositionMonitor as M

    rows = M._excursion_rows([
        _excursion_trade(),                                                          # buy, out at its target
        _excursion_trade(ticket=2, action="SELL", stop=1.1020, exit=1.1020),         # sell, out at its stop
        _excursion_trade(ticket=3, stop=1.1000),                                     # stop moved to the entry
        _excursion_trade(ticket=4, opened_at="2026-11-20T07:50:00+00:00"),           # before the first bar
    ], _excursion_bars())
    by = {r["ticket"]: r for r in rows}
    assert (by[1]["mae_r"], by[1]["mfe_r"], by[1]["r"]) == (-0.6, 2.0, 2.0)   # not the 10:00 low nor the 10:04 high
    assert (by[2]["mae_r"], by[2]["mfe_r"], by[2]["r"]) == (-1.0, 0.3, -1.0)
    assert by[3]["missing"] == "first_stop" and by[3]["mae_r"] is None
    assert by[4]["missing"] == "m1_bars"
    assert by[1]["strategy"] == "RSI" and by[1]["source"] == "paper"


def test_excursion_summary_reads_winners_heat_and_losers_that_were_in_profit():
    from strategy_validation.forward_test import excursion_summary

    docs = [{"mae_r": -0.2, "mfe_r": 2.0, "r": 2.0}, {"mae_r": -0.6, "mfe_r": 1.5, "r": 1.5},
            {"mae_r": -1.0, "mfe_r": 1.2, "r": -1.0}, {"mae_r": -1.0, "mfe_r": 0.1, "r": -1.0},
            {"mae_r": None, "mfe_r": None, "r": None}]
    assert excursion_summary(docs) == {"trades": 4, "missing": 1, "mae": -0.7, "mfe": 1.2, "winners_mae": -0.4,
                                       "losers_past_1r": 50.0}
    assert excursion_summary([])["trades"] == 0 and excursion_summary([])["losers_past_1r"] is None


def test_record_excursions_measures_each_new_paper_and_live_trade_once():
    from paper_trading.paper_monitor import PaperPositionMonitor

    inserted, fetched = [], []

    class Cursor:
        def __init__(self, rows):
            self.rows = rows

        async def to_list(self, _):
            return self.rows

    class Coll:
        def __init__(self, rows):
            self.rows = rows

        def find(self, *a, **k):
            return Cursor(self.rows)

        async def insert_many(self, rows, ordered=True):
            inserted.extend(rows)

    paper = {"account_id": "A", "ticket": 1, "strategy": "RSI", "symbol": "EURUSD", "action": "BUY",
             "entry_price": 1.1000, "stop_loss": 1.1000, "initial_stop": 1.0990, "exit_price": 1.1020,
             "opened_at": "2026-11-20T08:00:30+00:00", "closed_at": "2026-11-20T08:04:10+00:00"}
    db = {"trade_excursions": Coll([{"source": "paper", "account_id": "A", "ticket": 2}]),
          "paper_trades": Coll([paper, {**paper, "ticket": 2}])}
    monitor = PaperPositionMonitor()

    async def live(db_, done):
        return [_excursion_trade(source="live", account_id="", ticket=9, symbol="GBPUSD", strategy="JUAN")]

    async def candles(symbol, timeframe, count):
        fetched.append((symbol, timeframe))
        return _excursion_bars()

    monitor._live_closed, monitor._get_candles_long = live, candles
    run(monitor._record_excursions(db))
    assert sorted(fetched) == [("EURUSD", 1), ("GBPUSD", 1)]
    rows = {(r["source"], r["ticket"]): r for r in inserted}
    assert set(rows) == {("paper", 1), ("live", 9)}   # ticket 2 was already measured
    assert (rows[("paper", 1)]["mae_r"], rows[("paper", 1)]["mfe_r"]) == (-0.6, 2.0)   # first stop, not the moved one
    run(monitor._record_excursions(db))   # the next pass waits FOLLOW_EVERY
    assert len(inserted) == 2


# -- Optimiser in the nightly validation (research/optimizer/PLAN.md) ---------------------------------------------------

def test_validation_carries_the_optimiser_verdict_and_never_loses_its_result_to_it():
    from strategy_validation import validator as validator_module

    stamp = pd.Timestamp("2024-03-04", tz="UTC")
    trades = [{"pnl": 1.0, "return_pct": 0.01, "lot_size": 0.1, "exit_time": stamp} for _ in range(20)]
    assert _validate_with_trades(trades)["optimizer"]["verdict"] == "no_trades"   # stops on the entry: nothing to replay
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(StrategyValidator, "_optimise", staticmethod(lambda *a: 1 / 0))
        failed = _validate_with_trades(trades)
    assert failed["error"] is None and failed["optimizer"]["verdict"] == "error" and "tests" in failed
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(validator_module, "OPTIMISER_RESERVE", 10 ** 6)   # no time left before the test's limit
        assert _validate_with_trades(trades)["optimizer"]["verdict"] == "not_run"


def test_validation_optimiser_replays_with_the_validator_costs():
    import json
    from strategy_validation import optimizer

    df = _random_walk(days=60)
    trades = _trades_at(df, range(50, len(df) - 20, 40), lambda i: "buy" if i % 80 else "sell")
    out = StrategyValidator._optimise(trades, df, "EURUSD")
    assert out["verdict"] == "keep" and out["signals"] == len(trades)   # two months: too short to choose anything
    json.dumps(out, allow_nan=False)   # served as is by the API, whose JSON refuses NaN
    captured = {}
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(optimizer, "optimise", lambda m, s: captured.update(m=m, s=s) or {})
        StrategyValidator._optimise(trades, df, "EURUSD")
    charged, _ = optimizer.replay(optimizer.OWN, captured["m"], captured["s"])
    free, _ = optimizer.replay(optimizer.OWN, *optimizer.prepare(trades, df, 0.0, lambda p: 0.0))
    assert (charged <= free + 1e-12).all() and charged.mean() < free.mean()   # spread, slippage and commission paid


def test_optimiser_benjamini_hochberg_counts_every_stored_pair_whatever_the_filter():
    from api.routes import validation_routes as routes

    stored = [{"strategy_name": "A", "symbol": sym, "optimizer": {"p_value": p, "verdict": v}}
              for sym, p, v in (("Z", 0.04, "candidate"), ("Y", 0.5, "keep"), ("W", 0.6, "keep"))]

    async def p_values():
        return stored

    shown = [{"strategy_name": "A", "symbol": "Z", "optimizer": {"p_value": 0.04, "verdict": "candidate"}},
             {"strategy_name": "B", "symbol": "Z", "optimizer": {"verdict": "not_run"}}]
    summary = asyncio.run(routes._optimizer_bh(SimpleNamespace(get_optimizer_p_values=p_values), shown))
    assert shown[0]["optimizer"]["bh_survives"] is False   # 0.04 alone would pass q 0.10; one of three must be <= 0.033
    assert "bh_survives" not in shown[1]["optimizer"]
    assert summary == {"pairs": 3, "candidates": 1, "bh_survivors": 0, "candidates_surviving_bh": 0}
    stored[1]["optimizer"]["p_value"] = 0.001
    asyncio.run(routes._optimizer_bh(SimpleNamespace(get_optimizer_p_values=p_values), shown))
    assert shown[0]["optimizer"]["bh_survives"] is True    # 0.04 <= 0.10 x 2 / 3 once a smaller p ranks first


# -- Point 8: each strategy's pairs replayed as one paper account ------------------------------------------------------

def test_validation_stores_each_pair_trades_for_the_account_replay():
    stamp = pd.Timestamp("2024-03-04 10:15", tz="UTC")
    trades = [{"pnl": 1.0 * k, "return_pct": 0.01 * k, "lot_size": 0.1, "exit_time": stamp} for k in range(12)]
    result = _validate_with_trades(trades)
    packed = result["portfolio_trades"]
    assert packed["ret"] == [0.01 * k for k in range(12)] and packed["buy"] == [True] * 12
    assert packed["entry"][0] == packed["exit"][0] == int(stamp.timestamp())
    assert result["data_range"] == ["2024-01-01T00:00:00+00:00", "2024-08-01T00:00:00+00:00"]


def test_account_replay_holds_the_pairs_to_the_paper_rule_over_the_dates_they_all_cover():
    import json
    from strategy_validation import portfolio

    base = pd.Timestamp("2024-01-01", tz="UTC")

    def at(hours):
        return int((base + pd.Timedelta(hours=hours)).timestamp())

    def doc(symbol, first, last, *trades):   # trades: (entry hour, exit hour, return %)
        return {"strategy_name": "X", "symbol": symbol, "validated_at": "2026-11-28", "data_range": [first, last],
                "portfolio_trades": {"entry": [at(e) for e, _, _ in trades], "exit": [at(x) for _, x, _ in trades],
                                     "buy": [True] * len(trades), "ret": [r for *_, r in trades]}}

    late, early = "2024-01-01T00:00:00+00:00", "2023-06-01T00:00:00+00:00"
    docs = [
        doc("EURUSD", early, "2025-01-01T00:00:00+00:00", (-100, -50, 9.0),   # before USDJPY's first bar: left out
            (100, 400, 1.0)),
        doc("GBPUSD", late, "2025-01-01T00:00:00+00:00", (105, 200, 1.0)),   # EURUSD held, correlated 0.85: refused
        doc("USDJPY", late, "2024-12-01T00:00:00+00:00", (110, 400, 1.0),
            (9000, 9100, 9.0)),   # after the earliest last bar: left out
        doc("XAUUSD", late, "2025-01-01T00:00:00+00:00", (120, 300, 1.0)),
        doc("US100.cash", late, "2025-01-01T00:00:00+00:00", (130, 290, -1.0),   # a 4th position: refused
            (300, 500, 2.0)),   # gold closed at 300: its slot is free
    ]
    out = portfolio.account(docs)
    assert out["window"] == [late, "2024-12-01T00:00:00+00:00"] and out["symbols"][0] == "EURUSD"
    assert out["signals"] == 6 and out["trades"] == 4
    assert out["refused"] == {"High correlation with": 1, "Max total positions": 1}
    assert out["return_pct"] == pytest.approx(5.0) and out["passes"] is False
    json.dumps(out, allow_nan=False)   # served as is by the API, whose JSON refuses NaN
    json.dumps(portfolio.judge([], 0.0, 1.0), allow_nan=False)

    class _Coll:
        def find(self, query, fields):
            assert query == {"portfolio_trades": {"$exists": True}, "error": None}

            class _Cursor:
                async def to_list(self, length=None):
                    return docs

            return _Cursor()

    report = asyncio.run(portfolio.portfolio_report({"strategy_validations": _Coll()}))
    assert [a["strategy_name"] for a in report["accounts"]] == ["X"] and report["rule"]["max_positions"] == 3
