#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Paper Position Monitor
======================
Background asyncio task — polls every 15s, checks SL/TP of all open
paper positions using live MT5 bid/ask prices.

On close:
  1. Sends detailed Telegram message [PAPER] via post_trade_notifier
  2. Saves JSON to executed-trade/{symbol}_{ticket}_PAPER.json
  3. Triggers AI post-trade analysis (AIAnalysisScheduler)
  4. Sends AI Telegram summary 5s later
"""

import asyncio
import importlib.util
import logging
import math
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

import aiohttp
import pandas as pd

from ai_pilot.regime_agent import gate as ai_regime_gate
from backtesting.engine import MAX_COST_SHARE_OF_STOP, MAX_SPREAD_SHARE_OF_STOP, commission_per_lot, cost_share_of_stop
from config.ftmo_rules import market_closed, pre_close_block, server_time
from config.settings import get_settings

from config.risk_config import M15_MAX_RISK_PCT, M15_RISK_DRAWDOWN_PCT

logger = logging.getLogger(__name__)
_settings = get_settings()

# Strategies paused in paper: no signal is generated for them (the daily check reads it too)
PAPER_DISABLED_STRATEGIES = {
    "STATISTICAL_ARBITRAGE",  # 0W/11L on 24 fev — disabled pending review
}


def _ftmo_entry_block(symbol: str, news_events: List[Dict], now: Optional[datetime] = None) -> Optional[str]:
    """Same entry rules as live, so paper results describe what live would do: no trade close to a
    closure, none around a high-impact release. Kill switch excluded: paper measures the strategy."""
    now = now or datetime.now(timezone.utc)
    gap = pre_close_block(symbol, server_time(now))
    if gap:
        return gap
    from api.routes.economic_calendar_routes import _get_ec  # the route module imports this one

    calendar = _get_ec()
    window = calendar.BLOCKING_WINDOWS["High"]
    currencies = calendar._extract_currencies(symbol)
    for event in news_events:
        if event.get("country") not in currencies and event.get("country") != "ALL":
            continue
        try:
            minutes = (datetime.fromisoformat(event["date"]) - now).total_seconds() / 60
        except (KeyError, TypeError, ValueError):
            continue
        if -window["after"] <= minutes <= window["before"]:
            return f"News filter: {event.get('title')} ({event.get('country')}) at {event['date']}"
    return None


def _market_closed(symbol: str, now: Optional[datetime] = None) -> bool:
    """Forex and CFD weekend, the same rule as live. The bridge keeps serving the last tick,
    so nothing else stops the paper from filling at a dead price."""
    return market_closed(symbol, now or datetime.now(timezone.utc))


def from_server_time(stamp) -> datetime:
    """Server clock (New York + 7 h, naive) back to an aware UTC datetime."""
    ny = (pd.Timestamp(stamp) - pd.Timedelta(hours=7)).tz_localize("America/New_York", ambiguous=True,
                                                                    nonexistent="shift_forward")
    return ny.tz_convert("UTC").to_pydatetime()


def _analyze_as_paper(strategy, market_data: Dict, extra_kwargs: Dict, account_id: str):
    """Run in a worker thread: on the event loop each paper analysis (~0.5 s for the research rules) held up
    every live await, live took 2.6 s a symbol at the bar close (2026-11-22). Paper's caps flag is set here."""
    from strategies.strategy_factory import paper_caps
    with paper_caps(account_id):   # the account's own daily caps, apart from live's and other accounts'
        return strategy.analyze(**market_data, **extra_kwargs)


def replay_exit(pos: Dict, bars: "pd.DataFrame", spread: float):
    """First exit of an open position over bid bars indexed on the server clock: (reason, price, bar time) or None.
    Same order as the live check: stop before target in one bar, a bar opening beyond a level fills at its open,
    the time exit at the open of its bar; breakeven moves the stop to the entry after the bar that reached it."""
    buy = str(pos.get("action", "BUY")).upper() == "BUY"
    entry = float(pos.get("entry_price") or 0.0)
    sl, tp = float(pos.get("stop_loss") or 0.0), float(pos.get("take_profit") or 0.0)
    meta = pos.get("signal_metadata") or {}
    exit_at = pd.Timestamp(meta["exit_server_time"]) if meta.get("exit_server_time") else None
    be, risk = meta.get("breakeven_r"), abs(entry - sl) if sl else 0.0
    index = bars.index.tz_localize(None) if bars.index.tz is not None else bars.index
    for t, o, h, l in zip(index, bars["open"], bars["high"], bars["low"]):
        if exit_at is not None and t >= exit_at:
            return "TIME_EXIT", (o if buy else o + spread), t
        if buy:
            if sl and l <= sl:
                return "SL", min(o, sl), t
            if tp and h >= tp:
                return "TP", max(o, tp), t
            if be and risk and sl != entry and h - entry >= be * risk:
                sl = entry
        else:
            if sl and h + spread >= sl:
                return "SL", max(o + spread, sl), t
            if tp and l + spread <= tp:
                return "TP", min(o + spread, tp), t
            if be and risk and sl != entry and entry - (l + spread) >= be * risk:
                sl = entry
    return None


def excursions(action: str, entry: float, stop: float, exit_price: float, bars: "pd.DataFrame") -> tuple:
    """(MAE, MFE) of a closed trade in R of its first stop, e.g. (-0.6, 1.4): the worst and the best it stood at,
    on the M1 bars strictly inside the trade (its first and last minutes also hold prices from outside it) and on
    its exit. shortcut: bars are bid and a sell is valued at the ask, so a sell's MAE is short by one spread and its
    MFE long by one (a few % of R on forex); keep each bar's spread if that ever matters."""
    sign = 1 if str(action).upper() == "BUY" else -1
    risk = abs(entry - stop)
    at_exit = sign * (exit_price - entry)
    best = worst = 0.0
    if len(bars):
        high, low = float(bars["high"].max()), float(bars["low"].min())
        best, worst = (high - entry, entry - low) if sign > 0 else (entry - low, high - entry)
    return round(-max(worst, -at_exit, 0.0) / risk, 4), round(max(best, at_exit, 0.0) / risk, 4)


# ── Telegram config ───────────────────────────────────────────────────────────
def _telegram_message_url() -> Optional[str]:
    if not _settings.telegram_notifications_enabled:
        return None
    return f"{_settings.telegram_api_base}/sendMessage"

# ── Lazy-load post_trade_notifier ─────────────────────────────────────────────
_backend_dir = Path(__file__).parent.parent

def _rust_seen(key: tuple, answer: Any) -> None:
    """A bridge answer of this cycle, for the Rust shadow's same cycle (paper_trading/rust_paper.py)."""
    try:
        from paper_trading.rust_paper import shadow
        shadow.seen(key, answer)
    except Exception:
        pass


def _clock(*step) -> datetime:
    """Now, noted for the Rust shadow: it decides this step of the same cycle at the same instant."""
    now = datetime.now(timezone.utc)
    _rust_seen(("clock", *step), now)
    return now


def _load_module(name: str, filepath: str):
    try:
        spec = importlib.util.spec_from_file_location(name, filepath)
        mod  = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception as e:
        logger.warning(f"Could not load {name}: {e}")
        return None

_ptn_mod = _load_module(
    "post_trade_notifier",
    str(_backend_dir / "post_trade_notifier.py"),
)
_ais_mod = _load_module(
    "ai_analysis_scheduler",
    str(_backend_dir / "ai_analysis_scheduler.py"),
)

_send_detailed_analysis = getattr(_ptn_mod, "send_detailed_analysis", None)
_build_analysis         = getattr(_ptn_mod, "build_analysis", None)
_ai_scheduler           = getattr(_ais_mod, "ai_analysis_scheduler", None)


# ─────────────────────────────────────────────────────────────────────────────
# Telegram helpers
# ─────────────────────────────────────────────────────────────────────────────

async def _tg_send(session: aiohttp.ClientSession, text: str) -> None:
    url = _telegram_message_url()
    if not url:
        logger.debug("[PAPER] Telegram notifications disabled by configuration")
        return

    try:
        payload = {
            "chat_id": _settings.telegram_chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        async with session.post(url, json=payload, timeout=aiohttp.ClientTimeout(total=10)) as r:
            if r.status != 200:
                body = await r.text()
                logger.warning(f"[PAPER] Telegram error {r.status}: {body[:200]}")
    except Exception as e:
        logger.warning(f"[PAPER] Telegram send failed: {e}")


async def _send_paper_open_notification(
    session:  aiohttp.ClientSession,
    position: Dict,
    balance:  float,
) -> None:
    """Telegram message when a paper position is opened."""
    symbol  = position.get("symbol", "?")
    action  = position.get("action", "?")
    volume  = position.get("volume", 0.01)
    entry   = position.get("entry_price", 0)
    sl      = position.get("stop_loss",   0)
    tp      = position.get("take_profit",  0)
    ticket  = position.get("ticket", 0)
    meta    = position.get("signal_metadata", {}) or {}
    dp      = 3 if "JPY" in symbol.upper() else (2 if "XAU" in symbol.upper() else 5)

    h4_dir   = meta.get("h4_direction", "N/A")
    h4_conf  = meta.get("score_bullish", 0) if action == "BUY" else meta.get("score_bearish", 0)
    h4_opp   = meta.get("score_bearish", 0) if action == "BUY" else meta.get("score_bullish", 0)
    h4_ratio = h4_opp / (h4_conf + h4_opp) if (h4_conf + h4_opp) > 0 else 0
    m15_conf = meta.get("m15_confluence", 0)
    m15_opp  = meta.get("m15_opposing",   0)
    m15_ratio = float(meta.get("opposing_ratio", 0) or 0)

    try:
        sl_dist = abs(entry - sl)
        tp_dist = abs(tp - entry)
        rr = f"1:{tp_dist/sl_dist:.1f}" if sl_dist else "N/A"
    except Exception:
        rr = "N/A"

    action_emoji = "🟢" if action == "BUY" else "🔴"
    text = (
        f"<b>[PAPER] 🔵 TRADE OUVERT — {symbol}</b>\n"
        f"📊 {action_emoji} {action} | {volume} lots | R:R {rr} | #{ticket}\n"
        f"📍 Entry: <code>{entry:.{dp}f}</code> | SL: <code>{sl:.{dp}f}</code> | TP: <code>{tp:.{dp}f}</code>\n"
        f"🧠 H4: {h4_dir} | Conf: {int(h4_conf)} | Opp: {int(h4_opp)} ({h4_ratio:.0%})\n"
        f"📊 M15: Conf: {m15_conf} | Opp: {m15_opp} ({m15_ratio:.0%})\n"
        f"💰 Virtual Balance: <b>${balance:.2f}</b>"
    )
    await _tg_send(session, text)


# ─────────────────────────────────────────────────────────────────────────────
# PaperPositionMonitor
# ─────────────────────────────────────────────────────────────────────────────

class PaperPositionMonitor:
    """
    Async background monitor for paper positions.
    - Every POLL_INTERVAL (15s): checks SL/TP of open positions
    - Every SIGNAL_INTERVAL (60s): runs strategy signal generation
    """

    POLL_INTERVAL   = 15   # seconds — position SL/TP check
    DUPLICATE_WINDOW = 900  # seconds, as live's signal_validator
    SIGNAL_INTERVAL = 60   # seconds — strategy signal generation

    def __init__(self):
        self._task:               Optional[asyncio.Task] = None
        self._running:            bool                   = False
        self._db                  = None
        self._mt5_conn            = None
        self._processed_signals:  Set[str]               = set()
        self._last_analyzed_bar:  Dict[Any, Any]         = {}
        self._last_signal_check:  float                  = 0.0
        self._research_long:      Dict[str, Any]         = {}   # symbol -> (last M15 bar, long M15 frame)
        self._research_exit_seen: Dict[Any, Any]         = {}   # ticket -> last bar the rule exit was read on
        self._gap_tries:          Dict[Any, int]         = {}   # ticket -> failed reads of the gap's bars
        self._executed_at:        Dict[Any, datetime]    = {}   # (account, strategy, symbol, side) -> last execution
        self._followed_at:        Dict[Any, datetime]    = {}   # (account, strategy, symbol, side, gate) -> last followed
        self._followed_checked:   float                  = 0.0  # monotonic time of the last _resolve_followed
        self._excursions_checked: float                  = 0.0  # monotonic time of the last _record_excursions

    def set_dependencies(self, db, mt5_conn) -> None:
        # None keeps the current value: losing the db stops every stop-loss check, silently.
        if db is not None:
            self._db = db
        if mt5_conn is not None:
            self._mt5_conn = mt5_conn

    def start(self, db=None, mt5_conn=None) -> bool:
        if self._running:
            logger.info("[PAPER] Monitor already running")
            return False
        if db is not None:
            self._db = db
        if mt5_conn is not None:
            self._mt5_conn = mt5_conn
        self._running = True
        self._task = asyncio.create_task(self._loop())
        logger.info("[PAPER] Position monitor started")
        return True

    async def ensure_started(self, db=None, mt5_conn=None) -> bool:
        if db is not None or mt5_conn is not None:
            self.set_dependencies(db, mt5_conn)
        if self._running:
            return False
        return self.start()

    async def stop(self) -> None:
        self._running = False
        try:
            from paper_trading.rust_paper import shadow as rust_shadow
            await rust_shadow.stop()
        except Exception as e:
            logger.debug(f"[PAPER] Rust shadow not stopped: {e!r}")
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("[PAPER] Position monitor stopped")

    @property
    def is_running(self) -> bool:
        return self._running

    async def _loop(self) -> None:
        import time
        logger.info("[PAPER] Monitor loop running")
        while self._running:
            started = time.time()
            try:   # the same cycle again in Rust, as a shadow on its own collections (paper_trading/rust_paper.py)
                from paper_trading.rust_paper import shadow as rust_shadow
                await asyncio.wait_for(rust_shadow.cycle_start(self, started), 20)   # reads Mongo once a day
            except Exception as e:
                logger.warning(f"[PAPER] Rust shadow not started: {e!r}")
            try:
                await self._check_all_positions()
                await self._resolve_followed(self._db)
                await self._record_excursions(self._db)
                await self._purge_hold_logs(self._db)

                now = time.monotonic()
                if now - self._last_signal_check >= self.SIGNAL_INTERVAL:
                    self._last_signal_check = now
                    _clock("signals")
                    await self._check_signals()

            except Exception as e:
                logger.error(f"[PAPER] Monitor loop error: {e}")
            try:
                rust_shadow.cycle_done(started)
            except Exception as e:
                logger.debug(f"[PAPER] Rust shadow not told: {e!r}")
            await asyncio.sleep(self.POLL_INTERVAL)
        logger.info("[PAPER] Monitor loop exited")

    # ── Strategy signal generation ────────────────────────────────────────────

    # ── Dedicated paper signal log collection ────────────────────────────────
    PAPER_SIGNAL_COL = "paper_signal_logs"
    SIGNAL_OUTCOMES_COL = "paper_signal_outcomes"   # read by forward_test.signal_outcomes
    FOLLOW_EVERY = 300   # seconds between two passes of _resolve_followed
    EXCURSIONS_COL = "trade_excursions"   # read by forward_test.excursion_summary
    EXCURSION_SYMBOLS = 3   # symbols a pass: the first passes read about 3 weeks of M1 bars a symbol from the bridge
    MOMENTUM_REBALANCE_COL = "paper_momentum_rebalance"  # FIX 4: track rebalance dates
    # HOLD rows are 99 % of the log (about 115 000 a day, 7.4 M rows on 2026-12-01). BUY/SELL rows, taken or refused
    # with their reason, are kept for good: they show whether trades are taken as they should be.
    HOLD_LOG_DAYS = 7
    PURGE_EVERY = 86_400   # seconds

    async def _purge_hold_logs(self, db) -> None:
        import time
        if db is None or time.monotonic() - getattr(self, "_purged_at", -self.PURGE_EVERY) < self.PURGE_EVERY:
            return
        self._purged_at = time.monotonic()
        cutoff = (datetime.now(timezone.utc) - timedelta(days=self.HOLD_LOG_DAYS)).isoformat()
        try:   # timestamps are ISO strings of one format: they compare in time order
            import pymongo
            with pymongo.timeout(300):   # the client's 2 s socket timeout is too short for this scan (failed 2026-12-01)
                result = await db[self.PAPER_SIGNAL_COL].delete_many({"signal": "HOLD", "timestamp": {"$lt": cutoff}})
            logger.info(f"[PAPER] {result.deleted_count} HOLD signal rows older than {self.HOLD_LOG_DAYS} days deleted")
        except Exception as e:
            logger.warning(f"[PAPER] HOLD log purge failed: {e}")

    async def _log_paper_signal(
        self,
        db,
        account_id:    str,
        strategy_name: str,
        symbol:        str,
        signal_value:  str,   # "BUY" | "SELL" | "HOLD"
        confidence:    float,
        entry_price:   float,
        executed:      bool,
        reason:        str,
        reasons_list:  List[str],
        # ── Extended fields for Replay TV Bot Logic ──
        stop_loss:     float = 0,
        take_profit:   float = 0,
        rr_ratio:       float = 0,
        volume:        float = 0,
        timeframe:     str = "M15",
        timeframes:    Optional[List[str]] = None,
        signal_metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Write one row to paper_signal_logs (completely isolated from signal_logs)."""
        if db is None:
            return
        try:
            doc = {
                "account_id":    account_id,
                "strategy_name": strategy_name,
                "symbol":        symbol,
                "signal":        signal_value,
                "confidence":    round(confidence, 2),
                "entry_price":   entry_price,
                "executed":      executed,
                "reason":        reason,
                "reasons":       reasons_list[:6],   # first 6 reasons
                "timestamp":     datetime.now(timezone.utc).isoformat(),
                "is_paper":      True,
                # ── Extended fields ──
                "stop_loss":        stop_loss,
                "take_profit":      take_profit,
                "rr_ratio":         round(rr_ratio, 2) if rr_ratio else 0,
                "volume":           volume,
                "timeframe":        timeframe,
                "timeframes":       timeframes or [],   # e.g. ["H4", "M15", "M5"]
            }
            if signal_metadata:
                doc["signal_metadata"] = signal_metadata
            await db[self.PAPER_SIGNAL_COL].insert_one(doc)
        except Exception as e:
            logger.debug(f"[PAPER] Signal log write failed: {e}")

    # ── FIX 4: MOMENTUM_CROSS_ASSET rebalance tracking ─────────────────────────

    async def _get_momentum_last_rebalance(
        self,
        db,
        account_id: str,
        symbol: str,
    ) -> Optional[str]:
        """Last rebalance month (e.g. '2026-02') of one symbol: one per account let a single symbol open a month."""
        if db is None:
            return None
        try:
            doc = await db[self.MOMENTUM_REBALANCE_COL].find_one(
                {"account_id": account_id, "symbol": symbol}
            )
            return doc.get("last_rebalance_month") if doc else None
        except Exception:
            return None

    async def _set_momentum_last_rebalance(
        self,
        db,
        account_id: str,
        symbol:     str,
        month_str:  str,   # e.g. "2026-02"
    ) -> None:
        """Update last rebalance month for MOMENTUM_CROSS_ASSET."""
        if db is None:
            return
        try:
            await db[self.MOMENTUM_REBALANCE_COL].update_one(
                {"account_id": account_id, "symbol": symbol},
                {
                    "$set": {
                        "last_rebalance_month": month_str,
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                    }
                },
                upsert=True,
            )
            logger.info(f"[PAPER] MOMENTUM_CROSS_ASSET rebalance recorded: {account_id} → {month_str}")
        except Exception as e:
            logger.debug(f"[PAPER] Rebalance tracking write failed: {e}")

    def _normalize_news_events_for_strategies(
        self,
        events: Optional[List[Dict[str, Any]]],
    ) -> List[Dict[str, Any]]:
        normalized: List[Dict[str, Any]] = []
        for event in events or []:
            impact = str(event.get("impact") or "").capitalize()
            if impact != "High":
                continue

            raw_time = event.get("date") or event.get("time")
            event_iso = ""
            if isinstance(raw_time, datetime):
                dt = raw_time if raw_time.tzinfo else raw_time.replace(tzinfo=timezone.utc)
                event_iso = dt.astimezone(timezone.utc).isoformat()
            elif isinstance(raw_time, str) and raw_time:
                try:
                    dt = datetime.fromisoformat(raw_time.replace("Z", "+00:00"))
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    event_iso = dt.astimezone(timezone.utc).isoformat()
                except Exception:
                    event_iso = raw_time

            if not event_iso:
                continue

            normalized.append({
                "title": event.get("title", ""),
                "country": str(event.get("country") or event.get("currency") or "").upper(),
                "impact": impact,
                "date": event_iso,
            })
        return normalized

    async def _get_cached_candles_for_runtime(
        self,
        symbol: str,
        timeframe_name: str,
        candle_cache: Dict[str, Optional["pd.DataFrame"]],
    ) -> Optional["pd.DataFrame"]:
        from strategies.strategy_factory import StrategyFactory

        tf_const = StrategyFactory.get_mt5_timeframe_constant(timeframe_name)
        if tf_const is None:
            return None

        count = StrategyFactory.get_runtime_bar_count(timeframe_name)
        cache_key = f"{symbol}_{timeframe_name}_{count}"
        if cache_key not in candle_cache:
            candle_cache[cache_key] = await self._get_candles(symbol, tf_const, count)
        return candle_cache.get(cache_key)

    async def _build_strategy_runtime_kwargs(
        self,
        db,
        account_id: str,
        strategy_name: str,
        symbol: str,
        candle_cache: Dict[str, Optional["pd.DataFrame"]],
        news_events: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        from strategies.strategy_factory import StrategyFactory

        runtime_spec = StrategyFactory.get_runtime_spec(strategy_name)
        extra_kwargs: Dict[str, Any] = {"wall_clock_utc": _clock("scan", account_id, symbol)}

        for kwarg_name, timeframe_name in runtime_spec.get("timeframes", {}).items():
            df_extra = await self._get_cached_candles_for_runtime(symbol, timeframe_name, candle_cache)
            if isinstance(df_extra, pd.DataFrame) and not df_extra.empty:
                extra_kwargs[kwarg_name] = df_extra

        basket_cfg = runtime_spec.get("basket")
        if basket_cfg:
            df_basket: Dict[str, "pd.DataFrame"] = {}
            basket_tf = basket_cfg.get("timeframe")
            for basket_symbol in basket_cfg.get("symbols", []):
                if basket_symbol == symbol:
                    continue
                basket_df = await self._get_cached_candles_for_runtime(
                    basket_symbol,
                    basket_tf,
                    candle_cache,
                )
                if isinstance(basket_df, pd.DataFrame) and not basket_df.empty:
                    df_basket[basket_symbol] = basket_df
            if df_basket:
                extra_kwargs[basket_cfg.get("kwarg", "df_basket")] = df_basket

        smt_cfg = runtime_spec.get("smt")
        if smt_cfg:
            smt_pair = StrategyFactory.get_smt_pair(strategy_name, symbol)
            if smt_pair:
                smt_df = await self._get_cached_candles_for_runtime(
                    smt_pair,
                    smt_cfg.get("timeframe", "H4"),
                    candle_cache,
                )
                if isinstance(smt_df, pd.DataFrame) and not smt_df.empty:
                    extra_kwargs[smt_cfg.get("kwarg", "df_smt")] = smt_df

        if runtime_spec.get("requires_news_events"):
            extra_kwargs["news_events"] = news_events or []

        if runtime_spec.get("requires_last_rebalance_date"):
            extra_kwargs["last_rebalance_date"] = await self._get_momentum_last_rebalance(db, account_id, symbol)

        return extra_kwargs

    async def _check_signals(self) -> None:
        """
        Run strategy analysis for each running paper account.
        Logs ALL signals (BUY/SELL/HOLD) to paper_signal_logs.
        Opens paper positions only for actionable BUY/SELL signals.
        """
        from paper_trading.paper_engine import paper_engine

        db = self._db
        if db is None:
            return

        try:
            from strategies.strategy_factory import StrategyFactory
            from strategies.base_strategy import Signal
        except Exception as _imp_err:
            logger.error(
                f"[PAPER] Strategy imports failed — skipping signal check: {_imp_err}",
                exc_info=True,
            )
            return

        try:
            accounts = await paper_engine.list_accounts(db)
        except Exception as _db_err:
            logger.error(f"[PAPER] Cannot load accounts: {_db_err}", exc_info=True)
            return
        _rust_seen(("accounts",), accounts)

        running = [a for a in accounts if a.get("is_running")]
        if not running:
            logger.debug("[PAPER] No running accounts — skip signal check")
            return

        logger.info(
            f"[PAPER] Signal check: {len(running)} running account(s) — "
            + ", ".join(f"{a.get('strategy','')}[{','.join(a.get('symbols',[]))}]" for a in running)
        )

        # Refresh USDJPY rate at the start of every signal cycle so JPY lot sizes
        # use the current market rate (not the stale default 155.0)
        try:
            from paper_trading.paper_engine import update_usdjpy_rate
            _usdjpy_df = await self._get_candles("USDJPY", 5, 5)
            if _usdjpy_df is not None and not _usdjpy_df.empty:
                update_usdjpy_rate(float(_usdjpy_df["close"].iloc[-1]))
        except Exception:
            pass

        # Fetch ForexFactory news events (shared cache, async)
        # MACRO_NEWS_SNIPER's internal urllib fetcher gets HTTP 429 in Docker,
        # so we fetch once here and pass via kwargs.
        _news_events: List[Dict] = []
        try:
            import time as _time
            _FF_URL   = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
            _LOCAL_URL = "http://127.0.0.1:8000/api/economic-calendar/events"
            _now_t    = _clock("news").timestamp()
            if not hasattr(self, "_news_cache"):
                self._news_cache = {"events": [], "fetched_at": 0.0, "retry_after": 0.0}
            _cache = self._news_cache
            _ttl = 1800  # 30 min normal TTL
            _need_refresh = (_now_t - _cache["fetched_at"] > _ttl) and (_now_t > _cache.get("retry_after", 0))
            if _need_refresh:
                _fetched = False
                async with aiohttp.ClientSession() as _sess:
                    # Try 1: ForexFactory direct
                    try:
                        async with _sess.get(_FF_URL, timeout=aiohttp.ClientTimeout(total=10)) as _resp:
                            if _resp.status == 200:
                                _all_events = await _resp.json()
                                _news_events = [e for e in _all_events if e.get("impact") == "High"]
                                _cache.update({"events": _news_events, "fetched_at": _now_t, "retry_after": 0})
                                logger.info(f"[PAPER] ForexFactory news refreshed: {len(_news_events)} high-impact events")
                                _fetched = True
                            else:
                                logger.debug(f"[PAPER] ForexFactory returned {_resp.status}")
                    except Exception:
                        pass
                    # Try 2: local backend API (avoids rate-limit)
                    if not _fetched:
                        try:
                            async with _sess.get(_LOCAL_URL, timeout=aiohttp.ClientTimeout(total=5)) as _resp2:
                                if _resp2.status == 200:
                                    _data = await _resp2.json()
                                    _all_events = _data.get("events", [])
                                    _news_events = [e for e in _all_events if e.get("impact") == "High"]
                                    _cache.update({"events": _news_events, "fetched_at": _now_t, "retry_after": 0})
                                    logger.info(f"[PAPER] News via local API: {len(_news_events)} high-impact events")
                                    _fetched = True
                        except Exception:
                            pass
                    # Backoff on complete failure: retry in 5 min (not every 15s cycle)
                    if not _fetched:
                        _cache["retry_after"] = _now_t + 300
                        logger.warning("[PAPER] News fetch failed (429/timeout) — retry in 5 min")
                _news_events = _cache.get("events", [])
            else:
                _news_events = _cache.get("events", [])
        except Exception as _nws_err:
            logger.debug(f"[PAPER] News fetch error: {_nws_err}")
            _news_events = getattr(self, "_news_cache", {}).get("events", [])
        _rust_seen(("news",), dict(getattr(self, "_news_cache", {})))

        normalized_news_events = self._normalize_news_events_for_strategies(_news_events)
        try:   # a broken research module must not stop the 31 other strategies
            from strategies.implementations.research_rules_strategy import (
                LONG_M15 as _RESEARCH_LONG, M1_RULES as _RESEARCH_M1, RULES as _RESEARCH)
        except Exception as _res_err:
            logger.error(f"[PAPER] Research rules unavailable: {_res_err}")
            _RESEARCH_LONG, _RESEARCH_M1, _RESEARCH = set(), set(), {}
        runtime_candle_cache: Dict[str, Optional["pd.DataFrame"]] = {}

        for account in running:
            account_strategy = account.get("strategy", "")
            symbols       = account.get("symbols", [])
            account_id    = account.get("account_id", "")
            assignments   = account.get("assignments") or {}   # "best strategy a symbol" account: {symbol: strategy}

            for symbol in symbols:
                strategy_name = assignments.get(symbol, account_strategy)
                # Skip disabled strategies entirely
                if StrategyFactory.base_name(strategy_name) in PAPER_DISABLED_STRATEGIES:
                    logger.debug(f"[PAPER] {strategy_name} is disabled — skipping {symbol}")
                    continue
                try:
                    logger.debug(f"[PAPER] Scanning {strategy_name} / {symbol} ...")

                    # Pre-compute timeframes once per symbol (needed for all signal log calls)
                    _sig_tfs = StrategyFactory.get_strategy_timeframes(strategy_name)
                    # One read per symbol and cycle for every account, as live: 31 accounts read the same 300 bars
                    # each minute, about 540 bridge requests, and the bridge timed out ~3 000 times a day.
                    df_m15 = await self._get_cached_candles_for_runtime(symbol, "M15", runtime_candle_cache)
                    if df_m15 is not None:
                        df_m15 = df_m15.copy()   # a strategy adding a column must not change the next one's bars
                    if df_m15 is None or df_m15.empty:
                        msg = (
                            f"No M15 candle data for {symbol}. "
                            "Check: 1) symbol name matches MT5 exactly, "
                            "2) MT5 bridge is running, "
                            "3) symbol is in Market Watch."
                        )
                        logger.warning(f"[PAPER] {msg}")
                        await self._log_paper_signal(
                            db, account_id, strategy_name, symbol,
                            "HOLD", 0, 0, False, msg, [],
                            timeframes=_sig_tfs,
                        )
                        continue

                    # One analysis per closed bar, like the validation. Re-running each
                    # minute burned daily caps on the same setup.
                    bar_key = (account_id, strategy_name, symbol)
                    bar_stamp = df_m15.index[-1]
                    if strategy_name in _RESEARCH_M1:   # the M1 rules decide on every closed M1 bar
                        df_bar = await self._get_cached_candles_for_runtime(symbol, "M1", runtime_candle_cache)
                        if df_bar is None or df_bar.empty:
                            continue
                        bar_stamp = df_bar.index[-1]
                    if self._last_analyzed_bar.get(bar_key) == bar_stamp:
                        continue
                    self._last_analyzed_bar[bar_key] = bar_stamp

                    # Build indicators dict expected by strategies that use the
                    # legacy analyze(df, index, indicators, **kwargs) signature
                    # (e.g. TRADING_SASHA).  Strategies with the newer signature
                    # ignore unknown kwargs via **kwargs.
                    _last = df_m15.iloc[-1]
                    def _safe(col: str):
                        v = _last.get(col) if hasattr(_last, "get") else getattr(_last, col, None)
                        import math
                        return float(v) if v is not None and not (isinstance(v, float) and math.isnan(v)) else None
                    _indicators = {
                        "atr":    _safe("atr"),
                        "sma_20": _safe("sma_20"),
                        "sma_50": _safe("sma_50"),
                        "rsi":    _safe("rsi"),
                        # Empty SMC lists — strategy will compute them from df itself
                        "fvg_bullish": [], "fvg_bearish": [],
                        "ob_bullish":  [], "ob_bearish":  [],
                        "bos": [], "mss": [], "sweeps": [],
                    }

                    if strategy_name in _RESEARCH_LONG or strategy_name.startswith("LAB_"):
                        df_m15 = await self._research_m15(symbol, df_m15)
                        if df_m15 is None:   # long history unreadable: asked again next cycle
                            self._last_analyzed_bar.pop(bar_key, None)
                            continue
                    market_data = {
                        "df":         df_m15,
                        "symbol":     symbol,
                        "timeframe":  15,
                        "index":      len(df_m15) - 1,
                        "indicators": _indicators,
                    }
                    extra_kwargs = await self._build_strategy_runtime_kwargs(
                        db=db,
                        account_id=account_id,
                        strategy_name=strategy_name,
                        symbol=symbol,
                        candle_cache=runtime_candle_cache,
                        news_events=normalized_news_events,
                    )
                    missing = StrategyFactory.missing_runtime_inputs(strategy_name, symbol, extra_kwargs)
                    if missing:   # without them the strategy reads M15 bars instead: other trades (live JUAN, 2026-11-17/18)
                        self._last_analyzed_bar.pop(bar_key, None)   # asked again next cycle
                        logger.warning(f"[PAPER] {strategy_name}/{symbol}: {'/'.join(missing)} bars missing or short, not analysed")
                        continue

                    strategy = StrategyFactory.create(strategy_name, symbol, 15)
                    sig_timeframes = StrategyFactory.get_strategy_timeframes(strategy_name) if strategy else []
                    if not strategy:
                        available = StrategyFactory.list_strategies()
                        msg = (
                            f"Strategy '{strategy_name}' not found in registry. "
                            f"Available: {available}"
                        )
                        logger.error(f"[PAPER] {msg}")
                        await self._log_paper_signal(
                            db, account_id, strategy_name, symbol,
                            "HOLD", 0, 0, False, msg, [],
                            timeframes=_sig_tfs,
                        )
                        continue

                    # Bar stamp like live and validation. True UTC here cut 2 h of M5 bars
                    # from strategies filtering on current_time (bars are broker server time).
                    extra_kwargs["current_time"] = df_m15.index[-1]
                    signal = await asyncio.to_thread(_analyze_as_paper, strategy, market_data, extra_kwargs, account_id)

                    # Ensure signal.symbol is set for correct _calc_volume() pip lookup
                    if not getattr(signal, "symbol", None):
                        signal.symbol = symbol

                    sig_value   = signal.signal.value   # "BUY" | "SELL" | "HOLD"
                    confidence  = signal.confidence or 0
                    entry_price = signal.entry_price or float(df_m15.iloc[-1]["close"])
                    reasons     = getattr(signal, "reasons", []) or []
                    reason_str  = " | ".join(reasons[:4]) if reasons else "No setup detected"

                    logger.debug(
                        f"[PAPER] {strategy_name}/{symbol} → {sig_value} "
                        f"conf={confidence:.1f}% | {reason_str[:120]}"
                    )

                    # ── HOLD: log and skip ────────────────────────────────────
                    if signal.signal == Signal.HOLD:
                        await self._log_paper_signal(
                            db, account_id, strategy_name, symbol,
                            "HOLD", confidence, entry_price, False, reason_str, reasons,
                            timeframes=sig_timeframes,
                        )
                        continue

                    now = _clock("gates", account_id, symbol)
                    if not strategy.validate_signal(signal):   # same check as live before any order
                        await self._log_paper_signal(
                            db, account_id, strategy_name, symbol,
                            sig_value, confidence, entry_price, False,
                            "Rejected: invalid signal (SL or TP missing or on the wrong side, or confidence under 40)",
                            reasons, timeframes=sig_timeframes,
                        )
                        continue

                    # The AI regime pilot's account only (ai_pilot/regime_agent.py); Rust: paper::ai_regime_gate.
                    regime_refusal, regime_mult = ai_regime_gate(account, symbol, sig_value, now)
                    if regime_refusal:
                        await self._log_paper_signal(
                            db, account_id, strategy_name, symbol,
                            sig_value, confidence, entry_price, False, regime_refusal, reasons,
                            timeframes=sig_timeframes,
                        )
                        await self._follow_signal(db, account_id, strategy_name, symbol, signal, "ai_regime", now=now)
                        continue

                    if _market_closed(symbol, now):
                        await self._log_paper_signal(
                            db, account_id, strategy_name, symbol,
                            sig_value, confidence, entry_price, False,
                            f"Rejected: market closed for {symbol}", reasons,
                            timeframes=sig_timeframes,
                        )
                        continue

                    entry_block = _ftmo_entry_block(symbol, normalized_news_events, now)
                    if entry_block:
                        await self._log_paper_signal(
                            db, account_id, strategy_name, symbol,
                            sig_value, confidence, entry_price, False,
                            f"Rejected: {entry_block}", reasons,
                            timeframes=sig_timeframes,
                        )
                        await self._follow_signal(db, account_id, strategy_name, symbol, signal, "news", now=now)
                        continue

                    # ── BUY / SELL: duplicates as live (signal_validator.duplicate_window): the same strategy,
                    # symbol and side are refused for 15 min after an execution.
                    sig_key = (account_id, strategy_name, symbol, sig_value)
                    done_at = self._executed_at.get(sig_key)
                    if done_at and (now - done_at).total_seconds() < self.DUPLICATE_WINDOW:
                        await self._log_paper_signal(
                            db, account_id, strategy_name, symbol,
                            sig_value, confidence, entry_price,
                            False, f"Duplicate signal: executed {int((now - done_at).total_seconds())} s ago "
                                   f"(live waits {self.DUPLICATE_WINDOW} s)", reasons,
                            timeframes=sig_timeframes,
                        )
                        continue
                    # ── DB-level guard: also check MongoDB to prevent race conditions ───
                    open_pos = await paper_engine.get_open_positions(db, account_id)
                    if any(p["symbol"] == symbol for p in open_pos):
                        await self._log_paper_signal(
                            db, account_id, strategy_name, symbol,
                            sig_value, confidence, entry_price,
                            False, f"Position already open on {symbol} (DB check)", reasons,
                            timeframes=sig_timeframes,
                        )
                        await self._follow_signal(db, account_id, strategy_name, symbol, signal, "position_open", now=now)
                        continue
                    # The live rule, applied to each account on its own (owner, 2026-11-11): at most
                    # 3 positions open, 2 JPY pairs, 1 GBP pair, no symbol correlated above 0.70.
                    rule = self._position_rule(symbol, sig_value, open_pos)
                    if not rule["allowed"]:
                        await self._log_paper_signal(
                            db, account_id, strategy_name, symbol,
                            sig_value, confidence, entry_price,
                            False, f"Rejected by the position rule: {rule['reason']}", reasons,
                            timeframes=sig_timeframes,
                        )
                        await self._follow_signal(db, account_id, strategy_name, symbol, signal, "position_rule", now=now)
                        continue


                    # Fill at the live price: ask for a BUY, bid for a SELL. signal.entry_price is
                    # a bar close or a theoretical level (Fib, FVG) that the market may not be at.
                    tick = await self._get_tick(symbol)
                    if not tick:
                        await self._log_paper_signal(
                            db, account_id, strategy_name, symbol,
                            sig_value, confidence, entry_price, False,
                            f"Rejected: no live price for {symbol}", reasons,
                            timeframes=sig_timeframes,
                        )
                        continue
                    actual_entry = float(tick["ask"] if sig_value == "BUY" else tick["bid"])
                    sl_price = signal.stop_loss or 0
                    tp_price = signal.take_profit or 0

                    # Reject if current market already breaches SL
                    if sl_price > 0:
                        if sig_value == "BUY" and actual_entry <= sl_price:
                            await self._log_paper_signal(
                                db, account_id, strategy_name, symbol,
                                sig_value, confidence, actual_entry, False,
                                f"Rejected: market {actual_entry:.5f} already at/below SL {sl_price:.5f}",
                                reasons,
                                timeframes=sig_timeframes,
                            )
                            continue
                        if sig_value == "SELL" and actual_entry >= sl_price:
                            await self._log_paper_signal(
                                db, account_id, strategy_name, symbol,
                                sig_value, confidence, actual_entry, False,
                                f"Rejected: market {actual_entry:.5f} already at/above SL {sl_price:.5f}",
                                reasons,
                                timeframes=sig_timeframes,
                            )
                            continue

                    # Reject if current market already breaches TP
                    if tp_price > 0:
                        if sig_value == "BUY" and actual_entry >= tp_price:
                            await self._log_paper_signal(
                                db, account_id, strategy_name, symbol,
                                sig_value, confidence, actual_entry, False,
                                f"Rejected: market {actual_entry:.5f} already at/above TP {tp_price:.5f}",
                                reasons,
                                timeframes=sig_timeframes,
                            )
                            continue
                        if sig_value == "SELL" and actual_entry <= tp_price:
                            await self._log_paper_signal(
                                db, account_id, strategy_name, symbol,
                                sig_value, confidence, actual_entry, False,
                                f"Rejected: market {actual_entry:.5f} already at/below TP {tp_price:.5f}",
                                reasons,
                                timeframes=sig_timeframes,
                            )
                            continue

                    # ── Sentiment filter (Tâche 1 — FinDPO-lite) ─────────────
                    volume_multiplier = 1.0
                    try:
                        from sentiment_filter import get_sentiment_filter
                        sentiment = await get_sentiment_filter().evaluate(
                            symbol=symbol,
                            direction=sig_value,
                            strategy_name=strategy_name,
                        )
                        _rust_seen(("sentiment", symbol, sig_value, strategy_name), sentiment)
                        if sentiment["decision"] == "BLOCK":
                            await self._log_paper_signal(
                                db, account_id, strategy_name, symbol,
                                sig_value, confidence, actual_entry, False,
                                f"Sentiment filter BLOCK: score={sentiment['score']:+.2f} "
                                f"({sentiment['reason']})",
                                reasons,
                                timeframes=sig_timeframes,
                            )
                            await self._follow_signal(db, account_id, strategy_name, symbol, signal, "sentiment", tick, now)
                            continue
                        volume_multiplier = sentiment["volume_multiplier"] * regime_mult
                    except Exception as e:
                        logger.warning(f"Sentiment filter error: {e} — trade bloqué par précaution")
                        continue

                    # Audit P2 and P3, as live's trade_executor: a spread spike, or a round trip over 15 % of the stop.
                    if sl_price > 0:
                        real_stop = abs(actual_entry - sl_price)
                        spread = max(float(tick["ask"]) - float(tick["bid"]), 0.0)
                        share = cost_share_of_stop(symbol, actual_entry, sl_price,
                                                   server_time(now).hour)
                        if spread > MAX_SPREAD_SHARE_OF_STOP * real_stop or share > MAX_COST_SHARE_OF_STOP:
                            await self._log_paper_signal(
                                db, account_id, strategy_name, symbol,
                                sig_value, confidence, actual_entry, False,
                                f"Rejected: spread {spread:.5g}, costs {share:.0%} of the stop {real_stop:.5g} "
                                f"(max {MAX_SPREAD_SHARE_OF_STOP:.0%} and {MAX_COST_SHARE_OF_STOP:.0%})",
                                reasons,
                                timeframes=sig_timeframes,
                            )
                            await self._follow_signal(db, account_id, strategy_name, symbol, signal, "cost", tick, now)
                            continue

                    volume   = self._calc_volume(account, signal, extra_kwargs.get("df_h4"), current_symbol=symbol, actual_entry=actual_entry)
                    if volume <= 0:
                        await self._log_paper_signal(
                            db, account_id, strategy_name, symbol,
                            sig_value, confidence, actual_entry, False,
                            "Rejected: minimum lot above the risk limit, or size unknown", reasons,
                            timeframes=sig_timeframes,
                        )
                        continue
                    if volume_multiplier != 1.0:
                        volume = max(0.01, round(volume * volume_multiplier, 2))
                        logger.info(
                            f"[PAPER] Sentiment filter REDUCE ×{volume_multiplier} → volume={volume} ({symbol})"
                        )
                    logger.info(
                        f"[PAPER] _calc_volume input: account_id={account_id} "
                        f"account.risk_pct={account.get('risk_pct', 'MISSING')} "
                        f"account.balance={account.get('balance', 'MISSING')}"
                        f" signal.stop_loss={getattr(signal, 'stop_loss', 'MISSING')}"
                        f" signal.entry_price={getattr(signal, 'entry_price', 'MISSING')}"
                        f" → volume={volume}"
                    )
                    sig_data = {
                        "symbol":          symbol,
                        "action":          sig_value,
                        "entry_price":     actual_entry,
                        "stop_loss":       sl_price,
                        "take_profit":     tp_price,
                        "volume":          volume,
                        "strategy":        strategy_name,
                        "confidence":      confidence,
                        "signal_metadata": getattr(signal, "metadata", {}) or {},
                        "signal_reasons":  reasons,
                    }

                    position = await paper_engine.open_position(db, account_id, sig_data)
                    if position:
                        opened_at = datetime.fromisoformat(position["opened_at"])
                        _rust_seen(("clock", "opened", account_id, symbol), opened_at)
                        self._executed_at[sig_key] = opened_at
                        await self._follow_signal(db, account_id, strategy_name, symbol, signal, "taken", tick, opened_at)
                        position.pop("_id", None)
                        acc_data = await paper_engine.get_account(db, account_id)
                        balance  = acc_data.get("balance", 0) if acc_data else 0
                        async with aiohttp.ClientSession() as sess:
                            await _send_paper_open_notification(sess, position, balance)

                        # Compute RR ratio from SL/TP distances
                        rr = 0.0
                        if sl_price > 0 and tp_price > 0 and actual_entry > 0:
                            sl_dist = abs(actual_entry - sl_price)
                            tp_dist = abs(tp_price - actual_entry)
                            if sl_dist > 0:
                                rr = round(tp_dist / sl_dist, 2)

                        exec_reason = f"Order opened | {reason_str}"

                        await self._log_paper_signal(
                            db, account_id, strategy_name, symbol,
                            sig_value, confidence, actual_entry,
                            True, exec_reason, reasons,
                            stop_loss=sl_price,
                            take_profit=tp_price,
                            rr_ratio=rr,
                            volume=volume,
                            timeframe="M15",
                            timeframes=_sig_tfs,
                            signal_metadata=getattr(signal, "metadata", {}) or None,
                        )
                        logger.info(
                            f"[PAPER] Signal executed: {symbol} {sig_value} "
                            f"conf={confidence:.1f}% for {account_id}"
                        )

                        # FIX 4: Update rebalance date for MOMENTUM_CROSS_ASSET
                        if StrategyFactory.base_name(strategy_name) == "MOMENTUM_CROSS_ASSET":
                            now_utc = datetime.now(timezone.utc)
                            month_str = f"{now_utc.year}-{now_utc.month:02d}"
                            await self._set_momentum_last_rebalance(db, account_id, symbol, month_str)
                    else:
                        await self._log_paper_signal(
                            db, account_id, strategy_name, symbol,
                            sig_value, confidence, entry_price,
                            False, "Failed to open paper position", reasons,
                            timeframes=sig_timeframes,
                        )

                except Exception as e:
                    logger.warning(
                        f"[PAPER] Signal check error {symbol} / {strategy_name}: {e}",
                        exc_info=True,
                    )
                    await self._log_paper_signal(
                        db, account_id, strategy_name, symbol,
                        "HOLD", 0, 0, False,
                        f"Analysis error: {type(e).__name__}: {e}", [],
                        timeframes=_sig_tfs,  # toujours lié (ligne ~549), contrairement à sig_timeframes
                    )

    def _calc_volume(
        self,
        account:        Dict,
        signal,
        df_h4:          Optional["pd.DataFrame"] = None,
        current_symbol: str = "",
        actual_entry:   float = 0.0,
    ) -> float:
        """
        Volume calculation using proper per-symbol pip specs.

        Formula: volume = risk_usd / (sl_pips × pip_value_per_lot + round-trip commission)
        With optional VolatilityRegimeFilter multiplier.
        actual_entry: the real fill price (may differ from signal.entry_price);
                      used so sl_dist matches the true executed price.
        """
        try:
            from paper_trading.paper_engine import _pip_size, _pip_value_per_lot

            # Same basis as live and validation: the current balance (owner's decision, 2026-11-05).
            balance   = account.get("balance", 10_000.0)
            # Legacy accounts have no initial_balance: no drawdown can be seen on them
            initial_balance = account.get("initial_balance", 0.0) or balance
            risk_pct  = min(account.get("risk_pct", 1.0), M15_MAX_RISK_PCT) / 100  # owner cap, whatever the form sent
            if balance < initial_balance:  # owner policy: 0.5 % in drawdown, same as live
                risk_pct = min(risk_pct, M15_RISK_DRAWDOWN_PCT / 100)
            # On the capital, not on gains, like live since 2026-11-06: above it paper sized 6-9 % bigger
            risk_usd  = min(balance, initial_balance) * risk_pct

            # Use actual fill price for sl_dist when provided, else signal entry
            entry = actual_entry if actual_entry > 0 else (signal.entry_price or 0)

            # Guard: use stop_loss only if it's a meaningful non-zero price
            sl_raw = getattr(signal, "stop_loss", None) or 0

            sl_source = "signal"
            if not sl_raw or sl_raw <= 0:
                sl_dist = 0.0
                sl_source = "fallback"
                if df_h4 is not None and len(df_h4) >= 14 and entry > 0:
                    try:
                        hl = df_h4["high"] - df_h4["low"]
                        hc = (df_h4["high"] - df_h4["close"].shift()).abs()
                        lc = (df_h4["low"]  - df_h4["close"].shift()).abs()
                        atr_h4 = float(pd.concat([hl, hc, lc], axis=1).max(axis=1).rolling(14).mean().iloc[-1])
                        if atr_h4 > 0:
                            sl_dist = atr_h4 * 2.0  # 2× H4 ATR — conservative lot sizing
                            sl_source = "h4_atr"
                    except Exception:
                        pass
                if sl_dist <= 0 and entry > 0:
                    sl_dist = entry * 0.01  # 1% of price fallback
                    sl_source = "price_1pct"
            else:
                # Same floor as live, so a tiny stop cannot make the lot explode. In price units:
                # the pip sizes of the paper tables differ from the live ones (XAUUSD 0.01 / 0.10).
                from trading.risk_manager import RiskManager
                sl_symbol = getattr(signal, "symbol", "") or current_symbol or ""
                min_dist = RiskManager._get_min_sl_pips(sl_symbol) * RiskManager._get_fallback_specs(sl_symbol)[2]
                sl_dist = max(abs(entry - sl_raw), min_dist)
                if sl_dist > abs(entry - sl_raw):
                    sl_source = "min_stop"

            if sl_dist < 1e-8:
                logger.warning(
                    f"[PAPER] _calc_volume: sl_dist=0 for {current_symbol} "
                    f"balance={balance} risk_pct={risk_pct*100}%: no size"
                )
                return 0.0

            # Prefer signal.symbol, fall back to current_symbol from the loop
            symbol   = getattr(signal, "symbol", "") or current_symbol or ""
            ps       = _pip_size(symbol)
            sl_pips  = sl_dist / ps
            pip_val  = _pip_value_per_lot(symbol, entry)

            stop_usd = sl_pips * pip_val
            # The round-trip commission is lost with the stop, so inside the limit, like live
            per_lot  = stop_usd + commission_per_lot(symbol, entry)

            raw_vol  = risk_usd / per_lot if stop_usd > 0 else 0.01

            # Apply volatility regime multiplier
            regime_mult = 1.0
            try:
                from strategies.implementations.volatility_regime_filter import (
                    get_regime_multiplier,
                )
                # Owner policy caps risk at 1 %: the regime may reduce a trade, never enlarge it.
                regime_mult = min(get_regime_multiplier(df_h4), 1.0)
                raw_vol    = raw_vol * regime_mult
            except Exception:
                pass

            # No fixed lot cap, like live: the risk alone sizes the lot (owner, 2026-11-18).
            # Down, never up: rounding up put the risk above the owner's cap (1.11 % measured).
            final_vol = max(0.01, math.floor(round(raw_vol * 100, 8)) / 100)

            # Same rule as live: the minimum lot must not override the risk limit.
            if final_vol * per_lot > risk_usd * (1 + 1e-6):
                logger.warning(
                    f"[PAPER] {symbol}: {final_vol} lot would risk ${final_vol * per_lot:.2f}, "
                    f"limit ${risk_usd:.2f}: trade refused"
                )
                return 0.0

            logger.info(
                f"[PAPER] _calc_volume | sym={symbol} "
                f"balance=${balance} risk={risk_pct*100:.1f}% "
                f"entry={entry} sl_dist={sl_dist:.5g} sl_src={sl_source}"
                f" sl_pips={sl_pips:.1f} pip_val=${pip_val:.3f}"
                f" risk_usd=${risk_usd:.2f} raw_vol={raw_vol:.4f}"
                f" regime_mult={regime_mult} → final={final_vol}"
            )
            return final_vol
        except Exception as e:
            logger.warning(
                f"[PAPER] _calc_volume EXCEPTION: no size "
                f"for symbol={getattr(signal, 'symbol', current_symbol)}: {e}"
            )
            return 0.0

    # ── Market data fetch (same pattern as live_trading_engine._get_market_data) ──

    async def get_candles(
        self, symbol: str, timeframe: int, count: int = 300
    ) -> Optional["pd.DataFrame"]:
        return await self._get_candles(symbol, timeframe, count)

    async def _get_candles(
        self, symbol: str, timeframe: int, count: int = 300, start_pos: int = 0
    ) -> Optional["pd.DataFrame"]:
        """
        Fetch OHLCV candles and build a fully-featured DataFrame.
        Uses self._mt5_conn.mt5 (bridge or direct) — same as live_trading_engine.
        Falls back to bridge HTTP URL from settings if no connection is available.
        """
        rates = None
        asked = False

        # ── Path 1: use the MT5ConnectionManager (preferred) ─────────────────
        if self._mt5_conn is not None:
            mt5_mod = getattr(self._mt5_conn, "mt5", None)
            if mt5_mod is not None:
                asked = True
                try:
                    if getattr(self._mt5_conn, "is_bridge_mode", False):
                        rates = await mt5_mod.copy_rates_from_pos(symbol, timeframe, start_pos, count)
                    else:
                        rates = mt5_mod.copy_rates_from_pos(symbol, timeframe, start_pos, count)
                except Exception as e:
                    logger.warning(f"[PAPER] MT5 candle fetch error {symbol}/tf={timeframe}: {e}")
                _rust_seen(("copy_rates_from_pos", symbol, timeframe, start_pos, count), rates)

        # ── Path 2: direct HTTP to bridge, only without a connection manager ──
        # With one it is the same bridge: asking again right after its timeout only queued more work on it.
        if not asked and (rates is None or (isinstance(rates, list) and len(rates) == 0)):
            bridge_url = _settings.bridge_url

            try:
                async with aiohttp.ClientSession() as s:
                    async with s.post(
                        f"{bridge_url}/mt5/copy_rates_from_pos",
                        json={"symbol": symbol, "timeframe": timeframe,
                              "start_pos": start_pos, "count": count},
                        timeout=aiohttp.ClientTimeout(total=15),
                    ) as r:
                        if r.status == 200:
                            data  = await r.json()
                            rates = data.get("rates", [])
                        else:
                            detail = f"HTTP {r.status}"
                            try:
                                err = await r.json()
                                detail = err.get("detail", detail)
                            except Exception:
                                pass
                            logger.warning(
                                f"[PAPER] Bridge returned error for {symbol}/tf={timeframe}: {detail}"
                            )
            except Exception as e:
                logger.warning(f"[PAPER] HTTP candle fetch failed {symbol}/tf={timeframe}: {e}")

        if rates is None or (isinstance(rates, list) and len(rates) == 0):
            logger.warning(f"[PAPER] No candle data for {symbol} (tf={timeframe}, count={count})")
            return None

        # ── Build DataFrame with same structure as live_trading_engine ────────
        df = self._build_df(rates)

        # Audit P6 (anti look-ahead B3) : MT5 copy_rates_from_pos retourne la
        # bougie EN FORMATION en dernière ligne. Les stratégies lisent
        # .iloc[-1] en interne → le paper analysait une bougie incomplète,
        # divergeant du live (qui tronque via df_main.iloc[:-1]) et du
        # backtest. Les colonnes rolling étant causales, tronquer après
        # _build_df n'altère pas les valeurs des bougies clôturées.
        # Effets de bord acceptés : le taux USDJPY (:462) et le tick
        # synthétique de secours (:1509) utilisent désormais la clôture de la
        # dernière M5 clôturée (≤5 min de retard, chemins de repli uniquement)
        # et le RSI D1 (:1245) n'est plus pollué par la bougie du jour en
        # formation.
        if df is not None and len(df) >= 2 and start_pos == 0:   # an older page has no forming bar
            df = df.iloc[:-1]
        return df

    BRIDGE_MAX_BARS = 5000   # mt5_bridge_service caps every copy_rates request

    async def _get_candles_long(self, symbol: str, timeframe: int, count: int) -> Optional["pd.DataFrame"]:
        """More bars than one bridge request gives: pages from the newest back, oldest first, the forming bar last.
        OHLC only (the indicator columns restart on each page)."""
        pages = []
        for start in range(0, count + 1, self.BRIDGE_MAX_BARS):
            page = await self._get_candles(symbol, timeframe, min(self.BRIDGE_MAX_BARS, count + 1 - start), start_pos=start)
            if page is None or page.empty:
                break
            pages.append(page)
            if len(page) < min(self.BRIDGE_MAX_BARS, count + 1 - start) - 1:
                break   # the terminal has no older bars
        if not pages:
            return None
        df = pd.concat(pages[::-1]).sort_index()
        return df[~df.index.duplicated(keep="last")].iloc[-count:]

    @staticmethod
    def _build_df(rates) -> Optional["pd.DataFrame"]:
        """
        Convert raw rates list to a DataFrame with indicators.
        Mirrors live_trading_engine._get_market_data() column building.
        """
        try:
            times, opens, highs, lows, closes, volumes = [], [], [], [], [], []
            for r in rates:
                if isinstance(r, dict):
                    times.append(r["time"])
                    opens.append(float(r["open"]))
                    highs.append(float(r["high"]))
                    lows.append(float(r["low"]))
                    closes.append(float(r["close"]))
                    volumes.append(r.get("tick_volume", 0))
                else:
                    # numpy structured array element
                    times.append(int(r["time"]))
                    opens.append(float(r["open"]))
                    highs.append(float(r["high"]))
                    lows.append(float(r["low"]))
                    closes.append(float(r["close"]))
                    volumes.append(int(r["tick_volume"]))

            # MT5 timestamps are epoch seconds in UTC.
            time_index = pd.to_datetime(times, unit="s", utc=True)
            df = pd.DataFrame({
                "time":   time_index,
                "open":   opens,
                "high":   highs,
                "low":    lows,
                "close":  closes,
                "volume": volumes,
            })
            df.index = time_index

            # ── Indicators expected by TRADING_SASHA ──────────────────────────
            df["sma_20"]   = df["close"].rolling(20).mean()
            df["sma_50"]   = df["close"].rolling(50).mean()
            df["ma"]       = df["sma_20"]
            df["ma_fast"]  = df["sma_20"]
            df["ma_slow"]  = df["sma_50"]

            delta     = df["close"].diff()
            gain      = delta.where(delta > 0, 0.0).ewm(com=13, adjust=False).mean()  # same RSI as live
            loss      = (-delta.where(delta < 0, 0.0)).ewm(com=13, adjust=False).mean()
            rs        = gain / loss.replace(0, 1e-10)
            df["rsi"] = 100 - (100 / (1 + rs))

            hl        = df["high"] - df["low"]
            hc        = (df["high"] - df["close"].shift()).abs()
            lc        = (df["low"]  - df["close"].shift()).abs()
            df["atr"] = pd.concat([hl, hc, lc], axis=1).max(axis=1).rolling(14).mean()

            return df

        except Exception as e:
            logger.warning(f"[PAPER] DataFrame build failed: {e}")
            return None

    # ── Core check logic ──────────────────────────────────────────────────────

    async def _check_all_positions(self) -> None:
        from paper_trading.paper_engine import paper_engine
        try:   # never leave the stops unwatched because of the research module
            from strategies.implementations.research_rules_strategy import RULES as _RESEARCH
        except Exception as _res_err:
            logger.error(f"[PAPER] Research rules unavailable: {_res_err}")
            _RESEARCH = {}

        db = self._db
        if db is None:
            return

        positions = await paper_engine.get_all_open_positions(db)
        if not positions:
            return

        # Gather unique symbols
        symbols = list({p["symbol"] for p in positions})

        # Fetch live prices for all symbols at once (sequential to avoid race)
        prices: Dict[str, Dict[str, float]] = {}
        for sym in symbols:
            tick = await self._get_tick(sym)
            if tick:
                prices[sym] = tick

        # Keep USDJPY rate fresh for JPY cross-pair pip_value calculations
        if "USDJPY" in prices:
            from paper_trading.paper_engine import update_usdjpy_rate
            update_usdjpy_rate(prices["USDJPY"]["bid"])

        if not prices:
            logger.warning("[PAPER] No live prices available — skipping SL/TP check")
            return

        # Check each position
        m1_cache: Dict[str, Any] = {}   # symbol -> (bars asked, M1 frame), this cycle
        async with aiohttp.ClientSession() as session:
            for pos in positions:
                sym  = pos["symbol"]
                tick = prices.get(sym)
                if not tick:
                    continue

                bid = tick.get("bid", 0.0)
                ask = tick.get("ask", 0.0)

                mark_price = bid if pos.get("action", "BUY").upper() == "BUY" else ask
                acct_id = pos.get("account_id", "")

                # The check's instant, for all of it: Rust's shadow decides this position at the same one.
                now = _clock("position", pos.get("account_id"), sym)
                # Bars closed since the last check first: touches between two checks, or the PC was off.
                replay = await self._replay_bars(session, db, pos, bid, ask, m1_cache, now)
                if replay == "closed":
                    continue
                if replay == "unknown" and self._gap_tries.get(pos["ticket"]):
                    continue   # a gap whose bars are not readable yet: checked_at kept, next cycle

                await paper_engine.update_unrealized_pnl(
                    db, pos["ticket"], mark_price, account_id=acct_id, now=now
                )

                close_reason = self._check_sl_tp(pos, bid, ask)

                # ── FIX 1: TRIPLE_RSI dynamic exit on RSI(4) > 60 ────────────
                if close_reason is None and pos.get("strategy") == "TRIPLE_RSI_MEAN_REVERSION":
                    rsi4_exit = await self._check_triple_rsi_exit(pos)
                    if rsi4_exit:
                        close_reason = "RSI4_ABOVE_60"

                if close_reason is None and self._time_exit_due(pos, now):
                    close_reason = "TIME_EXIT"

                if close_reason is None and pos.get("strategy") == "ICHIMOKU_XAU_H1" and await self._ichimoku_exit_due(pos):
                    close_reason = "TK_CROSS"

                if close_reason is None and pos.get("strategy") in _RESEARCH and await self._research_exit_due(pos):
                    close_reason = "RULE_EXIT"

                if close_reason is None and self._breakeven_due(pos, bid, ask):
                    await paper_engine.move_stop(db, pos["ticket"], pos["entry_price"], account_id=acct_id)
                    logger.info(f"[PAPER] Stop moved to the entry: {sym} #{pos['ticket']}")

                if close_reason:
                    exit_price = bid if pos["action"] == "BUY" else ask
                    # A stop or a target is an order at the broker: filled at its level, unless the market
                    # has just reopened beyond it (gap: filled at the first price).
                    if close_reason in ("SL", "TP") and self._bars_fresh(m1_cache, sym, now):
                        exit_price = pos["stop_loss"] if close_reason == "SL" else pos["take_profit"]
                    await self._close_and_notify(
                        session, db, pos, exit_price, close_reason, bid, ask, closed_at=now
                    )

    # Owner, 2026-11-11: 3 positions per paper account. Not settings.max_positions: backend/.env sets it to 5,
    # and live caps it at risk_manager.MAX_SIMULTANEOUS (3 since the same day).
    PAPER_MAX_POSITIONS = 3

    @classmethod
    def _position_rule(cls, symbol: str, action: str, open_positions: List[Dict]) -> Dict:
        """Same check as live (risk_manager._check_correlation) on one paper account's open positions."""
        from correlation_manager import correlation_manager

        return correlation_manager.can_open_position_advanced(
            new_symbol=symbol,
            new_direction=action,
            open_positions=[{"symbol": p.get("symbol", ""), "direction": p.get("action", "BUY"),
                             "profit": p.get("unrealized_pnl", 0.0)} for p in open_positions],
            max_total=cls.PAPER_MAX_POSITIONS,
            max_jpy=2,
            max_gbp=1,
        )

    def _check_sl_tp(self, pos: Dict, bid: float, ask: float) -> Optional[str]:
        """
        Returns 'SL', 'TP' or None.

        BUY exits at BID  → TP hit when bid >= tp, SL hit when bid <= sl
        SELL exits at ASK  → TP hit when ask <= tp, SL hit when ask >= sl
        """
        action = pos.get("action", "BUY").upper()
        sl = pos.get("stop_loss",  0.0)
        tp = pos.get("take_profit", 0.0)

        if not sl and not tp:
            return None

        if action == "BUY":
            if tp > 0 and bid >= tp:
                return "TP"
            if sl > 0 and bid <= sl:
                return "SL"
        else:  # SELL
            if tp > 0 and ask <= tp:
                return "TP"
            if sl > 0 and ask >= sl:
                return "SL"
        return None

    @staticmethod
    def _time_exit_due(pos: Dict, now: Optional[datetime] = None) -> bool:
        """Has the server clock reached the exit time the signal asked for?"""
        at = (pos.get("signal_metadata") or {}).get("exit_server_time")
        return bool(at) and server_time(now or datetime.now(timezone.utc)) >= datetime.fromisoformat(at)

    @staticmethod
    def _breakeven_due(pos: Dict, bid: float, ask: float) -> bool:
        """Is the position far enough in profit to move its stop to the entry, as the signal asked?"""
        r_multiple = (pos.get("signal_metadata") or {}).get("breakeven_r")
        entry, stop = pos.get("entry_price", 0.0), pos.get("stop_loss", 0.0)
        if not r_multiple or not stop or stop == entry:
            return False
        gain = bid - entry if pos.get("action", "BUY").upper() == "BUY" else entry - ask
        return gain >= r_multiple * abs(entry - stop)

    async def _ichimoku_exit_due(self, pos: Dict) -> bool:
        """ICHIMOKU_XAU_H1 has no real target: it leaves when Tenkan is back across Kijun on a closed H1 bar."""
        from strategies.implementations.ichimoku_xau_h1_strategy import exit_due
        from strategies.strategy_factory import StrategyFactory

        h1 = StrategyFactory.get_mt5_timeframe_constant("H1")
        return exit_due(await self._get_candles(pos.get("symbol", ""), h1, 60), pos.get("action", "BUY"))

    async def _research_m15(self, symbol: str, df_m15: "pd.DataFrame") -> Optional["pd.DataFrame"]:
        """Long M15 history of the research rules, fetched again only once a new M15 bar has closed. None when
        it cannot be read: decided on the 300 bars the rules give other entries and exits than the research's."""
        from strategies.implementations.research_rules_strategy import M15_BARS

        last = df_m15.index[-1]
        held = self._research_long.get(symbol)
        if held is None or held[0] != last:
            prev = held[1] if held is not None else None
            if prev is not None and prev.index[-1] in df_m15.index:
                # Closed bars do not change: append the new ones. Reading the 24 000 again took 90 requests of
                # 5 000 bars at every M15 close, about 12 s of bridge time.
                new = df_m15[df_m15.index > prev.index[-1]]
                df = pd.concat([prev, new[prev.columns.intersection(new.columns)]]).iloc[-M15_BARS:]
            else:
                df = await self._get_candles_long(symbol, 15, M15_BARS)
                if df is None or df.empty or df.index[-1] != last:
                    return None
            held = self._research_long[symbol] = (last, df)
        return held[1]

    async def _research_exit_due(self, pos: Dict) -> bool:
        """A research rule closing its position on its own signal, read once per closed bar."""
        from strategies.implementations import research_rules_strategy as research

        name, symbol = pos.get("strategy", ""), pos.get("symbol", "")
        df_m15 = await self._get_candles(symbol, 15, 300)
        df_m1 = await self._get_candles(symbol, 1, research.M1_BARS) if name in research.M1_RULES else None
        bars = df_m1 if name in research.M1_RULES else df_m15
        if bars is None or bars.empty or df_m15 is None or df_m15.empty:
            return False
        if self._research_exit_seen.get(pos["ticket"]) == bars.index[-1]:
            return False
        if name in research.LONG_M15:
            df_m15 = await self._research_m15(symbol, df_m15)
            if df_m15 is None:   # asked again next cycle
                return False
        self._research_exit_seen[pos["ticket"]] = bars.index[-1]
        meta = pos.get("signal_metadata") or {}
        return await asyncio.to_thread(   # off the event loop, like the paper analyses
            research.exit_due, name, symbol, pos.get("action", "BUY"), meta.get("entry_bar"), df_m15, df_m1)

    CATCH_UP_AFTER = 180   # seconds since the last price check: beyond, the monitor was off

    async def _replay_bars(self, session, db, pos: Dict, bid: float, ask: float, m1_cache: Dict[str, Any],
                           now: datetime) -> str:
        """Stops, targets and time exits on the M1 bars closed since the position's last price check, filled as
        the broker fills them: at the level, or at the open of a bar that gapped through it. Covers the touches
        between two checks of 15 s and any time the monitor was off (PC off, restart).
        Returns 'closed', 'none' (nothing hit) or 'unknown' (bars not readable now)."""
        try:
            opened = datetime.fromisoformat(pos.get("opened_at"))
            since = datetime.fromisoformat(pos.get("checked_at") or pos.get("opened_at"))
        except (TypeError, ValueError):
            return "none"
        opened, since = (x if x.tzinfo else x.replace(tzinfo=timezone.utc) for x in (opened, since))
        symbol = pos["symbol"]
        # shortcut: MT5 keeps about 70 days of M1; a longer gap is replayed from what is left
        count = min(int((now - since).total_seconds() // 60) + 3, 99_000)
        held = m1_cache.get(symbol)
        if held is None or held[0] < count:
            held = m1_cache[symbol] = (count, await self._get_candles_long(symbol, 1, count))
        df = held[1]
        if df is None or df.empty:
            if (now - since).total_seconds() < self.CATCH_UP_AFTER:
                return "unknown"   # the live price check still runs this cycle
            tries = self._gap_tries[pos["ticket"]] = self._gap_tries.get(pos["ticket"], 0) + 1
            if tries > 20:   # about 5 minutes: give up the gap rather than leave the stop unwatched
                logger.error(f"[PAPER] Gap replay abandoned for {symbol} #{pos.get('ticket')}: no M1 bars")
                return "none"
            logger.warning(f"[PAPER] Gap replay: no M1 bars for {symbol} #{pos.get('ticket')}, retry next cycle")
            return "unknown"
        # from the minute of the last check, never a minute that began before the entry
        start = max(server_time(since).replace(second=0, microsecond=0),
                    server_time(opened).replace(second=0, microsecond=0) + pd.Timedelta(minutes=1))
        bars = df[df.index.tz_localize(None) >= start]
        hit = replay_exit(pos, bars, max(ask - bid, 0.0))
        if hit is None:
            return "none"
        reason, price, at = hit
        late = (now - since).total_seconds() >= self.CATCH_UP_AFTER
        logger.info(f"[PAPER] Bar replay: {symbol} #{pos.get('ticket')} {reason} at {price} on the {at} bar"
                    + (f" (monitor off since {since.isoformat()})" if late else ""))
        await self._close_and_notify(session, db, pos, price, f"{reason}_GAP" if late else reason, bid, ask,
                                     closed_at=from_server_time(at))
        return "closed"

    async def _follow_signal(self, db, account_id: str, strategy_name: str, symbol: str, signal, gate: str,
                             tick: Optional[Dict[str, float]] = None, now: Optional[datetime] = None) -> None:
        """Follow a BUY/SELL to its exit, taken or refused by a gate (news, position open, position rule, sentiment),
        so the refused ones can be held against the taken ones (forward_test.signal_outcomes). Filled at the price of
        the moment like a paper order; its exit is found later on M1 bars (_resolve_followed). Never stops the scan."""
        try:
            side = signal.signal.value
            key = (account_id, strategy_name, symbol, side, gate)
            now = now or datetime.now(timezone.utc)   # the gate's instant, the opening's when taken: Rust's too
            last = self._followed_at.get(key)
            if last and (now - last).total_seconds() < self.DUPLICATE_WINDOW:
                return   # an M1 rule repeats a refused signal every minute: one trade, not fifteen
            tick = tick or await self._get_tick(symbol, retries=1)
            if not tick:
                return
            sign = 1 if side == "BUY" else -1
            entry = float(tick["ask"] if sign > 0 else tick["bid"])
            stop, target = float(signal.stop_loss or 0.0), float(signal.take_profit or 0.0)
            if not stop or not target or (entry - stop) * sign <= 0 or (target - entry) * sign <= 0:
                return   # the price is already past a level: paper would not open it either
            self._followed_at[key] = now
            meta = getattr(signal, "metadata", None) or {}
            await db[self.SIGNAL_OUTCOMES_COL].insert_one({
                "account_id": account_id, "strategy": strategy_name, "symbol": symbol, "action": side, "gate": gate,
                "entry_price": entry, "stop_loss": stop, "initial_stop": stop, "take_profit": target,
                "spread": max(float(tick["ask"]) - float(tick["bid"]), 0.0),
                "signal_metadata": {k: meta[k] for k in ("breakeven_r", "exit_server_time") if meta.get(k)},
                "opened_at": now.isoformat(),
                # replayed from the next server-clock minute, as the gap replay does for positions
                "next_bar": (pd.Timestamp(server_time(now)).floor("min") + pd.Timedelta(minutes=1)).isoformat(),
                "closed_at": None,
            })
        except Exception as e:
            logger.warning(f"[PAPER] Signal not followed ({strategy_name}/{symbol}/{gate}): {e}")

    @staticmethod
    def _followed_updates(docs: List[Dict], bars: "pd.DataFrame", before: Optional["pd.Timestamp"] = None) -> List[tuple]:
        """(id, fields to set) of followed signals over the symbol's closed M1 bars: replay_exit as the gap replay
        (stop, target, breakeven, time exit; a rule's own exit is not replayed, for taken and refused alike).
        R on the initial stop, spread paid, commission not. `before`: the forming server-clock minute, which the
        bridge returns last; it is left whole to the next pass, or the rest of that minute would never be read."""
        index = bars.index.tz_localize(None) if bars.index.tz is not None else bars.index
        if before is not None:
            bars, index = bars[index < before], index[index < before]
        out = []
        for d in docs:
            mine = bars[index >= pd.Timestamp(d["next_bar"])]
            if mine.empty:
                continue
            entry, sign = float(d["entry_price"]), (1 if d["action"] == "BUY" else -1)
            risk = abs(entry - float(d["initial_stop"]))
            hit = replay_exit(d, mine, float(d.get("spread", 0.0)))
            if hit:
                reason, price, at = hit
                out.append((d["_id"], {"closed_at": from_server_time(at).isoformat(), "exit_price": float(price),
                                       "exit_reason": reason, "r": round(sign * (float(price) - entry) / risk, 4)}))
                continue
            last = mine.index[-1].tz_localize(None) if mine.index.tz is not None else mine.index[-1]
            fields: Dict[str, Any] = {"next_bar": (last + pd.Timedelta(minutes=1)).isoformat()}
            be = (d.get("signal_metadata") or {}).get("breakeven_r")
            best = mine["high"].max() - entry if sign > 0 else entry - (mine["low"].min() + float(d.get("spread", 0.0)))
            if be and float(d["stop_loss"]) != entry and best >= be * risk:
                fields["stop_loss"] = entry   # as replay_exit moves it: from the bar after the one that reached it
            out.append((d["_id"], fields))
        return out

    async def _resolve_followed(self, db) -> None:
        """Every FOLLOW_EVERY seconds: exits of the open followed signals, symbol by symbol, on the M1 bars closed
        since their last pass."""
        import time
        from pymongo import UpdateOne

        if db is None or time.monotonic() - self._followed_checked < self.FOLLOW_EVERY:
            return
        self._followed_checked = time.monotonic()
        at = _clock("followed")
        try:
            col = db[self.SIGNAL_OUTCOMES_COL]
            by_symbol: Dict[str, List[Dict]] = {}
            for d in await col.find({"closed_at": None}).to_list(None):
                by_symbol.setdefault(d["symbol"], []).append(d)
            now = pd.Timestamp(server_time(at))
            for symbol, docs in by_symbol.items():
                first = min(pd.Timestamp(d["next_bar"]) for d in docs)
                # shortcut: MT5 keeps about 70 days of M1; a signal open longer is replayed from what is left
                count = min(int((now - first).total_seconds() // 60) + 3, 99_000)
                df = await self._get_candles_long(symbol, 1, count)
                if df is None or df.empty:
                    continue   # next pass
                updates = await asyncio.to_thread(self._followed_updates, docs, df, now.floor("min"))
                if updates:
                    await col.bulk_write([UpdateOne({"_id": i}, {"$set": f}) for i, f in updates], ordered=False)
        except Exception as e:
            logger.warning(f"[PAPER] Followed signals not resolved: {e}")

    @staticmethod
    def _excursion_rows(trades: List[Dict], bars: "pd.DataFrame") -> List[Dict]:
        """trade_excursions rows of closed trades of one symbol (UTC opened_at/closed_at) over its M1 bars. A trade
        the bars do not reach back to, or whose first stop is unknown (moved to the entry before initial_stop was
        kept), gets None and the reason, so it is not read again."""
        index = bars.index.tz_localize(None) if bars.index.tz is not None else bars.index
        out = []
        for t in trades:
            minute = lambda s: pd.Timestamp(server_time(datetime.fromisoformat(s))).floor("min")
            start, end = minute(t["opened_at"]), minute(t["closed_at"])
            row = {k: t[k] for k in ("source", "account_id", "ticket", "strategy", "symbol", "opened_at", "closed_at")}
            entry, stop, exit_price = float(t["entry"]), float(t["stop"] or 0.0), float(t["exit"])
            if not stop or stop == entry or not len(index) or index[0] > start:
                out.append({**row, "mae_r": None, "mfe_r": None, "r": None,
                            "missing": "first_stop" if not stop or stop == entry else "m1_bars"})
                continue
            mae, mfe = excursions(t["action"], entry, stop, exit_price, bars[(index > start) & (index < end)])
            sign = 1 if str(t["action"]).upper() == "BUY" else -1
            out.append({**row, "mae_r": mae, "mfe_r": mfe, "r": round(sign * (exit_price - entry) / abs(entry - stop), 4)})
        return out

    async def _live_closed(self, db, done: Set[tuple]) -> List[Dict]:
        """Live trades closed at the broker and not yet measured: entry and exit from the MT5 deals of the position
        (read-only bridge call), first stop from executed_trades."""
        out = []
        timeout = aiohttp.ClientTimeout(total=10)
        async with aiohttp.ClientSession(timeout=timeout) as s:
            for e in await db["executed_trades"].find({"ticket": {"$exists": True}}).to_list(None):
                if ("live", "", e["ticket"]) in done:
                    continue
                async with s.post(f"{_settings.bridge_url.rstrip('/')}/mt5/history_deals",
                                  json={"position_ticket": e["ticket"]}) as resp:
                    deals = ((await resp.json()).get("deals") or []) if resp.status == 200 else []
                ins = [d for d in deals if d.get("entry") == 0]
                outs = [d for d in deals if d.get("entry") in (1, 3)]
                if not ins or not outs or sum(d["volume"] for d in outs) < sum(d["volume"] for d in ins) - 1e-9:
                    continue   # still open, partly closed, or not in the terminal's history
                at = lambda d: from_server_time(pd.Timestamp(int(d["time"]), unit="s")).isoformat()   # deal time: server clock
                out.append({"source": "live", "account_id": "", "ticket": e["ticket"], "strategy": e.get("strategy", ""),
                            "symbol": e["symbol"], "action": e["action"], "entry": ins[0]["price"],
                            "stop": e.get("stop_loss"), "opened_at": at(ins[0]), "closed_at": at(outs[-1]),
                            "exit": sum(d["price"] * d["volume"] for d in outs) / sum(d["volume"] for d in outs)})
        return out

    async def _record_excursions(self, db) -> None:
        """Every FOLLOW_EVERY seconds: MAE/MFE (trade_excursions) of the paper trades closed since the freeze and of
        the live trades, on M1 bars, EXCURSION_SYMBOLS symbols a pass, the ones waiting longest first."""
        import time
        from strategy_validation.forward_test import FORWARD_START

        if db is None or time.monotonic() - self._excursions_checked < self.FOLLOW_EVERY:
            return
        self._excursions_checked = time.monotonic()
        at = _clock("excursions")
        try:
            col = db[self.EXCURSIONS_COL]
            done = {(d["source"], d["account_id"], d["ticket"])
                    for d in await col.find({}, {"source": 1, "account_id": 1, "ticket": 1, "_id": 0}).to_list(None)}
            pending = [{"source": "paper", "account_id": t["account_id"], "ticket": t["ticket"],
                        "strategy": t.get("strategy", ""), "symbol": t["symbol"], "action": t["action"],
                        "entry": t["entry_price"], "stop": t.get("initial_stop", t.get("stop_loss")),
                        "exit": t["exit_price"], "opened_at": t["opened_at"], "closed_at": t["closed_at"]}
                       for t in await db["paper_trades"].find(
                           {"opened_at": {"$gte": FORWARD_START}, "closed_at": {"$ne": None}},
                           {"signal_metadata": 0, "signal_reasons": 0}).to_list(None)
                       if ("paper", t["account_id"], t["ticket"]) not in done]
            try:
                pending += await self._live_closed(db, done)
            except Exception as e:
                logger.warning(f"[PAPER] Live trades not measured this pass: {e}")
            by_symbol: Dict[str, List[Dict]] = {}
            for t in pending:
                by_symbol.setdefault(t["symbol"], []).append(t)
            now = pd.Timestamp(server_time(at))
            waiting = sorted(by_symbol.items(), key=lambda kv: min(t["opened_at"] for t in kv[1]))
            for symbol, trades in waiting[:self.EXCURSION_SYMBOLS]:
                first = min(pd.Timestamp(server_time(datetime.fromisoformat(t["opened_at"]))) for t in trades)
                # shortcut: MT5 keeps about 70 days of M1; an older trade is marked m1_bars and never measured
                count = min(int((now - first).total_seconds() // 60) + 3, 99_000)
                df = await self._get_candles_long(symbol, 1, count)
                if df is None or df.empty:
                    continue   # next pass
                rows = await asyncio.to_thread(self._excursion_rows, trades, df)
                if rows:
                    await col.insert_many(rows, ordered=False)
        except Exception as e:
            logger.warning(f"[PAPER] Excursions not recorded: {e}")

    @staticmethod
    def _bars_fresh(m1_cache: Dict[str, Any], symbol: str, now: datetime) -> bool:
        """Did the symbol's last M1 bar close in the 10 minutes before `now`? Otherwise the market has just reopened."""
        df = (m1_cache.get(symbol) or (0, None))[1]
        if df is None or df.empty:
            return False
        return server_time(now) - df.index[-1].tz_localize(None).to_pydatetime() <= pd.Timedelta(minutes=10)

    async def _check_triple_rsi_exit(self, pos: Dict) -> bool:
        """
        FIX 1: Dynamic TP for TRIPLE_RSI_MEAN_REVERSION.
        Checks if RSI(4) > 60 → close position (as per Larry Connors' exit rule).

        Returns True if position should be closed.
        """
        try:
            sym = pos.get("symbol", "")
            # Fetch D1 or H4 data for RSI calculation (prefer D1)
            df = await self._get_candles(sym, 16408, 60)  # D1=16408
            if df is None or len(df) < 10:
                df = await self._get_candles(sym, 16388, 60)  # H4=16388

            if df is None or len(df) < 10:
                return False

            # Calculate RSI(4) using pandas
            close = df["close"]
            delta = close.diff()
            gain  = delta.where(delta > 0, 0.0).ewm(alpha=1/4, adjust=False).mean()
            loss  = (-delta.where(delta < 0, 0.0)).ewm(alpha=1/4, adjust=False).mean()
            rs    = gain / loss.replace(0, 1e-10)
            rsi4  = 100 - (100 / (1 + rs))

            rsi4_val = float(rsi4.iloc[-1])

            if rsi4_val > 60:
                logger.info(
                    f"[PAPER] TRIPLE_RSI dynamic exit: {sym} RSI(4)={rsi4_val:.1f} > 60 "
                    f"— closing position #{pos.get('ticket')}"
                )
                # Send Telegram notification
                async with aiohttp.ClientSession() as sess:
                    text = (
                        f"✅ <b>[PAPER] TRIPLE_RSI closed</b>\n"
                        f"📊 {sym} | RSI(4) crossed 60\n"
                        f"RSI(4) = <b>{rsi4_val:.1f}</b> > 60\n"
                        f"Ticket: #{pos.get('ticket', '?')}"
                    )
                    await _tg_send(sess, text)
                return True

            return False

        except Exception as e:
            logger.debug(f"[PAPER] TRIPLE_RSI exit check error: {e}")
            return False

    # ── Weekend gap protection ─────────────────────────────────────────────────

    async def _close_and_notify(
        self,
        session:      aiohttp.ClientSession,
        db,
        pos:          Dict,
        exit_price:   float,
        reason:       str,
        bid:          float,
        ask:          float,
        closed_at:    Optional[datetime] = None,
    ) -> None:
        from paper_trading.paper_engine import paper_engine

        trade_doc = await paper_engine.close_position(
            db, pos["ticket"], exit_price, reason, bid, ask,
            account_id_hint=pos.get("account_id", ""), closed_at=closed_at,
        )
        if not trade_doc:
            return

        # Build trade_data compatible with post_trade_notifier
        trade_data = self._build_trade_data(pos, trade_doc)

        # 1) Detailed Telegram message + save JSON/TXT (Prompt 1 format)
        analysis = None
        if _send_detailed_analysis and _build_analysis:
            try:
                analysis = await _send_detailed_analysis(trade_data)
                logger.info(
                    f"[PAPER] Post-trade notification sent for "
                    f"{pos['symbol']} #{pos['ticket']}"
                )
            except Exception as e:
                logger.warning(f"[PAPER] post_trade_notifier error: {e}")
                await self._fallback_close_notification(session, trade_doc)
        else:
            await self._fallback_close_notification(session, trade_doc)

        # 2) AI post-trade analysis in background thread (Prompt 2 format)
        if _ai_scheduler and analysis:
            try:
                threading.Thread(
                    target=_ai_scheduler.trigger,
                    args=(analysis,),
                    daemon=True,
                ).start()
            except Exception as e:
                logger.warning(f"[PAPER] AI scheduler error: {e}")

    def _build_trade_data(self, pos: Dict, trade_doc: Dict) -> Dict:
        """Build trade_data dict compatible with post_trade_notifier.build_analysis()."""
        deal_reason = trade_doc.get("deal_reason", 0)
        return {
            "ticket":          pos["ticket"],
            "symbol":          pos["symbol"],
            "action":          pos["action"],
            "entry_price":     pos["entry_price"],
            "exit_price":      trade_doc.get("exit_price", 0),
            "stop_loss":       pos["stop_loss"],
            "take_profit":     pos["take_profit"],
            "profit":          trade_doc.get("profit", 0),
            "volume":          pos["volume"],
            "deal_reason":     deal_reason,
            "open_time":       pos.get("opened_at"),
            "close_time":      trade_doc.get("closed_at", datetime.now(timezone.utc).isoformat()),
            "strategy":        pos.get("strategy", "PAPER"),
            "confidence":      pos.get("confidence", 0),
            "signal_metadata": pos.get("signal_metadata", {}),
            "signal_reasons":  pos.get("signal_reasons", []),
            "is_paper":        True,
            "paper_account":   pos.get("account_id", ""),
            "commission":      trade_doc.get("commission", 0),
            "swap":            trade_doc.get("swap", 0.0),
        }

    async def _fallback_close_notification(
        self,
        session:   aiohttp.ClientSession,
        trade_doc: Dict,
    ) -> None:
        """Minimal Telegram message if post_trade_notifier is unavailable."""
        sym    = trade_doc.get("symbol", "?")
        action = trade_doc.get("action", "?")
        profit = trade_doc.get("profit", 0)
        result = "TP ✅" if profit >= 0 else "SL ❌"
        p_str  = f"+{profit:.2f}" if profit >= 0 else f"{profit:.2f}"
        text   = (
            f"<b>[PAPER] Trade fermé — {sym}</b>\n"
            f"{action} | {result} | P&L: <b>{p_str}$</b>\n"
            f"Ticket: #{trade_doc.get('ticket', '?')}"
        )
        await _tg_send(session, text)

    # ── MT5 price fetch ───────────────────────────────────────────────────────

    async def get_tick(self, symbol: str) -> Optional[Dict[str, float]]:
        return await self._get_tick(symbol)

    async def _get_tick(self, symbol: str, retries: int = 3, delay: float = 1.0) -> Optional[Dict[str, float]]:
        """Get live bid/ask from MT5 with retry logic.

        If bid/ask are missing/invalid (<=0), we fallback to deriving a synthetic
        tick from 1x M5 close to keep SL/TP logic working.
        """
        import asyncio

        last_error: Optional[Exception] = None
        unanswered = False   # the bridge failed or timed out: asking again at once only queues more work on it

        def _extract_bid_ask(tick_or_data: Any) -> tuple[Optional[float], Optional[float]]:
            if tick_or_data is None:
                return None, None
            try:
                bid = getattr(tick_or_data, "bid", None)
                ask = getattr(tick_or_data, "ask", None)
                if bid is None and isinstance(tick_or_data, dict):
                    bid = tick_or_data.get("bid")
                if ask is None and isinstance(tick_or_data, dict):
                    ask = tick_or_data.get("ask")

                bid_f = float(bid) if bid is not None else None
                ask_f = float(ask) if ask is not None else None
                return bid_f, ask_f
            except Exception:
                return None, None

        def _is_valid(bid: Optional[float], ask: Optional[float]) -> bool:
            if bid is None or ask is None:
                return False
            return bid > 0 and ask > 0

        # ── Path 1: MT5ConnectionManager ──────────────────────────────────────
        if self._mt5_conn is not None:
            mt5_mod = getattr(self._mt5_conn, "mt5", None)
            if mt5_mod is not None:
                for attempt in range(retries):
                    try:
                        tick = await mt5_mod.symbol_info_tick(symbol)
                        _rust_seen(("symbol_info_tick", symbol), tick)
                        if tick is None:
                            unanswered = True
                            break
                        bid, ask = _extract_bid_ask(tick)

                        if _is_valid(bid, ask):
                            return {"bid": float(bid), "ask": float(ask)}

                        if bid is not None or ask is not None:
                            logger.warning(
                                f"[PAPER] Invalid tick values for {symbol}: bid={bid} ask={ask} (attempt {attempt+1}/{retries})"
                            )
                    except Exception as e:
                        last_error = e
                        if attempt < retries - 1:
                            await asyncio.sleep(delay * (attempt + 1))
                        logger.debug(f"[PAPER] MT5 tick retry {attempt+1}/{retries} {symbol}: {e}")

        if unanswered:   # the position is checked next cycle, and the M1 replay catches any level touched meanwhile
            logger.warning(f"[PAPER] No tick for {symbol}: the bridge did not answer")
            return None

        # ── Path 2: direct HTTP to bridge, only without a connection manager ──
        bridge_url = _settings.bridge_url
        for attempt in range(retries if self._mt5_conn is None or getattr(self._mt5_conn, "mt5", None) is None else 0):
            try:
                async with aiohttp.ClientSession() as s:
                    async with s.post(
                        f"{bridge_url}/mt5/symbol_info",
                        json={"symbol": symbol},
                        timeout=aiohttp.ClientTimeout(total=5),
                    ) as r:
                        if r.status == 200:
                            data = await r.json()
                            bid, ask = _extract_bid_ask(data)
                            if _is_valid(bid, ask):
                                return {"bid": float(bid), "ask": float(ask)}
                            if data.get("success"):
                                logger.warning(
                                    f"[PAPER] Bridge returned success but invalid bid/ask for {symbol}: {data}"
                                )
            except Exception as e:
                last_error = e
                if attempt < retries - 1:
                    await asyncio.sleep(delay * (attempt + 1))

        # ── Final fallback: synthetic tick from 1x M5 close ───────────────────
        try:
            df = await self._get_candles(symbol, 5, 2)
            if df is not None and not df.empty:
                close = float(df["close"].iloc[-1])
                ps = 0.0001
                try:
                    from paper_trading.paper_engine import _pip_size
                    ps = float(_pip_size(symbol))
                except Exception:
                    pass

                # synthetic spread: 1-2 pips equivalent of pip_size
                spread = max(ps * 2.0, close * 0.00002)
                bid = close - spread / 2
                ask = close + spread / 2
                if bid > 0 and ask > 0:
                    logger.warning(
                        f"[PAPER] Using synthetic tick for {symbol} (derived from M5 close): bid={bid}, ask={ask}"
                    )
                    return {"bid": float(bid), "ask": float(ask)}
        except Exception as e:
            logger.debug(f"[PAPER] Synthetic tick fallback failed for {symbol}: {e}")

        # Don’t spam the logs too aggressively; only warn once per call.
        logger.warning(f"[PAPER] _get_tick failed for {symbol} after {retries} attempts: {last_error}")
        return None



    # ── Public: send open notification (called from API route) ───────────────

    async def notify_open(self, position: Dict, balance: float) -> None:
        async with aiohttp.ClientSession() as session:
            await _send_paper_open_notification(session, position, balance)


# ── Singleton ──────────────────────────────────────────────────────────────────
paper_monitor = PaperPositionMonitor()
