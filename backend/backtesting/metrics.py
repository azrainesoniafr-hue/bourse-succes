"""
Backtest performance metrics calculation.
"""
from typing import List, Dict, Any, Optional
import numpy as np
from config.logging_config import get_logger

logger = get_logger("backtest_metrics")


class BacktestMetrics:
    """
    Calculate comprehensive backtest performance metrics.
    """
    
    def __init__(self, trades: List, initial_capital: float, period_years: Optional[float] = None):
        """
        Initialize metrics calculator.
        
        Args:
            trades: List of Trade objects
            initial_capital: Starting capital
        """
        self.trades = trades
        self.initial_capital = initial_capital
        self.period_years = period_years
    
    def calculate(self) -> Dict[str, Any]:
        """
        Calculate all performance metrics.
        
        Returns:
            Dictionary with metrics
        """
        if not self.trades:
            return self._empty_metrics()
        
        # Basic counts
        total_trades = len(self.trades)
        winning_trades = [t for t in self.trades if t.pnl > 0]
        losing_trades = [t for t in self.trades if t.pnl < 0]
        
        winning_count = len(winning_trades)
        losing_count = len(losing_trades)
        
        # Win rate
        win_rate = (winning_count / total_trades * 100) if total_trades > 0 else 0.0
        
        # Profit/Loss totals
        total_profit = sum(t.pnl for t in winning_trades) if winning_trades else 0.0
        total_loss = abs(sum(t.pnl for t in losing_trades)) if losing_trades else 0.0
        
        # Profit factor
        profit_factor = (
            total_profit / total_loss 
            if total_loss > 0 
            else (total_profit if total_profit > 0 else 1.0)
        )
        
        # Final capital and return
        net_pnl = sum(t.pnl for t in self.trades)
        final_capital = self.initial_capital + net_pnl
        total_return = ((final_capital - self.initial_capital) / self.initial_capital) * 100
        
        # Equity curve and drawdown
        equity_curve = self._calculate_equity_curve()
        max_drawdown = self._calculate_max_drawdown(equity_curve)
        
        # Sharpe ratio
        sharpe_ratio = self._calculate_sharpe_ratio(equity_curve)
        
        # Additional metrics
        avg_win = total_profit / winning_count if winning_count > 0 else 0.0
        avg_loss = total_loss / losing_count if losing_count > 0 else 0.0
        
        return {
            'final_capital': round(final_capital, 2),
            'total_trades': total_trades,
            'winning_trades': winning_count,
            'losing_trades': losing_count,
            'win_rate': round(win_rate, 2),
            'profit_factor': round(profit_factor, 2),
            'max_drawdown': round(max_drawdown, 2),
            'sharpe_ratio': round(sharpe_ratio, 2),
            'total_return': round(total_return, 2),
            'total_profit': round(total_profit, 2),
            'total_loss': round(total_loss, 2),
            'avg_win': round(avg_win, 2),
            'avg_loss': round(avg_loss, 2),
            'expectancy': round((avg_win * win_rate / 100) - (avg_loss * (100 - win_rate) / 100), 2)
        }
    
    def _calculate_equity_curve(self) -> np.ndarray:
        """
        Calculate equity curve from trades.
        
        Returns:
            Array of equity values over time
        """
        equity = [self.initial_capital]
        
        for trade in self.trades:
            equity.append(equity[-1] + trade.pnl)
        
        return np.array(equity)
    
    def _calculate_max_drawdown(self, equity_curve: np.ndarray) -> float:
        """
        Calculate maximum drawdown percentage.
        
        Args:
            equity_curve: Array of equity values
            
        Returns:
            Maximum drawdown percentage
        """
        if len(equity_curve) < 2:
            return 0.0
        
        peak = equity_curve[0]
        max_dd = 0.0
        
        for value in equity_curve:
            if value > peak:
                peak = value
            
            dd = ((peak - value) / peak) * 100 if peak > 0 else 0.0
            if dd > max_dd:
                max_dd = dd
        
        return max_dd
    
    def _calculate_sharpe_ratio(self, equity_curve: np.ndarray) -> float:
        """
        Calculate Sharpe ratio (annualized).
        
        Args:
            equity_curve: Array of equity values
            
        Returns:
            Sharpe ratio
        """
        if len(equity_curve) < 2:
            return 0.0
        
        denominator = equity_curve[:-1]
        safe_denom = np.where(denominator == 0, 1.0, denominator)
        returns = np.diff(equity_curve) / safe_denom
        returns = returns[np.isfinite(returns)]  # drop inf / nan from zero equity

        if len(returns) == 0 or np.std(returns) == 0:
            return 0.0
        
        # Returns are per trade: annualize by trades per year, not 252 (which assumes one trade a day).
        per_year = len(returns) / self.period_years if self.period_years else 252
        sharpe = (np.mean(returns) / np.std(returns)) * np.sqrt(per_year)
        
        return sharpe
    
    def _empty_metrics(self) -> Dict[str, Any]:
        """Return empty metrics structure."""
        return {
            'final_capital': self.initial_capital,
            'total_trades': 0,
            'winning_trades': 0,
            'losing_trades': 0,
            'win_rate': 0.0,
            'profit_factor': 1.0,
            'max_drawdown': 0.0,
            'sharpe_ratio': 0.0,
            'total_return': 0.0,
            'total_profit': 0.0,
            'total_loss': 0.0,
            'avg_win': 0.0,
            'avg_loss': 0.0,
            'expectancy': 0.0
        }
