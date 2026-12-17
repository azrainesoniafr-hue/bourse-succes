"""Fixes P1, P5, P7, P9 of the 2026-12-06 audit (research/audit_2026_12_06/RAPPORT.md). No network, no broker."""
import asyncio
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from correlation_manager import correlation_manager
from mt5.order_executor import MT5OrderExecutor
from strategy_validation.performance_calculator import run_permutation_test
from utils.constants import OrderType


@pytest.fixture
def bridge(monkeypatch):
    path = Path(__file__).resolve().parents[2] / "mt5_bridge_service.py"
    if not path.exists() or importlib.util.find_spec("fastapi") is None:
        pytest.skip("bridge file not mounted")
    monkeypatch.delenv("DRY_RUN", raising=False)
    spec = importlib.util.spec_from_file_location("bridge_positions_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.MT5_AVAILABLE = True
    module._mt5_connected = True
    return module


def _fake_mt5(positions, error):
    return SimpleNamespace(positions_get=lambda **kw: positions, last_error=lambda: error, RES_S_OK=1)


def test_p1_a_failed_position_read_is_an_error_not_a_flat_account(bridge):
    bridge.mt5 = _fake_mt5(None, (-10004, "No IPC connection"))
    result = asyncio.run(bridge.get_positions({}))          # POST /get_positions, what the backend reads
    assert result["success"] is False and "positions_get failed" in result["error"]


def test_p1_no_position_is_still_success(bridge):
    for positions, error in ((None, (1, "Success")), ((), (1, "Success"))):
        bridge.mt5 = _fake_mt5(positions, error)
        assert asyncio.run(bridge.get_positions({})) == {"success": True, "positions": [], "count": 0}


def test_p5_a_partial_fill_is_an_open_position():
    class Fake:
        async def order_send(self, request):
            return SimpleNamespace(retcode=10010, order=7, deal=8, volume=0.05, price=1.1)

    ex = MT5OrderExecutor(SimpleNamespace(mt5=Fake(), is_bridge_mode=True, is_connected=True))
    ex._settings = SimpleNamespace(dry_run=False)
    result = asyncio.run(ex.execute_order(symbol="EURUSD", action=OrderType.BUY, volume=0.1, price=1.10, sl=1.09, tp=1.12))
    assert result["success"] is True and result["volume"] == 0.05 and result["ticket"] == 7


def test_p7_a_correlation_of_exactly_070_blocks():
    assert correlation_manager.get_correlation("EURUSD", "NZDUSD") == 0.70
    result = correlation_manager.can_open_position_advanced(
        new_symbol="EURUSD", new_direction="BUY", open_positions=[{"symbol": "NZDUSD", "direction": "BUY"}])
    assert result["allowed"] is False


def test_p9_the_bootstrap_p_value_is_never_zero():
    strong = np.random.default_rng(0).normal(1.0, 0.1, 500).tolist()
    assert run_permutation_test(strong, n_permutations=999)["p_value"] == round(1 / 1000, 4)


# ── P2, P3, P4, P6, P8, P10 (owner: "oui ajoute les toutes", 2026-12-06) ─────────────────────────────────────────

import pandas as pd

from backtesting.engine import DEFAULT_EXECUTION, MAX_COST_SHARE_OF_STOP, cost_share_of_stop, spread_at
from test_audit_2026_11 import FakeBridge, conn, executor, run
from trading.trade_executor import TradeExecutor


def test_p6_the_spread_follows_the_server_hour():
    assert spread_at("EURUSD", 0) > 5 * spread_at("EURUSD", 10)          # the rollover
    assert 1.0 < spread_at("BTCUSD", 12) < 2.0                         # FTMO's ticks of 2026-12, about 1.4 $
    assert spread_at("NOPE", 3) == DEFAULT_EXECUTION["spread_pips"] * DEFAULT_EXECUTION["pip_size"]


def test_p3_cost_share_of_stop():
    # gold at 10:00: FTMO's spread at that hour + slippage 0.10 + commission 6 $ a lot = 0.06 of price
    assert cost_share_of_stop("XAUUSD", 4000.0, 3997.0, 10) == pytest.approx((spread_at("XAUUSD", 10) + 0.16) / 3, rel=1e-3)
    assert cost_share_of_stop("XAUUSD", 4000.0, 3990.0, 10) < MAX_COST_SHARE_OF_STOP


def _bars(n, price, low_wick):
    from strategy_validation.validator import WARMUP_BARS
    idx = pd.date_range("2025-03-04 08:00", periods=WARMUP_BARS + n, freq="15min", tz="UTC")
    m = len(idx)
    return pd.DataFrame({"open": [price] * m, "high": [price + low_wick] * m, "low": [price - low_wick] * m,
                         "close": [price] * m, "volume": [1.0] * m}, index=idx)


def test_p3_the_validator_refuses_a_trade_whose_costs_eat_its_stop():
    from strategies.base_strategy import Signal, StrategySignal
    from strategy_validation.validator import StrategyValidator

    df = _bars(20, 4000.0, 0.5)

    class Buys:
        symbol = "XAUUSD"

        def __init__(self, stop):
            self.stop = stop

        def analyze(self, df, **kwargs):
            return StrategySignal(signal=Signal.BUY, confidence=80, entry_price=4000.0,
                                  stop_loss=4000.0 - self.stop, take_profit=4000.0 + 3 * self.stop)

    context = {"runtime_spec": {}, "timeframes": {}, "basket": {}, "smt": None}
    tight = StrategyValidator()._simulate(strategy=Buys(3.0), df_m15=df, strategy_name="TEST",
                                          runtime_context=context, symbol="XAUUSD")
    wide = StrategyValidator()._simulate(strategy=Buys(20.0), df_m15=df, strategy_name="TEST",
                                         runtime_context=context, symbol="XAUUSD")
    assert tight == [] and len(wide) == 1 and wide[0]["spread"] == spread_at("XAUUSD", wide[0]["entry_time"].hour)


class TickBridge(FakeBridge):
    def __init__(self, bid, ask):
        super().__init__()
        self.tick = SimpleNamespace(bid=bid, ask=ask)

    async def symbol_info_tick(self, symbol):
        return self.tick


def _executor(fake):
    async def size(**kw):
        return 0.1
    return TradeExecutor(executor(fake, dry_run=False), None, risk_manager=SimpleNamespace(calculate_position_size=size))


def _signal(stop):
    return SimpleNamespace(signal="BUY", entry_price=4000.0, stop_loss=stop, take_profit=4100.0, confidence=80)


def test_p2_a_spread_spike_is_refused_before_the_order():
    fake = TickBridge(bid=3999.0, ask=4000.0)    # 1 $ spread on a 9 $ stop: 11 %
    result = run(_executor(fake).execute_signal("XAUUSD", "T", _signal(3991.0)))
    assert result["success"] is False and "spread" in result["error"] and fake.sent == []


def test_p3_live_refuses_costs_over_15_percent_of_the_stop():
    fake = TickBridge(bid=3999.9, ask=4000.0)    # quiet spread, 3 $ stop: costs 20 %
    result = run(_executor(fake).execute_signal("XAUUSD", "T", _signal(3997.0)))
    assert result["success"] is False and "costs are" in result["error"] and fake.sent == []


def test_p4_the_order_keeps_its_quote_and_spread():
    fake = TickBridge(bid=3999.9, ask=4000.0)
    result = run(_executor(fake).execute_signal("XAUUSD", "T", _signal(3980.0)))
    assert result["success"] is True and len(fake.sent) == 1
    assert result["quote_price"] == 4000.0 and result["spread_at_send"] == pytest.approx(0.1)


def test_p4_slippage_report_flags_fills_worse_than_the_backtest():
    from trading.daily_check import SLIPPAGE_MIN_ORDERS, slippage_report

    order = {"symbol": "EURUSD", "action": "BUY", "quote_price": 1.10010, "fill_price": 1.10013,
             "stop_loss": 1.09913, "spread_at_send": 0.00002, "timestamp": "2026-12-07T10:00:00+00:00"}
    report = slippage_report([order] * SLIPPAGE_MIN_ORDERS + [{"symbol": "EURUSD", "fill_price": 1.1}])
    row = report["symbols"]["EURUSD"]
    assert row["orders"] == SLIPPAGE_MIN_ORDERS and row["slip_r"] == pytest.approx(0.03, abs=1e-4)
    assert row["model_slip_r"] == pytest.approx(0.015, abs=1e-4)
    assert len(report["alerts"]) == 1 and "backtest charges less" in report["alerts"][0]
    assert slippage_report([order])["alerts"] == []   # one order is not enough to alert


class _Coll:
    def __init__(self, docs):
        self.docs = docs

    def find(self, query, projection=None):
        def ok(d):
            for key, want in query.items():
                if isinstance(want, dict) and "$in" in want:
                    if d.get(key) not in want["$in"]:
                        return False
                elif isinstance(want, dict) and "$gte" in want:
                    if not d.get(key, "") >= want["$gte"]:
                        return False
                elif isinstance(want, dict) and "$ne" in want:
                    if d.get(key) == want["$ne"]:
                        return False
                elif d.get(key) != want:
                    return False
            return True

        async def to_list(n):
            return [dict(d) for d in self.docs if ok(d)]
        return SimpleNamespace(to_list=to_list)


def test_p8_forward_gate_is_wald_sequential_test_on_the_pair_traded_alone(monkeypatch):
    from strategy_validation import forward_test

    name = "RSI"
    canonical = forward_test.StrategyFactory.resolve_name(name)
    monkeypatch.setattr(forward_test, "load_manifest", lambda: {canonical: "frozen"})
    monkeypatch.setattr(forward_test, "strategy_fingerprint", lambda n: "frozen")
    db = {"paper_accounts": _Coll([{"account_id": "A"}, {"account_id": "BEST", "assignments": {"US500.cash": [canonical]}}])}

    def signals(rs, gates=("taken", "position_rule"), account="A", day=27):
        """One followed signal a minute, closed 30 s later, stored newest first: the gate sorts them back. US500 has
        no commission: R is the replay's r."""
        return [{"strategy": canonical, "symbol": "US500.cash", "account_id": account, "gate": gates[k % len(gates)],
                 "opened_at": f"2026-11-{day}T{k // 60:02d}:{k % 60:02d}:00+00:00",
                 "closed_at": f"2026-11-{day}T{k // 60:02d}:{k % 60:02d}:30+00:00",
                 "r": r, "entry_price": 6000.0, "initial_stop": 5990.0} for k, r in enumerate(rs)][::-1]

    def result(reference=(300, 0.4, 0.8)):   # backtest: 0.4 R a trade, sd 0.8: H1 is 0.2 R a trade
        return {"strategy_name": name, "symbol": "US500.cash", "error": None, "tests": {"approved": True},
                "controls": {"r_per_trade": list(reference) if reference else None,
                             "return_per_trade": [300, 9.0, 0.1]}}   # % of the capital: not read any more

    # +1 R / -0.6 R in turn, taken or refused only for the account's other symbols: 0.2 R a trade, H1 itself.
    # Not counted: the best-per-symbol account's copies, a signal still open (its own position open), a cost refusal.
    noise = signals([-5.0] * 50, account="BEST") + signals([-5.0] * 10, gates=("cost",), day=28)
    still_open = [{**signals([-5.0])[0], "opened_at": "2026-11-28T00:00:00+00:00", "closed_at": None}]
    db["paper_signal_outcomes"] = _Coll(signals([1.0, -0.6] * 50) + noise + still_open)
    out = run(forward_test.forward_gate(db, result()))
    assert out["forward"]["verdict"] == "approved" and out["forward"]["decided_at_trade"] == 83
    assert out["forward"]["trades"] == 100 and out["forward"]["expected_trades"] == 62
    assert out["tests"]["approved"] is True and out["tests"]["backtest_approved"] is True

    # alone, a signal opened while the pair's own last one is still open is not taken
    overlap = sorted(signals([-0.6, 1.0] * 50), key=lambda s: s["opened_at"])
    for k, s in enumerate(overlap):   # each one open until just after the next one opens: every second one taken
        s["closed_at"] = f"2026-11-27T{(k + 1) // 60:02d}:{(k + 1) % 60:02d}:00.5+00:00"
        s["gate"] = "position_open" if k % 2 else s["gate"]
    db["paper_signal_outcomes"] = _Coll(overlap)
    alone = run(forward_test.forward_gate(db, result()))["forward"]
    assert alone["trades"] == 50 and alone["mean_r"] == -0.6 and alone["verdict"] == "rejected"

    db["paper_signal_outcomes"] = _Coll(signals([1.0, -0.6] * 40))                  # 80 trades: no bound yet
    waiting = run(forward_test.forward_gate(db, result()))
    assert waiting["forward"]["verdict"] == "waiting" and waiting["tests"]["approved"] is False
    db["paper_signal_outcomes"] = _Coll(signals([0.5, -0.9] * 50))                  # losing: rejected at 30
    rejected = run(forward_test.forward_gate(db, result()))["forward"]
    assert (rejected["verdict"], rejected["decided_at_trade"], rejected["passed"]) == ("rejected", 30, False)
    # a verdict is for good: the gain after the rejection does not bring the pair back
    db["paper_signal_outcomes"] = _Coll(signals([0.5, -0.9] * 15 + [3.0] * 200))
    assert run(forward_test.forward_gate(db, result()))["forward"]["verdict"] == "rejected"

    db["paper_signal_outcomes"] = _Coll(signals([1.0, -0.6] * 50))
    for reference in ((300, -0.1, 0.8), None):                                       # nothing to confirm
        assert run(forward_test.forward_gate(db, result(reference)))["forward"]["verdict"] == "no_backtest"
        assert run(forward_test.forward_gate(db, result(reference)))["tests"]["approved"] is False
    monkeypatch.setattr(forward_test, "strategy_fingerprint", lambda n: "changed")  # code changed since the freeze
    assert run(forward_test.forward_gate(db, result()))["tests"]["approved"] is False
    monkeypatch.setattr(forward_test, "strategy_fingerprint", lambda n: "frozen")
    failed = result()
    failed["tests"]["approved"] = False
    assert run(forward_test.forward_gate(db, failed))["tests"]["approved"] is False
    assert run(forward_test.forward_gate({}, result()))["tests"]["approved"] is False   # no database: fails closed


def test_p8_solo_r_charges_commission_in_the_validators_r():
    from strategy_validation.forward_test import solo_r
    from strategy_validation.validator import StrategyValidator

    # EURUSD, 10 pips of stop: 100 $ a lot, commission 5 $ a lot: 1 R = 105 $
    s = {"opened_at": "a", "closed_at": "b", "entry_price": 1.1, "initial_stop": 1.099}
    target, stop = solo_r("EURUSD", [{**s, "r": 1.0}, {**s, "opened_at": "c", "closed_at": "d", "r": -1.0}])
    assert target == pytest.approx(95 / 105) and stop == pytest.approx(-1.0)
    # the validator's R of the same trade, 2 lots: its P&L over what it lost at the stop
    trade = {"pnl": 190.0, "lot_size": 2.0, "symbol": "EURUSD", "entry_price": 1.1, "initial_stop": 1.099,
             "return_pct": 1.90, "entry_time": pd.Timestamp("2024-01-02 10:00")}
    controls = StrategyValidator._trade_controls([trade, {**trade, "pnl": -210.0, "return_pct": -2.10}], None, "EURUSD")
    assert controls["r_per_trade"] == [2, round((95 / 105 - 1) / 2, 4), round(float(np.std([95 / 105, -1.0], ddof=1)), 4)]


def test_p8_sprt_keeps_false_approvals_near_alpha_when_read_after_every_trade():
    import numpy as np

    from strategy_validation.forward_test import SPRT_ALPHA, sprt

    rng = np.random.default_rng(5)
    approved = 0
    for _ in range(400):   # no edge: 40 % wins at +2, losses at -1, minus 0.2 (mean 0), backtest promised 0.5
        returns = list(np.where(rng.random(400) < 0.4, 2.0, -1.0) - 0.2)
        approved += sprt(returns, [300, 0.5, 1.47])["verdict"] == "approved"
    assert approved / 400 <= SPRT_ALPHA + 0.02


def test_p10_smc_validation_without_its_engine_is_an_error(monkeypatch):
    import smc_ict_liquidity_strategy
    from strategy_validation.validator import SMC_ENGINE_MISSING, StrategyValidator

    monkeypatch.setattr(smc_ict_liquidity_strategy, "STRATEGY_AVAILABLE", False)
    loader = SimpleNamespace(load=lambda symbol, tf: _bars(200, 1.1, 0.0005))
    assert SMC_ENGINE_MISSING in StrategyValidator(loader)._prepare("SMC_ICT_BEST", "EURUSD")


def test_p10_the_smc_engine_is_loaded_here():
    import smc_ict_liquidity_strategy
    assert smc_ict_liquidity_strategy.STRATEGY_AVAILABLE, "mount the repository's FTMO_SMC_ICT_BEST.py over /app's"


def test_p6_replay_takes_one_cost_or_one_a_trade():
    from strategy_validation.validator import _replay

    n = 40
    o = np.full(n, 100.0)
    c = np.linspace(100.0, 101.0, n)
    args = (o, o + 0.5, o - 0.5, c, np.zeros(n, bool), np.array([1, 5]), np.array([1, -1]),
            np.full(2, 0.05), np.full(2, 0.05), 10)
    one, each = _replay(*args, 0.1), _replay(*args, np.array([0.1, 0.1]))
    assert np.allclose(one, each)
    assert one[0] == pytest.approx((c[10] - 100.1 - 0.1) / (0.05 * 100.1))   # out at the last close before the cap
