"""python -m strategy_validation.backtest_check '<BacktestConfig JSON>': Python's BacktestEngine.run_backtest on the
config, its BacktestResult.to_dict() on stdout. The night's check of the Backtest page's Rust results
(rust_shadow.backtest_check), in a child process so the backend's own loop (paper, live) is not held."""
import asyncio
import json
import sys

from backtesting.data_provider import CSVDataProvider
from backtesting.engine import BacktestConfig, BacktestEngine

if __name__ == "__main__":
    import logging
    logging.disable(logging.CRITICAL)   # stdout carries the result only
    result = asyncio.run(BacktestEngine(CSVDataProvider()).run_backtest(BacktestConfig(**json.loads(sys.argv[1]))))
    print(json.dumps(result.to_dict(), default=float))
