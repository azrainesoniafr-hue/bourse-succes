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
