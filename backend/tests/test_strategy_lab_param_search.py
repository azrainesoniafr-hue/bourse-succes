"""strategy_lab/param_search.py: plateau choice, walk-forward without look-ahead, every rejection rule, the final
period used once, trials counted, and the cut loader that keeps the final period out of the search."""
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from strategies.strategy_factory import StrategyFactory
from strategy_lab import ingest, param_search as ps, registry
from strategy_validation.data_loader import CSVDataLoader, ShuffledLoader
from strategy_validation.validator import N_VALIDATION_TRIALS, StrategyValidator, validation_trials

README = Path(ingest.__file__).resolve().parents[1] / "strategies_incoming" / "README.md"
SHEET = json.loads(re.search(r"```json\n(.*?)\n```", README.read_text(encoding="utf-8"), re.S).group(1))
MARKETS = SHEET["markets"]   # EURUSD, GBPUSD; settings: trend_n 20..100 x target_atr 1..3 = 25


def _synthetic(edge, per_month=12, sd=1.0, extra_cost=0.05, seed=1, end=ps.HOLDOUT_START):
    """Trades of every setting and market from 2020: edge(setting, symbol, times) % a trade, plus noise."""
    rng = np.random.default_rng(seed)
    start = pd.Timestamp("2020-01-01", tz="UTC")
    n = int(per_month * (end - start).days / 30.44)
    rows = []
    for setting in ps.settings(SHEET):
        for symbol in MARKETS:
            times = start + pd.to_timedelta(np.sort(rng.uniform(0, (end - start).total_seconds(), n)), unit="s")
            ret = edge(setting, symbol, times) + rng.normal(0, sd, n)
            rows += [[ps.key(setting), symbol, t, t + pd.Timedelta(hours=2), r, r - extra_cost]
                     for t, r in zip(times, ret)]
    df = pd.DataFrame(rows, columns=ps.COLUMNS)
    return df


def _judge(trades, prior=N_VALIDATION_TRIALS, family=()):
    return ps.judge(trades, SHEET, prior, family)


def _reasons(verdict):
    return " | ".join(verdict["reasons"])


def test_a_steady_edge_on_two_markets_passes_every_rule():
    verdict = _judge(_synthetic(lambda s, sym, t: 0.5))
    assert verdict["reasons"] == [], _reasons(verdict)
    assert len(verdict["windows"]) == 7 and all(w["trades"] >= ps.MIN_TRADES for w in verdict["windows"])
    assert verdict["trials"] == 25 * 2 and verdict["total_trials"] == N_VALIDATION_TRIALS + 50
    assert verdict["plateau"] and set(verdict["p_values"]) == {ps.key(s) for s in ps.settings(SHEET)}
    assert verdict["cpcv"]["profitable"] == 5 and verdict["cpcv"]["embargo_hours"] == 2.0


@pytest.mark.parametrize("edge, kwargs, why", [
    (lambda s, sym, t: 0.5 if sym == "EURUSD" else -0.5, {}, "profitable on 1 market"),
    (lambda s, sym, t: np.where(t.year == 2024, 1.5, -0.1), {}, "profitable in 1 year"),
    (lambda s, sym, t: 0.5, {"extra_cost": 0.6}, "with costs x1.5"),
    (lambda s, sym, t: 0.5, {"per_month": 2}, "test window"),
    (lambda s, sym, t: 0.12, {}, "Deflated Sharpe"),
    (lambda s, sym, t: np.full(len(t), -0.3), {}, "test record"),
])
def test_each_rule_rejects_on_its_own(edge, kwargs, why):
    assert why in _reasons(_judge(_synthetic(edge, **kwargs)))


def test_a_setting_chosen_on_half_the_weeks_that_loses_on_the_other_half_is_refused():
    weeks = pd.date_range("2021-01-04", periods=64, freq="W-MON", tz="UTC")
    r = np.random.default_rng(5).normal(0, 1, 64)
    r -= r.mean()   # b mirrors a and both sum to 0: whichever wins one half loses the other
    trades = pd.DataFrame([[c, "EURUSD", t, t, s * x, s * x] for c, s in (("a", 1), ("b", -1)) for t, x in zip(weeks, r)],
                          columns=ps.COLUMNS)
    got = ps.pbo(trades, ["a", "b", "never_traded"])
    assert got["trials"] == 3 and got["best_loses_out_of_sample"] == 1.0
    assert "loses on the other half in 100%" in ps.overfit_reason(got, 3)
    assert ps.pbo(trades[trades["config"] == "a"], ["a"])["pbo"] is None             # one setting: nothing chosen
    assert ps.overfit_reason(ps.pbo(trades.iloc[:0], ["a", "b"]), 2) is None
    # a steady edge shared by every setting passes, whatever its PBO (a coin toss among equal settings)
    steady = _judge(_synthetic(lambda s, sym, t: 0.5))["oos"]
    assert steady["best_loses_out_of_sample"] == 0.0 and steady["pbo"] is not None
    assert "loses on the other half" in _reasons(_judge(_synthetic(lambda s, sym, t: -0.05)))


def _cpcv_frame(edge_a):
    """Settings a and b, one 1-hour trade a day from 2020 to HOLDOUT_START; a earns edge_a(block), b the opposite."""
    start = pd.Timestamp("2020-01-01", tz="UTC")
    days = pd.date_range(start, ps.HOLDOUT_START - pd.Timedelta(days=1), freq="D")
    block = np.minimum(((days - start) / (ps.HOLDOUT_START - start) * ps.CPCV_GROUPS).astype(int), ps.CPCV_GROUPS - 1)
    rows = [[c, "EURUSD", t, t + pd.Timedelta(hours=1), s * edge_a(g), 0.0]
            for c, s in (("a", 1), ("b", -1)) for t, g in zip(days, block)]
    return pd.DataFrame(rows, columns=ps.COLUMNS), start


def _best_on(frame):
    def pick(train):
        means = frame[train(frame)].groupby("config")["ret"].mean()
        return frame[frame["config"] == means.idxmax()]
    return pick


def test_cpcv_purges_and_embargoes_around_every_test_block_and_builds_five_full_paths():
    frame, start = _cpcv_frame(lambda g: 0.5)
    kept = []
    got = ps.cpcv(lambda train: kept.append(train(frame)) or frame[frame["config"] == "a"], start, pd.Timedelta(days=3))
    assert len(kept) == 15 and len(got["paths"]) == 5 and got["profitable"] == 5 and got["embargo_hours"] == 72
    assert all(n == (frame["config"] == "a").sum() for n, _ in got["paths"])   # every block once in every path
    edges = pd.to_datetime(np.linspace(start.value, ps.HOLDOUT_START.value, 7).astype("int64"), utc=True)
    embargo = pd.Timedelta(days=3)
    # test blocks 0 and 1: everything before the end of block 1 and 3 days more is out of training
    assert (~kept[0]).sum() == (frame["entry"] < edges[2] + embargo).sum()
    # test blocks 2 and 3 (10th split): only trades ending before block 2 or starting 3 days after block 3 train
    train = frame[kept[9]]
    assert ((train["exit"] < edges[2]) | (train["entry"] >= edges[4] + embargo)).all()
    assert len(train) == ((frame["exit"] < edges[2]) | (frame["entry"] >= edges[4] + embargo)).sum()
    assert ps.cpcv_reason(got) is None


def test_cpcv_refuses_a_choice_that_only_fits_its_training_blocks():
    frame, start = _cpcv_frame(lambda g: 1.0 if g < 3 else -1.0)   # a wins early and loses late, b the reverse
    got = ps.cpcv(_best_on(frame), start, pd.Timedelta(hours=1))
    assert got["profitable"] < 5 and "CPCV" in ps.cpcv_reason(got)
    steady = ps.cpcv(_best_on(_cpcv_frame(lambda g: 0.5)[0]), start, pd.Timedelta(hours=1))
    assert steady["profitable"] == 5 and all(m == 0.5 for _, m in steady["paths"])


def test_a_lone_peak_is_never_chosen_and_the_sheet_setting_stays():
    peak = {"target_atr": 1.5, "trend_n": 40.0}
    verdict = _judge(_synthetic(lambda s, sym, t: 2.0 if s == peak else -0.2))
    assert not verdict["plateau"] and verdict["kept_default"] and verdict["final"] == ps.key(ps.defaults(SHEET))
    assert all(w["own"] for w in verdict["windows"])
    assert "no setting on a plateau" in _reasons(verdict)


def test_benjamini_hochberg_counts_the_pairs_best_per_symbol_picks_from():
    trades = _synthetic(lambda s, sym, t: 0.5)
    assert "Benjamini-Hochberg" not in _reasons(_judge(trades, family=[0.5] * 100))
    assert "Benjamini-Hochberg" in _reasons(_judge(trades, family=[0.5] * 20_000))


def test_a_window_choice_never_reads_its_test_months():
    trades = _synthetic(lambda s, sym, t: 0.3 + 0.01 * s["trend_n"] / 20)
    near = {ps.key(s): ps.neighbours(s, SHEET) for s in ps.settings(SHEET)}
    default = ps.key(ps.defaults(SHEET))
    start = trades["entry"].min()
    _, windows = ps.walk_forward(trades, near, default, start)
    tampered = trades.copy()
    for w in windows:   # make another setting wildly better in every test window only
        inside = (tampered["entry"] >= pd.Timestamp(w["test_start"], tz="UTC")) & \
                 (tampered["entry"] < pd.Timestamp(w["test_end"], tz="UTC"))
        tampered.loc[inside & (tampered["config"] == "target_atr=1,trend_n=20"), "ret"] += 100
    _, again = ps.walk_forward(tampered, near, default, start)
    assert [w["setting"] for w in again] == [w["setting"] for w in windows]


# ── run: the validator replaced by synthetic trades ───────────────────────────

@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "REGISTRY_DIR", tmp_path / "registry")
    monkeypatch.setattr(ps, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(registry, "TUNE_DIR", tmp_path / "tune")   # the running tuning adds trials meanwhile
    before = set(StrategyFactory._strategy_registry)
    state = {"edge": 0.5, "calls": 0, "holdout_calls": 0}
    rng = np.random.default_rng(4)

    def fake_trades(validator, name, symbol, start=None):
        state["calls"] += 1
        begin = start or pd.Timestamp("2020-01-01", tz="UTC")
        end = ps.HOLDOUT_END if start else ps.HOLDOUT_START
        if start:
            state["holdout_calls"] += 1
        n = int(12 * (end - begin).days / 30.44)
        times = begin + pd.to_timedelta(np.sort(rng.uniform(0, (end - begin).total_seconds(), n)), unit="s")
        ret = state["edge"] + rng.normal(0, 1.0, n)
        return [{"entry_time": t, "exit_time": t + pd.Timedelta(hours=2), "return_pct": r, "pnl": r * 100,
                 "lot_size": 0.01, "entry_price": 1.1} for t, r in zip(times, ret)]

    monkeypatch.setattr(ps, "_trades", fake_trades)
    monkeypatch.setattr(StrategyValidator, "validate",
                        lambda self, name, symbol, progress_callback=None: {"tests": {"random_entries_p_value": 0.01}})
    yield state
    for name in set(StrategyFactory._strategy_registry) - before:
        StrategyFactory._strategy_registry.pop(name)
        StrategyFactory._RUNTIME_SPECS.pop(name, None)
        StrategyFactory._STRATEGY_INDICATOR_MAP.pop(name, None)


def test_a_validated_strategy_used_the_final_period_once_and_a_new_version_cannot_reuse_it(lab):
    base = validation_trials()   # research and tonight's pairs: this test's registry starts empty
    registry.submit(SHEET, "candidate", "imported for the test")
    details = ps.run("ASIA_RANGE_BREAK")
    record = registry.load("ASIA_RANGE_BREAK")
    assert record["status"] == "validated", record["history"][-1]["reason"]
    assert details["holdout"]["trades"] >= ps.MIN_TRADES and lab["holdout_calls"] == len(MARKETS)
    assert details["trials"] == 50 and registry.trials_total([record]) == 50 and ps.holdout_seen(record) == 1
    assert details["total_trials"] == base + 50
    assert len(list((ps.RUNS_DIR / "ASIA_RANGE_BREAK" / "v1").glob("*.json"))) == 50

    calls = lab["calls"]
    ps.collect(record)   # resumes from the saved trades: nothing simulated again
    assert lab["calls"] == calls
    with pytest.raises(ValueError, match="only a candidate"):
        ps.run("ASIA_RANGE_BREAK")

    registry.record_verdict("ASIA_RANGE_BREAK", "drift", "rejected to test a second version", status="rejected")
    registry.submit({**SHEET, "idea": SHEET["idea"] + " Second version."}, "candidate", "a second version")
    details = ps.run("ASIA_RANGE_BREAK")
    record = registry.load("ASIA_RANGE_BREAK")
    assert record["status"] == "rejected" and "already used by version 1" in record["history"][-1]["reason"]
    assert details["total_trials"] == base + 100   # the first run's 50 trials count too
    assert lab["holdout_calls"] == len(MARKETS) and registry.trials_total([record]) == 100


def test_a_rejected_strategy_leaves_the_final_period_unused(lab):
    lab["edge"] = -0.2
    registry.submit(SHEET, "candidate", "imported for the test")
    details = ps.run("ASIA_RANGE_BREAK")
    record = registry.load("ASIA_RANGE_BREAK")
    assert record["status"] == "rejected" and "holdout" not in details and lab["holdout_calls"] == 0
    assert ps.holdout_seen(record) is None and len(ps.lab_p_values([record])) == 25


def test_the_cut_loader_never_hands_out_the_final_period(monkeypatch):
    idx = pd.date_range("2025-10-01", "2025-11-20", freq="1min", tz="UTC")
    idx = idx[idx.day_of_week < 5]
    close = 1.1 + np.cumsum(np.random.default_rng(2).normal(0, 1e-4, len(idx)))
    m1 = pd.DataFrame({"open": close, "high": close + 1e-4, "low": close - 1e-4, "close": close, "volume": 1.0},
                      index=idx)
    monkeypatch.setattr(CSVDataLoader, "_cache", {})
    monkeypatch.setattr(CSVDataLoader, "_m1_arrays", {})
    monkeypatch.setattr(CSVDataLoader, "_load_m1", lambda self, symbol: m1)
    cut = ps.CutLoader(ps.HOLDOUT_START)
    assert cut.load("EURUSD", "M15").index.max() < ps.HOLDOUT_START
    assert CSVDataLoader().load("EURUSD", "M15").index.max() >= ps.HOLDOUT_START   # shared cache left whole
    shuffled = ShuffledLoader(cut, "EURUSD", pd.Timestamp("2025-10-01", tz="UTC"), seed=11)
    assert shuffled._fine.index.max() < ps.HOLDOUT_START
    highs, _ = cut.m1_extremes("EURUSD", pd.Timestamp("2025-11-01", tz="UTC"), ps.HOLDOUT_END)
    assert len(highs) == ((idx >= pd.Timestamp("2025-11-01", tz="UTC")) & (idx < ps.HOLDOUT_START)).sum()
