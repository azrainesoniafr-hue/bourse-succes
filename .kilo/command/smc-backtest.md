---
description: Run ICT/SMC strategy backtest with liquidity SL
agent: code
model: ecomagent/claude-opus-4.6
---
Run backtest for the SMC/ICT Liquidity strategy.

1. Navigate to backend/ directory
2. Run: `python smc_ict_liquidity_strategy.py` or use the backtest framework
3. Verify results: Sharpe ≥ 1.5, Drawdown ≤ 20%, Win Rate ≥ 40%

Expected results from code:
- 6 months: +461%
- April-May 2025: +224%

Report metrics: Sharpe, Max DD, Win Rate, Profit Factor, R²