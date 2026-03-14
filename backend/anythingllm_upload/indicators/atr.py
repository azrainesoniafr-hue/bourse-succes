"""
Average True Range (ATR) indicator.
Measures market volatility using the range of price movement.
"""
from typing import List, Dict, Optional
import logging

logger = logging.getLogger(__name__)


def calculate_atr(candles: List[Dict], period: int = 14) -> List[Optional[float]]:
    """
    Calculate ATR (Average True Range) for a list of candles.

    Formula:
        TR = max(high - low, |high - prev_close|, |low - prev_close|)
        ATR = SMA(TR, period) for first value, then EMA-like smoothing.

    Args:
        candles: List of {time, open, high, low, close, ...}
        period: ATR period (default 14)

    Returns:
        List of ATR values (same length as candles). First `period` values
        will be None until enough data is available.
    """
    if not candles or len(candles) < 2:
        return [None] * len(candles) if candles else []

    n = len(candles)
    tr_values: List[float] = []
    atr_values: List[Optional[float]] = []

    for i in range(n):
        h = float(candles[i]["high"])
        lo = float(candles[i]["low"])
        c = float(candles[i]["close"])

        if i == 0:
            # First candle: no previous close → TR = high - low
            tr = h - lo
        else:
            prev_c = float(candles[i - 1]["close"])
            tr = max(h - lo, abs(h - prev_c), abs(lo - prev_c))

        tr_values.append(tr)

        if i < period - 1:
            # Not enough data yet
            atr_values.append(None)
        elif i == period - 1:
            # First ATR = simple average of first `period` TR values
            atr = sum(tr_values[:period]) / period
            atr_values.append(round(atr, 6))
        else:
            # Wilder's smoothing: ATR = (prev_ATR * (period-1) + TR) / period
            prev_atr = atr_values[-1]
            if prev_atr is not None:
                atr = (prev_atr * (period - 1) + tr) / period
                atr_values.append(round(atr, 6))
            else:
                atr_values.append(None)

    return atr_values
