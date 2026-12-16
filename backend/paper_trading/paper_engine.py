#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Paper Trading Engine
====================
Simulates trade execution using live MT5 prices.
No real orders are ever sent to MT5.

MongoDB collections:
  - paper_accounts  : virtual accounts (balance, equity, ...)
  - paper_positions : open paper positions
  - paper_trades    : closed paper trades history
"""

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

from backtesting.engine import commission_per_lot, server_time, swap_amount  # single source for costs

# ── Constants ─────────────────────────────────────────────────────────────────
TICKET_OFFSET      = 900_000  # paper tickets start here to avoid MT5 collision

_ticket_counter: int = 0
_ticket_initialized: bool = False


async def _init_ticket_counter(db) -> None:
    """Read the highest existing ticket from DB to avoid collisions after restart."""
    global _ticket_counter, _ticket_initialized
    if _ticket_initialized:
        return
    max_ticket = TICKET_OFFSET
    for col_name in ["paper_positions", "paper_trades"]:
        pipeline = [{"$group": {"_id": None, "max_t": {"$max": "$ticket"}}}]
        async for doc in db[col_name].aggregate(pipeline):
            if doc.get("max_t") and doc["max_t"] >= TICKET_OFFSET and doc["max_t"] > max_ticket:
                max_ticket = doc["max_t"]
    # Never go negative — only count from paper tickets (>= TICKET_OFFSET)
    _ticket_counter = max(0, max_ticket - TICKET_OFFSET)
    _ticket_initialized = True
    logger.info(f"[PAPER] Ticket counter initialized: next ticket will be {TICKET_OFFSET + _ticket_counter + 1}")


def _next_ticket() -> int:
    global _ticket_counter
    _ticket_counter += 1
    return TICKET_OFFSET + _ticket_counter


# ── Symbol specifications for paper trading ───────────────────────────────────
# (pip_size, pip_value_per_lot_usd)
#
# Standard lot = 100 000 units of base currency.
#
# Pip value derivation:
#   - XXXUSD (EUR/USD, GBP/USD, AUD/USD, NZD/USD, USD/CHF):
#       1 pip = 0.0001 × 100 000 = $10.00
#   - USDJPY, GBPJPY, EURJPY, AUDJPY:
#       pip_value = 1000 / USDJPY rate (dynamic, ≈ $6.5 at USDJPY=155)
#   - USDCAD, USD/CHF:
#       quote currency ≠ USD → pip_value = $10.00 (same as EURUSD)
#       1 pip = 0.0001 × 100 000 × quote_USD ≈ $10
#   - XAUUSD (gold): 1 lot = 100 oz, pip = 0.01, pip_value = $1.00
#       100 oz × $0.01/point = $1/pip/lot
#   - XAGUSD (silver): 1 lot = 5000 oz, pip = 0.001, pip_value = $5.00
#       5000 oz × $0.001/point = $5/pip/lot
#   - USOIL.cash (WTI crude oil): 1 lot = 100 barrels (measured on the account), pip = 0.01
#       100 bbl × $0.01/point = $1/pip/lot
#   - UKOIL.cash (Brent crude oil): same specs as USOIL.cash
#   - US30/US100/US500 (indices): 1 lot = 1 contract, pip = 1.0, pip_value = $1.00
#   - BTCUSD (crypto): 1 lot = 1 BTC, pip = 1.0, pip_value = $1.00

SYMBOL_SPECS: Dict[str, tuple] = {
    # ── XXX/USD pairs (quote = USD → pip_value = $10) ──────────────
    "EURUSD":     (0.0001, 10.0),
    "GBPUSD":     (0.0001, 10.0),
    "AUDUSD":     (0.0001, 10.0),
    "NZDUSD":     (0.0001, 10.0),
    "USDCAD":     (0.0001, 7.14),   # measured on the account, moves with the rate
    "USDCHF":     (0.0001, 12.18),  # measured on the account, moves with the rate
    # ── XXX/JPY pairs (quote = JPY → pip_value = 1000 / USDJPY ≈ $6.5) ─
    "USDJPY":     (0.01,    0.0),   # 0 = dynamic: 1000 / USDJPY rate
    "GBPJPY":     (0.01,    0.0),
    "EURJPY":     (0.01,    0.0),
    "AUDJPY":     (0.01,    0.0),
    "NZDJPY":     (0.01,    0.0),
    # ── Commodities ─────────────────────────────────────────────────
    "XAUUSD":     (0.01,    1.0),   # 100 oz × $0.01 = $1/pip/lot
    "XAGUSD":     (0.001,   5.0),   # 5000 oz × $0.001 = $5/pip/lot
    "USOIL.cash": (0.01,    1.0),   # 100 bbl × $0.01 = $1/pip/lot
    "UKOIL.cash": (0.01,    1.0),   # 100 bbl × $0.01 = $1/pip/lot
    # ── Indices ──────────────────────────────────────────────────
    "US30.cash":  (1.0,    1.0),
    "US30":       (1.0,    1.0),
    "US100.cash": (1.0,    1.0),
    "US100":      (1.0,    1.0),
    "US500.cash": (1.0,    1.0),
    "US500":      (1.0,    1.0),
    # ── Crypto ──────────────────────────────────────────────────
    "BTCUSD":     (1.0,    1.0),
}

_DEFAULT_SPEC = (0.0001, 10.0)
_SPECS_BY_UPPER = {k.upper(): v for k, v in SYMBOL_SPECS.items()}

# Cached USDJPY rate for JPY cross-pair pip_value calculations.
# All JPY pairs share the same pip_value = 1000 / USDJPY_rate.
_usdjpy_rate: float = 155.0  # sensible default


def update_usdjpy_rate(rate: float) -> None:
    """Called by the monitor whenever a USDJPY tick is fetched."""
    global _usdjpy_rate
    if 100 < rate < 250:
        _usdjpy_rate = rate


def _get_spec(symbol: str) -> tuple:
    """Return (pip_size, pip_value_per_lot) for a symbol.

    Symbol matching order:
      1. Exact match in SYMBOL_SPECS
      2. Prefix match (e.g. "US30.cash" → "US30.cash")
      3. JPY / JPY-pattern fallback
    """
    s = symbol.upper().replace(" ", "")
    if s in _SPECS_BY_UPPER:
        return _SPECS_BY_UPPER[s]
    for key, spec in _SPECS_BY_UPPER.items():
        if s.startswith(key) or key.startswith(s):
            return spec
    if "JPY" in s:
        return (0.01, 0.0)  # dynamic: 1000 / USDJPY rate
    return _DEFAULT_SPEC


def _pip_value_per_lot(symbol: str, price: float = 0.0) -> float:
    """Return USD value of 1 pip for 1 standard lot.

    For JPY pairs the value is always 1000 / USDJPY_rate, regardless
    of which JPY cross-pair it is.  For USDJPY itself *price* equals
    the USDJPY rate so both paths produce the same result.
    """
    _, pv = _get_spec(symbol)
    if pv > 0:
        return pv
    # JPY pair: use USDJPY rate for conversion
    s = symbol.upper()
    if "JPY" in s:
        if s == "USDJPY" and price > 0:
            return round(1000.0 / price, 3)
        return round(1000.0 / _usdjpy_rate, 3)
    return 10.0


def _pip_size(symbol: str) -> float:
    ps, _ = _get_spec(symbol)
    return ps


def _calc_pips(entry: float, exit_p: float, action: str, symbol: str) -> float:
    ps = _pip_size(symbol)
    diff = exit_p - entry if action.upper() == "BUY" else entry - exit_p
    return round(diff / ps, 1)


def _calc_profit(entry: float, exit_p: float, action: str,
                 volume: float, symbol: str) -> float:
    """P&L in USD using proper pip_size and pip_value_per_lot per symbol."""
    pips = _calc_pips(entry, exit_p, action, symbol)
    pv   = _pip_value_per_lot(symbol, exit_p)
    return round(pips * pv * volume, 2)


# ─────────────────────────────────────────────────────────────────────────────
# PaperTradingEngine
# ─────────────────────────────────────────────────────────────────────────────

def _position_swap(pos: Dict, now: datetime) -> float:
    """Swap the position owes so far. An old position without an open time owes nothing."""
    try:
        opened = datetime.fromisoformat(pos["opened_at"])
    except (KeyError, TypeError, ValueError):
        return 0.0
    return swap_amount(pos["symbol"], pos["action"], pos["volume"], server_time(opened), server_time(now), pos["entry_price"])


class PaperTradingEngine:
    """
    Manages paper accounts, positions and trade history.

    All methods are async because they interact with MongoDB (motor).
    Pass `db` (AsyncIOMotorDatabase) to every method.
    """

    # ── Collection names ──────────────────────────────────────────────────────
    COL_ACCOUNTS  = "paper_accounts"
    COL_POSITIONS = "paper_positions"
    COL_TRADES    = "paper_trades"

    # ── Account management ────────────────────────────────────────────────────

    async def create_account(
        self,
        db,
        strategy_name: str,
        initial_balance: float = 10_000.0,
        account_id: Optional[str] = None,
        symbols: Optional[List[str]] = None,
        risk_pct: float = 0.5,
    ) -> Dict:
        """Create a new paper trading account."""
        if db is None:
            raise RuntimeError("Database not connected")

        if account_id is None:
            account_id = f"PAPER_{strategy_name}_{datetime.now().strftime('%Y%m%d%H%M%S')}"

        existing = await db[self.COL_ACCOUNTS].find_one({"account_id": account_id})
        if existing:
            return existing

        doc = {
            "account_id":       account_id,
            "strategy":         strategy_name,
            "initial_balance":  initial_balance,
            "balance":          initial_balance,
            "equity":           initial_balance,
            "symbols":          symbols or ["EURUSD"],
            "risk_pct":         risk_pct,
            "created_at":       datetime.now(timezone.utc).isoformat(),
            "is_running":       False,
            "is_paper":         True,
            # Extended fields (used by bulk-create)
            "risk_amount":      round(initial_balance * risk_pct / 100, 2),
            "max_daily_loss":   round(initial_balance * 5 / 100, 2),
            "max_drawdown":     round(initial_balance * 10 / 100, 2),
            "status":           "active",
        }
        await db[self.COL_ACCOUNTS].insert_one(doc)
        logger.info(f"[PAPER] Account created: {account_id} (${initial_balance:.2f}) symbols={symbols}")
        return doc

    async def get_account_by_strategy(self, db, strategy: str) -> Optional[Dict]:
        """Find a paper account by strategy name (is_paper=True)."""
        if db is None:
            return None
        return await db[self.COL_ACCOUNTS].find_one(
            {"strategy": strategy, "is_paper": True},
            {"_id": 0}
        )

    async def bulk_create_accounts(
        self,
        db,
        strategies: List[str],
        initial_balance: float = 10_000.0,
        risk_pct: float = 1.0,
        symbols: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Create paper accounts for multiple strategies.
        Skips strategies that already have a paper account.
        Returns a summary dict: { created, already_existed, errors, error_details }
        """
        if db is None:
            raise RuntimeError("Database not connected")

        created: List[str] = []
        already_existed: List[str] = []
        errors: List[str] = []
        error_details: Dict[str, str] = {}

        for strategy in strategies:
            try:
                existing = await self.get_account_by_strategy(db, strategy)
                if existing:
                    already_existed.append(strategy)
                    logger.info(f"[PAPER] Bulk skip (already exists): {strategy}")
                    continue

                account_id = f"PAPER_{strategy}_{datetime.now().strftime('%Y%m%d%H%M%S')}"
                doc = {
                    "account_id":       account_id,
                    "strategy":         strategy,
                    "initial_balance":  initial_balance,
                    "balance":          initial_balance,
                    "equity":           initial_balance,
                    "symbols":          symbols or ["EURUSD"],
                    "risk_pct":         risk_pct,
                    "created_at":       datetime.now(timezone.utc).isoformat(),
                    "is_running":       False,
                    "is_paper":         True,
                    "risk_amount":      round(initial_balance * risk_pct / 100, 2),
                    "max_daily_loss":   round(initial_balance * 5 / 100, 2),
                    "max_drawdown":     round(initial_balance * 10 / 100, 2),
                    "status":           "active",
                }
                await db[self.COL_ACCOUNTS].insert_one(doc)
                created.append(strategy)
                logger.info(f"[PAPER] Bulk created: {strategy} → {account_id} on {symbols}")

            except Exception as e:
                errors.append(strategy)
                error_details[strategy] = str(e)
                logger.error(f"[PAPER] Bulk create error for {strategy}: {e}")

        return {
            "created": created,
            "already_existed": already_existed,
            "errors": errors,
            "error_details": error_details,
            "total": len(strategies),
            "initial_balance": initial_balance,
            "risk_pct": risk_pct,
        }

    async def get_account(self, db, account_id: str) -> Optional[Dict]:
        if db is None:
            return None
        doc = await db[self.COL_ACCOUNTS].find_one({"account_id": account_id})
        return doc

    async def list_accounts(self, db) -> List[Dict]:
        if db is None:
            return []
        cursor = db[self.COL_ACCOUNTS].find({}, {"_id": 0})
        return await cursor.to_list(length=200)

    async def reset_account(self, db, account_id: str) -> bool:
        """Reset account to initial_balance and delete all positions/trades."""
        if db is None:
            return False
        account = await self.get_account(db, account_id)
        if not account:
            return False
        initial = account.get("initial_balance", 10_000.0)
        await db[self.COL_ACCOUNTS].update_one(
            {"account_id": account_id},
            {"$set": {"balance": initial, "equity": initial, "is_running": False}},
        )
        await db[self.COL_POSITIONS].delete_many({"account_id": account_id})
        await db[self.COL_TRADES].delete_many({"account_id": account_id})
        logger.info(f"[PAPER] Account reset: {account_id}")
        return True

    async def delete_account(self, db, account_id: str) -> bool:
        if db is None:
            return False
        await db[self.COL_ACCOUNTS].delete_one({"account_id": account_id})
        await db[self.COL_POSITIONS].delete_many({"account_id": account_id})
        await db[self.COL_TRADES].delete_many({"account_id": account_id})
        logger.info(f"[PAPER] Account deleted: {account_id}")
        return True

    async def set_running(
        self,
        db,
        account_id: str,
        running: bool,
        symbols: Optional[List[str]] = None,
        risk_pct: Optional[float] = None,
    ) -> None:
        if db is None:
            return
        update: Dict = {"is_running": running}
        if symbols is not None:
            update["symbols"] = symbols
        if risk_pct is not None:
            update["risk_pct"] = risk_pct
            # Indicative, on the initial balance: the lot is sized on the current one (_calc_volume).
            try:
                acc = await self.get_account(db, account_id)
                if acc:
                    initial = acc.get("initial_balance", 10_000.0)
                    update["risk_amount"] = round(initial * risk_pct / 100, 2)
                    logger.info(
                        f"[PAPER] set_running: risk_pct={risk_pct}% "
                        f"→ risk_amount=${update['risk_amount']} "
                        f"(fixed fraction of initial_balance=${initial})"
                    )
            except Exception as e:
                logger.warning(f"[PAPER] set_running: could not recalculate risk_amount: {e}")
        await db[self.COL_ACCOUNTS].update_one(
            {"account_id": account_id},
            {"$set": update},
        )

    # ── Position management ───────────────────────────────────────────────────

    async def open_position(
        self,
        db,
        account_id: str,
        signal: Dict,
    ) -> Optional[Dict]:
        """
        Open a paper position.

        signal must contain:
          symbol, action, entry_price, stop_loss, take_profit, volume,
          strategy, confidence, signal_metadata, signal_reasons
        """
        if db is None:
            return None

        account = await self.get_account(db, account_id)
        if not account:
            logger.error(f"[PAPER] Account not found: {account_id}")
            return None

        await _init_ticket_counter(db)
        ticket   = _next_ticket()
        symbol   = signal.get("symbol", "UNKNOWN")
        action   = signal.get("action", "BUY").upper()
        entry    = float(signal.get("entry_price", 0))
        sl       = float(signal.get("stop_loss",   0))
        tp       = float(signal.get("take_profit",  0))
        volume   = float(signal.get("volume",       0.01))
        strategy = signal.get("strategy", "UNKNOWN")
        metadata = signal.get("signal_metadata", {}) or {}
        reasons  = signal.get("signal_reasons", []) or []

        commission_open = round(commission_per_lot(symbol, entry) * volume / 2, 2)
        now_iso = datetime.now(timezone.utc).isoformat()

        doc = {
            "account_id":      account_id,
            "ticket":          ticket,
            "symbol":          symbol,
            "action":          action,
            "entry_price":     entry,
            "stop_loss":       sl,
            "initial_stop":    sl,   # stop_loss moves to the entry at breakeven; MAE/MFE are in R of this one
            "take_profit":     tp,
            "volume":          volume,
            "strategy":        strategy,
            "confidence":      signal.get("confidence", 0),
            "signal_metadata": metadata,
            "signal_reasons":  reasons,
            "opened_at":       now_iso,
            "checked_at":      now_iso,   # last price check: the monitor replays any gap after it
            "commission":      commission_open,
            "unrealized_pnl":  0.0,
            "current_price":   entry,
            "is_paper":        True,
        }

        await db[self.COL_POSITIONS].insert_one(doc)

        # Deduct opening commission from balance
        new_balance = round(account.get("balance", 10_000.0) - commission_open, 2)
        await db[self.COL_ACCOUNTS].update_one(
            {"account_id": account_id},
            {"$set": {"balance": new_balance}},
        )

        logger.info(
            f"[PAPER] Position opened: #{ticket} {symbol} {action} "
            f"@ {entry} | SL {sl} | TP {tp} | {volume} lots"
        )
        return doc

    async def close_position(
        self,
        db,
        ticket:     int,
        exit_price: float,
        reason:     str,   # 'SL' | 'TP' | 'MANUAL'
        bid:        float = 0.0,
        ask:        float = 0.0,
        account_id_hint: str = "",
        closed_at: Optional[datetime] = None,
    ) -> Optional[Dict]:
        """
        Close a paper position.  Returns the closed trade dict or None.
        closed_at: when the exit happened, if before now (a gap replayed after the monitor was off).

        entry_price comes from the stored position: ask for a BUY, bid for a SELL.
        exit_price is the real market price (bid for BUY, ask for SELL), so the spread
        is in (exit_price - entry). Commission is charged on top.
        """
        if db is None:
            return None

        query: Dict = {"ticket": ticket}
        if account_id_hint:
            query["account_id"] = account_id_hint

        pos = await db[self.COL_POSITIONS].find_one(query)
        if not pos:
            logger.warning(f"[PAPER] Position #{ticket} not found")
            return None

        account_id = pos["account_id"]
        account    = await self.get_account(db, account_id)
        if not account:
            return None

        symbol   = pos["symbol"]
        action   = pos["action"]
        entry    = pos["entry_price"]
        volume   = pos["volume"]
        strategy = pos.get("strategy", "UNKNOWN")

        commission_close = round(commission_per_lot(symbol, exit_price) * volume / 2, 2)
        gross_profit     = _calc_profit(entry, exit_price, action, volume, symbol)
        pips             = _calc_pips(entry, exit_price, action, symbol)
        # The opening half already left the balance when the position opened.
        closed_at        = closed_at or datetime.now(timezone.utc)
        swap             = _position_swap(pos, closed_at)
        balance_change   = round(gross_profit - commission_close + swap, 2)
        net_profit       = round(balance_change - pos.get("commission", 0), 2)

        now_iso = closed_at.isoformat()

        deal_reason_map = {"SL": 4, "TP": 5, "MANUAL": 0}
        deal_reason = deal_reason_map.get(reason.upper().removesuffix("_GAP"), 0)   # SL_GAP: a stop hit while off

        trade_doc = {
            **pos,
            "exit_price":      exit_price,
            "gross_profit":    gross_profit,
            "swap":            swap,
            "commission":      round(pos.get("commission", 0) + commission_close, 2),
            "profit":          net_profit,
            "pips":            pips,
            "result":          reason.upper(),
            "close_reason":    reason,
            "deal_reason":     deal_reason,
            "closed_at":       now_iso,
            "duration_secs":   _duration_secs(pos.get("opened_at"), now_iso),
        }
        trade_doc.pop("_id", None)
        trade_doc.pop("unrealized_pnl", None)
        trade_doc.pop("current_price", None)

        await db[self.COL_TRADES].insert_one(trade_doc)
        # Use compound key to delete the exact position
        await db[self.COL_POSITIONS].delete_one(
            {"ticket": ticket, "account_id": account_id}
        )

        # Update account balance; recalculate equity including remaining open positions
        new_balance = round(account.get("balance", 10_000.0) + balance_change, 2)

        remaining = await db[self.COL_POSITIONS].find(
            {"account_id": account_id}, {"unrealized_pnl": 1}
        ).to_list(length=500)
        open_pnl = sum(p.get("unrealized_pnl", 0) for p in remaining)
        new_equity = round(new_balance + open_pnl, 2)

        await db[self.COL_ACCOUNTS].update_one(
            {"account_id": account_id},
            {"$set": {"balance": new_balance, "equity": new_equity}},
        )

        logger.info(
            f"[PAPER] Position closed: #{ticket} {symbol} {action} "
            f"@ {exit_price} | {reason} | P&L: {net_profit:+.2f}$ | {pips:+.1f} pips"
        )
        return trade_doc

    async def update_unrealized_pnl(
        self,
        db,
        ticket:        int,
        current_price: float,
        account_id:    str = "",
        now:           Optional[datetime] = None,
    ) -> None:
        """Update unrealized P&L for an open position (called every 15s), as of `now` (the monitor's check)."""
        if db is None:
            return

        query = {"ticket": ticket}
        if account_id:
            query["account_id"] = account_id

        pos = await db[self.COL_POSITIONS].find_one(query)
        if not pos:
            return
        entry  = pos["entry_price"]
        action = pos["action"]
        volume = pos["volume"]
        symbol = pos["symbol"]

        now    = now or datetime.now(timezone.utc)
        upnl   = round(_calc_profit(entry, current_price, action, volume, symbol) + _position_swap(pos, now), 2)
        await db[self.COL_POSITIONS].update_one(
            query,
            {"$set": {"unrealized_pnl": upnl, "current_price": current_price,
                      "checked_at": now.isoformat()}},
        )

    async def move_stop(self, db, ticket: int, stop: float, account_id: str = "") -> None:
        """Set a new stop on an open position."""
        if db is None:
            return
        query = {"ticket": ticket}
        if account_id:
            query["account_id"] = account_id
        await db[self.COL_POSITIONS].update_one(query, {"$set": {"stop_loss": stop}})

    async def get_open_positions(self, db, account_id: str) -> List[Dict]:
        if db is None:
            return []
        cursor = db[self.COL_POSITIONS].find(
            {"account_id": account_id}, {"_id": 0}
        ).sort("opened_at", -1)
        return await cursor.to_list(length=500)

    async def get_all_open_positions(self, db) -> List[Dict]:
        """All open positions across all accounts (for the monitor)."""
        if db is None:
            return []
        cursor = db[self.COL_POSITIONS].find({}, {"_id": 0})
        return await cursor.to_list(length=1000)

    async def get_trade_history(
        self,
        db,
        account_id: str,
        limit:      int = 100,
        offset:     int = 0,
    ) -> List[Dict]:
        if db is None:
            return []
        cursor = (
            db[self.COL_TRADES]
            .find({"account_id": account_id}, {"_id": 0})
            .sort("closed_at", -1)
            .skip(offset)
            .limit(limit)
        )
        return await cursor.to_list(length=limit)

    # ── Statistics ────────────────────────────────────────────────────────────

    async def get_account_stats(self, db, account_id: str) -> Dict:
        """Full stats: balance, equity, open P&L, WR, drawdown, profit_factor."""
        if db is None:
            return {}

        account = await self.get_account(db, account_id)
        if not account:
            return {}

        # Open positions
        open_positions = await self.get_open_positions(db, account_id)
        open_pnl       = sum(p.get("unrealized_pnl", 0) for p in open_positions)
        balance        = account.get("balance", 0)
        equity         = round(balance + open_pnl, 2)

        # Update equity in DB
        await db[self.COL_ACCOUNTS].update_one(
            {"account_id": account_id},
            {"$set": {"equity": equity}},
        )

        # Closed trades stats
        trades = await self.get_trade_history(db, account_id, limit=10_000)
        total  = len(trades)
        wins   = [t for t in trades if t.get("profit", 0) >= 0]
        losses = [t for t in trades if t.get("profit", 0) <  0]

        win_rate       = round(len(wins) / total * 100, 1) if total else 0.0
        gross_win      = sum(t["profit"] for t in wins)
        gross_loss     = abs(sum(t["profit"] for t in losses))
        profit_factor  = round(gross_win / gross_loss, 2) if gross_loss else (999.0 if gross_win else 0.0)
        # From the balance: trades closed before 2026-11-04 left out their opening commission.
        total_pnl      = round(balance - account.get("initial_balance", 10_000.0), 2)

        # Max drawdown (forward chronological — peak-to-trough)
        initial = account.get("initial_balance", 10_000.0)
        peak    = initial
        max_dd  = 0.0
        running = initial
        for t in reversed(trades):  # get_trade_history sorts newest first
            running += t.get("profit", 0)
            if running > peak:
                peak = running
            if peak > 0:
                dd = (peak - running) / peak * 100
                if dd > max_dd:
                    max_dd = round(dd, 2)

        return {
            "account_id":      account_id,
            "strategy":        account.get("strategy", ""),
            "initial_balance": initial,
            "balance":         round(balance, 2),
            "equity":          equity,
            "open_pnl":        round(open_pnl, 2),
            "total_pnl":       total_pnl,
            "open_positions":  len(open_positions),
            "total_trades":    total,
            "wins":            len(wins),
            "losses":          len(losses),
            "win_rate":        win_rate,
            "profit_factor":   profit_factor,
            "max_drawdown_pct": round(max_dd, 2),
            "is_running":      account.get("is_running", False),
            "symbols":         account.get("symbols", []),
            "risk_pct":        account.get("risk_pct", 0.5),
        }

    async def compare_strategies(self, db) -> List[Dict]:
        """Return stats for every paper account side by side."""
        accounts = await self.list_accounts(db)
        return list(await asyncio.gather(*(self.get_account_stats(db, acc["account_id"]) for acc in accounts)))


# ── Helper ────────────────────────────────────────────────────────────────────

def _duration_secs(open_iso: Optional[str], close_iso: str) -> int:
    try:
        if not open_iso:
            return 0
        o = datetime.fromisoformat(open_iso)
        c = datetime.fromisoformat(close_iso)
        return int((c - o).total_seconds())
    except Exception:
        return 0


# ── Singleton ─────────────────────────────────────────────────────────────────
paper_engine = PaperTradingEngine()
