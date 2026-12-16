"""The validation page's reports by botcore (owner 2026-12-15: "lance tout").

botcore reports (rust/src/reports.rs `page`, identical to the Python reports on the stored data: step 4 of the port,
research/rust_port/py_reports.py) computes PBO, the optimiser's BH summary, the forward test, the accounts replay and
the best strategy per symbol from the documents the reports' own queries read (research/rust_port/reports_dump.sh,
QUERIES here). /forward, /pbo and /portfolio answer with Rust's when the mode is "rust" (default), with Python's
when botcore fails or the mode is "python"; one botcore call serves a page load (FRESH seconds). Each night after the
validation, Python computes them again at the same time and both are held against each other (run_state CHECK_KEY,
Telegram). The best strategy per symbol that live and paper start from stays Python's (shadows only, there).
"""
import json
import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from database import run_state
from strategy_validation.rust_shadow import _botcore, engine_mode
from trading.rust_pipe import clean, first_differences

logger = logging.getLogger("validation_engine")

ENGINE_KEY = "reports_engine"
CHECK_KEY = "reports_python_check_last"
FRESH = 60
TIMEOUT = 120


def _queries() -> Dict[str, tuple]:
    """reports_dump.sh's: collection, filter, fields, sort, limit (the repositories' to_list(5000) where they have one)."""
    from strategy_validation.forward_test import FORWARD_START
    return {
        "weekly": ("strategy_validations", {"weekly_returns": {"$exists": True}, "error": None,
                                            "tests.in_sample_trades": {"$gte": 30}}, ["weekly_returns"], None, 5000),
        "bh_rows": ("strategy_validations", {"optimizer.p_value": {"$type": "number"}},
                    ["strategy_name", "symbol", "optimizer.p_value", "optimizer.verdict"], None, 5000),
        "results": ("strategy_validations", {}, ["strategy_name", "symbol", "optimizer"],
                    [("tests.walk_forward_sharpe", -1)], 5000),
        "accounts": ("paper_accounts", {}, ["strategy", "initial_balance", "account_id", "assignments"], None, None),
        "fwd_trades": ("paper_trades", {"opened_at": {"$gte": FORWARD_START}},
                       ["strategy", "symbol", "profit", "closed_at", "account_id"], [("closed_at", 1)], None),
        "rpt": ("strategy_validations", {"controls.return_per_trade": {"$exists": True}},
                ["strategy_name", "symbol", "validated_at", "controls.return_per_trade", "controls.r_per_trade", "tests"],
                None, None),
        "outcomes": ("paper_signal_outcomes", {}, ["gate", "closed_at", "r"], None, None),
        "excursions": ("trade_excursions", {}, ["source", "strategy", "mae_r", "mfe_r", "r", "account_id"], None, None),
        "portfolio": ("strategy_validations", {"portfolio_trades": {"$exists": True}, "error": None},
                      ["strategy_name", "symbol", "validated_at", "data_range", "portfolio_trades"], None, None),
    }


async def inputs(db, now: datetime) -> Dict[str, Any]:
    """What botcore reports reads: the queries' documents and py_reports.py's context."""
    from config.settings import get_settings
    from strategies.strategy_factory import StrategyFactory
    from strategy_validation import best_per_symbol as bps
    from strategy_validation import forward_test as fwd
    from strategy_validation import validator

    files = {}
    for name, (c, q, fields, sort, limit) in _queries().items():
        cursor = db[c].find(q, {f: 1 for f in fields})
        if sort:
            cursor = cursor.sort(sort)
        files[name] = clean(await cursor.to_list(limit))
    disabled = get_settings().live_disabled_strategies
    names = {a.get("strategy", "") for a in files["accounts"]} | {t.get("strategy", "") for t in files["fwd_trades"]}
    names |= {StrategyFactory.resolve_name(v["strategy_name"]) for v in files["rpt"]}
    context = {"now": now.isoformat(), "n_validation_trials": validator.N_VALIDATION_TRIALS,
               "available": bps.live_available_strategies(disabled), "frozen": fwd.load_manifest(),
               "fingerprints": {n: fwd.strategy_fingerprint(n) for n in sorted(names)}}
    return {"context": context, "files": files}


async def rust_page(db, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Every report by botcore; RuntimeError when it fails."""
    data = await inputs(db, now or datetime.now(timezone.utc))
    return await _botcore(["reports"], TIMEOUT, stdin=json.dumps(data, allow_nan=False).encode())


_cache: Dict[str, Any] = {"at": 0.0, "page": None}


async def report(db, name: str) -> Optional[Any]:
    """Rust's report `name` (forward, pbo, portfolio) for the page; None: Python answers (mode python, or botcore
    failed, logged)."""
    if await engine_mode(db, ENGINE_KEY) != "rust":
        return None
    if _cache["page"] is None or time.monotonic() - _cache["at"] > FRESH:
        try:
            _cache["page"], _cache["at"] = await rust_page(db), time.monotonic()
        except Exception as e:
            logger.warning(f"[Reports] botcore failed, Python answers: {e!r}")
            return None
    return _cache["page"].get(name)


async def python_check(db) -> Optional[Dict[str, Any]]:
    """The page's reports by Python and by botcore at the same time, held against each other (each night)."""
    if await engine_mode(db, ENGINE_KEY) != "rust":
        return None
    import asyncio

    import numpy as np

    from database.repositories.validation_repository import ValidationRepository
    from strategy_validation.forward_test import forward_report
    from strategy_validation.performance_calculator import compute_pbo
    from strategy_validation.portfolio import portfolio_report

    now = datetime.now(timezone.utc)
    try:
        rust = await rust_page(db, now)
    except Exception as e:
        result = {"at": now.isoformat(), "status": "rust_error", "error": repr(e)[:300]}
    else:
        rows = await ValidationRepository(db).get_weekly_returns()
        weeks = sorted({week for row in rows for week in row})
        matrix = np.array([[row.get(week, 0.0) for row in rows] for week in weeks]).reshape(len(weeks), len(rows))
        python = {"pbo": await asyncio.to_thread(compute_pbo, matrix), "forward": await forward_report(db, now=now),
                  "portfolio": await portfolio_report(db)}
        diffs = []
        for k, v in python.items():
            diffs += [f"{k}{d}" for d in first_differences(rust.get(k), clean(v))]
        result = {"at": now.isoformat(), "status": "different" if diffs else "identical", "differences": diffs[:10]}
    await run_state.save(db, CHECK_KEY, result)
    logger.info(f"[Reports] Python check of the Rust reports: {result['status']} {result.get('differences') or result.get('error') or ''}")
    from trading.daily_check import _telegram
    await _telegram(f"🦀 Rapports de la page validation en Rust, vérifiés par Python : {result['status']}"
                    + "".join(f"\n{d}" for d in (result.get("differences") or [result.get("error", "")])[:5] if d))
    return result
