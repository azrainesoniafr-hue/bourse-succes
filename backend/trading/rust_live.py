"""The live engine again in Rust, as a shadow that never trades (owner 2026-12-15: "lance tout").

botcore live-loop (rust/src/live.rs, identical to LiveTradingEngine on recorded tapes) runs in pipe mode
(trading/rust_pipe.py) one cycle after each of Python's, at that cycle's time, with what Python's engine was started
with and its risk state (logs/risk_state.json). It reads the account, positions, symbols and ticks from the bridge
and Python's own bars of the cycle; it never arms the bridge, sends an order or closes a position: order_send is
answered as rejected and close_position as refused, and both are written to rust_live_orders. Its BUY/SELL signals
go to rust_live_signals. The calendar is the paper monitor's (high-impact items, the only ones live blocks on): no
second download.

Each UTC day, and when live stops, Rust's signals and would-be orders are held against Python's (signal_logs,
executed_trades); verdict in run_state CHECK_KEY, rust_live_checks and Telegram. Live started per symbol
(assignments) is not ported: no shadow then.

run_state ENGINE_KEY {"mode"}: "shadow" (default) or "python" (no Rust). Read at each start.
"""
import asyncio
import json
import logging
import time
from typing import Any, Dict, Optional

from database import run_state
from strategy_validation.rust_shadow import BACKEND_DIR, engine_mode
from trading.rust_pipe import Pipe, bars, day, iso, match, stamp

logger = logging.getLogger(__name__)

ENGINE_KEY = "live_engine"
CHECK_KEY = "live_rust_check_last"
CHECKS = "rust_live_checks"
SIGNALS = "rust_live_signals"
ORDERS = "rust_live_orders"
MODES = ("python", "shadow")
RATES_FRESH = 60
REJECTED = {"retcode": 10004, "order": 0, "deal": 0, "volume": 0.0, "price": 0.0}   # py_live.py's rejected order
LISTED = 15


def _plain(obj: Any) -> Any:
    """A bridge object (attributes) as a dict, as py_live.py records it."""
    if obj is None or isinstance(obj, dict):
        return obj
    return {k: v for k, v in vars(obj).items() if not k.startswith("_")}


async def compare(db, since: str, until: str) -> Dict[str, Any]:
    window = {"$gte": since, "$lt": until}
    q = {"timestamp": window, "signal": {"$in": ["BUY", "SELL"]}}
    f = {"_id": 0, "strategy_name": 1, "symbol": 1, "signal": 1, "signal_executed": 1, "reason": 1, "timestamp": 1}
    py_sig = await db.signal_logs.find(q, f).to_list(None)
    rs_sig = await db[SIGNALS].find(q, f).to_list(None)
    s_pairs, s_py, s_rs = match(py_sig, rs_sig, lambda d: (d.get("strategy_name"), d.get("symbol"), d.get("signal")),
                                lambda d: stamp(d.get("timestamp")))
    py_ord = await db.executed_trades.find({"timestamp": window}, {"_id": 0, "symbol": 1, "action": 1, "volume": 1,
                                                                   "strategy": 1, "timestamp": 1}).to_list(None)
    rs_ord = [{"symbol": o["request"].get("symbol"), "action": "BUY" if o["request"].get("type") == 0 else "SELL",
               "volume": o["request"].get("volume"), "timestamp": o["at"]}
              for o in await db[ORDERS].find({"at": window, "kind": "order"}).to_list(None)]
    o_pairs, o_py, o_rs = match(py_ord, rs_ord, lambda d: (d.get("symbol"), d.get("action")),
                                lambda d: stamp(d.get("timestamp")))
    same_volume = sum(1 for p, r in o_pairs if abs((p.get("volume") or 0) - (r.get("volume") or 0)) < 1e-9)
    text = lambda d: f"{d.get('strategy_name') or d.get('strategy') or ''} {d.get('signal') or d.get('action')} " \
                     f"{d.get('symbol')} {str(d.get('timestamp'))[:19]}"
    return {"since": since, "until": until,
            "signals": {"matched": len(s_pairs), "n_python_only": len(s_py), "n_rust_only": len(s_rs),
                        "python_only": [text(d) for d in s_py[:LISTED]], "rust_only": [text(d) for d in s_rs[:LISTED]]},
            "orders": {"matched": len(o_pairs), "same_volume": same_volume, "n_python_only": len(o_py),
                       "n_rust_only": len(o_rs), "python_only": [text(d) for d in o_py[:LISTED]],
                       "rust_only": [text(d) for d in o_rs[:LISTED]]}}


def verdict(c: Dict[str, Any]) -> str:
    s, o = c["signals"], c["orders"]
    alone = s["n_python_only"] or s["n_rust_only"] or o["n_python_only"] or o["n_rust_only"]
    return "different" if alone or o["same_volume"] != o["matched"] else "identical"


def telegram_text(c: Dict[str, Any]) -> str:
    s, o = c["signals"], c["orders"]
    lines = [f"🦀 Live en Rust (ombre, aucun ordre) du {c['since'][:16]} au {c['until'][:16]} UTC : {c['status']}",
             f"Signaux BUY/SELL : {s['matched']} pareils, {s['n_python_only']} Python seul, {s['n_rust_only']} Rust seul",
             f"Ordres : {o['matched']} pareils ({o['same_volume']} même lot), {o['n_python_only']} Python seul, "
             f"{o['n_rust_only']} Rust seul"]
    if c.get("error"):
        lines.append(f"Arrêt : {c['error'][:300]}")
    return "\n".join(lines)


class Shadow:
    def __init__(self):
        self.engine = None
        self.task: Optional[asyncio.Task] = None
        self.pipe: Optional[Pipe] = None
        self.seen_answers: Dict[tuple, Any] = {}
        self.cycle = asyncio.Event()
        self.latest = 0
        self.now = 0
        self.day = ""
        self.telegrams = 0
        self.halted = False   # after a failure: no new run (nor message) until live starts again

    # ── what LiveTradingEngine calls: never raises, never waits ──────────────────────────────────────────────────
    def seen(self, key: tuple, answer: Any) -> None:
        self.seen_answers[key] = (time.monotonic(), answer)

    def cycle_done(self, engine, started: float) -> None:
        self.engine = engine
        self.latest = int(started)
        self.cycle.set()
        if not self.halted and (self.task is None or self.task.done()):
            self.task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        self.cycle.set()   # the run ends at its next question, then the day so far is compared
        self.halted = False
        if self.task is not None and not self.task.done():
            try:
                await asyncio.wait_for(asyncio.shield(self.task), 120)
            except (asyncio.TimeoutError, Exception):
                if self.pipe is not None:
                    self.pipe.stop()
                self.task.cancel()
        self.task = None

    # ── the runs ────────────────────────────────────────────────────────────────────────────────────────────────
    def _header(self, start: int) -> Optional[Dict[str, Any]]:
        e = self.engine
        args = getattr(e, "_start_args", None) or {}
        if not args or args.get("assignments"):
            return None
        s = e.settings
        disabled = {x.strip() for x in s.live_disabled_strategies.split(",") if x.strip()}
        from strategies.strategy_factory import StrategyFactory
        names = [n for n in args["strategies"]
                 if StrategyFactory.base_name(StrategyFactory.resolve_name(n)) not in disabled]
        from trading.risk_manager import RISK_STATE_PATH
        try:
            risk_state = json.loads(RISK_STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            risk_state = None
        return {"start": iso(start), "end": iso(start + 3 * 86_400), "symbols": list(args["symbols"]),
                "strategies": names, "check_interval": e.check_interval, "dry_run": s.dry_run,
                "max_positions": s.max_positions, "default_risk_per_trade": s.default_risk_per_trade,
                "max_correlation": s.max_correlation, "rules": dict(e.risk_manager.rules.__dict__),
                "risk_per_trade": args.get("risk_per_trade", 0.5), "risk_state": risk_state}

    async def _run(self) -> None:
        try:
            await self._runs()
        except asyncio.CancelledError:
            raise
        except Exception as e:   # the shadow stops; Python's live goes on
            self.halted = True
            logger.error(f"[LIVE] Rust shadow failed: {e!r}")

    async def _runs(self) -> None:
        if self.engine.signal_repo is None or self.engine.trade_repo is None:
            return
        db = self.engine.signal_repo.collection.database
        while self.engine._is_running:
            if await engine_mode(db, ENGINE_KEY, default="shadow", modes=MODES) == "python":
                return
            start = self.latest
            header = self._header(start)
            if header is None:
                logger.info("[LIVE] Rust shadow: live started per symbol (assignments), not ported: no shadow")
                return
            self.cycle.clear()
            self.now, self.day, self.telegrams = start, day(start), 0
            from strategy_validation.data_loader import DATA_PATH
            self.pipe = Pipe("live", ["live-loop", str(DATA_PATH), str(BACKEND_DIR)], header, self._call,
                             self._emit, self._next)
            logger.info(f"[LIVE] Rust shadow running from {header['start']} (no order is sent by it)")
            failure = await self.pipe.run()
            try:
                c = await compare(db, iso(start), iso(self.now + 1))
                c["status"] = "error" if failure else verdict(c)
                if failure:
                    c["error"] = failure
                c["telegrams"], c["questions"] = self.telegrams, self.pipe.questions
                await db[CHECKS].insert_one(dict(c))
                await run_state.save(db, CHECK_KEY, c)
                logger.info(f"[LIVE] Rust shadow {c['status']}: {telegram_text(c)}")
                from trading.daily_check import _telegram
                await _telegram(telegram_text(c))
            except Exception as e:
                logger.error(f"[LIVE] Rust shadow comparison failed: {e!r}")
            if failure:
                logger.error(f"[LIVE] Rust shadow stopped until live starts again: {failure}")
                self.halted = True
                return

    async def _next(self) -> Dict[str, Any]:
        await self.cycle.wait()
        self.cycle.clear()
        at = self.latest
        if not self.engine._is_running or day(at) != self.day or at <= self.now:
            return {"k": "end"}
        self.now = at
        return {"k": "clock", "now": at}

    async def _emit(self, event: Dict[str, Any]) -> None:
        db = self.engine.signal_repo.collection.database
        k = event.get("k")
        if k == "telegram":
            self.telegrams += 1
        elif k == "signal" and event["doc"].get("signal") in ("BUY", "SELL"):
            await db[SIGNALS].insert_one(dict(event["doc"]))

    async def _bridge(self, name: str, *args) -> Any:
        try:
            res = getattr(self.engine.mt5_conn.mt5, name)(*args)
            return await res if asyncio.iscoroutine(res) else res
        except Exception as e:
            logger.debug(f"[LIVE] Rust shadow: {name}{args} failed: {e!r}")
            return None

    async def _call(self, fn: str, a: Any) -> Any:
        e = self.engine
        if fn == "copy_rates_from_pos":
            hit = self.seen_answers.get((fn, *a))
            fresh = hit and time.monotonic() - hit[0] <= RATES_FRESH
            return bars(hit[1] if fresh else await self._bridge(fn, *a))
        if fn == "account_info":
            return _plain(await self._bridge(fn))
        if fn == "positions_get":
            ps = await self._bridge(fn, *a)
            return None if ps is None else [_plain(p) for p in ps]
        if fn == "symbol_info":
            return _plain(await self._bridge(fn, *a))
        if fn == "symbol_info_tick":
            t = _plain(await self._bridge(fn, *a))
            return None if t is None else {"bid": t.get("bid"), "ask": t.get("ask")}
        if fn == "set_arming":
            return {"success": True}   # the bridge is armed by Python alone
        if fn in ("order_send", "close_position"):
            db = e.signal_repo.collection.database
            await db[ORDERS].insert_one({"at": iso(self.now), "kind": "order" if fn == "order_send" else "close",
                                         "request": a[0]})
            return dict(REJECTED) if fn == "order_send" else {"success": False, "error": "shadow: not sent"}
        if fn == "trades.find_one":
            return await e.trade_repo.collection.find_one(a[0], sort=[("timestamp", -1)])
        if fn == "is_strategy_approved":   # answers the approved risk % (None: not approved) since 2026-12-17
            try:
                return await e.validation_repo.approved_risk_pct(a[0], a[1])
            except Exception as ex:
                return {"error": repr(ex)}
        if fn == "sentiment":
            try:
                from sentiment_filter import get_sentiment_filter
                return await get_sentiment_filter().evaluate(symbol=a[0], direction=a[1], strategy_name=a[2])
            except Exception as ex:
                return {"error": repr(ex)}
        if fn == "calendar.fetch":   # the paper monitor's high-impact items: live blocks on those only
            from paper_trading.paper_monitor import paper_monitor
            return list((getattr(paper_monitor, "_news_cache", None) or {}).get("events", []))
        raise ValueError(f"unknown edge {fn}")


shadow = Shadow()
