"""
Walk-Forward Analysis for strategy parameter validation.
Tests if optimized parameters hold up in out-of-sample periods.
"""
import asyncio
import logging
import time
import uuid
from datetime import datetime, timedelta
from typing import Dict, List, Any, Optional

from optimization.metrics import BacktestMetrics
from optimization.grid_search import GridSearchOptimizer

logger = logging.getLogger(__name__)

# In-memory task store
_wf_tasks: Dict[str, Dict] = {}


def get_wf_task(task_id: str) -> Optional[Dict]:
    return _wf_tasks.get(task_id)


class WalkForwardAnalyzer:
    """
    Walk-Forward Analysis: optimize on in-sample, validate on out-of-sample.

    Window modes:
    - Sliding (anchored=False): [──IN──][─OUT─]  then slide
    - Anchored (anchored=True): [────IN────][─OUT─]  IN grows
    """

    def __init__(self, mongo_db=None):
        self.db = mongo_db
        self.optimizer = GridSearchOptimizer(mongo_db)

    async def run_walk_forward(
        self,
        symbol: str,
        timeframe: str,
        candles: List[Dict],
        param_grid: Dict[str, List],
        in_sample_bars: int = 2000,   # ~6 months of M15
        out_sample_bars: int = 700,   # ~2 months of M15
        metric: str = "sharpe_ratio",
        anchored: bool = False,
        task_id: str = None,
    ) -> Dict:
        """
        Run walk-forward analysis.

        Args:
            candles: Full candle history
            param_grid: Parameters to optimize
            in_sample_bars: Number of bars for in-sample optimization
            out_sample_bars: Number of bars for out-of-sample testing
            metric: Metric to optimize for
            anchored: If True, in-sample window grows from start
            task_id: For progress tracking

        Returns:
            Walk-forward results with overfitting scores per period.
        """
        if task_id is None:
            task_id = f"wf_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"

        total_bars = len(candles)
        step = out_sample_bars
        periods = []

        # Calculate number of periods
        pos = in_sample_bars
        while pos + out_sample_bars <= total_bars:
            if anchored:
                in_start = 0
            else:
                in_start = pos - in_sample_bars
            in_end = pos
            out_start = pos
            out_end = min(pos + out_sample_bars, total_bars)
            periods.append((in_start, in_end, out_start, out_end))
            pos += step

        n_periods = len(periods)
        if n_periods == 0:
            return {
                "task_id": task_id,
                "status": "completed",
                "error": "Not enough data for walk-forward analysis",
                "periods": [],
                "avg_overfitting_score": 0,
                "stable": False,
            }

        _wf_tasks[task_id] = {
            "task_id": task_id,
            "status": "running",
            "progress": 0,
            "total_periods": n_periods,
            "periods": [],
            "started_at": time.time(),
        }

        logger.info(f"[WalkForward] {n_periods} periods for {symbol}")

        results = []

        for idx, (in_s, in_e, out_s, out_e) in enumerate(periods):
            in_candles = candles[in_s:in_e]
            out_candles = candles[out_s:out_e]

            # Add MA values if missing
            self._ensure_ma(in_candles)
            self._ensure_ma(out_candles)

            # Optimize on in-sample
            in_results = await self.optimizer.run_optimization(
                symbol=symbol,
                timeframe=timeframe,
                start_date=datetime.utcnow(),
                end_date=datetime.utcnow(),
                param_grid=param_grid,
                metric=metric,
                candles=in_candles,
            )

            if not in_results:
                continue

            best_params = in_results[0]["params"]
            in_metrics = in_results[0]["metrics"]
            in_score = in_metrics.get(metric, 0) or 0

            # Test best params on out-of-sample
            out_metrics = await self.optimizer._backtest_single_combination(
                best_params, out_candles, symbol
            )
            out_score = out_metrics.get(metric, 0) or 0

            # Overfitting score: out/in ratio (1.0 = perfect, <0.7 = overfit)
            if in_score and in_score != 0:
                overfit_score = out_score / in_score if in_score > 0 else 0
            else:
                overfit_score = 0

            in_start_time = int(in_candles[0]["time"]) if in_candles else 0
            in_end_time = int(in_candles[-1]["time"]) if in_candles else 0
            out_start_time = int(out_candles[0]["time"]) if out_candles else 0
            out_end_time = int(out_candles[-1]["time"]) if out_candles else 0

            period_result = {
                "period": idx + 1,
                "in_sample": {"start_time": in_start_time, "end_time": in_end_time, "bars": len(in_candles)},
                "out_sample": {"start_time": out_start_time, "end_time": out_end_time, "bars": len(out_candles)},
                "best_params": best_params,
                f"{metric}_in": round(in_score, 4),
                f"{metric}_out": round(out_score, 4),
                "overfitting_score": round(overfit_score, 4),
            }
            results.append(period_result)

            _wf_tasks[task_id]["progress"] = idx + 1
            _wf_tasks[task_id]["periods"] = results
            await asyncio.sleep(0.01)

        # Aggregate
        of_scores = [r["overfitting_score"] for r in results if r["overfitting_score"] > 0]
        avg_of = float(sum(of_scores) / len(of_scores)) if of_scores else 0
        stable = all(s >= 0.7 for s in of_scores) if of_scores else False

        final = {
            "task_id": task_id,
            "status": "completed",
            "symbol": symbol,
            "timeframe": timeframe,
            "metric": metric,
            "n_periods": len(results),
            "periods": results,
            "avg_overfitting_score": round(avg_of, 4),
            "stable": stable,
            "completed_at": time.time(),
        }

        _wf_tasks[task_id].update(final)

        # Save to MongoDB
        if self.db is not None:
            try:
                await self.db["optimization_results"].insert_one({
                    "type": "walk_forward",
                    **final,
                    "created_at": datetime.utcnow(),
                })
            except Exception as e:
                logger.warning(f"Failed to save WF results: {e}")

        return final

    @staticmethod
    def _ensure_ma(candles: List[Dict]):
        """Add ma_fast/ma_slow if missing."""
        import pandas as pd
        closes = [float(c["close"]) for c in candles]
        s = pd.Series(closes)
        ma_f = s.rolling(9).mean()
        ma_s = s.rolling(21).mean()
        for i, c in enumerate(candles):
            if c.get("ma_fast") is None:
                c["ma_fast"] = round(float(ma_f.iloc[i]), 5) if pd.notna(ma_f.iloc[i]) else None
            if c.get("ma_slow") is None:
                c["ma_slow"] = round(float(ma_s.iloc[i]), 5) if pd.notna(ma_s.iloc[i]) else None
