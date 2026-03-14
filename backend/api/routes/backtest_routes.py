"""
Backtest API routes.
"""
from fastapi import APIRouter, HTTPException, BackgroundTasks, Depends
from typing import List, Dict, Any, Optional
from datetime import datetime, timezone

from config.logging_config import get_logger
from models.backtest_models import (
    BacktestConfigRequest,
    BacktestJobResponse,
    BacktestResultResponse
)
from backtesting.engine import BacktestEngine, BacktestConfig
from backtesting.data_provider import DataProvider
from database.connection import get_database
from motor.motor_asyncio import AsyncIOMotorDatabase

logger = get_logger("backtest_routes")
router = APIRouter(prefix="/backtest", tags=["Backtest"])

# In-memory cache for results when DB unavailable
_result_cache: Dict[str, Any] = {}


async def run_backtest_background(
    job_id: str,
    config: BacktestConfig,
    db: Optional[AsyncIOMotorDatabase]
):
    """
    Background task for backtest execution.
    
    Args:
        job_id: Job identifier
        config: Backtest configuration
        db: Database instance (optional)
    """
    try:
        # Update job status to running
        if db is not None:
            await db.backtest_jobs.update_one(
                {"id": job_id},
                {"$set": {
                    "status": "running",
                    "started_at": datetime.now(timezone.utc).isoformat()
                }}
            )
        
        # Execute backtest
        engine = BacktestEngine(DataProvider())
        result = await engine.run_backtest(config, job_id)
        
        # Save result
        result_dict = result.to_dict()
        
        if db is not None:
            try:
                await db.backtest_results.insert_one(result_dict)
                await db.backtest_jobs.update_one(
                    {"id": job_id},
                    {"$set": {
                        "status": "completed",
                        "completed_at": datetime.now(timezone.utc).isoformat(),
                        "result_id": result.id
                    }}
                )
            except Exception as db_err:
                logger.warning(f"Could not save to DB: {db_err}")
                _result_cache[job_id] = result_dict
        else:
            _result_cache[job_id] = result_dict
        
        logger.info(f"✅ Backtest {job_id} completed successfully")
        
    except Exception as e:
        logger.error(f"❌ Backtest {job_id} failed: {e}")
        
        if db is not None:
            try:
                await db.backtest_jobs.update_one(
                    {"id": job_id},
                    {"$set": {
                        "status": "failed",
                        "error": str(e),
                        "completed_at": datetime.now(timezone.utc).isoformat()
                    }}
                )
            except:
                pass


@router.post("/run", response_model=BacktestJobResponse)
async def start_backtest(
    config: BacktestConfigRequest,
    background_tasks: BackgroundTasks,
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database)
):
    """
    Start a backtest job (asynchronous).
    
    Returns immediately with job ID. Check status with GET /backtest/job/{job_id}.
    """
    import uuid
    
    job_id = str(uuid.uuid4())
    
    # Create backtest config
    bt_config = BacktestConfig(
        strategy_name=config.strategy_name,
        symbol=config.symbol,
        timeframe=config.timeframe,
        start_date=config.start_date,
        end_date=config.end_date,
        initial_capital=config.initial_capital,
        risk_per_trade=config.risk_per_trade,
        parameters=config.parameters
    )
    
    # Save job to database
    if db is not None:
        try:
            job_doc = {
                "id": job_id,
                "strategy_name": config.strategy_name,
                "symbol": config.symbol,
                "timeframe": config.timeframe,
                "status": "pending",
                "created_at": datetime.now(timezone.utc).isoformat()
            }
            await db.backtest_jobs.insert_one(job_doc)
        except Exception as e:
            logger.warning(f"Could not save job to DB: {e}")
    
    # Schedule background task
    background_tasks.add_task(run_backtest_background, job_id, bt_config, db)
    
    logger.info(f"🔄 Backtest job {job_id} scheduled")
    
    return BacktestJobResponse(
        job_id=job_id,
        status="pending",
        message=f"Backtest job created for {config.strategy_name} on {config.symbol}"
    )


@router.post("/run-sync", response_model=BacktestResultResponse)
async def run_backtest_sync(
    config: BacktestConfigRequest,
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database)
):
    """
    Run backtest synchronously (waits for completion).
    
    Use for quick backtests or when you need immediate results.
    """
    import uuid
    
    job_id = str(uuid.uuid4())
    
    # Create backtest config
    bt_config = BacktestConfig(
        strategy_name=config.strategy_name,
        symbol=config.symbol,
        timeframe=config.timeframe,
        start_date=config.start_date,
        end_date=config.end_date,
        initial_capital=config.initial_capital,
        risk_per_trade=config.risk_per_trade,
        parameters=config.parameters
    )
    
    try:
        # Execute backtest synchronously
        engine = BacktestEngine(DataProvider())
        result = await engine.run_backtest(bt_config, job_id)
        
        # Save result to database
        if db is not None:
            try:
                result_dict = result.to_dict()
                await db.backtest_results.insert_one(result_dict)
            except Exception as e:
                logger.warning(f"Could not save result to DB: {e}")
        
        return BacktestResultResponse(**result.to_dict())
        
    except Exception as e:
        logger.error(f"Backtest execution failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/job/{job_id}")
async def get_backtest_job(
    job_id: str,
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database)
):
    """
    Get backtest job status.
    """
    # Check database first
    if db is not None:
        try:
            job = await db.backtest_jobs.find_one({"id": job_id}, {"_id": 0})
            if job:
                return {
                    "success": True,
                    "job": job
                }
        except Exception as e:
            logger.warning(f"DB query failed: {e}")
    
    # Check in-memory cache
    if job_id in _result_cache:
        return {
            "success": True,
            "job": {
                "id": job_id,
                "status": "completed",
                "result_available": True
            }
        }
    
    raise HTTPException(status_code=404, detail=f"Job {job_id} not found")


@router.get("/result/{result_id}", response_model=BacktestResultResponse)
async def get_backtest_result(
    result_id: str,
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database)
):
    """
    Get backtest result by result ID.
    """
    # Check database
    if db is not None:
        try:
            result = await db.backtest_results.find_one({"id": result_id}, {"_id": 0})
            if result:
                return BacktestResultResponse(**result)
        except Exception as e:
            logger.warning(f"DB query failed: {e}")
    
    # Check cache
    for cached in _result_cache.values():
        if cached.get("id") == result_id:
            return BacktestResultResponse(**cached)
    
    raise HTTPException(status_code=404, detail=f"Result {result_id} not found")


@router.get("/results", response_model=List[BacktestResultResponse])
async def list_backtest_results(
    limit: int = 20,
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database)
):
    """
    List recent backtest results.
    """
    results = []
    
    if db is not None:
        try:
            cursor = db.backtest_results.find({}, {"_id": 0}).sort("created_at", -1).limit(limit)
            results = await cursor.to_list(length=limit)
        except Exception as e:
            logger.warning(f"DB query failed: {e}")
    
    # Add cached results if DB unavailable
    if not results and _result_cache:
        results = list(_result_cache.values())[:limit]
    
    return [BacktestResultResponse(**r) for r in results]


# ================================================================
# Backtest configuration persistence
# ================================================================

# In-memory default config
_backtest_config: Dict[str, Any] = {
    "strategy_name": "SMC_ICT_BEST",
    "symbol": "EURUSD",
    "timeframe": "M15",
    "start_date": "2025-12-01",
    "end_date": "2025-12-31",
    "initial_capital": 10000,
    "risk_per_trade": 0.5,
}


@router.get("/config")
async def get_backtest_config(
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database),
):
    """Return the saved backtest configuration."""
    global _backtest_config

    if db is not None:
        try:
            doc = await db.user_settings.find_one({"key": "backtest_config"})
            if doc and "value" in doc:
                _backtest_config = {**_backtest_config, **doc["value"]}
        except Exception:
            pass

    return _backtest_config


@router.post("/config")
async def save_backtest_config(
    body: Dict[str, Any],
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database),
):
    """Persist the user's backtest configuration."""
    global _backtest_config
    _backtest_config = {**_backtest_config, **body}

    if db is not None:
        try:
            await db.user_settings.update_one(
                {"key": "backtest_config"},
                {"$set": {"key": "backtest_config", "value": _backtest_config}},
                upsert=True,
            )
        except Exception as e:
            logger.warning(f"Could not persist backtest config: {e}")

    return {"success": True}


@router.post("/walk-forward")
async def run_walk_forward_backtest(
    config: BacktestConfigRequest,
    background_tasks: BackgroundTasks,
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database),
):
    """
    Run a walk-forward backtest.
    Splits the date range into windows and trains / tests sequentially.
    """
    import uuid

    job_id = str(uuid.uuid4())

    bt_config = BacktestConfig(
        strategy_name=config.strategy_name,
        symbol=config.symbol,
        timeframe=config.timeframe,
        start_date=config.start_date,
        end_date=config.end_date,
        initial_capital=config.initial_capital,
        risk_per_trade=config.risk_per_trade,
        parameters={**(config.parameters or {}), "walk_forward": True},
    )

    if db is not None:
        try:
            await db.backtest_jobs.insert_one({
                "id": job_id,
                "strategy_name": config.strategy_name,
                "symbol": config.symbol,
                "timeframe": config.timeframe,
                "type": "walk_forward",
                "status": "pending",
                "created_at": datetime.now(timezone.utc).isoformat(),
            })
        except Exception as e:
            logger.warning(f"Could not save WF job: {e}")

    background_tasks.add_task(run_backtest_background, job_id, bt_config, db)

    return {
        "success": True,
        "job_id": job_id,
        "message": f"Walk-forward backtest started for {config.strategy_name} on {config.symbol}",
    }
