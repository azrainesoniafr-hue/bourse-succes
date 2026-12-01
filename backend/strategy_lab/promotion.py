"""Promotion of a lab strategy: validated -> forward -> paper. Never live: that stays the owner's manual decision.

- validated: param_search.run, when every criterion passed.
- forward (freeze): only on the owner's explicit yes. The kept setting is frozen: its fingerprint (the adapter's
  code, the sheet, the setting) goes into strategy_validation/frozen_strategies.json with its start date, next to
  the bot's own strategies, and the forward report flags it "modified" if any of the three changes.
- paper (start_paper): a paper account through paper_trading's own engine, at the engine's default risk; the
  forward report judges its trades like every frozen strategy's.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from strategies.strategy_factory import StrategyFactory
from strategy_validation.forward_test import MANIFEST

from . import ingest, param_search, registry


def _last(record: Dict[str, Any], verdict: str) -> Dict[str, Any]:
    entry = next((h for h in reversed(record["history"]) if h["verdict"] == verdict), None)
    if entry is None or entry["version"] != len(record["versions"]):
        raise ValueError(f"{record['name']}: no {verdict} verdict on its current version")
    return entry


def kept_setting(record: Dict[str, Any]) -> Dict[str, float]:
    """The setting the search kept (the one that validated the strategy)."""
    final = _last(record, "search")["details"]["final"]
    return next(s for s in param_search.settings(record["versions"][-1]["sheet"]) if param_search.key(s) == final)


def freeze(name: str, owner_ok: bool = False, start: Optional[datetime] = None) -> Dict[str, Any]:
    """validated -> forward, on the owner's explicit yes: fingerprint and start date into frozen_strategies.json."""
    record = registry.load(name)
    if record["status"] != "validated":
        raise ValueError(f"{name} is {record['status']}: only a validated strategy is frozen")
    if not owner_ok:
        raise ValueError(f"{name}: freezing needs the owner's explicit yes")
    setting = kept_setting(record)
    factory = ingest.register(record["versions"][-1]["sheet"], setting)
    fingerprint = StrategyFactory._strategy_registry[factory].fingerprint()
    when = (start or datetime.now(timezone.utc)).isoformat(timespec="seconds")
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    manifest["strategies"][factory] = fingerprint
    manifest.setdefault("starts", {})[factory] = when   # the bot's own strategies start on forward_start
    tmp = MANIFEST.with_suffix(".tmp")
    tmp.write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, MANIFEST)
    return registry.record_verdict(
        name, "freeze", f"owner's yes: {factory} frozen from {when}", status="forward", owner_ok=True,
        details={"factory_name": factory, "setting": setting, "fingerprint": fingerprint, "start": when})


def register_promoted() -> List[str]:
    """The frozen lab strategies (forward, paper) in StrategyFactory at their frozen setting, so that paper and the
    forward report find them by name after a backend restart."""
    names = []
    for record in registry.all_records():
        if record["status"] in registry.FROZEN:
            names.append(ingest.register(record["versions"][-1]["sheet"], _last(record, "freeze")["details"]["setting"]))
    return names


async def start_paper(name: str, db, engine) -> str:
    """forward -> paper: a paper account of the frozen strategy on the sheet's markets, at the engine's default
    risk (the paper lot rule is live's). engine: paper_trading's PaperTradingEngine."""
    record = registry.load(name)
    if record["status"] != "forward":
        raise ValueError(f"{name} is {record['status']}: only a strategy in forward goes to paper")
    factory = _last(record, "freeze")["details"]["factory_name"]
    markets = record["versions"][-1]["sheet"]["markets"]
    account_id = f"PAPER_{factory}"
    await engine.create_account(db, strategy_name=factory, account_id=account_id, symbols=markets)
    await engine.set_running(db, account_id, True, symbols=markets)
    registry.record_verdict(name, "paper", f"paper account {account_id} started on {', '.join(markets)}",
                            status="paper", details={"account_id": account_id})
    return account_id
