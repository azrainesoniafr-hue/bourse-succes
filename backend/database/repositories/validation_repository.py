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

logger = logging.getLogger("validation_repository")


class ValidationRepository:
    """Async Motor-based repository for strategy_validations."""

    def __init__(self, db):
        self.collection = db["strategy_validations"]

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
            cursor = self.collection.find(query, {"_id": 0}).sort(
                "tests.walk_forward_sharpe", -1
            )
            docs = await cursor.to_list(length=5000)
            return docs
        except Exception as e:
            logger.error(f"[ValidationRepo] get_all error: {e}")
            return []

    async def get_leaderboard(self, limit: int = 5) -> List[Dict[str, Any]]:
        """
        Top *limit* strategies by walk-forward Sharpe, aggregated across symbols.
        Returns one entry per strategy (avg WF Sharpe, pass rate, approved symbol count).
        """
        try:
            pipeline = [
                # Exclude no-data / error results (they have error != null or 0 trades)
                {
                    "$match": {
                        "error": None,
                        "tests.in_sample_trades": {"$gt": 0},
                    }
                },
                {
                    "$group": {
                        "_id":            "$strategy_name",
                        "wf_sharpe_avg":  {"$avg": "$tests.walk_forward_sharpe"},
                        "pass_rate_avg":  {"$avg": "$tests.walk_forward_pass_rate"},
                        "is_sharpe_avg":  {"$avg": "$tests.in_sample_sharpe"},
                        "symbols_ok":     {"$sum": {"$cond": ["$tests.approved", 1, 0]}},
                        "symbols_total":  {"$sum": 1},
                        "max_dd_avg":     {"$avg": "$tests.max_drawdown"},
                        "last_validated": {"$max": "$validated_at"},
                    }
                },
                {"$sort": {"wf_sharpe_avg": -1}},
                {"$limit": limit},
                {
                    "$project": {
                        "_id":            0,
                        "strategy_name":  "$_id",
                        "wf_sharpe":      {"$round": ["$wf_sharpe_avg", 3]},
                        "pass_rate":      {"$round": ["$pass_rate_avg", 3]},
                        "is_sharpe":      {"$round": ["$is_sharpe_avg", 3]},
                        "symbols_ok":     1,
                        "symbols_total":  1,
                        "max_drawdown":   {"$round": ["$max_dd_avg", 2]},
                        "last_validated": 1,
                    }
                },
            ]
            cursor = self.collection.aggregate(pipeline)
            return await cursor.to_list(length=limit)
        except Exception as e:
            logger.error(f"[ValidationRepo] get_leaderboard error: {e}")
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
                "tests":           doc.get("tests", {}),
                "validated_at":    doc.get("validated_at"),
            }
        except Exception as e:
            logger.error(f"[ValidationRepo] get_chart_data error: {e}")
            return None

    async def is_strategy_approved(
        self,
        strategy_name: str,
        symbol: str,
    ) -> bool:
        """
        Returns True  — if no record exists (failsafe: allow unvalidated)
                      — or if record exists and approved=True
        Returns False — only if record exists and approved=False
        """
        try:
            doc = await self.collection.find_one(
                {"strategy_name": strategy_name, "symbol": symbol},
                {"tests.approved": 1, "_id": 0},
            )
            if doc is None:
                return True  # no data → allow
            return bool(doc.get("tests", {}).get("approved", True))
        except Exception as e:
            logger.error(f"[ValidationRepo] is_strategy_approved error: {e}")
            return True  # on error → allow

    # ── Admin ────────────────────────────────────────────────────────────────

    async def update_leaderboard_ranks(self) -> None:
        """
        Recompute leaderboard_rank field for all strategies
        based on walk_forward_sharpe aggregated across symbols.
        """
        try:
            leaderboard = await self.get_leaderboard(limit=100)
            rank_map = {
                entry["strategy_name"]: idx + 1
                for idx, entry in enumerate(leaderboard)
            }
            for strat, rank in rank_map.items():
                await self.collection.update_many(
                    {"strategy_name": strat},
                    {"$set": {"tests.leaderboard_rank": rank}},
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
