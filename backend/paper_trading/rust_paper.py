"""The paper monitor's loop again in Rust, as a shadow (owner 2026-12-15: "lance tout").

botcore paper-loop (rust/src/paper_loop.rs, identical to _loop on recorded tapes) runs in pipe mode
(trading/rust_pipe.py) one cycle after each of Python's, at that cycle's time, on its own copy of the paper accounts:
every collection it reads or writes is the paper one prefixed "rust_" (executed_trades, live's, is read as is). It
sees the bars and ticks Python's cycle just read (no second bridge call when they are fresh), asks the bridge itself
only for what Python did not ask, sends no Telegram message and no trade analysis, and does not keep its HOLD logs.

Each UTC day the run ends at the first cycle of the next day: Rust's day is held against Python's (trades opened and
closed, P&L, BUY/SELL signals), the verdict goes to run_state CHECK_KEY, rust_paper_checks and Telegram, and Rust's
accounts and open positions are copied from Python's again, so each day starts from the same state.

run_state ENGINE_KEY {"mode"}: "shadow" (default) or "python" (no Rust). Read at each daily start.
"""
import asyncio
import logging
import time
from typing import Any, Dict, List, Optional, Tuple

import aiohttp
from bson import ObjectId
from pymongo import UpdateOne

from config.settings import get_settings
from database import run_state
from strategy_validation.rust_shadow import BACKEND_DIR, engine_mode
from trading.rust_pipe import Pipe, bars, day as _day, iso as _iso, match, stamp as _t

logger = logging.getLogger(__name__)

ENGINE_KEY = "paper_engine"
CHECK_KEY = "paper_rust_check_last"
CHECKS = "rust_paper_checks"
MODES = ("python", "shadow")
PREFIX = "rust_"
REAL = {"executed_trades"}                                       # live's orders: read where Python reads them
COPIED = ("paper_accounts", "paper_positions", "paper_momentum_rebalance")   # Python's state, each day
RATES_FRESH = 60      # seconds: Python's bars of this cycle
TICK_FRESH = 10
LISTED = 15
FF_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"


def _oid(q: Dict[str, Any]) -> Dict[str, Any]:
    v = q.get("_id")
    return {**q, "_id": ObjectId(v)} if isinstance(v, str) and ObjectId.is_valid(v) else q


async def compare(db, since: str, until: str) -> Dict[str, Any]:
    """Rust's day against Python's, [since, until)."""
    window = {"$gte": since, "$lt": until}
    fields = {"_id": 0, "account_id": 1, "symbol": 1, "action": 1, "strategy": 1, "opened_at": 1, "ticket": 1,
              "closed_at": 1, "profit": 1, "close_reason": 1}

    async def trades(prefix: str, q: Dict[str, Any], positions: bool) -> List[Dict[str, Any]]:
        out = await db[prefix + "paper_trades"].find(q, fields).to_list(None)
        if positions:
            out += await db[prefix + "paper_positions"].find(q, fields).to_list(None)
        return out

    trade_key = lambda d: (d.get("account_id"), d.get("symbol"), d.get("action"), d.get("strategy"))
    opened = [await trades(p, {"opened_at": window}, True) for p in ("", PREFIX)]
    o_pairs, o_py, o_rs = match(*opened, trade_key, lambda d: _t(d.get("opened_at")))
    closed = [await trades(p, {"closed_at": window}, False) for p in ("", PREFIX)]

    def old(d):   # open at the day's start: the same position in both, copied with its opening time
        return d.get("opened_at", "") < since

    c_pairs, c_py, c_rs = match(*closed, lambda d: trade_key(d) + (d.get("opened_at") if old(d) else None,),
                                lambda d: _t(d.get("closed_at") if old(d) else d.get("opened_at")))
    same_exit = sum(1 for p, r in c_pairs if p.get("close_reason") == r.get("close_reason")
                    and abs((p.get("profit") or 0) - (r.get("profit") or 0)) <= 0.01 + 0.001 * abs(p.get("profit") or 0))
    log_fields = {"_id": 0, "account_id": 1, "symbol": 1, "signal": 1, "strategy_name": 1, "executed": 1, "timestamp": 1,
                  "reason": 1}
    logs = [await db[p + "paper_signal_logs"].find({"timestamp": window, "signal": {"$in": ["BUY", "SELL"]}},
                                                    log_fields).to_list(None) for p in ("", PREFIX)]
    s_pairs, s_py, s_rs = match(*logs, lambda d: (d.get("account_id"), d.get("symbol"), d.get("signal"),
                                                   d.get("strategy_name"), bool(d.get("executed"))),
                                lambda d: _t(d.get("timestamp")))
    show = lambda ds, f: [f(d) for d in ds[:LISTED]]
    trade_text = lambda d: f"{d.get('account_id')} {d.get('action')} {d.get('symbol')} {d.get('opened_at', '')[:19]}"
    log_text = lambda d: f"{d.get('account_id')} {d.get('signal')} {d.get('symbol')} {str(d.get('timestamp'))[:19]} {str(d.get('reason'))[:80]}"
    total = lambda ds: round(sum(d.get("profit") or 0 for d in ds), 2)
    return {
        "since": since, "until": until,
        "opened": {"matched": len(o_pairs), "python_only": show(o_py, trade_text), "rust_only": show(o_rs, trade_text),
                   "n_python_only": len(o_py), "n_rust_only": len(o_rs)},
        "closed": {"matched": len(c_pairs), "same_exit": same_exit, "n_python_only": len(c_py), "n_rust_only": len(c_rs),
                   "python_only": show(c_py, trade_text), "rust_only": show(c_rs, trade_text),
                   "profit_python": total(closed[0]), "profit_rust": total(closed[1])},
        "signals": {"matched": len(s_pairs), "n_python_only": len(s_py), "n_rust_only": len(s_rs),
                    "python_only": show(s_py, log_text), "rust_only": show(s_rs, log_text)},
    }


def verdict(c: Dict[str, Any]) -> str:
    o, k, s = c["opened"], c["closed"], c["signals"]
    clean = not (o["n_python_only"] or o["n_rust_only"] or k["n_python_only"] or k["n_rust_only"]
                 or s["n_python_only"] or s["n_rust_only"]) and k["same_exit"] == k["matched"]
    return "identical" if clean else "different"


def telegram_text(c: Dict[str, Any]) -> str:
    o, k, s = c["opened"], c["closed"], c["signals"]
    lines = [f"🦀 Paper en Rust (ombre) du {c['since'][:16]} au {c['until'][:16]} UTC : {c['status']}",
             f"Ouvertures : {o['matched']} pareilles, {o['n_python_only']} Python seul, {o['n_rust_only']} Rust seul",
             f"Clôtures : {k['matched']} pareilles ({k['same_exit']} même sortie et P&L), {k['n_python_only']} Python seul, "
             f"{k['n_rust_only']} Rust seul ; P&L Python {k['profit_python']:+.2f}, Rust {k['profit_rust']:+.2f}",
             f"Signaux BUY/SELL : {s['matched']} pareils, {s['n_python_only']} Python seul, {s['n_rust_only']} Rust seul"]
    if c.get("error"):
        lines.append(f"Arrêt : {c['error'][:300]}")
    return "\n".join(lines)


def _next_day() -> float:
    return time.time() - time.time() % 86_400 + 86_400 + 60


class Shadow:
    def __init__(self):
        self.monitor = None
        self.task: Optional[asyncio.Task] = None
        self.pipe: Optional[Pipe] = None
        self.seen_answers: Dict[tuple, Tuple[float, Any]] = {}
        self.cycle = asyncio.Event()
        self.latest = 0
        self.now = 0
        self.day = ""
        self.telegrams = 0
        self.halted_until = 0.0   # after a failure: no new run (nor message) before the next UTC day

    # ── what paper_monitor calls: never raises, never waits ──────────────────────────────────────────────────────
    def seen(self, key: tuple, answer: Any) -> None:
        """An answer Python's cycle got from the bridge: ("copy_rates_from_pos", symbol, tf, start, count) or
        ("symbol_info_tick", symbol)."""
        self.seen_answers[key] = (time.monotonic(), answer)

    def cycle_done(self, monitor, started: float) -> None:
        """Python's cycle that started at `started` (epoch seconds) is over: Rust may run the same cycle."""
        self.monitor = monitor
        self.latest = int(started)
        self.cycle.set()
        if time.time() >= self.halted_until and (self.task is None or self.task.done()):
            self.task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self.pipe is not None:
            self.pipe.stop()
        if self.task is not None and not self.task.done():
            self.task.cancel()
            try:
                await self.task
            except (asyncio.CancelledError, Exception):
                pass
        self.task = None

    # ── the runs ────────────────────────────────────────────────────────────────────────────────────────────────
    async def _run(self) -> None:
        try:
            await self._runs()
        except asyncio.CancelledError:
            raise
        except Exception as e:   # the shadow stops; Python's paper goes on
            self.halted_until = _next_day()
            logger.error(f"[PAPER] Rust shadow failed: {e!r}")

    async def _runs(self) -> None:
        db = self.monitor._db
        while self.monitor._running:
            if await engine_mode(db, ENGINE_KEY, default="shadow", modes=MODES) == "python":
                return
            start = self.latest
            self.cycle.clear()
            await self._reset(db)
            self.now, self.day, self.telegrams = start, _day(start), 0
            from strategy_validation.forward_test import FORWARD_START
            header = {"start": _iso(start), "end": _iso(start + 3 * 86_400), "poll": self.monitor.POLL_INTERVAL,
                      "forward_start": FORWARD_START, "telegram": True}
            from strategy_validation.data_loader import DATA_PATH
            self.pipe = Pipe("paper", ["paper-loop", str(DATA_PATH), str(BACKEND_DIR)], header, self._call,
                             self._emit, self._next)
            logger.info(f"[PAPER] Rust shadow running from {header['start']}")
            failure = await self.pipe.run()
            until = _iso(self.now + 1)
            try:
                c = await compare(db, _iso(start), until)
                c["status"] = "error" if failure else verdict(c)
                if failure:
                    c["error"] = failure
                c["telegrams"], c["questions"] = self.telegrams, self.pipe.questions
                await db[CHECKS].insert_one(dict(c))
                await run_state.save(db, CHECK_KEY, c)
                logger.info(f"[PAPER] Rust shadow {c['status']}: {telegram_text(c)}")
                from trading.daily_check import _telegram
                await _telegram(telegram_text(c))
            except Exception as e:
                logger.error(f"[PAPER] Rust shadow comparison failed: {e!r}")
            if failure:   # a divergence to look at, not a hiccup: again from tomorrow's copy, one message a day
                logger.error(f"[PAPER] Rust shadow stopped until the next UTC day: {failure}")
                self.halted_until = _next_day()
                return

    async def _reset(self, db) -> None:
        """Rust's accounts and open positions are Python's again."""
        for c in COPIED:
            docs = await db[c].find({}).to_list(None)
            await db[PREFIX + c].delete_many({})
            if docs:
                await db[PREFIX + c].insert_many(docs)
        if await db[PREFIX + "trade_excursions"].count_documents({}) == 0:   # live trades already measured
            done = await db["trade_excursions"].find({"source": "live"}, {"_id": 0}).to_list(None)
            if done:
                await db[PREFIX + "trade_excursions"].insert_many(done)
        await db[PREFIX + "paper_signal_logs"].create_index([("timestamp", 1)])

    async def _next(self) -> Dict[str, Any]:
        await self.cycle.wait()
        self.cycle.clear()
        at = self.latest
        if not self.monitor._running or _day(at) != self.day or at <= self.now:
            return {"k": "end"}
        s, self.now = at - self.now, at
        return {"k": "sleep", "asked": self.monitor.POLL_INTERVAL, "s": s}

    async def _emit(self, event: Dict[str, Any]) -> None:
        if event.get("k") == "telegram":
            self.telegrams += 1   # not sent: Python's is

    def _fresh(self, key: tuple, age: float) -> Optional[Tuple[float, Any]]:
        hit = self.seen_answers.get(key)
        return hit if hit and time.monotonic() - hit[0] <= age else None

    async def _bridge(self, name: str, *args) -> Any:
        mt5 = getattr(self.monitor._mt5_conn, "mt5", None)
        if mt5 is None:
            return None
        try:
            res = getattr(mt5, name)(*args)
            return await res if asyncio.iscoroutine(res) else res
        except Exception as e:
            logger.debug(f"[PAPER] Rust shadow: {name}{args} failed: {e!r}")
            return None

    async def _call(self, fn: str, a: Any) -> Any:
        db = self.monitor._db
        if fn == "copy_rates_from_pos":
            hit = self._fresh((fn, *a), RATES_FRESH)
            return bars(hit[1] if hit else await self._bridge(fn, *a))
        if fn == "symbol_info_tick":
            hit = self._fresh((fn, *a), TICK_FRESH)
            tick = hit[1] if hit else await self._bridge(fn, *a)
            if tick is None:
                return None
            get = lambda k: getattr(tick, k, None) if not isinstance(tick, dict) else tick.get(k)
            return {"bid": get("bid"), "ask": get("ask")}
        if fn.startswith("db."):
            c = a[0] if a[0] in REAL else PREFIX + a[0]
            col = db[c]
            try:
                if fn == "db.find":
                    cursor = col.find(a[1], a[2])
                    if a[3]:
                        cursor = cursor.sort([tuple(s) for s in a[3]])
                    return await cursor.to_list(None)
                if fn == "db.find_one":
                    return await col.find_one(a[1], a[2])
                if fn == "db.insert_one":
                    if not (a[0] == "paper_signal_logs" and a[1].get("signal") == "HOLD"):   # not compared: not kept
                        await col.insert_one(a[1])
                    return None
                if fn == "db.insert_many":
                    if a[1]:
                        await col.insert_many(a[1])
                    return None
                if fn == "db.update_one":
                    await col.update_one(a[1], a[2], upsert=a[3])
                    return None
                if fn == "db.delete_one":
                    await col.delete_one(a[1])
                    return None
                if fn == "db.delete_many":
                    return (await col.delete_many(a[1])).deleted_count
                if fn == "db.bulk_write":
                    if a[1]:
                        await col.bulk_write([UpdateOne(_oid(q), u) for q, u in a[1]], ordered=True)
                    return None
                if fn == "db.aggregate":
                    return [d async for d in col.aggregate(a[1])]
            except Exception as e:
                return {"raise": repr(e)}
        if fn == "http.get":   # the calendar Python's cycle already has: no second download
            cache = getattr(self.monitor, "_news_cache", None) or {}
            if a[0] == FF_URL and cache.get("fetched_at"):
                return {"status": 200, "json": cache.get("events", [])}
            return {"status": 429, "text": "shadow: no calendar from Python yet"} if a[0] == FF_URL else {"raise": "shadow"}
        if fn == "http.post":   # the MT5 deals of a live order (read-only)
            try:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as s:
                    async with s.post(get_settings().bridge_url.rstrip("/") + a[0], json=a[1]) as r:
                        try:
                            return {"status": r.status, "json": await r.json(content_type=None)}
                        except Exception:
                            return {"status": r.status, "text": await r.text()}
            except Exception as e:
                return {"raise": repr(e)}
        if fn == "sentiment":
            try:
                from sentiment_filter import get_sentiment_filter
                return await get_sentiment_filter().evaluate(symbol=a[0], direction=a[1], strategy_name=a[2])
            except Exception as e:
                return {"raise": repr(e)}
        if fn == "send_detailed_analysis":
            return None   # Python's analysis is the one sent
        raise ValueError(f"unknown edge {fn}")


shadow = Shadow()
