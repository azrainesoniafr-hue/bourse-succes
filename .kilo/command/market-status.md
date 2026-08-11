---
description: Check if market is open and identify best trading windows
agent: code
model: ecomagent/claude-opus-4.6
---
Check Forex market status and best trading windows.

Run from `backend/`:
`python -c "from mitnick-forex_market_hours import is_forex_market_open; print(is_forex_market_open())"`

Then explain:
- Is market open right now (UTC)?
- What is the current session (London/NY/Asia)?
- Is it a good time to trade or should we wait?

Best windows:
- London Open (08:00-10:00 UTC) → High volatility
- London-NY Overlap (13:00-17:00 UTC) → Best volatility
- NY Open (13:00-15:00 UTC) → Max USD pairs

Bad times:
- Saturday/Sunday (market closed)
- Friday after 17:00 UTC (risk management)
- Major news events