"""API routes exports."""
from .backtest_routes import router as backtest_router
from .live_trading_routes import router as live_trading_router
from .portfolio_routes import router as portfolio_router
from .settings_routes import router as settings_router
from .mt5_routes import router as mt5_router
from .strategy_routes import router as strategy_router
from .economic_calendar_routes import router as economic_calendar_router
from .user_settings_routes import router as user_settings_router
from .optimization_routes import router as optimization_router
from .paper_trading_routes import router as paper_trading_router
from .validation_routes import router as validation_router

__all__ = [
    "backtest_router",
    "live_trading_router",
    "portfolio_router",
    "settings_router",
    "mt5_router",
    "strategy_router",
    "economic_calendar_router",
    "user_settings_router",
    "optimization_router",
    "paper_trading_router",
    "validation_router",
]
