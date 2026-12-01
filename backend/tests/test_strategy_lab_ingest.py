"""strategy_lab ingest and adapter: refusals, to_clarify, registration, no look-ahead, and the validator trading the
sheet's own stop and target. The README's example sheet is the good sheet, so the documented format stays valid."""
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from strategies.strategy_factory import StrategyFactory
from strategy_lab import adapter, ingest, registry
from strategy_validation.validator import StrategyValidator

README = Path(ingest.__file__).resolve().parents[1] / "strategies_incoming" / "README.md"


def example():
    return json.loads(re.search(r"```json\n(.*?)\n```", README.read_text(encoding="utf-8"), re.S).group(1))


@pytest.fixture
def incoming(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "REGISTRY_DIR", tmp_path / "registry")
    before = set(StrategyFactory._strategy_registry)
    yield tmp_path / "incoming"
    for name in set(StrategyFactory._strategy_registry) - before:
        StrategyFactory._strategy_registry.pop(name)
        StrategyFactory._RUNTIME_SPECS.pop(name, None)
        StrategyFactory._STRATEGY_INDICATOR_MAP.pop(name, None)


def _drop(folder, sheet):
    folder.mkdir(exist_ok=True)
    (folder / "sheet.json").write_text(json.dumps(sheet), encoding="utf-8")


def _bars(n, seed=3):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2024-01-01", periods=n * 2, freq="15min", tz="UTC")
    idx = idx[idx.dayofweek < 5][:n]
    close = 1.10 + np.cumsum(rng.normal(0, 0.0006, n))
    open_ = np.r_[close[0], close[:-1]]
    wick = np.abs(rng.normal(0, 0.0004, n))
    return pd.DataFrame({"open": open_, "high": np.maximum(open_, close) + wick,
                         "low": np.minimum(open_, close) - wick, "close": close, "volume": 100.0}, index=idx)


def test_the_readme_example_is_a_candidate_and_runs_from_the_factory(incoming):
    _drop(incoming, example())
    [report] = ingest.ingest_folder(incoming)
    assert report == {"file": "sheet.json", "outcome": "candidate", "reasons": [], "factory_name": "LAB_ASIA_RANGE_BREAK"}
    assert registry.load("ASIA_RANGE_BREAK")["status"] == "candidate"
    assert StrategyFactory.create("LAB_ASIA_RANGE_BREAK", "EURUSD", 15) is not None
    assert (incoming / "done" / "sheet.json").exists() and not (incoming / "sheet.json").exists()
    with pytest.raises(ValueError, match="grid"):
        ingest.register(example(), {"trend_n": 30})


@pytest.mark.parametrize("edit, why", [
    (lambda s: s["rules"].update(target={"rr": 2.0}), "fixed risk-reward"),
    (lambda s: s["rules"].pop("stop"), "no stop or no target"),
    (lambda s: s["rules"].update(stop={"atr": "atr", "mult": 1.5}), "both in ATR"),
    (lambda s: s["rules"]["series"]["trend"].update(shift=-1), "later bar"),
    (lambda s: s.pop("source"), "source"),
])
def test_fixed_rr_missing_levels_and_later_bars_are_refused(incoming, edit, why):
    sheet = example()
    edit(sheet)
    _drop(incoming, sheet)
    [report] = ingest.ingest_folder(incoming)
    assert report["outcome"] == "refused" and any(why in r for r in report["reasons"]), report
    assert registry.all_records() == [] and "LAB_ASIA_RANGE_BREAK" not in StrategyFactory._strategy_registry
    assert why in (incoming / "refused" / "sheet.json.why.txt").read_text(encoding="utf-8")


@pytest.mark.parametrize("edit, why", [
    (lambda s: s["rules"].update(stop="below the last swing low"), "rules.stop"),
    (lambda s: s["rules"]["open_questions"].append("which session on Fridays?"), "open question"),
    (lambda s: s["rules"]["long"].append(["close", ">", "$fast"]), "$fast is not a declared parameter"),
    (lambda s: s["parameters"].update(spare={"min": 1, "max": 3, "step": 1, "default": 2,
                                             "justification": "kept for later use"}), "never used"),
    (lambda s: s["rules"].pop("max_per_day"), "max_per_day"),
    (lambda s: s.update(markets=["DAX40"]), "no data"),
    (lambda s: s.update(timeframes=["M15"]), "timeframe H4"),
    (lambda s: s["parameters"]["trend_n"].update(min=0.5, max=2.5, step=0.5, default=1.0), "whole values"),
    (lambda s: s["rules"]["series"]["range_hi"].update(start="09:00", end="03:00"), "start before end"),
])
def test_vague_rules_wait_as_to_clarify_and_never_reach_the_factory(incoming, edit, why):
    sheet = example()
    edit(sheet)
    _drop(incoming, sheet)
    [report] = ingest.ingest_folder(incoming)
    assert report["outcome"] == "to_clarify" and any(why in r for r in report["reasons"]), report
    record = registry.load("ASIA_RANGE_BREAK")
    assert record["status"] == "to_clarify" and why in record["history"][-1]["reason"]
    assert report["factory_name"] is None and "LAB_ASIA_RANGE_BREAK" not in StrategyFactory._strategy_registry


def test_series_never_read_a_later_bar():
    rules = adapter.Rules.model_validate(example()["rules"])
    rules.series.update({   # every function, shifted, on higher timeframes
        "rsi_h1": adapter.Series(fn="rsi", n=14, tf="H1"),
        "adx_d1": adapter.Series(fn="adx", n=5, tf="D1"),
        "day_high": adapter.Series(fn="price", of="high", tf="D1"),
        "hi20": adapter.Series(fn="highest", of="high", n=20, shift=2),
        "lo20": adapter.Series(fn="lowest", of="low", n=20, tf="H1"),
        "sma_h4": adapter.Series(fn="sma", of="low", n=10, tf="H4", shift=1),
    })
    params = {"trend_n": 20, "target_atr": 2.0}
    df = _bars(2500)
    full = adapter.series(df, rules, params)
    for i in (100, 777, 1500, 2101, 2499):
        part = adapter.series(df.iloc[:i + 1], rules, params)
        for name in full:
            np.testing.assert_allclose(part[name][-1], full[name][i], equal_nan=True, err_msg=name)
    day = df.index.normalize()
    first = int(np.flatnonzero(day == day[1200])[0])   # first bar of a day: D1 still gives the day before
    assert full["day_high"][first] == df["high"][day == day[first - 1]].max()
    window_open = int(np.flatnonzero((day == day[1200]) & (df.index.hour == 8) & (df.index.minute == 30))[0])
    assert np.isnan(full["range_hi"][window_open])   # the 03:00-09:00 range is not known before 09:00


def test_the_validator_trades_the_sheet_levels_and_both_paths_agree(incoming):
    sheet = example()
    sheet["rules"]["hours"] = [["09:00", "20:00"]]
    name = ingest.register(sheet, {"trend_n": 20})
    assert name.startswith("LAB_ASIA_RANGE_BREAK__")
    df = _bars(2000)
    validator = StrategyValidator()

    context = validator._load_runtime_context(name, "EURUSD")   # loads no file: higher timeframes come from M15

    def run(frame):
        return validator._simulate(strategy=StrategyFactory.create(name, "EURUSD", 15), df_m15=frame,
                                   strategy_name=name, runtime_context=context, symbol="EURUSD")

    strategy = StrategyFactory.create(name, "EURUSD", 15)
    trades = run(df)   # the validator's hook adds the series as columns once
    assert trades
    prepared = strategy.prepare_frame(df)
    for i in [df.index.get_loc(t["entry_time"]) for t in trades] + list(range(400, 2000, 97)):
        signals = []
        for frame in (df, prepared):   # every series recomputed on the slice / read from the columns
            StrategyFactory.reset_strategy_daily_state()   # the daily cap would hold the second call
            s = strategy.analyze(df=frame.iloc[:i + 1])
            signals.append((s.signal, s.stop_loss, s.take_profit))
        assert signals[0] == signals[1], i
    values = adapter.series(df, strategy.RULES, strategy.PARAMS)
    for t in trades:
        i = df.index.get_loc(t["entry_time"])   # the signal bar: stop and target are known at its close
        buy = t["direction"] == "buy"
        assert t["initial_stop"] == values["range_lo" if buy else "range_hi"][i]
        assert t["take_profit"] == pytest.approx(df["close"].iloc[i] + (2.0 if buy else -2.0) * values["atr"][i])
