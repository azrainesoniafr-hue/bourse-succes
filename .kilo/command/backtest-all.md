---
description: Run all strategies backtest (quick version)
agent: code
model: ecomagent/claude-opus-4.6
---
Run the quick multi-strategy backtest suite.

Execute from `backend/` directory:
1. First check if `run_all_strategies_backtest.py` exists
2. Run it with `python run_all_strategies_backtest.py`
3. If it fails, fall back to running `pytest` on the backtest module

Report results: Sharpe ratio, max drawdown, win rate, total trades for each strategy.