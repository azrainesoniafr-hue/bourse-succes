"""
Strategy Validation API routes.

Endpoints:
  POST /strategy-validation/run              — launch all validations (background)
  GET  /strategy-validation/status           — progress of current/last run
  GET  /strategy-validation/results          — all results from DB (filterable)
  GET  /strategy-validation/leaderboard      — top pairs by their own WF Sharpe
  GET  /strategy-validation/charts/{strategy}/{symbol} — chart data
"""
import asyncio

import numpy as np
from fastapi import APIRouter, HTTPException, BackgroundTasks, Depends, Query
from typing import Optional, List
from pydantic import BaseModel
from motor.motor_asyncio import AsyncIOMotorDatabase

from config.logging_config import get_logger
from database.connection import get_database
from database import run_state
from strategy_validation.validation_engine import (
    RUN_KEY,
    get_validation_engine,
    ValidationEngine,
    get_validation_strategy_options,
    get_validation_symbols,
)
from database.repositories.validation_repository import ValidationRepository
from strategy_validation.forward_test import forward_report
from strategy_validation.optimizer import benjamini_hochberg
from strategy_validation.performance_calculator import compute_pbo
from strategy_validation.portfolio import portfolio_report
from strategy_validation import rust_reports

logger = get_logger("validation_routes")
router = APIRouter(prefix="/strategy-validation", tags=["Strategy Validation"])


async def _optimizer_bh(repo: ValidationRepository, docs: List[dict]) -> dict:
    """Marks on each doc whether its optimiser p-value survives Benjamini-Hochberg (q 0.10) across every stored pair
    the optimiser judged (a filter on the page never shrinks that family), and returns the counts over that family."""
    rows = await repo.get_optimizer_p_values()
    keep = benjamini_hochberg([r["optimizer"]["p_value"] for r in rows])
    survivors = {(r["strategy_name"], r["symbol"]) for r, ok in zip(rows, keep) if ok}
    candidates = {(r["strategy_name"], r["symbol"]) for r in rows if r["optimizer"].get("verdict") == "candidate"}
    for doc in docs:
        if isinstance(doc.get("optimizer"), dict) and doc["optimizer"].get("p_value") is not None:
            doc["optimizer"]["bh_survives"] = (doc.get("strategy_name"), doc.get("symbol")) in survivors
    return {"pairs": len(rows), "candidates": len(candidates), "bh_survivors": len(survivors),
            "candidates_surviving_bh": len(candidates & survivors)}


class RunStrategyRequest(BaseModel):
    strategies: Optional[List[str]] = None   # None = all but SLOW_STRATEGIES
    symbols:    Optional[List[str]] = None   # None = all symbols


# ── POST /run ────────────────────────────────────────────────────────────────

@router.post("/run", summary="Launch strategy validations (all or selected)")
async def run_validations(
    background_tasks: BackgroundTasks,
    body: Optional[RunStrategyRequest] = None,
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database),
):
    """
    Start a background job that validates strategy × symbol combinations.
    Optionally pass { "strategies": [...], "symbols": [...] } to run a subset.
    Returns immediately.  Poll /status for progress.
    """
    engine = get_validation_engine()
    if ValidationEngine.get_progress()["running"]:
        return {
            "status": "already_running",
            "message": "Validation is already in progress — poll /status for updates",
            "progress": ValidationEngine.get_progress(),
        }

    strategies = body.strategies if body else None
    symbols    = body.symbols    if body else None

    background_tasks.add_task(_run_all_bg, engine, db, strategies, symbols)
    label = f"{len(strategies)} strategies" if strategies else "all strategies but the slow ones"
    return {
        "status": "started",
        "message": f"Validation started ({label}) — poll /status for updates",
    }


# ── POST /stop ────────────────────────────────────────────────────────────────

@router.post("/stop", summary="Force-stop an in-progress validation run")
async def stop_validations(db: Optional[AsyncIOMotorDatabase] = Depends(get_database)):
    """
    Stop the running validation: the current test is killed, and the next startup does not resume it.
    """
    prog = ValidationEngine.get_progress()
    if not prog["running"]:
        return {"status": "not_running", "message": "No validation is currently running"}
    # Signal stop by setting running=False — engine checks this between tests
    ValidationEngine._progress["running"] = False
    ValidationEngine._progress["current"] = "Stopping…"
    get_validation_engine().stop_current()
    await run_state.clear(db, RUN_KEY)
    return {"status": "stopping", "message": "Stop signal sent"}


async def _run_all_bg(engine, db, strategies=None, symbols=None) -> None:
    try:
        await engine.run_all(db, strategies=strategies, symbols=symbols)
    except Exception as e:
        logger.error(f"[validation_routes] Background run failed: {e}")


# ── GET /options ─────────────────────────────────────────────────────────────

@router.get("/options", summary="Available validation strategies and symbols")
async def get_validation_options():
    return {
        "strategies": get_validation_strategy_options(),
        "symbols": get_validation_symbols(),
    }


# ── GET /status ──────────────────────────────────────────────────────────────

@router.get("/status", summary="Progress of current validation run")
async def get_status():
    """Return current validation progress (total, done, running, current test)."""
    return ValidationEngine.get_progress()


# ── GET /forward ──────────────────────────────────────────────────────────────

@router.get("/forward", summary="Forward test: paper trades opened after the strategies were frozen")
async def get_forward_test(db: Optional[AsyncIOMotorDatabase] = Depends(get_database)):
    if db is None:
        raise HTTPException(status_code=503, detail="Database not available")
    rust = await rust_reports.report(db, "forward")
    return rust if rust is not None else await forward_report(db)


# ── GET /pbo ─────────────────────────────────────────────────────────────────

@router.get("/pbo", summary="Probability of backtest overfitting across the validated pairs")
async def get_pbo(db: Optional[AsyncIOMotorDatabase] = Depends(get_database)):
    if db is None:
        raise HTTPException(status_code=503, detail="Database not available")
    rust = await rust_reports.report(db, "pbo")
    if rust is not None:
        return rust
    rows = await ValidationRepository(db).get_weekly_returns()
    weeks = sorted({week for row in rows for week in row})
    matrix = np.array([[row.get(week, 0.0) for row in rows] for week in weeks]).reshape(len(weeks), len(rows))
    return await asyncio.to_thread(compute_pbo, matrix)


# ── GET /portfolio ───────────────────────────────────────────────────────────

@router.get("/portfolio", summary="Each strategy's pairs replayed as one paper account (3 positions, correlation)")
async def get_portfolio(db: Optional[AsyncIOMotorDatabase] = Depends(get_database)):
    if db is None:
        raise HTTPException(status_code=503, detail="Database not available")
    rust = await rust_reports.report(db, "portfolio")
    return rust if rust is not None else await portfolio_report(db)


# ── GET /results ─────────────────────────────────────────────────────────────

@router.get("/results", summary="All validation results")
async def get_results(
    strategy: Optional[str] = Query(None, description="Filter by strategy name"),
    symbol:   Optional[str] = Query(None, description="Filter by symbol"),
    approved: Optional[bool] = Query(None, description="Filter by approval status"),
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database),
):
    """
    Return all validation results from MongoDB.
    Optional filters: strategy, symbol, approved.
    """
    if db is None:
        raise HTTPException(status_code=503, detail="Database not available")

    repo = ValidationRepository(db)
    results = await repo.get_all(
        strategy_name=strategy,
        symbol=symbol,
        approved_filter=approved,   # None → all, True → approved, False → failed
    )
    summary = await _optimizer_bh(repo, results)
    return {"count": len(results), "results": results, "optimizer_summary": summary}


# ── GET /leaderboard ─────────────────────────────────────────────────────────

@router.get("/leaderboard", summary="Top strategy × symbol pairs by their own walk-forward Sharpe")
async def get_leaderboard(
    limit: int = Query(5, ge=1, le=20, description="Number of pairs to return"),
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database),
):
    """Return the top pairs, each ranked on its own walk-forward Sharpe ratio."""
    if db is None:
        raise HTTPException(status_code=503, detail="Database not available")

    repo = ValidationRepository(db)
    leaderboard = await repo.get_leaderboard(limit=limit)
    return {"count": len(leaderboard), "leaderboard": leaderboard}


# ── GET /charts/{strategy_name}/{symbol} ─────────────────────────────────────

@router.get(
    "/charts/{strategy_name}/{symbol}",
    summary="Chart data for one strategy × symbol",
)
async def get_chart_data(
    strategy_name: str,
    symbol: str,
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database),
):
    """
    Return Recharts-ready data for a specific strategy × symbol:
      - wf_window_sharpes: list of OOS Sharpe per rolling window
      - equity_curve:      cumulative equity from in-sample simulation
      - tests:             all validation metrics
    """
    if db is None:
        raise HTTPException(status_code=503, detail="Database not available")

    repo = ValidationRepository(db)
    data = await repo.get_chart_data(strategy_name, symbol)
    if data is None:
        raise HTTPException(
            status_code=404,
            detail=f"No validation data for {strategy_name} / {symbol}",
        )
    await _optimizer_bh(repo, [data])
    return data


# ── GET /run-single/{strategy}/{symbol} ─────────────────────────────────────

@router.post(
    "/run-single/{strategy_name}/{symbol}",
    summary="Validate a single strategy × symbol pair",
)
async def run_single(
    strategy_name: str,
    symbol: str,
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database),
):
    """Run validation for one strategy × symbol (synchronous, may take 30–120s)."""
    engine = get_validation_engine()
    try:
        result = await engine.run_single(strategy_name, symbol, db)
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
