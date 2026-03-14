"""
Backtest performance metrics for signal_logs from MongoDB.
Standalone static methods — no Trade object dependency.
"""
import math
import logging
from typing import List, Dict, Any, Optional

import numpy as np

logger = logging.getLogger(__name__)


class BacktestMetrics:
    """Calculate comprehensive trading performance metrics from raw trade dicts."""

    # ──────────────────────────────────────
    # Individual metric calculators
    # ──────────────────────────────────────

    @staticmethod
    def calculate_sharpe_ratio(
        returns: List[float],
        risk_free_rate: float = 0.02,
        annualization_factor: float = 252,
    ) -> float:
        """
        Annualized Sharpe ratio.

        Args:
            returns: Per-period percentage returns (e.g. per trade or per day).
            risk_free_rate: Annual risk-free rate (default 2%).
            annualization_factor: sqrt(252) for daily, sqrt(N) for N-period.

        Returns:
            Sharpe ratio (float). 0.0 if insufficient data.
        """
        if not returns or len(returns) < 2:
            return 0.0
        arr = np.array(returns, dtype=float)
        std = np.std(arr, ddof=1)
        if std == 0:
            return 0.0
        excess = np.mean(arr) - risk_free_rate / annualization_factor
        return float(round((excess / std) * math.sqrt(annualization_factor), 4))

    @staticmethod
    def calculate_max_drawdown(equity_curve: List[float]) -> float:
        """
        Maximum drawdown as a negative fraction (e.g. -0.12 = -12%).

        Args:
            equity_curve: List of equity values (starting from initial capital).

        Returns:
            Max drawdown (negative float). 0.0 if no drawdown.
        """
        if not equity_curve or len(equity_curve) < 2:
            return 0.0
        arr = np.array(equity_curve, dtype=float)
        peak = np.maximum.accumulate(arr)
        dd = (arr - peak) / np.where(peak > 0, peak, 1.0)
        return float(round(np.min(dd), 4))

    @staticmethod
    def calculate_recovery_factor(total_return: float, max_dd: float) -> float:
        """total_return / |max_dd|. Inf if max_dd=0."""
        if max_dd == 0:
            return float("inf") if total_return > 0 else 0.0
        return float(round(total_return / abs(max_dd), 2))

    @staticmethod
    def calculate_profit_factor(
        winning_trades: List[float],
        losing_trades: List[float],
    ) -> float:
        """sum(wins) / |sum(losses)|. Inf if no losses."""
        total_win = sum(winning_trades) if winning_trades else 0.0
        total_loss = abs(sum(losing_trades)) if losing_trades else 0.0
        if total_loss == 0:
            return float("inf") if total_win > 0 else 0.0
        return float(round(total_win / total_loss, 2))

    @staticmethod
    def calculate_consecutive_losses(trades: List[Dict]) -> int:
        """Max consecutive losing trades."""
        max_streak = 0
        current = 0
        for t in trades:
            pnl = t.get("pnl", 0)
            if pnl is None:
                pnl = 0
            if float(pnl) < 0:
                current += 1
                max_streak = max(max_streak, current)
            else:
                current = 0
        return max_streak

    @staticmethod
    def calculate_win_rate(trades: List[Dict]) -> float:
        """Fraction of winning trades (0-1)."""
        if not trades:
            return 0.0
        wins = sum(1 for t in trades if float(t.get("pnl", 0) or 0) > 0)
        return round(wins / len(trades), 4)

    # ──────────────────────────────────────
    # Comprehensive analyzer
    # ──────────────────────────────────────

    @staticmethod
    def analyze_trades(
        trades: List[Dict],
        initial_capital: float = 10000.0,
    ) -> Dict[str, Any]:
        """
        Full performance analysis from a list of trade dicts (MongoDB signal_logs).

        Expected trade dict fields:
            pnl (float) — profit/loss of the trade
            result (str, optional) — "WIN" / "LOSS"
            signal (str, optional) — "BUY" / "SELL"

        Returns a comprehensive metrics dictionary.
        """
        if not trades:
            return {
                "total_trades": 0,
                "win_rate": 0.0,
                "profit_factor": 0.0,
                "sharpe_ratio": 0.0,
                "max_drawdown": 0.0,
                "recovery_factor": 0.0,
                "avg_win": 0.0,
                "avg_loss": 0.0,
                "max_consecutive_losses": 0,
                "expectancy": 0.0,
                "total_profit": 0.0,
                "total_loss": 0.0,
                "net_pnl": 0.0,
            }

        # Separate wins and losses
        pnls = [float(t.get("pnl", 0) or 0) for t in trades]
        win_pnls = [p for p in pnls if p > 0]
        loss_pnls = [p for p in pnls if p < 0]

        total_trades = len(trades)
        win_rate = len(win_pnls) / total_trades if total_trades else 0.0

        avg_win = np.mean(win_pnls) if win_pnls else 0.0
        avg_loss = np.mean(loss_pnls) if loss_pnls else 0.0

        total_profit = sum(win_pnls)
        total_loss = sum(loss_pnls)
        net_pnl = total_profit + total_loss

        # Equity curve
        equity = [initial_capital]
        for p in pnls:
            equity.append(equity[-1] + p)

        # Returns per trade (as fraction)
        returns = []
        for i, p in enumerate(pnls):
            base = equity[i] if equity[i] > 0 else initial_capital
            returns.append(p / base)

        profit_factor = BacktestMetrics.calculate_profit_factor(win_pnls, loss_pnls)
        sharpe = BacktestMetrics.calculate_sharpe_ratio(returns)
        max_dd = BacktestMetrics.calculate_max_drawdown(equity)
        total_return = net_pnl / initial_capital if initial_capital else 0.0
        recovery = BacktestMetrics.calculate_recovery_factor(total_return, max_dd)
        consec = BacktestMetrics.calculate_consecutive_losses(trades)

        expectancy = (avg_win * win_rate) + (avg_loss * (1 - win_rate))

        return {
            "total_trades": total_trades,
            "win_rate": round(win_rate, 4),
            "profit_factor": profit_factor,
            "sharpe_ratio": sharpe,
            "max_drawdown": round(max_dd, 4),
            "recovery_factor": recovery,
            "avg_win": round(float(avg_win), 2),
            "avg_loss": round(float(avg_loss), 2),
            "max_consecutive_losses": consec,
            "expectancy": round(float(expectancy), 2),
            "total_profit": round(total_profit, 2),
            "total_loss": round(total_loss, 2),
            "net_pnl": round(net_pnl, 2),
        }
