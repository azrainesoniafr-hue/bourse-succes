---
description: Run advanced 1-year backtest for all strategies
agent: code
model: ecomagent/claude-opus-4.6
---
Run the advanced 1-year backtest suite.

Execute from `backend/` directory:
1. Run `python run_all_strategies_backtest_1y_advanced.py`
2. This typically takes longer (1-year data) — ensure adequate timeout
3. Output results for each strategy: Sharpe, Drawdown, Win Rate, Profit Factor, R²

This is the definitive backtest for strategy approval.