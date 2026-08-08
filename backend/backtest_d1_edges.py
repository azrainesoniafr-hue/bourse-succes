#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Backtest D1 Edge Strategies
============================
Compare les 3 stratégies D1 Edge sur données historiques MT5 Bridge.
Récupère 3 ans de D1 (2023-2026) pour chaque symbole.

Usage :
  python backend/backtest_d1_edges.py                    # MT5 bridge live
  python backend/backtest_d1_edges.py --bars 500         # plus de barres
  python backend/backtest_d1_edges.py --capital 100000   # capital custom

Requiert : MT5 Bridge actif sur localhost:5000
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import io
import aiohttp
import numpy as np

from config.settings import get_settings

# Fix Windows cp1252 encoding for emoji output
if sys.platform == "win32":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

# ── Config ────────────────────────────────────────────────────────────────
_settings = get_settings()
BRIDGE_URL = _settings.bridge_url
DEFAULT_CAPITAL = 100_000.0
MAX_RISK_PCT = 0.02  # 2% par trade (FTMO)

EDGES: dict[str, dict[str, Any]] = {
    "US500.cash": {"strategy": "RSI2_MEAN_REVERSION", "timeframe": "D1",
                   "rsi_period": 2, "rsi_oversold": 10, "rsi_overbought": 90,
                   "sl_atr_multiplier": 1.5, "tp_rr": 2.0, "max_concurrent": 1},
    "XAUUSD":     {"strategy": "EMA_TREND_PULLBACK", "timeframe": "D1",
                   "ema_fast": 20, "ema_slow": 50, "rsi_filter": 50,
                   "sl_atr_multiplier": 2.0, "tp_rr": 3.0, "max_concurrent": 1},
    "GBPUSD":     {"strategy": "RSI2_MEAN_REVERSION", "timeframe": "D1",
                   "rsi_period": 2, "rsi_oversold": 15, "rsi_overbought": 85,
                   "sl_atr_multiplier": 1.5, "tp_rr": 2.0, "max_concurrent": 1},
    "EURUSD":     {"strategy": "BOLLINGER_REVERSION", "timeframe": "D1",
                   "bb_period": 20, "bb_std": 2.0, "sl_atr_multiplier": 1.5,
                   "tp_middle_band": True, "max_concurrent": 1},
    "USDJPY":     {"strategy": "EMA_TREND_PULLBACK", "timeframe": "D1",
                   "ema_fast": 10, "ema_slow": 30, "rsi_filter": 50,
                   "sl_atr_multiplier": 1.5, "tp_rr": 2.5, "max_concurrent": 1},
    "US100.cash": {"strategy": "RSI2_MEAN_REVERSION", "timeframe": "D1",
                   "rsi_period": 2, "rsi_oversold": 10, "rsi_overbought": 90,
                   "sl_atr_multiplier": 2.0, "tp_rr": 2.0, "max_concurrent": 1},
}

# Execution cost per symbol (spread + slippage in price units)
EXEC_COSTS: dict[str, dict[str, float]] = {
    "EURUSD":     {"spread": 0.00010, "slippage": 0.00003, "pip_value": 10.0},
    "GBPUSD":     {"spread": 0.00012, "slippage": 0.00003, "pip_value": 10.0},
    "USDJPY":     {"spread": 0.010,   "slippage": 0.003,   "pip_value": 6.7},
    "XAUUSD":     {"spread": 0.30,    "slippage": 0.10,    "pip_value": 10.0},
    "US500.cash": {"spread": 2.0,     "slippage": 1.0,     "pip_value": 1.0},
    "US100.cash": {"spread": 2.0,     "slippage": 1.0,     "pip_value": 1.0},
}
DEFAULT_EXEC = {"spread": 0.00015, "slippage": 0.00005, "pip_value": 10.0}


# ── Indicators (same as d1_signal_engine.py) ──────────────────────────────
def _ema(values: np.ndarray, period: int) -> np.ndarray:
    result = np.full_like(values, np.nan)
    if len(values) < period:
        return result
    k = 2.0 / (period + 1)
    result[period - 1] = values[:period].mean()
    for i in range(period, len(values)):
        result[i] = values[i] * k + result[i - 1] * (1 - k)
    return result


def calc_rsi(close: np.ndarray, period: int = 14) -> np.ndarray:
    delta = np.diff(close)
    gain = np.where(delta > 0, delta, 0.0)
    loss = np.where(delta < 0, -delta, 0.0)
    avg_g = np.full(len(close), np.nan)
    avg_l = np.full(len(close), np.nan)
    if len(gain) < period:
        return avg_g
    avg_g[period] = gain[:period].mean()
    avg_l[period] = loss[:period].mean()
    for i in range(period + 1, len(close)):
        avg_g[i] = (avg_g[i - 1] * (period - 1) + gain[i - 1]) / period
        avg_l[i] = (avg_l[i - 1] * (period - 1) + loss[i - 1]) / period
    with np.errstate(divide="ignore", invalid="ignore"):
        rs = np.where(avg_l == 0, np.inf, avg_g / avg_l)
    return np.where(np.isnan(avg_g), np.nan, 100 - 100 / (1 + rs))


def calc_atr(highs: np.ndarray, lows: np.ndarray, closes: np.ndarray, period: int = 14) -> np.ndarray:
    """Rolling ATR array."""
    tr = np.maximum(
        highs[1:] - lows[1:],
        np.maximum(np.abs(highs[1:] - closes[:-1]), np.abs(lows[1:] - closes[:-1]))
    )
    atr = np.full(len(highs), np.nan)
    if len(tr) < period:
        return atr
    atr[period] = tr[:period].mean()
    for i in range(period, len(tr)):
        atr[i + 1] = (atr[i] * (period - 1) + tr[i]) / period
    return atr


def calc_atr_scalar(highs: np.ndarray, lows: np.ndarray, closes: np.ndarray, period: int = 14) -> float:
    tr = np.maximum(
        highs[1:] - lows[1:],
        np.maximum(np.abs(highs[1:] - closes[:-1]), np.abs(lows[1:] - closes[:-1]))
    )
    if len(tr) < period:
        return float(np.mean(tr)) if len(tr) > 0 else 0.001
    return float(np.mean(tr[-period:]))


def calc_bollinger(close: np.ndarray, period: int = 20, std_mult: float = 2.0):
    if len(close) < period:
        return np.nan, np.nan, np.nan
    mid = float(close[-period:].mean())
    std = float(close[-period:].std(ddof=0))
    return mid + std_mult * std, mid, mid - std_mult * std


# ── Data types ────────────────────────────────────────────────────────────
@dataclass
class TradeRecord:
    symbol: str
    strategy: str
    direction: str  # BUY / SELL
    entry_time: str
    entry_price: float
    sl: float
    tp: float
    lot_size: float
    exit_time: str = ""
    exit_price: float = 0.0
    pnl: float = 0.0
    result: str = ""  # TP / SL / TRAIL


@dataclass
class StrategyResult:
    strategy: str
    symbols: list[str] = field(default_factory=list)
    total_trades: int = 0
    wins: int = 0
    losses: int = 0
    win_rate: float = 0.0
    total_profit: float = 0.0
    total_profit_pct: float = 0.0
    max_drawdown_pct: float = 0.0
    avg_rr: float = 0.0
    profit_factor: float = 0.0
    trades: list[dict] = field(default_factory=list)


# ── Fetch data ────────────────────────────────────────────────────────────
async def fetch_rates(session: aiohttp.ClientSession, symbol: str, count: int = 750) -> np.ndarray | None:
    try:
        async with session.post(
            f"{BRIDGE_URL}/mt5/rates",
            json={"symbol": symbol, "timeframe": "D1", "count": count},
            timeout=aiohttp.ClientTimeout(total=30),
        ) as r:
            if r.status != 200:
                print(f"  ✗ {symbol}: HTTP {r.status}")
                return None
            data = await r.json()
    except Exception as exc:
        print(f"  ✗ {symbol}: connection error — {exc}")
        return None

    if not data or not data.get("success") or "rates" not in data:
        print(f"  ✗ {symbol}: invalid response")
        return None

    raw = data["rates"]
    if len(raw) < 60:
        print(f"  ✗ {symbol}: not enough bars ({len(raw)})")
        return None

    return np.array(
        [(int(b["time"]), float(b["open"]), float(b["high"]), float(b["low"]),
          float(b["close"]), float(b.get("tick_volume", b.get("volume", 0))))
         for b in raw],
        dtype=[("time", np.int64), ("open", float), ("high", float),
               ("low", float), ("close", float), ("volume", float)],
    )


# ── Signal generators (identical to d1_signal_engine.py) ──────────────────
def signal_rsi2(close: np.ndarray, atr: float, cfg: dict) -> tuple[str, float, float, str] | None:
    rsi = calc_rsi(close, period=cfg["rsi_period"])
    last_rsi = rsi[-1]
    if np.isnan(last_rsi):
        return None
    entry = close[-1]
    sl_dist = atr * cfg["sl_atr_multiplier"]
    if last_rsi < cfg["rsi_oversold"]:
        return ("BUY", entry - sl_dist, entry + sl_dist * cfg["tp_rr"],
                f"RSI2={last_rsi:.1f}<{cfg['rsi_oversold']}")
    if last_rsi > cfg["rsi_overbought"]:
        return ("SELL", entry + sl_dist, entry - sl_dist * cfg["tp_rr"],
                f"RSI2={last_rsi:.1f}>{cfg['rsi_overbought']}")
    return None


def signal_ema_pullback(close: np.ndarray, atr: float, cfg: dict) -> tuple[str, float, float, str] | None:
    ema_f = _ema(close, cfg["ema_fast"])
    ema_s = _ema(close, cfg["ema_slow"])
    rsi = calc_rsi(close, period=14)
    ef, es, r = ema_f[-1], ema_s[-1], rsi[-1]
    if np.isnan(ef) or np.isnan(es) or np.isnan(r):
        return None
    entry = close[-1]
    sl_dist = atr * cfg["sl_atr_multiplier"]
    ema_tol = ef * 0.005
    if ef > es and entry < (ef + ema_tol) and r > cfg["rsi_filter"]:
        return ("BUY", entry - sl_dist, entry + sl_dist * cfg["tp_rr"],
                f"EMA{cfg['ema_fast']}/{cfg['ema_slow']} Up RSI={r:.1f}")
    if ef < es and entry > (ef - ema_tol) and r < (100 - cfg["rsi_filter"]):
        return ("SELL", entry + sl_dist, entry - sl_dist * cfg["tp_rr"],
                f"EMA{cfg['ema_fast']}/{cfg['ema_slow']} Down RSI={r:.1f}")
    return None


def signal_bollinger(close: np.ndarray, atr: float, cfg: dict) -> tuple[str, float, float, str] | None:
    upper, middle, lower = calc_bollinger(close, cfg["bb_period"], cfg["bb_std"])
    if np.isnan(upper):
        return None
    entry = close[-1]
    sl_dist = atr * cfg["sl_atr_multiplier"]
    use_mid = cfg.get("tp_middle_band")
    if entry < lower:
        tp = middle if use_mid else entry + sl_dist * 2.0
        return ("BUY", entry - sl_dist, tp, f"BB<lower {entry:.5f}<{lower:.5f}")
    if entry > upper:
        tp = middle if use_mid else entry - sl_dist * 2.0
        return ("SELL", entry + sl_dist, tp, f"BB>upper {entry:.5f}>{upper:.5f}")
    return None


STRATEGY_FNS = {
    "RSI2_MEAN_REVERSION": signal_rsi2,
    "EMA_TREND_PULLBACK":  signal_ema_pullback,
    "BOLLINGER_REVERSION": signal_bollinger,
}


# ── Backtest engine ──────────────────────────────────────────────────────
def run_backtest_symbol(
    bars: np.ndarray,
    symbol: str,
    cfg: dict,
    capital: float,
) -> list[TradeRecord]:
    """Walk-forward backtest on D1 bars for one symbol."""
    strategy = cfg["strategy"]
    fn = STRATEGY_FNS[strategy]
    exec_cost = EXEC_COSTS.get(symbol, DEFAULT_EXEC)

    close = bars["close"]
    high = bars["high"]
    low = bars["low"]
    open_ = bars["open"]
    trades: list[TradeRecord] = []
    warmup = 60  # enough for EMA(50) + RSI(14)

    in_trade = False
    current_trade: TradeRecord | None = None

    def _close_trade(t: TradeRecord, exit_price: float, exit_time: str, result: str) -> None:
        """Finalize a trade: exit price, PnL net of spread+slippage, append."""
        t.exit_price = exit_price
        t.exit_time = exit_time
        t.result = result
        raw_diff = (t.exit_price - t.entry_price) if t.direction == "BUY" else (t.entry_price - t.exit_price)
        spread_cost = exec_cost["spread"] + exec_cost["slippage"]
        raw_diff -= spread_cost
        # PnL = diff / tick_size * tick_value * lots
        if symbol in ("US500.cash", "US100.cash"):
            t.pnl = raw_diff * t.lot_size  # $1/point/lot for indices
        elif symbol in ("USDJPY",):
            t.pnl = raw_diff / 0.01 * 6.7 * t.lot_size  # JPY pairs
        elif symbol == "XAUUSD":
            t.pnl = raw_diff / 0.1 * 10.0 * t.lot_size  # Gold: $10/pip (0.1)
        else:
            t.pnl = raw_diff / 0.0001 * 10.0 * t.lot_size  # Standard FX
        trades.append(t)

    def _eval_sl_tp(t: TradeRecord, bar_high: float, bar_low: float) -> tuple[float, str] | None:
        """Intra-bar SL/TP detection. Both hit → SL first (conservative)."""
        if t.direction == "BUY":
            hit_sl, hit_tp = bar_low <= t.sl, bar_high >= t.tp
        else:
            hit_sl, hit_tp = bar_high >= t.sl, bar_low <= t.tp
        if hit_sl:
            return (t.sl, "SL")
        if hit_tp:
            return (t.tp, "TP")
        return None

    for i in range(warmup, len(bars) - 1):
        next_open = open_[i + 1]
        next_high = high[i + 1]
        next_low = low[i + 1]
        next_time = datetime.fromtimestamp(int(bars["time"][i + 1]), tz=timezone.utc).strftime("%Y-%m-%d")

        # ── Check exit on next bar (intra-bar SL/TP detection) ──
        if in_trade and current_trade:
            hit = _eval_sl_tp(current_trade, next_high, next_low)
            if hit:
                _close_trade(current_trade, hit[0], next_time, hit[1])
                in_trade = False
                current_trade = None

        # ── Signal on bar close → fill at NEXT bar OPEN (anti look-ahead B2) ──
        if not in_trade:
            # Slice up to and including current bar
            hist = bars[:i + 1]
            atr = calc_atr_scalar(hist["high"], hist["low"], hist["close"])
            if atr <= 0:
                continue

            sig = fn(hist["close"], atr, cfg)
            if sig is None:
                continue

            direction, sl, tp, reason = sig
            # A signal known at close[i] can only be filled at open[i+1]
            entry_price = next_open

            # Geometry guard: an overnight gap through SL/TP invalidates the setup
            if direction == "BUY" and not (sl < entry_price < tp):
                continue
            if direction == "SELL" and not (tp < entry_price < sl):
                continue

            # Lot sizing: 2% risk
            sl_dist = abs(entry_price - sl)
            if sl_dist <= 0:
                continue
            risk_amount = capital * MAX_RISK_PCT

            # Compute lot size based on symbol
            if symbol in ("US500.cash", "US100.cash"):
                lot = risk_amount / sl_dist  # $1/point/lot
            elif symbol == "USDJPY":
                lot = risk_amount / (sl_dist / 0.01 * 6.7)
            elif symbol == "XAUUSD":
                lot = risk_amount / (sl_dist / 0.1 * 10.0)
            else:
                lot = risk_amount / (sl_dist / 0.0001 * 10.0)

            lot = round(max(0.01, min(10.0, lot)), 2)

            current_trade = TradeRecord(
                symbol=symbol,
                strategy=strategy,
                direction=direction,
                entry_time=next_time,
                entry_price=entry_price,
                sl=sl,
                tp=tp,
                lot_size=lot,
            )

            # The entry bar (i+1) itself can already hit SL/TP — the next loop
            # iteration only evaluates bar i+2, so check it now.
            hit = _eval_sl_tp(current_trade, next_high, next_low)
            if hit:
                _close_trade(current_trade, hit[0], next_time, hit[1])
            else:
                in_trade = True

    # Close any open trade at last bar
    if in_trade and current_trade:
        _close_trade(
            current_trade,
            close[-1],
            datetime.fromtimestamp(int(bars["time"][-1]), tz=timezone.utc).strftime("%Y-%m-%d"),
            "CLOSE",
        )

    return trades


def compute_metrics(trades: list[TradeRecord], capital: float) -> dict:
    """Compute strategy performance metrics."""
    if not trades:
        return {"total_trades": 0, "wins": 0, "losses": 0, "win_rate": 0,
                "total_profit": 0, "total_profit_pct": 0, "max_drawdown_pct": 0,
                "profit_factor": 0, "avg_rr": 0}

    wins = [t for t in trades if t.pnl > 0]
    losses = [t for t in trades if t.pnl <= 0]
    total_profit = sum(t.pnl for t in trades)

    # Max drawdown
    equity = capital
    peak = capital
    max_dd = 0.0
    for t in trades:
        equity += t.pnl
        peak = max(peak, equity)
        dd = (peak - equity) / peak
        max_dd = max(max_dd, dd)

    # Profit factor
    gross_win = sum(t.pnl for t in wins) if wins else 0
    gross_loss = abs(sum(t.pnl for t in losses)) if losses else 1
    pf = gross_win / gross_loss if gross_loss > 0 else float("inf")

    # Average R:R (realized)
    avg_win = (gross_win / len(wins)) if wins else 0
    avg_loss = (gross_loss / len(losses)) if losses else 1
    avg_rr = avg_win / avg_loss if avg_loss > 0 else 0

    return {
        "total_trades": len(trades),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(len(wins) / len(trades) * 100, 1),
        "total_profit": round(total_profit, 2),
        "total_profit_pct": round(total_profit / capital * 100, 2),
        "max_drawdown_pct": round(max_dd * 100, 2),
        "profit_factor": round(pf, 2),
        "avg_rr": round(avg_rr, 2),
    }


# ── Main ──────────────────────────────────────────────────────────────────
async def main(bars_count: int = 750, capital: float = DEFAULT_CAPITAL) -> None:
    print("=" * 70)
    print("  D1 EDGE STRATEGIES — BACKTEST")
    print(f"  Capital: ${capital:,.0f} | Bars: {bars_count} D1 (~{bars_count // 250} ans)")
    print("=" * 70)

    # Group by strategy
    strategy_trades: dict[str, list[TradeRecord]] = {
        "RSI2_MEAN_REVERSION": [],
        "EMA_TREND_PULLBACK": [],
        "BOLLINGER_REVERSION": [],
    }
    strategy_symbols: dict[str, list[str]] = {
        "RSI2_MEAN_REVERSION": [],
        "EMA_TREND_PULLBACK": [],
        "BOLLINGER_REVERSION": [],
    }

    async with aiohttp.ClientSession() as session:
        print("\n📡 Fetching D1 data from MT5 Bridge...")
        for symbol, cfg in EDGES.items():
            bars = await fetch_rates(session, symbol, count=bars_count)
            if bars is None:
                print(f"  ✗ {symbol}: skipped (no data)")
                continue
            period_start = datetime.fromtimestamp(int(bars["time"][0]), tz=timezone.utc).strftime("%Y-%m-%d")
            period_end = datetime.fromtimestamp(int(bars["time"][-1]), tz=timezone.utc).strftime("%Y-%m-%d")
            print(f"  ✓ {symbol}: {len(bars)} bars ({period_start} → {period_end})")

            trades = run_backtest_symbol(bars, symbol, cfg, capital)
            strat = cfg["strategy"]
            strategy_trades[strat].extend(trades)
            if symbol not in strategy_symbols[strat]:
                strategy_symbols[strat].append(symbol)
            print(f"    → {strat}: {len(trades)} trades")

    # ── Results ──
    print("\n" + "=" * 70)
    print("  RESULTS — D1 EDGE STRATEGIES COMPARISON")
    print("=" * 70)

    results: list[dict] = []
    for strat_name in ["RSI2_MEAN_REVERSION", "EMA_TREND_PULLBACK", "BOLLINGER_REVERSION"]:
        trades = strategy_trades[strat_name]
        m = compute_metrics(trades, capital)
        m["strategy"] = strat_name
        m["symbols"] = strategy_symbols[strat_name]
        results.append(m)

        print(f"\n{'─' * 50}")
        print(f"  📊 {strat_name}_EDGE")
        print(f"  Symbols: {', '.join(strategy_symbols[strat_name])}")
        print(f"{'─' * 50}")
        print(f"  Trades: {m['total_trades']}  |  Wins: {m['wins']}  |  Losses: {m['losses']}")
        print(f"  Win Rate:       {m['win_rate']}%")
        print(f"  Total Profit:   ${m['total_profit']:+,.2f}  ({m['total_profit_pct']:+.2f}%)")
        print(f"  Max Drawdown:   {m['max_drawdown_pct']}%")
        print(f"  Profit Factor:  {m['profit_factor']}")
        print(f"  Avg R:R:        {m['avg_rr']}")

        # Per-symbol breakdown
        sym_trades: dict[str, list[TradeRecord]] = {}
        for t in trades:
            sym_trades.setdefault(t.symbol, []).append(t)
        for sym, st in sym_trades.items():
            sm = compute_metrics(st, capital)
            print(f"    {sym}: {sm['total_trades']} trades, WR={sm['win_rate']}%, "
                  f"PnL=${sm['total_profit']:+,.2f} ({sm['total_profit_pct']:+.2f}%)")

    # ── Winner ──
    valid = [r for r in results if r["total_trades"] > 0]
    if valid:
        best = max(valid, key=lambda x: x["total_profit_pct"])
        print("\n" + "=" * 70)
        print(f"  🏆 WINNER: {best['strategy']}_EDGE")
        print(f"     Profit: ${best['total_profit']:+,.2f} ({best['total_profit_pct']:+.2f}%)")
        print(f"     Win Rate: {best['win_rate']}% | PF: {best['profit_factor']} | MaxDD: {best['max_drawdown_pct']}%")
        print("=" * 70)
    else:
        print("\n  ⚠ No trades generated — check MT5 Bridge connection")

    # ── Save JSON ──
    out_dir = Path(__file__).parent.parent / "backtest-data"
    out_dir.mkdir(exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_file = out_dir / f"D1_EDGE_backtest_{ts}.json"

    output = {
        "backtest_date": ts,
        "capital": capital,
        "bars_requested": bars_count,
        "strategies": {},
    }
    for r in results:
        strat = r["strategy"]
        strat_trades = strategy_trades[strat]
        output["strategies"][strat] = {
            **r,
            "trades": [asdict(t) for t in strat_trades],
        }

    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)
    print(f"\n📁 Results saved: {out_file}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Backtest D1 Edge Strategies")
    parser.add_argument("--bars", type=int, default=750, help="D1 bars to fetch (750≈3 years)")
    parser.add_argument("--capital", type=float, default=DEFAULT_CAPITAL, help="Starting capital")
    args = parser.parse_args()

    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(main(bars_count=args.bars, capital=args.capital))
