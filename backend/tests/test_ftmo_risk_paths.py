import numpy as np

from optimization.monte_carlo import ftmo_risk_paths


def test_every_trade_wins_reaches_the_target_without_drawdown():
    res = ftmo_risk_paths([[1.0]] * 40, n_paths=200, target_pct=10.0)
    assert res["p_target"] == 1.0 and res["p_breach"] == 0.0 and res["max_dd_pct"]["p99"] == 0.0


def test_losses_switch_to_half_risk_and_end_at_the_total_limit():
    res = ftmo_risk_paths([[-1.0]] * 40, n_paths=50)
    # 1 % first, then 0.5 % of the balance: 0.99 * 0.995 ** 20 = 0.8956 is the first balance under 0.90
    assert res["p_total_limit"] == 1.0 and res["p_daily_limit"] == 0.0
    assert abs(res["max_dd_pct"]["p50"] - (1 - 0.99 * 0.995 ** 20) * 100) < 0.01
    assert res["loss_from_start_pct"] == res["max_dd_pct"]   # the peak is the start


def test_loss_counts_from_the_start_as_ftmo_does_not_from_the_peak():
    # +2 % then -1 % (risk on min(balance, capital)) each day: 1 % below the peak, never below the start
    res = ftmo_risk_paths([[2.0, -1.0]] * 40, n_paths=100, target_pct=10.0)
    assert res["max_dd_pct"]["p99"] == 1.0 and res["loss_from_start_pct"]["p99"] == 0.0


def test_one_gap_day_breaks_the_daily_limit_and_the_kill_switch_stops_the_day():
    gap = ftmo_risk_paths([[-6.0, 1.0]] * 30, n_paths=50)
    assert gap["p_daily_limit"] == 1.0
    # 3 %, then 3 x 0.5 % of 0.97 = 1.455 %: 4.455 % is past the 4 % kill switch, the third loss is not taken
    stopped = ftmo_risk_paths([[-3.0, -3.0, -3.0]] * 30, n_paths=50, horizon_days=1)
    assert stopped["p_daily_limit"] == 0.0 and abs(stopped["max_dd_pct"]["p50"] - 4.455) < 0.01


def test_percentiles_are_ordered_and_reproducible():
    days = [list(np.random.default_rng(i).normal(0.02, 1.0, 2)) for i in range(300)]
    a, b = ftmo_risk_paths(days, n_paths=2000, seed=3), ftmo_risk_paths(days, n_paths=2000, seed=3)
    assert a == b
    dd = a["max_dd_pct"]
    assert 0 < dd["p50"] <= dd["p95"] <= dd["p99"]
    assert ftmo_risk_paths(days[:10])["paths"] == 0


def test_validator_feeds_r_at_the_first_stop_by_ftmo_day(monkeypatch):
    import pandas as pd
    import strategy_validation.validator as v

    seen = {}
    monkeypatch.setattr(v, "ftmo_risk_paths", lambda day_r, **kw: seen.update(day_r=day_r, **kw) or {"p_breach": 0.0})
    spec = v._SYMBOL_SPECS["EURUSD"]
    risk = 10 * spec["pip_val"] * 0.5   # 10 pips at 0.5 lot

    def trade(server_time, r, stop=10):
        return {"exit_time": pd.Timestamp(server_time, tz="UTC"), "entry_price": 1.1, "stop_loss": 1.1,   # at break-even
                "initial_stop": 1.1 - stop * spec["pip"], "lot_size": 0.5, "pnl": r * risk}

    trades = [trade("2024-03-05 00:30", 2.0), trade("2024-03-04 12:00", -1.0), trade("2024-03-05 01:30", 0.5),
              trade("2024-03-05 02:00", 9.0, stop=0)]   # no stop: no R, left out
    assert v.StrategyValidator._ftmo_paths(trades, "EURUSD") == {"p_breach": 0.0}
    # 00:30 server is 23:30 the day before on FTMO's clock (CE(S)T = server - 1 h)
    assert [[round(r, 9) for r in day] for day in seen["day_r"]] == [[-1.0, 2.0], [0.5]]
    assert seen["target_pct"] == 10.0 and seen["n_paths"] == v.FTMO_PATHS
    assert (seen["risk_pct"], seen["drawdown_risk_pct"]) == (1.0, 0.5)   # live's 1 %, 0.5 % below the start
    v.StrategyValidator._ftmo_paths(trades, "EURUSD", 0.25)
    assert (seen["risk_pct"], seen["drawdown_risk_pct"]) == (0.25, 0.125)
    assert v.StrategyValidator._ftmo_paths([{"pnl": 1.0}], "EURUSD")["paths"] == 0   # unreadable trade: fails closed
