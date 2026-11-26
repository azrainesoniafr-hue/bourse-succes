"""
Strategy Validation Package — Anti-overfit validation using the gemchange_ltd method.

4 tests:
  1. In-Sample Excellence       — full historical backtest
  2. In-Sample Permutation Test — shuffle returns, p-value < 0.05
  3. Walk-Forward Test          — 3-month train + 1-month OOS rolling windows
  4. Walk-Forward Permutation   — permutation on each OOS period
Then the controls (validator._trade_controls, _shuffled_prices), also required for approval.

All validation runs from CSV/ZIP historical data (no MT5 required).
"""
from .data_loader import CSVDataLoader
from .validator import StrategyValidator
from .performance_calculator import compute_sharpe, compute_max_drawdown, compute_metrics
from .validation_engine import (
    ValidationEngine,
    STRATEGIES,
    SYMBOLS,
    get_validation_strategies,
    get_validation_symbols,
    get_validation_strategy_options,
)
from .validation_scheduler import ValidationScheduler

__all__ = [
    "CSVDataLoader",
    "StrategyValidator",
    "ValidationEngine",
    "ValidationScheduler",
    "STRATEGIES",
    "SYMBOLS",
    "get_validation_strategies",
    "get_validation_symbols",
    "get_validation_strategy_options",
    "compute_sharpe",
    "compute_max_drawdown",
    "compute_metrics",
]
