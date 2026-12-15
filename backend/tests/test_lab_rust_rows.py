"""strategy_lab/rust_rows.py: the lab's simulations by `botcore rows` (a fake one here), Python when off or refused,
Python again on the sampled files with its rows kept on a difference, the run's report."""
import asyncio
import json
import os

import pytest

from strategy_lab import rust_rows

FAKE = """#!/usr/bin/env python3
import json, sys
for line in sys.stdin:
    req = json.loads(line)
    if req["symbol"] == "BAD":
        print(json.dumps({"ok": False, "error": "BAD not ported"}), flush=True)
        continue
    with open(req["out"], "w") as fh:
        json.dump([[req["symbol"], "2020-01-01T00:00:00+00:00", "2020-01-01T01:00:00+00:00", 1.0, 0.5]], fh)
    with open(req["out"] + ".requests", "a") as fh:
        fh.write(line)
    print(json.dumps({"ok": True, "trades": 1}), flush=True)
"""
RUST_ROWS = [["EURUSD", "2020-01-01T00:00:00+00:00", "2020-01-01T01:00:00+00:00", 1.0, 0.5]]


@pytest.fixture
def fake(tmp_path, monkeypatch):
    bot = tmp_path / "botcore"
    bot.write_text(FAKE)
    os.chmod(bot, 0o755)
    monkeypatch.setattr(rust_rows, "BOTCORE", bot)
    monkeypatch.setattr(rust_rows, "CHECK_LOG", tmp_path / "rust_check.jsonl")
    monkeypatch.setattr(rust_rows, "enabled", True)
    yield tmp_path
    rust_rows.stop()


def _python(rows, calls):
    def run():
        calls.append(1)
        return rows
    return run


def test_off_python_writes_the_file(fake, monkeypatch):
    monkeypatch.setattr(rust_rows, "enabled", False)
    calls, path = [], fake / "RSI" / "abc_EURUSD.json"
    rust_rows.save(path, "EURUSD", {"period": 14.0}, _python([["EURUSD", "x", "y", 2.0, 1.0]], calls), name="RSI")
    assert json.loads(path.read_text()) == [["EURUSD", "x", "y", 2.0, 1.0]] and calls == [1]
    assert not (fake / "RSI" / "abc_EURUSD.json.requests").exists()


def test_on_botcore_writes_it_and_python_is_not_run(fake, monkeypatch):
    monkeypatch.setattr(rust_rows, "CHECK_EVERY", 10**9)   # no sampled check
    calls, path = [], fake / "RSI" / "abc_EURUSD.json"
    rust_rows.save(path, "EURUSD", {"period": 14.0, "level": 30}, _python([], calls), name="RSI")
    assert json.loads(path.read_text()) == RUST_ROWS and calls == []
    request = json.loads((fake / "RSI" / "abc_EURUSD.json.requests").read_text())
    assert request == {"out": str(path), "symbol": "EURUSD", "setting": [["period", 14.0], ["level", 30.0]],
                       "name": "RSI"}


def test_a_sheet_goes_as_a_sheet_and_a_refusal_falls_back_to_python(fake):
    calls, path = [], fake / "SHEET" / "v1" / "abc_BAD.json"
    rust_rows.save(path, "BAD", {"x": 1.0}, _python([["BAD", "a", "b", 0.1, 0.0]], calls), sheet={"name": "SHEET"})
    assert json.loads(path.read_text()) == [["BAD", "a", "b", 0.1, 0.0]] and calls == [1]


def test_the_sampled_check_keeps_pythons_rows_when_they_differ_and_the_report_counts(fake, monkeypatch):
    monkeypatch.setattr(rust_rows, "CHECK_EVERY", 1)   # every file checked
    calls = []
    same, other = fake / "RSI" / "a_EURUSD.json", fake / "RSI" / "b_EURUSD.json"
    rust_rows.save(same, "EURUSD", {"p": 1.0}, _python([list(r) for r in RUST_ROWS], calls), name="RSI")
    differing = [["EURUSD", "2020-01-01T00:00:00+00:00", "2020-01-01T01:00:00+00:00", 1.0, 0.5000000001]]
    rust_rows.save(other, "EURUSD", {"p": 2.0}, _python(differing, calls), name="RSI")
    assert calls == [1, 1]
    assert json.loads(same.read_text()) == RUST_ROWS and json.loads(other.read_text()) == differing
    sent = []

    async def telegram(text):
        sent.append(text)
        return True

    class Db:
        def __init__(self):
            self.saved = {}

    db = Db()

    async def save(db_, key, value):
        db_.saved[key] = value

    import database.run_state as run_state
    import trading.daily_check as daily_check
    monkeypatch.setattr(run_state, "save", save)
    monkeypatch.setattr(daily_check, "_telegram", telegram)
    summary = asyncio.run(rust_rows.report(db, "2000-01-01"))
    assert (summary["checked"], summary["identical"], summary["different"]) == (2, 1, 1)
    assert db.saved[rust_rows.CHECK_KEY]["different"] == 1 and "1/2 simulations identical" in sent[0]
    assert asyncio.run(rust_rows.report(db, "2999-01-01")) is None   # nothing checked since: nothing sent
