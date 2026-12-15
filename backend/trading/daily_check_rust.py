"""The daily check again in Rust, right after Python's (owner 2026-12-15: "lance tout").

botcore daily-check (rust/src/daily_check.rs, identical on 99 recorded checks) runs in pipe mode (trading/rust_pipe.py)
on the real database, at the time Python's check was made: documents stamped after it are hidden as
research/rust_port/py_daily.py hides them, and the bridge is asked again (read-only). It stores nothing and sends
nothing: its Telegram call gets the answer Python's got. Its document is held against the one Python stored; the
verdict goes to run_state CHECK_KEY and the log, and to Telegram when they differ.

run_state ENGINE_KEY {"mode"}: "shadow" (default) or "python" (no Rust).
"""
import logging
from typing import Any, Dict, Optional

import aiohttp

from config.settings import get_settings
from database import run_state
from strategy_validation.rust_shadow import BACKEND_DIR, engine_mode
from trading.rust_pipe import Pipe, clean, first_differences

logger = logging.getLogger(__name__)

ENGINE_KEY = "daily_check_engine"
CHECK_KEY = "daily_check_rust_last"
MODES = ("python", "shadow")
# py_daily.py's: hidden after the check time, documents stamped later did not exist then
TIME_FIELDS = {"strategy_validations": "validated_at", "paper_signal_logs": "timestamp",
               "signal_logs": "timestamp", "executed_trades": "timestamp", "paper_positions": "opened_at",
               "paper_signal_outcomes": "closed_at"}


def _hide_later(c: str, q: Dict[str, Any], now: str) -> Dict[str, Any]:
    if c == "daily_checks":   # Python's own document of this check is stamped `now`
        return {"$and": [q, {"at": {"$lt": now}}]}
    field = TIME_FIELDS.get(c)
    return {"$and": [q, {field: {"$not": {"$gt": now}}}]} if field else q


async def check(db, doc: Dict[str, Any], notify: bool) -> Optional[Dict[str, Any]]:
    """Rust's check at Python's `doc["at"]`, held against `doc`; None when the mode is python."""
    if await engine_mode(db, ENGINE_KEY, default="shadow", modes=MODES) == "python":
        return None
    from strategy_lab import job
    from strategy_validation import forward_test as fwd
    from strategy_validation.validation_engine import ValidationEngine

    settings = get_settings()
    now = doc["at"]
    bridge = settings.bridge_url.rstrip("/")
    names = {a.get("strategy", "") for a in await db.paper_accounts.find({}, {"strategy": 1}).to_list(None)}
    names |= set(await db.paper_trades.distinct("strategy"))
    header = {"ftmo_initial_capital": settings.ftmo_initial_capital, "telegram_chat_id": "0",
              "frozen": fwd.load_manifest(), "fingerprints": {n: fwd.strategy_fingerprint(n) for n in sorted(names)}}
    cases = [{"k": "case", "name": "production", "now": now, "notify": notify,
              "telegram_enabled": settings.telegram_notifications_enabled}]
    got: Dict[str, Any] = {}

    async def call(fn: str, a: Any) -> Any:
        if fn in ("find", "find_one"):
            cursor = db[a["c"]].find(_hide_later(a["c"], a["q"], now), a["f"])
            if a["sort"]:
                cursor = cursor.sort([tuple(s) for s in a["sort"]])
            docs = await cursor.to_list(None if fn == "find" else 1)
            return docs if fn == "find" else (docs[0] if docs else None)
        if fn == "insert_one":
            return None   # the shadow stores nothing: its document is the emitted one
        if fn == "validation_progress":
            return ValidationEngine.get_progress()
        if fn == "lab_progress":
            return job.progress()
        if fn == "http":
            if a["path"] == "telegram/sendMessage":   # not sent again: the answer Python's got
                return {"status": 200} if doc.get("notified") else {"status": 500, "text": "not sent by Python"}
            url = bridge + a["path"][len("bridge"):]
            try:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as s:
                    async with s.request(a["method"], url, json=a["json"]) as r:
                        try:
                            body = await r.json(content_type=None)
                        except Exception:
                            return {"status": r.status, "text": await r.text()}
                        return {"status": r.status, "json": body}
            except Exception as e:
                return {"raise": repr(e)}
        raise ValueError(f"unknown edge {fn}")

    async def emit(event: Dict[str, Any]) -> None:
        if event.get("k") == "doc":
            got.update(event)

    async def next_() -> Dict[str, Any]:
        return cases.pop(0) if cases else {"k": "end"}

    pipe = Pipe("daily check", ["daily-check", str(BACKEND_DIR)], header, call, emit, next_)
    failure = await pipe.run()
    if failure or "doc" not in got:
        result = {"at": now, "status": "error", "error": failure or "no document from botcore"}
    else:
        from trading import daily_check
        diffs = first_differences(got["doc"], clean(doc))
        if got["summary"] != daily_check.summary(doc):
            diffs.append("the Telegram summary differs")
        result = {"at": now, "status": "different" if diffs else "identical", "differences": diffs,
                  "alerts": len(doc["alerts"]), "questions": pipe.questions}
    await run_state.save(db, CHECK_KEY, result)
    logger.info(f"[daily check] Rust: {result['status']} {result.get('differences') or result.get('error') or ''}")
    if result["status"] != "identical":
        from trading.daily_check import _telegram
        await _telegram(f"🦀 Daily check en Rust : {result['status']}\n"
                        + "\n".join((result.get("differences") or [result.get("error", "")])[:5]))
    return result
