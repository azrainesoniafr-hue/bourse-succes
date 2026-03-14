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
        await initialize_database()
        logger.info("[OK] Database initialized")
    except Exception as e:
        logger.warning(f"[WARN] Database initialization failed: {e}")
    
    # Initialize MT5 connection (if credentials available)
    try:
        await initialize_mt5_connection()
        logger.info("[OK] MT5 connection initialized")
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
        logger.info("[OK] SMC/ICT liquidity strategy pre-loaded")
    except Exception as e:
        logger.warning(f"[WARN] SMC/ICT module pre-load: {e}")
    
    # Pre-create the live trading engine so first /start is fast
    try:
        from trading.live_trading_engine import get_live_trading_engine
        await get_live_trading_engine()
        logger.info("[OK] Live trading engine pre-initialized")
    except Exception as e:
        logger.warning(f"[WARN] Engine pre-init: {e}")
    
    # Start Telegram bot (background polling)
    telegram_bot_task = None
    try:
        from telegram_bot import run_telegram_bot
        telegram_bot_task = asyncio.create_task(run_telegram_bot())
        logger.info("[OK] Telegram bot started (polling)")
    except Exception as e:
        logger.warning(f"[WARN] Telegram bot failed to start: {e}")
    
    logger.info("[OK] Application startup complete")
    
    yield
    
    # Shutdown
    logger.info("[RUNNING] Shutting down application...")
    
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
    allow_origins=["*"],  # Configure appropriately for production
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
    
    db_status = _db_manager.is_connected if _db_manager else False
    mt5_status = _connection_manager.is_connected if _connection_manager else False
    
    return {
        "status": "healthy",
        "database": "connected" if db_status else "disconnected",
        "mt5": "connected" if mt5_status else "disconnected"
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


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "server:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
        log_level="info"
    )
