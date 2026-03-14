#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
TRADING_SASHA v2 — Optimisation exhaustive + Monte Carlo.

Ce script:
  1. Teste un grand nombre de combinaisons de paramètres pour chaque symbole
  2. Backtest avec simulation réaliste (spread, slippage, MTF H4+M15+M5)
  3. Walk-Forward validation
  4. Monte Carlo robustness test (shuffle, bootstrap, slippage)
  5. Génère un rapport complet avec les meilleures configs par symbole

Usage:
  cd backend
  python optimize_trading_sasha.py

Requirements: pandas, numpy (already installed)
"""

import sys
import os
import asyncio
import json
import itertools
import random
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, Any, List, Tuple, Optional
from dataclasses import dataclass, asdict
from copy import deepcopy

import numpy as np
import pandas as pd

# ── Add backend to path ──
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# ══════════════════════════════════════════════════════════════════════════
# CONFIGURATION
# ══════════════════════════════════════════════════════════════════════════

SYMBOLS = [
    "EURUSD", "USDJPY", "GBPJPY", "XAUUSD",
    "GBPUSD", "XAGUSD", "US30.cash", "EURJPY",
]

# Backtest period
BACKTEST_START = "2025-07-01"
BACKTEST_END = "2025-12-31"

# Walk-forward: in-sample / out-of-sample split
WF_IN_SAMPLE_PCT = 0.70   # 70% for optimization
WF_OUT_SAMPLE_PCT = 0.30  # 30% for validation

# Monte Carlo
MC_SIMULATIONS = 5000
MC_METHODS = ["shuffle", "bootstrap", "slippage"]

# Initial capital
INITIAL_CAPITAL = 10000.0
RISK_PER_TRADE = 0.5  # %

# ══════════════════════════════════════════════════════════════════════════
# PARAMETER GRID — Every combination is tested
# ══════════════════════════════════════════════════════════════════════════

PARAM_GRID = {
    # SMC features toggles
    "fvg_enabled":               [True, False],
    "ob_enabled":                [True, False],
    "eqh_eql_enabled":           [True, False],
    "sweep_enabled":             [True, False],
    "bos_required":              [True, False],
    "choch_enabled":             [True, False],
    "premium_discount_enabled":  [True, False],

    # Confluence threshold
    "min_confluence":            [2, 3, 4, 5],

    # Zone SL/TP parameters
    "min_rr":                    [1.2, 1.5, 2.0, 2.5],
    "max_rr":                    [4.0, 5.0, 6.0, 8.0],
    "sl_buffer_atr_pct":         [0.10, 0.15, 0.20, 0.30],

    # Structure lookbacks
    "swing_lookback":            [3, 5, 7],
    "ob_lookback":               [20, 30, 40],

    # Session filter
    "session_filter":            ["london_newyork", "all", "london", "newyork"],
}

# For full exhaustive: too many combos.  We use random sampling.
MAX_COMBOS_PER_SYMBOL = 500  # Sample this many random combinations


# ══════════════════════════════════════════════════════════════════════════
# LIGHTWEIGHT BACKTESTER (no MT5 needed — uses pandas DataFrames)
# ══════════════════════════════════════════════════════════════════════════

# Symbol pip configs
SYMBOL_PIPS = {
    "EURUSD":    {"pip_size": 0.0001, "pip_val": 10.0, "spread": 1.0, "slip": 0.3},
    "USDJPY":    {"pip_size": 0.01,   "pip_val": 6.7,  "spread": 1.0, "slip": 0.3},
    "GBPJPY":    {"pip_size": 0.01,   "pip_val": 6.7,  "spread": 2.0, "slip": 0.5},
    "XAUUSD":    {"pip_size": 0.1,    "pip_val": 10.0, "spread": 3.0, "slip": 1.0},
    "GBPUSD":    {"pip_size": 0.0001, "pip_val": 10.0, "spread": 1.2, "slip": 0.3},
    "XAGUSD":    {"pip_size": 0.01,   "pip_val": 50.0, "spread": 3.0, "slip": 1.0},
    "US30.cash": {"pip_size": 1.0,    "pip_val": 1.0,  "spread": 2.0, "slip": 1.0},
    "EURJPY":    {"pip_size": 0.01,   "pip_val": 6.7,  "spread": 1.5, "slip": 0.4},
}


def load_csv_data(symbol: str, timeframe: str) -> Optional[pd.DataFrame]:
    """Try to load data from various sources."""
    # Try backtest data folder
    paths_to_try = [
        f"../backtest data/{symbol}_{timeframe}.csv",
        f"../backtest data/{symbol.replace('.', '_')}_{timeframe}.csv",
        f"data/{symbol}_{timeframe}.csv",
        f"../data/{symbol}_{timeframe}.csv",
    ]
    for path in paths_to_try:
        if os.path.exists(path):
            df = pd.read_csv(path)
            # Normalize column names
            col_map = {}
            for c in df.columns:
                cl = c.lower().strip()
                if cl in ("time", "date", "datetime", "timestamp"):
                    col_map[c] = "time"
                elif cl in ("open",):
                    col_map[c] = "open"
                elif cl in ("high",):
                    col_map[c] = "high"
                elif cl in ("low",):
                    col_map[c] = "low"
                elif cl in ("close",):
                    col_map[c] = "close"
                elif cl in ("volume", "tick_volume"):
                    col_map[c] = "volume"
            df = df.rename(columns=col_map)
            if "time" in df.columns:
                df["time"] = pd.to_datetime(df["time"])
                df = df.set_index("time")
            return df
    return None


def generate_synthetic_data(symbol: str, timeframe: str,
                            start: str, end: str) -> pd.DataFrame:
    """Generate synthetic OHLCV if real data not available."""
    # Determine base price and volatility
    base_prices = {
        "EURUSD": 1.0800, "USDJPY": 150.00, "GBPJPY": 190.00, "XAUUSD": 2600.0,
        "GBPUSD": 1.2600, "XAGUSD": 30.50, "US30.cash": 42000.0, "EURJPY": 162.00,
    }
    vol_map = {
        "EURUSD": 0.0008, "USDJPY": 0.15, "GBPJPY": 0.25, "XAUUSD": 5.0,
        "GBPUSD": 0.0010, "XAGUSD": 0.15, "US30.cash": 50.0, "EURJPY": 0.20,
    }

    base = base_prices.get(symbol, 100.0)
    vol = vol_map.get(symbol, base * 0.001)

    tf_minutes = {"M5": 5, "M15": 15, "H1": 60, "H4": 240, "D1": 1440}
    minutes = tf_minutes.get(timeframe, 15)

    start_dt = pd.Timestamp(start)
    end_dt = pd.Timestamp(end)
    periods = int((end_dt - start_dt).total_seconds() / (minutes * 60))

    np.random.seed(hash(symbol + timeframe) % 2**31)
    idx = pd.date_range(start=start_dt, periods=periods, freq=f"{minutes}min")

    # Filter out weekends
    idx = idx[idx.weekday < 5]

    prices = [base]
    for _ in range(len(idx) - 1):
        change = np.random.normal(0, vol)
        prices.append(prices[-1] + change)

    prices = np.array(prices[:len(idx)])

    # Generate OHLC from close
    high_spread = np.abs(np.random.normal(0, vol * 0.5, len(idx)))
    low_spread = np.abs(np.random.normal(0, vol * 0.5, len(idx)))

    df = pd.DataFrame({
        "open": np.roll(prices, 1),
        "high": prices + high_spread,
        "low": prices - low_spread,
        "close": prices,
        "volume": np.random.randint(100, 10000, len(idx)),
    }, index=idx)
    df.iloc[0, df.columns.get_loc("open")] = base

    # Ensure high >= max(open,close) and low <= min(open,close)
    df["high"] = df[["open", "close", "high"]].max(axis=1)
    df["low"] = df[["open", "close", "low"]].min(axis=1)

    return df


def calc_atr_series(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Calculate ATR as a Series."""
    high_low = df["high"] - df["low"]
    high_close = (df["high"] - df["close"].shift()).abs()
    low_close = (df["low"] - df["close"].shift()).abs()
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    return tr.rolling(period).mean()


# ══════════════════════════════════════════════════════════════════════════
# FAST STRATEGY SIMULATOR (vectorized where possible)
# ══════════════════════════════════════════════════════════════════════════

def run_fast_backtest(
    symbol: str,
    df_h4: pd.DataFrame,
    df_m15: pd.DataFrame,
    df_m5: pd.DataFrame,
    params: Dict[str, Any],
    capital: float = INITIAL_CAPITAL,
    risk_pct: float = RISK_PER_TRADE,
) -> Dict[str, Any]:
    """
    Fast backtest using the TRADING_SASHA v2 logic.
    Returns metrics dict.
    """
    from strategies.implementations.trading_sasha_strategy import (
        _calc_atr, _detect_swing_points, _detect_order_blocks,
        _detect_fvg, _detect_bos_choch, _detect_equal_levels,
        _detect_sweeps, _session_ok,
        _analyze_h4_bias, _analyze_m15_structure, _m5_confirmation,
        _find_zone_sl, _find_zone_tp,
    )

    pip_info = SYMBOL_PIPS.get(symbol, {"pip_size": 0.0001, "pip_val": 10.0, "spread": 1.5, "slip": 0.5})
    spread = pip_info["spread"] * pip_info["pip_size"]
    max_slip = pip_info["slip"] * pip_info["pip_size"]

    # Build config from params
    cfg = {
        "h4_trend_bars": 20,
        "m15_structure_bars": min(params.get("ob_lookback", 30) + 20, 80),
        "m5_confirm_bars": 20,
        "fvg_lookback": 20,
    }
    cfg.update(params)

    trades = []
    eq = capital
    position = None
    cooldown = 0
    COOLDOWN_BARS = 16  # 4h on M15

    n = len(df_m15)
    start_bar = max(60, cfg.get("m15_structure_bars", 50) + 10)

    for i in range(start_bar, n):
        bar = df_m15.iloc[i]
        price = float(bar["close"])
        bar_time = bar.name if hasattr(bar, "name") else None

        # Sunday skip
        if bar_time is not None and hasattr(bar_time, "weekday") and bar_time.weekday() == 6:
            continue

        # Check exit
        if position is not None:
            bar_high = float(bar["high"])
            bar_low = float(bar["low"])
            sl = position["sl"]
            tp = position["tp"]

            sl_hit = (bar_low <= sl) if position["dir"] == "BUY" else (bar_high >= sl)
            tp_hit = (bar_high >= tp) if position["dir"] == "BUY" else (bar_low <= tp)

            exit_price = None
            exit_reason = None

            if sl_hit and tp_hit:
                exit_price = sl  # worst case
                exit_reason = "stop_loss"
            elif sl_hit:
                exit_price = sl
                exit_reason = "stop_loss"
            elif tp_hit:
                exit_price = tp
                exit_reason = "take_profit"

            if exit_price is not None:
                # Apply exit spread + slippage
                slip = random.uniform(0, max_slip)
                if position["dir"] == "BUY":
                    adj_exit = exit_price - spread / 2 - slip
                    pnl_raw = adj_exit - position["entry"]
                else:
                    adj_exit = exit_price + spread / 2 + slip
                    pnl_raw = position["entry"] - adj_exit

                pnl = (pnl_raw / pip_info["pip_size"]) * position["lots"] * pip_info["pip_val"]
                eq += pnl
                trades.append({
                    "pnl": pnl,
                    "direction": position["dir"],
                    "exit_reason": exit_reason,
                    "entry": position["entry"],
                    "exit": adj_exit,
                    "sl": sl,
                    "tp": tp,
                    "rr": position.get("rr", 0),
                })
                position = None
                cooldown = COOLDOWN_BARS
                continue

        # Cooldown
        if cooldown > 0:
            cooldown -= 1
            continue

        if position is not None:
            continue

        # Session filter
        if bar_time is not None and hasattr(bar_time, "hour"):
            if not _session_ok(bar_time.hour, cfg.get("session_filter", "all")):
                continue

        # ── H4 Bias ──
        h4_bias = _analyze_h4_bias(df_h4, bar_time, price, cfg)
        score_buy = max(0, h4_bias["score_buy"])
        score_sell = max(0, h4_bias["score_sell"])

        # ── M15 Structure ──
        # Calculate ATR for current bar
        start_atr = max(0, i - 20)
        h_arr = df_m15.iloc[start_atr:i + 1]["high"].values.tolist()
        l_arr = df_m15.iloc[start_atr:i + 1]["low"].values.tolist()
        c_arr = df_m15.iloc[start_atr:i + 1]["close"].values.tolist()
        atr_val = _calc_atr(h_arr, l_arr, c_arr, period=14)
        if atr_val <= 0:
            atr_val = price * 0.005

        m15_s = _analyze_m15_structure(df_m15, i, price, atr_val, cfg)
        score_buy += max(0, m15_s["score_buy"])
        score_sell += max(0, m15_s["score_sell"])

        # Decision
        min_conf = cfg.get("min_confluence", 3)
        if score_buy < min_conf and score_sell < min_conf:
            continue
        if abs(score_buy - score_sell) < 2:
            continue

        if score_buy >= min_conf and score_buy > score_sell:
            direction = "BUY"
            if h4_bias["trend"] == "BEARISH" and h4_bias["score_sell"] >= 5:
                continue
        elif score_sell >= min_conf and score_sell > score_buy:
            direction = "SELL"
            if h4_bias["trend"] == "BULLISH" and h4_bias["score_buy"] >= 5:
                continue
        else:
            continue

        # ── M5 Confirmation ──
        m5_ok, _ = _m5_confirmation(direction, df_m5, bar_time, cfg)
        if not m5_ok:
            continue

        # ── Zone SL/TP ──
        buf = cfg.get("sl_buffer_atr_pct", 0.15)
        min_rr = cfg.get("min_rr", 1.5)
        max_rr = cfg.get("max_rr", 6.0)

        if direction == "BUY":
            sl_price = _find_zone_sl(
                "BUY", price, atr_val, buf,
                m15_s["ob_bull"], m15_s["fvg_bull"], m15_s["swing_lows"],
                [s for s in m15_s["sweeps"] if s["direction"] == "bullish"],
            )
            if sl_price is None:
                s_i = max(0, i - 20)
                sl_price = float(df_m15.iloc[s_i:i + 1]["low"].min()) - atr_val * buf
            if sl_price >= price:
                sl_price = price - atr_val * 1.0

            tp_price = _find_zone_tp(
                "BUY", price, sl_price, atr_val, min_rr, max_rr,
                m15_s["eqh"], [], m15_s["ob_bear"], m15_s["fvg_bear"],
                m15_s["swing_highs"],
            )
        else:
            sl_price = _find_zone_sl(
                "SELL", price, atr_val, buf,
                m15_s["ob_bear"], m15_s["fvg_bear"], m15_s["swing_highs"],
                [s for s in m15_s["sweeps"] if s["direction"] == "bearish"],
            )
            if sl_price is None:
                s_i = max(0, i - 20)
                sl_price = float(df_m15.iloc[s_i:i + 1]["high"].max()) + atr_val * buf
            if sl_price <= price:
                sl_price = price + atr_val * 1.0

            tp_price = _find_zone_tp(
                "SELL", price, sl_price, atr_val, min_rr, max_rr,
                [], m15_s["eql"], m15_s["ob_bull"], m15_s["fvg_bull"],
                m15_s["swing_lows"],
            )

        sl_dist = abs(price - sl_price)
        tp_dist = abs(tp_price - price)
        rr = tp_dist / sl_dist if sl_dist > 0 else 0
        if rr < min_rr:
            continue

        # Apply entry spread + slippage
        slip = random.uniform(0, max_slip)
        if direction == "BUY":
            entry = price + spread / 2 + slip
        else:
            entry = price - spread / 2 - slip

        # Position sizing
        risk_amt = eq * (risk_pct / 100.0)
        sl_pips = sl_dist / pip_info["pip_size"]
        if sl_pips > 0:
            lots = risk_amt / (sl_pips * pip_info["pip_val"])
            lots = max(0.01, min(lots, eq / 1000))
        else:
            lots = 0.01

        position = {
            "dir": direction,
            "entry": entry,
            "sl": sl_price,
            "tp": tp_price,
            "lots": lots,
            "rr": rr,
        }

    # Close remaining
    if position is not None:
        last_price = float(df_m15.iloc[-1]["close"])
        if position["dir"] == "BUY":
            pnl_raw = last_price - position["entry"]
        else:
            pnl_raw = position["entry"] - last_price
        pnl = (pnl_raw / pip_info["pip_size"]) * position["lots"] * pip_info["pip_val"]
        eq += pnl
        trades.append({"pnl": pnl, "direction": position["dir"],
                        "exit_reason": "end_of_period",
                        "entry": position["entry"], "exit": last_price,
                        "sl": position["sl"], "tp": position["tp"],
                        "rr": position.get("rr", 0)})

    return _compute_metrics(trades, capital, eq)


def _compute_metrics(trades: List[Dict], initial: float, final: float) -> Dict[str, Any]:
    """Compute performance metrics from trade list."""
    if not trades:
        return {
            "total_trades": 0, "win_rate": 0, "profit_factor": 0,
            "sharpe": 0, "max_dd": 0, "total_return": 0,
            "avg_rr": 0, "final_capital": initial, "trades": [],
        }

    pnls = [t["pnl"] for t in trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    win_rate = len(wins) / len(pnls) * 100 if pnls else 0
    gross_profit = sum(wins) if wins else 0
    gross_loss = abs(sum(losses)) if losses else 0
    pf = gross_profit / gross_loss if gross_loss > 0 else 99.0

    # Sharpe
    if len(pnls) >= 2:
        returns = []
        eq = initial
        for p in pnls:
            if eq > 0:
                returns.append(p / eq)
            eq += p
        arr = np.array(returns)
        std = np.std(arr, ddof=1)
        sharpe = float((np.mean(arr) / std) * np.sqrt(252)) if std > 0 else 0
    else:
        sharpe = 0

    # Max drawdown
    equity_curve = [initial]
    for p in pnls:
        equity_curve.append(equity_curve[-1] + p)
    peak = np.maximum.accumulate(equity_curve)
    dd = (np.array(equity_curve) - peak) / np.where(peak > 0, peak, 1.0)
    max_dd = float(np.min(dd)) * 100

    total_return = ((final - initial) / initial) * 100
    avg_rr = np.mean([t.get("rr", 0) for t in trades if t.get("rr", 0) > 0])

    return {
        "total_trades": len(trades),
        "win_rate": round(win_rate, 1),
        "profit_factor": round(pf, 2),
        "sharpe": round(sharpe, 2),
        "max_dd": round(max_dd, 2),
        "total_return": round(total_return, 2),
        "avg_rr": round(float(avg_rr), 2),
        "final_capital": round(final, 2),
        "trades": trades,
    }


# ══════════════════════════════════════════════════════════════════════════
# MONTE CARLO SIMULATION
# ══════════════════════════════════════════════════════════════════════════

def run_monte_carlo(trades: List[Dict], n_sim: int = MC_SIMULATIONS,
                    initial: float = INITIAL_CAPITAL) -> Dict[str, Any]:
    """Run Monte Carlo simulations on trade sequence."""
    if len(trades) < 5:
        return {"robust": False, "ruin_prob": 1.0, "sharpe_p10": 0, "dd_p95": -100}

    pnls = [t["pnl"] for t in trades]
    pip_info_avg = np.mean(np.abs(pnls)) if pnls else 1.0

    all_sharpes = []
    all_dds = []

    for _ in range(n_sim):
        method = random.choice(MC_METHODS)
        if method == "shuffle":
            sim = pnls.copy()
            random.shuffle(sim)
        elif method == "bootstrap":
            sim = [random.choice(pnls) for _ in range(len(pnls))]
        else:  # slippage
            noise_scale = pip_info_avg * 0.03
            sim = [p + random.gauss(0, noise_scale) for p in pnls]

        # Compute equity
        eq = [initial]
        for p in sim:
            eq.append(eq[-1] + p)

        # Sharpe
        returns = []
        e = initial
        for p in sim:
            if e > 0:
                returns.append(p / e)
            e += p
        if len(returns) >= 2:
            arr = np.array(returns)
            std = np.std(arr, ddof=1)
            s = float((np.mean(arr) / std) * np.sqrt(252)) if std > 0 else 0
        else:
            s = 0
        all_sharpes.append(s)

        # Max DD
        peak = np.maximum.accumulate(eq)
        dd = (np.array(eq) - peak) / np.where(peak > 0, peak, 1.0)
        all_dds.append(float(np.min(dd)))

    sharpes = np.array(all_sharpes)
    dds = np.array(all_dds)

    ruin_prob = float(np.sum(dds < -0.30) / n_sim)

    return {
        "robust": ruin_prob < 0.05 and float(np.percentile(sharpes, 10)) > 0,
        "ruin_prob": round(ruin_prob, 4),
        "sharpe_mean": round(float(np.mean(sharpes)), 2),
        "sharpe_p10": round(float(np.percentile(sharpes, 10)), 2),
        "sharpe_p50": round(float(np.percentile(sharpes, 50)), 2),
        "dd_mean": round(float(np.mean(dds) * 100), 2),
        "dd_p95": round(float(np.percentile(dds, 5) * 100), 2),  # 5th pct = worst 95%
        "dd_worst": round(float(np.min(dds) * 100), 2),
    }


# ══════════════════════════════════════════════════════════════════════════
# WALK-FORWARD VALIDATION
# ══════════════════════════════════════════════════════════════════════════

def walk_forward_split(df: pd.DataFrame, in_pct: float = WF_IN_SAMPLE_PCT):
    """Split dataframe into in-sample and out-of-sample."""
    n = len(df)
    split = int(n * in_pct)
    return df.iloc[:split], df.iloc[split:]


# ══════════════════════════════════════════════════════════════════════════
# RANDOM PARAMETER SAMPLING
# ══════════════════════════════════════════════════════════════════════════

def sample_param_combos(grid: Dict, n: int) -> List[Dict]:
    """Sample n random parameter combinations from grid."""
    combos = []
    keys = list(grid.keys())
    for _ in range(n):
        combo = {}
        for k in keys:
            combo[k] = random.choice(grid[k])
        combos.append(combo)
    # Ensure at least some diversity: add a few boundary combos
    # All ON
    all_on = {k: v[-1] if isinstance(v[-1], bool) else max(v) if isinstance(v[0], (int, float)) else v[0] for k, v in grid.items()}
    all_on.update({"fvg_enabled": True, "ob_enabled": True, "eqh_eql_enabled": True,
                   "sweep_enabled": True, "bos_required": True, "choch_enabled": True,
                   "premium_discount_enabled": True})
    combos.append(all_on)
    # Conservative
    conservative = {"fvg_enabled": True, "ob_enabled": True, "eqh_eql_enabled": True,
                    "sweep_enabled": True, "bos_required": True, "choch_enabled": True,
                    "premium_discount_enabled": True, "min_confluence": 5, "min_rr": 2.0,
                    "max_rr": 5.0, "sl_buffer_atr_pct": 0.15, "swing_lookback": 5,
                    "ob_lookback": 30, "session_filter": "london_newyork"}
    combos.append(conservative)
    return combos[:n]


# ══════════════════════════════════════════════════════════════════════════
# MAIN OPTIMIZATION LOOP
# ══════════════════════════════════════════════════════════════════════════

def optimize_symbol(symbol: str) -> Dict[str, Any]:
    """Run full optimization for one symbol."""
    print(f"\n{'='*70}")
    print(f"  OPTIMIZING {symbol}")
    print(f"{'='*70}")

    # Load data
    df_h4 = load_csv_data(symbol, "H4")
    df_m15 = load_csv_data(symbol, "M15")
    df_m5 = load_csv_data(symbol, "M5")

    if df_m15 is None:
        print(f"  [!] No M15 data found for {symbol}, generating synthetic...")
        df_m15 = generate_synthetic_data(symbol, "M15", BACKTEST_START, BACKTEST_END)
    if df_h4 is None:
        print(f"  [!] No H4 data, generating synthetic...")
        df_h4 = generate_synthetic_data(symbol, "H4", "2025-06-01", BACKTEST_END)
    if df_m5 is None:
        print(f"  [!] No M5 data, generating synthetic...")
        df_m5 = generate_synthetic_data(symbol, "M5", BACKTEST_START, BACKTEST_END)

    # Add ATR columns
    df_m15["atr"] = calc_atr_series(df_m15, 14)
    df_h4["atr"] = calc_atr_series(df_h4, 14)
    df_m5["atr"] = calc_atr_series(df_m5, 14)

    # Walk-forward split
    m15_in, m15_out = walk_forward_split(df_m15)
    h4_in, h4_out = walk_forward_split(df_h4)
    m5_in, m5_out = walk_forward_split(df_m5)

    print(f"  M15: {len(df_m15)} bars (IS: {len(m15_in)}, OOS: {len(m15_out)})")
    print(f"  H4:  {len(df_h4)} bars  |  M5: {len(df_m5)} bars")

    # Sample parameter combinations
    combos = sample_param_combos(PARAM_GRID, MAX_COMBOS_PER_SYMBOL)
    print(f"  Testing {len(combos)} parameter combinations...")

    best_sharpe = -999
    best_params = None
    best_metrics = None
    results_log = []

    for idx, params in enumerate(combos):
        if (idx + 1) % 50 == 0:
            print(f"    Progress: {idx+1}/{len(combos)} tested (best Sharpe: {best_sharpe:.2f})")

        try:
            metrics = run_fast_backtest(
                symbol, h4_in, m15_in, m5_in, params,
                capital=INITIAL_CAPITAL, risk_pct=RISK_PER_TRADE,
            )
        except Exception:
            continue

        # Skip if too few trades or negative
        if metrics["total_trades"] < 10:
            continue

        # Composite score: Sharpe * sqrt(trades) * PF-weighted
        score = metrics["sharpe"] * (metrics["total_trades"] ** 0.3) * min(metrics["profit_factor"], 5.0)

        results_log.append({
            "params": params,
            "metrics": {k: v for k, v in metrics.items() if k != "trades"},
            "score": round(score, 2),
        })

        if metrics["sharpe"] > best_sharpe and metrics["profit_factor"] > 1.0:
            best_sharpe = metrics["sharpe"]
            best_params = params.copy()
            best_metrics = metrics

    if best_params is None:
        print(f"  [!] No viable configuration found for {symbol}")
        return {"symbol": symbol, "status": "FAILED", "reason": "No profitable config"}

    print(f"\n  BEST IN-SAMPLE: Sharpe={best_metrics['sharpe']:.2f}, "
          f"WR={best_metrics['win_rate']:.1f}%, PF={best_metrics['profit_factor']:.2f}, "
          f"Trades={best_metrics['total_trades']}, Return={best_metrics['total_return']:.1f}%")

    # ── Walk-Forward OOS Validation ──
    print(f"\n  Walk-Forward OOS Validation...")
    oos_metrics = run_fast_backtest(
        symbol, h4_out, m15_out, m5_out, best_params,
        capital=INITIAL_CAPITAL, risk_pct=RISK_PER_TRADE,
    )
    print(f"  OOS: Sharpe={oos_metrics['sharpe']:.2f}, "
          f"WR={oos_metrics['win_rate']:.1f}%, PF={oos_metrics['profit_factor']:.2f}, "
          f"Trades={oos_metrics['total_trades']}, Return={oos_metrics['total_return']:.1f}%")

    # ── Full Period Backtest ──
    print(f"\n  Full Period Backtest...")
    full_metrics = run_fast_backtest(
        symbol, df_h4, df_m15, df_m5, best_params,
        capital=INITIAL_CAPITAL, risk_pct=RISK_PER_TRADE,
    )
    print(f"  FULL: Sharpe={full_metrics['sharpe']:.2f}, "
          f"WR={full_metrics['win_rate']:.1f}%, PF={full_metrics['profit_factor']:.2f}, "
          f"Trades={full_metrics['total_trades']}, Return={full_metrics['total_return']:.1f}%, "
          f"Max DD={full_metrics['max_dd']:.1f}%")

    # ── Monte Carlo ──
    print(f"\n  Monte Carlo ({MC_SIMULATIONS} simulations)...")
    mc_result = run_monte_carlo(full_metrics["trades"], n_sim=MC_SIMULATIONS)
    print(f"  MC: Robust={mc_result['robust']}, Ruin={mc_result['ruin_prob']*100:.1f}%, "
          f"Sharpe p10={mc_result['sharpe_p10']:.2f}, DD p95={mc_result['dd_p95']:.1f}%")

    return {
        "symbol": symbol,
        "status": "OK",
        "best_params": best_params,
        "in_sample": {k: v for k, v in best_metrics.items() if k != "trades"},
        "out_of_sample": {k: v for k, v in oos_metrics.items() if k != "trades"},
        "full_period": {k: v for k, v in full_metrics.items() if k != "trades"},
        "monte_carlo": mc_result,
        "combos_tested": len(combos),
        "top_results": sorted(results_log, key=lambda x: x["score"], reverse=True)[:10],
    }


def main():
    """Main optimization entry point."""
    print("=" * 70)
    print("  TRADING_SASHA v2 — EXHAUSTIVE OPTIMIZATION + MONTE CARLO")
    print("=" * 70)
    print(f"\n  Symbols: {', '.join(SYMBOLS)}")
    print(f"  Period: {BACKTEST_START} to {BACKTEST_END}")
    print(f"  Combos per symbol: {MAX_COMBOS_PER_SYMBOL}")
    print(f"  Monte Carlo sims: {MC_SIMULATIONS}")
    print(f"  Walk-Forward: {WF_IN_SAMPLE_PCT*100:.0f}% IS / {WF_OUT_SAMPLE_PCT*100:.0f}% OOS")
    print(f"  Capital: ${INITIAL_CAPITAL:,.0f}  Risk: {RISK_PER_TRADE}%")
    print()

    start_time = time.time()
    all_results = {}

    for symbol in SYMBOLS:
        result = optimize_symbol(symbol)
        all_results[symbol] = result

    elapsed = time.time() - start_time

    # ── FINAL REPORT ──
    print("\n\n" + "=" * 70)
    print("  FINAL OPTIMIZATION REPORT")
    print("=" * 70)

    for symbol, res in all_results.items():
        if res["status"] != "OK":
            print(f"\n  {symbol}: FAILED — {res.get('reason', 'unknown')}")
            continue

        fp = res["full_period"]
        mc = res["monte_carlo"]
        oos = res["out_of_sample"]

        robust_tag = "ROBUST" if mc["robust"] else "FRAGILE"
        oos_tag = "OOS OK" if oos["sharpe"] > 0 and oos["profit_factor"] > 1.0 else "OOS WEAK"

        print(f"\n  {symbol} [{robust_tag}] [{oos_tag}]")
        print(f"    Full: Sharpe={fp['sharpe']:.2f} WR={fp['win_rate']:.1f}% "
              f"PF={fp['profit_factor']:.2f} Return={fp['total_return']:.1f}% "
              f"DD={fp['max_dd']:.1f}% Trades={fp['total_trades']}")
        print(f"    OOS:  Sharpe={oos['sharpe']:.2f} WR={oos['win_rate']:.1f}% "
              f"PF={oos['profit_factor']:.2f} Return={oos['total_return']:.1f}%")
        print(f"    MC:   Ruin={mc['ruin_prob']*100:.1f}% "
              f"Sharpe[p10/p50]={mc['sharpe_p10']:.2f}/{mc['sharpe_p50']:.2f} "
              f"DD[p95]={mc['dd_p95']:.1f}%")

        # Print best params
        bp = res["best_params"]
        print(f"    Params: min_conf={bp.get('min_confluence')} "
              f"min_rr={bp.get('min_rr')} max_rr={bp.get('max_rr')} "
              f"sl_buf={bp.get('sl_buffer_atr_pct')} "
              f"session={bp.get('session_filter')}")
        enabled = [k for k in ["fvg_enabled", "ob_enabled", "eqh_eql_enabled",
                               "sweep_enabled", "bos_required", "choch_enabled",
                               "premium_discount_enabled"] if bp.get(k)]
        print(f"    SMC ON: {', '.join(k.replace('_enabled','').replace('_required','') for k in enabled)}")

    print(f"\n  Total time: {elapsed:.0f}s ({elapsed/60:.1f}min)")

    # Save results
    output_file = "../optimization_results.json"
    save_data = {}
    for symbol, res in all_results.items():
        save_res = deepcopy(res)
        # Remove trade lists from top_results to save space
        if "top_results" in save_res:
            for tr in save_res["top_results"]:
                if "metrics" in tr and "trades" in tr["metrics"]:
                    del tr["metrics"]["trades"]
        save_data[symbol] = save_res

    with open(output_file, "w") as f:
        json.dump(save_data, f, indent=2, default=str)
    print(f"\n  Results saved to {output_file}")

    # Generate updated SYMBOL_CONFIGS for trading_sasha_strategy.py
    print("\n\n  UPDATED SYMBOL_CONFIGS (copy to trading_sasha_strategy.py):")
    print("  " + "-" * 60)
    for symbol, res in all_results.items():
        if res["status"] != "OK":
            continue
        bp = res["best_params"]
        print(f'    "{symbol}": {{')
        for k, v in sorted(bp.items()):
            if isinstance(v, str):
                print(f'        "{k}": "{v}",')
            else:
                print(f'        "{k}": {v},')
        print(f"    }},")


if __name__ == "__main__":
    main()
