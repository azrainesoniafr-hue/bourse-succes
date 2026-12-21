"""
Main FastAPI application entry point.
Clean and minimal - all logic delegated to modules.
"""
import asyncio
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager

from config.settings import get_settings
from config.logging_config import setup_logging
from database.connection import initialize_database, close_database
from mt5.connection_manager import initialize_mt5_connection, close_mt5_connection
from api.routes import (
    backtest_router,
    live_trading_router,
    portfolio_router,
    settings_router,
    mt5_router,
    strategy_router,
    economic_calendar_router,
    user_settings_router,
    optimization_router,
    paper_trading_router,
    validation_router,
)

# Initialize logging
settings = get_settings()
logger = setup_logging(level=settings.log_level)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application lifespan manager.
    Handles startup and shutdown events.
    """
    # Startup
    logger.info("[START] Starting MSI-Meta5 Trading System...")
    
    # Initialize database
    try:
        db_manager = await initialize_database()
        if db_manager.is_connected:
            logger.info("[OK] Database initialized")
        else:
            logger.warning("[WARN] Database initialized in degraded mode (disconnected)")
    except Exception as e:
        logger.warning(f"[WARN] Database initialization failed: {e}")

    # Initialize MT5 connection (if credentials available)
    try:
        mt5_manager = await initialize_mt5_connection()
        if mt5_manager.is_connected:
            logger.info(f"[OK] MT5 connection initialized ({mt5_manager.connection_type})")
        else:
            logger.warning("[WARN] MT5 initialization completed without an active connection")
    except Exception as e:
        logger.warning(f"[WARN] MT5 initialization failed: {e}")
    
    # Register all strategy implementations
    try:
        import strategies.implementations
        logger.info("[OK] Strategies registered")
    except Exception as e:
        logger.error(f"[ERROR] Strategy registration failed: {e}")
    
    # Pre-load heavy strategy modules to avoid slow first-start
    try:
        import smc_ict_liquidity_strategy
        if smc_ict_liquidity_strategy.STRATEGY_AVAILABLE:
            logger.info("[OK] SMC/ICT liquidity strategy pre-loaded")
        else:   # audit P10: they would only return HOLD, with no error anywhere else
            logger.error("[ERROR] FTMO_SMC_ICT_BEST.py not importable: every SMC strategy returns HOLD. "
                         "Check the docker-compose mount of the repository's root file.")
    except Exception as e:
        logger.warning(f"[WARN] SMC/ICT module pre-load: {e}")
    
    # Pre-create the live trading engine so first /start is fast
    try:
        from trading.live_trading_engine import get_live_trading_engine, warn_if_restart_stopped_live
        from database.connection import get_database as _get_db_for_live
        _engine = await get_live_trading_engine()
        logger.info("[OK] Live trading engine pre-initialized")
        await warn_if_restart_stopped_live(_engine, await _get_db_for_live())   # logs whether Telegram got it
    except Exception as e:
        logger.warning(f"[WARN] Engine pre-init: {e}")
    
    # Start Telegram bot (background polling)
    telegram_bot_task = None
    if settings.telegram_bot_enabled:
        try:
            from telegram_bot import run_telegram_bot
            telegram_bot_task = asyncio.create_task(run_telegram_bot())
            telegram_bot_task.add_done_callback(
                lambda t: logger.error(f"[ERROR] Telegram bot crashed: {t.exception()}")
                if not t.cancelled() and t.exception() else None
            )
            logger.info("[OK] Telegram bot started (polling)")
        except Exception as e:
            logger.warning(f"[WARN] Telegram bot failed to start: {e}")
    else:
        logger.info("[OK] Telegram bot disabled by configuration")
    app.state.telegram_bot_task = telegram_bot_task
    
    try:   # frozen lab strategies (forward, paper): paper and the forward report find them by name
        from strategy_lab.promotion import register_promoted
        names = register_promoted()
        if names:
            logger.info(f"[OK] Strategy lab: {len(names)} frozen strategies registered ({', '.join(names)})")
    except Exception as e:
        logger.warning(f"[WARN] Strategy lab strategies not registered: {e}")

    # Auto-start paper trading monitor if there are active accounts
    try:
        from database.connection import get_database
        from mt5.connection_manager import get_mt5_connection
        from paper_trading.paper_monitor import paper_monitor

        db = await get_database()
        if db is not None:
            running = await db["paper_accounts"].count_documents({"is_running": True})
            # Open positions of a stopped strategy still need their stops checked.
            if running > 0 or await db["paper_positions"].count_documents({}) > 0:
                mt5_conn = await get_mt5_connection()
                paper_monitor.start(db=db, mt5_conn=mt5_conn)
                logger.info(f"[OK] Paper monitor auto-started ({running} active accounts)")
    except Exception as e:
        logger.warning(f"[WARN] Paper monitor auto-start failed: {e}")

    # Start Strategy Validation scheduler (daily at 02:00 UTC)
    _validation_scheduler = None
    try:
        from database.connection import get_database as _get_db
        from strategy_validation.validation_engine import get_validation_engine
        from strategy_validation.validation_scheduler import ValidationScheduler
        from database.repositories.validation_repository import ValidationRepository

        _val_db = await _get_db()
        _val_engine = get_validation_engine()

        # Ensure MongoDB indexes exist
        if _val_db is not None:
            _val_repo = ValidationRepository(_val_db)
            await _val_repo.ensure_indexes()
            # Without it, reading the signal log of one paper account scans about 5M documents (13 s).
            await _val_db["paper_signal_logs"].create_index([("account_id", 1), ("timestamp", -1)])
            # Each account's history and stats were a full scan of paper_trades, twice a page refresh.
            await _val_db["paper_trades"].create_index([("account_id", 1), ("closed_at", -1)])

        _validation_scheduler = ValidationScheduler(_val_engine, _val_db)
        _validation_scheduler.start()
        logger.info("[OK] Strategy validation scheduler started (daily 02:00 UTC)")
    except Exception as e:
        logger.warning(f"[WARN] Validation scheduler failed to start: {e}")
    app.state.validation_scheduler = _validation_scheduler

    _lab_scheduler = None
    try:   # strategy lab: Saturday 12:00 to Sunday 01:30 UTC, never next to a validation
        from strategy_lab.job import LabScheduler
        _lab_scheduler = LabScheduler(_val_db, settings.live_disabled_strategies)
        _lab_scheduler.start()
        logger.info("[OK] Strategy lab scheduler started (Saturday 12:00 UTC)")
    except Exception as e:
        logger.warning(f"[WARN] Strategy lab scheduler failed to start: {e}")

    async def _resume_cut_runs() -> None:
        """Runs a restart cut (Docker stopped, PC off) go on from what they saved: the validation first, so the
        lab's lanes are sized on the memory it leaves and wait for its end."""
        from strategy_validation.validation_engine import cut_run
        from strategy_lab.job import resume_after_restart
        try:
            state = await cut_run(_val_db)
            runs = []
            if state:
                logger.info(f"[OK] Resuming the validation started {state['started_at']}")
                runs.append(asyncio.create_task(_val_engine.run_all(
                    _val_db, state.get("strategies"), state.get("symbols"), resume_from=state["started_at"])))
                await asyncio.sleep(1)   # it has marked itself running
            runs.append(asyncio.create_task(resume_after_restart(_val_db, settings.live_disabled_strategies)))
            await asyncio.gather(*runs)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"[ERROR] Resuming the cut runs failed: {e!r}")

    app.state.resume_task = asyncio.create_task(_resume_cut_runs())

    try:   # read-only consistency check, daily at 21:30 UTC, summary to Telegram and the Dashboard
        from trading.daily_check import scheduler_loop as _daily_check_loop
        app.state.daily_check_task = asyncio.create_task(_daily_check_loop(_val_db))
    except Exception as e:
        logger.warning(f"[WARN] Daily check not scheduled: {e}")

    try:   # AI regime pilot: 07:30 and 13:00 UTC on weekdays, drives the paper account AI_REGIME_PILOT (ai_pilot/)
        from ai_pilot.regime_agent import scheduler_loop as _ai_pilot_loop
        app.state.ai_pilot_task = asyncio.create_task(_ai_pilot_loop(_val_db))
    except Exception as e:
        logger.warning(f"[WARN] AI regime pilot not scheduled: {e}")

    logger.info("[OK] Application startup complete")

    yield

    # Shutdown
    logger.info("[RUNNING] Shutting down application...")

    # Stop validation scheduler
    try:
        if _validation_scheduler is not None:
            _validation_scheduler.stop()
            logger.info("[OK] Validation scheduler stopped")
    except Exception:
        pass
    try:
        if _lab_scheduler is not None:
            _lab_scheduler.stop()
    except Exception:
        pass
    if getattr(app.state, "daily_check_task", None) is not None:
        app.state.daily_check_task.cancel()
    if getattr(app.state, "ai_pilot_task", None) is not None:
        app.state.ai_pilot_task.cancel()

    # Stop paper monitor
    try:
        from paper_trading.paper_monitor import paper_monitor
        await paper_monitor.stop()
        logger.info("[OK] Paper monitor stopped")
    except Exception:
        pass

    # Stop Telegram bot
    if telegram_bot_task and not telegram_bot_task.done():
        telegram_bot_task.cancel()
        try:
            await telegram_bot_task
        except asyncio.CancelledError:
            pass
        logger.info("[OK] Telegram bot stopped")
    
    # Close MT5 connection
    try:
        await close_mt5_connection()
        logger.info("[OK] MT5 connection closed")
    except Exception as e:
        logger.warning(f"[WARN] MT5 shutdown error: {e}")
    
    # Close database
    try:
        await close_database()
        logger.info("[OK] Database connection closed")
    except Exception as e:
        logger.warning(f"[WARN] Database shutdown error: {e}")
    
    logger.info("[SHUTDOWN] Shutdown complete")


# Create FastAPI app
app = FastAPI(
    title="MSI-Meta5 Trading System",
    description="Advanced Forex Trading Bot with MetaTrader 5 Integration",
    version="2.0.0",
    lifespan=lifespan
)

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Root endpoint
@app.get("/")
async def root():
    """API root endpoint."""
    return {
        "name": "MSI-Meta5 Trading System",
        "version": "2.0.0",
        "status": "operational",
        "docs": "/docs"
    }

# Health check
@app.get("/health")
async def health_check():
    """Health check endpoint."""
    from database.connection import _db_manager
    from mt5.connection_manager import _connection_manager
    from paper_trading.paper_monitor import paper_monitor

    db_health = (
        await _db_manager.health_status()
        if _db_manager is not None
        else {"connected": False, "database": settings.db_name, "degraded": True}
    )

    mt5_health = (
        await _connection_manager.health_check()
        if _connection_manager is not None
        else {"connected": False, "type": "NONE", "error": "Not initialized"}
    )

    validation_scheduler = getattr(app.state, "validation_scheduler", None)
    telegram_bot_task = getattr(app.state, "telegram_bot_task", None)

    degraded = not db_health.get("connected", False) or not mt5_health.get("connected", False)

    return {
        "status": "degraded" if degraded else "healthy",
        "database": db_health,
        "mt5": mt5_health,
        "paper_monitor": {
            "running": paper_monitor.is_running,
        },
        "validation_scheduler": {
            "running": bool(validation_scheduler and validation_scheduler.is_running),
        },
        "telegram_bot": {
            "enabled": settings.telegram_bot_enabled,
            "running": bool(telegram_bot_task and not telegram_bot_task.done()),
        },
    }

# Include routers
app.include_router(backtest_router, prefix="/api")
app.include_router(live_trading_router, prefix="/api")
app.include_router(portfolio_router, prefix="/api")
app.include_router(settings_router, prefix="/api")
app.include_router(mt5_router, prefix="/api")
app.include_router(strategy_router, prefix="/api")
app.include_router(economic_calendar_router, prefix="/api")
app.include_router(user_settings_router, prefix="/api")
app.include_router(optimization_router, prefix="/api")
app.include_router(paper_trading_router, prefix="/api")
app.include_router(validation_router, prefix="/api")
from api.routes.strategy_lab_routes import router as strategy_lab_router  # noqa: E402
app.include_router(strategy_lab_router, prefix="/api")
from api.routes.daily_check_routes import router as daily_check_router  # noqa: E402
app.include_router(daily_check_router, prefix="/api")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "server:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
        log_level="info"
    )
