"""Strategy lab API, on the lines of the validation's.

  POST /strategy-lab/import       sheets of strategies_incoming/ into the registry
  POST /strategy-lab/run          search the candidates in the background (all, or {"strategies": [...]})
  POST /strategy-lab/stop         stop a run: the current simulations are killed, saved trades are kept
  GET  /strategy-lab/status       progress of the current or last run
  GET  /strategy-lab/leaderboard  every lab strategy: status, reason, figures, versions and history
Freezing (forward) and paper stay out of the API: they wait for the owner's explicit yes (strategy_lab.promotion).
"""
import asyncio
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends
from pydantic import BaseModel

from config.settings import get_settings
from database import run_state
from database.connection import get_database
from strategy_lab import ingest, job, tune
from strategy_validation.validation_engine import ValidationEngine

router = APIRouter(prefix="/strategy-lab", tags=["Strategy Lab"])


class LabRunRequest(BaseModel):
    strategies: Optional[List[str]] = None


@router.post("/import", summary="Read the sheets of strategies_incoming/")
async def import_sheets():
    reports = await asyncio.to_thread(ingest.ingest_folder)
    return {"reports": reports}


@router.post("/run", summary="Search the candidates in the background")
async def run_lab(background_tasks: BackgroundTasks, body: Optional[LabRunRequest] = None, db=Depends(get_database)):
    if job.is_running():
        return {"status": "already_running"}
    if ValidationEngine.get_progress()["running"]:
        return {"status": "validation_running", "message": "A validation is running: the lab never runs next to it"}
    background_tasks.add_task(job.run_all, db, body.strategies if body else None,
                              None, get_settings().live_disabled_strategies)
    return {"status": "started", "deadline": job.deadline(datetime.now(timezone.utc)).isoformat()}


@router.post("/stop", summary="Stop the current lab run (the next startup does not resume it)")
async def stop_lab(db=Depends(get_database)):
    if not job.is_running():
        return {"status": "not_running"}
    job.stop()
    await run_state.clear(db, job.RUN_KEY)
    return {"status": "stopping"}


@router.get("/status", summary="Progress of the current or last lab run")
async def lab_status():
    return await asyncio.to_thread(job.progress)


@router.get("/leaderboard", summary="Every lab strategy with its status and history")
async def lab_leaderboard():
    rows = await asyncio.to_thread(job.leaderboard)
    return {"strategies": rows, "lab_trials": sum(r["trials"] for r in rows)}


# ── tuning of the bot's own strategies (strategy_lab.tune) ────────────────────

@router.get("/tune/options", summary="Bot strategies the tuning can search, with their parameters")
async def tune_options():
    return {"strategies": await asyncio.to_thread(tune.options)}


@router.post("/tune/run", summary="Tune the chosen bot strategies on every symbol, in the background")
async def tune_run(body: LabRunRequest, background_tasks: BackgroundTasks, db=Depends(get_database)):
    if job.is_running():
        return {"status": "already_running"}
    usable = {o["name"] for o in await asyncio.to_thread(tune.options) if o["usable"]}
    names = [n for n in (body.strategies or []) if n in usable]
    if not names:
        return {"status": "nothing_to_run", "message": "Choose at least one strategy whose parameters apply"}
    background_tasks.add_task(job.run_tune, db, names, get_settings().live_disabled_strategies)
    return {"status": "started", "strategies": names}


@router.get("/tune/results", summary="Tuning verdicts by strategy and symbol")
async def tune_results():
    return {"results": await asyncio.to_thread(tune.results)}
