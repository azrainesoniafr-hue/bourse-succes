"""
Premium / Discount Zone calculator (Fibonacci-based).
Identifies where current price sits relative to the recent swing range.
"""
from typing import List, Dict, Optional
import logging

logger = logging.getLogger(__name__)


def calculate_premium_discount(
    candles: List[Dict],
    lookback: int = 50,
) -> Optional[Dict]:
    """
    Calculate Premium/Discount zones based on Fibonacci retracement
    of the recent swing range.

    Args:
        candles: List of {time, open, high, low, close}
        lookback: Number of candles to look back for swing range (default 50)

    Returns:
        Dictionary with:
            swing_high, swing_low, equilibrium, current_price,
            fib_level (0-1), zone (str), levels (dict of fib levels)
        or None if insufficient data.
    """
    if not candles or len(candles) < max(10, lookback // 2):
        return None

    # Use the last `lookback` candles for swing range
    window = candles[-lookback:]

    swing_high = max(float(c["high"]) for c in window)
    swing_low = min(float(c["low"]) for c in window)
    current_price = float(candles[-1]["close"])

    rng = swing_high - swing_low
    if rng <= 0:
        return None

    equilibrium = swing_low + rng * 0.5
    fib_level = (current_price - swing_low) / rng  # 0 = at low, 1 = at high

    # Clamp for display (price can be slightly outside range)
    fib_level_clamped = max(0.0, min(1.0, fib_level))

    # Determine zone
    if fib_level < 0.382:
        zone = "DEEP_DISCOUNT"
    elif fib_level < 0.5:
        zone = "DISCOUNT"
    elif abs(fib_level - 0.5) < 0.02:
        zone = "EQUILIBRIUM"
    elif fib_level <= 0.618:
        zone = "PREMIUM"
    else:
        zone = "DEEP_PREMIUM"

    # Standard Fibonacci levels
    fib_keys = [0.0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0]
    levels = {}
    for fk in fib_keys:
        levels[str(fk)] = round(swing_low + rng * fk, 6)

    return {
        "swing_high": round(swing_high, 6),
        "swing_low": round(swing_low, 6),
        "equilibrium": round(equilibrium, 6),
        "current_price": round(current_price, 6),
        "fib_level": round(fib_level_clamped, 4),
        "zone": zone,
        "levels": levels,
    }
