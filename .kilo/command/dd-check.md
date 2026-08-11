---
description: Check current drawdown status and risk levels
agent: code
model: ecomagent/claude-opus-4.6
---
Check current drawdown status and risk levels.

1. Read backend trading metrics (balance, equity, positions)
2. Calculate current drawdown: (balance - equity) / balance × 100
3. Check against limits:
   - GREEN: < 50% of max allowed (safe)
   - YELLOW: 50-80% (monitor)
   - ORANGE: 80-95% (reduce size)
   - RED: > 95% (STOP TRADING)

4. Check daily loss limit (5% max per FTMO)
5. Check correlation status (are positions too correlated?)

Use: backend/trading/risk_manager.py and backend/correlation_manager.py

Output status with color emoji and recommended action.