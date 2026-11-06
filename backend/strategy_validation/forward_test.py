"""
Forward test: the only data no backtest, optimisation or validation has seen.

The strategies are frozen on FORWARD_START (frozen_strategies.json holds a hash of their code).
Only paper trades opened after that date count, and the rule below was written before any of them
existed. A strategy whose code changes is marked "modified": its count must restart with a new freeze.

Refreeze, only after a deliberate strategy change:  python -m strategy_validation.forward_test --freeze
"""
import asyncio
import hashlib
import inspect
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from strategies.strategy_factory import StrategyFactory
from .performance_calculator import compute_metrics, deflated_sharpe, run_permutation_test

FORWARD_START = "2026-11-07T00:00:00+00:00"

# Written before the first forward trade: changing them after seeing results would void the test.
MIN_TRADES = 30
MAX_P_VALUE = 0.05
MIN_DEFLATED_SHARPE = 0.95
MIN_TRADES_FOR_SHARPE = 10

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


async def forward_report(db, now: Optional[datetime] = None) -> Dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    years = max((now - datetime.fromisoformat(FORWARD_START)).days / 365.25, 1 / 52)
    accounts = await db["paper_accounts"].find({}, {"strategy": 1, "initial_balance": 1}).to_list(None)
    trades = await db["paper_trades"].find(
        {"opened_at": {"$gte": FORWARD_START}},
        {"strategy": 1, "profit": 1, "closed_at": 1},
    ).sort("closed_at", 1).to_list(None)

    by_strategy: Dict[str, List[Dict[str, Any]]] = {a.get("strategy", ""): [] for a in accounts}
    for t in trades:
        by_strategy.setdefault(t.get("strategy", ""), []).append(t)
    initial = {a.get("strategy", ""): a.get("initial_balance", 10_000.0) for a in accounts}
    frozen = load_manifest()

    def build() -> List[Dict[str, Any]]:  # bootstrap and file hashes: keep the event loop free
        rows = [
            strategy_report(name, rows_, initial.get(name, 10_000.0), max(len(by_strategy), 2), years, frozen)
            for name, rows_ in by_strategy.items()
        ]
        return sorted(rows, key=lambda r: (-r["trades"], r["strategy"]))

    return {
        "forward_start": FORWARD_START,
        "started": now >= datetime.fromisoformat(FORWARD_START),
        "rule": {"min_trades": MIN_TRADES, "max_p_value": MAX_P_VALUE, "min_deflated_sharpe": MIN_DEFLATED_SHARPE},
        "strategies": await asyncio.to_thread(build),
    }


if __name__ == "__main__" and "--freeze" in sys.argv:
    import strategies.implementations  # noqa: F401  registers the strategies

    print(f"{len(freeze())} strategies frozen in {MANIFEST}")
