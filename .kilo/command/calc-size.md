---
description: Calculate position size for a trade with ATR-based SL
agent: code
model: ecomagent/claude-opus-4.6
---
Calculate position size for a trade.

Input: symbol, entry, stop_loss (or ATR multiplier), account_balance, risk_percent

Use the ATR-based sizing:
1. Calculate SL distance in pips
2. Calculate pip value for symbol
3. Compute lot_size = risk_amount / (pips × pip_value)
4. Verify lot is within MIN_LOT_SIZE=0.01 and MAX_LOT_SIZE=1.0

Reference: backend/trading/risk_manager.py for the actual implementation.

Output: lot_size, risk_amount, pips_risk, and whether it's within safe limits.