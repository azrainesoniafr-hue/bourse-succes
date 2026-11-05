"""
Backtest-related models.
"""
from pydantic import BaseModel, Field, ConfigDict
from typing import List, Dict, Optional, Any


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
    job_type: Optional[str] = None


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
    """Backtest or walk-forward result response."""
    model_config = ConfigDict(extra="allow")

    id: str
    job_id: Optional[str] = None
    result_type: str = "backtest"
    strategy_name: str
    symbol: str
    timeframe: str
    initial_capital: float
    final_capital: float
    total_trades: int = 0
    winning_trades: int = 0
    losing_trades: int = 0
    win_rate: float = 0.0
    profit_factor: float = 1.0
    max_drawdown: float = 0.0
    sharpe_ratio: float = 0.0
    total_return: float = 0.0
    trades: List[Dict[str, Any]] = Field(default_factory=list)
    created_at: str
    error: Optional[str] = None
    total_spread_cost: float = 0.0
    total_slippage_cost: float = 0.0
    total_swap: float = 0.0
    total_signals: Optional[int] = None
    signals_buy: Optional[int] = None
    signals_sell: Optional[int] = None
    signals_hold: Optional[int] = None
    signal_execution_rate: Optional[float] = None
    signal_logs: Optional[List[Dict[str, Any]]] = None
    equity_curve: Optional[List[Dict[str, Any]]] = None
    metadata: Optional[Dict[str, Any]] = None
