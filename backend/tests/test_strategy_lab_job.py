"""strategy_lab/job.py and its routes: the weekly slot and the 01:30 deadline, never next to a validation, lanes
running the same simulations as param_search, failures recorded without a verdict, the leaderboard."""
import asyncio
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi import BackgroundTasks

from api.routes import strategy_lab_routes as routes
from strategies.strategy_factory import StrategyFactory
from strategy_lab import ingest, job, param_search as ps, registry
from strategy_validation.validation_engine import ValidationEngine
from strategy_validation.validator import StrategyValidator

README = Path(ingest.__file__).resolve().parents[1] / "strategies_incoming" / "README.md"
SHEET = json.loads(re.search(r"```json\n(.*?)\n```", README.read_text(encoding="utf-8"), re.S).group(1))
UTC = timezone.utc


@pytest.mark.parametrize("now, start", [
    (datetime(2026, 12, 7, 10, 0, tzinfo=UTC), datetime(2026, 12, 12, 12, 0, tzinfo=UTC)),    # Monday
    (datetime(2026, 12, 12, 11, 59, tzinfo=UTC), datetime(2026, 12, 12, 12, 0, tzinfo=UTC)),  # Saturday morning
    (datetime(2026, 12, 12, 15, 0, tzinfo=UTC), datetime(2026, 12, 12, 15, 0, tzinfo=UTC)),   # inside: now
    (datetime(2026, 12, 13, 1, 0, tzinfo=UTC), datetime(2026, 12, 13, 1, 0, tzinfo=UTC)),     # Sunday 01:00: now
    (datetime(2026, 12, 13, 2, 0, tzinfo=UTC), datetime(2026, 12, 19, 12, 0, tzinfo=UTC)),    # after the slot
])
def test_the_weekly_slot(now, start):
    assert job.next_slot(now) == start


def test_every_run_stops_before_the_nightly_validation():
    assert job.deadline(datetime(2026, 12, 12, 12, 0, tzinfo=UTC)) == datetime(2026, 12, 13, 1, 30, tzinfo=UTC)
    assert job.deadline(datetime(2026, 12, 8, 1, 0, tzinfo=UTC)) == datetime(2026, 12, 8, 1, 30, tzinfo=UTC)
    assert job.deadline(datetime(2026, 12, 8, 1, 30, tzinfo=UTC)) == datetime(2026, 12, 9, 1, 30, tzinfo=UTC)


class FakeLane:
    """In place of a child process: the same job, run here."""
    fail_on = None

    def __init__(self):
        self.stopped = False

    async def run(self, name, payload, timeout, on_progress=None):
        p = json.loads(payload)
        if p["kind"] == "simulate":
            if FakeLane.fail_on == p["symbol"]:
                raise asyncio.TimeoutError()
            ps.simulate_one(None, registry.load(name), p["setting"], p["symbol"])
            return {}
        return ps.run(name, p["family"])

    def stop(self):
        self.stopped = True


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "REGISTRY_DIR", tmp_path / "registry")
    monkeypatch.setattr(ps, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(registry, "TUNE_DIR", tmp_path / "tune")   # the running tuning adds trials meanwhile
    monkeypatch.setattr(job, "_LabProcess", FakeLane)
    monkeypatch.setattr(job, "lane_count", lambda n, **k: 2)
    monkeypatch.setattr(ValidationEngine, "get_progress", classmethod(lambda cls: {"running": False}))
    monkeypatch.setattr(StrategyValidator, "validate",
                        lambda self, name, symbol, progress_callback=None: {"tests": {"random_entries_p_value": 0.01}})
    rng = np.random.default_rng(4)

    def fake_trades(validator, name, symbol, start=None):
        begin = start or pd.Timestamp("2020-01-01", tz="UTC")
        end = ps.HOLDOUT_END if start else ps.HOLDOUT_START
        n = int(12 * (end - begin).days / 30.44)
        times = begin + pd.to_timedelta(np.sort(rng.uniform(0, (end - begin).total_seconds(), n)), unit="s")
        return [{"entry_time": t, "exit_time": t + pd.Timedelta(hours=2), "return_pct": r, "pnl": r * 100,
                 "lot_size": 0.01, "entry_price": 1.1} for t, r in zip(times, 0.5 + rng.normal(0, 1.0, n))]

    monkeypatch.setattr(ps, "_trades", fake_trades)
    FakeLane.fail_on = None
    before = set(StrategyFactory._strategy_registry)
    registry.submit(SHEET, "candidate", "imported for the test")
    yield tmp_path
    for name in set(StrategyFactory._strategy_registry) - before:
        StrategyFactory._strategy_registry.pop(name)
        StrategyFactory._RUNTIME_SPECS.pop(name, None)
        StrategyFactory._STRATEGY_INDICATOR_MAP.pop(name, None)
    job._progress["running"] = False


def test_a_run_simulates_every_setting_in_lanes_then_judges(lab):
    asyncio.run(job.run_all(None, until=datetime(2100, 1, 1, tzinfo=UTC)))
    record = registry.load("ASIA_RANGE_BREAK")
    assert record["status"] == "validated", record["history"][-1]["reason"]
    progress = job.progress()
    assert not progress["running"] and progress["done"] == progress["total"] == 50
    assert progress["finished"] == [{"name": "ASIA_RANGE_BREAK", "status": "validated",
                                     "reason": record["history"][-1]["reason"]}]


def test_a_run_waits_for_time_and_for_the_validation(lab, monkeypatch):
    asyncio.run(job.run_all(None, until=datetime(2000, 1, 1, tzinfo=UTC)))   # deadline already passed
    assert registry.load("ASIA_RANGE_BREAK")["status"] == "candidate" and not (lab / "runs").exists()
    monkeypatch.setattr(ValidationEngine, "get_progress", classmethod(lambda cls: {"running": True}))
    asyncio.run(job.run_all(None, until=datetime(2100, 1, 1, tzinfo=UTC)))
    assert registry.load("ASIA_RANGE_BREAK")["status"] == "candidate" and job.progress()["total"] == 0
    reply = asyncio.run(routes.run_lab(BackgroundTasks(), None, None))
    assert reply["status"] == "validation_running"


def test_failed_simulations_are_noted_and_the_strategy_waits(lab):
    FakeLane.fail_on = "GBPUSD"
    asyncio.run(job.run_all(None, until=datetime(2100, 1, 1, tzinfo=UTC)))
    record = registry.load("ASIA_RANGE_BREAK")
    assert record["status"] == "candidate" and record["history"][-1]["verdict"] == "simulation_failed"
    assert len(record["history"][-1]["details"]["failed"]) == 25
    FakeLane.fail_on = None   # next run: only the missing simulations, then the verdict
    asyncio.run(job.run_all(None, until=datetime(2100, 1, 1, tzinfo=UTC)))
    assert job.progress()["total"] == 25 and registry.load("ASIA_RANGE_BREAK")["status"] == "validated"


def test_the_leaderboard_and_the_import_route(lab, monkeypatch):
    incoming = lab / "incoming"
    incoming.mkdir()
    (incoming / "vague.json").write_text(json.dumps({
        **SHEET, "name": "VAGUE_ONE", "rules": {**SHEET["rules"], "open_questions": ["which exit on Fridays?"]}}))
    monkeypatch.setattr(ingest, "INCOMING", incoming)
    reports = asyncio.run(routes.import_sheets())["reports"]
    assert [r["outcome"] for r in reports] == ["to_clarify"]
    asyncio.run(job.run_all(None, until=datetime(2100, 1, 1, tzinfo=UTC)))   # the to_clarify one is never searched

    board = asyncio.run(routes.lab_leaderboard())
    names = [r["name"] for r in board["strategies"]]
    assert names == ["ASIA_RANGE_BREAK", "VAGUE_ONE"] and board["lab_trials"] == 50
    best = board["strategies"][0]
    assert best["status"] == "validated" and best["test_trades"] > 0 and best["holdout"]["trades"] > 0
    assert [h["verdict"] for h in best["history"]] == ["submitted", "search"]
    assert board["strategies"][1]["status"] == "to_clarify" and board["strategies"][1]["trials"] == 0


def test_tuning_lanes_hold_one_symbol_each_so_more_of_them_fit():
    gb = 1e9
    assert job.tune_lanes(18, cores=16, available=3.7 * gb) == 4   # the night's single lane, four at once
    assert job.tune_lanes(18, cores=16, available=1.2 * gb) == 1
    assert job.tune_lanes(2, cores=16, available=30 * gb) == 2 and job.tune_lanes(18, cores=4, available=30 * gb) == 2
    # in Rust each lane also holds its botcore rows server: Docker's 10 GB with the backend running gave 9 lanes and
    # OOM kills on 2026-12-15; counted, 2
    assert job.tune_lanes(18, cores=16, available=7.2 * gb) == 9
    assert job.tune_lanes(18, cores=16, available=7.2 * gb, lane_extra=job.rust_rows.LANE_BYTES) == 2


def test_a_tuning_run_pauses_for_the_validation_and_loses_no_search(monkeypatch):
    from strategy_lab import tune
    from strategy_validation import validation_engine as ve

    done, calls, state = set(), [], {"validating": False}

    class TuneLane:
        def __init__(self):
            self.killed = 0

        async def run(self, name, payload, timeout, on_progress=None):
            symbol = json.loads(payload)["symbol"]
            calls.append((name, symbol))
            if len(calls) == 3 and not state.get("paused_once"):   # the night's validation starts mid-search
                state.update(validating=True, paused_once=True)
                self.stop()
                raise RuntimeError("validation process stopped")
            done.add((name, symbol))
            return {"status": "kept", "reason": "the file's own setting stayed the best"}

        def stop(self):
            self.killed += 1

    real_sleep = asyncio.sleep

    async def fake_sleep(seconds):
        state["validating"] = False   # the validation ends while the lanes wait
        await real_sleep(0)

    monkeypatch.setattr(job, "_LabProcess", TuneLane)
    monkeypatch.setattr(job, "tune_lanes", lambda n, **k: 2)
    monkeypatch.setattr(ve, "SYMBOLS", ["EURUSD", "GBPUSD", "USDJPY"])
    monkeypatch.setattr(tune, "done", lambda n, s: (n, s) in done)
    monkeypatch.setattr(ValidationEngine, "get_progress", classmethod(lambda cls: {"running": state["validating"]}))
    monkeypatch.setattr(job.asyncio, "sleep", fake_sleep)
    try:
        asyncio.run(job.run_tune(None, ["RSI", "TJR"]))
    finally:
        job._progress["running"] = False
    assert done == {(n, s) for n in ("RSI", "TJR") for s in ("EURUSD", "GBPUSD", "USDJPY")}   # the paused one too
    assert len(calls) == 7 and job.progress()["done"] == 6 and job.progress()["errors"] == []


def test_a_tuning_runs_progress_names_each_lane_and_counts_simulations(tmp_path, monkeypatch):
    from datetime import timedelta
    from strategy_lab import tune
    monkeypatch.setattr(tune, "RUNS_DIR", tmp_path)
    (tmp_path / "RSI").mkdir()
    for i in range(3):
        (tmp_path / "RSI" / f"h{i}_EURUSD.json").write_text("[]")
    (tmp_path / "RSI" / "h9_GBPUSD.json").write_text("[]")
    started = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(timespec="seconds")
    monkeypatch.setattr(job, "_listing", {"at": 0.0, "files": {}, "trials": {}, "left": {}})   # none cached before
    monkeypatch.setattr(tune, "load_store", lambda name: {"symbols": {"EURUSD": {"status": "kept", "trials": 2},
                                                                      "GBPUSD": {"status": "rejected", "trials": 4}}})
    monkeypatch.setattr(job, "_progress", {**job._progress, "running": True, "kind": "tune", "done": 4, "total": 12,
                                            "started_at": started, "work_started_at": started, "files_at_start": 0,
                                            "names": ["RSI"], "setting_seconds": {"RSI": 600},
                                            "validation_seconds": None,
                                            "lanes": {0: {"unit": "RSI on EURUSD", "name": "RSI",
                                                          "symbol": "EURUSD", "since": started}}})
    p = job.progress()
    assert p["lanes"][0]["simulations"] == 3 and p["simulations_total"] == 4 and p["simulations_this_run"] == 4
    # 16 of the 18 symbols left x 3 settings - 3 done on the lane's = 45 settings at 10 min, one lane: 7.5 h
    assert p["seconds_left"] == 27_000
