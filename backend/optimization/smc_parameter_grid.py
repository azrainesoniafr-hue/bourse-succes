"""
SMC/ICT parameter grid for TRADING_SASHA optimization.
Reduced grid focusing on the most impactful parameters.
"""
from typing import Dict, List


PARAMETER_GRID: Dict[str, List] = {
    "fvg_enabled": [True, False],
    "fvg_min_size_pct": [0.03, 0.05, 0.08],
    "ob_enabled": [True, False],
    "ob_swing_lookback": [3, 5, 7],
    "eqh_eql_enabled": [True, False],
    "sweep_required": [True, False],
    "bos_required": [True, False],
    "choch_required": [True, False],
    "min_confluence_score": [1, 2, 3],
    "premium_discount_enabled": [True, False],
    "premium_discount_lookback": [30, 50],
    "stop_loss_mode": ["atr", "swing"],
    "atr_multiplier": [1.5, 2.0, 2.5],
    "atr_period": [14],
    "risk_reward_ratio": [2.0, 2.5, 3.0, 4.0],
    "trailing_stop_enabled": [True, False],
    "session_filter": ["all", "london_newyork"],
}

SYMBOL_OVERRIDES: Dict[str, Dict] = {
    "XAUUSD": {"atr_multiplier": [2.0, 2.5, 3.0], "risk_reward_ratio": [3.0, 3.5, 4.0]},
    "GBPJPY": {"atr_multiplier": [2.0, 2.5, 3.0], "risk_reward_ratio": [3.0, 3.5, 4.0]},
    "US30.cash": {"session_filter": ["newyork", "london_newyork"]},
    "XAGUSD": {"atr_multiplier": [2.0, 2.5, 3.0]},
}


def get_param_grid(symbol: str) -> Dict[str, List]:
    grid = PARAMETER_GRID.copy()
    if symbol in SYMBOL_OVERRIDES:
        grid.update(SYMBOL_OVERRIDES[symbol])
    return grid


def get_default_params() -> Dict:
    return {
        "fvg_enabled": True, "fvg_min_size_pct": 0.05,
        "ob_enabled": True, "ob_swing_lookback": 5,
        "eqh_eql_enabled": True, "sweep_required": False,
        "bos_required": True, "choch_required": False,
        "min_confluence_score": 2, "premium_discount_enabled": True,
        "premium_discount_lookback": 50, "stop_loss_mode": "atr",
        "atr_multiplier": 2.0, "atr_period": 14,
        "risk_reward_ratio": 2.5, "trailing_stop_enabled": False,
        "session_filter": "london_newyork",
    }
