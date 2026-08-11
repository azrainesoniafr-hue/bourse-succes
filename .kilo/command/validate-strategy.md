---
description: Run validation suite on a strategy
agent: code
model: ecomagent/claude-opus-4.6
---
Run the strategy validation engine (walk-forward analysis).

Execute from `backend/` directory:
1. Run `python -m pytest backend/strategy_validation/ -v` to verify tests pass
2. If available, run `python backend/strategy_validation/validation_scheduler.py` or the validation endpoint via the API

Validation checks: Sharpe ≥ 1.5, Drawdown ≤ 30%, Win Rate ≥ 40%, Profit Factor ≥ 1.5

Report pass/fail for each metric.