"""Daily consistency check (owner, 2026-12-05), read-only. It changes no trade, account or setting.

1. Twins: each live order against the paper accounts that follow the same strategy on the symbol, and each paper
   trade against live when live was analysing that pair. A missing twin is explained by the other side's refused
   signal (its reason). A HOLD there, or no log at all, is unexplained: an alert.
2. Lots: each trade closed in the window, the $ it would have lost at its first stop (read from its own P&L per price
   unit, commission included) against the sizing rule: 1 % of min(balance, initial), 0.5 % in drawdown.
3. Runs: nightly validation saved and without errors, cut runs not resumed, the tuning saving settings, paper and live
   analysing while the market is open, the MT5 bridge.
4. Drift: paper against the backtest of the same pairs (forward_test.drift); a strategy newly flagged is an alert.
5. Slippage (audit P4, 2026-12-06): live orders of the last 7 days, the fill against the quote read just before the
   order and the spread then, in R of the stop, against what the validator charges; worse than charged is an alert.

It runs at 21:30 UTC, after New York's close and far from the 02:00 validation. Its result is stored in daily_checks
and its summary goes to Telegram and to the Dashboard card."""
import asyncio
import html
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import aiohttp

from backtesting.engine import DEFAULT_EXECUTION, SYMBOL_EXECUTION, spread_at
from config.ftmo_rules import market_closed, server_time
from config.risk_config import M15_MAX_RISK_PCT, M15_RISK_DRAWDOWN_PCT
from config.settings import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

COLLECTION = "daily_checks"
RUN_AT = (21, 30)                     # UTC
WINDOW = timedelta(hours=24)
TWIN_GAP = timedelta(minutes=20)      # paper enters about 25 s after live, and a signal can come again a bar later
RISK_SLACK = 1.10                     # fills against the signal's price, conversion rates
MIN_GROSS = 5.0                       # below, the cents of a P&L make its $ a price unit too rough
STALE_VALIDATION = timedelta(hours=26)
QUIET_MINUTES = 60                    # live and paper log every symbol every 15 min, HOLD included
LIVE_DAYS = timedelta(days=7)         # live orders read for the trades closed in the window

_state: Dict[str, Any] = {"running": False}


def _t(value) -> Optional[datetime]:
    if not value:
        return None
    if isinstance(value, datetime):
        t = value
    else:
        try:
            t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _near(a, b) -> bool:
    ta, tb = _t(a), _t(b)
    return ta is not None and tb is not None and abs(ta - tb) <= TWIN_GAP


def _hm(value) -> str:
    t = _t(value)
    return t.strftime("%d/%m %H:%M") if t else "?"


def _seen(logs: List[Dict[str, Any]], at) -> str:
    """What the side without a twin logged closest to the other's entry."""
    log = min(logs, key=lambda l: abs(_t(l.get("timestamp")) - _t(at)))
    return f"{log.get('signal')} ({str(log.get('reason') or '')[:120]})"


def follows(account: Dict[str, Any], strategy: str, symbol: str) -> bool:
    if account.get("assignments"):   # the best-strategy-a-symbol account
        return account["assignments"].get(symbol) == strategy
    return account.get("strategy") == strategy and symbol in (account.get("symbols") or [])


def twin_report(live_orders, live_logs, paper_trades, paper_logs, accounts, since: datetime) -> Dict[str, Any]:
    out: Dict[str, Any] = {"matched": 0, "explained": [], "unexplained": []}
    for o in live_orders:
        at = o.get("timestamp")
        if not _t(at) or _t(at) < since:
            continue
        s, x, side = o.get("strategy", ""), o["symbol"], o["action"]
        label = f"live {side} {x} {s} {_hm(at)}"
        followers = [a for a in accounts if follows(a, s, x)]
        running = [a for a in followers if a.get("is_running")]
        if not running:
            out["explained"].append(f"{label}: " + ("its paper account is stopped or paused" if followers
                                                    else "no paper account follows it"))
            continue
        for a in running:
            aid = a["account_id"]
            if any(p.get("account_id") == aid and p.get("symbol") == x and p.get("action") == side
                   and _near(p.get("opened_at"), at) for p in paper_trades):
                out["matched"] += 1
                continue
            near = [l for l in paper_logs if l.get("account_id") == aid and l.get("symbol") == x
                    and _near(l.get("timestamp"), at)]
            refused = [l for l in near if l.get("signal") == side and not l.get("executed")]
            if refused:
                out["explained"].append(f"{label}, paper {aid}: {refused[0].get('reason')}")
            else:
                out["unexplained"].append(f"{label}: paper {aid} " + (f"saw {_seen(near, at)}" if near
                                                                       else "logged nothing then"))

    done: List[Tuple[str, str, str, Any]] = []   # the strategy's own account and the best one take the same signal
    for p in paper_trades:
        at = p.get("opened_at")
        if not _t(at) or _t(at) < since:
            continue
        s, x, side = p.get("strategy", ""), p.get("symbol"), p.get("action")
        if any(d[:3] == (s, x, side) and _near(d[3], at) for d in done):
            continue
        done.append((s, x, side, at))
        near = [l for l in live_logs if l.get("strategy_name") == s and l.get("symbol") == x
                and _near(l.get("timestamp"), at)]
        if not near:
            continue   # live was not analysing this pair then: no twin to expect
        if any(o.get("strategy") == s and o.get("symbol") == x and o.get("action") == side
               and _near(o.get("timestamp"), at) for o in live_orders):
            continue   # counted from the live side
        label = f"paper {side} {x} {s} {_hm(at)}"
        refused = [l for l in near if l.get("signal") == side and not l.get("signal_executed")]
        if refused:
            out["explained"].append(f"{label}, live: {refused[0].get('reason')}")
        else:
            out["unexplained"].append(f"{label}: live saw {_seen(near, at)}")
    return out


def risk_at_stop(entry, exit_, stop, gross, commission) -> Optional[float]:
    """$ the trade would have lost at its first stop: its own P&L per price unit times the stop distance, plus the
    round-trip commission. None when the trade cannot tell it (no stop, closed at entry, P&L of a few cents)."""
    if None in (entry, exit_, stop, gross) or abs(gross) < MIN_GROSS or exit_ == entry or stop == entry:
        return None
    return abs(gross / (exit_ - entry)) * abs(entry - stop) + abs(commission or 0.0)


def risk_limit(risk_pct: float, initial: float, balance: Optional[float]) -> float:
    """The sizing rule of live and paper: min(risk %, 1 %) of min(balance, initial), 0.5 % in drawdown. Without the
    balance of the moment, the 1 % of the initial capital (the cap)."""
    pct = min(risk_pct or M15_MAX_RISK_PCT, M15_MAX_RISK_PCT)
    if balance is None:
        return pct / 100 * initial
    if balance < initial:
        pct = min(pct, M15_RISK_DRAWDOWN_PCT)
    return pct / 100 * min(balance, initial)


def lot_report(trades: List[Dict[str, Any]]) -> Dict[str, Any]:
    """trades: label, entry, exit, stop, gross, commission, limit."""
    out: Dict[str, Any] = {"checked": 0, "not_measurable": 0, "over": []}
    for t in trades:
        risk = risk_at_stop(t["entry"], t["exit"], t["stop"], t["gross"], t["commission"])
        if risk is None:
            out["not_measurable"] += 1
            continue
        out["checked"] += 1
        if risk > t["limit"] * RISK_SLACK:
            out["over"].append(f"{t['label']}: {risk:.0f} $ at its stop, the rule allows {t['limit']:.0f} $")
    return out


SLIPPAGE_MIN_ORDERS = 10   # a symbol's mean over fewer orders is noise


def slippage_report(orders: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Per symbol, means in R of the stop: real slippage (fill - quote, + is worse) against the validator's (half its
    slippage_pips at the entry), and the spread at the order against the validator's at that server hour. Orders
    without a quote (before 2026-12-06) are left out."""
    rows: Dict[str, Dict[str, float]] = {}
    for o in orders:
        fill, quote, stop, at = o.get("fill_price"), o.get("quote_price"), o.get("stop_loss"), _t(o.get("timestamp"))
        if not fill or not quote or not stop or not at or fill == stop:
            continue
        symbol, risk = o.get("symbol", ""), abs(float(fill) - float(stop))
        spec = SYMBOL_EXECUTION.get(symbol, DEFAULT_EXECUTION)
        sign = 1.0 if str(o.get("action", "")).upper() == "BUY" else -1.0
        r = rows.setdefault(symbol, {"orders": 0, "slip_r": 0.0, "model_slip_r": 0.0, "spread_r": 0.0,
                                     "model_spread_r": 0.0})
        r["orders"] += 1
        r["slip_r"] += sign * (float(fill) - float(quote)) / risk
        r["model_slip_r"] += spec["slippage_pips"] * spec["pip_size"] / 2.0 / risk
        r["spread_r"] += float(o.get("spread_at_send") or 0.0) / risk
        r["model_spread_r"] += spread_at(symbol, server_time(at).hour) / risk
    alerts, info = [], []
    for symbol, r in sorted(rows.items()):
        for key in ("slip_r", "model_slip_r", "spread_r", "model_spread_r"):
            r[key] = round(r[key] / r["orders"], 4)
        line = (f"{symbol}: {r['orders']} orders, slippage {r['slip_r']:+.3f} R (backtest {r['model_slip_r']:.3f}), "
                f"spread {r['spread_r']:.3f} R (backtest {r['model_spread_r']:.3f})")
        worse = r["slip_r"] > r["model_slip_r"] or r["spread_r"] > r["model_spread_r"]
        (alerts if worse and r["orders"] >= SLIPPAGE_MIN_ORDERS else info).append(
            f"slippage: {line}" + (": the backtest charges less" if worse else ""))
    return {"symbols": rows, "alerts": alerts, "info": info}


def _open_minutes(start: datetime, end: datetime) -> int:
    """Minutes of [start, end] when forex trades, in 15-minute steps."""
    n, t = 0, start
    while t < end:
        n += 0 if market_closed("EURUSD", t) else 15
        t += timedelta(minutes=15)
    return n


def live_silences(log_times, since: datetime, now: datetime, live_run: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    """Stretches of more than an hour of open market with no live log. An alert when live was on all along (on since
    live_run['at']); otherwise information, live may have been stopped then."""
    on = bool(live_run.get("running"))
    changed = _t(live_run.get("at")) or since
    points = [since] + sorted(t for t in map(_t, log_times) if t) + ([now] if on else [])
    alerts, info = [], []
    for a, b in zip(points, points[1:]):
        minutes = _open_minutes(a, b)
        if minutes <= QUIET_MINUTES:
            continue
        text = f"live analysed nothing from {_hm(a)} to {_hm(b)} UTC ({minutes / 60:.1f} h of open market)"
        if on and a >= changed - timedelta(minutes=15):
            alerts.append(text)
        elif on or b <= changed:
            info.append(text + ": live may have been stopped then")
    return alerts, info


async def _bridge_health() -> Optional[Dict[str, Any]]:
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as session:
            async with session.get(f"{settings.bridge_url.rstrip('/')}/health") as resp:
                return await resp.json() if resp.status == 200 else None
    except Exception:
        return None


async def _paper_lots(db, accounts, since: datetime) -> List[Dict[str, Any]]:
    closed = await db.paper_trades.find(
        {"closed_at": {"$gte": since.isoformat()}},
        {"_id": 0, "account_id": 1, "symbol": 1, "strategy": 1, "action": 1, "volume": 1, "entry_price": 1,
         "exit_price": 1, "initial_stop": 1, "stop_loss": 1, "gross_profit": 1, "commission": 1, "opened_at": 1},
    ).to_list(None)
    by_id = {a["account_id"]: a for a in accounts}
    history: Dict[str, List[Dict[str, Any]]] = {}
    for aid in {t["account_id"] for t in closed}:
        history[aid] = await db.paper_trades.find({"account_id": aid},
                                                  {"_id": 0, "profit": 1, "closed_at": 1}).to_list(None)
    rows = []
    for t in closed:
        a = by_id.get(t["account_id"], {})
        initial = a.get("initial_balance") or 10_000.0
        past = history.get(t["account_id"], [])
        balance = None
        # The balance before the trade, rebuilt from the closed trades; trusted when it lands on today's balance
        # (2026-12-05: 44 of 54 accounts within 1 $, the rest within 7 $ of rounding).
        if abs(initial + sum(p.get("profit") or 0.0 for p in past) - (a.get("balance") or 0.0)) < 50:
            balance = initial + sum(p.get("profit") or 0.0 for p in past
                                    if _t(p.get("closed_at")) and _t(p["closed_at"]) < _t(t["opened_at"]))
            if abs(balance - initial) < 10:   # within the rebuild's few $ of the 0.5 % line: the lenient side
                balance = initial
        rows.append({"label": f"paper {t['account_id']} {t['action']} {t['symbol']} {t.get('volume')} lot "
                              f"{_hm(t['opened_at'])}",
                     "entry": t.get("entry_price"), "exit": t.get("exit_price"),
                     "stop": t.get("initial_stop") or t.get("stop_loss"), "gross": t.get("gross_profit"),
                     "commission": t.get("commission"), "limit": risk_limit(a.get("risk_pct"), initial, balance)})
    return rows


async def _runs(db, now: datetime, prev: Dict[str, Any], accounts, live_run, bridge) -> Dict[str, Any]:
    from database import run_state
    from strategy_lab import job
    from strategy_validation.validation_engine import RUN_KEY as VALIDATION_KEY, ValidationEngine

    alerts, info = [], []
    validating = bool(ValidationEngine.get_progress().get("running"))
    last = await db.strategy_validations.find_one({}, {"_id": 0, "validated_at": 1}, sort=[("validated_at", -1)])
    last_at = _t((last or {}).get("validated_at"))
    if validating:
        info.append("validation: running")
    elif last_at is None or now - last_at > STALE_VALIDATION:
        alerts.append(f"validation: nothing saved since {_hm(last_at)}, the nightly run did not run")
    failed = await db.strategy_validations.find(
        {"validated_at": {"$gte": (now - STALE_VALIDATION).isoformat()}, "error": {"$nin": [None, ""]}},
        {"_id": 0, "strategy_name": 1, "symbol": 1, "error": 1}).to_list(None)
    if failed:
        alerts.append(f"validation: {len(failed)} tests failed since {_hm(now - STALE_VALIDATION)}: " + "; ".join(
            f"{d.get('strategy_name')} {d.get('symbol')}: {str(d.get('error'))[:60]}" for d in failed[:5]))
    if await run_state.load(db, VALIDATION_KEY) and not validating:
        alerts.append("validation: a run was cut by a restart and has not resumed")

    lab = await asyncio.to_thread(job.progress)
    lab_running = bool(lab.get("running"))
    if await run_state.load(db, job.RUN_KEY) and not lab_running:
        alerts.append("strategy lab: a run was cut by a restart and has not resumed")
    sims = lab.get("simulations_total")
    if lab_running and lab.get("kind") == "tune":
        info.append(f"tuning: {lab.get('done', 0)}/{lab.get('total', 0)} searches, {sims} settings saved in all")
        prev_runs = prev.get("runs") or {}
        if prev_runs.get("lab_running") and prev_runs.get("lab_simulations") == sims:
            alerts.append(f"strategy lab: the tuning saved no setting since the last check ({sims} in all)")
    old = set((prev.get("runs") or {}).get("lab_errors") or [])
    new_errors = [e for e in lab.get("errors") or [] if e not in old]
    if new_errors:
        alerts.append(f"strategy lab: {len(new_errors)} new errors: " + "; ".join(e[:80] for e in new_errors[:3]))

    running_accounts = [a for a in accounts if a.get("is_running")]
    quiet = []
    for a in running_accounts:   # through the (account_id, timestamp) index
        last_log = await db.paper_signal_logs.find_one({"account_id": a["account_id"]}, {"_id": 0, "timestamp": 1},
                                                       sort=[("timestamp", -1)])
        last_log_at = _t((last_log or {}).get("timestamp"))
        if last_log_at is None or _open_minutes(last_log_at, now) > QUIET_MINUTES:
            quiet.append(a["account_id"])
    if quiet:
        alerts.append(f"paper: {len(quiet)} of {len(running_accounts)} running accounts logged nothing for over an "
                      f"hour of open market: " + ", ".join(quiet[:6]))

    if bridge is None:
        if running_accounts or live_run.get("running"):
            alerts.append("MT5 bridge unreachable: paper and live get no prices")
    elif not bridge.get("mt5_connected") or bridge.get("mt5_terminal") is False:
        alerts.append("MT5 bridge up but MT5 not connected")
    info.append("live: " + ("on" if live_run.get("running") else "stopped") + f" since {_hm(live_run.get('at'))}")
    return {"alerts": alerts, "info": info,
            "state": {"lab_running": lab_running, "lab_simulations": sims,
                      "lab_errors": (lab.get("errors") or [])[-50:]}}


async def _drift(db, prev: Dict[str, Any]) -> Dict[str, Any]:
    from strategy_validation.forward_test import forward_report

    rows = (await forward_report(db))["strategies"]
    flagged = {r["strategy"]: {"status": r["drift"]["status"], "z": r["drift"].get("z")}
               for r in rows if (r.get("drift") or {}).get("status") in ("worse", "better")}
    before = prev.get("drift") or {}
    alerts = [f"drift: {name} paper now runs {d['status']} than the backtest of its pairs (z {d['z']})"
              for name, d in flagged.items() if (before.get(name) or {}).get("status") != d["status"]]
    info = [f"drift flagged on {len(flagged)} strategies: "
            + ", ".join(f"{n} {d['status']}" for n, d in sorted(flagged.items()))] if flagged else []
    return {"flagged": flagged, "alerts": alerts, "info": info}


async def _telegram(text: str) -> bool:
    if not settings.telegram_notifications_enabled:
        return False
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
            async with session.post(f"{settings.telegram_api_base}/sendMessage",
                                    json={"chat_id": settings.telegram_chat_id, "text": text[:4000],
                                          "parse_mode": "HTML", "disable_web_page_preview": True}) as resp:
                if resp.status == 200:
                    return True
                logger.warning(f"[daily check] Telegram refused the summary ({resp.status}): {await resp.text()}")
    except Exception as e:
        logger.warning(f"[daily check] Telegram summary not sent: {e!r}")
    return False


def summary(doc: Dict[str, Any]) -> str:
    alerts = doc["alerts"]
    lines = [f"🔎 <b>Daily check</b> {_hm(doc['at'])} UTC: "
             + (f"{len(alerts)} alert{'s' if len(alerts) > 1 else ''}" if alerts else "nothing abnormal")]
    lines += [f"⚠️ {html.escape(a[:300])}" for a in alerts[:12]]
    if len(alerts) > 12:
        lines.append(f"… {len(alerts) - 12} more on the Dashboard")
    tw, lots = doc["twins"], doc["lots"]
    lines.append(f"Live/paper twins: {tw['matched']} matched, {len(tw['explained'])} explained, "
                 f"{len(tw['unexplained'])} unexplained. Lots: {lots['checked']} checked, {len(lots['over'])} over.")
    return "\n".join(lines)


def is_running() -> bool:
    return _state["running"]


async def run(db, notify: bool = True) -> Optional[Dict[str, Any]]:
    """One check of the last 24 h, stored in daily_checks. None when one is already running."""
    if _state["running"] or db is None:
        return None
    _state["running"] = True
    try:
        from api.routes.live_trading_routes import live_trade_rows
        from paper_trading.paper_monitor import PAPER_DISABLED_STRATEGIES
        from strategies.strategy_factory import StrategyFactory
        from trading.live_trading_engine import LIVE_RUN_KEY

        now = datetime.now(timezone.utc)
        since = now - WINDOW
        early = (since - TWIN_GAP).isoformat()
        prev = await db[COLLECTION].find_one({}, {"_id": 0}, sort=[("at", -1)]) or {}
        accounts = await db.paper_accounts.find({}, {
            "_id": 0, "account_id": 1, "strategy": 1, "symbols": 1, "is_running": 1, "assignments": 1,
            "initial_balance": 1, "balance": 1, "risk_pct": 1}).to_list(None)
        paused = [a["account_id"] for a in accounts if a.get("is_running") and not a.get("assignments")
                  and StrategyFactory.base_name(a.get("strategy", "")) in PAPER_DISABLED_STRATEGIES]
        for a in accounts:
            if a["account_id"] in paused:
                a["is_running"] = False   # paper_monitor skips its strategy whatever the account says
        live_run = ((await db.user_settings.find_one({"key": LIVE_RUN_KEY})) or {}).get("value") or {}
        orders = await db.executed_trades.find({"ticket": {"$exists": True},
                                                "timestamp": {"$gte": (now - LIVE_DAYS).isoformat()}},
                                               {"_id": 0, "ai_analysis": 0}).to_list(None)
        live_logs = await db.signal_logs.find({"timestamp": {"$gte": early}}, {
            "_id": 0, "strategy_name": 1, "symbol": 1, "signal": 1, "signal_executed": 1, "reason": 1,
            "timestamp": 1}).to_list(None)
        fields = {"_id": 0, "account_id": 1, "strategy": 1, "symbol": 1, "action": 1, "opened_at": 1}
        paper = (await db.paper_trades.find({"opened_at": {"$gte": early}}, fields).to_list(None)
                 + await db.paper_positions.find({"opened_at": {"$gte": early}}, fields).to_list(None))
        paper_logs = []
        for o in orders:   # the paper logs around each live order, account by account (indexed)
            at = _t(o.get("timestamp"))
            if not at or at < since:
                continue
            for a in accounts:
                if a.get("is_running") and follows(a, o.get("strategy", ""), o["symbol"]):
                    paper_logs += await db.paper_signal_logs.find(
                        {"account_id": a["account_id"], "symbol": o["symbol"],
                         "timestamp": {"$gte": (at - TWIN_GAP).isoformat(), "$lte": (at + TWIN_GAP).isoformat()}},
                        {"_id": 0, "account_id": 1, "symbol": 1, "signal": 1, "executed": 1, "reason": 1,
                         "timestamp": 1}).to_list(None)
        twins = twin_report([o for o in orders if o.get("timestamp", "") >= early], live_logs, paper, paper_logs,
                            accounts, since)

        bridge = await _bridge_health()
        lot_rows = await _paper_lots(db, accounts, since)
        live_lots_read = bool(bridge)
        if live_lots_read:
            for r in await live_trade_rows(orders):
                if r["status"] == "closed" and _t(r["closed_at"]) and _t(r["closed_at"]) >= since:
                    # shortcut: live is held to the 1 % cap, its 0.5 % drawdown step is not rebuilt (needs the MT5
                    # balance of the moment); rebuild it if a live drawdown lot ever looks wrong
                    lot_rows.append({"label": f"live {r['action']} {r['symbol']} {r['volume']} lot "
                                              f"{_hm(r['opened_at'])} #{r['ticket']}",
                                     "entry": r["entry"], "exit": r["exit"], "stop": r["stop_loss"],
                                     "gross": r["gross"], "commission": r["commission"],
                                     "limit": risk_limit(M15_MAX_RISK_PCT, settings.ftmo_initial_capital, None)})
        lots = lot_report(lot_rows)

        runs = await _runs(db, now, prev, accounts, live_run, bridge)
        silence_alerts, silence_info = live_silences([l["timestamp"] for l in live_logs if l.get("timestamp")],
                                                     since, now, live_run)
        try:
            drift = await _drift(db, prev)
        except Exception as e:
            drift = {"flagged": prev.get("drift") or {}, "alerts": [f"drift: not computed ({e!r})"], "info": []}

        slippage = slippage_report(orders)
        alerts = ([f"twin: {u}" for u in twins["unexplained"]] + [f"lot: {o}" for o in lots["over"]]
                  + runs["alerts"] + silence_alerts + drift["alerts"] + slippage["alerts"])
        info = runs["info"] + silence_info + drift["info"] + slippage["info"]
        if paused:
            info.append(f"paper: {', '.join(paused)} is marked running but its strategy is paused in paper_monitor")
        if not live_lots_read:
            info.append("live lots not checked: MT5 bridge unreachable")
        doc = {"at": now.isoformat(), "since": since.isoformat(), "alerts": alerts, "info": info,
               "twins": twins, "lots": lots, "runs": runs["state"], "drift": drift["flagged"],
               "slippage": slippage["symbols"], "notified": False}
        if notify:
            doc["notified"] = await _telegram(summary(doc))
        await db[COLLECTION].insert_one(dict(doc))
        logger.info(f"[daily check] {len(alerts)} alerts, Telegram {'sent' if doc['notified'] else 'not sent'}")
        return doc
    finally:
        _state["running"] = False


async def scheduler_loop(db) -> None:
    """Every day at 21:30 UTC. A check missed while the backend was down is not made up."""
    while True:
        now = datetime.now(timezone.utc)
        target = now.replace(hour=RUN_AT[0], minute=RUN_AT[1], second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        await asyncio.sleep((target - now).total_seconds())
        try:
            doc = await run(db, notify=True)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"[daily check] failed: {e!r}")
            continue
        if doc:
            try:   # the same check in Rust, held against this one (trading/daily_check_rust.py)
                from trading import daily_check_rust
                await daily_check_rust.check(db, doc, notify=True)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.error(f"[daily check] Rust check failed: {e!r}")
