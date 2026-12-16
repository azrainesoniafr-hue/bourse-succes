"""The paper monitor's loop again in Rust, as a shadow (owner 2026-12-15: "lance tout").

botcore paper-loop (rust/src/paper_loop.rs, identical to _loop on recorded tapes) runs in pipe mode
(trading/rust_pipe.py) each of Python's cycles again, on its own copy of the paper accounts: every collection it reads
or writes is the paper one prefixed "rust_" (executed_trades, live's, is read as is). What Python got and read during
the cycle is noted and given back in the same order: bars, ticks, accounts' settings, calendar, sentiment, and the
clock at each decision (paper_monitor._clock). Until 2026-12-16 Rust dated the cycle at its start, 20 to 50 s before
Python's decisions, and scanned in other cycles: other bars, other trades. Rust asks the bridge itself only for what
Python did not ask ("own_questions": 0 when both do the same), sends no Telegram message and no trade analysis, and
does not keep its HOLD logs.

Before the first cycle of a backend start and of each UTC day, Python's accounts, open positions and memory are copied
(snapshot). At the first cycle of each day, Rust's day is held against Python's (trades opened and closed, P&L, BUY/SELL
signals); the verdict goes to run_state CHECK_KEY, rust_paper_checks and Telegram. When it is different, Rust goes on from
the copy (only its strategies' daily caps stay its own), so that one difference does not spoil the days after.

run_state ENGINE_KEY {"mode"}: "shadow" (default) or "python" (no Rust). Read when a run starts.
"""
import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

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
MONEY = ("balance", "equity")   # an account's fields Rust computes; the others are Python's, changed in the app
MAX_LATE = 40         # cycles: each holds its bars in memory, about 20 MB with a signal scan
NOTHING = object()    # Python did not ask this in the cycle
LISTED = 15
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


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
    # Through the account_id+timestamp index: Python's logs (2.5 M on 2026-12-16) have none on timestamp alone, and a
    # scan of them took 1.4 s to over the client's 2 s timeout; this takes 0.07 s. None: also a log without account.
    logs = [await db[c].find({"account_id": {"$in": [*await db[c].distinct("account_id"), None]}, "timestamp": window,
                              "signal": {"$in": ["BUY", "SELL"]}}, log_fields).to_list(None)
            for c in ("paper_signal_logs", PREFIX + "paper_signal_logs")]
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


def _us(t) -> int:
    """An aware datetime as epoch microseconds, exactly."""
    return (t - _EPOCH) // timedelta(microseconds=1)


def _next_day() -> float:
    return time.time() - time.time() % 86_400 + 86_400 + 60


class Shadow:
    def __init__(self):
        self.monitor = None
        self.task: Optional[asyncio.Task] = None
        self.pipe: Optional[Pipe] = None
        self.snapshot: Optional[Dict[str, Any]] = None   # Python's state before the first cycle of `day`
        self.noted: Dict[tuple, List[Any]] = {}          # Python's cycle in progress
        self.cycles: asyncio.Queue = asyncio.Queue()     # its finished cycles: (start, what it noted)
        self.now = 0.0                                   # the cycle Rust is in
        self.answers: Dict[tuple, List[Any]] = {}        # and what it has not asked yet of it
        self.since = ""                                  # start of the period to compare, "" once compared
        self.late = ""
        self.telegrams = self.own = 0
        self.halted_until = 0.0   # after a failure: no new run (nor message) before the next UTC day

    # ── what paper_monitor calls ────────────────────────────────────────────────────────────────────────────────
    def _running(self) -> bool:
        return self.task is not None and not self.task.done()

    async def cycle_start(self, monitor, started: float) -> None:
        """Python's cycle of `started` (epoch seconds) begins: a run starts with it when there is none, and the first
        of a UTC day is a state to start from again."""
        running, db = self._running(), monitor._db
        if running and self.snapshot and self.snapshot["day"] == _day(started):
            return
        if not running and (db is None or time.time() < self.halted_until
                            or await engine_mode(db, ENGINE_KEY, default="shadow", modes=MODES) == "python"):
            return
        self.snapshot = None
        self.snapshot = {"day": _day(started), "docs": {c: await db[c].find({}).to_list(None) for c in COPIED},
                         "analyzed": [[*k, int(bar.timestamp())] for k, bar in monitor._last_analyzed_bar.items()],
                         "executed": [[*k, _us(at)] for k, at in monitor._executed_at.items()]}
        if not running:
            self.monitor, self.noted, self.cycles, self.late = monitor, {}, asyncio.Queue(), ""
            self.task = asyncio.create_task(self._run(self.snapshot))

    def seen(self, key: tuple, answer: Any) -> None:
        """What Python's cycle got or read: ("copy_rates_from_pos", symbol, tf, start, count), ("symbol_info_tick",
        symbol), ("clock", step...), ("accounts",), ("news",), ("sentiment", symbol, side, strategy). Only from the
        monitor's own task: the API asks ticks too."""
        if self._running() and asyncio.current_task() is self.monitor._task:
            self.noted.setdefault(key, []).append(answer)

    def cycle_done(self, started: float) -> None:
        """Python's cycle is over: Rust may run it."""
        if self._running():
            self.cycles.put_nowait((started, self.noted))
            if self.cycles.qsize() > MAX_LATE and self.pipe is not None:
                self.late = f"Rust is more than {MAX_LATE} cycles behind Python"
                self.pipe.stop()
        self.noted = {}

    async def stop(self) -> None:
        if self.pipe is not None:
            self.pipe.stop()
        if self._running():
            self.task.cancel()
            try:
                await self.task
            except (asyncio.CancelledError, Exception):
                pass
        self.task = None

    # ── the runs ────────────────────────────────────────────────────────────────────────────────────────────────
    async def _run(self, snapshot: Dict[str, Any]) -> None:
        try:
            from strategy_validation.forward_test import FORWARD_START
            from strategy_validation.data_loader import DATA_PATH
            self.now, self.answers = await self.cycles.get()
            header = {"start": _iso(self.now), "end": "2100-01-01T00:00:00+00:00", "poll": self.monitor.POLL_INTERVAL,
                      "forward_start": FORWARD_START, "telegram": True, **await self._restore(snapshot)}
            self._period()
            self.pipe = Pipe("paper", ["paper-loop", str(DATA_PATH), str(BACKEND_DIR)], header, self._call, self._emit,
                             self._next)
            logger.info(f"[PAPER] Rust shadow running from {header['start']}")
            failure = await self.pipe.run()
            failure = self.late or failure
            if failure:   # a divergence to look at, not a hiccup: again tomorrow, one message a day
                if self.since:   # stopped inside the cycle of self.now: the ones before it are complete
                    await self._check(_iso(self.now), failure)
                logger.error(f"[PAPER] Rust shadow stopped until the next UTC day: {failure}")
                self.halted_until = _next_day()
        except asyncio.CancelledError:
            raise
        except Exception as e:   # the shadow stops; Python's paper goes on
            self.halted_until = _next_day()
            logger.error(f"[PAPER] Rust shadow failed: {e!r}")

    def _period(self) -> None:
        self.since = _iso(self.now)
        self.telegrams = self.own = 0

    async def _check(self, until: str, failure: Optional[str] = None) -> str:
        """Rust against Python since the period's start: stored, sent, and the status."""
        db, status = self.monitor._db, "error"
        try:
            c = await compare(db, self.since, until)
            c["status"] = status = "error" if failure else verdict(c)
            if failure:
                c["error"] = failure
            c["telegrams"], c["questions"], c["own_questions"] = self.telegrams, self.pipe.questions, self.own
            await db[CHECKS].insert_one(dict(c))
            await run_state.save(db, CHECK_KEY, c)
            logger.info(f"[PAPER] Rust shadow {c['status']}: {telegram_text(c)}")
            from trading.daily_check import _telegram
            await _telegram(telegram_text(c))
        except Exception as e:
            logger.error(f"[PAPER] Rust shadow comparison failed: {e!r}")
        self.since = ""
        return status

    async def _restore(self, snap: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """Rust's accounts and open positions are the snapshot's; Python's memory then, for botcore (Engine::join)."""
        db = self.monitor._db
        if snap is None or snap["day"] != _day(self.now):
            raise RuntimeError("no copy of Python's state for this day")
        for c, docs in snap["docs"].items():
            await db[PREFIX + c].delete_many({})
            if docs:
                await db[PREFIX + c].insert_many([dict(d) for d in docs])
        if await db[PREFIX + "trade_excursions"].count_documents({}) == 0:   # live trades already measured
            done = await db["trade_excursions"].find({"source": "live"}, {"_id": 0}).to_list(None)
            if done:
                await db[PREFIX + "trade_excursions"].insert_many(done)
        await db[PREFIX + "paper_signal_logs"].create_index([("timestamp", 1)])
        return {"analyzed": snap["analyzed"], "executed": snap["executed"]}

    async def _next(self) -> Dict[str, Any]:
        before, state = self.now, {}
        self.now, self.answers = await self.cycles.get()
        if not self.monitor._running or _day(self.now) != _day(before):
            same = await self._check(_iso(self.now)) == "identical"
            if not self.monitor._running:
                return {"k": "end"}
            if not same:
                state = await self._restore(self.snapshot)
            self._period()
        return {"k": "sleep", "asked": self.monitor.POLL_INTERVAL, "at": round(self.now * 1e6), **state}

    async def _emit(self, event: Dict[str, Any]) -> None:
        if event.get("k") == "telegram":
            self.telegrams += 1   # not sent: Python's is

    def _take(self, key: tuple) -> Any:
        """Python's next answer to this question in the cycle, its last one again when Rust asks more often."""
        left = self.answers.get(key)
        if not left:
            return NOTHING
        return left.pop(0) if len(left) > 1 else left[0]

    async def _bridge(self, name: str, *args) -> Any:
        """What Python got in this cycle, else the bridge's own answer."""
        got = self._take((name, *args))
        if got is not NOTHING:
            return got
        self.own += 1
        mt5 = getattr(self.monitor._mt5_conn, "mt5", None)
        if mt5 is None:
            return None
        try:
            res = getattr(mt5, name)(*args)
            return await res if asyncio.iscoroutine(res) else res
        except Exception as e:
            logger.debug(f"[PAPER] Rust shadow: {name}{args} failed: {e!r}")
            return None

    async def _accounts(self, col) -> List[Dict[str, Any]]:
        """Python's accounts as its scan read them, with Rust's own money: one started, stopped or reassigned in the
        app counts in the same cycle. shortcut: a reset, a manual trade or a manual close in the app is not followed,
        that day comes out different and the next one starts from a new copy."""
        mine = {d["account_id"]: d for d in await col.find({}, {"_id": 0}).to_list(None)}
        python = self._take(("accounts",))
        if python is NOTHING:
            return list(mine.values())
        out = []
        for p in python:
            old = mine.get(p["account_id"], {})
            d = {**p, **{k: old[k] for k in MONEY if k in old}}
            if d != old:
                await col.update_one({"account_id": p["account_id"]}, {"$set": d}, upsert=True)
            out.append(d)
        return out

    async def _call(self, fn: str, a: Any) -> Any:
        db = self.monitor._db
        if fn == "clock":
            at = self._take((fn, *a))
            return None if at is NOTHING else _us(at)
        if fn == "copy_rates_from_pos":
            return bars(await self._bridge(fn, *a))
        if fn == "symbol_info_tick":
            tick = await self._bridge(fn, *a)
            if tick is None:
                return None
            get = lambda k: getattr(tick, k, None) if not isinstance(tick, dict) else tick.get(k)
            return {"bid": get("bid"), "ask": get("ask")}
        if fn.startswith("db."):
            c = a[0] if a[0] in REAL else PREFIX + a[0]
            col = db[c]
            try:
                if fn == "db.find" and a[0] == "paper_accounts":
                    return await self._accounts(col)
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
        if fn == "http.get":   # the calendar as Python's scan left it: no second download
            news = self._take(("news",))
            if news is NOTHING or news.get("fetched_at", 0) <= news.get("retry_after", 0):   # Python's download failed
                return {"status": 429, "text": "shadow"}
            return {"status": 200, "json": news["events"]}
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
            got = self._take((fn, *a))
            if got is not NOTHING:
                return got
            try:
                from sentiment_filter import get_sentiment_filter
                return await get_sentiment_filter().evaluate(symbol=a[0], direction=a[1], strategy_name=a[2])
            except Exception as e:
                return {"raise": repr(e)}
        if fn == "send_detailed_analysis":
            return None   # Python's analysis is the one sent
        raise ValueError(f"unknown edge {fn}")


shadow = Shadow()
