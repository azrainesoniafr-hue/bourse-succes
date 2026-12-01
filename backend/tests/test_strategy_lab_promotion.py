"""strategy_lab/promotion.py: freezing only on the owner's yes, the manifest kept whole, a fingerprint that moves
with the sheet and the setting, registration after a restart, paper at the engine's default risk, never live."""
import asyncio
import json
import re
import shutil
from pathlib import Path

import pytest

from strategies.strategy_factory import StrategyFactory
from strategy_lab import ingest, param_search as ps, promotion, registry
from strategy_validation import forward_test

README = Path(ingest.__file__).resolve().parents[1] / "strategies_incoming" / "README.md"
SHEET = json.loads(re.search(r"```json\n(.*?)\n```", README.read_text(encoding="utf-8"), re.S).group(1))
KEPT = {"target_atr": 2.5, "trend_n": 80.0}


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "REGISTRY_DIR", tmp_path / "registry")
    manifest = tmp_path / "frozen_strategies.json"
    shutil.copy(forward_test.MANIFEST, manifest)
    monkeypatch.setattr(promotion, "MANIFEST", manifest)
    before = set(StrategyFactory._strategy_registry)
    registry.submit(SHEET, "candidate", "imported for the test")
    yield manifest
    for name in set(StrategyFactory._strategy_registry) - before:
        StrategyFactory._strategy_registry.pop(name)
        StrategyFactory._RUNTIME_SPECS.pop(name, None)
        StrategyFactory._STRATEGY_INDICATOR_MAP.pop(name, None)


def _validate():
    registry.record_verdict("ASIA_RANGE_BREAK", "search", "every criterion passed in this test", status="validated",
                            details={"final": ps.key(KEPT), "trials": 50})


class FakeEngine:
    def __init__(self):
        self.calls = []

    async def create_account(self, db, **kwargs):
        self.calls.append(("create", kwargs))

    async def set_running(self, db, account_id, running, symbols=None):
        self.calls.append(("run", account_id, running, symbols))


def test_freezing_needs_a_validated_strategy_and_the_owners_yes(lab):
    with pytest.raises(ValueError, match="only a validated"):
        promotion.freeze("ASIA_RANGE_BREAK", owner_ok=True)
    _validate()
    before = json.loads(lab.read_text(encoding="utf-8"))
    with pytest.raises(ValueError, match="owner"):
        promotion.freeze("ASIA_RANGE_BREAK")
    assert json.loads(lab.read_text(encoding="utf-8")) == before   # nothing written without the yes

    record = promotion.freeze("ASIA_RANGE_BREAK", owner_ok=True)
    after = json.loads(lab.read_text(encoding="utf-8"))
    factory = record["history"][-1]["details"]["factory_name"]
    assert record["status"] == "forward" and factory.startswith("LAB_ASIA_RANGE_BREAK__")
    assert after["forward_start"] == before["forward_start"]
    assert {k: v for k, v in after["strategies"].items() if k != factory} == before["strategies"]
    assert after["strategies"][factory] == record["history"][-1]["details"]["fingerprint"]
    assert after["starts"][factory] == record["history"][-1]["details"]["start"]
    # the forward report checks the same fingerprint, so it does not flag the strategy as modified
    assert forward_test.strategy_fingerprint(factory) == after["strategies"][factory]


def test_the_fingerprint_moves_with_the_setting_and_the_sheet(lab):
    a = StrategyFactory._strategy_registry[ingest.register(SHEET, KEPT)].fingerprint()
    b = StrategyFactory._strategy_registry[ingest.register(SHEET, {**KEPT, "trend_n": 60.0})].fingerprint()
    other = {**SHEET, "rules": {**SHEET["rules"], "max_per_day": 2}}
    c = StrategyFactory._strategy_registry[ingest.register(other, KEPT)].fingerprint()
    assert len({a, b, c}) == 3 and a.split("+")[0] == b.split("+")[0] == c.split("+")[0]   # same adapter code


def test_frozen_strategies_come_back_after_a_restart_and_paper_keeps_the_default_risk(lab):
    _validate()
    factory = promotion.freeze("ASIA_RANGE_BREAK", owner_ok=True)["history"][-1]["details"]["factory_name"]
    StrategyFactory._strategy_registry.pop(factory)   # a backend restart forgets it
    assert promotion.register_promoted() == [factory]
    assert StrategyFactory.create(factory, "EURUSD", 15).PARAMS == KEPT

    engine = FakeEngine()
    account = asyncio.run(promotion.start_paper("ASIA_RANGE_BREAK", None, engine))
    assert account == f"PAPER_{factory}"
    assert engine.calls == [
        ("create", {"strategy_name": factory, "account_id": account, "symbols": SHEET["markets"]}),   # no risk_pct
        ("run", account, True, SHEET["markets"]),
    ]
    record = registry.load("ASIA_RANGE_BREAK")
    assert record["status"] == "paper" and promotion.register_promoted() == [factory]
    with pytest.raises(ValueError, match="only a strategy in forward"):
        asyncio.run(promotion.start_paper("ASIA_RANGE_BREAK", None, engine))


def test_a_candidate_or_rejected_strategy_is_never_registered_at_startup(lab):
    assert promotion.register_promoted() == []
    _validate()
    assert promotion.register_promoted() == []   # validated is not frozen yet
    assert not hasattr(promotion, "start_live") and "live" not in registry.STATUSES
