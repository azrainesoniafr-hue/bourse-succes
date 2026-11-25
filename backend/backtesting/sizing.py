"""Lot of a simulated trade, the one trading/risk_manager.py gives live and paper_monitor gives paper.

Until 2026-11-25 the backtests divided the risk by the trade's own stop: 44 % of JUAN's stops are tighter than
the floor live sizes on, so its results were in another unit than live's.
"""
import math


def live_lots(symbol: str, entry: float, stop: float, risk_usd: float, usd_per_price: float, df_h4=None) -> float:
    """Lots that lose risk_usd at the stop, commission included. 0.0: live refuses, the minimum lot loses more.

    usd_per_price: dollars one lot makes when the price moves by 1.0."""
    from backtesting.engine import commission_per_lot  # engine imports this module
    from strategies.implementations.volatility_regime_filter import get_regime_multiplier
    from trading.risk_manager import RiskManager

    floor = RiskManager._get_min_sl_pips(symbol) * RiskManager._get_fallback_specs(symbol)[2]
    per_lot = max(abs(entry - stop), floor) * usd_per_price + commission_per_lot(symbol, entry)
    lots = risk_usd / per_lot
    if df_h4 is not None:  # the filter reads the last 114 bars at most; growing slices would cost O(n) a signal
        lots *= min(get_regime_multiplier(df_h4.iloc[-150:]), 1.0)
    lots = max(0.01, math.floor(round(lots * 100, 8)) / 100)
    return lots if lots * per_lot <= risk_usd * (1 + 1e-6) else 0.0
