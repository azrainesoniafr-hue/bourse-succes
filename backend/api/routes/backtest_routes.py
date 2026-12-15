"""
Backtest API routes.
"""
from fastapi import APIRouter, HTTPException, BackgroundTasks, Depends
from dataclasses import asdict
from typing import List, Dict, Any, Optional
from datetime import datetime, timezone
import asyncio
import uuid

from config.logging_config import get_logger
from models.backtest_models import (
    BacktestConfigRequest,
    BacktestJobResponse,
    BacktestResultResponse
)
from backtesting.engine import BacktestEngine, BacktestConfig
from backtesting.data_provider import make_backtest_data_provider
from database.connection import get_database
from motor.motor_asyncio import AsyncIOMotorDatabase

logger = get_logger("backtest_routes")
router = APIRouter(prefix="/backtest", tags=["Backtest"])

# In-memory cache for results when DB unavailable
_result_cache: Dict[str, Any] = {}


def _get_walk_forward_runner():
    """Load the optional walk-forward runner lazily so it cannot crash API startup."""
    try:
        # mitnick_backtest_walk_forward.py uses FTMO_SMC_ICT_BEST.py from same dir
        from mitnick_backtest_walk_forward import BacktestWalkForward
    except Exception as e:
        logger.error(f"Walk-forward module unavailable: {e}")
        raise RuntimeError(f"Walk-forward module unavailable: {e}") from e
    return BacktestWalkForward


def _build_job_doc(job_id: str, config: BacktestConfigRequest, job_type: str) -> Dict[str, Any]:
    return {
        "id": job_id,
        "strategy_name": config.strategy_name,
        "symbol": config.symbol,
        "timeframe": config.timeframe,
        "type": job_type,
        "status": "pending",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


async def _persist_job(job_doc: Dict[str, Any], db: Optional[AsyncIOMotorDatabase]) -> None:
    if db is None:
        return
    try:
        await db.backtest_jobs.insert_one(job_doc)
    except Exception as e:
        logger.warning(f"Could not save job to DB: {e}")


async def _update_job_status(
    job_id: str,
    db: Optional[AsyncIOMotorDatabase],
    **fields: Any,
) -> None:
    if db is None:
        return
    try:
        await db.backtest_jobs.update_one({"id": job_id}, {"$set": fields})
    except Exception as e:
        logger.warning(f"Could not update job {job_id}: {e}")


async def _store_result(
    job_id: str,
    result_dict: Dict[str, Any],
    db: Optional[AsyncIOMotorDatabase],
) -> None:
    _result_cache[job_id] = result_dict
    if db is None:
        return
    try:
        # Insert a COPY so pymongo's _id mutation doesn't corrupt the original
        doc = dict(result_dict)
        await db.backtest_results.insert_one(doc)
    except Exception as e:
        logger.warning(f"Could not save to DB: {e}")


async def _rust_backtest(job_id: str, config: BacktestConfig,
                         db: Optional[AsyncIOMotorDatabase]) -> Optional[Dict[str, Any]]:
    """The result by botcore (owner, 2026-12-15: everything in Rust, checked at night), or None: Python runs it
    (user_settings "backtest_engine" {"mode": "python"}, synthetic data allowed, or botcore refusing or failing)."""
    from config.settings import get_settings
    from strategy_validation import rust_shadow
    if db is None or get_settings().allow_mock_backtesting_data:
        return None
    if await rust_shadow.engine_mode(db, rust_shadow.BACKTEST_KEY) != "rust":
        return None
    try:
        return await rust_shadow.botcore_backtest(asdict(config), job_id)
    except RuntimeError as exc:
        logger.warning(f"Backtest {job_id} by Python: {exc}")
        return None


async def run_backtest_background(
    job_id: str,
    config: BacktestConfig,
    db: Optional[AsyncIOMotorDatabase]
):
    """Background task for standard backtest execution."""
    try:
        await _update_job_status(
            job_id,
            db,
            status="running",
            started_at=datetime.now(timezone.utc).isoformat(),
        )

        result_dict = await _rust_backtest(job_id, config, db)
        if result_dict is None:
            engine = BacktestEngine(make_backtest_data_provider())
            result = await engine.run_backtest(config, job_id)
            result_dict = result.to_dict()

        await _store_result(job_id, result_dict, db)
        await _update_job_status(
            job_id,
            db,
            status="completed",
            completed_at=datetime.now(timezone.utc).isoformat(),
            result_id=result_dict["id"],
        )

        logger.info(f"✅ Backtest {job_id} completed successfully")

    except Exception as e:
        logger.error(f"❌ Backtest {job_id} failed: {e}")
        await _update_job_status(
            job_id,
            db,
            status="failed",
            error=str(e),
            completed_at=datetime.now(timezone.utc).isoformat(),
        )


async def run_walk_forward_background(
    job_id: str,
    config: BacktestConfigRequest,
    db: Optional[AsyncIOMotorDatabase],
):
    """Background task for dedicated walk-forward execution."""
    try:
        await _update_job_status(
            job_id,
            db,
            status="running",
            started_at=datetime.now(timezone.utc).isoformat(),
        )

        BacktestWalkForward = _get_walk_forward_runner()
        runner = BacktestWalkForward(
            symbol=config.symbol,
            start_date=config.start_date,
            end_date=config.end_date,
            initial_capital=config.initial_capital,
        )
        raw_result = await asyncio.to_thread(runner.run)

        if raw_result.get("error"):
            raise ValueError(raw_result["error"])

        total_return = raw_result.get("total_return")
        if total_return is None:
            total_return = raw_result.get("total_return_pct", 0.0)

        win_rate = raw_result.get("win_rate")
        if win_rate is None:
            win_rate = raw_result.get("win_rate_pct", 0.0)

        max_drawdown = raw_result.get("max_drawdown")
        if max_drawdown is None:
            max_drawdown = abs(raw_result.get("max_drawdown_pct", 0.0))

        result_id = str(uuid.uuid4())
        result_dict = {
            "id": result_id,
            "job_id": job_id,
            "result_type": "walk_forward",
            "strategy_name": raw_result.get("strategy_name", config.strategy_name),
            "symbol": raw_result.get("symbol", config.symbol),
            "timeframe": raw_result.get("timeframe", config.timeframe),
            "initial_capital": raw_result.get("initial_capital", config.initial_capital),
            "final_capital": raw_result.get("final_capital", config.initial_capital),
            "total_trades": raw_result.get("total_trades", 0),
            "winning_trades": raw_result.get("winning_trades", 0),
            "losing_trades": raw_result.get("losing_trades", 0),
            "win_rate": win_rate,
            "profit_factor": raw_result.get("profit_factor", 1.0),
            "max_drawdown": max_drawdown,
            "sharpe_ratio": raw_result.get("sharpe_ratio", 0.0),
            "total_return": total_return,
            "trades": raw_result.get("trades", []),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "total_signals": raw_result.get("total_signals"),
            "signals_buy": raw_result.get("signals_buy"),
            "signals_sell": raw_result.get("signals_sell"),
            "signals_hold": raw_result.get("signals_hold"),
            "signal_execution_rate": raw_result.get("signal_execution_rate"),
            "signal_logs": raw_result.get("signal_logs"),
            "equity_curve": raw_result.get("equity_curve"),
            "metadata": {
                "period": raw_result.get("period"),
                "job_type": "walk_forward",
            },
        }

        await _store_result(job_id, result_dict, db)
        await _update_job_status(
            job_id,
            db,
            status="completed",
            completed_at=datetime.now(timezone.utc).isoformat(),
            result_id=result_id,
        )

        logger.info(f"✅ Walk-forward {job_id} completed successfully")

    except Exception as e:
        logger.error(f"❌ Walk-forward {job_id} failed: {e}")
        await _update_job_status(
            job_id,
            db,
            status="failed",
            error=str(e),
            completed_at=datetime.now(timezone.utc).isoformat(),
        )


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
    
    await _persist_job(_build_job_doc(job_id, config, "backtest"), db)

    background_tasks.add_task(run_backtest_background, job_id, bt_config, db)

    logger.info(f"🔄 Backtest job {job_id} scheduled")

    return BacktestJobResponse(
        job_id=job_id,
        status="pending",
        message=f"Backtest job created for {config.strategy_name} on {config.symbol}",
        job_type="backtest",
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
        result_dict = await _rust_backtest(job_id, bt_config, db)
        if result_dict is None:
            engine = BacktestEngine(make_backtest_data_provider())
            result = await engine.run_backtest(bt_config, job_id)
            result_dict = result.to_dict()
        await _store_result(job_id, result_dict, db)

        return BacktestResultResponse(**result_dict)
        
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
        cached = _result_cache[job_id]
        return {
            "success": True,
            "job": {
                "id": job_id,
                "status": "completed",
                "result_available": True,
                "result_id": cached.get("id"),
                "type": cached.get("result_type", "backtest"),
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
    Run a dedicated walk-forward backtest job.
    """
    # BacktestWalkForward reads mt5_mock, which generates random prices, ignores the chosen
    # strategy, has no costs and computes centred swings on the whole history (look-ahead).
    # Its figures looked real and meant nothing. Walk-forward lives in Strategy Validation.
    raise HTTPException(
        status_code=503,
        detail=(
            "Walk-forward désactivé ici : ce module tournait sur des prix synthétiques. "
            "Utilise la page Strategy Validation, qui fait le walk-forward sur les données réelles."
        ),
    )
