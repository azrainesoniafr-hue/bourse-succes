#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Paper Trading API Routes
========================
FastAPI router for paper trading operations.

Prefix: /api/paper  (registered in server.py)
"""

import asyncio
from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel, Field
from typing import Annotated, Any, Dict, List, Optional

from config.logging_config import get_logger
from database.connection import get_database
from mt5.connection_manager import get_mt5_connection, MT5ConnectionManager

logger = get_logger("paper_trading_routes")

router = APIRouter(prefix="/paper", tags=["Paper Trading"])


# ─────────────────────────────────────────────────────────────────────────────
# Pydantic models
# ─────────────────────────────────────────────────────────────────────────────

# Start creates the account it does not find: an empty id made a nameless running account.
AccountId = Annotated[str, Field(pattern=r"\S")]


class CreateAccountRequest(BaseModel):
    strategy:        str
    initial_balance: float = 10_000.0
    account_id:      Optional[AccountId] = None
    symbols:         List[str] = ["EURUSD"]
    risk_pct:        float = 0.5


class StartStrategyRequest(BaseModel):
    account_id:  AccountId
    symbols:     List[str]
    risk_pct:    float = 0.5


# ─────────────────────────────────────────────────────────────────────────────
# Dependency helpers
# ─────────────────────────────────────────────────────────────────────────────

def _get_engine():
    from paper_trading.paper_engine import paper_engine
    return paper_engine


def _get_monitor():
    from paper_trading.paper_monitor import paper_monitor
    return paper_monitor


# ─────────────────────────────────────────────────────────────────────────────
# Accounts
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/accounts")
async def list_accounts(db=Depends(get_database)):
    """List all paper trading accounts."""
    try:
        engine   = _get_engine()
        accounts = await engine.list_accounts(db)
        # concurrently: 53 accounts one after the other took 5 to 17 s while the nightly validation runs
        result   = list(await asyncio.gather(*(engine.get_account_stats(db, acc["account_id"]) for acc in accounts)))
        return {"success": True, "accounts": result}
    except Exception as e:
        logger.error(f"list_accounts error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/accounts")
async def create_account(
    body: CreateAccountRequest,
    db=Depends(get_database),
):
    """Create a new paper trading account."""
    try:
        engine  = _get_engine()
        account = await engine.create_account(
            db,
            strategy_name=body.strategy,
            initial_balance=body.initial_balance,
            account_id=body.account_id,
            symbols=body.symbols,
            risk_pct=body.risk_pct,
        )
        # Remove MongoDB _id
        account.pop("_id", None)
        return {"success": True, "account": account}
    except Exception as e:
        logger.error(f"create_account error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/accounts/{account_id}/stats")
async def get_account_stats(
    account_id: str,
    db=Depends(get_database),
):
    """Get full statistics for a paper account."""
    try:
        engine = _get_engine()
        stats  = await engine.get_account_stats(db, account_id)
        if not stats:
            raise HTTPException(status_code=404, detail="Account not found")
        return {"success": True, "stats": stats}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"get_account_stats error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/accounts/{account_id}/positions")
async def get_open_positions(
    account_id: str,
    db=Depends(get_database),
):
    """Get open paper positions for an account."""
    try:
        engine    = _get_engine()
        positions = await engine.get_open_positions(db, account_id)
        return {"success": True, "positions": positions, "count": len(positions)}
    except Exception as e:
        logger.error(f"get_open_positions error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/accounts/{account_id}/history")
async def get_trade_history(
    account_id: str,
    limit:      int = 100,
    offset:     int = 0,
    db=Depends(get_database),
):
    """Get closed trade history for a paper account (paginated)."""
    try:
        engine = _get_engine()
        trades = await engine.get_trade_history(db, account_id, limit=limit, offset=offset)
        return {"success": True, "trades": trades, "count": len(trades)}
    except Exception as e:
        logger.error(f"get_trade_history error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/accounts/{account_id}/reset")
async def reset_account(
    account_id: str,
    db=Depends(get_database),
):
    """Reset account to initial balance."""
    try:
        engine  = _get_engine()
        success = await engine.reset_account(db, account_id)
        if not success:
            raise HTTPException(status_code=404, detail="Account not found")
        return {"success": True, "message": f"Account {account_id} reset"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"reset_account error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/accounts/{account_id}")
async def delete_account(
    account_id: str,
    db=Depends(get_database),
):
    """Delete a paper account and all its data."""
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    try:
        engine  = _get_engine()
        monitor = _get_monitor()

        # Mark account stopped before deleting so monitor won't process it
        await engine.set_running(db, account_id, False)

        success = await engine.delete_account(db, account_id)
        if not success:
            raise HTTPException(status_code=404, detail=f"Account '{account_id}' not found")

        # Stop monitor only if no other account is still running
        accounts = await engine.list_accounts(db)
        still_running = any(a.get("is_running") for a in accounts)
        if not still_running and not await engine.get_all_open_positions(db):
            await monitor.stop()
            logger.info("[PAPER] Monitor stopped (no active accounts after delete)")

        return {"success": True, "message": f"Account '{account_id}' deleted", "account_id": account_id}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"delete_account error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Delete failed: {e}")


# ─────────────────────────────────────────────────────────────────────────────
# Strategy start / stop
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/strategies/{strategy_name}/start")
async def start_paper_strategy(
    strategy_name: str,
    body:          StartStrategyRequest,
    db=Depends(get_database),
    mt5_conn: MT5ConnectionManager = Depends(get_mt5_connection),
):
    """
    Start a strategy in paper mode.
    Creates account if it doesn't exist, starts the position monitor.
    """
    try:
        engine  = _get_engine()
        monitor = _get_monitor()

        account_id = body.account_id

        # Ensure account exists
        account = await engine.get_account(db, account_id)
        if not account:
            account = await engine.create_account(
                db,
                strategy_name=strategy_name,
                account_id=account_id,
            )

        await engine.set_running(
            db, account_id, True,
            symbols=body.symbols,
            risk_pct=body.risk_pct,
        )

        # Start monitor if not already running
        await monitor.ensure_started(db=db, mt5_conn=mt5_conn)

        logger.info(
            f"[PAPER] Strategy {strategy_name} started for account {account_id} "
            f"on symbols: {body.symbols}"
        )

        return {
            "success":    True,
            "message":    f"Paper strategy {strategy_name} started",
            "account_id": account_id,
            "symbols":    body.symbols,
        }
    except Exception as e:
        logger.error(f"start_paper_strategy error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class StopStrategyRequest(BaseModel):
    account_id: AccountId


@router.post("/strategies/{strategy_name}/stop")
async def stop_paper_strategy(
    strategy_name: str,
    body:          StopStrategyRequest,
    db=Depends(get_database),
):
    """Stop a paper strategy (keeps history intact)."""
    try:
        engine  = _get_engine()
        monitor = _get_monitor()
        account_id = body.account_id

        await engine.set_running(db, account_id, False)

        # Check if any other account is still running
        accounts = await engine.list_accounts(db)
        still_running = any(a.get("is_running") for a in accounts if a["account_id"] != account_id)

        # Open positions keep their stops checked: stopping a strategy only stops new entries.
        if not still_running and not await engine.get_all_open_positions(db):
            await monitor.stop()
            logger.info("[PAPER] Monitor stopped (no active accounts)")

        return {
            "success": True,
            "message": f"Paper strategy {strategy_name} stopped",
        }
    except Exception as e:
        logger.error(f"stop_paper_strategy error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ─────────────────────────────────────────────────────────────────────────────
# Best strategy a symbol: one account, each symbol with its own strategy (strategy_validation.best_per_symbol)
# ─────────────────────────────────────────────────────────────────────────────

BEST_ACCOUNT_ID = "PAPER_BEST_PER_SYMBOL"
BEST_STRATEGY = "BEST_PER_SYMBOL"


async def _best_mapping(db) -> Dict[str, Any]:
    from config.settings import get_settings
    from strategy_validation.best_per_symbol import load_best_per_symbol
    return await load_best_per_symbol(db, get_settings().live_disabled_strategies)


@router.get("/best-per-symbol")
async def get_best_per_symbol(db=Depends(get_database)):
    """The mapping the backtests give today, the paper account trading it, and its closed trades by symbol."""
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    engine = _get_engine()
    mapping = await _best_mapping(db)
    account = await engine.get_account(db, BEST_ACCOUNT_ID)
    stats, by_symbol = None, {}
    if account:
        stats = await engine.get_account_stats(db, BEST_ACCOUNT_ID)
        stats["assignments"] = account.get("assignments") or {}
        for t in await db[engine.COL_TRADES].find({"account_id": BEST_ACCOUNT_ID},
                                                  {"_id": 0, "symbol": 1, "profit": 1, "strategy": 1}).to_list(None):
            row = by_symbol.setdefault(t["symbol"], {"trades": 0, "wins": 0, "profit": 0.0, "strategies": []})
            row["trades"] += 1
            row["wins"] += float(t.get("profit", 0.0)) >= 0
            row["profit"] = round(row["profit"] + float(t.get("profit", 0.0)), 2)
            if t.get("strategy") not in row["strategies"]:
                row["strategies"].append(t.get("strategy"))
        for p in await engine.get_open_positions(db, BEST_ACCOUNT_ID):
            by_symbol.setdefault(p["symbol"], {"trades": 0, "wins": 0, "profit": 0.0, "strategies": []})["open"] = True
    return {"success": True, "mapping": mapping, "account": stats, "by_symbol": by_symbol}


@router.post("/best-per-symbol/start")
async def start_best_per_symbol(
    db=Depends(get_database),
    mt5_conn: MT5ConnectionManager = Depends(get_mt5_connection),
):
    """Create or update the account with today's mapping and start it. Open positions keep their own strategy."""
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    engine, monitor = _get_engine(), _get_monitor()
    mapping = await _best_mapping(db)
    assignments = {p["symbol"]: p["strategy"] for p in mapping["pairs"]}
    if not assignments:
        raise HTTPException(status_code=400, detail="No strategy has a positive backtest on any symbol")
    await engine.create_account(db, strategy_name=BEST_STRATEGY, account_id=BEST_ACCOUNT_ID,
                                symbols=list(assignments), risk_pct=1.0)
    await db[engine.COL_ACCOUNTS].update_one({"account_id": BEST_ACCOUNT_ID}, {"$set": {"assignments": assignments}})
    await engine.set_running(db, BEST_ACCOUNT_ID, True, symbols=list(assignments))
    await monitor.ensure_started(db=db, mt5_conn=mt5_conn)
    logger.info(f"[PAPER] Best strategy a symbol started: {assignments}")
    return {"success": True, "account_id": BEST_ACCOUNT_ID, "assignments": assignments}


# ─────────────────────────────────────────────────────────────────────────────
# Strategy comparison
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/accounts/{account_id}/equity-curve")
async def get_equity_curve(
    account_id: str,
    days:       int = 30,
    db=Depends(get_database),
):
    """
    Return daily equity snapshots for the account.
    Computed from closed paper trades: cumulative PnL added to initial balance.
    """
    try:
        engine = _get_engine()
        account = await db[engine.COL_ACCOUNTS].find_one(
            {"account_id": account_id}, {"_id": 0}
        )
        if not account:
            raise HTTPException(status_code=404, detail="Account not found")

        initial_balance = account.get("initial_balance", account.get("balance", 10_000))

        from datetime import timezone as _tz, timedelta
        cutoff = datetime.now(_tz.utc) - timedelta(days=days)

        # All trades: older ones are outside the chart but still part of the equity.
        trades = await db[engine.COL_TRADES].find(
            {"account_id": account_id},
            {"_id": 0, "closed_at": 1, "profit": 1},
        ).sort("closed_at", 1).to_list(length=None)

        # Build daily equity curve
        from collections import defaultdict
        daily_pnl: Dict[str, float] = defaultdict(float)
        for t in trades:
            day = str(t.get("closed_at", ""))[:10]
            daily_pnl[day] += float(t.get("profit", 0))

        curve = []
        running = initial_balance
        for day in sorted(daily_pnl.keys()):
            running += daily_pnl[day]
            if day >= cutoff.date().isoformat():
                curve.append({"date": day, "equity": round(running, 2),
                              "pnl": round(daily_pnl[day], 2)})

        # Add today if no trades today
        today = datetime.now(_tz.utc).date().isoformat()
        if not curve or curve[-1]["date"] != today:
            curve.append({"date": today, "equity": round(running, 2), "pnl": 0.0})

        return {"success": True, "account_id": account_id,
                "initial_balance": initial_balance,
                "current_equity": round(running, 2),
                "curve": curve}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"equity_curve error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/compare")
async def compare_strategies(db=Depends(get_database)):
    """Compare all paper strategies side by side."""
    try:
        engine = _get_engine()
        result = await engine.compare_strategies(db)
        return {"success": True, "comparison": result}
    except Exception as e:
        logger.error(f"compare_strategies error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ─────────────────────────────────────────────────────────────────────────────
# Manual signal injection (for testing / manual paper trades)
# ─────────────────────────────────────────────────────────────────────────────

class ManualSignalRequest(BaseModel):
    account_id:      str
    symbol:          str
    action:          str   # BUY | SELL
    entry_price:     float
    stop_loss:       float
    take_profit:     float
    volume:          float = 0.01
    strategy:        str   = "MANUAL"
    signal_metadata: Dict[str, Any] = {}


@router.post("/accounts/{account_id}/manual-trade")
async def open_manual_paper_trade(
    account_id: str,
    body:       ManualSignalRequest,
    db=Depends(get_database),
    mt5_conn: MT5ConnectionManager = Depends(get_mt5_connection),
):
    """Manually open a paper trade for an account."""
    try:
        engine  = _get_engine()
        monitor = _get_monitor()

        signal = {
            "symbol":          body.symbol,
            "action":          body.action.upper(),
            "entry_price":     body.entry_price,
            "stop_loss":       body.stop_loss,
            "take_profit":     body.take_profit,
            "volume":          body.volume,
            "strategy":        body.strategy,
            "confidence":      0,
            "signal_metadata": body.signal_metadata,
            "signal_reasons":  [],
        }

        position = await engine.open_position(db, account_id, signal)
        if not position:
            raise HTTPException(status_code=400, detail="Could not open position")

        position.pop("_id", None)

        # Get updated balance for Telegram notification
        account = await engine.get_account(db, account_id)
        balance = account.get("balance", 0) if account else 0

        # Telegram open notification
        await monitor.notify_open(position, balance)

        # Start monitor if needed
        await monitor.ensure_started(db=db, mt5_conn=mt5_conn)

        return {"success": True, "position": position}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"open_manual_paper_trade error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/accounts/{account_id}/close-trade/{ticket}")
async def close_manual_paper_trade(
    account_id: str,
    ticket:     int,
    db=Depends(get_database),
    mt5_conn: MT5ConnectionManager = Depends(get_mt5_connection),
):
    """Manually close a paper trade at current market price."""
    try:
        engine  = _get_engine()
        monitor = _get_monitor()

        # Get live price
        monitor.set_dependencies(db, mt5_conn)
        pos  = (await engine.get_open_positions(db, account_id))
        pos  = next((p for p in pos if p["ticket"] == ticket), None)
        if not pos:
            raise HTTPException(status_code=404, detail="Position not found")

        tick = await monitor.get_tick(pos["symbol"])
        if not tick:  # closing at the entry price would book a fake zero P&L
            raise HTTPException(status_code=503, detail=f"No live price for {pos['symbol']}: position kept open")
        exit_price = tick["bid"] if pos["action"] == "BUY" else tick["ask"]

        trade_doc = await engine.close_position(
            db, ticket, exit_price, "MANUAL",
            account_id_hint=account_id,
        )
        if not trade_doc:
            raise HTTPException(status_code=400, detail="Could not close position")

        trade_doc.pop("_id", None)
        return {"success": True, "trade": trade_doc}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"close_manual_paper_trade error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ─────────────────────────────────────────────────────────────────────────────
# Monitor status
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/monitor/status")
async def get_monitor_status():
    """Check if the paper position monitor is running."""
    monitor = _get_monitor()
    return {
        "success": True,
        "running": monitor.is_running,
    }


class TestSymbolsRequest(BaseModel):
    symbols: List[str]


@router.post("/test-symbols")
async def test_symbols(
    body: TestSymbolsRequest,
    mt5_conn: MT5ConnectionManager = Depends(get_mt5_connection),
):
    """
    Diagnostic endpoint: test whether each symbol is available in MT5.
    Tries to fetch 5 M15 bars for each symbol and reports success/failure.
    """
    monitor = _get_monitor()
    monitor.set_dependencies(None, mt5_conn)

    results = {}
    for sym in body.symbols:
        try:
            df = await monitor.get_candles(sym, 15, 5)
            if df is not None and not df.empty:
                last_close = float(df["close"].iloc[-1])
                results[sym] = {
                    "available": True,
                    "bars": len(df),
                    "last_close": last_close,
                }
            else:
                results[sym] = {
                    "available": False,
                    "error": "No data returned — symbol may not exist in MT5 or is misspelled",
                }
        except Exception as e:
            results[sym] = {"available": False, "error": str(e)}

    all_ok = all(r.get("available") for r in results.values())
    return {
        "success": True,
        "all_symbols_ok": all_ok,
        "results": results,
        "hint": (
            "If a symbol fails, check: "
            "1) Exact name in MT5 Market Watch (e.g. XAUUSD vs XAUUSDm), "
            "2) MT5 bridge is running, "
            "3) Symbol is enabled in Market Watch."
        ),
    }


# ─────────────────────────────────────────────────────────────────────────────
# Signal logs (proxied from live signal_logs collection filtered by strategy)
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/bulk-delete")
async def bulk_delete_accounts(
    db=Depends(get_database),
):
    """
    Delete ALL paper trading accounts at once.
    Stops the monitor first, then deletes all accounts + positions + trades.
    """
    try:
        engine  = _get_engine()
        monitor = _get_monitor()

        # Stop monitor
        await monitor.stop()
        logger.info("[PAPER] Monitor stopped for bulk delete")

        # List all accounts before deleting
        accounts = await engine.list_accounts(db)
        deleted = []
        errors = []
        error_details = {}

        for acc in accounts:
            try:
                success = await engine.delete_account(db, acc["account_id"])
                if success:
                    deleted.append(acc["account_id"])
                else:
                    errors.append(acc["account_id"])
                    error_details[acc["account_id"]] = "delete returned False"
            except Exception as e:
                errors.append(acc["account_id"])
                error_details[acc["account_id"]] = str(e)
                logger.error(f"[PAPER] Bulk delete error for {acc['account_id']}: {e}")

        logger.info(
            f"[PAPER] Bulk delete done: "
            f"{len(deleted)} deleted, "
            f"{len(errors)} errors"
        )
        return {
            "success": True,
            "result": {
                "deleted": deleted,
                "errors": errors,
                "error_details": error_details,
                "total": len(accounts),
            }
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"bulk_delete_accounts error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/bulk-create")
async def bulk_create_accounts(
    symbols: Optional[str] = None,   # comma-separated, e.g. "EURUSD,GBPJPY,XAUUSD"
    db=Depends(get_database),
):
    """
    Create paper trading accounts for ALL registered strategies at once.
    Uses StrategyFactory to discover available strategies.
    Skips strategies that already have a paper account (is_paper=True).

    Query params:
        symbols: comma-separated list of trading symbols.
                 Defaults to all pairs if omitted.
    """
    try:
        engine = _get_engine()
        from strategies.strategy_factory import StrategyFactory
        all_strategies = StrategyFactory.list_strategies()

        if not all_strategies:
            raise HTTPException(status_code=500, detail="No strategies registered")

        # Parse comma-separated symbols or fall back to full pair list
        if symbols:
            symbol_list = [s.strip() for s in symbols.split(",") if s.strip()]
        else:
            symbol_list = [
                "EURUSD","GBPUSD","USDJPY","GBPJPY","XAUUSD","XAGUSD",
                "US30.cash","US100.cash","US500.cash","AUDUSD",
                "USDCAD","USDCHF","NZDUSD","EURJPY","AUDJPY","BTCUSD",
                "USOIL.cash","UKOIL.cash",
            ]

        result = await engine.bulk_create_accounts(
            db,
            strategies=all_strategies,
            initial_balance=10_000.0,
            risk_pct=1.0,
            symbols=symbol_list,
        )

        logger.info(
            f"[PAPER] Bulk create done: "
            f"{len(result['created'])} created, "
            f"{len(result['already_existed'])} skipped, "
            f"{len(result['errors'])} errors"
        )
        return {"success": True, "result": result}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"bulk_create_accounts error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/accounts/{account_id}/signals")
async def get_paper_signals(
    account_id:    str,
    hours:         int = 24,
    limit:         int = 200,
    symbol_filter: str = "",
    signal_filter: str = "",   # "BUY" | "SELL" | "HOLD" | "" (all)
    db=Depends(get_database),
):
    """
    Return signal logs from paper_signal_logs (100% isolated from live signal_logs).
    Only signals generated by the paper trading engine appear here.
    """
    try:
        engine  = _get_engine()
        account = await engine.get_account(db, account_id)
        if not account:
            raise HTTPException(status_code=404, detail="Account not found")

        if db is None:
            return {"success": True, "logs": [], "count": 0}

        from datetime import timedelta
        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)

        # Query the DEDICATED paper_signal_logs collection — never touches signal_logs
        query: Dict[str, Any] = {
            "account_id": account_id,
            "is_paper":   True,
        }
        # hours=0 means "all time" — skip timestamp filter to return historical data
        if hours > 0:
            query["timestamp"] = {"$gte": cutoff.isoformat()}
        if symbol_filter:
            query["symbol"] = symbol_filter.upper()
        if signal_filter:
            query["signal"] = signal_filter.upper()

        cursor = (
            db["paper_signal_logs"]
            .find(query, {"_id": 0})
            .sort("timestamp", -1)
            .limit(limit)
        )
        logs = await cursor.to_list(length=limit)

        return {
            "success":  True,
            "logs":     logs,
            "count":    len(logs),
            "strategy": account.get("strategy", ""),
            "symbols":  account.get("symbols", []),
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"get_paper_signals error: {e}")
        raise HTTPException(status_code=500, detail=str(e))
