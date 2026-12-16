"""strategy_lab/tune.py: the parameter table applies to the files, variants never touch the originals, the search
climbs to a plateau, a better setting becomes a CHALOM copy the nightly validation runs, and the file's own setting
or a rejection leave no copy."""
import hashlib
import sys

import numpy as np
import pandas as pd
import pytest

from strategies.strategy_factory import StrategyFactory
from strategy_lab import param_search as ps, registry, tune
from strategy_validation import best_per_symbol, validation_engine
from strategy_validation.validator import StrategyValidator


def test_every_table_parameter_applies_to_its_file():
    assert {name: tune.check(name) for name in tune.table() if tune.check(name)} == {}


def test_a_variant_never_touches_the_original():
    path = tune.source("RSI")
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    original = StrategyFactory._strategy_registry["RSI"]
    setting = {**tune.own_setting("RSI"), "oversold": 20.0, "session_start": 10.0}
    name = tune.variant("RSI", setting)
    try:
        assert name.startswith("RSI__") and StrategyFactory._strategy_registry["RSI"] is original
        assert original.OVERSOLD == 30 and StrategyFactory._strategy_registry[name].OVERSOLD == 20
        assert "if not (10 <= hour" in tune.patch("RSI", setting)
        assert hashlib.sha256(path.read_bytes()).hexdigest() == before
        assert StrategyFactory.base_name(name) == "RSI"
        same = lambda spec: {k: v for k, v in spec.items() if k != "name"}   # noqa: E731
        assert same(StrategyFactory.get_runtime_spec(name)) == same(StrategyFactory.get_runtime_spec("RSI"))
        assert StrategyFactory.get_runtime_spec("RSI")["timeframes"]   # RSI reads H4: the variant gets it too
    finally:
        StrategyFactory._strategy_registry.pop(name, None)


def test_the_search_climbs_to_a_plateau_and_not_to_a_lone_peak():
    ax = {"a": [1.0, 2.0, 3.0, 4.0, 5.0], "b": [1.0, 2.0, 3.0]}
    rng = np.random.default_rng(0)

    def evaluate_with(edge):
        def evaluate(s):
            return pd.DataFrame({"ret": edge(s) + rng.normal(0, 0.01, 200)})
        return evaluate

    plateau = evaluate_with(lambda s: 0.5 if s["a"] >= 4 else 0.0)
    assert tune.descend(plateau, ax, {"a": 1.0, "b": 2.0}, lambda df: pd.Series(True, index=df.index))["a"] >= 4
    peak = evaluate_with(lambda s: 3.0 if s["a"] == 2 else 0.0)   # one value only: its neighbours drag it down
    smoothed = tune.descend(peak, ax, {"a": 4.0, "b": 2.0}, lambda df: pd.Series(True, index=df.index))
    assert smoothed["a"] in (1.0, 2.0, 3.0)   # moves toward it only as far as the smoothed scores say


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "REGISTRY_DIR", tmp_path / "registry")
    monkeypatch.setattr(registry, "TUNE_DIR", tmp_path / "tune")
    monkeypatch.setattr(tune, "STORE_DIR", tmp_path / "tune")
    monkeypatch.setattr(tune, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(tune, "IMPL_DIR", tmp_path / "impl")
    (tmp_path / "impl").mkdir()
    monkeypatch.setattr(StrategyValidator, "validate",
                        lambda self, name, symbol, progress_callback=None: {"tests": {"random_entries_p_value": 0.01}})
    settings, state = {}, {"edge": lambda s: 0.5 if s["oversold"] <= 25 else -0.2, "cost": 0.05}
    real_variant = tune.variant

    def variant(name, setting):
        v = real_variant(name, setting)
        settings[v] = dict(setting)
        return v

    rng = np.random.default_rng(3)

    def fake_trades(validator, name, symbol, start=None):
        begin = start or pd.Timestamp("2020-01-01", tz="UTC")
        end = ps.HOLDOUT_END if start else ps.HOLDOUT_START
        n = int(12 * (end - begin).days / 30.44)
        times = begin + pd.to_timedelta(np.sort(rng.uniform(0, (end - begin).total_seconds(), n)), unit="s")
        ret = state["edge"](settings[name]) + rng.normal(0, 1.0, n)
        return [{"entry_time": t, "exit_time": t + pd.Timedelta(hours=2), "return_pct": r,
                 "pnl": r * 100 - state["cost"] * 100 * 2, "lot_size": 0.0, "entry_price": 1.1}
                for t, r in zip(times, ret)]

    monkeypatch.setattr(tune, "variant", variant)
    monkeypatch.setattr(ps, "_trades", fake_trades)
    settings["RSI"] = tune.own_setting("RSI")
    before = set(StrategyFactory._strategy_registry)
    tune._frames.clear()
    yield state, tmp_path
    for name in set(StrategyFactory._strategy_registry) - before:
        StrategyFactory._strategy_registry.pop(name)
    for mod in [m for m in sys.modules if "_chalom_" in m or "._tune_" in m]:
        sys.modules.pop(mod)
    tune._frames.clear()


def test_a_better_setting_becomes_a_chalom_copy_that_the_nightly_validation_runs(lab):
    state, tmp = lab
    entry = tune.run_unit("RSI", "EURUSD", [])
    assert entry["status"] == "copied", entry["reason"]
    assert entry["copy"] == "RSI_CHALOM_EURUSD" and "oversold=20" in entry["setting"] or "oversold=25" in entry["setting"]
    copy_file = tmp / "impl" / "rsi_chalom_eurusd.py"
    text = copy_file.read_text(encoding="utf-8")
    assert text.startswith("# CHALOM copy of rsi_strategy.py") and '@StrategyFactory.register("RSI_CHALOM_EURUSD")' in text
    assert StrategyFactory.create("RSI_CHALOM_EURUSD", "EURUSD", 15) is not None
    assert StrategyFactory._strategy_registry["RSI_CHALOM_EURUSD"].OVERSOLD in (20, 25)
    assert StrategyFactory.base_name("RSI_CHALOM_EURUSD") == "RSI"
    assert ("RSI_CHALOM_EURUSD", "EURUSD") in validation_engine.chalom_pairs()
    assert "RSI_CHALOM_EURUSD" not in best_per_symbol.live_available_strategies("RSI")   # live-disabled like RSI
    assert entry["details"]["holdout"]["trades"] >= tune.HOLDOUT_MIN_TRADES and tune.done("RSI", "EURUSD")
    assert entry["details"]["cpcv"]["profitable"] == len(entry["details"]["cpcv"]["paths"]) == 5
    assert registry.trials_total() == entry["trials"] > 10
    assert tune.run_unit("RSI", "EURUSD", []) == entry   # done once: never searched again


def test_the_files_own_setting_stays_without_a_copy(lab):
    state, tmp = lab
    state["edge"] = lambda s: 0.3
    entry = tune.run_unit("RSI", "GBPUSD", [])
    assert entry["status"] == "kept" and entry["copy"] is None and entry["setting"] == entry["own"]
    assert not list((tmp / "impl").glob("*.py")) and registry.trials_total() == entry["trials"]


def test_a_rejected_search_leaves_the_final_period_unused(lab):
    state, tmp = lab
    state["cost"] = 2.0   # every trade loses with costs x1.5
    entry = tune.run_unit("RSI", "USDJPY", [])
    assert entry["status"] == "rejected" and "costs x1.5" in entry["reason"]
    assert "holdout" not in entry["details"] and not list((tmp / "impl").glob("*.py"))


def test_each_symbol_is_searched_on_its_own_markets_hours_and_pips(lab):
    state, tmp = lab
    # US500 opens in New York, 6 hours after London: RSI's hours move with it; EURUSD keeps the table's grid
    own, table = tune.own_setting("RSI"), {k: spec["values"] for k, spec in tune.params("RSI")}
    eur, us = tune.axes("RSI", "EURUSD"), tune.axes("RSI", "US500.cash")
    assert eur == tune.axes("RSI")
    assert us["session_start"] == sorted({float(v + 6) for v in table["session_start"]} | {own["session_start"]})
    assert us["session_end"] == sorted({float(min(v + 6, 24)) for v in table["session_end"]} | {own["session_end"]})
    assert us["oversold"] == eur["oversold"]   # not an hour
    # Tokyo: a range that would begin the day before moves nothing; a start clipped at midnight keeps its others
    assert tune.market_values("ASIAN_RANGE_BREAKOUT", "USDJPY") == {}
    assert tune.market_values("RSI", "USDJPY")["session_start"][0] == 0
    # pips written for EURUSD, scaled by the symbol's volatility, whole numbers
    scale = tune.markets()["pip_scale"]["US500.cash"]
    assert tune.market_values("CHOON_SCALP", "US500.cash")["sl_pips"][0] == round(6 * scale) > 6

    # verdicts on the table's grid (no digest): they stand where the grid did not move, the rest is searched again
    for symbol in ("EURUSD", "US500.cash"):
        tune._save("RSI", symbol, {"status": "kept", "reason": "the table's grid", "at": "2026-12-03"}, 3)
    assert tune.done("RSI", "EURUSD") and not tune.done("RSI", "US500.cash")
    state["edge"] = lambda s: 0.3
    entry = tune.run_unit("RSI", "US500.cash", [])
    assert entry["axes"] == tune.axes_digest("RSI", "US500.cash") and tune.done("RSI", "US500.cash")
    assert registry.trials_total() == 3 + 3 + entry["trials"]   # the first search's trials stay counted
