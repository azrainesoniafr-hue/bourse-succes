"""Runs a restart cuts (2026-12-05): the validation and the strategy lab keep what they were asked in user_settings
and the next startup goes on from what they saved."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest


class _Cursor:
    def __init__(self, docs):
        self.docs = docs

    async def to_list(self, length=None):
        return list(self.docs)


class _Collection:
    def __init__(self):
        self.docs = []

    @staticmethod
    def _match(doc, query):
        for k, v in query.items():
            if isinstance(v, dict) and "$gte" in v:
                if not (k in doc and doc[k] >= v["$gte"]):
                    return False
            elif doc.get(k) != v:
                return False
        return True

    def find(self, query=None, projection=None):
        return _Cursor([d for d in self.docs if self._match(d, query or {})])

    async def find_one(self, query):
        return next((d for d in self.docs if self._match(d, query)), None)

    async def update_one(self, query, update, upsert=False):
        doc = await self.find_one(query)
        if doc is None:
            doc = dict(query)
            self.docs.append(doc)
        doc.update(update["$set"])

    async def delete_one(self, query):
        self.docs = [d for d in self.docs if not self._match(d, query)]


class _Db:
    def __init__(self):
        self.user_settings = _Collection()
        self.strategy_validations = _Collection()

    def __getitem__(self, name):
        return getattr(self, name)


class _Repo:
    def __init__(self, db):
        self.collection = db["strategy_validations"]

    async def save(self, result):
        await self.collection.update_one({"strategy_name": result["strategy_name"], "symbol": result["symbol"]},
                                         {"$set": result}, upsert=True)

    async def update_leaderboard_ranks(self):
        pass


@pytest.fixture
def engine(monkeypatch):
    import database.repositories.validation_repository as vr
    from strategy_validation import validation_engine as ve

    ran = []

    class Runner:
        hold = None   # an asyncio.Event the test sets, or None

        async def run(self, name, symbol, timeout, on_progress=None):
            ran.append((name, symbol))
            if Runner.hold is not None:
                await Runner.hold.wait()
            return {"strategy_name": name, "symbol": symbol, "validated_at": datetime.now(timezone.utc).isoformat()}

        def stop(self):
            pass

    monkeypatch.setattr(vr, "ValidationRepository", _Repo)

    async def python_mode(db):
        return "python"

    monkeypatch.setattr(ve.rust_shadow, "engine_mode", python_mode)   # tests/test_rust_shadow.py covers the others
    monkeypatch.setattr(ve.ValidationEngine, "_new_runners", lambda self, n: [Runner(), Runner()])
    monkeypatch.setattr(ve.ValidationEngine, "_progress", dict(ve.ValidationEngine._progress, running=False))
    return ve, ran, Runner


def test_validation_resume_skips_what_it_saved_and_clears_at_its_end(engine):
    ve, ran, _ = engine
    db = _Db()
    start = "2026-12-05T02:00:00+00:00"
    db.strategy_validations.docs = [
        {"strategy_name": "A", "symbol": "EURUSD", "validated_at": "2026-12-05T03:10:00+00:00"},   # this run's
        {"strategy_name": "B", "symbol": "EURUSD", "validated_at": "2026-12-04T03:10:00+00:00"},   # last night's
    ]
    asyncio.run(ve.ValidationEngine().run_all(db, ["A", "B"], ["EURUSD", "GBPUSD"], resume_from=start))
    assert sorted(ran) == [("A", "GBPUSD"), ("B", "EURUSD"), ("B", "GBPUSD")]
    progress = ve.ValidationEngine.get_progress()
    assert progress["done"] == progress["total"] == 4 and progress["started_at"] == start
    assert db.user_settings.docs == []   # ended by itself: nothing to resume


def test_validation_cut_by_a_shutdown_stays_saved(engine):
    ve, ran, Runner = engine
    db = _Db()

    async def cut():
        Runner.hold = asyncio.Event()
        task = asyncio.create_task(ve.ValidationEngine().run_all(db, ["A"], ["EURUSD"]))
        await asyncio.sleep(0.05)
        task.cancel()   # what a shutdown does to the scheduler's run
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cut())
    Runner.hold = None
    state = asyncio.run(ve.cut_run(db))
    assert state["strategies"] == ["A"] and state["symbols"] == ["EURUSD"]


def test_cut_run_too_old_is_left_to_the_nightly_run(engine):
    ve, _, _ = engine
    db = _Db()
    old = (datetime.now(timezone.utc) - timedelta(hours=21)).isoformat()
    db.user_settings.docs = [{"key": ve.RUN_KEY, "value": {"strategies": None, "symbols": None, "started_at": old}}]
    assert asyncio.run(ve.cut_run(db)) is None and db.user_settings.docs == []


def test_lab_resume_goes_on_with_the_tuning_or_drops_a_past_search(monkeypatch):
    from strategy_lab import job, tune

    calls = []

    async def fake_tune(db, names, disabled_csv="", first_started_at=None):
        calls.append(("tune", names, first_started_at))

    async def fake_all(db, names=None, until=None, disabled_csv=""):
        calls.append(("sheets", names, until))

    monkeypatch.setattr(job, "run_tune", fake_tune)
    monkeypatch.setattr(job, "run_all", fake_all)
    monkeypatch.setattr(tune, "options", lambda: [{"name": "RSI", "usable": True}, {"name": "OLD", "usable": False}])
    db = _Db()
    db.user_settings.docs = [{"key": job.RUN_KEY, "value": {"kind": "tune", "names": ["RSI", "OLD"],
                                                             "started_at": "2026-12-05T19:56:47+00:00"}}]
    asyncio.run(job.resume_after_restart(db))
    assert calls == [("tune", ["RSI"], "2026-12-05T19:56:47+00:00")]

    calls.clear()
    past = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(timespec="seconds")
    db.user_settings.docs = [{"key": job.RUN_KEY, "value": {"kind": "sheets", "names": None, "deadline": past,
                                                             "started_at": past}}]
    asyncio.run(job.resume_after_restart(db))
    assert calls == [] and db.user_settings.docs == []


def test_tuning_time_left_strategy_by_strategy_and_the_nightly_pause(monkeypatch):
    from strategy_lab import job

    began = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(timespec="seconds")
    monkeypatch.setattr(job, "_listing", {"at": 1e18, "trials": {"RSI": [40, 60], "TJR": []},
                                          "left": {"RSI": 4, "TJR": 2},
                                          "files": {"RSI": [f"{i:012x}_EURUSD.json" for i in range(30)]}})
    monkeypatch.setattr(job, "_progress", {"running": True, "kind": "tune", "started_at": began,
                                           "work_started_at": began, "total": 10, "done": 4, "files_at_start": 0,
                                           "setting_seconds": {"RSI": 30, "BB_SQUEEZE_SCALPING": 1830},
                                           "lanes": {0: {"unit": "RSI on EURUSD", "name": "RSI", "symbol": "EURUSD"},
                                                     1: {"unit": "paused while the validation runs"}}})
    # RSI: 4 searches x 50 settings x 30 s = 6 000 s, less 30 done on the lane's = 5 100 s. TJR, never tuned: 2 x 50
    # (all strategies' mean) x 930 s (the mean time of those measured) = 93 000 s. Two lanes: 49 050 s
    assert job.progress()["seconds_left"] == 49_050
    job._progress["validation_seconds"] = 8 * 3600   # the lanes work the other 16 h of the day
    assert job.progress()["seconds_left"] == 49_050 * 3 // 2


def test_the_time_left_reads_each_strategys_median_and_the_last_validation(tmp_path, monkeypatch):
    import os
    from strategy_lab import job, tune

    monkeypatch.setattr(tune, "RUNS_DIR", tmp_path)
    (tmp_path / "RSI").mkdir()
    for i, t in enumerate([0, 1800, 3600, 3600 + 20 * 3600]):   # 2 gaps of 30 min, one stop of 20 h left out
        f = tmp_path / "RSI" / f"h{i}_EURUSD.json"
        f.write_text("[]")
        os.utime(f, (1e9 + t, 1e9 + t))
    assert job._median_setting_seconds() == {"RSI": 1800}

    db = _Db()   # the last full validation, 02:00 to 11:30
    db.user_settings.docs = [{"key": "validation_last_run", "value": {"started_at": "2026-12-06T02:00:00+00:00",
                                                                      "ended_at": "2026-12-06T11:30:00+00:00"}}]
    monkeypatch.setattr(job, "_progress", {})
    asyncio.run(job._pace_inputs(db))
    assert job._progress == {"setting_seconds": {"RSI": 1800}, "validation_seconds": 9.5 * 3600}


def test_a_full_validation_stops_the_lab_lanes_before_it_counts_memory_and_saves_its_length(engine, monkeypatch):
    from strategy_lab import job
    ve, ran, Runner = engine
    order = []
    monkeypatch.setattr(job, "release_memory", lambda: order.append("lab lanes stopped"))
    monkeypatch.setattr(ve.ValidationEngine, "_new_runners",
                        lambda self, n: order.append("lanes counted") or [Runner()])
    monkeypatch.setattr(ve, "STRATEGIES", ["A"])
    monkeypatch.setattr(ve, "SYMBOLS", ["EURUSD"])
    monkeypatch.setattr(ve, "chalom_pairs", lambda: [])
    db = _Db()
    asyncio.run(ve.ValidationEngine().run_all(db))
    assert order == ["lab lanes stopped", "lanes counted"] and ran == [("A", "EURUSD")]
    assert [d["key"] for d in db.user_settings.docs] == [ve.LAST_RUN_KEY]   # the run's own state cleared
    last = db.user_settings.docs[0]["value"]
    assert last["started_at"] <= last["ended_at"]

    db = _Db()   # a run resumed after a restart: its clock counts the downtime, so its length is not kept
    asyncio.run(ve.ValidationEngine().run_all(db, resume_from="2026-12-06T02:00:00+00:00"))
    assert db.user_settings.docs == []
