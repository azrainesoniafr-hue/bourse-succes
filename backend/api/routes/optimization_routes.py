"""
Optimization API routes: Grid Search, Walk-Forward, Monte Carlo, Performance Metrics.
"""
import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from typing import Dict, Any, List, Optional

from fastapi import APIRouter, Depends, BackgroundTasks
from pydantic import BaseModel

from config.logging_config import get_logger
from database.connection import get_database
from motor.motor_asyncio import AsyncIOMotorDatabase
from trading.live_trading_engine import get_live_trading_engine, LiveTradingEngine

logger = get_logger("optimization_routes")
router = APIRouter(prefix="/optimization", tags=["Optimization"])


# ──────────────────────────────────────────────
# REQUEST MODELS
# ──────────────────────────────────────────────

class GridSearchRequest(BaseModel):
    symbol: str = "EURUSD"
    timeframe: str = "M15"
    bars: int = 5000
    param_grid: Dict[str, List] = {
        "risk_reward_ratio": [2.0, 2.5, 3.0],
        "atr_multiplier": [1.0, 1.5, 2.0],
        "premium_discount_filter": [True, False],
    }
    metric: str = "sharpe_ratio"


class WalkForwardRequest(BaseModel):
    symbol: str = "EURUSD"
    timeframe: str = "M15"
    bars: int = 5000
    param_grid: Dict[str, List] = {
        "risk_reward_ratio": [2.0, 2.5, 3.0],
        "atr_multiplier": [1.0, 1.5, 2.0],
    }
    in_sample_bars: int = 2000
    out_sample_bars: int = 700
    metric: str = "sharpe_ratio"
    anchored: bool = False


class MonteCarloRequest(BaseModel):
    symbol: Optional[str] = None
    period_days: int = 180
    n_simulations: int = 5000
    methods: List[str] = ["shuffle", "bootstrap"]


# ──────────────────────────────────────────────
# PERFORMANCE METRICS
# ──────────────────────────────────────────────

@router.get("/performance/metrics")
async def get_performance_metrics(
    period_days: int = 30,
    symbol: Optional[str] = None,
    db: AsyncIOMotorDatabase = Depends(get_database),
):
    """
    Get comprehensive performance metrics from signal_logs.
    """
    try:
        # signal_logs.timestamp is an ISO string: an int filter never matched anything.
        cutoff = datetime.now(timezone.utc) - timedelta(days=period_days)

        query = {"timestamp": {"$gte": cutoff.isoformat()}}
        if symbol:
            query["symbol"] = symbol

        # Fetch trades from signal_logs that have pnl
        cursor = db["signal_logs"].find(query).sort("timestamp", -1)
        all_logs = await cursor.to_list(length=5000)

        # Filter to trades with PnL data
        trades = [
            log for log in all_logs
            if log.get("pnl") is not None or log.get("result") in ("WIN", "LOSS")
        ]

        # If no PnL field, try to compute from entry/exit
        for t in trades:
            if t.get("pnl") is None:
                if t.get("result") == "WIN" and t.get("take_profit_price") and t.get("entry_price"):
                    if t.get("signal") == "BUY":
                        t["pnl"] = float(t["take_profit_price"]) - float(t["entry_price"])
                    else:
                        t["pnl"] = float(t["entry_price"]) - float(t["take_profit_price"])
                elif t.get("result") == "LOSS" and t.get("stop_loss_price") and t.get("entry_price"):
                    if t.get("signal") == "BUY":
                        t["pnl"] = float(t["stop_loss_price"]) - float(t["entry_price"])
                    else:
                        t["pnl"] = float(t["entry_price"]) - float(t["stop_loss_price"])
                else:
                    t["pnl"] = 0

        from optimization.metrics import BacktestMetrics
        metrics = BacktestMetrics.analyze_trades(trades)

        # Add signal breakdown
        buy_count = sum(1 for t in all_logs if t.get("signal") == "BUY")
        sell_count = sum(1 for t in all_logs if t.get("signal") == "SELL")
        hold_count = sum(1 for t in all_logs if t.get("signal") == "HOLD")

        return {
            "success": True,
            "period": f"last_{period_days}_days",
            "symbol": symbol or "all",
            "total_signals": len(all_logs),
            "signals_breakdown": {"buy": buy_count, "sell": sell_count, "hold": hold_count},
            "metrics": metrics,
        }

    except Exception as e:
        logger.error(f"Performance metrics error: {e}")
        return {"success": False, "error": str(e), "metrics": {}}


# ──────────────────────────────────────────────
# GRID SEARCH
# ──────────────────────────────────────────────

async def _fetch_candles(engine, symbol, timeframe, bars):
    """Fetch candles from MT5 via the bridge."""
    mt5 = engine.mt5_conn
    tf_map = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 16385, "H4": 16388, "D1": 16408}
    tf_int = tf_map.get(timeframe, 15)

    if mt5.is_bridge_mode:
        rates = await mt5.mt5.copy_rates_from_pos(symbol, tf_int, 0, bars)
    else:
        rates = mt5.mt5.copy_rates_from_pos(symbol, tf_int, 0, bars)

    if rates is None:
        return []

    import pandas as pd
    candles = []
    closes = []
    for r in rates:
        if isinstance(r, dict):
            t, o, h, lo, c = r["time"], r["open"], r["high"], r["low"], r["close"]
            tv = r.get("tick_volume", 0) or 0
        else:
            try:
                t = int(r["time"]) if hasattr(r, "__getitem__") else int(r[0])
                o = float(r["open"]) if hasattr(r, "__getitem__") else float(r[1])
                h = float(r["high"]) if hasattr(r, "__getitem__") else float(r[2])
                lo = float(r["low"]) if hasattr(r, "__getitem__") else float(r[3])
                c = float(r["close"]) if hasattr(r, "__getitem__") else float(r[4])
                tv = 0
            except Exception:
                continue
        t, o, h, lo, c, tv = int(t), float(o), float(h), float(lo), float(c), int(tv)
        closes.append(c)
        candles.append({"time": t, "open": o, "high": h, "low": lo, "close": c, "tick_volume": tv})

    # Add MAs
    closes_s = pd.Series(closes)
    ma_fast = closes_s.rolling(9).mean()
    ma_slow = closes_s.rolling(21).mean()
    for i, candle in enumerate(candles):
        candle["ma_fast"] = round(float(ma_fast.iloc[i]), 5) if pd.notna(ma_fast.iloc[i]) else None
        candle["ma_slow"] = round(float(ma_slow.iloc[i]), 5) if pd.notna(ma_slow.iloc[i]) else None

    return candles


@router.post("/grid-search")
async def start_grid_search(
    request: GridSearchRequest,
    engine: LiveTradingEngine = Depends(get_live_trading_engine),
    db: AsyncIOMotorDatabase = Depends(get_database),
):
    """Start a grid search optimization in the background."""
    import itertools

    task_id = f"gs_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"

    # Calculate total combinations
    total = 1
    for vals in request.param_grid.values():
        total *= len(vals)

    # Fetch candles
    candles = await _fetch_candles(engine, request.symbol, request.timeframe, request.bars)
    if len(candles) < 100:
        return {"success": False, "error": "Not enough candle data", "task_id": task_id}

    async def _run():
        from optimization.grid_search import GridSearchOptimizer
        optimizer = GridSearchOptimizer(mongo_db=db)
        await optimizer.run_optimization(
            symbol=request.symbol,
            timeframe=request.timeframe,
            start_date=datetime.utcnow(),
            end_date=datetime.utcnow(),
            param_grid=request.param_grid,
            metric=request.metric,
            candles=candles,
            task_id=task_id,
        )

    # Run as async background task
    asyncio.create_task(_run())

    return {
        "success": True,
        "task_id": task_id,
        "status": "running",
        "total_combinations": total,
        "estimated_time_seconds": max(5, total * 0.05),
    }


@router.get("/grid-search/{task_id}/status")
async def get_grid_search_status(task_id: str):
    """Get grid search progress and results."""
    from optimization.grid_search import get_task
    task = get_task(task_id)
    if not task:
        return {"success": False, "error": f"Task {task_id} not found"}
    return {"success": True, **task}


# ──────────────────────────────────────────────
# WALK-FORWARD
# ──────────────────────────────────────────────

@router.post("/walk-forward")
async def start_walk_forward(
    request: WalkForwardRequest,
    engine: LiveTradingEngine = Depends(get_live_trading_engine),
    db: AsyncIOMotorDatabase = Depends(get_database),
):
    """Start walk-forward analysis."""
    task_id = f"wf_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"

    candles = await _fetch_candles(engine, request.symbol, request.timeframe, request.bars)
    if len(candles) < request.in_sample_bars + request.out_sample_bars:
        return {"success": False, "error": "Not enough candle data for walk-forward"}

    async def _run():
        from optimization.walk_forward import WalkForwardAnalyzer
        analyzer = WalkForwardAnalyzer(mongo_db=db)
        await analyzer.run_walk_forward(
            symbol=request.symbol,
            timeframe=request.timeframe,
            candles=candles,
            param_grid=request.param_grid,
            in_sample_bars=request.in_sample_bars,
            out_sample_bars=request.out_sample_bars,
            metric=request.metric,
            anchored=request.anchored,
            task_id=task_id,
        )

    asyncio.create_task(_run())

    return {
        "success": True,
        "task_id": task_id,
        "status": "running",
    }


@router.get("/walk-forward/{task_id}/results")
async def get_walk_forward_results(task_id: str):
    """Get walk-forward analysis results."""
    from optimization.walk_forward import get_wf_task
    task = get_wf_task(task_id)
    if not task:
        return {"success": False, "error": f"Task {task_id} not found"}
    return {"success": True, **task}


# ──────────────────────────────────────────────
# MONTE CARLO
# ──────────────────────────────────────────────

@router.post("/monte-carlo")
async def run_monte_carlo(
    request: MonteCarloRequest,
    db: AsyncIOMotorDatabase = Depends(get_database),
):
    """Run Monte Carlo simulation on historical trades."""
    try:
        cutoff = datetime.now(timezone.utc) - timedelta(days=request.period_days)

        query = {"timestamp": {"$gte": cutoff.isoformat()}}
        if request.symbol:
            query["symbol"] = request.symbol

        cursor = db["signal_logs"].find(query).sort("timestamp", -1)
        all_logs = await cursor.to_list(length=10000)

        # Filter trades with PnL
        trades = [log for log in all_logs if log.get("pnl") is not None]

        # If no PnL, try to derive
        for t in trades:
            if t.get("pnl") is None:
                t["pnl"] = 0

        if len(trades) < 10:
            return {
                "success": False,
                "error": f"Not enough trades with PnL data ({len(trades)} found, need 10+)",
            }

        from optimization.monte_carlo import MonteCarloSimulator
        simulator = MonteCarloSimulator()
        # Thousands of pure-Python simulations: keep the event loop (paper monitor, API) free.
        results = await asyncio.to_thread(
            simulator.run_simulations,
            trades=trades,
            n_simulations=min(request.n_simulations, 10000),
            methods=request.methods,
        )

        return {"success": True, **results}

    except Exception as e:
        logger.error(f"Monte Carlo error: {e}")
        return {"success": False, "error": str(e)}
