"""AI regime pilot (owner prompt, 2026-12-21). Before London and New York (07:30 and 13:00 UTC, Monday to Friday) an
LLM reads the context (context_builder) and gives each symbol BULL, BEAR, RANGE or NO_TRADE with a risk multiplier.
The paper account AI_REGIME_PILOT trades the strategies of PAPER_BEST_PER_SYMBOL on those symbols, through `gate`:
the same signals with and without the AI, so the two accounts measure what the regime adds.

Judged in paper forward only: an LLM has read the past, a backtest of it would be look-ahead by construction. Any
failure (context, LLM, JSON) gives NO_TRADE, and a regime not renewed in time expires to NO_TRADE by itself.
Every run is kept in ai_regime_runs (context, answer, model). Heavy imports stay inside the functions: paper_monitor
imports `gate` from here.
"""
import asyncio
import html
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

ACCOUNT_ID = "AI_REGIME_PILOT"
BEST_ACCOUNT_ID = "PAPER_BEST_PER_SYMBOL"
RUNS = "ai_regime_runs"
REGIMES = ("BULL", "BEAR", "RANGE", "NO_TRADE")
MULTIPLIERS = (0.0, 0.5, 1.0)
RUN_AT = ((7, 30), (13, 0))
MAX_AGE = timedelta(hours=18, minutes=30)   # a Friday regime does not carry over the weekend
GRACE = timedelta(minutes=15)               # the next run's own minutes
ICON = {"BULL": "🟢", "BEAR": "🔴", "RANGE": "🟡", "NO_TRADE": "⚪"}

SYSTEM = (
    "You classify the market regime of each symbol for the coming trading session (London opens around 07:30 UTC, "
    "New York around 13:30 UTC). A paper trading account follows your answer: BULL allows only long entries, BEAR "
    "only short entries, RANGE both sides at half risk, NO_TRADE no new entry. Use only the data given: FRED macro "
    "series, the economic calendar of the next 24 h (UTC times), news headlines, and each symbol's structure from "
    "closed H4 and D1 bars (price is the current one). Choose NO_TRADE when the trend is unclear and the range is not "
    "clean, when a high-impact event of the symbol's currencies falls in the session, or when data are missing. "
    "risk_multiplier: 1.0 for a clear regime, 0.5 for a weaker one, 0.0 with NO_TRADE. rationale: one short sentence "
    "naming the data that decided. Answer only the JSON object."
)


def no_trade(why: str) -> Dict[str, Any]:
    return {"regime": "NO_TRADE", "risk_multiplier": 0.0, "rationale": why}


def schema(symbols: List[str]) -> Dict[str, Any]:
    one = {"type": "object", "additionalProperties": False, "required": ["regime", "risk_multiplier", "rationale"],
           "properties": {"regime": {"type": "string", "enum": list(REGIMES)},
                          "risk_multiplier": {"type": "number", "enum": list(MULTIPLIERS)},
                          "rationale": {"type": "string"}}}
    return {"type": "object", "additionalProperties": False, "required": list(symbols),
            "properties": {s: one for s in symbols}}


def parse(answer: Any, symbols: List[str]) -> Dict[str, Dict[str, Any]]:
    """Each symbol's entry as the schema says, or NO_TRADE: the API's strict mode is not trusted."""
    out = {}
    for s in symbols:
        try:
            r = answer[s]
            regime, mult, why = r["regime"], r["risk_multiplier"], r["rationale"].strip()
            ok = (regime in REGIMES and type(mult) in (int, float) and float(mult) in MULTIPLIERS and bool(why)
                  and (regime != "NO_TRADE" or mult == 0))
        except (TypeError, KeyError, AttributeError):
            ok = False
        out[s] = {"regime": regime, "risk_multiplier": float(mult), "rationale": why[:300]} if ok \
            else no_trade("invalid JSON answer")
    return out


def gate(account: Dict[str, Any], symbol: str, side: str, now: datetime) -> Tuple[Optional[str], float]:
    """(refusal, risk multiplier) of a BUY or SELL on the pilot's account; (None, 1.0) on any other account.
    The same rule in Rust for the paper shadow: botcore paper::ai_regime_gate."""
    if account.get("account_id") != ACCOUNT_ID:
        return None, 1.0
    r = (account.get("ai_regime") or {}).get(symbol) or {}
    regime, until = r.get("regime", "NO_TRADE"), r.get("valid_until")
    if not until or now >= datetime.fromisoformat(until):
        return f"Rejected: AI regime of {symbol} expired or missing", 0.0
    mult = min(float(r.get("risk_multiplier") or 0.0), 0.5 if regime == "RANGE" else 1.0)
    if regime not in ("BULL", "BEAR", "RANGE") or mult <= 0.0:
        return f"Rejected: AI regime {regime} on {symbol}, no new entry", 0.0
    if (regime == "BULL" and side != "BUY") or (regime == "BEAR" and side != "SELL"):
        return f"Rejected: AI regime {regime} on {symbol} allows no {side}", 0.0
    return None, mult


def next_run(now: datetime) -> datetime:
    for days in range(8):
        for h, m in RUN_AT:
            t = (now + timedelta(days=days)).replace(hour=h, minute=m, second=0, microsecond=0)
            if t > now and t.weekday() < 5:
                return t
    raise AssertionError("unreachable")


def valid_until(at: datetime) -> datetime:
    return min(next_run(at), at + MAX_AGE) + GRACE


async def _assignments(db) -> Dict[str, str]:
    """PAPER_BEST_PER_SYMBOL's strategy on each pilot symbol, else today's best mapping (the same rule)."""
    from ai_pilot.context_builder import SYMBOLS
    best = (await db["paper_accounts"].find_one({"account_id": BEST_ACCOUNT_ID}) or {}).get("assignments")
    if not best:
        from config.settings import get_settings
        from strategy_validation.best_per_symbol import load_best_per_symbol
        mapping = await load_best_per_symbol(db, get_settings().live_disabled_strategies)
        best = {p["symbol"]: p["strategy"] for p in mapping["pairs"]}
    return {s: best[s] for s in SYMBOLS if s in best}


async def _store(db, regimes: Dict[str, Dict[str, Any]], until: datetime) -> Dict[str, str]:
    """The regimes on the account, created and started the first time. A stopped account stays stopped."""
    from paper_trading.paper_engine import paper_engine
    assignments = await _assignments(db)
    created = not await db["paper_accounts"].find_one({"account_id": ACCOUNT_ID})
    if created:
        await paper_engine.create_account(db, strategy_name=ACCOUNT_ID, account_id=ACCOUNT_ID,
                                          symbols=list(assignments), risk_pct=1.0)
    await db["paper_accounts"].update_one({"account_id": ACCOUNT_ID}, {"$set": {
        "assignments": assignments, "symbols": list(assignments),
        "ai_regime": {s: {**r, "valid_until": until.isoformat()} for s, r in regimes.items()}}})
    if created:
        await paper_engine.set_running(db, ACCOUNT_ID, True, symbols=list(assignments))
    return assignments


async def daily_report(db, now: datetime) -> str:
    """The pilot's last 24 h, and PAPER_BEST_PER_SYMBOL's on the same symbols (the same signals without the AI)."""
    since = (now - timedelta(hours=24)).isoformat()
    account = await db["paper_accounts"].find_one({"account_id": ACCOUNT_ID}) or {}
    symbols = list(account.get("assignments") or {})

    async def closed(account_id: str) -> str:
        trades = await db["paper_trades"].find({"account_id": account_id, "symbol": {"$in": symbols},
                                                "closed_at": {"$gte": since}}, {"profit": 1}).to_list(None)
        won = sum(float(t.get("profit") or 0) > 0 for t in trades)
        return f"{len(trades)} closed, {won} won, {sum(float(t.get('profit') or 0) for t in trades):+.2f} $"

    refused = await db["paper_signal_logs"].count_documents({"account_id": ACCOUNT_ID, "timestamp": {"$gte": since},
                                                             "reason": {"$regex": "^Rejected: AI regime"}})
    return (f"📒 Pilot, last 24 h: {await closed(ACCOUNT_ID)}, {refused} signals refused by the regime, "
            f"balance {float(account.get('balance') or 0):,.2f} $\n"
            f"Same symbols without the AI ({BEST_ACCOUNT_ID}): {await closed(BEST_ACCOUNT_ID)}")


def summary(doc: Dict[str, Any], assignments: Dict[str, str]) -> str:
    lines = [f"🤖 <b>AI regime</b> {doc['at'][11:16]} UTC ({doc['session']}), {html.escape(doc['model'] or 'no model')}"]
    for s, r in doc["regimes"].items():
        traded = html.escape(assignments[s]) if s in assignments else "not traded"
        mult = f" ×{r['risk_multiplier']:g}" if r["regime"] != "NO_TRADE" else ""
        lines.append(f"{ICON[r['regime']]} {s} <b>{r['regime']}</b>{mult} ({traded}): {html.escape(r['rationale'])}")
    lines.append(f"Valid until {doc['valid_until'][11:16]} UTC.")
    lines += [f"⚠️ {html.escape(e[:200])}" for e in doc["errors"]]
    return "\n".join(lines)


def consensus(a: Dict[str, Dict[str, Any]], b: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """The same regime in both passes, at the lower of the two multipliers, else NO_TRADE (owner, 2026-12-23)."""
    return {s: {**a[s], "risk_multiplier": min(a[s]["risk_multiplier"], b[s]["risk_multiplier"])}
            if a[s]["regime"] == b[s]["regime"]
            else no_trade(f"passes disagree: {a[s]['regime']} x{a[s]['risk_multiplier']:g} "
                          f"vs {b[s]['regime']} x{b[s]['risk_multiplier']:g}")
            for s in a}


async def decide(now: datetime) -> Tuple[Dict[str, Dict[str, Any]], Optional[str], List[str], Optional[Dict], List[Dict]]:
    """(regimes, model, errors, context, passes): context, LLM, JSON, with NO_TRADE wherever a step failed. Writes
    nothing. The LLM is asked twice, symbols in order then reversed: at temperature 0 the answer is fixed for one
    input but moved with the order on 8 symbols of 20 in the bench of 2026-12-22, so only a regime both passes give
    is kept. Each pass has llm_client's timeouts: at worst ~8 min, within the old regime's 15 min of grace."""
    from ai_pilot import context_builder
    from ai_pilot.llm_client import LLMError, chat_json
    symbols = list(context_builder.SYMBOLS)
    regimes = {s: no_trade("context unavailable") for s in symbols}
    errors: List[str] = []
    model, context, passes = None, None, []
    try:
        context = await context_builder.build(now)
    except Exception as e:
        errors.append(f"context: {e!r}")
    if context:
        usable = [s for s in symbols if "error" not in context["symbols"][s]]
        for s in set(symbols) - set(usable):
            regimes[s] = no_trade(f"no price data ({context['symbols'][s]['error'][:120]})")
        if usable:
            try:
                for order in (usable, usable[::-1]):
                    seen = {**context, "symbols": {s: context["symbols"][s] for s in order}}
                    messages = [{"role": "system", "content": SYSTEM},
                                {"role": "user", "content": json.dumps(seen, ensure_ascii=False, default=str)}]
                    answer, model = await chat_json(messages, schema(order))
                    passes.append(parse(answer, usable))
                regimes.update(consensus(*passes))
            except LLMError as e:   # one pass missing = no consensus
                errors.append(f"LLM: {e}")
                regimes.update({s: no_trade("LLM unavailable") for s in usable})
    return regimes, model, errors, context, passes


async def run(db, notify: bool = True, now: Optional[datetime] = None) -> Dict[str, Any]:
    """One regime update (decide), then the account, ai_regime_runs and Telegram."""
    now = now or datetime.now(timezone.utc)
    regimes, model, errors, context, passes = await decide(now)
    until = valid_until(now)
    doc = {"at": now.isoformat(), "session": "London" if now.hour < 12 else "New York", "model": model,
           "valid_until": until.isoformat(), "regimes": regimes, "passes": passes, "errors": errors, "context": context}
    for s, r in regimes.items():
        logger.info(f"[AI pilot] {s} {r['regime']} x{r['risk_multiplier']}: {r['rationale']}")
    assignments = await _store(db, regimes, until)
    doc["notified"] = False
    if notify:
        from trading.daily_check import _telegram
        text = summary(doc, assignments)
        if doc["session"] == "London":
            text += "\n" + html.escape(await daily_report(db, now))
        doc["notified"] = await _telegram(text)
    await db[RUNS].insert_one(dict(doc))
    return doc


async def scheduler_loop(db) -> None:
    """07:30 and 13:00 UTC, Monday to Friday; at a backend start on a weekday, once at once if no regime is valid."""
    try:
        account = await db["paper_accounts"].find_one({"account_id": ACCOUNT_ID}) or {}
        now = datetime.now(timezone.utc)
        valid = [r for r in (account.get("ai_regime") or {}).values()
                 if datetime.fromisoformat(r["valid_until"]) > now]
        if now.weekday() < 5 and not valid:
            await run(db)
    except asyncio.CancelledError:
        raise
    except Exception as e:
        logger.error(f"[AI pilot] start run failed: {e!r}")
    while True:
        target = next_run(datetime.now(timezone.utc))
        # sleep can wake a second early on the wall clock: the runs of 2026-12-21 at 07:29:59 and 12:59:59 took
        # 07:30 and 13:00 for their next run, so their regimes expired after 15 minutes
        while (left := (target - datetime.now(timezone.utc)).total_seconds()) > 0:
            await asyncio.sleep(left)
        try:
            await run(db)
        except asyncio.CancelledError:
            raise
        except Exception as e:   # the account's regime then expires to NO_TRADE by itself
            logger.error(f"[AI pilot] run failed: {e!r}")
