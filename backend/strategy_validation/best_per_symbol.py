"""
"Best strategy a symbol" (owner, 2026-11-30): live and paper trade each symbol with one strategy only, the one whose
latest validation backtest gains the most reliably on it, net of every cost.

Rule: latest validation of each pair; a pair counts only if the validation approved it (its backtest controls and,
since audit P8 of 2026-12-06, its forward paper trades), with at least MIN_TRADES trades and a positive mean gain a trade
(% of the capital, live's lot); per symbol the highest t of that gain (mean / sd x sqrt(n)) wins. Symbols without
such a pair are not traded. Strategies live refuses (LIVE_DISABLED_STRATEGIES) or cannot build are left out, so
paper trades what live would.

A backtest gain alone is not enough: on 2026-11-30 the pairs picked this way on their past lost 2.2 % a year on
average the year after (research note in Obsidian). Until a pair is approved, no symbol is traded in this mode.
"""
import math
from typing import Any, Dict, Iterable, List

from strategies.strategy_factory import StrategyFactory

MIN_TRADES = 30
RULE = (f"Latest validation of each strategy on the symbol, approved (backtest controls and forward paper trades), "
        f"at least {MIN_TRADES} trades and a positive net gain a trade; the highest t of that gain wins. "
        "Symbols without one are not traded.")


def best_per_symbol(validations: Iterable[Dict[str, Any]], available: Iterable[str]) -> List[Dict[str, Any]]:
    """One row a symbol, strongest first. available: registered strategy names live may run."""
    available = set(available)
    latest: Dict[tuple, Dict[str, Any]] = {}
    for v in sorted(validations, key=lambda v: str(v.get("validated_at", ""))):
        latest[(StrategyFactory.resolve_name(v["strategy_name"]), v["symbol"])] = v   # an alias and its target: one pair

    best: Dict[str, Dict[str, Any]] = {}
    for (strategy, symbol), v in latest.items():
        n, mean, sd = ((v.get("controls") or {}).get("return_per_trade") or [0, None, None])
        tests = v.get("tests") or {}
        if not tests.get("approved"):   # audit P8
            continue
        if strategy not in available or not n or n < MIN_TRADES or mean is None or mean <= 0 or not sd:
            continue
        t = mean / sd * math.sqrt(n)
        if symbol in best and best[symbol]["t"] >= t:
            continue
        best[symbol] = {
            "symbol": symbol,
            "strategy": strategy,
            "validated_as": v["strategy_name"],
            "trades": int(n),
            "gain_per_trade_pct": round(mean, 4),
            "total_pct": round(mean * n, 2),
            "t": round(t, 2),
            "max_drawdown_pct": tests.get("max_drawdown"),
            "walk_forward_p": tests.get("walk_forward_p_value"),
            "random_entries_p": tests.get("random_entries_p_value"),
            "approved": bool(tests.get("approved")),
            "validated_at": str(v.get("validated_at", "")),
        }
    return sorted(best.values(), key=lambda r: -r["t"])


def live_available_strategies(disabled_csv: str) -> List[str]:
    disabled = {s.strip() for s in disabled_csv.split(",") if s.strip()}
    return [name for name in StrategyFactory.list_strategies() if StrategyFactory.base_name(name) not in disabled]


async def load_best_per_symbol(db, disabled_csv: str) -> Dict[str, Any]:
    """The mapping from the validations in the database, with the validated symbols left without a strategy."""
    validations = await db["strategy_validations"].find(
        {"controls.return_per_trade": {"$exists": True}},
        {"strategy_name": 1, "symbol": 1, "validated_at": 1, "controls.return_per_trade": 1, "tests": 1, "_id": 0},
    ).to_list(None)
    pairs = best_per_symbol(validations, live_available_strategies(disabled_csv))
    mapped = {p["symbol"] for p in pairs}
    return {
        "rule": RULE,
        "min_trades": MIN_TRADES,
        "pairs": pairs,
        "without": sorted({v["symbol"] for v in validations} - mapped),
        "assignments": {p["symbol"]: [p["strategy"]] for p in pairs},
    }
