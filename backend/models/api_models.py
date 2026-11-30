"""
API request/response models.
"""
from pydantic import BaseModel, Field
from typing import List, Optional, Dict, Any
from datetime import datetime


class LiveTradingStatusResponse(BaseModel):
    """Live trading status response."""
    is_running:         bool        = False
    active_strategies:   List[str]   = []
    active_symbols:     List[str]   = []
    active_pairs:       Dict[str, List[str]] = {}
    open_positions:     int         = 0
    total_pnl:          float       = 0.0
    mt5_connected:      bool        = False
    connection_type:    Optional[str] = None
    server:             Optional[str] = None
    mt5_message:        Optional[str] = None
    account_balance:    Optional[float] = None


class StartLiveTradingRequest(BaseModel):
    """Start live trading request."""
    strategies: List[str]
    symbols: List[str]
    risk_per_trade: float = 0.5
    assignments: Optional[Dict[str, List[str]]] = None   # {symbol: [strategies]}: each symbol only with its own


class StopLiveTradingRequest(BaseModel):
    """Stop live trading request."""
    close_positions: bool = False


class CheckTradeRequest(BaseModel):
    """Check trade correlation request."""
    symbol: str
    direction: str
    max_total: Optional[int] = 2
    max_jpy: Optional[int] = 2
    max_gbp: Optional[int] = 1


class MT5CredentialsRequest(BaseModel):
    """MT5 credentials request."""
    login: str
    password: str
    server: str
