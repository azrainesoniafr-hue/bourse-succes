"""Phase 1 of the Rust wiring (2026-12-15): the engine mode, botcore's results held against Python's, the shadow
pass after a run, and the "rust" mode with its Python fallback. botcore is a shell script here; the real binary is
checked by research/rust_port/linux_proof.sh."""
import asyncio
import stat
from datetime import datetime, timezone

import pytest

FAKE_BOTCORE = """#!/bin/sh
# botcore validate STRATEGY SYMBOL N_TRIALS DATA BACKEND
[ "$2" = BAD ] && { echo "BAD not ported" >&2; exit 1; }
printf '{"strategy_name":"%s","symbol":"%s","validated_at":"x","tests":{"approved":false,"in_sample_trades":7,"leaderboard_rank":null},"data_rows_used":%s,"error":null}\\n' "$2" "$3" "$4"
"""


class _Cursor:
    def __init__(self, docs):
        self.docs = docs

    def sort(self, key, direction=1):
        return _Cursor(sorted(self.docs, key=lambda d: d.get(key, ""), reverse=direction < 0))

    async def to_list(self, length=None):
        return list(self.docs)[:length]


class _Collection:
    def __init__(self):
        self.docs = []

    @staticmethod
    def _match(doc, query):
        for k, v in (query or {}).items():
            if isinstance(v, dict) and "$gte" in v:
                if not (k in doc and doc[k] >= v["$gte"]):
                    return False
            elif isinstance(v, dict):
                return False   # $in and the like: nothing in these tests
            elif doc.get(k) != v:
                return False
        return True

    def find(self, query=None, projection=None):
        return _Cursor([d for d in self.docs if self._match(d, query)])

    async def find_one(self, query, projection=None):
        return next((dict(d) for d in self.docs if self._match(d, query)), None)

    async def update_one(self, query, update, upsert=False):
        doc = next((d for d in self.docs if self._match(d, query)), None)
        if doc is None:
            doc = dict(query)
            self.docs.append(doc)
        doc.update(update["$set"])

    async def delete_one(self, query):
        self.docs = [d for d in self.docs if not self._match(d, query)]


class _Db:
    def __init__(self):
        self.cols = {}

    def __getitem__(self, name):
        return self.cols.setdefault(name, _Collection())

    __getattr__ = __getitem__


@pytest.fixture
def shadow(monkeypatch, tmp_path):
    from strategy_validation import forward_test, rust_shadow
    import trading.daily_check as dc

    script = tmp_path / "botcore"
    script.write_text(FAKE_BOTCORE)
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(rust_shadow, "BOTCORE", script)
    sent = []

    async def telegram(text):
        sent.append(text)
        return True

    async def gate(db, result):
        result["tests"]["backtest_approved"] = result["tests"]["approved"]
        result["forward"] = {"passed": False}
        result["tests"]["approved"] = False
        return result

    monkeypatch.setattr(dc, "_telegram", telegram)
    monkeypatch.setattr(forward_test, "forward_gate", gate)
    return rust_shadow, sent


def _python_doc(name, symbol, validated_at, rows=37779, **extra):
    return {"strategy_name": name, "symbol": symbol, "validated_at": validated_at, "data_rows_used": rows,
            "tests": {"approved": False, "backtest_approved": False, "in_sample_trades": 7, "leaderboard_rank": 4},
            "forward": {"passed": False}, "error": None, **extra}


def test_differences_follow_the_compare_rules():
    from strategy_validation.rust_shadow import differences

    rust = {"tests": {"approved": True, "in_sample_sharpe": 1.0, "shuffled_prices_p_value": 0.2},
            "controls": {"shuffled_prices_p_value": 0.2}, "optimizer": {"verdict": "kept"}, "validated_at": "a",
            "weekly_returns": {"2020-01": 1.0}, "n": True, "excluded_period": ["2023-02-20", "2023-07-29"]}   # a stale field
    python = {"tests": {"approved": False, "backtest_approved": True, "in_sample_sharpe": 1.0,
                        "shuffled_prices_p_value": None, "leaderboard_rank": 3},
              "controls": {"shuffled_prices_p_value": None}, "optimizer": {"verdict": "not_run"}, "validated_at": "b",
              "forward": {"passed": False}, "weekly_returns": {"2020-01": 1.0, "2020-02": 2.0}, "n": 1}
    diffs, left_out = differences(rust, python)
    # approved is compared with validate's own verdict, the clock is skipped, a bool is not the number 1
    assert diffs == [".weekly_returns.2020-02: absent in rust", ".n: rust True python 1"]
    assert left_out == ["optimizer", "shuffled_prices"]
    assert rust["tests"]["shuffled_prices_p_value"] == 0.2   # the caller's result is not changed
    assert differences({"x": 0.1 + 0.2}, {"x": 0.3})[0] == [".x: rust 0.30000000000000004 python 0.3"]


def test_engine_mode(shadow, tmp_path, monkeypatch):
    rust_shadow, _ = shadow
    db = _Db()
    assert asyncio.run(rust_shadow.engine_mode(db)) == "rust"   # the owner's choice of 2026-12-15
    for mode, expected in (("shadow", "shadow"), ("python", "python"), ("fast", "python")):
        db.user_settings.docs = [{"key": rust_shadow.ENGINE_KEY, "value": {"mode": mode}}]
        assert asyncio.run(rust_shadow.engine_mode(db)) == expected
    db.user_settings.docs = []
    monkeypatch.setattr(rust_shadow, "BOTCORE", tmp_path / "missing")
    assert asyncio.run(rust_shadow.engine_mode(db)) == "python"


def test_shadow_pass(shadow):
    rust_shadow, sent = shadow
    db = _Db()
    since = "2026-12-15T02:00:00+00:00"
    tonight = "2026-12-15T03:00:00+00:00"
    db.strategy_validations.docs = [
        _python_doc("A", "EURUSD", tonight),
        _python_doc("A", "GBPUSD", tonight, rows=10),                     # a value apart
        _python_doc("A", "USDJPY", tonight, error="Timeout after 1200s"),
        _python_doc("A", "XAUUSD", "2026-12-14T03:00:00+00:00"),          # last night's: tonight's failed
    ]
    pairs = [("A", "EURUSD"), ("A", "GBPUSD"), ("A", "USDJPY"), ("A", "XAUUSD"), ("BAD", "EURUSD")]
    ticks = []
    summary = asyncio.run(rust_shadow.shadow_pass(db, pairs, 37779, since, lambda: ticks.append(1)))
    assert {k: summary[k] for k in ("identical", "different", "python_error", "python_missing", "rust_error")} == \
        {"identical": 1, "different": 1, "python_error": 1, "python_missing": 1, "rust_error": 1}
    assert len(ticks) == 5 and summary["notified"] is True
    by_pair = {(d["strategy_name"], d["symbol"]): d for d in db[rust_shadow.COLLECTION].docs}
    assert by_pair[("A", "GBPUSD")]["shadow"]["differences"] == [".data_rows_used: rust 37779 python 10"]
    assert by_pair[("A", "EURUSD")]["forward"] == {"passed": False}           # through the forward gate
    assert by_pair[("BAD", "EURUSD")]["error"] == "botcore exit 1: BAD not ported"
    assert [d["value"]["identical"] for d in db.user_settings.docs if d["key"] == rust_shadow.SHADOW_KEY] == [1]
    assert "1/2 pairs identical" in sent[0] and "BAD×EURUSD" in sent[0]
    assert db.strategy_validations.docs[0]["data_rows_used"] == 37779    # Python's results are left as they were


def _engine(monkeypatch, ran):
    import database.repositories.validation_repository as vr
    from strategy_validation import rust_reports, validation_engine as ve, validator

    async def no_reports_check(db):   # tests/test_rust_engines_shadow.py has its own
        return None

    monkeypatch.setattr(rust_reports, "python_check", no_reports_check)

    class Repo:
        def __init__(self, db):
            self.collection = db["strategy_validations"]

        async def save(self, result):
            await self.collection.update_one({"strategy_name": result["strategy_name"], "symbol": result["symbol"]},
                                             {"$set": result}, upsert=True)

        async def update_leaderboard_ranks(self):
            pass

    class Runner:
        async def run(self, name, symbol, timeout, on_progress=None):
            ran.append((name, symbol))
            return {"strategy_name": name, "symbol": symbol, "validated_at": datetime.now(timezone.utc).isoformat(),
                    "data_rows_used": 37779, "error": None,
                    "tests": {"approved": False, "in_sample_trades": 7, "leaderboard_rank": None}}

        def stop(self):
            pass

    monkeypatch.setattr(vr, "ValidationRepository", Repo)
    monkeypatch.setattr(validator, "validation_trials", lambda: 37779)
    monkeypatch.setattr(ve.ValidationEngine, "_new_runners", lambda self, n: [Runner(), Runner()])
    monkeypatch.setattr(ve, "_ValidationProcess", Runner)   # the Python check's lane
    monkeypatch.setattr(ve.ValidationEngine, "_progress", dict(ve.ValidationEngine._progress, running=False))
    return ve


def test_run_all_in_shadow_mode_checks_every_pair_after_python(shadow, monkeypatch):
    rust_shadow, sent = shadow
    ran = []
    ve = _engine(monkeypatch, ran)
    db = _Db()
    db.user_settings.docs = [{"key": rust_shadow.ENGINE_KEY, "value": {"mode": "shadow"}}]
    asyncio.run(ve.ValidationEngine().run_all(db, ["A", "BAD"], ["EURUSD", "GBPUSD"]))
    assert sorted(ran) == [("A", "EURUSD"), ("A", "GBPUSD"), ("BAD", "EURUSD"), ("BAD", "GBPUSD")]
    statuses = sorted((d["strategy_name"], d["symbol"], d["shadow"]["status"]) for d in db[rust_shadow.COLLECTION].docs)
    assert statuses == [("A", "EURUSD", "identical"), ("A", "GBPUSD", "identical"),
                        ("BAD", "EURUSD", "rust_error"), ("BAD", "GBPUSD", "rust_error")]
    assert len(sent) == 1 and not ve.ValidationEngine.get_progress()["running"]


def test_run_all_in_rust_mode_falls_back_to_python(shadow, monkeypatch):
    rust_shadow, sent = shadow
    ran = []
    ve = _engine(monkeypatch, ran)
    db = _Db()
    db.user_settings.docs = [{"key": rust_shadow.ENGINE_KEY, "value": {"mode": "rust"}}]
    flags, check = [], rust_shadow.python_check

    async def spy(*a, **k):
        flags.append(ve.ValidationEngine.get_progress()["running"])
        return await check(*a, **k)

    monkeypatch.setattr(rust_shadow, "python_check", spy)
    asyncio.run(ve.ValidationEngine().run_all(db, ["A", "BAD"], ["EURUSD"]))
    assert flags == [False]   # the run has ended when its check starts: the page no longer shows it running
    # botcore did A, BAD fell back to the Python lane; then the night's Python check of A (BAD is Python's already)
    assert ran == [("BAD", "EURUSD"), ("A", "EURUSD")]
    saved = {d["strategy_name"]: d for d in db.strategy_validations.docs}
    assert saved["A"]["validated_at"] == "x" and saved["A"]["engine"] == "rust"   # botcore's result, stored
    assert "engine" not in saved["BAD"]
    checks = {d["strategy_name"]: d["check"]["status"] for d in db[rust_shadow.CHECK_COLLECTION].docs}
    assert checks == {"A": "identical", "BAD": "rust_missing"}
    assert db[rust_shadow.COLLECTION].docs == [] and len(sent) == 1 and "1/1 pairs identical" in sent[0]


def test_a_single_pair_from_the_page_by_botcore_then_python(shadow, monkeypatch):
    ran = []
    ve = _engine(monkeypatch, ran)
    db = _Db()
    out = asyncio.run(ve.ValidationEngine().run_single("A", "EURUSD", db))
    assert out["engine"] == "rust" and out["data_rows_used"] == 37779 and ran == []
    out = asyncio.run(ve.ValidationEngine().run_single("BAD", "EURUSD", db))
    assert "engine" not in out and ran == [("BAD", "EURUSD")]
    assert {d["strategy_name"] for d in db.strategy_validations.docs} == {"A", "BAD"}


def test_sample_moves_each_night_and_covers_every_pair():
    from strategy_validation.rust_shadow import SAMPLE_PAIRS, sample

    pairs = [(f"S{i}", "EURUSD") for i in range(396)]
    seen = set()
    for day in range(40):
        got = sample(pairs, day)
        assert len(got) == SAMPLE_PAIRS == len(set(got))
        seen.update(got)
    assert len(seen) == 396 and sample(pairs[:3], 7) == sorted(pairs[:3])


def test_python_check_compares_without_the_gate(shadow):
    rust_shadow, sent = shadow
    db = _Db()
    since = "2026-12-15T02:00:00+00:00"
    stored = _python_doc("A", "EURUSD", "2026-12-15T02:10:00+00:00", engine="rust")
    stored["tests"].update(approved=False, backtest_approved=True)   # the forward gate turned it down
    db.strategy_validations.docs = [stored, _python_doc("B", "EURUSD", "2026-12-15T02:11:00+00:00")]

    async def python(name, symbol):
        if name == "C":
            raise RuntimeError("validation process stopped")
        return {"strategy_name": name, "symbol": symbol, "validated_at": "now", "data_rows_used": 37779,
                "error": None, "tests": {"approved": True, "in_sample_trades": 7, "leaderboard_rank": None}}

    db.strategy_validations.docs.append(_python_doc("C", "EURUSD", "2026-12-15T02:12:00+00:00", engine="rust"))
    summary = asyncio.run(rust_shadow.python_check(db, [("A", "EURUSD"), ("B", "EURUSD"), ("C", "EURUSD")],
                                                   since, python))
    assert {k: summary[k] for k in ("identical", "different", "python_error", "rust_missing")} == \
        {"identical": 1, "different": 0, "python_error": 1, "rust_missing": 1}
    assert "1/1 pairs identical" in sent[0]


FAKE_BACKTEST = """#!/bin/sh
# botcore backtest CONFIG DATA BACKEND
case "$2" in *'"strategy_name": "BAD"'*) echo "strategy parameters are not ported" >&2; exit 1;; esac
echo '{"strategy_name": "RSI", "symbol": "EURUSD", "total_trades": 3, "trades": [], "error": null}'
"""


def _script(path, text):
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


def test_the_backtest_page_runs_on_botcore_and_falls_back_to_python(shadow, tmp_path, monkeypatch):
    from dataclasses import asdict
    from api.routes import backtest_routes
    from backtesting.engine import BacktestConfig
    from strategy_validation import rust_shadow

    monkeypatch.setattr(rust_shadow, "BOTCORE", _script(tmp_path / "botcore_bt", FAKE_BACKTEST))
    db = _Db()
    cfg = BacktestConfig(strategy_name="RSI", symbol="EURUSD", timeframe="M15", start_date="2026-01-01",
                         end_date="2026-02-01")
    out = asyncio.run(backtest_routes._rust_backtest("job-1", cfg, db))
    assert out["job_id"] == "job-1" and out["engine"] == "rust" and out["config"] == asdict(cfg)
    assert out["total_trades"] == 3 and len(out["id"]) == 36 and out["created_at"] > "2026"
    bad = BacktestConfig(strategy_name="BAD", symbol="EURUSD", timeframe="M15", start_date="2026-01-01",
                         end_date="2026-02-01")
    assert asyncio.run(backtest_routes._rust_backtest("job-2", bad, db)) is None   # Python runs it
    assert asyncio.run(backtest_routes._rust_backtest("job-3", cfg, None)) is None
    db.user_settings.docs = [{"key": rust_shadow.BACKTEST_KEY, "value": {"mode": "python"}}]
    assert asyncio.run(backtest_routes._rust_backtest("job-4", cfg, db)) is None


def test_the_nightly_backtest_check_runs_python_on_the_latest_rust_results(shadow, tmp_path, monkeypatch):
    import sys
    from strategy_validation import rust_shadow
    rust_shadow_sent = shadow[1]
    python = _script(tmp_path / "python", """#!/bin/sh
echo '{"id": "other", "job_id": null, "created_at": "now", "strategy_name": "RSI", "total_trades": 3, "trades": []}'
""")
    monkeypatch.setattr(sys, "executable", str(python))
    db = _Db()
    base = {"engine": "rust", "config": {"strategy_name": "RSI"}, "strategy_name": "RSI", "trades": [],
            "id": "a", "job_id": "j"}
    db.backtest_results.docs = [
        {**base, "created_at": "2026-12-15T10:00:00", "total_trades": 3},
        {**base, "created_at": "2026-12-15T11:00:00", "total_trades": 4},
        {**base, "created_at": "2026-12-13T11:00:00", "total_trades": 9},   # before the last check
        {**base, "engine": None, "created_at": "2026-12-15T12:00:00", "total_trades": 9},   # Python's own
    ]
    summary = asyncio.run(rust_shadow.backtest_check(db, "2026-12-14T00:00:00"))
    assert (summary["results"], summary["identical"], summary["different"]) == (2, 1, 1)
    assert "1/2 identical" in rust_shadow_sent[-1] and db.user_settings.docs[0]["value"]["different"] == 1
    assert asyncio.run(rust_shadow.backtest_check(db, "2027-01-01T00:00:00")) is None
