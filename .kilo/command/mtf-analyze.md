---
description: Analyze MTF (H4/M15/M5) for a symbol and give bias score
agent: code
model: ecomagent/claude-opus-4.6
---
Analyze a symbol using Multi-TimeFrame analysis.

1. Read the MTF analysis file: `backend/mitnick-mtf_analysis.py`
2. Understand the hierarchy: H4 → M15 → M5
3. For a given symbol, explain:
   - H4 bias (bullish/bearish/neutral)
   - M15 confirmation
   - M5 timing
   - Overall MTF score (0-3)

The MTF score tells whether a trade setup is valid:
- Score 2+: Valid trade
- Score 1: Caution, only if all other factors align
- Score 0: Do NOT trade

Output the bias in format: `[H4: 🟢 BULLISH] [M15: ✅ CONFIRMED] [M5: ✅ READY] [SCORE: 3/3]`