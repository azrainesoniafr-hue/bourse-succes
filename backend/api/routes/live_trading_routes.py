"""
Live trading control routes.
"""
import asyncio
from dataclasses import asdict
from fastapi import APIRouter, HTTPException, Depends, BackgroundTasks
from typing import Optional, Dict, Any, List
import aiohttp

from config.logging_config import get_logger
from config.settings import get_settings
from models.api_models import (
    LiveTradingStatusResponse,
    StartLiveTradingRequest,
    StopLiveTradingRequest
)
from trading.live_trading_engine import get_live_trading_engine, LiveTradingEngine
from database.connection import get_database
from motor.motor_asyncio import AsyncIOMotorDatabase
from strategies.strategy_factory import StrategyFactory
from strategy_validation.validation_engine import get_validation_strategies

logger = get_logger("live_trading_routes")
settings = get_settings()
router = APIRouter(prefix="/live", tags=["Live Trading"])

# ---- In-memory store for user preferences ----
_DEFAULT_STRATEGY_OVERRIDES: Dict[str, bool] = {
    "TRADING_SASHA": True,
}

_LIVE_ONLY_STRATEGIES: List[str] = [
    "SMC_ICT",
    "SMC_ICT_BOOST",
    "BB_SQUEEZE_SCALPING",
    "TRIPLE_RSI_MEAN_REVERSION",
    "JUAN_SWING_FIB",
    "PEPIJN_PYRAMID",
    "PAUL_COT_FUNDAMENTAL",
    "CHOON_SCALP",
    "STATISTICAL_ARBITRAGE",
]


def get_live_strategy_names() -> List[str]:
    """Return the normalized strategy names exposed by live-trading preferences/UI."""
    names: List[str] = []
    seen = set()

    for name in [*get_validation_strategies(), *_LIVE_ONLY_STRATEGIES]:
        if name not in seen:
            names.append(name)
            seen.add(name)

    return names


def get_live_strategy_options() -> List[Dict[str, Any]]:
    """Return live-trading strategy options with canonical-name metadata."""
    registered = set(StrategyFactory.list_strategies())
    options: List[Dict[str, Any]] = []

    for name in get_live_strategy_names():
        canonical_name = StrategyFactory.resolve_name(name)
        info = StrategyFactory.get_strategy_info(canonical_name)
        options.append({
            "name": name,
            "canonical_name": canonical_name,
            "registered": canonical_name in registered,
            "description": info.get("description", "") if info else "",
        })

    return options


def _default_enabled_strategies() -> Dict[str, bool]:
    defaults = {name: False for name in get_live_strategy_names()}
    defaults.update(_DEFAULT_STRATEGY_OVERRIDES)
    return defaults


_DEFAULT_ENABLED_STRATEGIES: Dict[str, bool] = _default_enabled_strategies()

# Reset to clean defaults on every server restart — avoids stale
# state from old sessions that enabled non-existent strategy names.
_user_enabled_strategies: Dict[str, bool] = dict(_DEFAULT_ENABLED_STRATEGIES)

_user_enabled_pairs: List[str] = [
    "EURUSD", "GBPUSD", "USDJPY", "EURJPY", "GBPJPY",
    "XAUUSD", "XAGUSD", "US100.cash", "US500.cash",
    "USOIL.cash", "UKOIL.cash",
]


def serialize_mongo_doc(doc: Dict[str, Any]) -> Dict[str, Any]:
    """Convert MongoDB document to JSON-serializable dict."""
    if doc is None:
        return None
    doc = dict(doc)  # work on a copy
    if "_id" in doc:
        doc["_id"] = str(doc["_id"])
    return doc


def serialize_mongo_docs(docs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Convert list of MongoDB documents to JSON-serializable list."""
    return [serialize_mongo_doc(doc) for doc in docs]


def _merge_enabled_strategies(saved: Optional[Dict[str, Any]]) -> Dict[str, bool]:
    """
    Merge persisted flags with current defaults so new strategies always appear.
    Unknown keys (not in defaults and not a registered/aliased strategy) are dropped
    to prevent stale UI state from sending unresolvable names to the engine.
    """
    from strategies.strategy_factory import StrategyFactory as _SF
    known = set(_DEFAULT_ENABLED_STRATEGIES.keys()) | set(_SF._strategy_registry.keys()) | set(_SF._ALIASES.keys())

    merged = dict(_DEFAULT_ENABLED_STRATEGIES)
    if isinstance(saved, dict):
        for key, value in saved.items():
            if key in known:
                merged[key] = bool(value)
            # silently drop unknown keys
    return merged


@router.get("/status", response_model=LiveTradingStatusResponse)
async def get_live_trading_status(
    engine: LiveTradingEngine = Depends(get_live_trading_engine)
):
    """
    Get current live trading status.
    """
    status = await engine.get_status()
    return LiveTradingStatusResponse(**status)


@router.post("/start")
async def start_live_trading(
    request: StartLiveTradingRequest,
    background_tasks: BackgroundTasks,
    engine: LiveTradingEngine = Depends(get_live_trading_engine),
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database),
):
    """
    Start live trading with specified strategies.
    Returns immediately and initializes in background.
    """
    # Check if already running — return 200 with info instead of 500
    status = await engine.get_status()
    if status.get("is_running"):
        return {
            "success": True,
            "message": "Live trading is already running",
            "strategies": status.get("active_strategies", []),
            "symbols": status.get("active_symbols", []),
            "already_running": True
        }

    # Start engine
    try:
        success = await engine.start(
            strategies=request.strategies,
            symbols=request.symbols,
            risk_per_trade=request.risk_per_trade,
            assignments=request.assignments,
        )

        if success:
            await _remember_run(db, True, {s: [x.get_name() for x in v] for s, v in engine._active_strategies.items()})
            return {
                "success": True,
                "message": "Live trading started",
                "strategies": request.strategies,
                "symbols": request.symbols
            }
        else:
            raise HTTPException(
                status_code=400,
                detail="Failed to start live trading (check MT5 connection and strategy names)"
            )

    except HTTPException:
        raise
    except RuntimeError as e:
        # Descriptive errors raised by engine.start() (e.g. unknown strategy, no strategies activated)
        logger.error(f"Start error: {e}")
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Error starting live trading: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/best-per-symbol")
async def get_best_per_symbol(db: Optional[AsyncIOMotorDatabase] = Depends(get_database)):
    """Each symbol's strongest positive backtest (strategy_validation.best_per_symbol), for the live and paper mode."""
    if db is None:
        raise HTTPException(status_code=503, detail="Database not available")
    from strategy_validation.best_per_symbol import load_best_per_symbol
    return await load_best_per_symbol(db, settings.live_disabled_strategies)


async def _remember_run(db, running: bool, pairs: Dict[str, List[str]]) -> None:
    """Kept for the startup warning (live_trading_engine.warn_if_restart_stopped_live); never blocks start or stop."""
    from trading.live_trading_engine import remember_live_run
    try:
        await remember_live_run(db, running, pairs)
    except Exception as e:
        logger.warning(f"Could not record the live run state: {e}")


@router.post("/stop")
async def stop_live_trading(
    request: StopLiveTradingRequest,
    engine: LiveTradingEngine = Depends(get_live_trading_engine),
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database),
):
    """
    Stop live trading.
    """
    try:
        await engine.stop(close_positions=request.close_positions)
        await _remember_run(db, False, {})

        return {
            "success": True,
            "message": "Live trading stopped",
            "positions_closed": request.close_positions
        }
        
    except Exception as e:
        logger.error(f"Error stopping live trading: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/performance")
async def get_live_performance(
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database)
):
    """
    Get live trading performance statistics.
    """
    if db is None:
        return {
            "success": False,
            "error": "Database not available"
        }
    
    try:
        # Get recent trades
        from database.repositories import TradeRepository
        trade_repo = TradeRepository(db)
        
        stats = await trade_repo.get_trade_statistics(days=7)
        
        return {
            "success": True,
            "statistics": stats
        }
        
    except Exception as e:
        logger.error(f"Error getting performance: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/positions")
async def get_live_positions(
    engine: LiveTradingEngine = Depends(get_live_trading_engine)
):
    """
    Get current open positions.
    """
    try:
        positions = await engine.get_active_positions()
        return {
            "success": True,
            "positions": positions
        }
    except Exception as e:
        logger.error(f"Error getting positions: {e}")
        return {
            "success": False,
            "positions": [],
            "error": str(e)
        }


_DEAL_REASONS = {0: "Client", 1: "Mobile", 2: "Web", 3: "Bot", 4: "SL", 5: "TP", 6: "Stop out"}   # MT5 deal.reason


def _live_trade_row(order: Dict[str, Any], deals: Optional[List[Dict[str, Any]]]) -> Dict[str, Any]:
    """One order of the live engine with its state read from the MT5 deals of the position (None: not readable)."""
    import pandas as pd
    from paper_trading.paper_monitor import from_server_time

    at = lambda d: from_server_time(pd.Timestamp(int(d["time"]), unit="s")).isoformat()   # deal time: server clock
    row = {"ticket": order["ticket"], "strategy": order.get("strategy", ""), "symbol": order["symbol"],
           "action": order["action"], "volume": order.get("volume"), "entry": order.get("price"),
           "stop_loss": order.get("stop_loss"), "take_profit": order.get("take_profit"),
           "opened_at": order.get("timestamp"), "status": "unknown", "exit": None, "closed_at": None,
           "profit": None, "gross": None, "commission": None, "close_reason": None}
    ins = [d for d in deals or [] if d.get("entry") == 0]
    outs = [d for d in deals or [] if d.get("entry") in (1, 3)]
    if not ins:
        return row   # bridge down, or the position is not in the terminal's history
    row.update(entry=ins[0]["price"], opened_at=at(ins[0]), status="open")
    if outs and sum(d["volume"] for d in outs) >= sum(d["volume"] for d in ins) - 1e-9:
        row.update(status="closed", closed_at=at(outs[-1]),
                   exit=sum(d["price"] * d["volume"] for d in outs) / sum(d["volume"] for d in outs),
                   close_reason=_DEAL_REASONS.get(outs[-1].get("reason"), str(outs[-1].get("reason"))),
                   profit=round(sum(d["profit"] + d["swap"] + d["commission"] for d in deals), 2),
                   gross=round(sum(d["profit"] for d in deals), 2),   # price move only: the daily check's lot test
                   commission=round(sum(d["commission"] for d in deals), 2))
    return row


async def live_trade_rows(orders: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Each order with its MT5 deals, one read-only bridge call per order."""
    rows = []
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
        for order in orders:
            try:
                async with session.post(f"{settings.bridge_url.rstrip('/')}/mt5/history_deals",
                                        json={"position_ticket": order["ticket"]}) as resp:
                    deals = (await resp.json()).get("deals") if resp.status == 200 else None
            except Exception as e:
                logger.debug(f"executed-trades: deals of {order['ticket']} not read: {e}")
                deals = None
            rows.append(_live_trade_row(order, deals))
    return rows


@router.get("/executed-trades")
async def get_executed_trades(
    strategy: Optional[str] = None,
    limit: int = 100,
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database),
):
    """Orders the live engine executed (executed_trades), newest first, each open or closed as MT5 has it
    (read-only bridge call per order). Signals that were not executed are not here."""
    if db is None:
        return {"success": False, "trades": []}
    query: Dict[str, Any] = {"ticket": {"$exists": True}}
    if strategy:
        query["strategy"] = strategy
    orders = await db.executed_trades.find(query, {"_id": 0, "ai_analysis": 0}).sort("timestamp", -1) \
        .limit(max(1, min(limit, 500))).to_list(None)
    return {"success": True, "trades": await live_trade_rows(orders)}


@router.get("/monitoring/metrics")
async def get_monitoring_metrics(
    engine: LiveTradingEngine = Depends(get_live_trading_engine)
):
    """
    Get live trading monitoring metrics.
    Returns format expected by frontend LiveTrading.jsx monitoringMetrics.
    """
    try:
        import time
        start_time = time.time()

        status = await engine.get_status()
        positions = await engine.get_active_positions()

        total_profit = sum(p.get("profit", 0) for p in positions)
        total_volume = sum(p.get("volume", 0) for p in positions)
        at_risk = len([p for p in positions if p.get("profit", 0) < 0])
        winning = len([p for p in positions if p.get("profit", 0) > 0])
        losing = len([p for p in positions if p.get("profit", 0) < 0])
        # NOTE: computed from open positions, not closed trades
        total_counted = winning + losing
        win_rate = (winning / total_counted * 100) if total_counted > 0 else 0.0

        latency = (time.time() - start_time) * 1000  # ms

        return {
            "success": True,
            "metrics": {
                "positions": {
                    "total": len(positions),
                    "total_volume": round(total_volume, 2),
                    "total_profit": round(total_profit, 2),
                    "at_risk": at_risk
                },
                "statistics": {
                    "win_rate": round(win_rate, 1),
                    "winning": winning,
                    "losing": losing
                },
                "performance": {
                    "update_latency_ms": round(latency, 2)
                },
                "account_balance": status.get("account_balance", 0.0),
                "is_running": status.get("is_running", False)
            }
        }
    except Exception as e:
        logger.error(f"Error getting metrics: {e}")
        return {
            "success": False,
            "error": str(e)
        }


@router.get("/monitoring/alerts/stoploss")
async def get_stoploss_alerts(
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database)
):
    """
    Get stop loss alerts.
    """
    if db is None:
        return {"success": False, "alerts": []}
    
    try:
        # Get trades with stop loss hits
        collection = db.executed_trades
        alerts = await collection.find({
            "exit_reason": "stop_loss"
        }).sort("timestamp", -1).limit(10).to_list(length=10)
        
        return {
            "success": True,
            "alerts": serialize_mongo_docs(alerts)
        }
    except Exception as e:
        logger.error(f"Error getting stoploss alerts: {e}")
        return {"success": False, "alerts": []}


@router.get("/monitoring/alerts/takeprofit")
async def get_takeprofit_alerts(
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database)
):
    """
    Get take profit alerts.
    """
    if db is None:
        return {"success": False, "alerts": []}
    
    try:
        # Get trades with take profit hits
        collection = db.executed_trades
        alerts = await collection.find({
            "exit_reason": "take_profit"
        }).sort("timestamp", -1).limit(10).to_list(length=10)
        
        return {
            "success": True,
            "alerts": serialize_mongo_docs(alerts)
        }
    except Exception as e:
        logger.error(f"Error getting takeprofit alerts: {e}")
        return {"success": False, "alerts": []}


def normalize_strategy_name(raw: Any) -> str:
    """Normalize strategy identifiers coming from various pipelines.

    We try to collapse values like:
    - strategy_name / strategy
    - "*_STRATEGY" suffixes
    - known aliases / canonical names from StrategyFactory
    into a single canonical-ish string for UI aggregation.
    """
    if raw is None:
        return "Unknown"

    if not isinstance(raw, str):
        raw = str(raw)

    s = raw.strip()
    if not s:
        return "Unknown"

    # Common suffix/prefix patterns
    if s.endswith("_STRATEGY"):
        s = s[: -len("_STRATEGY")]

    # Extra hard-coded historic mappings (keep conservative)
    if s == "RSI_STRATEGY":
        s = "RSI"

    # Try to resolve via StrategyFactory to canonical names
    try:
        return StrategyFactory.resolve_name(s)
    except Exception:
        return s


@router.get("/signal-logs")
async def get_signal_logs(
    hours: int = 24,
    limit: int = 100,
    symbol: Optional[str] = None,
    strategy_name: Optional[str] = None,
    signal: Optional[str] = None,
    executed: Optional[bool] = None,
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database)
):
    """
    Get recent signal logs with optional filters.
    hours=0 means all time (no time filter).
    """
    limit = min(max(1, limit), 500)
    hours = min(max(0, hours), 8760)

    if db is None:
        return {"success": False, "logs": []}

    try:
        from datetime import datetime, timezone, timedelta

        query: Dict[str, Any] = {}

        # Time filter — skipped when hours=0 (all time)
        if hours > 0:
            cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
            query["timestamp"] = {"$gte": cutoff.isoformat()}

        if symbol:
            query["symbol"] = symbol
        if strategy_name:
            query["strategy_name"] = strategy_name
        if signal:
            query["signal"] = signal
        if executed is not None:
            query["signal_executed"] = executed

        collection = db.signal_logs
        logs = await collection.find(query).sort("timestamp", -1).limit(limit).to_list(length=limit)

        # Serialize ObjectIds and compute almost_executed + strategy_name_norm for each log
        for log in logs:
            if "_id" in log:
                log["_id"] = str(log["_id"])

            raw_strat = log.get("strategy_name") or log.get("strategy")
            log["strategy_name_norm"] = normalize_strategy_name(raw_strat)

            if not log.get("signal_executed", False):
                sig = log.get("signal", "HOLD")
                has_sl = (log.get("stop_loss_price") is not None or
                          log.get("stop_loss") is not None)
                has_tp = (log.get("take_profit_price") is not None or
                          log.get("take_profit") is not None)
                # "Almost executed": real signal (BUY/SELL) with SL+TP calculated
                # but rejected at final execution stage
                log["almost_executed"] = (
                    sig in ("BUY", "SELL") and has_sl and has_tp
                )
            else:
                log["almost_executed"] = False

        return {
            "success": True,
            "logs": logs,
            "count": len(logs)
        }
    except Exception as e:
        logger.error(f"Error getting signal logs: {e}")
        return {"success": False, "logs": []}


@router.get("/signal-logs/stats")
async def get_signal_log_stats(
    hours: int = 24,
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database)
):
    """
    Get signal log statistics.
    Returns format expected by frontend LiveTrading.jsx.
    """
    # Default empty response matching frontend expectations
    empty_response = {
        "total_signals": 0,
        "time_range_hours": hours,
        "by_execution": {
            "executed": 0,
            "not_executed": 0,
            "execution_rate": 0.0
        },
        "by_signal_type": {
            "BUY": 0,
            "SELL": 0,
            "HOLD": 0
        },
        "by_strategy": [],
        "non_execution_reasons": []
    }

    if db is None:
        return empty_response

    try:
        from datetime import datetime, timezone, timedelta
        from collections import Counter

        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)

        collection = db.signal_logs
        logs = await collection.find({
            "timestamp": {"$gte": cutoff.isoformat()}
        }).to_list(length=5000)

        total_signals = len(logs)
        if total_signals == 0:
            return empty_response

        # Count by signal type (check both 'signal' and 'signal_type' fields)
        buy_count = 0
        sell_count = 0
        hold_count = 0
        executed_count = 0
        not_executed_count = 0
        strategy_counter = Counter()
        reason_counter = Counter()

        for log in logs:
            sig = log.get("signal") or log.get("signal_type") or "HOLD"
            if sig == "BUY":
                buy_count += 1
            elif sig == "SELL":
                sell_count += 1
            else:
                hold_count += 1

            if log.get("signal_executed"):
                executed_count += 1
            else:
                not_executed_count += 1
                reason = log.get("rejection_reason") or log.get("reason") or "Unknown"
                if reason and reason != "Unknown" and sig != "HOLD":
                    reason_counter[reason] += 1

            # Aggregate by normalized strategy name so UI shows consistent buckets
            strat_norm = log.get("strategy_name_norm")
            if not strat_norm:
                raw_strat = log.get("strategy_name") or log.get("strategy")
                strat_norm = normalize_strategy_name(raw_strat)
            strategy_counter[strat_norm] += 1

        execution_rate = (executed_count / total_signals * 100) if total_signals > 0 else 0.0

        return {
            "total_signals": total_signals,
            "time_range_hours": hours,
            "by_execution": {
                "executed": executed_count,
                "not_executed": not_executed_count,
                "execution_rate": round(execution_rate, 2)
            },
            "by_signal_type": {
                "BUY": buy_count,
                "SELL": sell_count,
                "HOLD": hold_count
            },
            "by_strategy": [
                {"strategy": strat, "count": count}
                for strat, count in strategy_counter.most_common()
            ],
            "non_execution_reasons": [
                {"reason": reason, "count": count}
                for reason, count in reason_counter.most_common()
            ]
        }
    except Exception as e:
        logger.error(f"Error getting signal stats: {e}")
        return empty_response


# ================================================================
# Endpoints for user preferences (strategies, pairs)
# ================================================================

@router.get("/strategies")
async def get_enabled_strategies(
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database)
):
    """Get user-enabled strategies and the normalized live strategy options."""
    global _user_enabled_strategies

    # Try to load from DB first
    if db is not None:
        try:
            doc = await db.user_settings.find_one({"key": "enabled_strategies"})
            if doc and "value" in doc:
                _user_enabled_strategies = _merge_enabled_strategies(doc["value"])
        except Exception:
            pass

    return {
        "enabled_strategies": _user_enabled_strategies,
        "strategies": get_live_strategy_options(),
    }


@router.post("/strategies")
async def save_enabled_strategies(
    body: Dict[str, Any],
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database)
):
    """Save user-enabled strategies."""
    global _user_enabled_strategies

    strategies = _merge_enabled_strategies(body.get("enabled_strategies", {}))
    _user_enabled_strategies = strategies

    # Persist to DB
    if db is not None:
        try:
            await db.user_settings.update_one(
                {"key": "enabled_strategies"},
                {"$set": {"key": "enabled_strategies", "value": strategies}},
                upsert=True
            )
        except Exception as e:
            logger.error(f"Error saving strategies to DB: {e}")

    return {"success": True, "enabled_strategies": strategies}


@router.get("/pairs")
async def get_enabled_pairs(
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database)
):
    """Get user-enabled trading pairs."""
    global _user_enabled_pairs

    # Try to load from DB first
    if db is not None:
        try:
            doc = await db.user_settings.find_one({"key": "enabled_pairs"})
            if doc and "value" in doc:
                _user_enabled_pairs = doc["value"]
        except Exception:
            pass

    return {"enabled_pairs": _user_enabled_pairs}


@router.post("/pairs")
async def save_enabled_pairs(
    body: Dict[str, Any],
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database)
):
    """Save user-enabled trading pairs."""
    global _user_enabled_pairs

    pairs = body.get("enabled_pairs", [])
    if not isinstance(pairs, list) or len(pairs) > 50:
        raise HTTPException(status_code=400, detail="enabled_pairs must be a list with max 50 items")
    pairs = [str(p)[:20] for p in pairs if isinstance(p, str)]
    _user_enabled_pairs = pairs

    # Persist to DB
    if db is not None:
        try:
            await db.user_settings.update_one(
                {"key": "enabled_pairs"},
                {"$set": {"key": "enabled_pairs", "value": pairs}},
                upsert=True
            )
        except Exception as e:
            logger.error(f"Error saving pairs to DB: {e}")

    return {"success": True, "enabled_pairs": pairs}


# ================================================================
# Test trade endpoint
# ================================================================

@router.get("/ftmo-status")
async def get_ftmo_status(engine: LiveTradingEngine = Depends(get_live_trading_engine)):
    """Limits of the configured FTMO account, and where the account stands against them."""
    return {
        "rules": asdict(engine.risk_manager.rules),
        "status": await engine.risk_manager.check_drawdown_limits(),
    }


@router.post("/test-trade")
async def execute_test_trade(
    body: Dict[str, Any],
    engine: LiveTradingEngine = Depends(get_live_trading_engine)
):
    """
    Execute a test trade (small lot) to verify MT5 connectivity.
    Used by Settings.jsx.
    """
    symbol = body.get("symbol", "EURUSD")
    # This route skips the risk manager, and 1 lot with a 2% stop can lose 20% of the account.
    volume = 0.01
    order_type = body.get("order_type", "BUY")
    if order_type not in ("BUY", "SELL"):
        raise HTTPException(status_code=400, detail=f"Invalid order_type: {order_type}. Must be BUY or SELL")
    sl_percent = float(body.get("sl_percent", 2.0))
    tp_percent = float(body.get("tp_percent", 3.0))
    if not (0 < sl_percent <= 5 and 0 < tp_percent <= 10):
        raise HTTPException(status_code=400, detail="sl_percent must be in (0, 5] and tp_percent in (0, 10]")

    try:
        mt5 = engine.mt5_conn
        if not mt5.is_connected:
            return {"success": False, "error": "MT5 not connected"}

        # Get current price
        if mt5.is_bridge_mode:
            tick = await mt5.mt5.symbol_info_tick(symbol)
        else:
            tick = mt5.mt5.symbol_info_tick(symbol)

        if tick is None:
            return {"success": False, "error": f"Cannot get price for {symbol}"}

        price = getattr(tick, "ask", None) or tick.get("ask", 0) if isinstance(tick, dict) else tick.ask
        bid = getattr(tick, "bid", None) or tick.get("bid", 0) if isinstance(tick, dict) else tick.bid

        entry_price = price if order_type == "BUY" else bid
        pip_value = 0.01 if "JPY" in symbol or "XAU" in symbol else 0.0001

        sl_distance = entry_price * (sl_percent / 100)
        tp_distance = entry_price * (tp_percent / 100)

        if order_type == "BUY":
            sl_price = round(entry_price - sl_distance, 5)
            tp_price = round(entry_price + tp_distance, 5)
        else:
            sl_price = round(entry_price + sl_distance, 5)
            tp_price = round(entry_price - tp_distance, 5)

        # Execute via order executor
        from utils.constants import OrderType as OT
        action = OT.BUY if order_type == "BUY" else OT.SELL

        # A click sends one order, on a demo account only: the bridge refuses to arm anything else.
        if not await engine._set_order_arming(True):
            return {"success": False, "error": engine._last_status_message or "DRY_RUN=true: orders not armed"}
        try:
            result = await engine.order_executor.execute_order(
                symbol=symbol,
                action=action,
                volume=volume,
                price=entry_price,
                sl=sl_price,
                tp=tp_price,
                comment="TEST_TRADE"
            )
        finally:
            if not engine.is_running:
                await engine._set_order_arming(False)

        if result.get("success"):
            return {
                "success": True,
                "message": f"Test {order_type} {volume} lot {symbol} executed",
                "ticket": result.get("ticket", 0),
                "deal": result.get("deal", result.get("ticket", 0)),
                "entry_price": entry_price,
                "sl_price": sl_price,
                "tp_price": tp_price,
            }
        else:
            return {"success": False, "error": result.get("error", "Order execution failed")}

    except Exception as e:
        logger.error(f"Test trade error: {e}")
        return {"success": False, "error": str(e)}


@router.get("/test-trade/status")
async def get_test_trade_status(
    engine: LiveTradingEngine = Depends(get_live_trading_engine)
):
    """Return trading mode (MOCK / REAL / REAL_BRIDGE)."""
    mt5 = engine.mt5_conn
    if not mt5.is_connected:
        mode = "UNKNOWN"
    elif mt5.is_bridge_mode:
        mode = "REAL_BRIDGE"
    elif hasattr(mt5, "_mt5_module") and "mock" in str(type(mt5._mt5_module)).lower():
        mode = "MOCK"
    else:
        mode = "REAL"

    return {"mode": mode, "loading": False}


# ================================================================
# Candles endpoint for TradingChart
# ================================================================

def _vwap_series(candles):
    """VWAP of the broker day on typical price, weighted by tick volume, with its standard deviation."""
    values, stds = [], []
    day = None
    price_vol = vol_sum = price2_vol = 0.0
    for c in candles:
        if c["time"] // 86400 != day:
            day = c["time"] // 86400
            price_vol = vol_sum = price2_vol = 0.0
        typical = (c["high"] + c["low"] + c["close"]) / 3
        vol = float(c.get("tick_volume") or 1)
        price_vol += typical * vol
        price2_vol += typical * typical * vol
        vol_sum += vol
        vwap = price_vol / vol_sum
        values.append(vwap)
        stds.append(max(price2_vol / vol_sum - vwap * vwap, 0.0) ** 0.5)
    return values, stds


def _volume_profile(candles, bins=24):
    """POC, VAH and VAL from tick volume spread evenly over the price range of each bar."""
    if not candles:
        return {"poc": None, "vah": None, "val": None}
    low = min(c["low"] for c in candles)
    high = max(c["high"] for c in candles)
    if high <= low:
        return {"poc": low, "vah": low, "val": low}
    width = (high - low) / bins
    volume = [0.0] * bins
    for c in candles:
        first = min(int((c["low"] - low) / width), bins - 1)
        last = min(int((c["high"] - low) / width), bins - 1)
        share = float(c.get("tick_volume") or 1) / (last - first + 1)
        for i in range(first, last + 1):
            volume[i] += share
    poc = max(range(bins), key=volume.__getitem__)
    lo, hi = poc, poc
    covered = volume[poc]
    target = sum(volume) * 0.70
    while covered < target:
        below = volume[lo - 1] if lo > 0 else -1.0
        above = volume[hi + 1] if hi < bins - 1 else -1.0
        if above >= below:
            hi += 1
            covered += above
        else:
            lo -= 1
            covered += below
    return {"poc": low + (poc + 0.5) * width, "vah": low + (hi + 1) * width, "val": low + lo * width}


@router.get("/candles/{symbol}")
async def get_candles(
    symbol: str,
    timeframe: str = "M15",
    bars: int = 1000,
    engine: LiveTradingEngine = Depends(get_live_trading_engine)
):
    """
    Return OHLC candles + indicator zones for TradingChart.jsx.
    """
    bars = min(max(1, bars), 5000)
    try:
        mt5 = engine.mt5_conn

        if not mt5.is_connected or mt5.mt5 is None:
            return {
                "success": False,
                "candles": [],
                "error": f"MT5 not connected (type={mt5.connection_type}). Ensure MT5 terminal is running with the bridge service."
            }

        # Map timeframe string to MT5 int
        tf_map = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 16385, "H4": 16388, "D1": 16408}
        tf_int = tf_map.get(timeframe, 15)

        if mt5.is_bridge_mode:
            rates = await mt5.mt5.copy_rates_from_pos(symbol, tf_int, 0, bars)
        else:
            rates = mt5.mt5.copy_rates_from_pos(symbol, tf_int, 0, bars)

        if rates is None or len(rates) == 0:
            return {"success": False, "candles": [], "error": f"No data for {symbol} {timeframe}"}

        import pandas as pd
        from datetime import datetime as dt

        candles = []
        closes = []
        for r in rates:
            # Handle both dict and numpy structured array
            if isinstance(r, dict):
                t, o, h, lo, c = r["time"], r["open"], r["high"], r["low"], r["close"]
                tv = r.get("tick_volume", 0) or 0
            else:
                # numpy structured array or tuple
                try:
                    t = int(r["time"]) if hasattr(r, "__getitem__") else int(r[0])
                    o = float(r["open"]) if hasattr(r, "__getitem__") else float(r[1])
                    h = float(r["high"]) if hasattr(r, "__getitem__") else float(r[2])
                    lo = float(r["low"]) if hasattr(r, "__getitem__") else float(r[3])
                    c = float(r["close"]) if hasattr(r, "__getitem__") else float(r[4])
                    # tick_volume is index 5 in MT5 rates array
                    try:
                        tv = int(r["tick_volume"]) if hasattr(r, "__getitem__") else int(r[5])
                    except (KeyError, IndexError):
                        tv = 0
                except (KeyError, IndexError):
                    t, o, h, lo, c = int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4])
                    tv = 0
            # Ensure all values are JSON-serializable native Python types
            t = int(t)
            o = float(o)
            h = float(h)
            lo = float(lo)
            c = float(c)
            tv = int(tv)
            closes.append(c)
            candles.append({"time": t, "open": o, "high": h, "low": lo, "close": c, "tick_volume": tv})

        # Simple MAs
        closes_s = pd.Series(closes)
        ma_fast = closes_s.rolling(9).mean()
        ma_slow = closes_s.rolling(21).mean()
        for i, candle in enumerate(candles):
            candle["ma_fast"] = round(ma_fast.iloc[i], 5) if pd.notna(ma_fast.iloc[i]) else None
            candle["ma_slow"] = round(ma_slow.iloc[i], 5) if pd.notna(ma_slow.iloc[i]) else None

        # ATR (Average True Range) — volatility indicator
        try:
            # The strategies' ATR and MT5's own: simple mean of the true range (indicators.atr is Wilder's, so the chart
            # showed another ATR than the one the bot sizes its stops with). The replay chart below already does this.
            _c = pd.DataFrame(candles)
            _tr = pd.concat([_c["high"] - _c["low"], (_c["high"] - _c["close"].shift()).abs(),
                             (_c["low"] - _c["close"].shift()).abs()], axis=1).max(axis=1)
            atr_values = [round(float(v), 6) if pd.notna(v) else None for v in _tr.rolling(14).mean()]
        except Exception as e:
            logger.warning(f"ATR calculation failed: {e}")
            atr_values = [None] * len(candles)

        # Premium / Discount Zones (Fibonacci)
        try:
            from indicators.premium_discount import calculate_premium_discount
            premium_discount = calculate_premium_discount(candles, lookback=50)
        except Exception as e:
            logger.warning(f"Premium/Discount calculation failed: {e}")
            premium_discount = None

        # ===================================
        #  SMC/ICT INDICATOR CALCULATIONS
        # ===================================
        
        # Helper function to detect Fair Value Gaps (FVG)
        def detect_fvg(rates_data):
            """
            Detect Fair Value Gaps (FVG) according to ICT methodology.
            
            FVG Bullish: 3-candle pattern where candle 1's HIGH < candle 3's LOW
            - Creates an imbalance/gap that price may return to fill
            - The gap is between candle_1 high and candle_3 low
            
            FVG Bearish: 3-candle pattern where candle 1's LOW > candle 3's HIGH
            - Creates downward imbalance
            - The gap is between candle_3 high and candle_1 low
            """
            fvg_bullish = []
            fvg_bearish = []
            
            # Get the last candle time for extending zones to present
            last_time = int(rates_data[-1]["time"]) if len(rates_data) > 0 else 0
            
            # Need at least 3 candles for FVG detection
            if len(rates_data) < 3:
                return fvg_bullish, fvg_bearish
            
            # Calculate minimum gap size (e.g., 0.05% of price to filter noise)
            avg_price = sum(c["close"] for c in rates_data[-50:]) / min(50, len(rates_data))
            min_gap_size = avg_price * 0.0002  # 0.02% minimum gap (~2 pips for EURUSD)
            
            for i in range(2, len(rates_data)):
                candle_1 = rates_data[i-2]  # First candle
                candle_2 = rates_data[i-1]  # Middle candle
                candle_3 = rates_data[i]    # Third candle
                
                # BULLISH FVG: Gap between candle_1 HIGH and candle_3 LOW
                # This means price gapped UP, leaving an inefficiency below
                if candle_1["high"] < candle_3["low"]:
                    gap_size = candle_3["low"] - candle_1["high"]
                    
                    # Filter out tiny gaps (noise)
                    if gap_size >= min_gap_size:
                        gap_upper = float(candle_3["low"])
                        gap_lower = float(candle_1["high"])
                        
                        # Check if gap has been filled by subsequent price action
                        filled = False
                        fill_time = last_time
                        for j in range(i+1, len(rates_data)):
                            # Gap is filled if price trades back into the gap zone
                            if rates_data[j]["low"] <= gap_lower:
                                filled = True
                                fill_time = int(rates_data[j]["time"])
                                break
                        
                        fvg_bullish.append({
                            "start_time": int(candle_1["time"]),
                            "end_time": fill_time,
                            "upper": gap_upper,
                            "lower": gap_lower,
                            "index": i,
                            "filled": filled,
                            "size": gap_size
                        })
                
                # BEARISH FVG: Gap between candle_3 HIGH and candle_1 LOW  
                # This means price gapped DOWN, leaving an inefficiency above
                if candle_1["low"] > candle_3["high"]:
                    gap_size = candle_1["low"] - candle_3["high"]
                    
                    # Filter out tiny gaps (noise)
                    if gap_size >= min_gap_size:
                        gap_upper = float(candle_1["low"])
                        gap_lower = float(candle_3["high"])
                        
                        # Check if gap has been filled
                        filled = False
                        fill_time = last_time
                        for j in range(i+1, len(rates_data)):
                            # Gap is filled if price trades back into the gap zone
                            if rates_data[j]["high"] >= gap_upper:
                                filled = True
                                fill_time = int(rates_data[j]["time"])
                                break
                        
                        fvg_bearish.append({
                            "start_time": int(candle_1["time"]),
                            "end_time": fill_time,
                            "upper": gap_upper,
                            "lower": gap_lower,
                            "index": i,
                            "filled": filled,
                            "size": gap_size
                        })
            
            # Only keep UNFILLED FVGs (filled = price already returned to fill the gap)
            fvg_bullish_unfilled = [f for f in fvg_bullish if not f["filled"]]
            fvg_bearish_unfilled = [f for f in fvg_bearish if not f["filled"]]
            
            fvg_bullish_sorted = sorted(fvg_bullish_unfilled, key=lambda x: x["index"], reverse=True)
            fvg_bearish_sorted = sorted(fvg_bearish_unfilled, key=lambda x: x["index"], reverse=True)
            
            return fvg_bullish_sorted[:10], fvg_bearish_sorted[:10]
        
        # ============================================================
        #  LuxAlgo-style Order Block Detector (replaces old inline OB)
        # ============================================================
        from order_block_detector import OrderBlockDetector
        ob_detector = OrderBlockDetector(
            swing_lookback=5,
            volume_pivot_length=10,
            use_candle_body=False,        # Full Candle Range (like LuxAlgo default)
            mitigation_method="wick",     # OB mitigated when wick touches zone edge
            max_bullish_obs=5,
            max_bearish_obs=5,
        )

        def detect_order_blocks(rates_data):
            """LuxAlgo-style OB detection with swing points + volume + mitigation."""
            bullish_obs, bearish_obs = ob_detector.get_active_orderblocks(rates_data)
            return ob_detector.to_chart_format(rates_data, bullish_obs, bearish_obs)
        
        # =======================================================================
        # EQH / EQL / SWEEP DETECTION — Full SMC/ICT methodology rewrite
        # =======================================================================
        
        def detect_eqh_eql_and_sweeps(rates_data, swing_lookback=3, eq_tolerance_pct=0.0015):
            """
            Detect Equal Highs, Equal Lows, and Liquidity Sweeps.
            
            Only returns VALID (still relevant) levels:
            - EQH/EQL must be near the current price (within price_proximity_pct)
            - EQH/EQL must be recent (formed within last recency_candles)
            - Swept EQH/EQL are removed and become sweep events
            - Only EQH/EQL sweeps are shown (not isolated swing sweeps = too noisy)
            - Only recent sweeps are shown (within last recent_sweep_candles)
            
            Returns: (eqh_zones, eql_zones, sweep_events)
            """
            n = len(rates_data)
            if n < swing_lookback * 2 + 1:
                return [], [], []
            
            current_price = float(rates_data[-1]["close"])
            
            # Validity filters — adjust for the asset
            price_proximity_pct = 0.015   # EQH/EQL must be within 1.5% of current price
            recency_min_index = max(0, n - 350)  # Only consider swings from last 350 candles
            recent_sweep_min_index = max(0, n - 150)  # Only show sweeps from last 150 candles
            
            # ──────────────────────────────────────────────
            # STEP 1: Detect swing highs and swing lows (strict)
            # ──────────────────────────────────────────────
            swing_highs = []
            swing_lows = []
            
            for i in range(swing_lookback, n - swing_lookback):
                c = rates_data[i]
                c_high = float(c["high"])
                c_low = float(c["low"])
                
                is_swing_high = True
                for offset in range(1, swing_lookback + 1):
                    if float(rates_data[i - offset]["high"]) >= c_high:
                        is_swing_high = False
                        break
                    if float(rates_data[i + offset]["high"]) >= c_high:
                        is_swing_high = False
                        break
                
                if is_swing_high:
                    swing_highs.append({
                        "price": c_high, "index": i, "time": int(c["time"])
                    })
                
                is_swing_low = True
                for offset in range(1, swing_lookback + 1):
                    if float(rates_data[i - offset]["low"]) <= c_low:
                        is_swing_low = False
                        break
                    if float(rates_data[i + offset]["low"]) <= c_low:
                        is_swing_low = False
                        break
                
                if is_swing_low:
                    swing_lows.append({
                        "price": c_low, "index": i, "time": int(c["time"])
                    })
            
            # ──────────────────────────────────────────────
            # STEP 2: Group swing highs/lows into Equal levels
            # Only group swings from the recent portion of data
            # ──────────────────────────────────────────────
            
            def group_equal_levels(swing_points, tolerance_pct):
                if len(swing_points) < 2:
                    return []
                
                used = set()
                groups = []
                
                for i in range(len(swing_points)):
                    if i in used:
                        continue
                    
                    cluster = [swing_points[i]]
                    used.add(i)
                    ref_price = swing_points[i]["price"]
                    
                    for j in range(i + 1, len(swing_points)):
                        if j in used:
                            continue
                        price_diff_pct = abs(swing_points[j]["price"] - ref_price) / ref_price
                        if price_diff_pct <= tolerance_pct:
                            cluster.append(swing_points[j])
                            used.add(j)
                    
                    if len(cluster) >= 2:
                        groups.append(cluster)
                
                return groups
            
            # Only use recent swing points for EQH/EQL grouping
            recent_highs = [sh for sh in swing_highs if sh["index"] >= recency_min_index]
            recent_lows = [sl for sl in swing_lows if sl["index"] >= recency_min_index]
            
            eqh_groups = group_equal_levels(recent_highs, eq_tolerance_pct)
            eql_groups = group_equal_levels(recent_lows, eq_tolerance_pct)
            
            # ──────────────────────────────────────────────
            # STEP 3: For each group, check swept status + proximity to current price
            # ──────────────────────────────────────────────
            
            eqh_zones = []
            eql_zones = []
            sweep_events = []
            
            # Process EQH groups
            for group in eqh_groups:
                avg_price = sum(p["price"] for p in group) / len(group)
                max_price = max(p["price"] for p in group)
                start_time = min(p["time"] for p in group)
                end_time = max(p["time"] for p in group)
                last_index = max(p["index"] for p in group)
                touch_count = len(group)
                level_price = max_price
                
                # FILTER: level must be near current price
                if abs(level_price - current_price) / current_price > price_proximity_pct:
                    continue
                
                # Check for sweep
                swept = False
                
                for j in range(last_index + 1, n):
                    c = rates_data[j]
                    c_high = float(c["high"])
                    c_close = float(c["close"])
                    c_open = float(c["open"])
                    body_top = max(c_close, c_open)
                    
                    if c_high > level_price:
                        if body_top < level_price:
                            # TYPE A: Wick sweep
                            # Only record if sweep is recent enough to show
                            if j >= recent_sweep_min_index:
                                sweep_events.append({
                                    "time": int(c["time"]),
                                    "price": round(level_price, 6),
                                    "sweep_extreme": round(c_high, 6),
                                    "direction": "bearish",
                                    "type": "A",
                                    "source": "eqh",
                                    "touches": touch_count,
                                    "level_start_time": start_time,
                                    "level_end_time": end_time,
                                })
                            swept = True
                            break
                        else:
                            # TYPE B check: close broke above, look for reversal retest
                            for k in range(j + 1, min(j + 6, n)):
                                ck = rates_data[k]
                                ck_low = float(ck["low"])
                                ck_close = float(ck["close"])
                                if ck_low <= level_price and ck_close < level_price:
                                    if j >= recent_sweep_min_index:
                                        sweep_events.append({
                                            "time": int(c["time"]),
                                            "price": round(level_price, 6),
                                            "sweep_extreme": round(c_high, 6),
                                            "direction": "bearish",
                                            "type": "B",
                                            "source": "eqh",
                                            "touches": touch_count,
                                            "level_start_time": start_time,
                                            "level_end_time": end_time,
                                        })
                                    swept = True
                                    break
                            if swept:
                                break
                            # Real breakout (no retest) → level is dead, not a sweep
                            swept = True
                            break
                
                if not swept:
                    eqh_zones.append({
                        "start_time": int(start_time),
                        "end_time": int(end_time),
                        "price": round(float(avg_price), 6),
                        "level": round(float(level_price), 6),
                        "upper": round(float(level_price), 6),
                        "lower": round(float(min(p["price"] for p in group)), 6),
                        "count": touch_count,
                        "touch_times": [int(p["time"]) for p in group],
                    })
            
            # Process EQL groups
            for group in eql_groups:
                avg_price = sum(p["price"] for p in group) / len(group)
                min_price = min(p["price"] for p in group)
                start_time = min(p["time"] for p in group)
                end_time = max(p["time"] for p in group)
                last_index = max(p["index"] for p in group)
                touch_count = len(group)
                level_price = min_price
                
                # FILTER: level must be near current price
                if abs(level_price - current_price) / current_price > price_proximity_pct:
                    continue
                
                swept = False
                
                for j in range(last_index + 1, n):
                    c = rates_data[j]
                    c_low = float(c["low"])
                    c_close = float(c["close"])
                    c_open = float(c["open"])
                    body_bottom = min(c_close, c_open)
                    
                    if c_low < level_price:
                        if body_bottom > level_price:
                            # TYPE A: Wick sweep
                            if j >= recent_sweep_min_index:
                                sweep_events.append({
                                    "time": int(c["time"]),
                                    "price": round(level_price, 6),
                                    "sweep_extreme": round(c_low, 6),
                                    "direction": "bullish",
                                    "type": "A",
                                    "source": "eql",
                                    "touches": touch_count,
                                    "level_start_time": start_time,
                                    "level_end_time": end_time,
                                })
                            swept = True
                            break
                        else:
                            for k in range(j + 1, min(j + 6, n)):
                                ck = rates_data[k]
                                ck_high = float(ck["high"])
                                ck_close = float(ck["close"])
                                if ck_high >= level_price and ck_close > level_price:
                                    if j >= recent_sweep_min_index:
                                        sweep_events.append({
                                            "time": int(c["time"]),
                                            "price": round(level_price, 6),
                                            "sweep_extreme": round(c_low, 6),
                                            "direction": "bullish",
                                            "type": "B",
                                            "source": "eql",
                                            "touches": touch_count,
                                            "level_start_time": start_time,
                                            "level_end_time": end_time,
                                        })
                                    swept = True
                                    break
                            if swept:
                                break
                            swept = True
                            break
                
                if not swept:
                    eql_zones.append({
                        "start_time": int(start_time),
                        "end_time": int(end_time),
                        "price": round(float(avg_price), 6),
                        "level": round(float(level_price), 6),
                        "upper": round(float(max(p["price"] for p in group)), 6),
                        "lower": round(float(level_price), 6),
                        "count": touch_count,
                        "touch_times": [int(p["time"]) for p in group],
                    })
            
            # ──────────────────────────────────────────────
            # STEP 4: Filter and limit — only EQH/EQL sweeps (no isolated swing noise)
            # ──────────────────────────────────────────────
            
            # Remove sweep duplicates too close in price
            sweep_events.sort(key=lambda x: x["time"])
            filtered_sweeps = []
            for ev in sweep_events:
                is_dup = False
                for existing in filtered_sweeps:
                    price_diff = abs(ev["price"] - existing["price"]) / max(existing["price"], 0.0001)
                    if price_diff < 0.0008 and ev["direction"] == existing["direction"]:
                        is_dup = True
                        break
                if not is_dup:
                    filtered_sweeps.append(ev)
            
            # Only keep the most recent and relevant
            filtered_sweeps = filtered_sweeps[-8:]
            
            # Limit EQH/EQL to the 3 most recent per type
            eqh_zones = eqh_zones[-3:]
            eql_zones = eql_zones[-3:]
            
            return eqh_zones, eql_zones, filtered_sweeps
        
        # Calculate all SMC/ICT zones
        fvg_bullish_zones, fvg_bearish_zones = detect_fvg(candles)
        ob_bullish_zones, ob_bearish_zones = detect_order_blocks(candles)
        eqh_zones, eql_zones, sweep_events = detect_eqh_eql_and_sweeps(candles)

        # ===== ATR, MA, VWAP, Bollinger Bands, Volume Profile (for strategy-specific chart elements) =====
        import statistics as _stats
        atr_values = []
        ma_fast_values = []
        ma_slow_values = []
        bb_upper = []
        bb_lower = []
        bb_basis = []
        for i in range(len(candles)):
            hi, lo, cl = candles[i]["high"], candles[i]["low"], candles[i]["close"]
            tr = max(hi - lo, abs(hi - candles[i - 1]["close"]) if i > 0 else 0, abs(lo - candles[i - 1]["close"]) if i > 0 else 0)
            if i < 13:
                atr_values.append(None)
            else:
                window_trs = [max(candles[j]["high"] - candles[j]["low"], abs(candles[j]["high"] - candles[j - 1]["close"]) if j > 0 else 0, abs(candles[j]["low"] - candles[j - 1]["close"]) if j > 0 else 0) for j in range(max(0, i - 13), i + 1)]
                atr_values.append(sum(window_trs) / len(window_trs))

            if i < 19:
                ma_fast_values.append(None)
            else:
                ma_fast_values.append(sum(candles[j]["close"] for j in range(i - 19, i + 1)) / 20)
            if i < 49:
                ma_slow_values.append(None)
            else:
                ma_slow_values.append(sum(candles[j]["close"] for j in range(i - 49, i + 1)) / 50)

            if i < 19:
                bb_basis.append(None)
                bb_upper.append(None)
                bb_lower.append(None)
            else:
                window_close = [candles[j]["close"] for j in range(i - 19, i + 1)]
                mean = sum(window_close) / len(window_close)
                std = _stats.pstdev(window_close) if len(window_close) > 1 else 0
                bb_basis.append(mean)
                bb_upper.append(mean + 2 * std)
                bb_lower.append(mean - 2 * std)

            candles[i]["atr"] = atr_values[-1]
            candles[i]["ma_fast"] = ma_fast_values[-1]
            candles[i]["ma_slow"] = ma_slow_values[-1]

        vwap_values, vwap_std = _vwap_series(candles)
        for candle, vwap in zip(candles, vwap_values):
            candle["vwap"] = vwap
        vp_data = _volume_profile(candles[-100:])

        # ===== BOS/CHoCH Detection as Events (like TradingView) =====
        bos_events = []
        choch_events = []
        liquidity_bullish = None
        liquidity_bearish = None
        
        if len(candles) > 20:
            # Step 1: Find swing highs and swing lows (5-bar pivot for BOS/CHoCH)
            swing_highs = []
            swing_lows = []
            
            for i in range(2, len(candles) - 2):
                c = candles[i]
                if (float(c["high"]) >= float(candles[i-1]["high"]) and 
                    float(c["high"]) >= float(candles[i-2]["high"]) and
                    float(c["high"]) >= float(candles[i+1]["high"]) and 
                    float(c["high"]) >= float(candles[i+2]["high"])):
                    swing_highs.append({"price": float(c["high"]), "index": i, "time": int(c["time"])})
                
                if (float(c["low"]) <= float(candles[i-1]["low"]) and 
                    float(c["low"]) <= float(candles[i-2]["low"]) and
                    float(c["low"]) <= float(candles[i+1]["low"]) and 
                    float(c["low"]) <= float(candles[i+2]["low"])):
                    swing_lows.append({"price": float(c["low"]), "index": i, "time": int(c["time"])})
            
            # Step 2: Detect BOS/CHoCH events for swing HIGH breaks
            for idx in range(len(swing_highs)):
                sh = swing_highs[idx]
                break_candle_idx = None
                for j in range(sh["index"] + 1, len(candles)):
                    if float(candles[j]["close"]) > sh["price"]:
                        break_candle_idx = j
                        break
                
                if break_candle_idx is None:
                    continue
                
                if idx > 0:
                    prev_sh = swing_highs[idx - 1]
                    if sh["price"] > prev_sh["price"]:
                        bos_events.append({
                            "time": int(candles[break_candle_idx]["time"]),
                            "price": float(sh["price"]),
                            "start_time": int(sh["time"]),
                            "direction": "bullish"
                        })
                    else:
                        choch_events.append({
                            "time": int(candles[break_candle_idx]["time"]),
                            "price": float(sh["price"]),
                            "start_time": int(sh["time"]),
                            "direction": "bullish"
                        })
                else:
                    bos_events.append({
                        "time": int(candles[break_candle_idx]["time"]),
                        "price": float(sh["price"]),
                        "start_time": int(sh["time"]),
                        "direction": "bullish"
                    })
            
            # Step 3: Detect BOS/CHoCH events for swing LOW breaks
            for idx in range(len(swing_lows)):
                sl = swing_lows[idx]
                break_candle_idx = None
                for j in range(sl["index"] + 1, len(candles)):
                    if float(candles[j]["close"]) < sl["price"]:
                        break_candle_idx = j
                        break
                
                if break_candle_idx is None:
                    continue
                
                if idx > 0:
                    prev_sl = swing_lows[idx - 1]
                    if sl["price"] < prev_sl["price"]:
                        bos_events.append({
                            "time": int(candles[break_candle_idx]["time"]),
                            "price": float(sl["price"]),
                            "start_time": int(sl["time"]),
                            "direction": "bearish"
                        })
                    else:
                        choch_events.append({
                            "time": int(candles[break_candle_idx]["time"]),
                            "price": float(sl["price"]),
                            "start_time": int(sl["time"]),
                            "direction": "bearish"
                        })
                else:
                    bos_events.append({
                        "time": int(candles[break_candle_idx]["time"]),
                        "price": float(sl["price"]),
                        "start_time": int(sl["time"]),
                        "direction": "bearish"
                    })
            
            # Liquidity levels: highest unswept swing high / lowest unswept swing low
            if swing_highs:
                unswept_highs = []
                for sh in swing_highs:
                    swept = False
                    for j in range(sh["index"] + 1, len(candles)):
                        if float(candles[j]["high"]) > sh["price"]:
                            swept = True
                            break
                    if not swept:
                        unswept_highs.append(sh["price"])
                if unswept_highs:
                    liquidity_bearish = float(max(unswept_highs))
            
            if swing_lows:
                unswept_lows = []
                for sl in swing_lows:
                    swept = False
                    for j in range(sl["index"] + 1, len(candles)):
                        if float(candles[j]["low"]) < sl["price"]:
                            swept = True
                            break
                    if not swept:
                        unswept_lows.append(sl["price"])
                if unswept_lows:
                    liquidity_bullish = float(min(unswept_lows))
        
        # Filter out BOS/CHoCH events that are too close in price
        # (e.g., 2 BOS at 5 pips apart = noise, keep only significant breaks)
        def filter_close_events(events, min_price_pct=0.001):
            """Remove events too close in price (within ~0.1% ≈ 10-12 pips for EURUSD)"""
            if len(events) < 2:
                return events
            sorted_events = sorted(events, key=lambda x: x["time"])
            filtered = [sorted_events[0]]
            for event in sorted_events[1:]:
                too_close = False
                for existing in filtered:
                    price_diff = abs(event["price"] - existing["price"]) / max(existing["price"], 0.0001)
                    if price_diff < min_price_pct:
                        # Keep the one with longer line (more significant)
                        too_close = True
                        break
                if not too_close:
                    filtered.append(event)
            return filtered
        
        bos_events = filter_close_events(bos_events)[-8:]
        choch_events = filter_close_events(choch_events)[-4:]
        
        # Return all data including SMC/ICT zones
        return {
            "success": True,
            "candles": candles,
            "atr_values": atr_values,
            "ma_fast_values": ma_fast_values,
            "ma_slow_values": ma_slow_values,
            "premium_discount": premium_discount,
            "fvg_bullish_zones": fvg_bullish_zones,
            "fvg_bearish_zones": fvg_bearish_zones,
            "ob_bullish_zones": ob_bullish_zones,
            "ob_bearish_zones": ob_bearish_zones,
            "eqh_zones": eqh_zones,
            "eql_zones": eql_zones,
            "indicators_snapshot": {
                "bos_events": bos_events,
                "choch_events": choch_events,
                "liquidity_bullish": liquidity_bullish,
                "liquidity_bearish": liquidity_bearish,
                "sweep_events": sweep_events,
            },
            "vwap_values": vwap_values,
            "vwap_std": vwap_std,
            "bb_upper": bb_upper,
            "bb_lower": bb_lower,
            "bb_basis": bb_basis,
            "volume_profile": vp_data,
        }

    except Exception as e:
        logger.error(f"Error getting candles for {symbol}: {e}")
        return {"success": False, "candles": [], "error": str(e)}


# ================================================================
# Telegram sharing
# ================================================================

@router.post("/signal-logs/send-telegram")
async def send_signal_to_telegram(body: Dict[str, Any]):
    """
    Send a signal log + chart screenshot to the configured Telegram channel.
    Uses sendPhoto if chart image is provided, otherwise sendMessage.
    """
    import base64
    import io
    import aiohttp

    if not settings.telegram_notifications_enabled:
        return {"success": False, "error": "Telegram is not configured"}

    try:
        symbol = body.get("symbol", "?")
        signal = body.get("signal", "?")
        strategy = body.get("strategy_name", "?")
        # Normalize price/SL/TP fields across pipelines.
        # Frontend may send either *_price or non-suffixed keys.
        price = body.get("current_price", 0)

        sl = body.get("stop_loss_price")
        if sl is None:
            sl = body.get("stop_loss")

        tp = body.get("take_profit_price")
        if tp is None:
            tp = body.get("take_profit")

        rr = body.get("rr_ratio")
        if rr is None:
            rr = body.get("rr")

        timeframe = body.get("timeframe", "?")
        chart_image_b64 = body.get("chart_image_base64")

        # Build formatted signal text
        signal_emoji = "🟢" if signal == "BUY" else "🔴" if signal == "SELL" else "⏸️"
        
        text_lines = [
            f"{signal_emoji} <b>{signal} {symbol}</b>",
            f"",
            f"📊 <b>Strategy:</b> {strategy}",
            f"⏱ <b>Timeframe:</b> {timeframe}",
            f"💰 <b>Price:</b> {price}",
        ]
        
        if sl:
            text_lines.append(f"🛑 <b>Stop Loss:</b> {sl}")
        if tp:
            text_lines.append(f"🎯 <b>Take Profit:</b> {tp}")
        if rr:
            text_lines.append(f"⚖️ <b>Risk/Reward:</b> 1:{rr:.1f}")
        
        text_lines.append(f"")
        text_lines.append(f"🕐 {body.get('timestamp', '')}")
        
        text = "\n".join(text_lines)

        async with aiohttp.ClientSession() as session:
            # If we have a chart screenshot, send it as a photo with caption
            if chart_image_b64:
                try:
                    image_bytes = base64.b64decode(chart_image_b64)
                    
                    # Use sendPhoto with multipart form data
                    url = f"{settings.telegram_api_base}/sendPhoto"

                    form_data = aiohttp.FormData()
                    form_data.add_field('chat_id', settings.telegram_chat_id)
                    form_data.add_field('caption', text)
                    form_data.add_field('parse_mode', 'HTML')
                    form_data.add_field(
                        'photo',
                        io.BytesIO(image_bytes),
                        filename=f'{symbol}_{signal}_{timeframe}.png',
                        content_type='image/png'
                    )
                    
                    resp = await session.post(url, data=form_data)
                    result = await resp.json()
                    
                    if result.get("ok"):
                        logger.info(f"✅ Chart + signal sent to Telegram for {symbol}")
                        return {"success": True, "message": f"📸 Chart + signal sent to Telegram!"}
                    else:
                        logger.warning(f"⚠️ Telegram sendPhoto failed: {result}")
                        # Fall back to text-only
                except Exception as photo_err:
                    logger.warning(f"⚠️ Failed to send photo, falling back to text: {photo_err}")
            
            # Fallback: send text-only message
            url = f"{settings.telegram_api_base}/sendMessage"
            resp = await session.post(url, json={"chat_id": settings.telegram_chat_id, "text": text, "parse_mode": "HTML"})
            result = await resp.json()
            
            if result.get("ok"):
                return {"success": True, "message": "📱 Signal sent to Telegram (text only)"}
            else:
                logger.error(f"Telegram error: {result}")
                return {"success": False, "error": f"Telegram API error: {result.get('description', 'Unknown')}"}

    except Exception as e:
        logger.error(f"Telegram send error: {e}")
        return {"success": False, "error": str(e)}


# ================================================================
# NanoGPT AI Analysis — Telegram Confirmation Flow
# ================================================================

# In-memory store: pending analysis requests awaiting Telegram confirmation.
# Key = session_id (uuid), Value = { trade_context, timeframes, pending_since }
_pending_nano_requests: Dict[str, Dict[str, Any]] = {}


@router.post("/nano-confirm")
async def nano_confirm_request(body: Dict[str, Any]):
    """
    Called by frontend when user clicks 'AI Analysis'.
    Sends a YES/NO confirmation message to Telegram.
    Stores the request in-memory so the Telegram bot can look it up on callback.

    Returns { success, pending_id, message }.
    """
    import uuid
    import time as time_module

    if not settings.telegram_notifications_enabled:
        return {"success": False, "error": "Telegram is not configured"}

    try:
        symbol = body.get("symbol", "?")
        signal = body.get("signal", "?")
        strategy = body.get("strategy_name", "?")
        entry_price = body.get("entry_price")
        if entry_price is None:
            entry_price = body.get("current_price", 0)

        sl = body.get("stop_loss_price")
        if sl is None:
            sl = body.get("stop_loss")

        tp = body.get("take_profit_price")
        if tp is None:
            tp = body.get("take_profit")

        rr = body.get("rr_ratio")
        if rr is None:
            rr = body.get("rr")
        timeframes = body.get("timeframes", [body.get("timeframe", "M15")])
        reason = body.get("reason", "")
        reasons = body.get("reasons") or []

        # Generate unique session ID
        pending_id = str(uuid.uuid4())[:8]
        _pending_nano_requests[pending_id] = {
            "symbol": symbol,
            "signal": signal,
            "strategy": strategy,
            "entry_price": entry_price,
            "sl": sl,
            "tp": tp,
            "rr": rr,
            "timeframes": timeframes,
            "reason": reason,
            "reasons": reasons,
            "pending_since": time_module.time(),
        }

        # Build confirmation message
        signal_emoji = "🟢" if signal == "BUY" else "🔴" if signal == "SELL" else "⏸️"
        tf_list = " / ".join(timeframes)

        text_lines = [
            f"🤖 <b>Demande d'analyse IA</b>",
            f"",
            f"{signal_emoji} <b>{signal} {symbol}</b>",
            f"📊 Strategy: <b>{strategy}</b>",
            f"⏱ Timeframes: <b>{tf_list}</b>",
            f"💰 Entry: <code>{entry_price}</code>" if entry_price else None,
            f"🛑 SL: <code>{sl}</code>" if sl else None,
            f"🎯 TP: <code>{tp}</code>" if tp else None,
            f"⚖️ R:R: <b>1:{rr}</b>" if rr else None,
            f"",
            f"<b>Voulez-vous lancer l'analyse NanoGPT ?</b>",
        ]
        text_lines = [l for l in text_lines if l is not None]

        keyboard = {
            "inline_keyboard": [[
                {"text": "✅ Oui, analyser", "callback_data": f"nano_yes_{pending_id}"},
                {"text": "❌ Non", "callback_data": f"nano_no_{pending_id}"},
            ]]
        }

        async with aiohttp.ClientSession() as session:
            url = f"{settings.telegram_api_base}/sendMessage"
            resp = await session.post(url, json={
                "chat_id": settings.telegram_chat_id,
                "text": "\n".join(text_lines),
                "parse_mode": "HTML",
                "reply_markup": keyboard,
            })
            result = await resp.json()

            if not result.get("ok"):
                # Clean up pending request on failure
                _pending_nano_requests.pop(pending_id, None)
                return {
                    "success": False,
                    "error": f"Telegram error: {result.get('description', 'Unknown')}"
                }

            logger.info(f"✅ NanoGPT confirmation sent to Telegram (pending_id={pending_id})")
            return {
                "success": True,
                "pending_id": pending_id,
                "message": "Confirmation demandée sur Telegram. Cliquez Oui ou Non pour lancer l'analyse."
            }

    except Exception as e:
        logger.error(f"Nano-confirm error: {e}")
        return {"success": False, "error": str(e)}


@router.get("/nano-status/{pending_id}")
async def nano_confirmation_status(pending_id: str):
    """
    Called by frontend to check if user confirmed on Telegram.
    Returns status: "pending" | "confirmed" | "rejected" | "done" | "error" | "expired".
    "done" carries the NanoGPT report in data.report (generated by the backend,
    so no API key is ever exposed to the browser).
    """
    if pending_id not in _pending_nano_requests:
        return {"status": "unknown", "message": "Demande introuvable."}

    entry = _pending_nano_requests[pending_id]
    import time
    age = time.time() - entry.get("pending_since", 0)

    if entry.get("status") in ("confirmed", "rejected", "done", "error"):
        return {"status": entry["status"], "data": entry.get("analysis_data")}
    elif age > 300:  # 5 minutes expiry
        _pending_nano_requests.pop(pending_id, None)
        return {"status": "expired", "message": "Délai expiré (5 min)."}
    else:
        return {"status": "pending", "message": "En attente de confirmation Telegram..."}


# Expose pending requests store so telegram_bot can access it
def get_pending_nano_requests() -> Dict[str, Dict[str, Any]]:
    return _pending_nano_requests
