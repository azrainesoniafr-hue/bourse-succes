"""
Grid Search Optimizer for SMC/ICT strategy parameters.
Tests all combinations of parameter values and ranks by chosen metric.
"""
import asyncio
import itertools
import logging
import time
import uuid
from datetime import datetime
from typing import Dict, List, Any, Optional

import numpy as np

from optimization.metrics import BacktestMetrics

logger = logging.getLogger(__name__)

# In-memory task store (for status polling)
_tasks: Dict[str, Dict] = {}


def get_task(task_id: str) -> Optional[Dict]:
    return _tasks.get(task_id)


class GridSearchOptimizer:
    """
    Brute-force parameter optimization via grid search.
    Uses asyncio.gather for parallelism within Docker.
    """

    def __init__(self, mongo_db=None):
        self.db = mongo_db

    async def run_optimization(
        self,
        symbol: str,
        timeframe: str,
        start_date: datetime,
        end_date: datetime,
        param_grid: Dict[str, List],
        metric: str = "sharpe_ratio",
        candles: List[Dict] = None,
        task_id: str = None,
    ) -> List[Dict]:
        """
        Test all combinations of param_grid and rank by metric.

        Args:
            symbol: e.g. "EURUSD"
            timeframe: e.g. "M15"
            start_date / end_date: Date range
            param_grid: e.g. {'risk_reward_ratio': [2.0, 2.5, 3.0], ...}
            metric: Metric to sort by (sharpe_ratio, win_rate, profit_factor)
            candles: Pre-fetched candle data (optional)
            task_id: For progress tracking

        Returns:
            List of results sorted by metric (descending).
        """
        combinations = self._generate_combinations(param_grid)
        total = len(combinations)

        if task_id is None:
            task_id = f"gs_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"

        _tasks[task_id] = {
            "task_id": task_id,
            "status": "running",
            "progress": 0,
            "total": total,
            "symbol": symbol,
            "timeframe": timeframe,
            "metric": metric,
            "best_params": None,
            "best_score": None,
            "results": [],
            "started_at": time.time(),
        }

        logger.info(f"[GridSearch] Starting {total} combinations for {symbol} {timeframe}")

        # Run backtests in batches to avoid memory issues
        batch_size = 20
        all_results = []

        for batch_start in range(0, total, batch_size):
            batch = combinations[batch_start:batch_start + batch_size]
            tasks = [
                self._backtest_single_combination(params, candles, symbol)
                for params in batch
            ]
            batch_results = await asyncio.gather(*tasks, return_exceptions=True)

            for params, result in zip(batch, batch_results):
                if isinstance(result, Exception):
                    logger.warning(f"[GridSearch] Error with {params}: {result}")
                    continue
                all_results.append({
                    "params": params,
                    "metrics": result,
                })

            # Update progress
            _tasks[task_id]["progress"] = min(batch_start + batch_size, total)
            await asyncio.sleep(0.01)  # Yield to event loop

        # Sort by chosen metric (descending, except drawdown which is ascending)
        reverse = metric != "max_drawdown"
        all_results.sort(
            key=lambda x: x["metrics"].get(metric, 0) or 0,
            reverse=reverse,
        )

        # Add rank
        for i, r in enumerate(all_results):
            r["rank"] = i + 1

        # Update task
        top_20 = all_results[:20]
        _tasks[task_id].update({
            "status": "completed",
            "progress": total,
            "results": top_20,
            "best_params": top_20[0]["params"] if top_20 else None,
            "best_score": top_20[0]["metrics"].get(metric) if top_20 else None,
            "completed_at": time.time(),
        })

        # Save to MongoDB if available
        if self.db is not None:
            try:
                await self.db["optimization_results"].insert_one({
                    "type": "grid_search",
                    "task_id": task_id,
                    "symbol": symbol,
                    "timeframe": timeframe,
                    "metric": metric,
                    "total_combinations": total,
                    "top_results": top_20,
                    "param_grid": {k: [str(v) for v in vals] for k, vals in param_grid.items()},
                    "created_at": datetime.utcnow(),
                })
            except Exception as e:
                logger.warning(f"Failed to save optimization results: {e}")

        logger.info(
            f"[GridSearch] Completed {total} combos. "
            f"Best {metric}: {_tasks[task_id]['best_score']}"
        )
        return all_results

    def _generate_combinations(self, param_grid: Dict[str, List]) -> List[Dict]:
        """Generate all parameter combinations (cartesian product)."""
        keys = list(param_grid.keys())
        values = list(param_grid.values())
        combos = list(itertools.product(*values))
        return [dict(zip(keys, combo)) for combo in combos]

    async def _backtest_single_combination(
        self,
        params: Dict,
        candles: List[Dict],
        symbol: str,
    ) -> Dict:
        # CPU work: on the event loop it froze the API and the paper/live loops.
        return await asyncio.to_thread(self._backtest_sync, params, candles, symbol)

    def _backtest_sync(
        self,
        params: Dict,
        candles: List[Dict],
        symbol: str,
    ) -> Dict:
        """
        Run a simplified bar-by-bar backtest with the given parameters.

        Not a test of any bot strategy: always-in-market MA crossover, no costs,
        pnl in price x 10000 for every symbol, fvg_min and ob_lookback unused.

        This is a simplified backtest that:
        1. Iterates through candles
        2. Applies basic SMC/ICT rules with the given params
        3. Generates simulated trades
        4. Returns metrics
        """
        if not candles or len(candles) < 100:
            return BacktestMetrics.analyze_trades([])

        # Extract parameters with defaults
        rr = params.get("risk_reward_ratio", 2.5)
        atr_mult = params.get("atr_multiplier", 1.5)
        fvg_min = params.get("fvg_min_size", 0.05)
        ob_lookback = params.get("ob_swing_lookback", 5)
        pd_filter = params.get("premium_discount_filter", False)

        # Calculate ATR for SL sizing
        from indicators.atr import calculate_atr
        atr_values = calculate_atr(candles, period=14)

        trades = []
        position = None  # None or dict

        for i in range(50, len(candles) - 1):
            c = candles[i]
            price = float(c["close"])
            atr = atr_values[i]
            if atr is None or atr == 0:
                continue

            # Simple signal logic based on MA crossover + zone filtering
            ma_fast = c.get("ma_fast")
            ma_slow = c.get("ma_slow")
            if ma_fast is None or ma_slow is None:
                continue

            # Premium/Discount filter
            if pd_filter:
                from indicators.premium_discount import calculate_premium_discount
                pd_info = calculate_premium_discount(candles[:i+1], lookback=50)
                if pd_info:
                    zone = pd_info["zone"]
                    # Only buy in discount, sell in premium
                    if ma_fast > ma_slow and zone in ("PREMIUM", "DEEP_PREMIUM"):
                        continue
                    if ma_fast < ma_slow and zone in ("DISCOUNT", "DEEP_DISCOUNT"):
                        continue

            if position is None:
                sl_distance = atr * atr_mult
                tp_distance = sl_distance * rr

                if ma_fast > ma_slow:
                    # BUY signal
                    entry = price
                    sl = entry - sl_distance
                    tp = entry + tp_distance
                    position = {"dir": "BUY", "entry": entry, "sl": sl, "tp": tp}
                elif ma_fast < ma_slow:
                    # SELL signal
                    entry = price
                    sl = entry + sl_distance
                    tp = entry - tp_distance
                    position = {"dir": "SELL", "entry": entry, "sl": sl, "tp": tp}
            else:
                # Check exit on next candle
                next_c = candles[i + 1]
                nh, nl = float(next_c["high"]), float(next_c["low"])

                if position["dir"] == "BUY":
                    if nl <= position["sl"]:
                        pnl = position["sl"] - position["entry"]
                        trades.append({"pnl": round(pnl * 10000, 2), "signal": "BUY", "result": "LOSS"})
                        position = None
                    elif nh >= position["tp"]:
                        pnl = position["tp"] - position["entry"]
                        trades.append({"pnl": round(pnl * 10000, 2), "signal": "BUY", "result": "WIN"})
                        position = None
                else:
                    if nh >= position["sl"]:
                        pnl = position["entry"] - position["sl"]
                        trades.append({"pnl": round(pnl * 10000, 2), "signal": "SELL", "result": "LOSS"})
                        position = None
                    elif nl <= position["tp"]:
                        pnl = position["entry"] - position["tp"]
                        trades.append({"pnl": round(pnl * 10000, 2), "signal": "SELL", "result": "WIN"})
                        position = None

        return BacktestMetrics.analyze_trades(trades)
