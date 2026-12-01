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
from database.connection import get_database
from strategy_lab import ingest, job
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
    if job.progress()["running"]:
        return {"status": "already_running", "progress": job.progress()}
    if ValidationEngine.get_progress()["running"]:
        return {"status": "validation_running", "message": "A validation is running: the lab never runs next to it"}
    background_tasks.add_task(job.run_all, db, body.strategies if body else None,
                              None, get_settings().live_disabled_strategies)
    return {"status": "started", "deadline": job.deadline(datetime.now(timezone.utc)).isoformat()}


@router.post("/stop", summary="Stop the current lab run")
async def stop_lab():
    if not job.progress()["running"]:
        return {"status": "not_running"}
    job.stop()
    return {"status": "stopping"}


@router.get("/status", summary="Progress of the current or last lab run")
async def lab_status():
    return job.progress()


@router.get("/leaderboard", summary="Every lab strategy with its status and history")
async def lab_leaderboard():
    rows = await asyncio.to_thread(job.leaderboard)
    return {"strategies": rows, "lab_trials": sum(r["trials"] for r in rows)}
