"""
Monte Carlo Simulation for trade sequence robustness analysis.
Tests whether strategy performance is robust or merely lucky ordering.
"""
import random
import logging
from typing import List, Dict, Any

import numpy as np

logger = logging.getLogger(__name__)


class MonteCarloSimulator:
    """Run Monte Carlo simulations on historical trade sequences."""

    def __init__(self, seed=None):
        self._rng = random.Random(seed)

    def run_simulations(
        self,
        trades: List[Dict],
        n_simulations: int = 5000,
        methods: List[str] = None,
        initial_capital: float = 10000.0,
    ) -> Dict[str, Any]:
        """
        Run Monte Carlo simulations on trade history.

        Args:
            trades: List of trade dicts with at least 'pnl' field.
            n_simulations: Number of simulation runs.
            methods: List of methods to use. Options:
                - 'shuffle': Random permutation of trade order
                - 'bootstrap': Resample with replacement
                - 'slippage': Add random noise ±3 pips
            initial_capital: Starting capital for equity calculation.

        Returns:
            Distribution statistics for Sharpe, drawdown, etc.
        """
        if methods is None:
            methods = ["shuffle", "bootstrap"]

        if not trades or len(trades) < 5:
            return self._empty_result(n_simulations)

        pnls = [float(t.get("pnl", 0) or 0) for t in trades]
        original_equity = self._build_equity(pnls, initial_capital)
        original_sharpe = self._calc_sharpe(pnls, initial_capital)
        original_dd = self._calc_max_dd(original_equity)

        all_sharpes = []
        all_dds = []
        all_final_eq = []

        for _ in range(n_simulations):
            method = self._rng.choice(methods)
            if method == "shuffle":
                sim_pnls = self._shuffle_method(pnls)
            elif method == "bootstrap":
                sim_pnls = self._bootstrap_method(pnls, len(pnls))
            elif method == "block_bootstrap":
                sim_pnls = self._block_bootstrap_method(pnls)
            elif method == "slippage":
                sim_pnls = self._slippage_method(pnls)
            else:
                sim_pnls = self._shuffle_method(pnls)

            eq = self._build_equity(sim_pnls, initial_capital)
            all_sharpes.append(self._calc_sharpe(sim_pnls, initial_capital))
            all_dds.append(self._calc_max_dd(eq))
            all_final_eq.append(eq[-1])

        sharpes = np.array(all_sharpes)
        dds = np.array(all_dds)
        final_eq = np.array(all_final_eq)

        # Ruin = drawdown worse than -30%
        ruin_count = np.sum(dds < -0.30)

        # Histogram data (30 bins)
        s_hist, s_edges = np.histogram(sharpes, bins=30)
        d_hist, d_edges = np.histogram(dds, bins=30)

        return {
            "n_simulations": n_simulations,
            "methods": methods,
            "n_trades": len(trades),
            "original_sharpe": round(original_sharpe, 4),
            "sharpe_distribution": {
                "mean": round(float(np.mean(sharpes)), 4),
                "median": round(float(np.median(sharpes)), 4),
                "std": round(float(np.std(sharpes)), 4),
                "p10": round(float(np.percentile(sharpes, 10)), 4),
                "p50": round(float(np.percentile(sharpes, 50)), 4),
                "p90": round(float(np.percentile(sharpes, 90)), 4),
            },
            "max_drawdown_distribution": {
                "original": round(float(original_dd), 4),
                "mean": round(float(np.mean(dds)), 4),
                "p5": round(float(np.percentile(dds, 5)), 4),
                "p95": round(float(np.percentile(dds, 95)), 4),
                "worst_case": round(float(np.min(dds)), 4),
            },
            "final_equity_distribution": {
                "p5": round(float(np.percentile(final_eq, 5)), 2),
                "p50": round(float(np.percentile(final_eq, 50)), 2),
                "p95": round(float(np.percentile(final_eq, 95)), 2),
            },
            "loss_probability": round(float(np.mean(final_eq < initial_capital)), 4),
            "ruin_probability": round(float(ruin_count / n_simulations), 4),
            "histogram_data": {
                "sharpe_bins": [round(float(x), 4) for x in s_edges.tolist()],
                "sharpe_counts": s_hist.tolist(),
                "drawdown_bins": [round(float(x), 4) for x in d_edges.tolist()],
                "drawdown_counts": d_hist.tolist(),
            },
        }

    # ──────────────────────────────────────
    # Simulation methods
    # ──────────────────────────────────────

    def _shuffle_method(self, pnls: List[float]) -> List[float]:
        """Random permutation of trade order."""
        shuffled = pnls.copy()
        self._rng.shuffle(shuffled)
        return shuffled

    def _bootstrap_method(self, pnls: List[float], n: int) -> List[float]:
        """Resample with replacement."""
        return self._rng.choices(pnls, k=n)

    def _block_bootstrap_method(self, pnls: List[float]) -> List[float]:
        """Resample runs of about n^(1/3) consecutive trades, so that losing streaks survive."""
        n = len(pnls)
        run = max(1, round(n ** (1 / 3)))
        out: List[float] = []
        while len(out) < n:
            start = self._rng.randrange(n)
            out.extend(pnls[(start + k) % n] for k in range(run))
        return out[:n]

    def _slippage_method(self, pnls: List[float], noise_pips: float = 3.0) -> List[float]:
        """Add random slippage noise (±noise_pips equivalent)."""
        # Estimate pip value from average trade size
        avg_abs = np.mean(np.abs(pnls)) if pnls else 1.0
        noise_scale = avg_abs * (noise_pips / 100.0)  # ~3% noise
        return [p + self._rng.gauss(0, noise_scale) for p in pnls]

    # ──────────────────────────────────────
    # Helpers
    # ──────────────────────────────────────

    @staticmethod
    def _build_equity(pnls: List[float], initial: float) -> List[float]:
        eq = [initial]
        for p in pnls:
            eq.append(eq[-1] + p)
        return eq

    @staticmethod
    def _calc_max_dd(equity: List[float]) -> float:
        arr = np.array(equity)
        peak = np.maximum.accumulate(arr)
        dd = (arr - peak) / np.where(peak > 0, peak, 1.0)
        return float(np.min(dd))

    @staticmethod
    def _calc_sharpe(pnls: List[float], initial: float) -> float:
        if len(pnls) < 2:
            return 0.0
        returns = []
        eq = initial
        for p in pnls:
            if eq > 0:
                returns.append(p / eq)
            eq += p
        if not returns:
            return 0.0
        arr = np.array(returns)
        std = np.std(arr, ddof=1)
        if std == 0:
            return 0.0
        return float((np.mean(arr) / std) * np.sqrt(252))

    def _empty_result(self, n: int) -> Dict:
        return {
            "n_simulations": n,
            "methods": [],
            "n_trades": 0,
            "original_sharpe": 0.0,
            "sharpe_distribution": {"mean": 0, "median": 0, "std": 0, "p10": 0, "p50": 0, "p90": 0},
            "max_drawdown_distribution": {"original": 0, "mean": 0, "p5": 0, "p95": 0, "worst_case": 0},
            "final_equity_distribution": {"p5": 0, "p50": 0, "p95": 0},
            "loss_probability": 0.0,
            "ruin_probability": 0.0,
            "histogram_data": {"sharpe_bins": [], "sharpe_counts": [], "drawdown_bins": [], "drawdown_counts": []},
        }
