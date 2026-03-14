"""
Backtest-related models.
"""
from pydantic import BaseModel, Field, ConfigDict
from typing import List, Dict, Optional, Any
from datetime import datetime


class BacktestConfigRequest(BaseModel):
    """Backtest configuration request."""
    strategy_name: str
    symbol: str
    timeframe: str
    start_date: str
    end_date: str
    initial_capital: float = 10000.0
    risk_per_trade: float = 0.5
    parameters: Optional[Dict[str, Any]] = None


class BacktestJobResponse(BaseModel):
    """Backtest job creation response."""
    job_id: str
    status: str
    message: str


class TradeResponse(BaseModel):
    """Single trade in backtest result."""
    entry_time: str
    exit_time: str
    entry_price: float
    exit_price: float
    lot_size: float
    pnl: float
    return_pct: float
    exit_reason: str
    signal_type: str


class BacktestResultResponse(BaseModel):
    """Backtest result response."""
    model_config = ConfigDict(extra="ignore")
    
    id: str
    job_id: Optional[str] = None
    strategy_name: str
    symbol: str
    timeframe: str
    initial_capital: float
    final_capital: float
    total_trades: int
    winning_trades: int
    losing_trades: int
    win_rate: float
    profit_factor: float
    max_drawdown: float
    sharpe_ratio: float
    total_return: float
    trades: List[Dict[str, Any]]
    created_at: str
