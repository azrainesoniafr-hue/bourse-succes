"""FTMO limits, kill switch and gap trading: no network, no broker, fakes that record any order."""
from datetime import datetime, timezone
from types import SimpleNamespace

import pandas as pd
import pytest

from config.ftmo_rules import OFFICIAL, build_rules, cest_day, pre_close_block, server_time
from correlation_manager import correlation_manager
from strategy_validation.ftmo_simulation import cest_days, challenge_attempts, simulate_ftmo
from test_audit_2026_11 import FakeBridge, conn, run
from trading import risk_manager as rm


def settings(**overrides):
    values = dict(
        ftmo_account_type="2-Step", ftmo_phase="challenge", ftmo_account_style="standard", ftmo_initial_capital=10_000.0,
        ftmo_daily_loss_pct=None, ftmo_max_loss_pct=None, ftmo_profit_target_pct=None, ftmo_daily_kill_fraction=0.8,
        ftmo_total_kill_fraction=0.9, ftmo_stop_at_target=True,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


RULES = build_rules(settings())


@pytest.fixture
def risk(tmp_path, monkeypatch):
    monkeypatch.setattr(rm, "RISK_STATE_PATH", tmp_path / "risk_state.json")

    def make(balance=10_000.0, equity=None, positions=()):
        account = SimpleNamespace(balance=balance, equity=balance if equity is None else equity, login=1)
        return rm.RiskManager(conn(FakeBridge(positions=positions, account=account)))

    return make


def set_account(manager, balance, equity=None):
    manager.mt5_conn.mt5.account = SimpleNamespace(balance=balance, equity=balance if equity is None else equity, login=1)


# -- Figures per account type --------------------------------------------------

def test_two_step_figures_and_overrides():
    assert (RULES.daily_limit, RULES.total_limit, RULES.profit_target, RULES.min_trading_days) == (500.0, 1000.0, 1000.0, 4)
    assert RULES.trailing_max_loss is False
    verification = build_rules(settings(ftmo_phase="verification"))
    assert verification.profit_target == 500.0 and verification.min_trading_days == 4
    assert build_rules(settings(ftmo_initial_capital=100_000.0)).daily_limit == 5_000.0
    assert build_rules(settings(ftmo_daily_loss_pct=4.0)).daily_limit == 400.0


def test_one_step_figures():
    rules = build_rules(settings(ftmo_account_type="1-Step"))
    assert rules.daily_limit == 300.0 and rules.trailing_max_loss is True and rules.best_day_limit_pct == 50.0
    assert rules.min_trading_days == OFFICIAL["1-Step"]["min_trading_days"]["challenge"]


@pytest.mark.parametrize("name", ["2-Step", "2-step", "Step-2", "step 2", "2step"])
def test_the_owners_spelling_of_the_type_is_understood(name):
    assert build_rules(settings(ftmo_account_type=name)).account_type == "2-Step"


@pytest.mark.parametrize("bad", [dict(ftmo_account_type="3-Step"), dict(ftmo_phase="demo"), dict(ftmo_account_style="x"), dict(ftmo_initial_capital=0)])
def test_unknown_configuration_raises(bad):
    with pytest.raises(ValueError):
        build_rules(settings(**bad))


# -- Limits ---------------------------------------------------------------------

def test_daily_limit_is_on_the_initial_capital_not_on_the_day_balance():
    # At 12 000 the old check allowed 600 of loss (5 % of the day balance). FTMO allows 500.
    assert RULES.evaluate(12_000, 11_610, 12_000)["allowed"] is True
    blocked = RULES.evaluate(12_000, 11_600, 12_000)
    assert blocked["allowed"] is False and "daily" in blocked["reason"] and blocked["daily_floor"] == 11_500.0


def test_kill_switch_stops_at_80_percent_before_the_limit():
    assert RULES.evaluate(10_000, 9_601, 10_000)["allowed"] is True
    assert RULES.evaluate(10_000, 9_600, 10_000)["allowed"] is False


def test_floating_loss_counts_and_total_limit_is_static():
    assert RULES.evaluate(10_000, 9_500, 10_000)["allowed"] is False  # balance intact, equity down
    # Five quiet days down: not a daily problem, the total limit stops it at 90 % of 1 000.
    assert RULES.evaluate(9_200, 9_101, 9_200)["allowed"] is True
    late = RULES.evaluate(9_200, 9_100, 9_200)
    assert late["allowed"] is False and "total" in late["reason"] and late["total_floor"] == 9_000.0
    # Static: gains do not lift the floor in 2-Step.
    assert RULES.evaluate(12_000, 12_000, 12_000)["total_floor"] == 9_000.0


def test_one_step_total_limit_follows_the_end_of_day_balance():
    rules = build_rules(settings(ftmo_account_type="1-Step"))
    assert rules.evaluate(11_000, 11_000, 11_000, high_balance=11_000)["total_floor"] == 10_000.0


def test_stops_only_once_target_and_minimum_days_are_both_reached():
    assert RULES.evaluate(11_000, 11_000, 11_000, trading_days=3)["allowed"] is True
    assert RULES.evaluate(11_000, 11_000, 11_000, trading_days=4)["allowed"] is False
    assert build_rules(settings(ftmo_stop_at_target=False)).evaluate(11_000, 11_000, 11_000, trading_days=4)["allowed"] is True


# -- Clock -----------------------------------------------------------------------

def test_day_changes_at_midnight_prague_time_winter_and_summer():
    assert cest_day(datetime(2026, 11, 5, 22, 59, tzinfo=timezone.utc)) == "2026-11-05"
    assert cest_day(datetime(2026, 11, 5, 23, 0, tzinfo=timezone.utc)) == "2026-11-06"
    assert cest_day(datetime(2026, 7, 5, 21, 59, tzinfo=timezone.utc)) == "2026-07-05"
    assert cest_day(datetime(2026, 7, 5, 22, 0, tzinfo=timezone.utc)) == "2026-07-06"


def test_server_clock_matches_what_the_terminal_showed():
    assert server_time(datetime(2026, 11, 5, 22, 0, tzinfo=timezone.utc)) == datetime(2026, 11, 6, 0, 0)  # UTC+2 measured
    assert server_time(datetime(2026, 7, 6, 21, 0, tzinfo=timezone.utc)) == datetime(2026, 7, 7, 0, 0)    # UTC+3


def test_bars_on_the_server_clock_fall_on_the_right_ftmo_day():
    index = pd.DatetimeIndex(["2026-11-05 23:45", "2026-11-06 00:45", "2026-11-06 01:00"], tz="UTC")
    assert list(cest_days(index)) == ["2026-11-05", "2026-11-05", "2026-11-06"]


# -- Gap trading -----------------------------------------------------------------

@pytest.mark.parametrize("when, blocked", [
    ("2026-11-06 21:59", False),  # Friday, more than 2 h before the weekly close
    ("2026-11-06 22:00", True),
    ("2026-11-06 23:45", True),
    ("2026-11-05 23:00", False),  # Thursday: a 1 h daily break does not count
])
def test_no_new_trade_two_hours_before_the_weekend(when, blocked):
    assert bool(pre_close_block("EURUSD", pd.Timestamp(when))) is blocked


def test_oil_with_a_daily_closure_and_crypto_without_a_weekend():
    assert pre_close_block("UKOIL.cash", pd.Timestamp("2026-11-04 22:30"))  # closes 00:00-03:00 every day
    assert not pre_close_block("USOIL.cash", pd.Timestamp("2026-11-04 22:30"))
    assert not pre_close_block("BTCUSD", pd.Timestamp("2026-11-06 23:00"))


def test_funded_standard_must_be_flat_before_the_weekend_others_may_hold():
    assert build_rules(settings(ftmo_phase="funded")).must_flatten_before_close is True
    assert build_rules(settings(ftmo_phase="funded", ftmo_account_style="swing")).must_flatten_before_close is False
    assert RULES.must_flatten_before_close is False


# -- Risk manager ----------------------------------------------------------------

def test_kill_switch_blocks_a_new_trade(risk):
    manager = risk()
    assert run(manager.check_drawdown_limits())["allowed"] is True
    set_account(manager, 10_000.0, equity=9_590.0)
    result = run(manager.check_new_position("EURUSD", "BUY"))
    assert result["allowed"] is False and "Kill switch" in result["reason"]


def test_initial_capital_comes_from_the_config_not_from_the_first_balance_seen(risk):
    manager = risk(balance=9_500.0)  # first seen after a loss: 10 % must still count from 10 000
    assert manager._initial_balance == 10_000.0
    assert run(manager._get_adaptive_risk())[0] == rm.RISK_DRAWDOWN_PCT


def test_a_balance_far_from_the_configured_capital_blocks(risk):
    result = run(risk(balance=100_000.0).check_drawdown_limits())
    assert result["allowed"] is False and "FTMO_INITIAL_CAPITAL" in result["reason"]


def test_day_reference_is_the_balance_at_midnight_and_survives_a_restart(risk):
    manager = risk()
    run(manager.check_drawdown_limits())
    set_account(manager, 9_700.0)
    assert run(manager.check_drawdown_limits())["daily_loss"] == 300.0
    restarted = risk(balance=9_700.0)
    assert run(restarted.check_drawdown_limits())["daily_loss"] == 300.0


def test_a_new_day_keeps_the_stricter_reference_if_the_bot_was_off(risk):
    manager = risk()
    run(manager.check_drawdown_limits())
    set_account(manager, 9_700.0)
    manager._day_start_date = "2000-01-01"
    run(manager.check_drawdown_limits())
    assert manager._day_start_balance == 10_000.0
    set_account(manager, 9_700.0)
    manager._day_start_date = "2000-01-02"  # next day, the bot was up: last balance seen is now 9 700
    run(manager.check_drawdown_limits())
    assert manager._day_start_balance == 9_700.0


def test_trading_days_count_once_per_ftmo_day_and_survive_a_restart(risk):
    manager = risk()
    manager.record_trade()
    manager.record_trade()
    assert len(manager._trading_days) == 1
    assert risk()._trading_days == manager._trading_days


def _position(sl, volume=0.5, price=1.1000):
    return SimpleNamespace(ticket=1, symbol="GBPUSD", type=0, volume=volume, price_open=price, price_current=price,
                           sl=sl, tp=0.0, profit=0.0, swap=0.0, time=0, magic=0, comment="")


def test_live_holds_three_positions_at_most(risk):
    """Owner's decision of 2026-11-11: 3 at once (was 2), whatever MAX_POSITIONS says in backend/.env."""
    def held(*symbols):
        out = []
        for k, symbol in enumerate(symbols):
            p = _position(sl=1.0980)
            p.symbol, p.ticket = symbol, k + 1
            out.append(p)
        return out

    assert rm.MAX_SIMULTANEOUS == 3
    two = risk(positions=held("XAUUSD", "US100.cash"))
    assert two.max_positions == 3
    assert run(two.check_new_position("USDJPY", "BUY"))["allowed"] is True
    refused = run(risk(positions=held("XAUUSD", "US100.cash", "USDJPY")).check_new_position("AUDUSD", "BUY"))
    assert refused["allowed"] is False and "Maximum positions reached (3/3)" in refused["reason"]


def test_size_refused_when_all_stops_together_would_cross_the_limit(risk):
    # Lost 350 today, under the kill switch of 400: 150 left before the limit. The open stop can lose
    # 100 more and a new 100 pip stop at 1 % adds 100: 200 against 150.
    room = risk(balance=10_000.0, equity=9_650.0, positions=[_position(sl=1.0980)])
    assert run(room.calculate_position_size("EURUSD", 0.0100)) == 0.0
    rm.RISK_STATE_PATH.unlink()
    roomy = risk(balance=10_000.0, positions=[_position(sl=1.0980)])
    assert run(roomy.calculate_position_size("EURUSD", 0.0100)) > 0.0


def test_position_without_a_stop_blocks_new_size(risk):
    manager = risk(positions=[_position(sl=0.0)])
    assert run(manager.calculate_position_size("EURUSD", 0.0100)) == 0.0


def test_risk_is_never_on_the_gains(risk):
    above = run(risk(balance=12_000.0).calculate_position_size("EURUSD", 0.0100))
    rm.RISK_STATE_PATH.unlink()
    at_capital = run(risk(balance=10_000.0).calculate_position_size("EURUSD", 0.0100))
    assert above == at_capital == 0.09  # 1 % of 10 000 on a 100 pip stop and its commission


# -- Hedging and correlation ------------------------------------------------------

@pytest.mark.parametrize("new, new_side, open_symbol, open_side", [
    ("GBPUSD", "BUY", "EURUSD", "BUY"),      # same idea twice
    ("GBPUSD", "SELL", "EURUSD", "BUY"),     # hedge on a correlated pair: FTMO names this one
    ("USDCHF", "SELL", "EURUSD", "BUY"),     # negative correlation, same exposure
    ("USDCHF", "BUY", "EURUSD", "BUY"),      # negative correlation, opposite exposure
    ("US500.cash", "BUY", "US30.cash", "BUY"),
    ("UKOIL.cash", "SELL", "USOIL.cash", "BUY"),
])
def test_correlated_instruments_are_refused_whatever_the_direction(new, new_side, open_symbol, open_side):
    result = correlation_manager.can_open_position_advanced(
        new_symbol=new, new_direction=new_side, open_positions=[{"symbol": open_symbol, "direction": open_side}])
    assert result["allowed"] is False


def test_unrelated_instruments_stay_allowed():
    result = correlation_manager.can_open_position_advanced(
        new_symbol="US100.cash", new_direction="BUY", open_positions=[{"symbol": "EURUSD", "direction": "SELL"}])
    assert result["allowed"] is True


# -- Simulation on the limits ------------------------------------------------------

def _bars(rows, start="2024-03-04 10:00"):
    index = pd.date_range(start, periods=len(rows), freq="15min", tz="UTC")
    return pd.DataFrame([{"open": o, "high": h, "low": l, "close": c} for o, h, l, c in rows], index=index)


def _trade(df, pnl, entry_price=1.1, lots=1.0, side="buy", symbol="EURUSD"):
    return dict(symbol=symbol, direction=side, entry_time=df.index[0], exit_time=df.index[-1], entry_price=entry_price,
                lot_size=lots, pnl=pnl)


def test_floating_loss_alone_is_a_daily_breach():
    # 1 lot, price dips 60 pips and comes back: 600 floating on a 500 limit, trade closes at +10.
    df = _bars([(1.1, 1.1, 1.094, 1.095), (1.095, 1.1, 1.095, 1.1), (1.1, 1.1, 1.1, 1.1)])
    result = simulate_ftmo([_trade(df, 10.0)], {"EURUSD": df}, RULES)
    assert result["worst_day_loss"] == pytest.approx(600.0) and result["daily_limit_breaches"] == 1 and result["breached"]
    assert result["final_balance"] == 10_010.0


def test_small_loss_stays_inside_and_reports_days_and_concentration():
    df = _bars([(1.1, 1.1, 1.099, 1.099), (1.099, 1.1, 1.099, 1.1), (1.1, 1.1, 1.1, 1.1)])
    result = simulate_ftmo([_trade(df, -50.0)], {"EURUSD": df}, RULES)
    assert result["breached"] is False and result["trading_days"] == 1 and result["positive_days"] == 0
    assert result["max_drawdown_pct_of_capital"] == pytest.approx(1.0)


def test_day_limit_restarts_at_midnight_prague():
    df = _bars([(1.1, 1.1, 1.0965, 1.0965)] * 8, start="2024-03-05 00:00")  # 00:00 server is still the previous FTMO day
    late, early = df.iloc[:3], df.iloc[4:]
    first, second = _trade(late, -350.0), _trade(early, -350.0)
    first["exit_time"], second["entry_time"] = late.index[-1], early.index[0]
    result = simulate_ftmo([first, second], {"EURUSD": df}, RULES)
    assert result["daily_limit_breaches"] == 0 and result["lowest_equity"] < 9_400


def test_challenge_attempts_need_the_target_and_the_minimum_days():
    frames, trades = {}, []
    index = pd.date_range("2024-03-01", "2024-03-31", freq="15min", tz="UTC")
    flat = pd.DataFrame({"open": 1.1, "high": 1.1, "low": 1.1, "close": 1.1}, index=index)
    for day, pnl in ((4, 300.0), (5, 300.0), (6, 300.0), (7, 300.0)):
        start = pd.Timestamp(f"2024-03-{day:02d} 10:00", tz="UTC")
        trades.append(dict(symbol="EURUSD", direction="buy", entry_time=start, exit_time=start + pd.Timedelta(hours=1),
                           entry_price=1.1, lot_size=0.01, pnl=pnl))
    result = challenge_attempts(trades, {"EURUSD": flat}, RULES)
    assert result["attempts"] == 1 and result["passed"] == 1

    three = challenge_attempts(trades[:3], {"EURUSD": flat}, build_rules(settings(ftmo_phase="verification")))
    assert three["passed"] == 0 and three["unfinished"] == 1  # target of 500 reached, only 3 days traded


# ── The other places an entry can start ─────────────────────────────────────

def test_new_strategy_stays_off_in_live_by_default():
    from config.settings import Settings
    from trading.live_trading_engine import LiveTradingEngine

    assert "TREND_BREAKOUT_D1" in Settings.model_fields["live_disabled_strategies"].default
    assert "LONDON_BREAKOUT_XAU" in Settings.model_fields["live_disabled_strategies"].default
    assert "ICHIMOKU_XAU_H1" in Settings.model_fields["live_disabled_strategies"].default
    engine = LiveTradingEngine.__new__(LiveTradingEngine)
    engine._is_running, engine._active_strategies, engine._last_status_message = False, {}, None
    engine.mt5_conn = conn(FakeBridge())
    engine.settings = SimpleNamespace(live_disabled_strategies="TREND_BREAKOUT_D1")
    with pytest.raises(RuntimeError):
        run(engine.start(["TREND_BREAKOUT_D1"], ["EURUSD"]))
    assert engine._active_strategies == {}


def test_paper_refuses_an_entry_near_a_closure_or_a_release():
    from paper_trading.paper_monitor import _ftmo_entry_block

    tuesday = datetime(2026, 11, 3, 12, 0, tzinfo=timezone.utc)
    friday_evening = datetime(2026, 11, 6, 20, 30, tzinfo=timezone.utc)  # 22:30 on the server clock
    news = {"title": "CPI", "country": "USD", "date": "2026-11-03T12:10:00+00:00"}
    assert _ftmo_entry_block("EURUSD", [], tuesday) is None
    assert _ftmo_entry_block("EURGBP", [news], tuesday) is None
    assert "CPI" in _ftmo_entry_block("EURUSD", [news], tuesday)
    assert _ftmo_entry_block("EURUSD", [], friday_evening)
    assert _ftmo_entry_block("BTCUSD", [], friday_evening) is None


@pytest.mark.parametrize("deals, equity, allowed", [
    ([], 10_000.0, True),
    ([{"profit": -300.0, "swap": -10.0, "commission": -5.0}], 9_685.0, True),
    ([{"profit": -390.0, "swap": -10.0, "commission": -5.0}], 9_595.0, False),  # 405 lost: past 80 % of the 500 limit
    ([], 9_590.0, False),  # floating loss alone
])
def test_d1_engine_applies_the_same_limits(monkeypatch, deals, equity, allowed):
    import d1_signal_engine as d1

    now = int(server_time(datetime.now(timezone.utc)).replace(tzinfo=timezone.utc).timestamp())
    balance = 10_000.0 + sum(d["profit"] + d["swap"] + d["commission"] for d in deals)

    async def post(session, path, payload, **kwargs):
        return {"success": True, "deals": [{**d, "time": now} for d in deals]}

    async def get(session, path, **params):
        return {"balance": balance, "equity": equity}

    monkeypatch.setattr(d1, "_post", post)
    monkeypatch.setattr(d1, "_get", get)
    monkeypatch.setattr(d1, "get_settings", settings)
    assert run(d1.check_ftmo_daily_dd(None, d1.DailyState())) is allowed


def test_d1_engine_blocks_when_the_account_cannot_be_read(monkeypatch):
    import d1_signal_engine as d1

    async def nothing(*args, **kwargs):
        return None

    monkeypatch.setattr(d1, "_post", nothing)
    monkeypatch.setattr(d1, "_get", nothing)
    assert run(d1.check_ftmo_daily_dd(None, d1.DailyState())) is False
