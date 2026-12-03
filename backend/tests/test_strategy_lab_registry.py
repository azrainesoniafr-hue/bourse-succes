"""strategy_lab/registry.py: one file of truth per strategy, statuses that move only as allowed, never to live."""
import copy
import json

import pytest

from strategy_lab import registry


def _sheet(**changes):
    sheet = {
        "name": "TEST_BREAKOUT",
        "source": "https://example.org/paper",
        "idea": "Overnight orders pile up and are filled at the open, which pushes the first hour.",
        "rules": {"entry": "break of the first hour's range"},
        "parameters": {
            "range_minutes": {"min": 30, "max": 90, "step": 30, "default": 60,
                              "justification": "the first hour, half and one and a half hours around it"},
        },
        "markets": ["US100.cash"],
        "timeframes": ["M15"],
    }
    sheet.update(changes)
    return sheet


@pytest.fixture(autouse=True)
def _registry_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "REGISTRY_DIR", tmp_path)
    monkeypatch.setattr(registry, "TUNE_DIR", tmp_path / "tune")   # not the real tuning's trials


def test_a_sheet_becomes_one_file_of_truth_and_new_versions_are_kept():
    rec = registry.submit(_sheet(), "candidate", "imported from the watch list")
    on_disk = json.loads((registry.REGISTRY_DIR / "TEST_BREAKOUT.json").read_text(encoding="utf-8"))
    assert on_disk == rec == registry.load("TEST_BREAKOUT")
    assert rec["status"] == "candidate" and len(rec["versions"]) == 1
    assert rec["history"][0]["reason"] == "imported from the watch list"

    with pytest.raises(ValueError, match="unchanged"):
        registry.submit(_sheet(), "candidate", "same sheet sent twice")
    reordered = dict(reversed(list(_sheet().items())))
    with pytest.raises(ValueError, match="unchanged"):   # same content, other key order
        registry.submit(reordered, "candidate", "same sheet, keys in another order")

    registry.record_verdict("TEST_BREAKOUT", "search", "no setting beat the default", status="rejected")
    rec = registry.submit(_sheet(idea="Overnight orders are filled at the open and push the first 90 minutes."),
                          "to_clarify", "idea reworded, exit rule still vague")
    assert [v["version"] for v in rec["versions"]] == [1, 2] and rec["status"] == "to_clarify"
    assert [h["status_to"] for h in rec["history"]] == ["candidate", "rejected", "to_clarify"]
    assert rec["versions"][0]["sheet"]["idea"] != rec["versions"][1]["sheet"]["idea"]


def test_statuses_move_only_as_allowed_and_never_to_live():
    registry.submit(_sheet(), "candidate", "imported from the watch list")
    with pytest.raises(ValueError, match="unknown status"):
        registry.record_verdict("TEST_BREAKOUT", "promote", "looks great on paper", status="live")
    with pytest.raises(ValueError, match="cannot move"):
        registry.record_verdict("TEST_BREAKOUT", "promote", "skipping validation", status="paper")

    registry.record_verdict("TEST_BREAKOUT", "validation", "every criterion passed", status="validated")
    with pytest.raises(ValueError, match="owner"):
        registry.record_verdict("TEST_BREAKOUT", "freeze", "ready for forward", status="forward")
    registry.record_verdict("TEST_BREAKOUT", "freeze", "owner said yes on 2026-12-02", status="forward", owner_ok=True)
    with pytest.raises(ValueError, match="reject it first"):   # its frozen code must not change under it
        registry.submit(_sheet(idea="A different idea that would change the frozen strategy's code."),
                        "candidate", "new version while in forward")

    registry.record_verdict("TEST_BREAKOUT", "forward", "50 forward trades in line with the backtest", status="paper")
    rec = registry.record_verdict("TEST_BREAKOUT", "note", "paper account checked, nothing to change")
    assert rec["status"] == "paper" and rec["history"][-1]["status_from"] == rec["history"][-1]["status_to"]
    registry.record_verdict("TEST_BREAKOUT", "drift", "paper lost 3 sd below the backtest", status="rejected")
    with pytest.raises(ValueError, match="cannot move"):   # back only as a new version
        registry.record_verdict("TEST_BREAKOUT", "retry", "try again as it was", status="candidate")


@pytest.mark.parametrize("change, message", [
    ({"name": "../evil"}, "name"),
    ({"source": "not a link"}, "source"),
    ({"idea": "short"}, "idea"),
    ({"parameters": {f"p{i}": {"min": 1, "max": 3, "step": 1, "default": 2, "justification": "a range around 2"}
                     for i in range(7)}}, "parameters"),
    ({"parameters": {"p": {"min": 1, "max": 3, "step": 1, "default": 1.5, "justification": "a range around 2"}}},
     "not on the grid"),
    ({"parameters": {"p": {"min": 3, "max": 3, "step": 1, "default": 3, "justification": "a fixed value"}}},
     "below max"),
    ({"parameters": {"p": {"min": 0, "max": 100, "step": 1, "default": 3, "justification": "far too many values"}}},
     "at most"),
    ({"stop": "1.2 ATR"}, "Extra inputs"),
])
def test_bad_sheets_are_refused(change, message):
    with pytest.raises(ValueError, match=message):
        registry.submit(_sheet(**copy.deepcopy(change)), "candidate", "imported from the watch list")
    assert registry.all_records() == []


def test_the_nightly_validation_counts_every_lab_trial():
    from strategy_validation import validator
    base = validator.validation_trials()   # empty registry
    registry.submit(_sheet(), "candidate", "imported from the watch list")
    registry.record_verdict("TEST_BREAKOUT", "search", "no setting passed the rules", status="rejected",
                            details={"trials": 40})
    assert registry.trials_total() == 40 and validator.validation_trials() == base + 40
    (registry.REGISTRY_DIR / "BROKEN_ONE.json").write_text("{not json", encoding="utf-8")
    assert validator.validation_trials() == base   # a broken lab file never stops the night's validation


def test_every_verdict_needs_a_written_reason_and_a_new_version_starts_low():
    with pytest.raises(ValueError, match="reason"):
        registry.submit(_sheet(), "candidate", "ok")
    with pytest.raises(ValueError, match="starts as"):
        registry.submit(_sheet(), "validated", "it worked in the source's own backtest")
    registry.submit(_sheet(), "candidate", "imported from the watch list")
    with pytest.raises(ValueError, match="reason"):
        registry.record_verdict("TEST_BREAKOUT", "search", "   ", status="rejected")
    with pytest.raises(KeyError):
        registry.load("UNKNOWN_ONE")
