"""Checks of research/optimizer/PLAN.md, run before any result is read."""
import json

import numpy as np
import pandas as pd
import pytest

from strategy_validation import optimizer as opt

COST = 0.00003   # price per side
D = 0.002        # stop distance


def _bars(close, start="2020-01-01"):
    idx = pd.date_range(start, periods=len(close), freq="15min", tz="UTC")
    o = np.r_[close[0], close[:-1]]
    return pd.DataFrame({"open": o, "high": np.maximum(o, close) + 1e-5, "low": np.minimum(o, close) - 1e-5,
                         "close": close}, index=idx)


def _trades(df, at, side, stop_dist=D, target_r=2.0, held=20):
    out = []
    for i, d in zip(at, side):
        entry = float(df["open"].iloc[i + 1]) + d * COST   # as validator._simulate
        out.append({"entry_time": df.index[i], "exit_time": df.index[min(i + held, len(df) - 1)],
                    "direction": "buy" if d > 0 else "sell", "entry_price": entry,
                    "initial_stop": entry - d * stop_dist, "take_profit": entry + d * target_r * stop_dist})
    return out


def _prepare(df, trades, comm=0.0):
    return opt.prepare(trades, df, COST, lambda price: comm)


def test_own_setting_replays_as_the_validator_replay():
    from strategy_validation.validator import _replay

    rng = np.random.default_rng(1)
    df = _bars(1.1 + np.cumsum(rng.normal(0, 0.0003, 20_000)))
    at = np.arange(100, 19_000, 60)
    trades = _trades(df, at, rng.choice([1, -1], len(at)), held=40)
    m, s = _prepare(df, trades)
    r, exit_bar = opt.replay(opt.OWN, m, s)
    entry = np.array([t["entry_price"] for t in trades])
    stop_frac = np.abs(entry - np.array([t["initial_stop"] for t in trades])) / entry
    target_frac = np.abs(np.array([t["take_profit"] for t in trades]) - entry) / entry
    ref = _replay(m.o, m.h, m.l, m.c, m.unusable, s.f, s.d, stop_frac, target_frac, m.cap, COST)
    assert (exit_bar >= 0).all() and m.cap == 40
    assert r == pytest.approx(ref, abs=1e-9)


def test_a_limit_fills_only_when_the_price_trades_through_it_within_its_four_bars():
    df = _bars(np.full(400, 1.1))
    limit = {**opt.OWN, "entry": "limit_0.25"}
    ref = 1.1 + COST
    price = ref - 0.25 * D   # 0.25 of the stop distance better than the market fill

    def run(side=1, lows=None, highs=None):
        d = df.copy()
        for k, v in (lows or {}).items():
            d.iloc[k, d.columns.get_loc("low")] = v
        for k, v in (highs or {}).items():
            d.iloc[k, d.columns.get_loc("high")] = v
        m, s = _prepare(d, _trades(d, [100], [side]))
        r, e = opt.replay(limit, m, s)
        return float(r[0]), int(e[0])

    assert run(lows={101: price - COST}) == (0.0, -1)                    # touched, not traded through by the costs
    r, e = run(lows={102: price - 2 * COST - 1e-6})                      # through on its second bar: filled there
    fill = price + COST
    assert e >= 102 and r == pytest.approx((1.1 - fill - COST) / (fill - (ref - D)))
    assert run(lows={105: price - 0.001})[1] == -1                       # its fifth bar: the order is gone
    assert run(lows={102: price - 0.001}, highs={101: ref + 2 * D + 1e-4})[1] == -1   # target traded first: cancelled
    sell_price = (1.1 - COST) + 0.25 * D
    assert run(side=-1, highs={101: sell_price + 2 * COST + 1e-6})[1] >= 101   # a sell limit, mirrored


def test_breakeven_and_trailing_move_the_stop_only_after_1r_and_never_back():
    p = 1.1 + COST   # the buy's fill
    close = np.full(300, p - 0.0024)
    close[:101] = 1.1
    df = _bars(close)
    rows = {101: (1.1, p + 0.0018, 1.1 - 1e-5, p + 0.0018),          # 0.9 R
            102: (p + 0.0018, p + 0.0026, p - 0.0001, p + 0.0020),   # 1.3 R, and dips under the entry
            103: (p + 0.0020, p + 0.0021, p - 0.0024, p - 0.0024)}   # falls to -1.2 R
    for k, row in rows.items():
        df.iloc[k, :4] = row
    m, s = _prepare(df, _trades(df, [100], [1], target_r=3.0))
    out = {g: opt.replay({**opt.OWN, "mgmt": g}, m, s) for g in opt.MANAGEMENT}
    assert out["none"][0][0] == pytest.approx((-D - COST) / D)            # its stop, at -1 R
    assert out["breakeven_1r"][0][0] == pytest.approx(-COST / D)          # moved at 1 R, not on bar 102's dip
    assert out["trail_1r"][0][0] == pytest.approx((0.0006 - COST) / D)    # 1 R behind the 1.3 R high
    assert out["none"][1][0] == out["breakeven_1r"][1][0] == 103


def _noise(years=4.5, seed=2, every=100):
    rng = np.random.default_rng(seed)
    df = _bars(1.1 + np.cumsum(rng.normal(0, 0.0003, int(years * 365 * 96))))
    at = np.arange(200, len(df) - 300, every)
    return df, _trades(df, at, rng.choice([1, -1], len(at)), held=200)


def test_random_entries_on_a_random_walk_lose_about_their_costs():
    df, trades = _noise(years=4)
    m, s = _prepare(df, trades, comm=0.00002)
    r, exit_bar = opt.replay(opt.OWN, m, s)
    taken = exit_bar >= 0
    assert taken.sum() > 1000
    assert r[taken].mean() == pytest.approx(-(2 * COST + 0.00002) / D, abs=0.12)


def test_a_window_choice_never_reads_bars_after_its_training_window():
    df, trades = _noise()
    first = opt.optimise(*_prepare(df, trades), placebo=False)
    t0 = pd.Timestamp(first["segments"][0]["test_start"], tz="UTC")
    later = df.index >= t0
    changed = df.copy()
    changed.loc[later, ["open", "high", "low", "close"]] += np.linspace(0, 0.05, later.sum())[:, None]
    second = opt.optimise(*_prepare(changed, trades), placebo=False)
    assert second["segments"][0]["setting"] == first["segments"][0]["setting"]


def test_noise_keeps_the_strategy_own_setting_and_says_why():
    df, trades = _noise()
    out = opt.optimise(*_prepare(df, trades))
    assert out["verdict"] == "keep" and out["reasons"]
    assert len(out["segments"]) >= 4 and out["settings_evaluated"] <= 300
    assert set(out["axis_response"]) == {"stop", "target", "mgmt", "entry"}
    json.dumps(out, allow_nan=False)   # stored as is in MongoDB and served by the API, whose JSON refuses NaN


def test_a_planted_better_target_is_found_out_of_sample():
    # Every signal climbs to +1.6 R then falls to -3 R: the strategy's 3 R target always loses, 1 R always wins.
    rng = np.random.default_rng(3)
    steps = rng.normal(0, 0.00002, int(4.5 * 365 * 96))
    at = np.arange(200, len(steps) - 50, 100)
    for i in at:
        steps[i + 1:i + 11] = 1.6 * D / 10
        steps[i + 11:i + 21] = -4.6 * D / 10
    df = _bars(1.1 + np.cumsum(steps))
    out = opt.optimise(*_prepare(df, _trades(df, at, np.ones(len(at), int), target_r=3.0, held=25)))
    assert out["verdict"] == "candidate", out["reasons"]
    assert out["last_setting"] == "market / stop x1.0 / target 1.0 R / none"
    assert out["own_mean_r"] < -0.9 and out["optimised_mean_r"] > 0.9
    assert out["selection_transfer_rho"] > 0.5 and out["placebo_p"] < 0.05


def test_benjamini_hochberg_keeps_only_what_survives_the_false_discovery_rate():
    assert opt.benjamini_hochberg([0.001, 0.2, 0.012, 0.9], q=0.10) == [True, False, True, False]
    assert opt.benjamini_hochberg([0.04] * 20 + [0.5] * 380) == [False] * 400
    assert opt.benjamini_hochberg([]) == []
