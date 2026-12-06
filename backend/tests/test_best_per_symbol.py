from types import SimpleNamespace

import pytest

import strategies.implementations  # noqa: F401  registers the strategies
from strategies.strategy_factory import StrategyFactory
from strategy_validation.best_per_symbol import MIN_TRADES, best_per_symbol
from test_audit_2026_11 import FakeBridge, conn, run


def _v(name, symbol, n, mean, sd=1.0, at="2026-11-30", approved=True):
    return {"strategy_name": name, "symbol": symbol, "validated_at": at,
            "controls": {"return_per_trade": [n, mean, sd]}, "tests": {"approved": approved, "max_drawdown": 5.0}}


def test_best_per_symbol_keeps_the_strongest_positive_pair_of_each_symbol():
    rows = best_per_symbol([
        _v("EMA_PULLBACK", "XAUUSD", 80, 0.26, 1.01),            # t 2.30
        _v("ASIAN_RANGE", "XAUUSD", 107, 0.033, 0.8),           # weaker
        _v("RSI_STRATEGY", "EURUSD", MIN_TRADES - 1, 0.5),      # too few trades
        _v("MOVING_AVERAGE", "EURUSD", 500, -0.01),             # losing
        _v("SMC_ICT_BEST", "US100.cash", 1722, 0.023, 0.6, at="2026-11-29"),
        _v("SMC_ICT_BEST", "US100.cash", 1722, -0.02, 0.6, at="2026-11-30"),   # the latest run is the one that counts
        _v("TREND_BREAKOUT_D1", "BTCUSD", 40, 0.4),             # live refuses it
        _v("ASIAN_RANGE", "EURUSD", 900, 0.5, approved=False),  # strongest, not approved (audit P8)
    ], available={StrategyFactory.resolve_name(n) for n in
                  ("EMA_PULLBACK", "ASIAN_RANGE", "RSI_STRATEGY", "MOVING_AVERAGE", "SMC_ICT_BEST")})
    assert [(r["symbol"], r["strategy"]) for r in rows] == [("XAUUSD", "EMA_PULLBACK_TREND")]
    assert rows[0]["t"] == 2.30 and rows[0]["trades"] == 80 and rows[0]["validated_as"] == "EMA_PULLBACK"


def test_live_start_trades_each_symbol_with_its_own_strategy_only():
    from trading.live_trading_engine import LiveTradingEngine

    engine = LiveTradingEngine.__new__(LiveTradingEngine)
    engine._is_running, engine._active_strategies, engine._last_status_message = False, {}, None
    engine.mt5_conn = conn(FakeBridge())
    engine.settings = SimpleNamespace(live_disabled_strategies="")
    engine.risk_manager = SimpleNamespace(set_risk_per_trade=lambda risk: None)

    async def refuse(armed):   # stops start() right after the strategies are built: no loop, no order
        return False

    engine._set_order_arming = refuse
    with pytest.raises(RuntimeError):
        run(engine.start(["RSI", "EMA_PULLBACK"], ["EURUSD", "XAUUSD"],
                         assignments={"EURUSD": ["RSI"], "XAUUSD": ["EMA_PULLBACK"]}))
    kinds = {s: [type(x) for x in v] for s, v in engine._active_strategies.items()}
    assert kinds == {"EURUSD": [type(StrategyFactory.create("RSI", "EURUSD", 15))],   # not both on both symbols
                     "XAUUSD": [type(StrategyFactory.create("EMA_PULLBACK", "XAUUSD", 15))]}


def test_forward_report_leaves_out_the_best_per_symbol_account():
    from datetime import datetime, timezone
    from strategy_validation.forward_test import forward_report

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

        def find(self, *a, **k):
            return Cursor(self.rows)

    trade = {"strategy": "RSI", "symbol": "EURUSD", "profit": 10.0}
    db = {"paper_accounts": Collection([{"account_id": "A", "strategy": "RSI", "initial_balance": 10000.0},
                                        {"account_id": "B", "strategy": "BEST_PER_SYMBOL", "initial_balance": 10000.0,
                                         "assignments": {"EURUSD": "RSI"}}]),
          "paper_trades": Collection([{**trade, "account_id": "A"}, {**trade, "account_id": "B"}]),
          "strategy_validations": Collection([]), "paper_signal_outcomes": Collection([]),
          "trade_excursions": Collection([])}
    report = run(forward_report(db, now=datetime(2026, 12, 1, tzinfo=timezone.utc)))
    assert [(r["strategy"], r["trades"]) for r in report["strategies"]] == [("RSI", 1)]


def test_live_refuses_a_signal_it_cannot_close_like_paper():
    from trading.live_trading_engine import LiveTradingEngine

    engine = LiveTradingEngine.__new__(LiveTradingEngine)
    engine._processed_signals = set()
    logged = []

    async def log(symbol, strategy, signal, executed, reason=None):
        logged.append((executed, reason))

    engine._log_signal = log
    strategy = SimpleNamespace(get_name=lambda: "LONDON_BREAKOUT_XAU")
    signal = SimpleNamespace(signal=SimpleNamespace(value="BUY"), confidence=60.0,
                             metadata={"exit_server_time": "2026-12-01T23:00:00"})
    assert run(engine._process_signal("XAUUSD", strategy, signal, market_data={"df": None})) is False
    assert logged and logged[0][0] is False and "exit_server_time" in logged[0][1]


class _Settings:
    def __init__(self, doc):
        self.doc, self.saved = doc, None

    async def find_one(self, query):
        return self.doc

    async def update_one(self, query, update, upsert=False):
        self.saved = update["$set"]["value"]


def test_restart_that_stopped_live_warns_once_and_never_restarts_it():
    from trading.live_trading_engine import warn_if_restart_stopped_live

    sent = []

    class Engine:
        is_running = False

        async def _send_telegram_text(self, session, text):
            sent.append(text)

    db = SimpleNamespace(user_settings=_Settings({"value": {"running": True, "pairs": {"XAUUSD": ["EMA_PULLBACK_TREND"]}}}))
    engine = Engine()
    assert run(warn_if_restart_stopped_live(engine, db)) is True
    assert len(sent) == 1 and "stopped" in sent[0] and engine.is_running is False
    assert db.user_settings.saved["running"] is False          # the next restart says nothing

    quiet = SimpleNamespace(user_settings=_Settings({"value": {"running": False}}))
    assert run(warn_if_restart_stopped_live(engine, quiet)) is False and len(sent) == 1


def test_paper_purge_deletes_old_hold_rows_only_once_a_day():
    from paper_trading.paper_monitor import PaperPositionMonitor

    calls = []

    class Logs:
        async def delete_many(self, query):
            calls.append(query)
            return SimpleNamespace(deleted_count=3)

    monitor = PaperPositionMonitor()
    db = {monitor.PAPER_SIGNAL_COL: Logs()}
    run(monitor._purge_hold_logs(db))
    run(monitor._purge_hold_logs(db))                          # same day: nothing
    assert len(calls) == 1 and calls[0]["signal"] == "HOLD"    # BUY/SELL rows are never deleted
    assert set(calls[0]["timestamp"]) == {"$lt"}
