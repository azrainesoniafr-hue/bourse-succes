# -*- coding: utf-8 -*-
"""
strategies_prompt_config.py
=========================
Centralized strategy-specific prompts for AI post-trade analysis.

Ce fichier est importable seul — AUCUN import de dépendances métier
(vérifie l'absence de side-effects à l'import).

Structure par stratégie
────────────────────
Chaque entrée contient :

    description   → pipeline de la stratégie pour contextualiser Gemini
    indicators    → ce qui est affiché sur le chart (aide Gemini à lire le chart correctement)
    key_levels   → les niveaux/variables que le bot a détectés
    checklist     → 4-7 questions spécifiques à GEMINI pour la stratégie

Fallback
─────────
DEFAULT_STRATEGY_CONFIG   → utilisé quand la stratégie n'est pas dans le dict
DEFAULT_TIMEFRAMES        → M15, H4 si stratégie inconnue

Alias
──────
FTMO_SMC_ICT_BEST → alias de SMC_ICT_BEST
GAMMA_SCALPING   → alias de BB_SQUEEZE_SCALPING
"""

from typing import Dict, List, Any

from config.research_rules import prompt_configs

# ─────────────────────────────────────────────────────────────────────────────
# STRATEGY TIMEFRAMES
# Maps strategy name → comma-separated timeframes for the Gemini prompt
# ─────────────────────────────────────────────────────────────────────────────

STRATEGY_TIMEFRAMES: Dict[str, str] = {
    # ── Simple / single-TF ───────────────────────────────────────────
    "RSI":                          "M15, H4",
    "MovingAverage":                "M15, H4",
    "STATISTICAL_ARBITRAGE":        "M15",
    "MOMENTUM_CROSS_ASSET":        "D1",
    "MACRO_NEWS_SNIPER":            "M5, H1",
    "CHOON_SCALP":                  "M5, H1",
    "TRIPLE_RSI_MEAN_REVERSION":    "H4, D1",
    "TREND_BREAKOUT_D1":            "M15, D1",
    "LONDON_BREAKOUT_XAU":          "M15",
    "ICHIMOKU_XAU_H1":              "M15, H1",
    "JUAN_SWING_FIB":               "M15, H1, H4, D1",
    "PAUL_COT_FUNDAMENTAL":        "H1, H4",
    # ── Multi-TF ──────────────────────────────────────────────────
    "TREND_RSI_PULLBACK":          "M15, H4",
    "VOLUME_PROFILE_FTMO":         "M15, H4",
    "ASIAN_RANGE_BREAKOUT":        "M15, H4",
    "ORB_LONDON_OPEN":             "M5, H4",
    "VWAP_INSTITUTIONAL_REVERSAL": "M5, M15, H4",
    "EMA_PULLBACK_TREND":          "M5, M15, H4",
    "KILLZONE_ORDER_BLOCK":        "M5, M15, H4",
    "ICT_SILVER_BULLET":           "M5, H4",
    "ICT_KILLZONE_JUDAS":          "M5, M15, H4",
    "LIQUIDITY_SWEEP_REVERSAL":    "M5, M15, H4",
    "BB_SQUEEZE_SCALPING":        "M5, H4",
    "TJR":                         "M5, M15, H4",
    "TRADING_SASHA":               "M5, M15, H4",
    "SMC_ICT":                    "M5, M15, H4",
    "SMC_ICT_BOOST":              "M5, M15, H4",
    "SMC_ICT_BEST":               "M5, M15, H4",
    "SMC_ICT_LIQUIDITY":          "M5, M15, H4",
    "QNN_REGIME":                 "M5, M15, H4",
    "PEPIJN_PYRAMID":             "M5, H1, H4",
    # ── Aliases ──────────────────────────────────────────────────
    "FTMO_SMC_ICT_BEST":          "M5, M15, H4",
    "GAMMA_SCALPING":              "M5, H4",
}

# ─────────────────────────────────────────────────────────────────────────────
# STRATEGIES_CONFIG
# ─────────────────────────────────────────────────────────────────────────────

STRATEGIES_CONFIG: Dict[str, Dict[str, Any]] = {

    # ══════════════════════════════════════════════════════════════════════
    # 1  RSI_MEAN_REVERSION
    # ══════════════════════════════════════════════════════════════════════
    "RSI": {
        "description": (
            "RSI Mean Reversion — classic momentum strategy. "
            "Entry when RSI(14) reaches extreme (<30 BUY / >70 SELL) and reverses. "
            "H4 EMA50 confirms higher timeframe direction. "
            "SL = ATR×1.5, TP = ATR×3.5 (RR≈2.3:1). "
            "Sessions: London+NY only, max 2 trades/day."
        ),
        "indicators": [
            "RSI(14)",
            "H4 EMA50",
            "ATR(14)",
            "Candle patterns (reversal / engulfing / hammer)",
        ],
        "key_levels": [
            "RSI extreme zone (<30 / >70)",
            "RSI reversal crossing threshold",
            "H4 EMA50 trend",
            "ATR-based SL and TP",
            "Session filter (London/NY active window)",
        ],
        "checklist": [
            "Was RSI at an extreme level (<30 or >70) before the entry candle?",
            "Did RSI cross back through the threshold on the signal candle, confirming momentum shift?",
            "Is the H4 EMA50 direction aligned with the trade?",
            "Is the candle pattern at entry a valid reversal signal (hammer, engulfing, etc.)?",
            "Is the SL placed beyond ATR×1.5 and TP at ATR×3.5, giving about 2.3:1 RR?",
        ],
    },

    # ══════════════════════════════════════════════════════════════════════
    # 2  MovingAverage
    # ══════════════════════════════════════════════════════════════════════
    "MovingAverage": {
        "description": (
            "MA Trend + Pullback — two modes: (A) pullback entry when price "
            "re-touches the MA20 in a confirmed trend, or (B) crossover entry "
            "(MA20 crosses MA50). "
            "Trend = MA20 > MA50 for uptrend. "
            "Pullback: SL beyond MA50 by ATR×0.3, at least ATR×1.2 from entry; TP = RR 2.5. "
            "Crossover: SL beyond MA50 by ATR×0.3, at least ATR×1.0 from entry; TP = RR 3.0. "
            "Sessions: London+NY, max 3/day."
        ),
        "indicators": [
            "MA20 (fast)",
            "MA50 (slow)",
            "ATR(14)",
            "Price vs MA20 zone",
            "Candle bounce confirmation",
        ],
        "key_levels": [
            "MA20 zone (entry area)",
            "MA50 (trend line + SL reference)",
            "ATR×0.3 buffer beyond MA50 (SL)",
            "RR-based TP (2.5 pullback, 3.0 crossover)",
        ],
        "checklist": [
            "Was price in a confirmed trend (MA20 > MA50 or MA20 < MA50) at the time of entry?",
            "Did price pull back to the MA20 zone before the entry signal candle?",
            "Is the entry candle a valid bounce (bullish engulfing, hammer, or close back above MA)?",
            "Is SL placed correctly beyond MA50 with an ATR buffer?",
            "Is the TP at RR 2.5 (pullback) or RR 3.0 (crossover)?",
        ],
    },

    # ══════════════════════════════════════════════════════════════════════
    # 3  VWAP_INSTITUTIONAL_REVERSAL
    # ══════════════════════════════════════════════════════════════════════
    "VWAP_INSTITUTIONAL_REVERSAL": {
        "description": (
            "VWAP Institutional Reversal — mean reversion to VWAP bands. "
            "Price deviates ±2σ from VWAP → institutional reversion expected. "
            "H4 EMA50 confirms major trend. "
            "M5 rejection candle at 2σ required. "
            "SL = beyond ±2.5σ band; TP = VWAP midline or opposite ±1σ. "
            "Sessions: London+NY, max 3/day."
        ),
        "indicators": [
            "VWAP (daily, reset at session open)",
            "±1σ and ±2σ deviation bands",
            "H4 EMA50",
            "M5 rejection candle (pin bar / engulfing)",
            "ATR(14)",
        ],
        "key_levels": [
            "VWAP ±2σ bands",
            "VWAP midline (TP target)",
            "H4 EMA50",
            "M5 rejection candle",
        ],
        "checklist": [
            "Was price at or beyond the ±2σ VWAP band when the signal fired?",
            "Is the H4 EMA50 aligned with the VWAP reversion direction (not fighting the major trend)?",
            "Is the M5 candle a clear rejection at the ±2σ band (wick + close inside the band)?",
            "Was the session within London or NY active window?",
            "Is TP targeting VWAP midline or the ±1σ band — the nearest institutional reference?",
        ],
    },

    # ══════════════════════════════════════════════════════════════════════
    # 4  ASIAN_RANGE_BREAKOUT
    # ══════════════════════════════════════════════════════════════════════
    "ASIAN_RANGE_BREAKOUT": {
        "description": (
            "Asian Range Breakout, hours on the server clock — London open triggers the range built during Asian session. "
            "STEP1: build Asian range 01:00-09:00 UTC+1. "
            "STEP2: confirm M15 close above Asian High (BUY) or below Asian Low (SELL). "
            "STEP3: H4 trend must align with the breakout (price, EMA20 and EMA50 stacked). "
            "STEP4: market entry at the close of the breakout candle or of the next one. "
            "SL = opposite side of range + ATR buffer; TP = nearest H4 swing high/low (min RR 2.5). "
            "Active 08:45-12:00 UTC+1, max 4/day across all symbols."
        ),
        "indicators": [
            "Asian range (high / low of 01:00-09:00 UTC+1)",
            "M15 breakout candle close",
            "H4 EMA20 trend",
            "Breakout candle close (entry)",
            "ATR(14)",
            "H4 swing high/low (TP target)",
        ],
        "key_levels": [
            "Asian High / Low",
            "Breakout candle close",
            "H4 EMA20",
            "ATR-based SL and TP",
        ],
        "checklist": [
            "Was the Asian range correctly identified (01:00-09:00 UTC+1 window)?",
            "Was the breakout candle a clear close beyond the Asian High/Low, not just a wick?",
            "Is the H4 EMA20 aligned with the breakout direction?",
            "Was the entry at market on the close of the breakout candle or of the next one?",
            "Is TP targeting the nearest H4 swing high/low with a minimum 2.5:1 RR?",
        ],
    },

    # ══════════════════════════════════════════════════════════════════════
    # 5  ORB_LONDON_OPEN
    # ══════════════════════════════════════════════════════════════════════
    "ORB_LONDON_OPEN": {
        "description": (
            "Opening Range Breakout (ORB) at London Open. "
            "Build 15-minute range 07:00-07:15 UTC. "
            "First M5 candle CLOSING outside the range triggers entry. "
            "H4 EMA50 confirms major trend. "
            "SL = opposite ORB edge + ATR buffer; TP = 150% of range distance. "
            "One trade per symbol per day, active 07:15-10:00 UTC only."
        ),
        "indicators": [
            "London ORB high/low (07:00-07:15 UTC)",
            "M5 breakout candle close",
            "H4 EMA50",
            "ATR(14)",
        ],
        "key_levels": [
            "London ORB range high and low",
            "Breakout direction",
            "H4 EMA50 bias",
            "150% of ORB range (TP target)",
        ],
        "checklist": [
            "Was the ORB range correctly defined as the 07:00-07:15 UTC high/low?",
            "Was the trigger candle a CLOSE outside the range, not just a wick?",
            "Is the H4 EMA50 aligned with the breakout?",
            "Was this the first trade of the day for this symbol (1-per-day rule)?",
            "Is TP at 150% of the ORB range distance — enough for a positive expectancy?",
        ],
    },

    # ══════════════════════════════════════════════════════════════════════
    # 6  EMA_PULLBACK_TREND
    # ══════════════════════════════════════════════════════════════════════
    "EMA_PULLBACK_TREND": {
        "description": (
            "EMA Pullback Trend — trend-following strategy. "
            "H4 EMA stack (EMA20 > EMA50 > EMA200) confirms the trend. "
            "ADX(14) above the symbol threshold (18-22) confirms the market is trending. "
            "Entry: price inside EMA20-50 zone on M15. "
            "M5 reversal candle (engulfing/hammer) triggers entry. "
            "SL = below EMA50 + ATR×1.5; TP = previous H4 swing high/low (min RR 2.5). "
            "Sessions: 08:00-21:00 bar time, max 3/day per symbol."
        ),
        "indicators": [
            "H4 EMA20 / EMA50 / EMA200 stack",
            "H4 ADX(14)",
            "M15 EMA20-50 zone",
            "M5 reversal candle (engulfing / hammer / pin bar)",
            "ATR(14)",
            "H4 swing high/low (TP target)",
        ],
        "key_levels": [
            "H4 EMA stack alignment",
            "ADX threshold (18-22 by symbol)",
            "M15 EMA20-50 pullback zone",
            "M5 reversal candle",
            "Previous H4 swing high/low",
        ],
        "checklist": [
            "Is the H4 EMA stack clearly aligned (EMA20 > EMA50 > EMA200 for BUY, or the inverse for SELL)?",
            "Is ADX(14) on H4 above the symbol threshold (18-22), confirming a trending market?",
            "Was the entry made inside the EMA20-50 zone on M15 (pullback zone), not at the top of the move?",
            "Is the M5 candle a clear reversal pattern (engulfing or hammer)?",
            "Is TP targeting the previous H4 swing high/low with a minimum 2.5:1 RR?",
            "Is SL placed below EMA50 with a 1.5× ATR buffer?",
        ],
    },

    # ══════════════════════════════════════════════════════════════════════
    # 7  TREND_RSI_PULLBACK
    # ══════════════════════════════════════════════════════════════════════
    "TREND_RSI_PULLBACK": {
        "description": (
            "M15 Breakout with H4 Trend Filter — 16-bar (4h) high/low breakout on M15. "
            "Only trade in the direction of the H4 trend. "
            "H4 must NOT be NEUTRAL. "
            "Filters: RSI not extreme, bullish candle body >20% of range. "
            "SL = ATR×1.5, TP = ATR×3.0 (2:1 RR). "
            "Sessions: 07:00-20:00 UTC, max 3/day/symbol."
        ),
        "indicators": [
            "H4 trend (BULL / BEAR / NEUTRAL)",
            "M15 16-bar range high/low",
            "RSI(14)",
            "Candle body size vs range",
            "ATR(14)",
        ],
        "key_levels": [
            "H4 trend direction",
            "M15 16-bar high/low",
            "RSI level",
            "ATR-based SL and TP",
        ],
        "checklist": [
            "Was the H4 trend clearly BULL or BEAR (not NEUTRAL) at the time of the breakout?",
            "Was the M15 candle a CLOSE above the 16-bar high (BUY) or below (SELL), not just a wick?",
            "Did RSI stay below 70 for BUY (not overbought) or above 30 for SELL (not oversold)?",
            "Was the candle body >20% of the 16-bar range, confirming genuine momentum?",
            "Is the 2:1 RR confirmed by ATR×1.5 SL and ATR×3.0 TP?",
        ],
    },

    # ══════════════════════════════════════════════════════════════════════
    # 8  VOLUME_PROFILE_FTMO
    # ══════════════════════════════════════════════════════════════════════
    "VOLUME_PROFILE_FTMO": {
        "description": (
            "Volume Profile — POC/VAH/VAL reversion strategy. "
            "STEP1: compute POC, VAH, VAL from last 100 M15 bars. "
            "STEP2: price at VAL (BUY zone) or VAH (SELL zone) within ATR×0.5. "
            "STEP3: candle rejection at that level. "
            "STEP4: H4 EMA50 trend confirms direction. "
            "Entry at close of rejection candle. "
            "SL = ATR×1.5 beyond level; TP = POC or opposite value area. "
            "Sessions: London+NY, max 2/day."
        ),
        "indicators": [
            "Volume Profile (POC, VAH, VAL)",
            "POC (Point of Control)",
            "Value Area boundaries",
            "H4 EMA50",
            "M15 candle rejection",
            "ATR(14)",
        ],
        "key_levels": [
            "VAL (buy zone)",
            "VAH (sell zone)",
            "POC (target)",
            "H4 EMA50",
            "Candle rejection",
        ],
        "checklist": [
            "Was price at the VAL (buy zone) or VAH (sell zone) when the signal fired?",
            "Was the candle at that level a clear rejection (wick + close inside the value area)?",
            "Is the H4 EMA50 aligned with the trade direction?",
            "Is TP targeting the POC or the opposite value area boundary?",
            "Is the RR at least 2:1 with ATR-based SL?",
        ],
    },

    # ══════════════════════════════════════════════════════════════════════
    # 9  KILLZONE_ORDER_BLOCK
    # ══════════════════════════════════════════════════════════════════════
    "KILLZONE_ORDER_BLOCK": {
        "description": (
            "Killzone + Order Block — ICT session-based strategy. "
            "Active during London (09:00-12:00 server time) and NY (15:00-18:00 server time) killzones. "
            "H4 EMA200 sets the bias. "
            "M15: identify the Order Block (last opposing candle before the impulse). "
            "M5: displacement candle (body > ATR×1.5) confirms institutional flow. "
            "SL beyond OB + spread buffer; TP = nearest H4 DoL (min RR 2.5). "
            "Max 2/day/symbol, only during killzone windows."
        ),
        "indicators": [
            "Killzone session (London / NY open)",
            "H4 EMA200 bias",
            "M15 Order Block zone",
            "M5 displacement candle (body > ATR×1.5)",
            "ATR(14)",
            "H4 Draw on Liquidity level",
        ],
        "key_levels": [
            "Killzone window (London / NY)",
            "H4 EMA200",
            "M15 Order Block high/low",
            "M5 displacement body size",
            "H4 DoL (TP target)",
        ],
        "checklist": [
            "Was the signal generated within an active killzone window (London or NY open)?",
            "Is the H4 EMA200 direction aligned with the trade?",
            "Is the M15 OB correctly identified (last opposing candle before the impulse in the trade direction)?",
            "Was the M5 displacement candle body >1.5× ATR(14), confirming institutional flow?",
            "Is TP targeting the nearest H4 Draw on Liquidity level with at least 2.5:1 RR?",
        ],
    },

    # ══════════════════════════════════════════════════════════════════════
    # 10  ICT_SILVER_BULLET
    # ══════════════════════════════════════════════════════════════════════
    "ICT_SILVER_BULLET": {
        "description": (
            "ICT Silver Bullet — precision intraday strategy. "
            "Three 1-hour windows per day, server time: 10:00-11:00, 17:00-18:00, 21:00-22:00 (03:00, 10:00, 14:00 New York). "
            "H4/D1 EMA200 sets daily bias. "
            "M5: liquidity sweep + Market Structure Shift (MSS) + FVG after the sweep. "
            "Entry at FVG midpoint after MSS confirmation. "
            "SL beyond sweep extreme + buffer; TP = DoL level (min RR 2.5). "
            "Max 4/day across all symbols, 1 per symbol per window."
        ),
        "indicators": [
            "Silver Bullet kill windows",
            "H4/D1 EMA200 bias",
            "M5 liquidity sweep",
            "M5 Market Structure Shift (MSS)",
            "M5 Fair Value Gap (FVG)",
            "H4 Draw on Liquidity (TP target)",
            "ATR(14)",
        ],
        "key_levels": [
            "Active Silver Bullet window",
            "H4/D1 EMA200",
            "M5 liquidity sweep level",
            "M5 FVG midpoint",
            "H4 DoL",
        ],
        "checklist": [
            "Was the signal generated within one of the three Silver Bullet windows?",
            "Was H4/D1 EMA200 aligned with the trade direction?",
            "Did the M5 price sweep past a recent swing high/low then reject back inside the range (MSS)?",
            "Was the FVG formed on M5 after the MSS — and was entry at the FVG midpoint?",
            "Is TP targeting a H4 Draw on Liquidity level with at least 2.5:1 RR?",
            "Is SL placed correctly beyond the sweep extreme with a buffer?",
        ],
    },

    # ══════════════════════════════════════════════════════════════════════
    # 11  ICT_KILLZONE_JUDAS
    # ══════════════════════════════════════════════════════════════════════
    "ICT_KILLZONE_JUDAS": {
        "description": (
            "Killzone + Judas Swing — anti-liquidity strategy. "
            "Trade in four New York time killzones: Asian 19-21, London 02-05, NY 08-11, London Close 11-13. "
            "H4 close vs EMA50 sets the bias; the previous daily range gives levels to sweep. "
            "Wait for Judas sweep (wicks past major level against the bias) → price reverses. "
            "Entry requires: MSS + displacement + FVG/OTE confluence. "
            "SL = beyond sweep + buffer; TP = liquidity level, at least RR 2.5. "
            "No daily cap is coded."
        ),
        "indicators": [
            "Killzone window (Asian / London / NY / London Close)",
            "H4 bias + previous daily range high/low",
            "Judas sweep (wick against bias)",
            "MSS + displacement candle",
            "FVG / ICT OTE",
            "ATR(14)",
            "H4 DoL",
        ],
        "key_levels": [
            "Active killzone window",
            "Judas sweep level",
            "H4 bias",
            "MSS + displacement confirmation",
            "FVG / OTE zone",
            "H4 DoL",
        ],
        "checklist": [
            "Was the Judas sweep triggered during an active killzone?",
            "Did the sweep happen against the H4 bias (price swept below a low for BUY, above a high for SELL)?",
            "Was there an MSS + displacement candle following the sweep, confirming reversal?",
            "Is there a FVG or OTE confluence zone near the entry?",
            "Is TP targeting a H4 DoL level with a minimum 2.5:1 RR?",
            "Is the entry signal a combination of sweep + MSS + FVG (3-way confluence) or just one element?",
        ],
    },

    # ══════════════════════════════════════════════════════════════════════
    # 12  LIQUIDITY_SWEEP_REVERSAL
    # ══════════════════════════════════════════════════════════════════════
    "LIQUIDITY_SWEEP_REVERSAL": {
        "description": (
            "Liquidity Sweep Reversal — M15+H4 multi-TF strategy. "
            "STEP1: H4 EMA200 sets the bias. "
            "STEP2: H4/Bias alignment check (score bullish/bearish). "
            "STEP3: detect liquidity sweep on M15 (wick past major level + close back inside). "
            "STEP4: M5 displacement confirms entry. "
            "Entry after displacement candle close. "
            "SL beyond the sweep extreme by max(ATR×0.15, 3× spread); TP = opposing Draw on Liquidity, at least RR 3.0. "
            "Max 4/day."
        ),
        "indicators": [
            "H4 EMA200 bias",
            "H4 EMA50 trend",
            "M15 swing high/low (liquidity zones)",
            "M15 liquidity sweep",
            "M5 displacement candle",
            "FVG / Order Block on M5",
            "ATR(14)",
            "Draw on Liquidity levels",
        ],
        "key_levels": [
            "H4 EMA200 and EMA50",
            "M15 swing high/low (liquidity targets)",
            "Sweep level",
            "M5 displacement candle",
            "M5 FVG / OB zone",
            "Sweep extreme (SL reference)",
        ],
        "checklist": [
            "Was the H4 EMA200 clearly BULL or BEAR at the time of the sweep?",
            "Was there a liquidity sweep (wick past a major level) before the signal — and did price close back inside the structure?",
            "Was the H4 bias aligned with the sweep direction (or was this a counter-trend trade)?",
            "Was the M5 displacement candle a body > ATR confirming institutional participation?",
            "Is TP targeting the opposing Draw on Liquidity with a minimum 3:1 RR?",
            "Was this a counter-trend trade — if so, was there a pullback of at least 50% of the sweep distance to justify entry?",
        ],
    },

    # ══════════════════════════════════════════════════════════════════════
    # 13  TRADING_SASHA
    # ══════════════════════════════════════════════════════════════════════
    "TRADING_SASHA": {
        "description": (
            "TrADING_SASHA — 3-GATE directional pipeline. "
            "GATE1: H4 bias (BULL/BEAR/NEUTRAL) + Premium/Discount zone. NEUTRAL → HOLD immediately. "
            "GATE2: M15 confluence ONLY in H4 direction (BUY in Discount, SELL in Premium). "
            "Opposing signals are negative filters, not extra points. "
            "GATE3: M5 confirmation: ICT OTE (62-79%) + MSS + momentum candle. "
            "SL behind nearest SMC zone + buffer; TP at first opposing liquidity (min RR 2.0). "
            "Sessions: London+NY, no daily cap."
        ),
        "indicators": [
            "H4 EMA50 bias + Premium/Discount zone",
            "M15 confluence (FVG, OB, EQH/EQL, sweep, CHoCH, BOS)",
            "M5 OTE 62-79% Fibonacci",
            "M5 MSS + momentum candle",
            "ATR(14)",
            "Nearest SMC liquidity zone (SL/TP reference)",
        ],
        "key_levels": [
            "H4 Premium/Discount zone",
            "M15 confluence in H4 direction",
            "M5 OTE 62-79% retracement",
            "M5 MSS candle",
            "Nearest SMC liquidity zone",
        ],
        "checklist": [
            "Was H4 clearly BULL or BEAR at GATE1 — and did GATE1 fail or pass?",
            "In GATE2, were confluence signals ONLY in the H4 direction (not mixed with opposing signals)?",
            "In GATE3, was the M5 entry at an OTE 62-79% retracement with MSS + momentum candle confirmation?",
            "Was the entry taken IN the H4 Premium/Discount zone (correct zone for the direction)?",
            "Was the SL placed behind the nearest valid SMC zone (not too tight)?",
            "Was TP at a liquidity zone with a minimum 2:1 RR?",
        ],
    },

    # ══════════════════════════════════════════════════════════════════════
    # 14  SMC_ICT (base — same pipeline as TRADING_SASHA)
    # ══════════════════════════════════════════════════════════════════════
    "SMC_ICT": {
        "description": (
            "SMC_ICT — Smart Money Concepts strategy. "
            "Multi-TF: H4 bias (EMA50) → M15 confluence → M5 entry. "
            "H4: EMA50 trend direction + Premium/Discount. "
            "M15: FVG, OB, EQH/EQL, sweep, CHoCH, BOS in H4 direction. "
            "M5: displacement + momentum candle. "
            "SL behind nearest SMC zone; TP at first opposing liquidity (min RR 2.5)."
        ),
        "indicators": [
            "H4 EMA50",
            "M15 FVG / OB / EQH / EQL / sweep / BOS / CHoCH",
            "M5 displacement candle",
            "ATR(14)",
            "H4 Premium/Discount zone",
        ],
        "key_levels": [
            "H4 EMA50 direction",
            "M15 SMC zones",
            "M5 displacement confirmation",
            "Nearest SMC liquidity (SL reference)",
            "First opposing liquidity (TP target)",
        ],
        "checklist": [
            "Was H4 EMA50 clearly aligned with the signal direction?",
            "Were M15 SMC zones (FVG/OB/sweep) identified in the correct H4 direction?",
            "Was there an M5 displacement candle confirming the entry?",
            "Is the entry inside the H4 Premium (for SELL) or Discount (for BUY) zone?",
            "Is TP targeting the first opposing liquidity zone with a minimum 2.5:1 RR?",
        ],
    },

    "SMC_ICT_BOOST": {
        "description": (
            "SMC_ICT_BOOST — same pipeline as SMC_ICT_LIQUIDITY. "
            "Multi-TF: H4 bias → M15 confluence → M5 entry. "
            "Its min_confidence attribute (35) is never read, so it applies no extra filter. "
            "Same indicators and levels as SMC_ICT."
        ),
        "indicators": [
            "H4 EMA50",
            "M15 FVG / OB / EQH / EQL / sweep / BOS / CHoCH",
            "M5 displacement candle",
            "ATR(14)",
            "H4 Premium/Discount zone",
        ],
        "key_levels": [
            "H4 EMA50 direction",
            "M15 SMC zones in H4 direction",
            "M5 displacement",
            "H4 Premium/Discount zone",
        ],
        "checklist": [
            "Was H4 EMA50 clearly aligned with the signal direction?",
            "Were M15 SMC zones in the correct H4 direction?",
            "Was the M5 displacement candle confirmed?",
            "Was the entry inside the H4 Premium (SELL) or Discount (BUY) zone?",
            "Is TP at opposing liquidity with at least 2.5:1 RR?",
        ],
    },

    "SMC_ICT_BEST": {
        "description": (
            "SMC_ICT_BEST — same pipeline as SMC_ICT_LIQUIDITY. "
            "Its min_confidence attribute (50) is never read, so it applies no extra filter. "
            "Same indicators as SMC_ICT."
        ),
        "indicators": [
            "H4 EMA50",
            "M15 FVG / OB / EQH / EQL / sweep / BOS / CHoCH",
            "M5 displacement candle",
            "ATR(14)",
            "H4 Premium/Discount zone",
        ],
        "key_levels": [
            "H4 EMA50 direction",
            "M15 SMC zones in H4 direction",
            "M5 displacement",
            "H4 Premium/Discount zone",
        ],
        "checklist": [
            "Was H4 EMA50 clearly aligned with the signal direction?",
            "Were M15 SMC zones in the correct H4 direction?",
            "Was the M5 displacement candle confirmed?",
            "Was the entry inside the H4 Premium (SELL) or Discount (BUY) zone?",
            "Is TP at opposing liquidity with at least 2.5:1 RR?",
        ],
    },

    "SMC_ICT_LIQUIDITY": {
        "description": (
            "SMC_ICT_LIQUIDITY — liquidity-focused SMC/ICT. "
            "Same pipeline as SMC_ICT but prioritizes EQH/EQL and sweep detection. "
            "Same multi-TF structure: H4 bias → M15 zones → M5 entry."
        ),
        "indicators": [
            "H4 EMA50",
            "M15 EQH / EQL (liquidity levels)",
            "M15 FVG / OB / sweep / BOS / CHoCH",
            "M5 displacement candle",
            "ATR(14)",
        ],
        "key_levels": [
            "H4 EMA50 direction",
            "M15 EQH/EQL levels",
            "M15 FVG/OB/sweep zones",
            "M5 displacement",
        ],
        "checklist": [
            "Was H4 EMA50 aligned with the signal direction?",
            "Was the entry triggered by a liquidity sweep of EQH/EQL levels?",
            "Were M15 FVG/OB zones present in the H4 direction?",
            "Was the M5 displacement candle confirmed?",
            "Is TP at the next liquidity level with at least 2.5:1 RR?",
        ],
    },

    # ══════════════════════════════════════════════════════════════════════
    # 18  QNN_REGIME
    # ══════════════════════════════════════════════════════════════════════
    "QNN_REGIME": {
        "description": (
            "QNN Regime — ML Random Forest regime detection on H4. "
            "STEP1: H4 features = QWI (Quantum Wave Indicator), RSI-14, ATR-normalized vol, "
            "EMA21/55 spread, MACD histogram. "
            "STEP2: regime must NOT be NEUTRAL. "
            "STEP3: M15 QWI crossover in regime direction. "
            "STEP4: RSI not extreme at entry. "
            "STEP5: M5 displacement candle body >1× ATR. "
            "SL = M15 ATR×1.5 (at least the symbol minimum) + spread; TP = 2.5× that ATR distance. "
            "Max 1/day/symbol."
        ),
        "indicators": [
            "H4 RandomForest regime (BULL/BEAR/NEUTRAL)",
            "H4 QWI (Quantum Wave Indicator)",
            "H4 RSI(14)",
            "H4 ATR-normalized volatility",
            "H4 EMA21/55 spread",
            "M15 QWI crossover",
            "M5 displacement candle",
            "ATR(14)",
        ],
        "key_levels": [
            "H4 regime decision",
            "M15 QWI crossover",
            "M5 displacement body vs ATR",
            "M15 ATR×1.5 (SL distance)",
        ],
        "checklist": [
            "Was the H4 RandomForest regime clearly BULL or BEAR (not NEUTRAL)?",
            "Was the M15 QWI crossover in the regime direction?",
            "Was RSI in a non-extreme zone on M15 at entry (not chasing)?",
            "Was the M5 displacement candle body >1× ATR, confirming institutional flow?",
            "Is the regime classification consistent with what the chart shows on H4 (or did the model misclassify)?",
        ],
    },

    # ══════════════════════════════════════════════════════════════════════
    # 19  JUAN_SWING_FIB
    # ══════════════════════════════════════════════════════════════════════
    "JUAN_SWING_FIB": {
        "description": (
            "Juan Swing Fib — Fibonacci swing trading. "
            "D1 SMA200 sets long-term bias. "
            "H4: last major swing → Fibonacci 50%, 61.8%, 78.6% levels. "
            "H1: equal highs/lows liquidity sweep near Fib zone. "
            "M15: BOS in bias direction or price inside 61.8% zone. "
            "Entry: limit at 61.8% Fib or market after M15 BOS. "
            "SL beyond 78.6% + ATR buffer. "
            "TP1 = previous H4 swing H/L (1:2 min); TP2 = next H4 liquidity (1:4). "
            "Sessions: NY only (14-23 server time)."
        ),
        "indicators": [
            "D1 SMA200",
            "H4 Fibonacci 50% / 61.8% / 78.6%",
            "H4 swing high/low",
            "H1 equal highs/lows sweep",
            "M15 BOS",
            "ATR(14)",
        ],
        "key_levels": [
            "D1 SMA200",
            "H4 61.8% Fibonacci retracement",
            "H4 78.6% (invalidation level)",
            "H1 equal highs/lows",
            "M15 BOS",
        ],
        "checklist": [
            "Was D1 SMA200 aligned with the trade direction?",
            "Was the entry at or near the 61.8% Fibonacci retracement of the H4 swing?",
            "Was there an H1 equal-highs/lows sweep near the Fib zone (trigger)?",
            "Was M15 showing a BOS in the bias direction, confirming the entry?",
            "Is TP1 targeting the previous H4 swing high/low for a minimum 2:1 RR?",
        ],
    },

    # ══════════════════════════════════════════════════════════════════════
    # 20  PAUL_COT_FUNDAMENTAL
    # ══════════════════════════════════════════════════════════════════════
    "PAUL_COT_FUNDAMENTAL": {
        "description": (
            "Paul COT Fundamental — COT-lite macro strategy. "
            "NO real CFTC data — technical proxy only: H4 price displacement, RSI(14), MACD histogram. "
            "STEP1 (H4 equiv): RSI + MACD alignment + net displacement bias. "
            "STEP2: H4 RSI divergence (price makes new H/L, RSI doesn't confirm). "
            "STEP3: H1 MACD cross in bias direction. "
            "Entry at H4 candle close after divergence confirmed. "
            "TP: the order carries TP1 (1:1.5) only; TP2, TP3 and the SMA20 are reported, no partial close or trailing exists. "
            "SL: last H4 major swing."
        ),
        "indicators": [
            "H4 RSI(14) (COT proxy)",
            "H4 MACD histogram",
            "H4 RSI divergence",
            "H1 MACD cross",
            "H4 net displacement (momentum proxy)",
            "H4 SMA20 (reported, not used to exit)",
        ],
        "key_levels": [
            "H4 RSI divergence point",
            "H1 MACD cross",
            "Last H4 major swing (SL reference)",
            "H4 SMA20 (trailing TP trigger)",
        ],
        "checklist": [
            "Was H4 RSI showing divergence at the entry (price new H/L but RSI not confirming)?",
            "Was H1 MACD crossed in the bias direction at the trigger candle?",
            "Was the entry on a H4 candle close (not an intrabar signal)?",
            "Was the SL placed at the last major H4 swing — not too tight?",
            "Was TP1 hit at the 1:1.5 target?",
        ],
    },

    # ══════════════════════════════════════════════════════════════════════
    # 29  TREND_BREAKOUT_D1
    # ══════════════════════════════════════════════════════════════════════
    "TREND_BREAKOUT_D1": {
        "description": (
            "Trend Breakout D1 — daily time-series momentum. "
            "Long: yesterday's D1 close is the first above the 20-day high, and above SMA(200). Short: the mirror. "
            "Entry at market on the 10:00 server M15 bar, if price is still beyond the channel. "
            "SL = 2× ATR(20) daily. TP = 3R. One signal per symbol per day. "
            "Expects a low win rate and a few large winners."
        ),
        "indicators": [
            "D1 20-day channel high and low",
            "D1 SMA(200)",
            "D1 ATR(20)",
        ],
        "key_levels": [
            "20-day channel level",
            "SMA(200)",
            "2× ATR(20) stop distance",
            "3R target",
        ],
        "checklist": [
            "Was yesterday's D1 close the first one beyond the 20-day channel?",
            "Was that close on the right side of SMA(200)?",
            "Was price still beyond the channel at the 10:00 server bar?",
            "Is the stop 2× ATR(20) daily and the target 3R from the entry?",
            "Did the move continue over several days, or was it a false breakout in a range?",
        ],
    },

    # ══════════════════════════════════════════════════════════════════════
    # 30  LONDON_BREAKOUT_XAU
    # ══════════════════════════════════════════════════════════════════════
    "LONDON_BREAKOUT_XAU": {
        "description": (
            "London Breakout Gold — breakout of the range formed before the London open, closed the same day. "
            "Range: high and low from 03:00 to 08:00 server, skipped under 0.3 % or over 1.6 % of price. "
            "Entry at market on the first M15 close beyond the range by 0.2, until 21:00, one trade a day. "
            "SL = other side of the range, 0.6 % of price at most. TP = 2.5R. Stop moved to the entry at +1.5R. "
            "Closed at 21:15 server. Not validated: lost money from 2020 to 2023."
        ),
        "indicators": [
            "03:00-08:00 server range high and low",
        ],
        "key_levels": [
            "Range high and low",
            "Entry price as the stop after +1.5R",
            "2.5R target",
        ],
        "checklist": [
            "Was the range between 0.3 % and 1.6 % of price?",
            "Was this the first M15 close beyond the range by 0.2 today?",
            "Was the stop on the other side of the range, or at 0.6 % of price?",
            "Did the stop move to the entry at +1.5R, and was the trade out by 21:15 server?",
        ],
    },

    # ══════════════════════════════════════════════════════════════════════
    # 31  ICHIMOKU_XAU_H1
    # ══════════════════════════════════════════════════════════════════════
    "ICHIMOKU_XAU_H1": {
        "description": (
            "Ichimoku Gold H1 — trend entry on closed H1 bars, settings 9 / 26 / 52. "
            "Long: Tenkan crosses above Kijun, close above the cloud and above the close of 26 bars earlier. "
            "Short: the mirror image. Entry at market on the M15 bar that closes with the H1 bar. "
            "SL = lowest low (highest high) of the last 26 H1 bars. No real target (20R, never reached). "
            "Closed when Tenkan goes back across Kijun on a closed H1 bar. Not validated: negative from 2020 to 2023."
        ),
        "indicators": [
            "Tenkan (9) and Kijun (26) on H1",
            "Cloud: Senkou A and Senkou B (52), drawn 26 bars ahead",
        ],
        "key_levels": [
            "Kijun and Tenkan",
            "Cloud top and bottom",
            "26-bar low or high as the stop",
        ],
        "checklist": [
            "Did Tenkan cross Kijun on the H1 bar that just closed?",
            "Was the close on the right side of the cloud and of the close 26 bars earlier?",
            "Was the stop at the 26-bar extreme?",
            "Was the trade closed on the first H1 bar with Tenkan back across Kijun?",
        ],
    },

    # ══════════════════════════════════════════════════════════════════════
    # 21  TRIPLE_RSI_MEAN_REVERSION
    # ══════════════════════════════════════════════════════════════════════
    "TRIPLE_RSI_MEAN_REVERSION": {
        "description": (
            "Triple RSI Mean Reversion — quantitative long-only strategy. "
            "ALL 4 conditions must be true simultaneously on H4 or D1: "
            "  1. RSI(2) < 10 — extreme short-term panic "
            "  2. RSI(4) < 30 — short-term oversold confirmed "
            "  3. RSI(14) < 45 — medium-term weakness confirmed "
            "  4. Price > SMA(200) — long-term uptrend intact "
            "Entry: market at candle close when all conditions met. "
            "SL: 2× ATR(14) below entry. "
            "TP: fixed at 2× the SL distance; paper trading also closes when RSI(4) > 60. "
            "No time-stop is implemented. "
            "LONG ONLY — no shorting."
        ),
        "indicators": [
            "H4/D1 RSI(2)",
            "H4/D1 RSI(4)",
            "H4/D1 RSI(14)",
            "H4/D1 SMA(200)",
            "ATR(14)",
        ],
        "key_levels": [
            "RSI(2) < 10 (extreme)",
            "RSI(4) < 30 (confirmed)",
            "RSI(14) < 45 (medium)",
            "Price > SMA(200) (trend intact)",
            "ATR×2 SL distance",
            "RSI(4) crossing 60 (paper trading exit only)",
        ],
        "checklist": [
            "Were ALL 4 conditions met simultaneously: RSI(2)<10, RSI(4)<30, RSI(14)<45, price>SMA200?",
            "Was price above the SMA(200) on H4/D1, confirming the long-term uptrend?",
            "Was the entry at a candle close (not an intrabar signal)?",
            "Was the SL placed at exactly 2× ATR below entry — not widened by the strategy?",
            "Did the fixed TP or the SL close the trade, or (paper only) RSI(4) crossing above 60?",
        ],
    },

    # ══════════════════════════════════════════════════════════════════════
    # 22  MOMENTUM_CROSS_ASSET
    # ══════════════════════════════════════════════════════════════════════
    "MOMENTUM_CROSS_ASSET": {
        "description": (
            "Momentum Cross-Asset — monthly rebalancing strategy. "
            "Rank 11 symbols by 12-1 momentum: "
            "  TOP 2  → LONG "
            "  BOTTOM 2 → SHORT "
            "  Middle → HOLD "
            "Momentum = (Price[t-21] - Price[t-252]) / Price[t-252]. "
            "Rebalance: first weekday of each month at 01:00 server time only. "
            "Up to 2 longs and 2 shorts. "
            "SL: 3% stop, TP: 9% target (3:1 RR)."
        ),
        "indicators": [
            "12-1 momentum (252-day return)",
            "D1 price vs 252-day level",
            "Monthly ranking",
        ],
        "key_levels": [
            "252-day momentum ranking",
            "Top-2 / Bottom-2 selection",
            "3% SL (capital risk)",
            "9% TP (3:1 RR target)",
        ],
        "checklist": [
            "Was this trade triggered on the first weekday of the month at 01:00 server time (the only valid entry window)?",
            "Was the symbol correctly ranked in the TOP 2 (LONG) or BOTTOM 2 (SHORT) for the month?",
            "Was this a duplicate signal for the same month?",
            "Was the 3% SL placed correctly (was the stop-loss exactly 3% from entry)?",
            "Was the 9% TP (3:1 RR) targeted — and was it achieved or did the market reverse first?",
        ],
    },

    # ══════════════════════════════════════════════════════════════════════
    # 23  MACRO_NEWS_SNIPER
    # ══════════════════════════════════════════════════════════════════════
    "MACRO_NEWS_SNIPER": {
        "description": (
            "Macro News Sniper — high-RRR news trading. "
            "Active from 2 to 30 minutes after high-impact news (NFP, CPI, FOMC, etc.): no entry while a release is pending. "
            "STEP1: H1 VWAP (≈SMA50) + EMA200 pre-news bias. "
            "STEP2: wait for news spike direction on M5. "
            "STEP3: wait for M5 FVG retracement after spike. "
            "Entry at 50% of M5 FVG. SL = 15 pips. TP = 10× the SL distance. "
            "Expected 2-5 trades/month; no cap is coded."
        ),
        "indicators": [
            "High-impact news event (NFP / CPI / FOMC / etc.)",
            "M5 spike direction",
            "M5 FVG retracement",
            "H1 VWAP / EMA200 pre-news bias",
            "M5 FVG midpoint (entry level)",
        ],
        "key_levels": [
            "News event time and direction",
            "Pre-news H1 VWAP/EMA200 bias",
            "M5 spike extreme",
            "M5 FVG 50% level",
            "15 pip SL",
        ],
        "checklist": [
            "Was the trade inside the window: from 2 to 30 minutes after a high-impact event?",
            "Was the spike direction on M5 aligned with the pre-news H1 bias?",
            "Was entry at the 50% retracement level of the M5 FVG — not at the spike extreme?",
            "Was the 15 pip SL respected or hit by noise?",
            "Was the 10:1 target realistic for this event, or did price reverse first?",
        ],
    },

    # ══════════════════════════════════════════════════════════════════════
    # 24  STATISTICAL_ARBITRAGE
    # ══════════════════════════════════════════════════════════════════════
    "STATISTICAL_ARBITRAGE": {
        "description": (
            "Statistical Arbitrage — single-leg z-score mean reversion against a basket (no hedge leg, so not market-neutral). "
            "3 baskets: forex (EURUSD, GBPUSD...), metals (XAUUSD, XAGUSD), indices (US100.cash, US30.cash). "
            "Compute 20-bar z-score of each symbol vs basket mean return. "
            "z > +Z_ENTRY → overperformer → SELL. z < -Z_ENTRY → underperformer → BUY. "
            "SL = ATR×1.5, TP = ATR×3.0 (1:2 RR). "
            "Operates on H1 (or H1 fallback). "
            "Note: disabled in paper trading (0W/11L on 24 Feb)."
        ),
        "indicators": [
            "Rolling 20-bar z-score vs basket mean",
            "Basket mean return",
            "ATR(14)",
            "H1 timeframe",
        ],
        "key_levels": [
            "Z-score entry threshold",
            "Basket mean",
            "ATR×1.5 SL",
            "ATR×3.0 TP",
        ],
        "checklist": [
            "Was the z-score clearly beyond the entry threshold (not borderline)?",
            "Was the basket return diverging from its mean (not mean-reverting already)?",
            "Was the H1 timeframe appropriate for the signal — or was there a lag?",
            "Was the 1:2 RR (ATR×1.5 SL / ATR×3 TP) achievable from the entry level?",
            "Given this strategy is disabled (0W/11L), should this trade have been filtered by the validator?",
        ],
    },

    # ══════════════════════════════════════════════════════════════════════
    # 25  CHOON_SCALP
    # ══════════════════════════════════════════════════════════════════════
    "CHOON_SCALP": {
        "description": (
            "Choon Scalp — high-frequency scalping. "
            "Max 3 trades/day. The +200/-100 pip daily limits cannot be reached with 3 trades of 12 pips. "
            "STEP1: H1 EMA20 bias. STEP2: H1 2 nearest S/R levels. "
            "STEP3: M5 BB(20,2) outer touch + RSI(14) divergence. "
            "STEP4: M5 next candle body in reversal direction. "
            "Entry: market at the close of that candle. SL = 12 pips. TP = 12 pips (RRR 1:1). "
            "Position size comes from the account risk setting. "
            "Sessions, server time: London Open (9-13:30) / NY Open (14-18:30)."
        ),
        "indicators": [
            "H1 EMA20 bias",
            "H1 2 nearest S/R levels",
            "M5 Bollinger Bands (20,2)",
            "M5 RSI(14) divergence",
            "M5 reversal candle body",
        ],
        "key_levels": [
            "H1 EMA20",
            "H1 S/R levels",
            "M5 BB outer band touch",
            "M5 RSI divergence",
            "12 pip SL/TP",
        ],
        "checklist": [
            "Was H1 EMA20 aligned with the scalping direction?",
            "Was the M5 candle at the BB outer band with RSI divergence — a clear reversal setup?",
            "Was the entry triggered on the NEXT candle after the divergence, not the same candle?",
            "Was the 1:1 RR (12 pip SL/TP) achieved — or did the market retrace after the entry candle?",
            "Was this trade within the limit of 3 trades per day?",
        ],
    },

    # ══════════════════════════════════════════════════════════════════════
    # 26  PEPIJN_PYRAMID
    # ══════════════════════════════════════════════════════════════════════
    "PEPIJN_PYRAMID": {
        "description": (
            "Pepijn Pyramid — momentum swing. "
            "STEP1: H4 BOS direction (market structure bias). "
            "STEP2: H1: FVG or OB in bias direction (wait 15-30min after session open). "
            "STEP3: M5 CHoCH for precise entry. "
            "The pyramid levels (+1R, +2R, 50% close at +3R) are reported only: nothing adds to or partly closes the position. "
            "SL: below last M5 swing low (long) / above swing high (short). "
            "TP: 2× ATR beyond the H4 BOS level, or 2.5× the SL distance when that gives less than RR 1.5. "
            "Sessions, server time: London 10:15-19:00 / NY 16:45-23:00."
        ),
        "indicators": [
            "H4 BOS direction",
            "H1 FVG / Order Block",
            "M5 CHoCH (Change of Character)",
            "H4 swing high/low",
            "ATR(14)",
        ],
        "key_levels": [
            "H4 BOS direction",
            "H1 FVG/OB zone",
            "M5 CHoCH",
            "H4 swing high/low",
            "+1R / +2R levels (reported only)",
        ],
        "checklist": [
            "Was H4 clearly showing a BOS in the trade direction?",
            "Was the H1 FVG/OB zone identified and the entry triggered at or near that zone?",
            "Was the M5 CHoCH confirmed before entry?",
            "Was the SL below the last M5 swing low (long) or above the last M5 swing high (short)?",
            "Did price reach +1R, +2R or +3R before the trade closed?",
        ],
    },

    # ══════════════════════════════════════════════════════════════════════
    # 27  BB_SQUEEZE_SCALPING
    # ══════════════════════════════════════════════════════════════════════
    "BB_SQUEEZE_SCALPING": {
        "description": (
            "BB Squeeze Scalping — volatility squeeze expansion strategy. "
            "STEP1 (H4): skip in LOW_VOL regime (VolRegimeFilter). "
            "STEP2 (M5): BB(20,2) squeeze: current width <65% of 20-bar mean. "
            "STEP3 (M5): expansion confirmed: current width >4% above previous bar. "
            "STEP4 (M5): direction via price vs BB midline + RSI(14). "
            "STEP5 (H4): EMA20 trend alignment bonus (+12 confidence if aligned). "
            "Entry at M5 close. SL = ATR×0.5. TP = ATR×1.5 (RR=3.0). "
            "Max 5/day/symbol."
        ),
        "indicators": [
            "H4 Volatility Regime (HIGH / NORMAL / LOW)",
            "M5 Bollinger Bands (20,2)",
            "BB squeeze depth (% below mean width)",
            "M5 price vs BB midline",
            "M5 RSI(14)",
            "H4 EMA20",
            "ATR(14)",
        ],
        "key_levels": [
            "VolRegime label",
            "BB squeeze depth",
            "BB midline (direction reference)",
            "M5 RSI(14)",
            "H4 EMA20 alignment bonus",
            "ATR×0.5 SL / ATR×1.5 TP (3:1 RR)",
        ],
        "checklist": [
            "Was the H4 regime NORMAL_VOL or HIGH_VOL — not LOW_VOL (which should have been a HOLD)?",
            "Was the BB squeeze genuine: width <65% of its 20-bar mean?",
            "Was the expansion confirmed (width growing >4% above previous bar) before entry?",
            "Was price above the BB midline for BUY (below for SELL) with RSI confirming?",
            "Was the H4 EMA20 aligned with the trade direction (bonus +12 confidence)?",
            "Is the 3:1 RR (SL=ATR×0.5, TP=ATR×1.5) achievable from the entry level?",
        ],
    },

    # ══════════════════════════════════════════════════════════════════════
    # 28  TJR
    # ══════════════════════════════════════════════════════════════════════
    "TJR": {
        "description": (
            "TJR — 6-Step Institutional Daytrading Framework. "
            "STEP1 (H4): liquidity sweep (wick above/below swing H/L + close back inside). "
            "STEP2 (M15): first confirmation: BOS/CHoCH/FVG/IFVG/79% extension. "
            "STEP3 (M15): continuation zone: FVG/OB/Breaker Block/EQ (50%). "
            "STEP4 (M5): micro-confirmation: BOS/CHoCH/FVG on lower TF. "
            "STEP5: entry logic. SL beyond invalidation; size comes from the account risk setting. "
            "STEP6: target nearest DoL at min 2.0 RR. "
            "SMT divergence pairs: EURUSD↔GBPUSD, USDJPY↔GBPJPY, XAUUSD↔XAGUSD."
        ),
        "indicators": [
            "H4 liquidity sweep (swing H/L wick + close inside)",
            "M15 BOS / CHoCH / FVG / 79% extension",
            "M15 OB / Breaker Block / EQ 50%",
            "M5 BOS / CHoCH / FVG",
            "SMT divergence (optional correlated pair)",
            "H4 Draw on Liquidity",
            "ATR(14)",
        ],
        "key_levels": [
            "H4 sweep level",
            "M15 first confirmation (BOS/CHoCH/FVG/79%)",
            "M15 continuation zone (OB/Breaker/EQ 50%)",
            "M5 micro-confirmation",
            "H4 DoL (TP target)",
        ],
        "checklist": [
            "Was there a H4 liquidity sweep (wick past swing high/low, close back inside) before the signal?",
            "Was STEP2 (M15) confirmation present: BOS, CHoCH, FVG, or 79% extension?",
            "Was STEP3 (M15) continuation zone identified (OB, Breaker Block, or EQ 50%)?",
            "Was STEP4 (M5) micro-confirmation present?",
            "Was SMT divergence checked (EURUSD↔GBPUSD, USDJPY↔GBPJPY, XAUUSD↔XAGUSD) — and did it confirm or contradict the setup?",
            "Was TP targeting the nearest H4 DoL with at least 2:1 RR?",
        ],
    },

}

# ─────────────────────────────────────────────────────────────────────────────
# Aliases — point to the canonical entry without duplicating content
# ─────────────────────────────────────────────────────────────────────────────

_research_timeframes, _research_cards = prompt_configs()   # the 22 research rules in paper
STRATEGY_TIMEFRAMES.update(_research_timeframes)
STRATEGIES_CONFIG.update(_research_cards)

STRATEGIES_CONFIG["FTMO_SMC_ICT_BEST"] = STRATEGIES_CONFIG["SMC_ICT_BEST"]
STRATEGIES_CONFIG["GAMMA_SCALPING"]    = STRATEGIES_CONFIG["BB_SQUEEZE_SCALPING"]
# Callers look up the upper-cased factory name
STRATEGIES_CONFIG["MOVINGAVERAGE"]      = STRATEGIES_CONFIG["MovingAverage"]
STRATEGIES_CONFIG["VOLUMEPROFILE_FTMO"] = STRATEGIES_CONFIG["VOLUME_PROFILE_FTMO"]
STRATEGY_TIMEFRAMES["MOVINGAVERAGE"]      = STRATEGY_TIMEFRAMES["MovingAverage"]
STRATEGY_TIMEFRAMES["VOLUMEPROFILE_FTMO"] = STRATEGY_TIMEFRAMES["VOLUME_PROFILE_FTMO"]

# ─────────────────────────────────────────────────────────────────────────────
# DEFAULT — fallback pour stratégies inconnues
# ─────────────────────────────────────────────────────────────────────────────

DEFAULT_STRATEGY_CONFIG: Dict[str, Any] = {
    "description": (
        "Unknown strategy — generic analysis. "
        "Assess the trade setup using general technical analysis principles."
    ),
    "indicators": [
        "Price action",
        "Volume / tick volume",
        "ATR(14)",
        "Support and resistance",
        "Trend direction",
    ],
    "key_levels": [
        "Support and resistance",
        "Entry zone",
        "Stop loss level",
        "Take profit level",
        "ATR-based SL and TP",
    ],
    "checklist": [
        "Is the entry level clearly visible on the chart as a valid technical zone?",
        "Does price action confirm the trade direction (candle patterns, structure)?",
        "Are SL and TP at logical technical levels (not arbitrary)?",
        "Is there any conflicting signal visible on the chart (divergence, squeeze, reversal pattern)?",
        "What is the overall market structure at the time of entry — trend, range, or unclear?",
    ],
}

DEFAULT_TIMEFRAMES = "M15, H4"


# ─────────────────────────────────────────────────────────────────────────────
# build_analysis_prompt(trade_data: dict) → str
# ─────────────────────────────────────────────────────────────────────────────

def _safe(val, default="N/A"):
    """Return val as string if truthy and non-zero, else default."""
    if val is None:
        return default
    if isinstance(val, (int, float)) and val == 0:
        return default
    s = str(val).strip()
    return s if s else default


def _join(lst: list, sep=" | ", default="N/A") -> str:
    """Join non-N/A items with separator."""
    filtered = [str(x) for x in lst if _safe(x) != default]
    return sep.join(filtered) if filtered else default


def _bool_icon(val) -> str:
    """Return ✅ / ❌ icon for boolean-ish values."""
    if isinstance(val, bool):
        return "✅" if val else "❌"
    if isinstance(val, (int, float)):
        return "✅" if val else "❌"
    s = str(val).lower()
    if s in ("true", "1", "yes"):
        return "✅"
    if s in ("false", "0", "no"):
        return "❌"
    return "⚠️"


def _arrow(direction: str) -> str:
    """Return directional arrow for trend/zone."""
    d = str(direction).upper()
    if "BULL" in d or "LONG" in d or "UP" in d or "BUY" in d:
        return "🟢"
    if "BEAR" in d or "SHORT" in d or "DOWN" in d or "SELL" in d:
        return "🔴"
    if "NEUTRAL" in d or "SIDE" in d or "RANGE" in d:
        return "⚪"
    return "⚪"


def _score_bar(score: float, max_score: float = 30.0) -> str:
    """Return visual score bar e.g. '[██░░░░░] 18/30'."""
    try:
        score = float(score)
        pct = max(0.0, min(1.0, score / float(max_score)))
        filled = round(pct * 10)
        empty = 10 - filled
        bar = "█" * filled + "░" * empty
        return f"[{bar}] {score:.0f}/{max_score:.0f}"
    except (TypeError, ValueError):
        return f"?/{max_score:.0f}"


def build_analysis_prompt(trade_data: Dict) -> str:
    """
    Builds a strategy-specific Gemini analysis prompt from trade_data.
    Falls back to DEFAULT_STRATEGY_CONFIG if strategy not found.
    Normalizes strategy name to uppercase before lookup.

    Args:
        trade_data: dict — must contain a "strategy" key (not "strategy_name").
    Returns:
        Complete prompt string for Gemini.
    """
    from datetime import datetime, timezone as _tz
    NL = "\n"
    SEP = "═" * 54
    TS = datetime.now(tz=_tz.utc).isoformat()

    # ── Strategy / config ───────────────────────────────────────────────────
    raw_strategy = str(trade_data.get("strategy", "")).strip()
    strategy    = raw_strategy.upper()

    config = STRATEGIES_CONFIG.get(strategy) or DEFAULT_STRATEGY_CONFIG

    if strategy and strategy not in STRATEGIES_CONFIG:
        import logging
        logging.getLogger("ai_post_trade_").warning(
            f"[PROMPT_BUILDER] Strategy '{raw_strategy}' not in STRATEGIES_CONFIG"
            " — using default config"
        )

    # ── Normalize key names (handles both naming conventions) ─────────────
    # Strategies put regime, session, zone... in their signal metadata
    signal_meta = trade_data.get("signal_metadata") or {}
    meta = {**(signal_meta.get("htf_analysis") or {}), **signal_meta}

    def _f(key: str):
        value = trade_data.get(key)
        return _safe(meta.get(key) if value is None else value)

    def _first(*keys):
        # _safe turns a missing value into "N/A", which `or` would keep
        return next((v for v in map(_f, keys) if v != "N/A"), "N/A")

    symbol      = _f("symbol")
    action      = _f("action")
    ticket      = _f("ticket")
    outcome     = _f("outcome")
    profit      = _f("profit")
    duration    = _f("duration")
    entry       = _f("entry")
    sl          = _f("sl")
    tp          = _f("tp")
    reason      = _first("reason", "main_reason")
    timeframes  = STRATEGY_TIMEFRAMES.get(strategy) or DEFAULT_TIMEFRAMES
    rr          = _f("rr")
    h4_dir      = _f("h4_direction")
    h4_zone     = _first("h4_zone", "zone")
    h4_conf     = _f("h4_confluence")
    h4_opp      = _f("h4_opposing")
    m15_conf    = _f("m15_confluence")
    m15_opp     = _f("m15_opposing")
    m5_pat      = _f("m5_pattern")
    g1          = _f("g1_score")
    g2          = _f("g2_score")
    g3          = _f("g3_score")
    total_score = _f("total_score")
    htf_trend   = _first("htf_trend", "trend", "h4_direction")
    zone        = _f("zone")
    price_pos   = _f("price_position")

    # ── Zones string ───────────────────────────────────────────────────────
    zone_keys = ["h4_zone_1", "h4_zone_2", "m15_zone_1", "m15_zone_2", "m15_zone_3"]
    zones_str = _join([_f(k) for k in zone_keys])

    # ── Signal / execution context ─────────────────────────────────────────
    sig        = _first("signal", "action")
    # A trade with a ticket reached the market unless told otherwise
    executed    = trade_data.get("signal_executed", ticket != "N/A")
    exec_icon   = "✅ EXECUTED" if str(executed).lower() in ("true", "1", "yes") else "❌ NOT EXECUTED"
    reject_rsn = _first("rejection_reason", "error_message")

    # ── Market regime ───────────────────────────────────────────────────────
    regime     = _first("market_regime", "regime")
    volatility = _f("volatility") or "N/A"
    session    = _f("session") or "N/A"
    killzone   = _f("killzone") or "N/A"

    # ── Risk / money management ──────────────────────────────────────────────
    risk_used  = _first("risk_per_trade", "risk_pct")
    cap_used   = _f("capital_used") or "N/A"
    lots       = _first("lots", "volume")

    # ── Entry method ────────────────────────────────────────────────────────
    entry_type = _f("entry_type") or "N/A"
    sl_type    = _f("sl_type") or "N/A"

    # ── Build checklist ──────────────────────────────────────────────────────
    checklist = config.get("checklist", DEFAULT_STRATEGY_CONFIG["checklist"])
    checklist_lines = NL.join(
        f"  {i+1}. {q}" for i, q in enumerate(checklist)
    )

    # ── Build indicators list ────────────────────────────────────────────────
    indicators = config.get("indicators", [])
    indicators_str = NL.join(f"  • {ind}" for ind in indicators)

    # ── Build key levels ────────────────────────────────────────────────────
    key_levels = config.get("key_levels", [])
    key_levels_str = NL.join(f"  • {kl}" for kl in key_levels)

    # ── Score bars ──────────────────────────────────────────────────────────
    g1_bar = _score_bar(g1, 10)
    g2_bar = _score_bar(g2, 10)
    g3_bar = _score_bar(g3, 10)
    total_bar = _score_bar(total_score, 30)

    # ── Market context block ────────────────────────────────────────────────
    market_lines = [
        f"  Regime       : {regime}",
        f"  Volatility  : {volatility}",
        f"  Session     : {session}",
        f"  Killzone    : {killzone}",
    ]
    market_str = NL.join(market_lines)

    # ── Risk block ─────────────────────────────────────────────────────────
    risk_lines = [
        f"  Risk/Trade  : {risk_used}" if risk_used != "N/A" else None,
        f"  Capital     : {cap_used}",
        f"  Lots        : {lots}",
        f"  Entry Type  : {entry_type}",
        f"  SL Type     : {sl_type}",
    ]
    risk_str = NL.join(filter(None, risk_lines))

    # ── Signal analysis block ───────────────────────────────────────────────
    sig_lines = [
        f"  Signal      : {sig}",
        f"  Status      : {exec_icon}",
        f"  Rejection  : {reject_rsn}" if reject_rsn != "N/A" else None,
    ]
    sig_str = NL.join(filter(None, sig_lines))

    # ── Main prompt ─────────────────────────────────────────────────────────
    prompt = f"""
<environment_details>
Current time: {TS}
</environment_details>

{SEP}
  🤖  {strategy or 'UNKNOWN'} — POST-TRADE ANALYSIS
{SEP}

STRATEGY PIPELINE:
{config.get('description', '')}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  📊  TRADE EXECUTION
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  Symbol     : {symbol}
  Action     : {action}
  Ticket     : #{ticket}
  Entry      : {entry}
  Stop Loss  : {sl}
  Take Profit: {tp}
  Result     : {outcome} ({profit})
  Duration   : {duration}
  R:R        : {rr}
  Status     : {exec_icon}
  Rejection  : {reject_rsn}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🎯  SIGNAL ANALYSIS
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{sig_str}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  📈  MARKET CONTEXT
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  Timeframes  : {timeframes}
  HTF Trend   : {htf_trend}  {_arrow(htf_trend)}
  Zone        : {zone}  {_arrow(zone)}
  Price Pos   : {price_pos}
{market_str}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🔑  KEY LEVELS THE BOT DETECTED
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{key_levels_str}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🚪  GATE SCORES  (pipeline filters)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  Gate 1 — H4 Direction/Zone : {g1_bar}
  Gate 2 — M15 Confluence    : {g2_bar}
  Gate 3 — M5 Confirmation   : {g3_bar}
  TOTAL SCORE                : {total_bar}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🟡  H4 ANALYSIS
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  Direction : {h4_dir}  {_arrow(h4_dir)}
  Zone      : {h4_zone}
  Conf/Opposing: {h4_conf} / {h4_opp}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🔵  M15 ANALYSIS
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  Conf/Opposing: {m15_conf} / {m15_opp}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🟢  M5 ANALYSIS
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  Pattern   : {m5_pat}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  📋  BOT ZONES IDENTIFIED
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  {zones_str}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  💰  RISK MANAGEMENT
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{risk_str}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🤖  BOT DECISION
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  {reason}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  📊  INDICATORS ACTIVE ON THIS CHART
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{indicators_str}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  ❓  GEMINI — YOUR QUESTIONS
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{checklist_lines}

{SEP}
  📋  REQUIRED OUTPUT FORMAT
{SEP}
SCORE: XX/100
VERDICT: GOOD / MEDIOCRE / POOR
MAIN_WEAKNESS: [one sentence]
FILTER_SUGGESTION: [specific filter — be precise]
RECOMMENDATION: [one sentence]
"""

    return prompt.strip()
