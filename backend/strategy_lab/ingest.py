"""Sheets of strategies_incoming/ into the registry, and a registered BaseStrategy for the ones that can be tested.

What happens to a sheet:
- refused (not registered; moved to refused/ with a .why.txt): not a valid sheet, no stop or no target, a fixed
  risk-reward target (an "rr" target, or a stop and a target both in ATR: the target is then a fixed multiple of
  the stop), or a series read from a later bar (negative shift);
- to_clarify (registered, never tested): rules outside the lab's vocabulary (adapter.Rules), open questions, a
  parameter undeclared or never used, a market without validation data;
- candidate (registered, and in StrategyFactory as LAB_<NAME> at the sheet's own setting).
Processed sheets go to done/. strategies_incoming/README.md describes the format.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
from pydantic import ValidationError

from strategies.strategy_factory import StrategyFactory
from strategy_validation.validation_engine import SYMBOLS

from . import registry
from .adapter import HHMM, NEEDS_N, WINDOWS, LabStrategy, Level, Rules, minutes

logger = logging.getLogger("strategy_lab.ingest")

INCOMING = Path(__file__).resolve().parents[1] / "strategies_incoming"
PREFIX = "LAB_"
MAX_CONFIGS = 100   # settings in a sheet's grid: the search simulates every one on every market
RR_KEYS = frozenset({"rr", "risk_reward", "rr_ratio", "risk_reward_ratio"})


def _errors(exc: ValidationError, where: str) -> List[str]:
    return [f"{where}.{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()]


def grid(p: Dict[str, Any]) -> np.ndarray:
    return np.arange(p["min"], p["max"] + p["step"] / 2, p["step"])


def refusals(sheet: Dict[str, Any]) -> List[str]:
    """Why the sheet is refused outright; empty when it may enter the registry."""
    try:
        registry.Sheet.model_validate(sheet)
    except ValidationError as exc:
        return _errors(exc, "sheet")
    rules, out = sheet["rules"], []
    stop, target = rules.get("stop"), rules.get("target")
    if not stop or not target:
        out.append("no stop or no target computed before the entry")
    for key, spec in (("stop", stop), ("target", target)):
        if isinstance(spec, dict) and RR_KEYS & set(spec):
            out.append(f"{key}: fixed risk-reward ({', '.join(sorted(RR_KEYS & set(spec)))})")
    if isinstance(stop, dict) and isinstance(target, dict) and "atr" in stop and "atr" in target:
        out.append("stop and target both in ATR: the target is a fixed multiple of the stop (fixed risk-reward)")
    series = rules.get("series")
    for name, s in (series.items() if isinstance(series, dict) else ()):
        if isinstance(s, dict) and isinstance(s.get("shift"), (int, float)) and s["shift"] < 0:
            out.append(f"series {name}: a negative shift reads a later bar")
    return out


def issues(sheet: Dict[str, Any]) -> List[str]:
    """What keeps a valid sheet from being tested: each one is a question for the owner (to_clarify)."""
    try:
        r = Rules.model_validate(sheet["rules"])
    except ValidationError as exc:
        return _errors(exc, "rules")
    params, names, used = sheet["parameters"], set(r.series), set()
    out = [f"open question: {q}" for q in r.open_questions]

    def ref(x: Any, where: str, whole: bool = False, positive: bool = False) -> bool:
        """True when x is a "$parameter" (checked here); False for a plain value."""
        if not (isinstance(x, str) and x.startswith("$")):
            return False
        used.add(x[1:])
        if x[1:] not in params:
            out.append(f"{where}: {x} is not a declared parameter")
        else:
            values = grid(params[x[1:]])
            if whole and not all(float(v).is_integer() and v >= 1 for v in values):
                out.append(f"{where}: {x} must take whole values of 1 or more")
            if positive and not (values > 0).all():
                out.append(f"{where}: {x} must stay above 0")
        return True

    def whole(x: Any) -> bool:
        return isinstance(x, int) and x >= 1

    for name, s in r.series.items():
        where = f"series {name}"
        if s.fn in NEEDS_N:
            if s.n is None:
                out.append(f"{where}: {s.fn} needs n")
            elif not ref(s.n, where, whole=True) and not whole(s.n):
                out.append(f"{where}: n must be a whole number of 1 or more")
        elif s.n is not None:
            out.append(f"{where}: {s.fn} takes no n")
        if s.fn in WINDOWS:
            if not (s.start and s.end) or minutes(s.start) >= minutes(s.end) or minutes(s.start) % 15 or minutes(s.end) % 15:
                out.append(f"{where}: needs start before end on the same day, in quarter hours (server clock)")
            if s.tf != "M15" or s.shift:
                out.append(f"{where}: a window is read on M15, without shift")
        elif s.start or s.end:
            out.append(f"{where}: {s.fn} takes no start or end")
        if s.tf not in sheet["timeframes"]:
            out.append(f"{where}: timeframe {s.tf} is not in the sheet's timeframes")
    if not r.long and not r.short:
        out.append("no entry rule, long or short")
    for side, conds in (("long", r.long), ("short", r.short)):
        for a, _, b in conds or []:
            for x in (a, b):
                if isinstance(x, str) and not ref(x, side) and x not in names:
                    out.append(f"{side}: {x!r} is not a series of the sheet")
    for key, spec in (("stop", r.stop), ("target", r.target)):
        if isinstance(spec, Level):
            out += [f"{key}: {x!r} is not a series of the sheet" for x in (spec.long, spec.short) if x not in names]
        else:
            if spec.atr not in names or r.series[spec.atr].fn != "atr":
                out.append(f"{key}: {spec.atr!r} is not an atr series of the sheet")
            if not ref(spec.mult, key, positive=True) and not (isinstance(spec.mult, float) and spec.mult > 0):
                out.append(f"{key}: mult must be above 0")
    if r.exit_after_bars is not None and not ref(r.exit_after_bars, "exit_after_bars", whole=True) \
            and not whole(r.exit_after_bars):
        out.append("exit_after_bars must be a whole number of 1 or more")
    for a, b in r.hours or []:
        if not (re.match(HHMM, a) and re.match(HHMM, b)) or minutes(a) >= minutes(b):
            out.append(f"hours {a}-{b}: HH:MM, start before end on the same day (server clock)")
    out += [f"parameter {p} is declared but never used" for p in sorted(set(params) - used)]
    n_settings = int(np.prod([len(grid(p)) for p in params.values()])) if params else 1
    if n_settings > MAX_CONFIGS:
        out.append(f"{n_settings} settings in the grid (at most {MAX_CONFIGS}): fewer values or parameters")
    if "M15" not in sheet["timeframes"]:
        out.append("timeframes must include M15: the validator steps through M15 bars")
    out += [f"market {m} has no data in the validation" for m in sheet["markets"] if m not in SYMBOLS]
    return out


def register(sheet: Dict[str, Any], params: Optional[Dict[str, float]] = None) -> str:
    """A BaseStrategy class for the sheet at a setting, in StrategyFactory: LAB_<NAME> at the sheet's defaults,
    LAB_<NAME>__<hash> at any other setting of its grid."""
    rules = Rules.model_validate(sheet["rules"])
    declared = sheet["parameters"]
    defaults = {k: v["default"] for k, v in declared.items()}
    params = params or {}
    for k, v in params.items():
        if k not in declared or not np.isclose(grid(declared[k]), v).any():
            raise ValueError(f"{sheet['name']}: {k}={v} is not on a declared parameter's grid")
    chosen = {**defaults, **params}
    name = PREFIX + sheet["name"] + ("" if chosen == defaults else "__" + registry.fingerprint(chosen)[:8])
    cls = type(f"Lab_{name}", (LabStrategy,), {"SHEET_NAME": sheet["name"], "SHEET": sheet, "RULES": rules,
                                                "PARAMS": chosen, "MAX_SIGNALS_PER_DAY": rules.max_per_day})
    StrategyFactory.register(name)(cls)
    StrategyFactory._RUNTIME_SPECS[name] = {}   # higher timeframes are built from the M15 bars it is given
    StrategyFactory._STRATEGY_INDICATOR_MAP[name] = {k: False for k in StrategyFactory._FALLBACK_INDICATOR_DEFAULTS}
    return name


def _move(path: Path, folder: str) -> Path:
    dest = path.parent / folder / path.name
    dest.parent.mkdir(exist_ok=True)
    if dest.exists():   # the same file name sent again later
        dest = dest.with_name(f"{path.stem}.{datetime.now(timezone.utc):%Y%m%dT%H%M%S}{path.suffix}")
    shutil.move(str(path), str(dest))
    return dest


def _refuse(path: Path, reasons: List[str]) -> Dict[str, Any]:
    dest = _move(path, "refused")
    dest.with_name(dest.name + ".why.txt").write_text("\n".join(reasons) + "\n", encoding="utf-8")
    logger.info(f"[Lab] {path.name} refused: {'; '.join(reasons)}")
    return {"file": path.name, "outcome": "refused", "reasons": reasons, "factory_name": None}


def ingest_file(path: Path) -> Dict[str, Any]:
    try:
        sheet = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return _refuse(path, [f"not a readable JSON file: {exc}"])
    if not isinstance(sheet, dict):
        return _refuse(path, ["a sheet is a JSON object"])
    bad = refusals(sheet)
    if bad:
        return _refuse(path, bad)
    todo = issues(sheet)
    status = "to_clarify" if todo else "candidate"
    reason = ("to clarify before any test: " + "; ".join(todo)) if todo else f"imported from {path.name}"
    try:
        registry.submit(sheet, status, reason)
    except ValueError as exc:   # unchanged sheet, or a strategy in forward or paper
        return _refuse(path, [str(exc)])
    factory_name = register(sheet) if status == "candidate" else None
    _move(path, "done")
    logger.info(f"[Lab] {path.name}: {sheet['name']} is {status}" + (f" ({'; '.join(todo)})" if todo else ""))
    return {"file": path.name, "outcome": status, "reasons": todo, "factory_name": factory_name}


def ingest_folder(folder: Optional[Path] = None) -> List[Dict[str, Any]]:
    return [ingest_file(p) for p in sorted((folder or INCOMING).glob("*.json"))]
