"""Registry of the lab's strategies: one JSON file of truth per strategy in strategy_lab/registry/.

A file holds the strategy's sheets (one per version: source, economic idea, rules, parameters with min, max, step,
default and justification, markets, timeframes), its status, and the history of every verdict with its written
reason. There is no "live" status: live stays a manual decision of the owner. Statuses move only along TRANSITIONS;
a rejected strategy comes back only as a new version, and a strategy in forward or paper cannot get a new version
(its frozen code would change under it).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

try:
    import fcntl
except ImportError:   # Windows checkout: the backend and the tests run on Linux
    fcntl = None

REGISTRY_DIR = Path(__file__).with_name("registry")
TUNE_DIR = Path(__file__).with_name("tune")   # strategy_lab.tune's results, one file per bot strategy

STATUSES = ("to_clarify", "candidate", "rejected", "validated", "forward", "paper")
NEW_VERSION_STATUSES = ("to_clarify", "candidate")
TRANSITIONS: Dict[str, frozenset] = {
    "to_clarify": frozenset({"rejected"}),   # clarified rules are a new version
    "candidate": frozenset({"to_clarify", "rejected", "validated"}),
    "validated": frozenset({"forward", "rejected"}),
    "forward": frozenset({"paper", "rejected"}),
    "paper": frozenset({"rejected"}),
    "rejected": frozenset(),
}
OWNER_ONLY = frozenset({"forward"})   # the hash goes into frozen_strategies.json only after the owner says yes
FROZEN = frozenset({"forward", "paper"})
MAX_PARAMETERS = 6
MAX_VALUES = 12                        # discrete values a parameter may take
MIN_REASON = 10


class Parameter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    min: float
    max: float
    step: float = Field(gt=0)
    default: float                     # the sheet's own setting: "no improvement, keep it" is a valid result
    justification: str = Field(min_length=MIN_REASON)

    @model_validator(mode="after")
    def _grid(self) -> "Parameter":
        if not self.min < self.max:
            raise ValueError(f"min {self.min} must be below max {self.max}")
        steps = (self.max - self.min) / self.step
        if abs(steps - round(steps)) > 1e-9 or round(steps) + 1 > MAX_VALUES:
            raise ValueError(f"(max - min) / step must be a whole number of steps, at most {MAX_VALUES} values")
        k = (self.default - self.min) / self.step
        if not self.min <= self.default <= self.max or abs(k - round(k)) > 1e-9:
            raise ValueError(f"default {self.default} is not on the grid {self.min}..{self.max} by {self.step}")
        return self


class Sheet(BaseModel):
    """What the registry keeps of a sheet; ingest.py checks the rules themselves."""
    model_config = ConfigDict(extra="forbid")
    name: str = Field(pattern=r"^[A-Z][A-Z0-9_]{2,39}$")
    source: str = Field(pattern=r"^https?://\S+$")
    idea: str = Field(min_length=20)   # the economic reason the edge should exist
    rules: Dict[str, Any] = Field(min_length=1)
    parameters: Dict[str, Parameter] = Field(max_length=MAX_PARAMETERS)
    markets: List[str] = Field(min_length=1)
    timeframes: List[str] = Field(min_length=1)


def fingerprint(sheet: Dict[str, Any]) -> str:
    """Hash of the sheet's content, the same for the same content whatever the key order."""
    return hashlib.sha256(json.dumps(sheet, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _path(name: str) -> Path:
    if not re.fullmatch(r"[A-Z][A-Z0-9_]{2,39}", name):   # never a path outside the registry
        raise ValueError(f"invalid strategy name {name!r}")
    return REGISTRY_DIR / f"{name}.json"


@contextmanager
def _locked() -> Iterator[None]:
    """One writer at a time: the lab's job runs in a child process next to the API."""
    REGISTRY_DIR.mkdir(parents=True, exist_ok=True)
    with open(REGISTRY_DIR / ".lock", "w") as fh:
        if fcntl:
            fcntl.flock(fh, fcntl.LOCK_EX)
        yield


def _write(record: Dict[str, Any]) -> None:
    path = _path(record["name"])
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)   # a crash mid-write never leaves half a file of truth


def _check_reason(reason: str) -> str:
    reason = (reason or "").strip()
    if len(reason) < MIN_REASON:
        raise ValueError(f"a written reason of {MIN_REASON} characters or more is required")
    return reason


def load(name: str) -> Dict[str, Any]:
    path = _path(name)
    if not path.exists():
        raise KeyError(f"no strategy {name!r} in the registry")
    return json.loads(path.read_text(encoding="utf-8"))


def all_records() -> List[Dict[str, Any]]:
    if not REGISTRY_DIR.exists():
        return []
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(REGISTRY_DIR.glob("*.json"))]


def trials_total(records: Optional[List[Dict[str, Any]]] = None) -> int:
    """Every trial the lab has made (one setting on one market), from the verdicts' details. Without records: the
    sheets' and the tuning of the bot's own strategies (strategy_lab/tune/)."""
    sheets = sum(int(h["details"].get("trials", 0)) for r in (all_records() if records is None else records)
                 for h in r["history"])
    if records is not None or not TUNE_DIR.exists():
        return sheets
    return sheets + sum(int(h.get("trials", 0)) for p in TUNE_DIR.glob("*.json")
                        for h in json.loads(p.read_text(encoding="utf-8"))["history"])


def submit(sheet: Dict[str, Any], status: str, reason: str) -> Dict[str, Any]:
    """A new strategy, or a new version of one, at status candidate or to_clarify."""
    if status not in NEW_VERSION_STATUSES:
        raise ValueError(f"a new version starts as {' or '.join(NEW_VERSION_STATUSES)}, not {status!r}")
    reason = _check_reason(reason)
    clean = Sheet.model_validate(sheet).model_dump(mode="json")
    digest = fingerprint(clean)
    with _locked():
        path = _path(clean["name"])
        record = (json.loads(path.read_text(encoding="utf-8")) if path.exists()
                  else {"name": clean["name"], "status": None, "versions": [], "history": []})
        if record["status"] in FROZEN:
            raise ValueError(f"{clean['name']} is in {record['status']}: reject it first, with a reason")
        if record["versions"] and record["versions"][-1]["fingerprint"] == digest:
            raise ValueError(f"{clean['name']}: the sheet is unchanged since version {len(record['versions'])}")
        version = len(record["versions"]) + 1
        record["versions"].append({"version": version, "at": _now(), "fingerprint": digest, "sheet": clean})
        record["history"].append({"at": _now(), "version": version, "verdict": "submitted",
                                  "status_from": record["status"], "status_to": status, "reason": reason,
                                  "details": {}})
        record["status"] = status
        _write(record)
    return record


def record_verdict(name: str, verdict: str, reason: str, status: Optional[str] = None,
                   details: Optional[Dict[str, Any]] = None, owner_ok: bool = False) -> Dict[str, Any]:
    """A verdict on the current version, with its reason; it moves the status when `status` is given.

    owner_ok: the owner said yes in so many words; moving to forward needs it."""
    reason = _check_reason(reason)
    if not (verdict or "").strip():
        raise ValueError("a verdict is required")
    with _locked():
        record = load(name)
        current = record["status"]
        if status is not None and status != current:
            if status not in STATUSES:
                raise ValueError(f"unknown status {status!r}: statuses are {', '.join(STATUSES)} (live is manual)")
            if status not in TRANSITIONS[current]:
                raise ValueError(f"{name}: {current} cannot move to {status}")
            if status in OWNER_ONLY and not owner_ok:
                raise ValueError(f"{name}: moving to {status} needs the owner's explicit yes")
        record["history"].append({"at": _now(), "version": len(record["versions"]), "verdict": verdict.strip(),
                                  "status_from": current, "status_to": status or current, "reason": reason,
                                  "details": details or {}})
        record["status"] = status or current
        _write(record)
    return record
