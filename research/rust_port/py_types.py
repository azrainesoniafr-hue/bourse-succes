"""Which strategies hand the validator numpy numbers as stop and target, for rust/src/sim.rs's P&L rounding.

    python /scratch/py_types.py <out.json> [NAME,NAME..]

The validator rounds a trade's P&L with round(pnl, 4): Python's exact rounding when the exit price is a float,
numpy's (x * 10**4, rint, divided back) when it is a np.float64, which it is when the trade leaves at the
strategy's own stop or target and the strategy gave a np.float64 there. The two differ only on exact ties.
Records, per strategy, the types of every signal's stop_loss and take_profit (at the geometry check every signal
goes through) and of every trade's exit price by exit reason, over the last months before HOLDOUT_START.
Run it in an isolated container (no network, USE_REAL_MT5=false, memory cap), backend mounted read-only.
"""
import collections
import json
import logging
import sys
import time

import pandas as pd

sys.path.insert(0, "/app")
logging.disable(logging.WARNING)

from strategies.base_strategy import BaseStrategy  # noqa: E402
from strategy_lab import param_search  # noqa: E402
from strategy_validation.validator import StrategyValidator  # noqa: E402

NAMES = ["TREND_RSI_PULLBACK", "MOVING_AVERAGE", "RSI_STRATEGY", "EMA_PULLBACK", "VWAP_REVERSAL", "ASIAN_RANGE",
         "MOMENTUM_CROSS_ASSET", "MACRO_NEWS_SNIPER", "VOLUME_PROFILE", "ORB_LONDON_OPEN", "SILVER_BULLET",
         "TJR_STRATEGY", "LIQUIDITY_SWEEP", "KILLZONE_OB", "ICT_KILLZONE_JUDAS", "SMC_ICT_LIQUIDITY", "SMC_ICT_BEST",
         "SMC_ICT_BOOST", "QNN_REGIME", "TRADING_SASHA", "TREND_BREAKOUT_D1", "BB_SQUEEZE_SCALPING", "CHOON_SCALP",
         "JUAN_SWING_FIB", "PAUL_COT_FUNDAMENTAL", "PEPIJN_PYRAMID", "STATISTICAL_ARBITRAGE",
         "TRIPLE_RSI_MEAN_REVERSION", "ICHIMOKU_XAU_H1", "LONDON_BREAKOUT_XAU",
         "PROP_SILVER_BULLET", "PROP_TURTLE_SOUP", "PROP_ASIAN_BREAKOUT", "PROP_NY_ORB", "PROP_NR7",
         "PROP_WILLIAMS_VB", "PROP_EMA_CROSS_ADX", "PROP_HOLY_GRAIL", "PROP_DONCHIAN", "PROP_SUPERTREND", "PROP_RSI2",
         "PROP_BOLLINGER_MR", "PROP_IBS", "PROP_NIGHT_MR", "PROP_TTM_SQUEEZE", "LEAD_OVERNIGHT_US100",
         "LEAD_NOISE_AREA_US100", "LEAD_FORMED_ORB_US100", "SCALP_VWAP_TREND_US100", "SCALP_ORB5_US100",
         "SCALP_EMA_STOCH", "SCALP_EMA_RSI"]
SYMBOLS = ["XAUUSD", "EURUSD", "US100.cash"]
START = param_search.HOLDOUT_START - pd.DateOffset(months=8)

out_path = sys.argv[1]
names = sys.argv[2].split(",") if len(sys.argv) > 2 else NAMES
signals = collections.Counter()
original = BaseStrategy.is_geometry_valid


def recording(direction, entry, sl, tp):
    signals[(type(sl).__name__, type(tp).__name__)] += 1
    return original(direction, entry, sl, tp)


BaseStrategy.is_geometry_valid = staticmethod(recording)
validator = StrategyValidator(param_search.CutLoader(param_search.HOLDOUT_START))
result, t0 = {}, time.time()
for name in names:
    signals.clear()
    exits = collections.Counter()
    for symbol in SYMBOLS:
        for t in param_search._trades(validator, name, symbol, start=START):
            exits[f"{t['exit_reason']}:{type(t['exit_price']).__name__}"] += 1
    result[name] = {"signals": {f"{a}/{b}": n for (a, b), n in signals.items()}, "exits": dict(exits)}
    print(f"{time.time() - t0:6.0f}s {name} {result[name]}", flush=True)
    with open(out_path, "w") as f:
        json.dump(result, f, indent=1)
print("done", flush=True)
