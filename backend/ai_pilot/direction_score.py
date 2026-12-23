"""Is the pilot's LLM right about the session's direction, and better than the plain H4/D1 trend? (owner, 2026-12-23)

The pilot's P&L would need about 12 years to show a 0.15 R effect; its direction calls answer in about 6 months. Every
BULL or BEAR of a run (the consensus of the two passes) is held against the price at the end of its session: 13:00 UTC
for a London run, 21:00 UTC for a New York one. RANGE and NO_TRADE say nothing of the direction: not scored.

Rule written before the first scored run, not to be changed after it:
- runs from SCORE_FROM on, of the model in use (another model starts its own count);
- a run with less than MIN_LEFT before its session's end, or a session without a move, is not scored;
- baseline: the D1 trend label the LLM was given, the H4 label when D1 is mixed, nothing when H4 contradicts D1;
- verdict at TARGET scored calls (80 % power for 55 % against 50 %): keep the filter only if the LLM is right on
  RIGHT_MIN or more of its calls and more often than the baseline on its own; else drop it.
Calls on five symbols of one session move together, so TARGET is a minimum. Being right is not yet a profit: the mean
move in the call's direction, in H4 ATR, is given with it.

Read-only for paper: stores `direction` {symbol: {llm, trend, move_atr}} on each document of ai_regime_runs.
"""
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

RUNS = "ai_regime_runs"
SCORE_FROM = "2026-12-24"
MIN_LEFT = timedelta(hours=2)
TARGET = 780
RIGHT_MIN = 0.55
M15, BARS = 15, 1000   # about 10 days: the runs missed while the PC was off are scored later
SIDE = {"BULL": 1, "BEAR": -1}
TREND = {"up": 1, "down": -1, "mixed": 0}


def session_end(at: datetime) -> datetime:
    return at.replace(hour=13 if at.hour < 13 else 21, minute=0, second=0, microsecond=0)


def trend_side(structure: Dict[str, Any]) -> int:
    d1, h4 = (TREND[structure[k]["label"]] for k in ("d1_trend", "h4_trend"))
    return 0 if d1 * h4 < 0 else d1 or h4


def session_close(bars: List[Dict[str, float]], at: datetime, end: datetime) -> Optional[float]:
    """Close of the last M15 bar that opened after `at` and closed by `end`; None when the market was shut."""
    from config.ftmo_rules import server_time
    first, last = (server_time(t).replace(tzinfo=timezone.utc).timestamp() for t in (at, end))
    inside = [b["close"] for b in bars if first <= b["time"] and b["time"] + M15 * 60 <= last]
    return inside[-1] if inside else None


async def score_pending(db, now: datetime) -> None:
    """Scores the runs whose session is over. A symbol the bridge does not answer for leaves its run for next time."""
    import aiohttp
    from ai_pilot.context_builder import _bars
    waiting = [r for r in await db[RUNS].find({"direction": {"$exists": False}, "at": {"$gte": SCORE_FROM}}).to_list(None)
               if session_end(datetime.fromisoformat(r["at"])) <= now]
    bars: Dict[str, List[Dict[str, float]]] = {}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
        for run in waiting:
            at = datetime.fromisoformat(run["at"])
            end, out = session_end(at), {}
            asked = run["regimes"] if run.get("model") and end - at >= MIN_LEFT else {}
            for s in asked:
                structure = run["context"]["symbols"][s]
                if "error" in structure:
                    continue
                if s not in bars:
                    bars[s] = await _bars(session, s, M15, BARS)
                close = session_close(bars[s], at, end)
                if close is None or close == structure["price"]:
                    continue
                out[s] = {"llm": SIDE.get(run["regimes"][s]["regime"], 0), "trend": trend_side(structure),
                          "move_atr": round((close - structure["price"]) / structure["atr14_h4"], 3)}
            await db[RUNS].update_one({"at": run["at"]}, {"$set": {"direction": out}})


def tally(scores: List[Dict[str, Any]], who: str) -> Dict[str, float]:
    moves = [s[who] * s["move_atr"] for s in scores if s[who]]
    n = len(moves)
    return {"calls": n, "right": sum(m > 0 for m in moves) / n if n else 0.0, "move_atr": sum(moves) / n if n else 0.0}


def verdict(llm: Dict[str, float], trend: Dict[str, float]) -> str:
    if llm["calls"] < TARGET:
        return f"{llm['calls']}/{TARGET} calls, no verdict yet"
    return "KEEP" if llm["right"] >= RIGHT_MIN and llm["right"] > trend["right"] else "DROP"


async def report(db, model: str) -> str:
    runs = await db[RUNS].find({"model": model, "at": {"$gte": SCORE_FROM}}).to_list(None)
    scores = [s for r in runs for s in (r.get("direction") or {}).values()]
    llm, trend = tally(scores, "llm"), tally(scores, "trend")
    line = lambda t: f"{t['right']:.0%} right on {t['calls']} calls ({t['move_atr']:+.2f} H4 ATR each)"  # noqa: E731
    return f"🎯 Direction since {SCORE_FROM}: LLM {line(llm)}; H4/D1 trend {line(trend)}. {verdict(llm, trend)}"
