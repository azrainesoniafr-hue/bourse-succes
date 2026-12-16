"""
Forward test: the only data no backtest, optimisation or validation has seen.

The strategies are frozen on FORWARD_START (frozen_strategies.json holds a hash of their code).
Only paper trades opened after that date count, and the rule below was written before any of them
existed. A strategy whose code changes is marked "modified": its count must restart with a new freeze.

Refreeze, only after a deliberate strategy change:  python -m strategy_validation.forward_test --freeze

Also reported: each strategy's drift against its backtest (drift), and what the paper signals refused by a gate
became next to the taken ones (signal_outcomes), and the MAE/MFE of paper and live trades (excursion_summary).
"""
import asyncio
import hashlib
import inspect
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from strategies.strategy_factory import StrategyFactory
from .performance_calculator import compute_metrics, deflated_sharpe, run_permutation_test

FORWARD_START = "2026-11-07T00:00:00+00:00"

# Written before the first forward trade: changing them after seeing results would void the test.
MIN_TRADES = 30
MAX_P_VALUE = 0.05
MIN_DEFLATED_SHARPE = 0.95
MIN_TRADES_FOR_SHARPE = 10

# Drift (Discord list, point 7): paper held against the backtest of the same pairs, judged from 25 trades on.
DRIFT_MIN_TRADES = 25
DRIFT_Z = 1.96   # two-sided 5 %: about 1 strategy in 20 is flagged by chance
SIGNAL_OUTCOMES = "paper_signal_outcomes"   # written by paper_monitor._follow_signal
EXCURSIONS = "trade_excursions"   # written by paper_monitor._record_excursions

MANIFEST = Path(__file__).with_name("frozen_strategies.json")
_FTMO_FILE = Path(__file__).resolve().parents[1] / "FTMO_SMC_ICT_BEST.py"


def _hash_file(path: Path) -> str:
    # Line endings differ between the Windows checkout and git: they are not a code change.
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def strategy_fingerprint(name: str) -> Optional[str]:
    """Hash of the strategy's file, plus FTMO_SMC_ICT_BEST.py for the strategies that delegate to it."""
    cls = StrategyFactory._strategy_registry.get(name)
    if cls is None:
        return None
    if hasattr(cls, "fingerprint"):   # strategy_lab: the adapter's code, the sheet and the setting
        return cls.fingerprint()
    source = Path(inspect.getsourcefile(cls))
    parts = [_hash_file(source)]
    if "FTMO_SMC_ICT_BEST" in source.read_text(encoding="utf-8") and _FTMO_FILE.exists():
        parts.append(_hash_file(_FTMO_FILE))
    return "+".join(parts)


def load_manifest() -> Dict[str, str]:
    try:
        return json.loads(MANIFEST.read_text(encoding="utf-8"))["strategies"]
    except (OSError, ValueError, KeyError):
        return {}


def freeze() -> Dict[str, str]:
    strategies = {name: strategy_fingerprint(name) for name in sorted(StrategyFactory.list_strategies())}
    MANIFEST.write_text(json.dumps({"forward_start": FORWARD_START, "strategies": strategies}, indent=1) + "\n", encoding="utf-8")
    return strategies


def strategy_report(name: str, trades: List[Dict[str, Any]], initial: float, n_trials: int, years: float,
                    frozen: Dict[str, str]) -> Dict[str, Any]:
    """Forward statistics of one strategy. trades: closed paper trades, oldest first."""
    rows = [{"pnl": float(t.get("profit", 0.0)), "return_pct": float(t.get("profit", 0.0)) / initial * 100.0} for t in trades]
    metrics = compute_metrics(rows, initial, period_years=years)
    returns = metrics["trade_returns"]
    p_value = run_permutation_test(returns)["p_value"] if len(returns) >= 2 else 1.0
    dsr = deflated_sharpe(returns, n_trials)
    n = len(rows)
    if name not in frozen or frozen[name] != strategy_fingerprint(name):
        status = "modified"
    elif n < MIN_TRADES:
        status = "waiting"
    elif metrics["total_return"] > 0 and p_value < MAX_P_VALUE and dsr >= MIN_DEFLATED_SHARPE:
        status = "passed"
    else:
        status = "not_proven"
    return {
        "strategy": name,
        "trades": n,
        "win_rate": metrics["win_rate"],
        "profit": round(sum(r["pnl"] for r in rows), 2),
        "max_drawdown": metrics["max_drawdown"],
        "sharpe": metrics["sharpe"] if n >= MIN_TRADES_FOR_SHARPE else None,
        "p_value": p_value,
        "deflated_sharpe": dsr,
        "status": status,
    }


# Audit P8 (owner, 2026-12-06): the validator's walk-forward retrains nothing on data the strategy was built on, so a
# pair is approved only if its paper trades since FORWARD_START, which no backtest saw, gain too. Per pair, unlike the
# per-strategy rule above, which stays as it was written.
# Since 2026-12-16 (owner chose it): Wald's sequential probability ratio test on the pair's forward trades in R.
# The pair is judged alone (owner, 2026-12-16): a strategy's paper account holds its 18 symbols under the 3-position
# and correlation rule, which refused about 2 signals for each one taken, so a symbol's trades depended on the others'.
# Its forward trades are therefore its followed signals (paper_monitor._follow_signal, since 2026-11-26), taken or
# refused only for the account's positions (SOLO_GATES), replayed on M1 bars, and taken whenever the pair's own last
# one has closed (solo_r). Replay: spread paid, commission charged here, a rule's own exit not replayed.
# H0: no gain a trade. H1: SPRT_HAIRCUT of the backtest's R a trade (controls.r_per_trade). Sigma: the larger of the
# backtest's standard deviation and the forward trades' so far. From the SPRT_MIN_TRADES-th trade on, the first bound crossed is the verdict for good
# (approved or rejected): the path up to a trade never changes, so every night's re-reading finds the same one.
# The rule it replaces (any night with 100 trades and t > 2) approved about 12 % of simulated pairs without an edge,
# as the nightly re-reading looks again and again; this one 3-5 %, confirms a backtest-sized edge in about 58 trades
# instead of 100 (backtest of 300 trades) and rejects losing pairs in about 60 (Obsidian, 2026-12-16).
SPRT_ALPHA = 0.05
SPRT_BETA = 0.20
SPRT_HAIRCUT = 0.5
SPRT_MIN_TRADES = 30
SPRT_UPPER = math.log((1 - SPRT_BETA) / SPRT_ALPHA)
SPRT_LOWER = math.log(SPRT_BETA / (1 - SPRT_ALPHA))
SOLO_GATES = ["taken", "position_rule", "position_open"]   # a pair alone would have had these to decide on itself


def sprt(returns: List[float], reference) -> Dict[str, Any]:
    """The SPRT verdict of returns (oldest first) against the backtest's [trades, mean, sd] a trade."""
    n_bt, mean_bt, sd_bt = (list(reference or []) + [None, None, None])[:3]
    if not n_bt or mean_bt is None or not sd_bt or mean_bt <= 0:   # no gain to look for: never approved
        return {"verdict": "no_backtest", "decided_at_trade": None, "llr": None, "expected_trades": None}
    mu1 = SPRT_HAIRCUT * mean_bt
    theta = mu1 / sd_bt
    expected = max(SPRT_MIN_TRADES, math.ceil(((1 - SPRT_BETA) * SPRT_UPPER + SPRT_BETA * SPRT_LOWER)
                                              / (theta * theta / 2)))   # trades to a verdict if H1 holds
    total = squares = llr = 0.0
    for n, r in enumerate(returns, 1):
        total += r
        squares += r * r
        mean = total / n
        var = max((squares - n * mean * mean) / (n - 1), 0.0) if n > 1 else 0.0
        sigma = max(sd_bt, math.sqrt(var))
        sigma2 = sigma * sigma
        llr = mu1 / sigma2 * total - n * mu1 * mu1 / (2 * sigma2)
        if n >= SPRT_MIN_TRADES and (llr >= SPRT_UPPER or llr <= SPRT_LOWER):
            return {"verdict": "approved" if llr >= SPRT_UPPER else "rejected", "decided_at_trade": n,
                    "llr": round(llr, 4), "expected_trades": expected}
    return {"verdict": "waiting", "decided_at_trade": None, "llr": round(llr, 4), "expected_trades": expected}


def solo_r(symbol: str, signals: List[Dict[str, Any]]) -> List[float]:
    """R of each trade the pair would have made alone: its followed signals (SOLO_GATES, closed), sorted by opening,
    taken when none of its own is open. R as the validator's (validator.stop_value_per_lot): the replay's R on the
    initial stop, net of commission, over what one lot loses at that stop."""
    from strategy_validation.validator import stop_value_per_lot

    returns, free_at = [], ""
    for s in signals:
        if s.get("r") is None or str(s["opened_at"]) < free_at:
            continue
        free_at = str(s["closed_at"])
        stop, commission = stop_value_per_lot(symbol, float(s["entry_price"]), float(s["initial_stop"]))
        returns.append((float(s["r"]) * stop - commission) / (stop + commission))
    return returns


def pair_forward(returns: List[float], modified: bool, reference=None) -> Dict[str, Any]:
    """Forward verdict of one strategy on one symbol. returns: R of its solo trades since FORWARD_START, oldest first
    (solo_r); reference: its backtest's [trades, mean, sd] of R a trade (controls.r_per_trade)."""
    n = len(returns)
    mean = sum(returns) / n if n else 0.0
    sd = math.sqrt(sum((r - mean) ** 2 for r in returns) / (n - 1)) if n > 1 else 0.0
    t = mean / sd * math.sqrt(n) if sd > 0 else 0.0
    test = sprt(returns, reference)
    return {"trades": n, "mean_r": round(mean, 4), "t": round(t, 2), "modified": modified, **test,
            "passed": not modified and test["verdict"] == "approved"}


async def forward_gate(db, result: Dict[str, Any]) -> Dict[str, Any]:
    """The validation result with tests.approved also needing pair_forward; the backtest's own verdict is kept in
    tests.backtest_approved. Fails closed: without the forward, not approved."""
    tests = result.get("tests")
    if not tests or result.get("error"):
        return result
    tests["backtest_approved"] = backtest = bool(tests.get("approved"))
    try:
        canonical = StrategyFactory.resolve_name(result["strategy_name"])
        names = {result["strategy_name"], canonical} | {
            alias for alias, target in StrategyFactory._ALIASES.items() if target == canonical}
        accounts = await db["paper_accounts"].find({}, {"account_id": 1, "assignments": 1, "_id": 0}).to_list(None)
        mixed = {a.get("account_id") for a in accounts if a.get("assignments")}   # same signals, counted twice
        signals = [s for s in await db["paper_signal_outcomes"].find(
            {"strategy": {"$in": sorted(names)}, "symbol": result["symbol"], "gate": {"$in": SOLO_GATES},
             "opened_at": {"$gte": FORWARD_START}, "closed_at": {"$ne": None}},
            {"account_id": 1, "opened_at": 1, "closed_at": 1, "r": 1, "entry_price": 1, "initial_stop": 1}).to_list(None)
            if s.get("account_id") not in mixed]
        signals.sort(key=lambda s: (str(s.get("opened_at") or ""), str(s.get("_id") or "")))   # the order they opened
        modified = load_manifest().get(canonical) != strategy_fingerprint(canonical)
        result["forward"] = pair_forward(solo_r(result["symbol"], signals), modified,
                                         (result.get("controls") or {}).get("r_per_trade"))
    except Exception as exc:
        result["forward"] = {"passed": False, "error": repr(exc)[:200]}
    tests["approved"] = backtest and result["forward"]["passed"]
    return result


def drift(trades: List[Dict[str, Any]], initial: float, reference: Dict[str, Tuple[float, float]]) -> Dict[str, Any]:
    """Forward paper trades against what the backtest of the same pairs expects of them.

    reference: symbol -> (mean, standard deviation) of the backtest's return a trade, in % of the capital with live's
    lot, as paper sizes. Each trade is held against its own symbol's backtest, summed: z = (sum - expected) / sd.
    Trades on a symbol without a backtest are left out."""
    used = [(float(t.get("profit", 0.0)) / initial * 100.0, reference[t["symbol"]])
            for t in trades if t.get("symbol") in reference]
    if not used:
        return {"trades": 0, "status": "no_backtest"}
    n = len(used)
    observed = sum(r for r, _ in used)
    expected = sum(mean for _, (mean, _sd) in used)
    sd = math.sqrt(sum(s * s for _, (_mean, s) in used))
    z = (observed - expected) / sd if sd > 0 else 0.0
    if n < DRIFT_MIN_TRADES:
        status = "waiting"
    else:
        status = "worse" if z < -DRIFT_Z else "better" if z > DRIFT_Z else "in_line"
    return {"trades": n, "mean": round(observed / n, 4), "expected": round(expected / n, 4), "z": round(z, 2),
            "status": status}


def backtest_references(validations: List[Dict[str, Any]]) -> Dict[str, Dict[str, Tuple[float, float]]]:
    """Registered strategy name -> symbol -> (mean, sd) of the latest validation that has them."""
    refs: Dict[str, Dict[str, Tuple[float, float]]] = {}
    for v in sorted(validations, key=lambda v: str(v.get("validated_at", ""))):
        n, mean, sd = ((v.get("controls") or {}).get("return_per_trade") or [0, None, None])
        if n >= MIN_TRADES_FOR_SHARPE and mean is not None and sd:
            refs.setdefault(StrategyFactory.resolve_name(v["strategy_name"]), {})[v["symbol"]] = (mean, sd)
    return refs


def signal_outcomes(docs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Followed paper signals by gate: the taken ones against each reason paper refused the others for."""
    groups: Dict[str, Dict[str, Any]] = {}
    for d in docs:
        g = groups.setdefault(d.get("gate", "?"), {"gate": d.get("gate", "?"), "signals": 0, "open": 0, "r": []})
        g["signals"] += 1
        if d.get("closed_at") is None:
            g["open"] += 1
        elif d.get("r") is not None:
            g["r"].append(float(d["r"]))
    rows = []
    for g in groups.values():
        r = g.pop("r")
        g.update(closed=len(r), mean_r=round(sum(r) / len(r), 3) if r else None,
                 win_rate=round(100.0 * sum(x > 0 for x in r) / len(r), 1) if r else None, total_r=round(sum(r), 2))
        rows.append(g)
    return sorted(rows, key=lambda g: (g["gate"] != "taken", -g["signals"]))


def excursion_summary(docs: List[Dict[str, Any]]) -> Dict[str, Any]:
    """MAE/MFE of a strategy's closed trades, in R of the first stop: how deep the winners went against them (a
    tighter stop?) and how many losers had stood at +1 R first (a breakeven or a nearer target?)."""
    rows = [d for d in docs if d.get("mae_r") is not None]
    mean = lambda xs: round(sum(xs) / len(xs), 2) if xs else None
    winners, losers = [d for d in rows if d["r"] > 0], [d for d in rows if d["r"] < 0]
    return {"trades": len(rows), "missing": len(docs) - len(rows),
            "mae": mean([d["mae_r"] for d in rows]), "mfe": mean([d["mfe_r"] for d in rows]),
            "winners_mae": mean([d["mae_r"] for d in winners]),
            "losers_past_1r": round(100 * sum(d["mfe_r"] >= 1 for d in losers) / len(losers), 1) if losers else None}


async def forward_report(db, now: Optional[datetime] = None) -> Dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    years = max((now - datetime.fromisoformat(FORWARD_START)).days / 365.25, 1 / 52)
    accounts = await db["paper_accounts"].find(
        {}, {"strategy": 1, "initial_balance": 1, "account_id": 1, "assignments": 1}).to_list(None)
    # The "best strategy a symbol" account takes the same signals as each strategy's own account: counted there, its
    # trades would count twice. It is judged on its own page.
    mixed = {a.get("account_id") for a in accounts if a.get("assignments")}
    accounts = [a for a in accounts if a.get("account_id") not in mixed]
    trades = [t for t in await db["paper_trades"].find(
        {"opened_at": {"$gte": FORWARD_START}},
        {"strategy": 1, "symbol": 1, "profit": 1, "closed_at": 1, "account_id": 1},
    ).sort("closed_at", 1).to_list(None) if t.get("account_id") not in mixed]
    refs = backtest_references(await db["strategy_validations"].find(
        {"controls.return_per_trade": {"$exists": True}},
        {"strategy_name": 1, "symbol": 1, "validated_at": 1, "controls.return_per_trade": 1},
    ).to_list(None))
    followed = await db[SIGNAL_OUTCOMES].find({}, {"gate": 1, "closed_at": 1, "r": 1, "_id": 0}).to_list(None)
    excursion_docs: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for d in await db[EXCURSIONS].find({}, {"source": 1, "strategy": 1, "mae_r": 1, "mfe_r": 1, "r": 1,
                                             "account_id": 1, "_id": 0}).to_list(None):
        if d.get("account_id") not in mixed:
            excursion_docs.setdefault((d["source"], d.get("strategy", "")), []).append(d)

    by_strategy: Dict[str, List[Dict[str, Any]]] = {a.get("strategy", ""): [] for a in accounts}
    for t in trades:
        by_strategy.setdefault(t.get("strategy", ""), []).append(t)
    initial = {a.get("strategy", ""): a.get("initial_balance", 10_000.0) for a in accounts}
    frozen = load_manifest()

    def build() -> List[Dict[str, Any]]:  # bootstrap and file hashes: keep the event loop free
        rows = []
        for name, rows_ in by_strategy.items():
            row = strategy_report(name, rows_, initial.get(name, 10_000.0), max(len(by_strategy), 2), years, frozen)
            row["drift"] = drift(rows_, initial.get(name, 10_000.0), refs.get(name, {}))
            row["excursions"] = excursion_summary(excursion_docs.get(("paper", name), []))
            rows.append(row)
        return sorted(rows, key=lambda r: (-r["trades"], r["strategy"]))

    return {
        "forward_start": FORWARD_START,
        "started": now >= datetime.fromisoformat(FORWARD_START),
        "rule": {"min_trades": MIN_TRADES, "max_p_value": MAX_P_VALUE, "min_deflated_sharpe": MIN_DEFLATED_SHARPE},
        "drift_rule": {"min_trades": DRIFT_MIN_TRADES, "z": DRIFT_Z},
        "strategies": await asyncio.to_thread(build),
        "signals": signal_outcomes(followed),
        "live_excursions": [{"strategy": name, **excursion_summary(docs)}
                            for (source, name), docs in sorted(excursion_docs.items()) if source == "live"],
    }


if __name__ == "__main__" and "--freeze" in sys.argv:
    import strategies.implementations  # noqa: F401  registers the strategies

    print(f"{len(freeze())} strategies frozen in {MANIFEST}")
