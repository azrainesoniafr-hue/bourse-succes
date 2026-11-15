"""
Strategy listing routes.
"""
from fastapi import APIRouter
from typing import List, Dict, Any

from config.logging_config import get_logger
from config.research_rules import route_details
from strategies.strategy_factory import StrategyFactory

logger = get_logger("strategy_routes")
router = APIRouter(tags=["Strategies"])


# Strategy metadata (descriptions, default timeframes, etc.)
STRATEGY_DETAILS = {
    "TREND_RSI_PULLBACK": {
        "description": "Trend RSI Pullback — M15 breakout/pullback entries in H4 trend direction. Uses H4 bias filter with ATR-based risk targets and daily trade caps.",
        "fixed_timeframe": "M15",
        "default_timeframe": "M15",
        "allowed_timeframes": ["M15"],
        "supported_symbols": ["EURUSD", "GBPUSD", "USDJPY", "EURJPY", "GBPJPY", "XAUUSD", "XAGUSD", "US30.cash", "US100.cash", "AUDUSD"],
        "mtf_info": {
            "main_tf": "M15",
            "mtf_used": ["H4", "M15"],
            "description": "H4 trend bias → M15 breakout/pullback trigger with ATR-based SL/TP"
        },
        "category": "Trend Following"
    },
    "MovingAverage": {
        "description": "Classic dual moving average crossover strategy with trend confirmation",
        "fixed_timeframe": None,
        "default_timeframe": "M15",
        "category": "Trend Following"
    },
    "RSI": {
        "description": "RSI overbought/oversold strategy with divergence detection",
        "fixed_timeframe": None,
        "default_timeframe": "M15",
        "category": "Mean Reversion"
    },
    "SMC_ICT_BEST": {
        "description": "Smart Money Concepts / ICT strategy with order blocks, FVG, BOS/CHoCH",
        "fixed_timeframe": "M15",
        "default_timeframe": "M15",
        "category": "Smart Money"
    },
    "SMC_ICT_LIQUIDITY": {
        "description": "SMC/ICT Liquidity Hunt — targets liquidity pools, stop hunts and order blocks. H4+M15+M5 multi-TF.",
        "fixed_timeframe": "M15",
        "default_timeframe": "M15",
        "allowed_timeframes": ["M15"],
        "supported_symbols": ["EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "XAUUSD", "XAGUSD", "US30.cash", "US100.cash", "EURJPY", "AUDUSD", "NZDUSD"],
        "mtf_info": {
            "main_tf": "M15",
            "mtf_used": ["H4", "M15", "M5"],
            "description": "H4 bias + M15 structure → M5 entry confirmation"
        },
        "category": "Smart Money"
    },
    "SMC_ICT": {
        "description": "Smart Money Concepts / ICT standard — order blocks, FVG, BOS/CHoCH. H4+M15+M5.",
        "fixed_timeframe": "M15",
        "default_timeframe": "M15",
        "allowed_timeframes": ["M15"],
        "supported_symbols": ["EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "XAUUSD", "XAGUSD", "US30.cash", "US100.cash", "EURJPY", "AUDUSD", "NZDUSD"],
        "mtf_info": {
            "main_tf": "M15",
            "mtf_used": ["H4", "M15", "M5"],
            "description": "H4 bias + M15 structure → M5 entry confirmation"
        },
        "category": "Smart Money"
    },
    "SMC_ICT_BOOST": {
        "description": "SMC/ICT Boost — lower confidence threshold (35%) for higher signal frequency.",
        "fixed_timeframe": "M15",
        "default_timeframe": "M15",
        "allowed_timeframes": ["M15"],
        "supported_symbols": ["EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "XAUUSD", "XAGUSD", "US30.cash", "US100.cash", "EURJPY", "AUDUSD", "NZDUSD"],
        "mtf_info": {
            "main_tf": "M15",
            "mtf_used": ["H4", "M15", "M5"],
            "description": "H4 bias + M15 structure → M5 entry confirmation (boosted sensitivity)"
        },
        "category": "Smart Money"
    },
    "VolumeProfile_FTMO": {
        "description": "Volume Profile strategy optimized for FTMO challenge with POC, VAH, VAL levels",
        "fixed_timeframe": "M15",
        "default_timeframe": "M15",
        "category": "Volume Analysis"
    },
    "TRADING_SASHA": {
        "description": "SMC/ICT strategy with symbol-specific parameters. H4 bias, M15 structure, M5 confirmation.",
        "fixed_timeframe": "M15",
        "default_timeframe": "M15",
        "allowed_timeframes": ["M15"],
        "supported_symbols": ["EURUSD", "USDJPY", "GBPJPY", "XAUUSD", "GBPUSD", "XAGUSD", "US30.cash", "EURJPY", "AUDUSD", "NZDUSD", "US100.cash", "BTCUSD"],
        "mtf_info": {
            "main_tf": "M15",
            "mtf_used": ["H4", "M15", "M5"],
            "description": "H4 (biais directionnel) → M15 (structure + confluence) → M5 (confirmation entrée)"
        },
        "category": "Smart Money (Optimized)"
    },
    "TJR": {
        "description": "TJR Strategy — 6-step institutional daytrading. "
                       "Liquidity sweeps (H4) + BOS/CHoCH/FVG confirmations (M15) + "
                       "OB/FVG/EQ entry zones + M5 micro-trigger. RR >= 2.0.",
        "fixed_timeframe": "M15",
        "default_timeframe": "M15",
        "allowed_timeframes": ["M15"],
        "supported_symbols": ["EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "XAUUSD", "XAGUSD", "US30.cash", "EURJPY", "AUDUSD", "NZDUSD", "US100.cash"],
        "mtf_info": {
            "main_tf": "M15",
            "mtf_used": ["H4", "M15", "M5"],
            "description": "H4 (liquidity sweep) → M15 (BOS/CHoCH/FVG confirmation + entry zone) → M5 (micro trigger)"
        },
        "category": "Smart Money (ICT/TJR)"
    },
    "TREND_BREAKOUT_D1": {
        "description": "Trend Breakout D1 — first close beyond the 20-day channel, with the 200-day trend. "
                       "SL 2 x ATR(20) daily, TP 3R, entry at 10:00 server time. Off in live by default.",
        "fixed_timeframe": "M15",
        "default_timeframe": "M15",
        "allowed_timeframes": ["M15"],
        "supported_symbols": ["EURUSD", "GBPUSD", "USDJPY", "EURJPY", "GBPJPY", "XAUUSD", "XAGUSD",
                              "US100.cash", "US500.cash"],
        "mtf_info": {
            "main_tf": "M15",
            "mtf_used": ["D1"],
            "description": "D1 closed bars for the setup, the 10:00 server M15 bar for the entry"
        },
        "category": "Trend Following"
    },
    "LONDON_BREAKOUT_XAU": {
        "description": "London Breakout Gold — first M15 close beyond the 03:00-08:00 range. SL other side, 0.6 % at most, "
                       "TP 2.5R, stop to entry at +1.5R, out at 21:15 server. Not validated. Paper only: the "
                       "Backtesting page and the live engines do not apply its exits.",
        "fixed_timeframe": "M15",
        "default_timeframe": "M15",
        "allowed_timeframes": ["M15"],
        "supported_symbols": ["XAUUSD"],
        "mtf_info": {
            "main_tf": "M15",
            "mtf_used": [],
            "description": "M15 only: range from 03:00 to 08:00 server, entry until 21:00"
        },
        "category": "Breakout"
    },
    "ICHIMOKU_XAU_H1": {
        "description": "Ichimoku Gold H1 — Tenkan/Kijun cross on the right side of the cloud (9, 26, 52). SL at the "
                       "26-bar extreme, out when Tenkan crosses back. Not validated. Paper only: the Backtesting "
                       "page, the validation and the live engines do not apply its exit.",
        "fixed_timeframe": "M15",
        "default_timeframe": "M15",
        "allowed_timeframes": ["M15"],
        "supported_symbols": ["XAUUSD"],
        "mtf_info": {
            "main_tf": "H1",
            "mtf_used": ["H1"],
            "description": "Signals on closed H1 bars, entry on the M15 bar that closes with them"
        },
        "category": "Trend Following"
    },
    "TRIPLE_RSI_MEAN_REVERSION": {
        "description": "Triple RSI Mean Reversion — Quantitative long-only strategy. "
                       "RSI(2)<10 + RSI(4)<30 + RSI(14)<45 + Price>SMA(200).",
        "fixed_timeframe": "H4",
        "default_timeframe": "H4",
        "allowed_timeframes": ["H4"],
        "supported_symbols": ["US30.cash", "US100.cash", "EURUSD", "XAUUSD", "GBPUSD", "USDJPY", "GBPJPY", "EURJPY", "AUDUSD", "NZDUSD", "XAGUSD"],
        "mtf_info": {
            "main_tf": "H4",
            "mtf_used": ["H4", "D1"],
            "description": "H4/D1 → RSI(2), RSI(4), RSI(14), SMA(200) — all 4 conditions required"
        },
        "category": "Quantitative (Mean Reversion)"
    },
    "JUAN_SWING_FIB": {
        "description": "Juan Swing Fib — SMA200 Daily bias + Fibonacci 61.8% entries. "
                       "Inspired by Juan (15× FTMO payout). GBPJPY + XAUUSD primary.",
        "fixed_timeframe": "M15",
        "default_timeframe": "M15",
        "allowed_timeframes": ["M15"],
        "supported_symbols": ["GBPJPY", "XAUUSD", "EURUSD", "GBPUSD", "USDJPY", "EURJPY", "AUDUSD", "NZDUSD", "XAGUSD", "US30.cash", "US100.cash"],
        "mtf_info": {
            "main_tf": "M15",
            "mtf_used": ["D1", "H4", "H1", "M15"],
            "description": "D1 SMA200 bias → H4 swing Fib levels → H1 equal H/L sweep → M15 BOS entry"
        },
        "category": "Swing Trading (Fibonacci)"
    },
    "PEPIJN_PYRAMID": {
        "description": "Pepijn Pyramid — Momentum swing + pyramiding add-ons. "
                       "Inspired by Pepijn (19y/o, $76k/month). H4 BOS → H1 FVG/OB → M5 CHoCH.",
        "fixed_timeframe": "M15",
        "default_timeframe": "M15",
        "allowed_timeframes": ["M15"],
        "supported_symbols": ["XAUUSD", "EURUSD", "GBPUSD", "GBPJPY", "USDJPY", "EURJPY", "AUDUSD", "NZDUSD", "XAGUSD", "US30.cash", "US100.cash"],
        "mtf_info": {
            "main_tf": "M15",
            "mtf_used": ["H4", "H1", "M5"],
            "description": "H4 BOS → H1 FVG/OB entry zone → M5 CHoCH trigger + pyramid levels"
        },
        "category": "Momentum (Pyramid)"
    },
    "PAUL_COT_FUNDAMENTAL": {
        "description": "Paul COT Fundamental — Macro + technical multi-TF strategy. "
                       "Inspired by Paul ($500k+ payout). Weekly RSI/MACD bias + H4 RSI divergence.",
        "fixed_timeframe": "M15",
        "default_timeframe": "M15",
        "allowed_timeframes": ["M15"],
        "supported_symbols": ["EURUSD", "GBPUSD", "USDJPY", "XAUUSD", "GBPJPY", "EURJPY", "AUDUSD", "NZDUSD", "XAGUSD"],
        "mtf_info": {
            "main_tf": "M15",
            "mtf_used": ["H4", "H1"],
            "description": "Weekly proxy RSI+MACD bias → H4 RSI divergence → H1 MACD cross entry"
        },
        "category": "Macro Fundamental"
    },
    "CHOON_SCALP": {
        "description": "Choon Scalp — High-frequency scalping at S/R with BB+RSI divergence. "
                       "Max 3 trades/day, +200/-100 pip daily limits. London/NY open only.",
        "fixed_timeframe": "M15",
        "default_timeframe": "M15",
        "allowed_timeframes": ["M15"],
        "supported_symbols": ["XAUUSD", "EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "EURJPY", "AUDUSD", "NZDUSD", "XAGUSD", "US30.cash", "US100.cash"],
        "mtf_info": {
            "main_tf": "M5",
            "mtf_used": ["H1", "M5"],
            "description": "H1 EMA20 bias + S/R detection → M5 Bollinger Bands + RSI divergence"
        },
        "category": "Scalping"
    },
    "MACRO_NEWS_SNIPER": {
        "description": "Macro News Sniper — High-RRR news trading (1:10 to 1:20 RRR). "
                       "NFP, CPI, FOMC only. 2-5 trades/month. M5 FVG after spike.",
        "fixed_timeframe": "M15",
        "default_timeframe": "M15",
        "allowed_timeframes": ["M15"],
        "supported_symbols": ["XAUUSD", "EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "EURJPY", "AUDUSD", "NZDUSD", "XAGUSD", "US30.cash", "US100.cash"],
        "mtf_info": {
            "main_tf": "M15",
            "mtf_used": ["H1", "M5"],
            "description": "H1 EMA200+VWAP pre-news bias → M5 spike detection → M5 FVG retracement entry"
        },
        "category": "News Trading"
    },
    "STATISTICAL_ARBITRAGE": {
        "description": "Statistical Arbitrage — Basket mean-reversion, one leg only (no hedge). "
                       "Rolling z-score across correlated baskets (Forex majors, Metals, Indices). "
                       "Signal when z > 2.0 → trade reversion. RR 1:2.",
        "fixed_timeframe": "H1",
        "default_timeframe": "H1",
        "allowed_timeframes": ["H1"],
        "supported_symbols": ["EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "USDJPY", "GBPJPY", "EURJPY", "XAUUSD", "XAGUSD", "US100.cash", "US30.cash"],
        "mtf_info": {
            "main_tf": "H1",
            "mtf_used": ["H1"],
            "description": "H1 pct_change → 20-period rolling z-score vs basket mean → mean-revert at z>2.0"
        },
        "category": "Statistical (Market Neutral)"
    },
    "MOMENTUM_CROSS_ASSET": {
        "description": "Momentum Cross-Asset — Monthly 12-1 month momentum portfolio. "
                       "Ranks EURUSD/GBPUSD/USDJPY/XAUUSD/US100.cash/US30.cash. "
                       "Long top-2, Short bottom-2. Rebalances on the first weekday of the month at 01:00 server time. RR 3:1.",
        "fixed_timeframe": "D1",
        "default_timeframe": "D1",
        "allowed_timeframes": ["D1"],
        "supported_symbols": ["EURUSD", "GBPUSD", "USDJPY", "XAUUSD", "US100.cash", "US30.cash", "GBPJPY", "EURJPY", "AUDUSD", "NZDUSD", "XAGUSD"],
        "mtf_info": {
            "main_tf": "D1",
            "mtf_used": ["D1"],
            "description": "D1 → 12-1 month momentum score → rank all 6 symbols → long top-2, short bottom-2"
        },
        "category": "Quantitative (Momentum)"
    },
    "BB_SQUEEZE_SCALPING": {
        "description": "BB Squeeze Scalping — Volatility squeeze → expansion breakout scalp. "
                       "BB(20,2) squeeze detection + ATR regime filter. "
                       "Tight SL (ATR×0.5), TP (ATR×1.5), RR 3:1.",
        "fixed_timeframe": "M5",
        "default_timeframe": "M5",
        "allowed_timeframes": ["M5", "M15"],
        "supported_symbols": ["XAUUSD", "EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "EURJPY", "AUDUSD", "NZDUSD", "XAGUSD", "US30.cash", "US100.cash"],
        "mtf_info": {
            "main_tf": "M5",
            "mtf_used": ["H4", "M5"],
            "description": "H4 vol regime filter → M5 BB squeeze → M5 expansion breakout → direction via RSI"
        },
        "category": "Volatility Scalping"
    },
    "ASIAN_RANGE_BREAKOUT": {
        "description": "Asian Range Breakout — London Open edition. "
                       "Asian session (01:00-09:00 server time) builds a consolidation range. "
                       "London breaks one side to hunt stops. Enter on confirmed breakout + H4 trend alignment. "
                       " Max 4 signals/day. RR 2.5+.",
        "fixed_timeframe": "M15",
        "default_timeframe": "M15",
        "allowed_timeframes": ["M15"],
        "supported_symbols": ["EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "EURJPY", "XAUUSD", "AUDUSD"],
        "mtf_info": {
            "main_tf": "M15",
            "mtf_used": ["H4", "M15"],
            "description": "M15 Asian range build → M15 London breakout → H4 EMA20 trend alignment → SL at opposite range side"
        },
        "category": "Session Breakout"
    },
    "EMA_PULLBACK_TREND": {
        "description": "EMA Pullback Trend — enters retracements to EMA20/EMA50 band during confirmed H4 trending. "
                       "Requires EMA20 > EMA50 > EMA200 stack + ADX > 22. "
                       "M5 reversal candle confirms entry. RR >= 2.5. Max 3 signals/day per symbol.",
        "fixed_timeframe": "M15",
        "default_timeframe": "M15",
        "allowed_timeframes": ["M15"],
        "supported_symbols": ["EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "EURJPY", "XAUUSD", "XAGUSD", "US30.cash", "AUDUSD"],
        "mtf_info": {
            "main_tf": "M15",
            "mtf_used": ["H4", "M15", "M5"],
            "description": "H4 EMA stack + ADX > 22 → M15 in pullback zone → M5 reversal candle → SL below H4 EMA50"
        },
        "category": "Trend Following"
    },
    "KILLZONE_ORDER_BLOCK": {
        "description": "ICT Killzone + Order Block — fires only during London (09-11 server time) or NY (14-16 server time) killzones "
                       "when price retests a valid M15 Order Block aligned with H4 EMA200. "
                       "M5 displacement candle confirms institutional participation. RR 2.5+. Max 2/day/symbol.",
        "fixed_timeframe": "M15",
        "default_timeframe": "M15",
        "allowed_timeframes": ["M15"],
        "supported_symbols": ["EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "EURJPY", "XAUUSD", "XAGUSD", "AUDUSD"],
        "mtf_info": {
            "main_tf": "M15",
            "mtf_used": ["H4", "M15", "M5"],
            "description": "Killzone check → H4 EMA200 bias → M15 OB retest → M5 displacement candle → SL beyond OB"
        },
        "category": "Smart Money"
    },
    "ICT_SILVER_BULLET": {
        "description": "ICT Silver Bullet — 3 precision 1-hour windows/day (London 10-11, NY AM 15-16, NY PM 19-20 UTC). "
                       "Liquidity sweep → M5 MSS → FVG retest entry. "
                       "RR 2.5:1. Max 4 signals/day.",
        "fixed_timeframe": "M5",
        "default_timeframe": "M5",
        "allowed_timeframes": ["M5"],
        "supported_symbols": ["EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "EURJPY", "XAUUSD", "XAGUSD", "US100.cash", "AUDUSD", "NZDUSD"],
        "mtf_info": {
            "main_tf": "M5",
            "mtf_used": ["H4", "M5"],
            "description": "H4 EMA200 bias → Silver Bullet window check → M5 liquidity sweep → MSS → FVG retest → SL beyond sweep extreme"
        },
        "category": "Smart Money (ICT)"
    },
    "ICT_KILLZONE_JUDAS": {
        "description": "ICT Kill Zone + Judas Swing — HTF bias (H4/Daily proxy) + liquidity sweep trap + MSS + displacement + FVG/OTE entry. "
                       "Restricted to ICT kill zones and specific symbols only. RR >= 2.5.",
        "fixed_timeframe": "M15",
        "default_timeframe": "M15",
        "allowed_timeframes": ["M15"],
        "supported_symbols": ["EURUSD", "USDJPY", "XAUUSD", "XAGUSD", "GBPUSD", "GBPJPY", "US30.cash", "EURJPY"],
        "mtf_info": {
            "main_tf": "M15",
            "mtf_used": ["H4", "M15", "M5"],
            "description": "H4 bias + NY killzone timing + M5 Judas sweep/MSS/displacement + FVG/OTE confluence"
        },
        "category": "Smart Money (ICT/Judas)"
    },
    "QNN_REGIME": {
        "description": "QNN Regime — H4 regime detection plus M15 quantum-wave confirmation with M5 displacement entry. Uses RF-style regime scoring, EMA pullback filtering, and ATR-based risk logic.",
        "fixed_timeframe": "M15",
        "default_timeframe": "M15",
        "allowed_timeframes": ["M15"],
        "supported_symbols": ["EURUSD", "GBPUSD", "USDJPY", "EURJPY", "GBPJPY", "XAUUSD", "XAGUSD", "US30.cash", "US100.cash", "AUDUSD"],
        "mtf_info": {
            "main_tf": "M15",
            "mtf_used": ["H4", "M15", "M5"],
            "description": "H4 regime filter → M15 QWI pullback setup → M5 displacement confirmation"
        },
        "category": "Quantitative (Regime)"
    },
    "ORB_LONDON_OPEN": {
        "description": "London Opening Range Breakout — builds the 07:00-07:15 UTC range on M5, "
                       "enters on first M5 close outside. "
                       "1 trade per day per symbol. TP = 150% of range. H4 EMA50 alignment filter.",
        "fixed_timeframe": "M5",
        "default_timeframe": "M5",
        "allowed_timeframes": ["M5"],
        "supported_symbols": ["EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "EURJPY", "XAUUSD", "XAGUSD", "AUDUSD", "NZDUSD"],
        "mtf_info": {
            "main_tf": "M5",
            "mtf_used": ["H4", "M5"],
            "description": "M5 07:00-07:15 range build → first close outside → H4 EMA50 trend check → SL opposite range side"
        },
        "category": "Session Breakout"
    },
    "LIQUIDITY_SWEEP_REVERSAL": {
        "description": "Liquidity Sweep Reversal — enters after institutional stop hunts at PDH/PDL, PWH/PWL, Equal H/L. "
                       "Wick ≥40% of candle range + close back inside level. "
                       "M5 FVG trigger, SL beyond sweep extreme. RR 3.0-4:1. Max 4/day.",
        "fixed_timeframe": "M15",
        "default_timeframe": "M15",
        "allowed_timeframes": ["M15"],
        "supported_symbols": ["EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "EURJPY", "XAUUSD", "XAGUSD", "AUDUSD", "NZDUSD"],
        "mtf_info": {
            "main_tf": "M15",
            "mtf_used": ["H4", "M15", "M5"],
            "description": "Key level mapping (PDH/PDL/EQH/EQL) → M15 sweep wick ≥40% → M5 FVG → SL beyond extreme → TP opposite DoL"
        },
        "category": "Smart Money (Liquidity)"
    },
    "VWAP_INSTITUTIONAL_REVERSAL": {
        "description": "VWAP Institutional Reversal — price at ±2σ of daily VWAP triggers mean reversion. "
                       "VWAP is the execution benchmark for institutions; ±2σ = institutional reaction zone. "
                       "M5 rejection candle + H4 bias. TP = VWAP or ±1σ. RR 2.0-3:1. Max 3/day.",
        "fixed_timeframe": "M5",
        "default_timeframe": "M5",
        "allowed_timeframes": ["M5", "M15"],
        "supported_symbols": ["EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "XAUUSD", "XAGUSD", "US30.cash", "US100.cash", "AUDUSD"],
        "mtf_info": {
            "main_tf": "M5",
            "mtf_used": ["H4", "M5"],
            "description": "Daily VWAP ±2σ touch → H4 EMA50 bias → M5 rejection candle → SL beyond ±2.5σ → TP VWAP/±1σ"
        },
        "category": "Quantitative (VWAP)"
    },
}
STRATEGY_DETAILS.update(route_details())   # the 22 research rules in paper


@router.get("/strategies")
async def list_strategies():
    """
    List all available trading strategies with metadata.
    Used by Backtesting.jsx and Strategies.jsx.
    """
    # Get registered strategies from factory
    registered = StrategyFactory.list_strategies()

    strategies = []
    # Include both registered and known strategies
    all_names = set(registered) | set(STRATEGY_DETAILS.keys())

    for name in sorted(all_names):
        details = STRATEGY_DETAILS.get(name, {})
        factory_info = StrategyFactory.get_strategy_info(name)

        strategies.append({
            "name": name,
            "description": details.get("description", factory_info.get("description", "Trading strategy") if factory_info else "Trading strategy"),
            "fixed_timeframe": details.get("fixed_timeframe"),
            "default_timeframe": details.get("default_timeframe", "H1"),
            "allowed_timeframes": details.get("allowed_timeframes"),
            "supported_symbols": details.get("supported_symbols"),
            "mtf_info": details.get("mtf_info"),
            "category": details.get("category", "General"),
            "registered": name in registered
        })

    return strategies
