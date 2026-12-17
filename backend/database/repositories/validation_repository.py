"""
ValidationRepository — MongoDB CRUD for strategy_validations collection.

Schema per document:
{
  "strategy_name":  str,
  "symbol":         str,
  "validated_at":   ISO datetime string,
  "data_rows_used": int,
  "walk_forward_windows": int,
  "tests": {
    "in_sample_sharpe":       float,
    "in_sample_p_value":      float,
    "in_sample_max_dd":       float,
    "in_sample_win_rate":     float,
    "in_sample_trades":       int,
    "walk_forward_sharpe":    float,
    "walk_forward_pass_rate": float,
    "walk_forward_p_value":   float,
    "max_drawdown":           float,
    "approved":               bool,
    "leaderboard_rank":       int | null
  },
  "wf_window_sharpes": [float, ...],
  "equity_curve":      [float, ...],
  "error":             str | null,
}
Unique index on (strategy_name, symbol).
"""
from typing import List, Dict, Any, Optional
from datetime import datetime, timezone
import logging

from config.settings import get_settings
from strategies.strategy_factory import StrategyFactory

logger = logging.getLogger("validation_repository")


class ValidationRepository:
    """Async Motor-based repository for strategy_validations."""

    def __init__(self, db):
        self.collection = db["strategy_validations"]
        self.settings = get_settings()

    # ── Write ────────────────────────────────────────────────────────────────

    async def save(self, result: Dict[str, Any]) -> None:
        """Upsert validation result by (strategy_name, symbol)."""
        if not result:
            return
        try:
            await self.collection.update_one(
                {
                    "strategy_name": result["strategy_name"],
                    "symbol":        result["symbol"],
                },
                {"$set": result},
                upsert=True,
            )
        except Exception as e:
            logger.error(f"[ValidationRepo] save error: {e}")

    # ── Read ─────────────────────────────────────────────────────────────────

    async def get_all(
        self,
        strategy_name: Optional[str] = None,
        symbol: Optional[str] = None,
        approved_only: bool = False,
        approved_filter: Optional[bool] = None,
    ) -> List[Dict[str, Any]]:
        """Return all validation results, optionally filtered."""
        query: Dict[str, Any] = {}
        if strategy_name:
            query["strategy_name"] = strategy_name
        if symbol:
            query["symbol"] = symbol
        if approved_filter is not None:
            query["tests.approved"] = approved_filter
        elif approved_only:
            query["tests.approved"] = True

        try:
            cursor = self.collection.find(query, {"_id": 0, "weekly_returns": 0, "portfolio_trades": 0}).sort(
                "tests.walk_forward_sharpe", -1
            )
            docs = await cursor.to_list(length=5000)
            return docs
        except Exception as e:
            logger.error(f"[ValidationRepo] get_all error: {e}")
            return []

    async def get_leaderboard(self, limit: int = 5) -> List[Dict[str, Any]]:
        """
        Top *limit* strategy × symbol pairs by their own walk-forward Sharpe, one row a pair: a symbol is ranked on
        its own figures, never on an average with the strategy's other symbols (owner, 2026-12-16).
        """
        try:
            pipeline = [
                # Exclude no-data / error results (they have error != null or 0 trades)
                {"$match": {"error": None, "tests.in_sample_trades": {"$gt": 0}}},
                {"$sort": {"tests.walk_forward_sharpe": -1, "strategy_name": 1, "symbol": 1}},
                {"$limit": limit},
                {
                    "$project": {
                        "_id":            0,
                        "strategy_name":  1,
                        "symbol":         1,
                        "wf_sharpe":      {"$round": ["$tests.walk_forward_sharpe", 3]},
                        "pass_rate":      {"$round": ["$tests.walk_forward_pass_rate", 3]},
                        "is_sharpe":      {"$round": ["$tests.in_sample_sharpe", 3]},
                        "max_drawdown":   {"$round": ["$tests.max_drawdown", 2]},
                        "approved":       {"$eq": ["$tests.approved", True]},
                        "last_validated": "$validated_at",
                    }
                },
            ]
            cursor = self.collection.aggregate(pipeline)
            return await cursor.to_list(length=limit)
        except Exception as e:
            logger.error(f"[ValidationRepo] get_leaderboard error: {e}")
            return []

    async def get_weekly_returns(self, min_trades: int = 30) -> List[Dict[str, float]]:
        """Weekly returns of every pair with enough trades to be picked, for compute_pbo."""
        query = {"weekly_returns": {"$exists": True}, "error": None, "tests.in_sample_trades": {"$gte": min_trades}}
        docs = await self.collection.find(query, {"_id": 0, "weekly_returns": 1}).to_list(length=5000)
        return [doc["weekly_returns"] for doc in docs]

    async def get_optimizer_p_values(self) -> List[Dict[str, Any]]:
        """Every stored pair the optimiser judged (it has a p-value), for Benjamini-Hochberg across them."""
        query = {"optimizer.p_value": {"$type": "number"}}
        fields = {"_id": 0, "strategy_name": 1, "symbol": 1, "optimizer.p_value": 1, "optimizer.verdict": 1}
        try:
            return await self.collection.find(query, fields).to_list(length=5000)
        except Exception as e:
            logger.error(f"[ValidationRepo] get_optimizer_p_values error: {e}")
            return []

    async def get_chart_data(
        self,
        strategy_name: str,
        symbol: str,
    ) -> Optional[Dict[str, Any]]:
        """Return chart-ready data for a specific strategy × symbol."""
        try:
            doc = await self.collection.find_one(
                {"strategy_name": strategy_name, "symbol": symbol},
                {"_id": 0},
            )
            if doc is None:
                return None
            return {
                "strategy_name":   doc.get("strategy_name"),
                "symbol":          doc.get("symbol"),
                "wf_window_sharpes": doc.get("wf_window_sharpes", []),
                "equity_curve":    doc.get("equity_curve", []),
                "equity_curve_step": doc.get("equity_curve_step", 1),
                "monte_carlo":     doc.get("monte_carlo"),
                "stress_costs":    doc.get("stress_costs"),
                "ftmo_challenge":  doc.get("ftmo_challenge"),
                # the page's FTMO and forward boxes read these (they showed "—" before 2026-12-17)
                "ftmo_risk_paths": doc.get("ftmo_risk_paths"),
                "ftmo_risk_pct":   doc.get("ftmo_risk_pct"),
                "forward":         doc.get("forward"),
                "optimizer":       doc.get("optimizer"),
                "error":           doc.get("error"),
                "tests":           doc.get("tests", {}),
                "validated_at":    doc.get("validated_at"),
            }
        except Exception as e:
            logger.error(f"[ValidationRepo] get_chart_data error: {e}")
            return None

    async def is_strategy_approved(self, strategy_name: str, symbol: str) -> bool:
        """True only when the strategy has an explicit approved validation record, unless configuration explicitly
        allows unvalidated strategies."""
        return await self.approved_risk_pct(strategy_name, symbol) is not None

    async def approved_risk_pct(self, strategy_name: str, symbol: str) -> Optional[float]:
        """The risk a trade, in % (live's 1 % scale), at which the pair's latest validation approved it: its FTMO
        Monte Carlo passed there (validator.FTMO_RISKS_PCT, owner 2026-12-17). None: not approved. A record stored
        before ftmo_risk_pct, and the allow_unvalidated_strategies override, give live's 1 %."""
        try:
            # Validation saves the UI alias (RSI_STRATEGY), live asks with the
            # registered name (RSI): without this an approval could never be found.
            canonical = StrategyFactory.resolve_name(strategy_name)
            names = {strategy_name, canonical} | {
                alias for alias, target in StrategyFactory._ALIASES.items() if target == canonical
            }
            doc = await self.collection.find_one(
                {"strategy_name": {"$in": sorted(names)}, "symbol": symbol},
                {"tests.approved": 1, "ftmo_risk_pct": 1, "_id": 0},
                sort=[("validated_at", -1)],
            )
            if doc is None:
                if self.settings.allow_unvalidated_strategies:
                    logger.warning(
                        "[ValidationRepo] Missing validation for %s/%s — allowed by config",
                        strategy_name,
                        symbol,
                    )
                    return 1.0
                logger.warning(
                    "[ValidationRepo] Missing validation for %s/%s — blocking by default",
                    strategy_name,
                    symbol,
                )
                return None

            if bool(doc.get("tests", {}).get("approved", False)):
                return float(doc.get("ftmo_risk_pct") or 1.0)
            if self.settings.allow_unvalidated_strategies:
                logger.warning(
                    "[ValidationRepo] Validation rejected for %s/%s but override is enabled",
                    strategy_name,
                    symbol,
                )
                return 1.0
            return None
        except Exception as e:
            logger.error(f"[ValidationRepo] approved_risk_pct error: {e}")
            if self.settings.allow_unvalidated_strategies:
                logger.warning(
                    "[ValidationRepo] Error while checking %s/%s — allowed by config override",
                    strategy_name,
                    symbol,
                )
                return 1.0
            return None

    # ── Admin ────────────────────────────────────────────────────────────────

    async def update_leaderboard_ranks(self) -> None:
        """
        Recompute leaderboard_rank of every pair: its place by its own walk_forward_sharpe (get_leaderboard).
        """
        try:
            leaderboard = await self.get_leaderboard(limit=100_000)
            await self.collection.update_many({}, {"$set": {"tests.leaderboard_rank": None}})
            for idx, entry in enumerate(leaderboard):
                await self.collection.update_one(
                    {"strategy_name": entry["strategy_name"], "symbol": entry["symbol"]},
                    {"$set": {"tests.leaderboard_rank": idx + 1}},
                )
        except Exception as e:
            logger.error(f"[ValidationRepo] update_leaderboard_ranks error: {e}")

    async def ensure_indexes(self) -> None:
        """Create MongoDB indexes (idempotent)."""
        try:
            await self.collection.create_index(
                [("strategy_name", 1), ("symbol", 1)],
                unique=True,
                background=True,
            )
            await self.collection.create_index(
                [("tests.walk_forward_sharpe", -1)],
                background=True,
            )
            await self.collection.create_index(
                [("tests.approved", 1)],
                background=True,
            )
        except Exception as e:
            logger.warning(f"[ValidationRepo] index creation: {e}")
