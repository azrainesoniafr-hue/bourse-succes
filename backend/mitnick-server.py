import os, sys
if os.getenv("DRY_RUN", "true").strip().lower() != "false":
    sys.exit("DRY_RUN=true: this legacy module sends real orders to MT5. Set DRY_RUN=false to run it.")

from fastapi import FastAPI, APIRouter, HTTPException, BackgroundTasks
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
import os
import logging
from pathlib import Path
from pydantic import BaseModel, Field, ConfigDict
from typing import List, Dict, Optional, Any, Tuple, Set
import uuid
from datetime import datetime, timezone, timedelta
import asyncio
import numpy as np
import pandas as pd
import mt5_mock
import mt5_indicators
from correlation_manager import correlation_manager
from position_monitor import PositionMonitor
from position_sync_service import PositionSyncService
from signal_validator import signal_validator
from realtime_monitor import get_realtime_monitor
from smc_ict_liquidity_strategy import smc_ict_liquidity
from economic_calendar import economic_calendar
from mtf_analysis import mtf_analysis
from executed_trades_logger import executed_trades_logger
import requests

ROOT_DIR = Path(__file__).parent

# ===== STRATEGY TIMEFRAMES HELPER ============================================
# Maps each strategy to its correct timeframes for NanoGPT chart capture.
# Ensures the right charts (M15 + H4 + M5) are shown, not just the display TF.

_MTF_STRATEGIES: Dict[str, List[str]] = {
    # SMC/ICT multi-timeframe strategies
    "SMC_ICT_LIQUIDITY":       ["M15", "H4", "M5"],
    "SMC_ICT_BEST":            ["M15", "H4", "M5"],
    "FTMO_SMC_ICT_BEST":       ["M15", "H4", "M5"],
    "SMC_ICT_LIQUIDITY_BOOST": ["M15", "H4", "M5"],
    "TRADING_SASHA":           ["M15", "H4", "M5"],
    "LIQUIDITY_SWEEP_REVERSAL": ["M15", "H4", "M5"],
    "ICT_SILVER_BULLET":       ["M15", "H4", "M5"],
    "ICT_KILLZONE_JUDAS":      ["M15", "H4", "M5"],
    # Trend + mean reversion strategies
    "TJR":                     ["M15", "H4", "M5"],
    "CHOON_SCALP":             ["M15", "H4", "M5"],
    "TRIPLE_RSI_MEAN_REVERSION": ["M15", "H4", "D1"],
    "QNN_REGIME":              ["M15", "H4", "M5"],
    "BB_SQUEEZE_SCALPING":     ["M15", "H4", "M5"],
    # Session + range strategies
    "ORB_LONDON_OPEN":         ["M15", "H1", "M5"],
    "ASIAN_RANGE_BREAKOUT":    ["M15", "H4", "M5"],
    "EMA_PULLBACK_TREND":      ["M15", "H4", "M5"],
    "VOLUME_PROFILE_FTMO":     ["M15", "H4", "M5"],
    "MACRO_NEWS_SNIPER":       ["M15", "H1", "M5"],
    "PEPIJN_PYRAMID":          ["H4", "H1", "M5"],
    # Single-TF strategies
    "RSI":                     ["M15"],
    "MovingAverage":           ["M15"],
    "TREND_RSI_PULLBACK":      ["M15"],
    "JUAN_SWING_FIB":          ["M15"],
    "PAUL_COT_FUNDAMENTAL":    ["M15"],
}

def _get_strategy_timeframes_list(strategy_name: str) -> List[str]:
    """Return the correct timeframes to capture for NanoGPT analysis."""
    return _MTF_STRATEGIES.get(strategy_name, ["M15"])


# ===== CORRELATION MANAGER HELPER =====================================
def get_current_open_positions_mt5() -> List[Dict]:
    """
    Recupere positions ouvertes depuis MT5 Bridge pour correlation manager
    """
    try:
        response = requests.post(
            f'{_app_settings.bridge_url}/get_positions',
            json={},
            timeout=5
        )
        
        if response.status_code != 200:
            logging.error(f"Failed to get positions: HTTP {response.status_code}")
            return []
        
        data = response.json()
        
        if not data.get('success'):
            logging.error(f"Get positions failed: {data.get('error')}")
            return []
        
        positions = []
        for pos in data.get('positions', []):
            positions.append({
                'symbol': pos['symbol'],
                'direction': 'BUY' if pos['type'] == 0 else 'SELL',
                'ticket': pos['ticket'],
                'profit': pos['profit'],
                'lot_size': pos['volume']
            })
        
        return positions
        
    except Exception as e:
        logging.debug(f"Error getting positions (bridge may be offline): {e}")
        return []


def check_correlation_before_trade(symbol: str, direction: str) -> Dict:
    """
    Verifie si on peut ouvrir une position via correlation manager
    Returns: {'allowed': bool, 'reason': str, 'risk_level': str}
    """
    open_positions = get_current_open_positions_mt5()
    
    result = correlation_manager.can_open_position_advanced(
        new_symbol=symbol,
        new_direction=direction,
        open_positions=open_positions,
        max_total=2,
        max_jpy=2,
        max_gbp=1
    )
    
    if not result['allowed']:
        logging.warning(f"Signal {symbol} {direction} REJECTED: {result['reason']}")
    
    return result

load_dotenv(ROOT_DIR / '.env')

# Load secrets.env from parent directory (one level up from backend/)
# This works when running locally. In Docker, env_file in docker-compose handles this.
secrets_path = ROOT_DIR.parent / 'secrets.env'
if secrets_path.exists():
    load_dotenv(secrets_path)
    logging.info(f"✅ Loaded secrets from file: {secrets_path}")
elif _app_settings.mt5_login:
    # Environment variables already loaded (e.g., by Docker env_file)
    logging.info("✅ MT5 credentials loaded from centralized application settings")
else:
    logging.warning(f"⚠️ secrets.env not found at: {secrets_path} and no MT5 login configured")

# MongoDB connection with short timeout for quick failure
from config.settings import get_settings as get_app_settings
from api.routes.live_trading_routes import (
    get_live_strategy_options as canonical_get_live_strategy_options,
    _merge_enabled_strategies as canonical_merge_enabled_strategies,
)
from api.routes.strategy_routes import list_strategies as canonical_list_strategies

_app_settings = get_app_settings()
mongo_url = _app_settings.mongodb_url
client = AsyncIOMotorClient(
    mongo_url,
    serverSelectionTimeoutMS=2000,  # 2 seconds timeout
    connectTimeoutMS=2000,
    socketTimeoutMS=2000
)
db = client[_app_settings.mongodb_database]

# Background sync configuration
try:
    POSITION_SYNC_INTERVAL = max(5.0, float(_app_settings.position_sync_interval))
except (TypeError, ValueError):
    POSITION_SYNC_INTERVAL = 15.0
position_sync_service: Optional[PositionSyncService] = None

# Create the main app without a prefix
app = FastAPI()

# Create a router with the /api prefix
api_router = APIRouter(prefix="/api")

# Define Models
class StatusCheck(BaseModel):
    model_config = ConfigDict(extra="ignore")
    
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    client_name: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class StatusCheckCreate(BaseModel):
    client_name: str

class BacktestConfig(BaseModel):
    strategy_name: str
    symbol: str
    timeframe: str
    start_date: str
    end_date: str
    initial_capital: float = 10000.0
    risk_per_trade: float = 0.5  # Corrigé: 0.5% au lieu de 1% (cohérent avec RISK_PCT)
    parameters: Optional[Dict[str, Any]] = {}

class BacktestResult(BaseModel):
    model_config = ConfigDict(extra="ignore")
    
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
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
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    trades: List[Dict[str, Any]] = []

class LiveTradingStatus(BaseModel):
    model_config = ConfigDict(extra="ignore")
    
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    is_running: bool
    active_strategies: List[str]
    mt5_connected: bool
    account_balance: float
    open_positions: int
    total_pnl: float
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class StrategyPerformance(BaseModel):
    strategy_name: str
    symbol: str
    timeframe: str
    total_trades: int
    winning_trades: int
    total_pnl: float
    win_rate: float
    avg_analysis_time: float
    cache_hit_rate: float


# ============================================================================
# SIGNAL LOG HELPER - PREVENT DUPLICATES & ENSURE PERSISTENCE
# ============================================================================

async def save_signal_log_upsert(signal_log: dict):
    """
    Save signal log to database with upsert to prevent duplicates
    
    Creates a unique key based on timestamp (rounded to minute), symbol, signal, and strategy
    This ensures:
    - No duplicate signals for the same symbol/signal/timeframe/minute
    - Executed and almost-executed trades persist across rebuilds
    - Each unique trading signal is only logged once
    
    Args:
        signal_log: Dict containing signal information
    """
    try:
        # Create unique identifier based on key fields
        # Round timestamp to nearest minute to group similar signals
        timestamp_obj = datetime.fromisoformat(signal_log["timestamp"].replace('Z', '+00:00'))
        timestamp_minute = timestamp_obj.replace(second=0, microsecond=0).isoformat()
        
        unique_key = {
            "timestamp_minute": timestamp_minute,
            "symbol": signal_log["symbol"],
            "signal": signal_log["signal"],
            "strategy_name": signal_log["strategy_name"],
            "timeframe": signal_log.get("timeframe", "M15")
        }
        
        # Prepare update: merge signal_log with unique_key to avoid conflicts
        # MongoDB complains if fields in the filter are also in $set
        update_doc = {**signal_log}
        # Ensure unique_key fields are in the document
        update_doc["timestamp_minute"] = timestamp_minute
        
        # Upsert: update if exists, insert if doesn't
        result = await db.signal_logs.update_one(
            unique_key,
            {"$set": update_doc},
            upsert=True
        )
        
        if result.matched_count > 0:
            logger.debug(f"📝 Updated existing signal log: {signal_log.get('symbol')} {signal_log.get('signal')}")
        else:
            execution_status = "✅ EXECUTED" if signal_log.get('signal_executed') else "❌ NOT EXECUTED"
            logger.info(f"📝 New signal log saved: {signal_log.get('symbol')} {signal_log.get('signal')} - {execution_status}")
        
        return True
    except Exception as e:
        logger.error(f"Error saving signal log with upsert: {e}")
        logger.error(traceback.format_exc())
        return False


# Routes
@api_router.get("/")
async def root():
    return {"message": "MSI-Meta5 Trading System API", "version": "1.0.0"}

@api_router.post("/status", response_model=StatusCheck)
async def create_status_check(input: StatusCheckCreate):
    status_dict = input.model_dump()
    status_obj = StatusCheck(**status_dict)
    
    doc = status_obj.model_dump()
    doc['timestamp'] = doc['timestamp'].isoformat()
    
    _ = await db.status_checks.insert_one(doc)
    return status_obj

@api_router.get("/status", response_model=List[StatusCheck])
async def get_status_checks():
    status_checks = await db.status_checks.find({}, {"_id": 0}).to_list(1000)
    
    for check in status_checks:
        if isinstance(check['timestamp'], str):
            check['timestamp'] = datetime.fromisoformat(check['timestamp'])
    
    return status_checks

@api_router.get("/portfolio/correlation")
async def get_portfolio_correlation():
    """Get portfolio correlation risk status"""
    open_positions = get_current_open_positions_mt5()
    portfolio_risk = correlation_manager.get_portfolio_risk(open_positions)
    
    return {
        "success": True,
        "portfolio_risk": portfolio_risk,
        "can_open_new": {
            "USDJPY": check_correlation_before_trade("USDJPY", "BUY"),
            "GBPJPY": check_correlation_before_trade("GBPJPY", "BUY"),
            "EURJPY": check_correlation_before_trade("EURJPY", "BUY"),
            "GBPUSD": check_correlation_before_trade("GBPUSD", "BUY")
        }
    }

@api_router.post("/portfolio/check-trade")
async def check_trade_correlation(request: Dict[str, Any]):
    """Check if a trade can be opened based on correlation rules"""
    symbol = request.get("symbol")
    direction = request.get("direction", "BUY")
    
    if not symbol:
        raise HTTPException(status_code=400, detail="symbol required")
    
    result = check_correlation_before_trade(symbol, direction)
    
    return {
        "success": True,
        "symbol": symbol,
        "direction": direction,
        **result
    }

# Backtest execution function
async def run_backtest_task(job_id: str, config: BacktestConfig):
    """Execute backtest in background"""
    # Store results in memory if DB not available
    backtest_result_cache = {}
    
    try:
        # Update job status to running
        try:
            await db.backtest_jobs.update_one(
                {"id": job_id},
                {"$set": {"status": "running", "started_at": datetime.now(timezone.utc).isoformat()}}
            )
        except Exception as e:
            logger.warning(f"Could not update backtest job status: {e}")
        
        # Clear cache for deterministic results
        mt5_mock.clear_cache()
        
        # Initialize MT5 mock
        mt5_mock.initialize()
        
        # Parse timeframe
        timeframe_map = {
            "M1": mt5_mock.TIMEFRAME_M1,
            "M5": mt5_mock.TIMEFRAME_M5,
            "M15": mt5_mock.TIMEFRAME_M15,
            "M30": mt5_mock.TIMEFRAME_M30,
            "H1": mt5_mock.TIMEFRAME_H1,
            "H4": mt5_mock.TIMEFRAME_H4,
            "D1": mt5_mock.TIMEFRAME_D1
        }
        timeframe = timeframe_map.get(config.timeframe, mt5_mock.TIMEFRAME_H1)
        
        # Parse dates
        start_date = datetime.strptime(config.start_date, "%Y-%m-%d")
        end_date = datetime.strptime(config.end_date, "%Y-%m-%d")
        
        # Calculate number of candles needed
        days_diff = (end_date - start_date).days
        candles_per_day = {
            mt5_mock.TIMEFRAME_M1: 1440,
            mt5_mock.TIMEFRAME_M5: 288,
            mt5_mock.TIMEFRAME_M15: 96,
            mt5_mock.TIMEFRAME_M30: 48,
            mt5_mock.TIMEFRAME_H1: 24,
            mt5_mock.TIMEFRAME_H4: 6,
            mt5_mock.TIMEFRAME_D1: 1
        }
        total_candles = days_diff * candles_per_day.get(timeframe, 24)
        
        # Get historical data
        rates = mt5_mock.copy_rates_from_pos(config.symbol, timeframe, 0, total_candles)
        
        if rates is None or len(rates) == 0:
            raise Exception("No data available")
        
        # Convert to pandas DataFrame
        df = pd.DataFrame({
            'time': pd.to_datetime([datetime.fromtimestamp(r['time']) for r in rates]),
            'open': [r['open'] for r in rates],
            'high': [r['high'] for r in rates],
            'low': [r['low'] for r in rates],
            'close': [r['close'] for r in rates],
            'volume': [r['tick_volume'] for r in rates]
        })
        
        # Filter by date range
        df = df[(df['time'] >= start_date) & (df['time'] <= end_date)]
        
        if len(df) == 0:
            raise Exception("No data in date range")
        
        # Calculate MT5 indicators based on strategy
        capital = config.initial_capital
        position = None
        trades = []
        equity_curve = [capital]
        peak_equity = capital
        max_drawdown = 0.0
        
        # Get MT5 indicators based on strategy (use mock for backtesting)
        indicators = mt5_indicators.get_strategy_indicators(config.strategy_name, config.symbol, timeframe, mt5_mock)
        
        if indicators is None or len(indicators) == 0:
            raise Exception(f"Failed to calculate indicators for strategy {config.strategy_name}")
        
        # Convert indicators to DataFrame columns for easier access
        for key, value in indicators.items():
            if value is not None and len(value) > 0:
                # Ensure we have the right length - indicators should match df length
                if len(value) > len(df):
                    # Take the last len(df) values
                    value = value[-len(df):]
                elif len(value) < len(df):
                    # Pad with NaN at the beginning
                    pad_length = len(df) - len(value)
                    value = np.concatenate([np.full(pad_length, np.nan), value])
                df[key] = value
            else:
                df[key] = np.nan
        
        risk_per_trade = config.risk_per_trade / 100.0  # Convert to decimal
        
        # Determine minimum lookback period - use max of all indicator periods
        min_period = 50  # Start with safe minimum
        for key, value in indicators.items():
            if value is not None and len(value) > 0:
                # Find first non-NaN value
                first_valid = next((i for i, v in enumerate(value) if not np.isnan(v)), None)
                if first_valid is not None:
                    min_period = max(min_period, first_valid + 1)
        
        # Log indicator status
        logger.info(f"Backtest {job_id}: Strategy={config.strategy_name}, Starting from period {min_period}, total candles: {len(df)}")
        indicator_status = {k: f"len={len(v) if v is not None else 0}, valid={sum(1 for x in v if not np.isnan(x)) if v is not None else 0}" 
                           for k, v in indicators.items()}
        logger.info(f"Indicators status: {indicator_status}")
        
        signal_count = {'BUY': 0, 'SELL': 0, 'HOLD': 0}
        
        # Debug: Log indicator availability for problematic strategies
        if config.strategy_name in ["RSI", "MACD", "SupportResistance", "Fibonacci"]:
            indicator_keys = list(indicators.keys())
            logger.info(f"Strategy {config.strategy_name} - Available indicators: {indicator_keys}")
            for key in indicator_keys:
                if indicators[key] is not None:
                    non_nan_count = sum(1 for x in indicators[key] if not np.isnan(x))
                    logger.info(f"  {key}: {len(indicators[key])} values, {non_nan_count} non-NaN")
        
        # Cooldown after each trade (in bars)
        # For M15: 16 bars = 4 hours cooldown
        # For H1: 4 bars = 4 hours cooldown
        cooldown_bars = 16 if timeframe == mt5_mock.TIMEFRAME_M15 else 4
        last_trade_bar = -cooldown_bars  # Allow first trade immediately
        
        for i in range(min_period, len(df)):
            current_price = df.iloc[i]['close']
            
            # Skip if in cooldown period
            if position is None and (i - last_trade_bar) < cooldown_bars:
                continue
            
            # Get trading signal based on strategy
            signal = _get_trading_signal(config.strategy_name, df, i, indicators, symbol=config.symbol)
            signal_count[signal] = signal_count.get(signal, 0) + 1
            
            # Debug: Log first few signals for problematic strategies
            if config.strategy_name in ["RSI", "MACD", "SupportResistance", "Fibonacci"] and i < min_period + 5:
                logger.debug(f"Bar {i}: Price={current_price:.5f}, Signal={signal}")
                if config.strategy_name == "RSI":
                    logger.debug(f"  RSI={df.iloc[i].get('rsi', 'N/A')}, MA={df.iloc[i].get('ma', 'N/A')}")
                elif config.strategy_name == "MACD":
                    logger.debug(f"  MACD={df.iloc[i].get('macd', 'N/A')}, Signal={df.iloc[i].get('signal', 'N/A')}, Hist={df.iloc[i].get('histogram', 'N/A')}")
            
            # Buy signal
            if signal == 'BUY' and position is None:
                # Calculate risk amount
                risk_amount = capital * risk_per_trade
                
                # For forex, use ATR-based stop loss (more realistic)
                pip_value = 0.0001 if 'JPY' not in config.symbol else 0.01
                pip_value_per_lot = 10.0 if 'JPY' not in config.symbol else 1.0
                
                # SL/TP optimisé pour VolumeProfile (2.5:1 R:R)
                atr_value = df.iloc[i].get('atr', np.nan)
                if pd.notna(atr_value) and atr_value > 0:
                    # SL serré basé sur ATR, TP large pour meilleur R:R
                    stop_loss_distance = atr_value * 1.2
                    take_profit_distance = atr_value * 3.0  # 2.5:1 risk/reward
                else:
                    stop_loss_distance = current_price * 0.006
                    take_profit_distance = current_price * 0.015
                
                stop_loss = current_price - stop_loss_distance
                take_profit = current_price + take_profit_distance
                stop_loss_pips = stop_loss_distance / pip_value
                
                if stop_loss_pips > 0:
                    lot_size = risk_amount / (stop_loss_pips * pip_value_per_lot)
                    lot_size = max(0.01, min(lot_size, capital / 1000))
                else:
                    lot_size = 0.01
                
                position = {
                    'type': 'buy',
                    'entry_price': current_price,
                    'entry_time': df.iloc[i]['time'],
                    'lot_size': lot_size,
                    'stop_loss': stop_loss,
                    'take_profit': take_profit,
                    'risk_amount': risk_amount
                }
                
                logger.debug(f"BUY signal at {current_price:.5f}, lot_size: {lot_size:.2f}, SL: {stop_loss:.5f}, TP: {take_profit:.5f}")
            
            # SELL signal (open short position)
            elif signal == 'SELL' and position is None:
                risk_amount = capital * risk_per_trade
                pip_value = 0.0001 if 'JPY' not in config.symbol else 0.01
                pip_value_per_lot = 10.0 if 'JPY' not in config.symbol else 1.0
                
                # SL/TP optimisé pour SELL (2.5:1 R:R)
                atr_value = df.iloc[i].get('atr', np.nan)
                if pd.notna(atr_value) and atr_value > 0:
                    stop_loss_distance = atr_value * 1.2
                    take_profit_distance = atr_value * 3.0
                else:
                    stop_loss_distance = current_price * 0.006
                    take_profit_distance = current_price * 0.015
                
                stop_loss = current_price + stop_loss_distance  # SL above for SELL
                take_profit = current_price - take_profit_distance  # TP below for SELL
                stop_loss_pips = stop_loss_distance / pip_value
                lot_size = max(0.01, min(risk_amount / (stop_loss_pips * pip_value_per_lot), capital / 1000)) if stop_loss_pips > 0 else 0.01
                
                position = {
                    'type': 'sell',
                    'entry_price': current_price,
                    'entry_time': df.iloc[i]['time'],
                    'lot_size': lot_size,
                    'stop_loss': stop_loss,
                    'take_profit': take_profit,
                    'risk_amount': risk_amount
                }
                
                logger.debug(f"SELL signal at {current_price:.5f}, lot_size: {lot_size:.2f}, SL: {stop_loss:.5f}, TP: {take_profit:.5f}")
            
            # Check existing position for exit
            elif position is not None:
                exit_price = current_price
                exit_time = df.iloc[i]['time']
                exit_reason = None
                pos_type = position.get('type', 'buy')
                
                if pos_type == 'buy':
                    # BUY position: SL below, TP above
                    if current_price <= position['stop_loss']:
                        exit_price = position['stop_loss']
                        exit_reason = 'stop_loss'
                    elif current_price >= position['take_profit']:
                        exit_price = position['take_profit']
                        exit_reason = 'take_profit'
                    elif signal == 'SELL':
                        exit_reason = 'signal'
                else:
                    # SELL position: SL above, TP below
                    if current_price >= position['stop_loss']:
                        exit_price = position['stop_loss']
                        exit_reason = 'stop_loss'
                    elif current_price <= position['take_profit']:
                        exit_price = position['take_profit']
                        exit_reason = 'take_profit'
                    elif signal == 'BUY':
                        exit_reason = 'signal'
                
                if exit_reason:
                    pip_value = 0.0001 if 'JPY' not in config.symbol else 0.01
                    pip_value_per_lot = 10.0 if 'JPY' not in config.symbol else 1.0
                    
                    # Calculate PnL based on position type
                    if pos_type == 'buy':
                        price_diff = exit_price - position['entry_price']
                    else:  # sell
                        price_diff = position['entry_price'] - exit_price
                    
                    pips = price_diff / pip_value
                    pnl = pips * position['lot_size'] * pip_value_per_lot
                    
                    capital += pnl
                    equity_curve.append(capital)
                    
                    # Calculate return percentage based on risk amount
                    return_pct = (pnl / position['risk_amount']) * 100 if position['risk_amount'] > 0 else 0
                    
                    trade = {
                        'entry_time': position['entry_time'].isoformat(),
                        'exit_time': exit_time.isoformat(),
                        'entry_price': float(position['entry_price']),
                        'exit_price': float(exit_price),
                        'lot_size': float(position['lot_size']),
                        'pnl': float(pnl),
                        'return_pct': float(return_pct),
                        'exit_reason': exit_reason
                    }
                    trades.append(trade)
                    
                    # Update drawdown
                    if capital > peak_equity:
                        peak_equity = capital
                    drawdown = ((peak_equity - capital) / peak_equity) * 100
                    if drawdown > max_drawdown:
                        max_drawdown = drawdown
                    
                    # Reset for next trade with cooldown
                    position = None
                    last_trade_bar = i  # Start cooldown
        
        # Close any open position at end
        if position is not None:
            final_price = df.iloc[-1]['close']
            pip_value = 0.0001 if 'JPY' not in config.symbol else 0.01
            price_diff = final_price - position['entry_price']
            
            # Calculate pips moved
            pips = price_diff / pip_value
            # PnL calculation
            pip_value_per_lot = 10.0 if 'JPY' not in config.symbol else 1.0
            pnl = pips * position['lot_size'] * pip_value_per_lot
            
            capital += pnl
            
            return_pct = (pnl / position['risk_amount']) * 100 if position['risk_amount'] > 0 else 0
            
            trades.append({
                'entry_time': position['entry_time'].isoformat(),
                'exit_time': df.iloc[-1]['time'].isoformat(),
                'entry_price': float(position['entry_price']),
                'exit_price': float(final_price),
                'lot_size': float(position['lot_size']),
                'pnl': float(pnl),
                'return_pct': float(return_pct),
                'exit_reason': 'end_of_period'
            })
        
        # Calculate metrics
        winning_trades = [t for t in trades if t['pnl'] > 0]
        losing_trades = [t for t in trades if t['pnl'] < 0]
        total_trades = len(trades)
        winning_count = len(winning_trades)
        losing_count = len(losing_trades)
        
        win_rate = (winning_count / total_trades * 100) if total_trades > 0 else 0.0
        
        total_profit = sum(t['pnl'] for t in winning_trades) if winning_trades else 0.0
        total_loss = abs(sum(t['pnl'] for t in losing_trades)) if losing_trades else 0.0
        profit_factor = total_profit / total_loss if total_loss > 0 else (total_profit if total_profit > 0 else 1.0)
        
        total_return = ((capital - config.initial_capital) / config.initial_capital) * 100
        
        # Calculate Sharpe Ratio (simplified)
        if len(equity_curve) > 1:
            returns = np.diff(equity_curve) / equity_curve[:-1]
            sharpe_ratio = float(np.mean(returns) / np.std(returns) * np.sqrt(252)) if np.std(returns) > 0 else 0.0
        else:
            sharpe_ratio = 0.0
        
        # Create result document
        result = {
            "id": str(uuid.uuid4()),
            "job_id": job_id,
            "strategy_name": config.strategy_name,
            "symbol": config.symbol,
            "timeframe": config.timeframe,
            "initial_capital": config.initial_capital,
            "final_capital": float(capital),
            "total_trades": total_trades,
            "winning_trades": winning_count,
            "losing_trades": losing_count,
            "win_rate": float(win_rate),
            "profit_factor": float(profit_factor),
            "max_drawdown": float(max_drawdown),
            "sharpe_ratio": float(sharpe_ratio),
            "total_return": float(total_return),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "trades": trades[:100]  # Limit to first 100 trades
        }
        
        # Save result to database (or cache if DB unavailable)
        try:
            # Create a copy to avoid modifying original with _id
            result_for_db = result.copy()
            await db.backtest_results.insert_one(result_for_db)
        except Exception as db_err:
            logger.warning(f"Could not save backtest result to DB: {db_err}")
        
        # Update job status
        try:
            await db.backtest_jobs.update_one(
                {"id": job_id},
                {"$set": {
                    "status": "completed",
                    "completed_at": datetime.now(timezone.utc).isoformat(),
                    "result_id": result["id"]
                }}
            )
        except Exception as db_err:
            logger.warning(f"Could not update backtest job status: {db_err}")
        
        logger.info(f"Backtest {job_id} completed: {total_trades} trades, {win_rate:.1f}% win rate, {total_return:.2f}% return")
        logger.info(f"Signal statistics: BUY={signal_count['BUY']}, SELL={signal_count['SELL']}, HOLD={signal_count['HOLD']}")
        
        # Return result for immediate use
        return result
        
    except Exception as e:
        logger.error(f"Backtest {job_id} failed: {str(e)}")
        import traceback
        logger.error(f"Traceback: {traceback.format_exc()}")
        try:
            await db.backtest_jobs.update_one(
                {"id": job_id},
                {"$set": {
                    "status": "failed",
                    "error": str(e),
                    "completed_at": datetime.now(timezone.utc).isoformat()
                }}
            )
        except:
            pass
        return None


# Function removed - now using mt5_indicators.get_strategy_indicators() instead


def _get_mtf_dataframes(symbol: str, main_timeframe: int, mt5_module) -> Tuple[Optional[pd.DataFrame], Optional[pd.DataFrame]]:
    """
    Récupère les DataFrames H4 et M5 pour l'analyse multi-timeframe (SMC_ICT_BEST)
    
    Args:
        symbol: Symbole à trader
        main_timeframe: Timeframe principale (ex: mt5.TIMEFRAME_M15)
        mt5_module: Module MT5 (réel ou mock)
        
    Returns:
        (df_h4, df_m5): Tuple de DataFrames optionnels
    """
    try:
        # Mapping des timeframes
        TIMEFRAME_H4 = 16388  # mt5.TIMEFRAME_H4
        TIMEFRAME_M5 = 5      # mt5.TIMEFRAME_M5
        
        df_h4 = None
        df_m5 = None
        
        # Récupérer H4 (100 bougies)
        try:
            if hasattr(mt5_module, 'copy_rates_from_pos'):
                rates_h4 = mt5_module.copy_rates_from_pos(symbol, TIMEFRAME_H4, 0, 100)
                if rates_h4 is not None and len(rates_h4) > 0:
                    df_h4 = pd.DataFrame(rates_h4)
                    df_h4['time'] = pd.to_datetime(df_h4['time'], unit='s')
                    logger.debug(f"✅ H4 data retrieved: {len(df_h4)} bars")
        except Exception as e:
            logger.warning(f"⚠️ Could not retrieve H4 data: {e}")
        
        # Récupérer M5 (300 bougies)
        try:
            if hasattr(mt5_module, 'copy_rates_from_pos'):
                rates_m5 = mt5_module.copy_rates_from_pos(symbol, TIMEFRAME_M5, 0, 300)
                if rates_m5 is not None and len(rates_m5) > 0:
                    df_m5 = pd.DataFrame(rates_m5)
                    df_m5['time'] = pd.to_datetime(df_m5['time'], unit='s')
                    logger.debug(f"✅ M5 data retrieved: {len(df_m5)} bars")
        except Exception as e:
            logger.warning(f"⚠️ Could not retrieve M5 data: {e}")
        
        return df_h4, df_m5
        
    except Exception as e:
        logger.error(f"❌ Error in _get_mtf_dataframes: {e}")
        return None, None


def _get_vp_dataframes(symbol: str, mt5_module) -> Tuple[Optional[pd.DataFrame], Optional[pd.DataFrame], Optional[pd.DataFrame], Optional[pd.DataFrame]]:
    """
    Récupère les DataFrames pour Volume Profile Strategy (H4, H1, M15, M5)
    
    Returns:
        (df_h4, df_h1, df_m15, df_m5): Tuple de DataFrames optionnels
    """
    try:
        TIMEFRAME_H4 = 16388
        TIMEFRAME_H1 = 16385
        TIMEFRAME_M15 = 15
        TIMEFRAME_M5 = 5
        
        df_h4, df_h1, df_m15, df_m5 = None, None, None, None
        
        # H4 (100 bougies pour Volume Profile)
        try:
            if hasattr(mt5_module, 'copy_rates_from_pos'):
                rates = mt5_module.copy_rates_from_pos(symbol, TIMEFRAME_H4, 0, 100)
                if rates is not None and len(rates) > 0:
                    df_h4 = pd.DataFrame(rates)
                    df_h4['time'] = pd.to_datetime(df_h4['time'], unit='s')
        except Exception as e:
            logger.warning(f"⚠️ Could not retrieve H4 data: {e}")
        
        # H1 (100 bougies pour confirmation tendance)
        try:
            if hasattr(mt5_module, 'copy_rates_from_pos'):
                rates = mt5_module.copy_rates_from_pos(symbol, TIMEFRAME_H1, 0, 100)
                if rates is not None and len(rates) > 0:
                    df_h1 = pd.DataFrame(rates)
                    df_h1['time'] = pd.to_datetime(df_h1['time'], unit='s')
        except Exception as e:
            logger.warning(f"⚠️ Could not retrieve H1 data: {e}")
        
        # M15 (200 bougies)
        try:
            if hasattr(mt5_module, 'copy_rates_from_pos'):
                rates = mt5_module.copy_rates_from_pos(symbol, TIMEFRAME_M15, 0, 200)
                if rates is not None and len(rates) > 0:
                    df_m15 = pd.DataFrame(rates)
                    df_m15['time'] = pd.to_datetime(df_m15['time'], unit='s')
        except Exception as e:
            logger.warning(f"⚠️ Could not retrieve M15 data: {e}")
        
        # M5 (300 bougies)
        try:
            if hasattr(mt5_module, 'copy_rates_from_pos'):
                rates = mt5_module.copy_rates_from_pos(symbol, TIMEFRAME_M5, 0, 300)
                if rates is not None and len(rates) > 0:
                    df_m5 = pd.DataFrame(rates)
                    df_m5['time'] = pd.to_datetime(df_m5['time'], unit='s')
        except Exception as e:
            logger.warning(f"⚠️ Could not retrieve M5 data: {e}")
        
        return df_h4, df_h1, df_m15, df_m5
        
    except Exception as e:
        logger.error(f"❌ Error in _get_vp_dataframes: {e}")
        return None, None, None, None


def _get_trading_signal(strategy_name: str, df: pd.DataFrame, index: int, indicators: Dict, symbol: str = "EURUSD", 
                        df_h4: Optional[pd.DataFrame] = None, df_m5: Optional[pd.DataFrame] = None) -> str:
    """
    Get trading signal based on strategy and indicators
    Returns 'BUY', 'SELL', or 'HOLD'
    
    Args:
        strategy_name: Name of the trading strategy
        df: DataFrame with price data
        index: Current bar index
        indicators: Dictionary of technical indicators
        symbol: Trading symbol (for strategy adaptation)
        df_h4: Optional H4 DataFrame for multi-timeframe analysis (SMC_ICT_BEST)
        df_m5: Optional M5 DataFrame for multi-timeframe analysis (SMC_ICT_BEST)
    """
    if index < 1:
        return 'HOLD'
    
    current_price = df.iloc[index]['close']
    prev_price = df.iloc[index-1]['close']
    
    try:
        if strategy_name == "MovingAverage":
            ma_fast = df.iloc[index]['ma_fast']
            ma_slow = df.iloc[index]['ma_slow']
            prev_ma_fast = df.iloc[index-1]['ma_fast']
            prev_ma_slow = df.iloc[index-1]['ma_slow']
            
            if pd.notna(ma_fast) and pd.notna(ma_slow) and pd.notna(prev_ma_fast) and pd.notna(prev_ma_slow):
                if prev_ma_fast <= prev_ma_slow and ma_fast > ma_slow:
                    return 'BUY'
                elif prev_ma_fast >= prev_ma_slow and ma_fast < ma_slow:
                    return 'SELL'
                    
        elif strategy_name == "RSI":
            # RSI Strategy using MT5 RSI indicator - More flexible conditions
            rsi = df.iloc[index].get('rsi', np.nan)
            prev_rsi = df.iloc[index-1].get('rsi', 50) if index > 0 else 50
            ma = df.iloc[index].get('ma', current_price)
            
            # Primary signal: RSI oversold/overbought
            if pd.notna(rsi):
                # BUY: RSI oversold (very relaxed threshold)
                if rsi < 40:  # Very relaxed: RSI < 40
                    return 'BUY'
                # SELL: RSI overbought (very relaxed threshold)
                elif rsi > 60:  # Very relaxed: RSI > 60
                    return 'SELL'
                # RSI oversold crossing up (momentum)
                if prev_rsi < 35 and rsi > prev_rsi:
                    return 'BUY'
                # RSI overbought crossing down (momentum)
                elif prev_rsi > 65 and rsi < prev_rsi:
                    return 'SELL'
            
            # Fallback: Use MA if RSI not available
            if pd.isna(rsi) and pd.notna(ma):
                if current_price > ma * 1.001:
                    return 'BUY'
                elif current_price < ma * 0.999:
                    return 'SELL'
                    
        elif strategy_name == "MACD":
            macd = df.iloc[index].get('macd', np.nan)
            signal = df.iloc[index].get('signal', np.nan)
            prev_macd = df.iloc[index-1].get('macd', np.nan) if index > 0 else np.nan
            prev_signal = df.iloc[index-1].get('signal', np.nan) if index > 0 else np.nan
            histogram = df.iloc[index].get('histogram', np.nan)
            prev_histogram = df.iloc[index-1].get('histogram', np.nan) if index > 0 else np.nan
            
            # Primary signal: MACD crossover
            if pd.notna(macd) and pd.notna(signal) and pd.notna(prev_macd) and pd.notna(prev_signal):
                if prev_macd <= prev_signal and macd > signal:
                    return 'BUY'
                elif prev_macd >= prev_signal and macd < signal:
                    return 'SELL'
            
            # Secondary signal: Histogram momentum (more flexible)
            if pd.notna(histogram) and pd.notna(prev_histogram):
                # Histogram turning positive from negative
                if prev_histogram < 0 and histogram > prev_histogram:
                    return 'BUY'
                # Histogram turning negative from positive
                elif prev_histogram > 0 and histogram < prev_histogram:
                    return 'SELL'
            
            # Fallback 1: MACD above/below signal line (relaxed)
            if pd.notna(macd) and pd.notna(signal):
                if macd > signal:  # MACD above signal (no multiplier needed)
                    return 'BUY'
                elif macd < signal:  # MACD below signal
                    return 'SELL'
            
            # Fallback 2: Use histogram alone if available
            if pd.notna(histogram):
                if histogram > 0:
                    return 'BUY'
                elif histogram < 0:
                    return 'SELL'
                    
        elif strategy_name in ["SMC_ICT", "SMC_ICT_BOOST", "SMC_ICT_BEST", "SMC_ICT_LIQUIDITY"]:
            # ========== STRATÉGIE SMC/ICT LIQUIDITY - SL OPTIMISÉ ==========
            # SL sur zones de liquidité (+461% backtest, +224% Avril-Mai 2025)
            # RR optimisé par symbole (2.5 à 4.0)
            
            # Récupérer données MTF si nécessaire
            if df_h4 is None or df_m5 is None:
                import mt5_mock
                df_h4_temp, df_m5_temp = _get_mtf_dataframes(symbol, 15, mt5_mock)
                if df_h4 is None:
                    df_h4 = df_h4_temp
                if df_m5 is None:
                    df_m5 = df_m5_temp
            
            signal, confidence, details = smc_ict_liquidity.get_signal(
                df_m15=df,
                index_m15=index,
                indicators_m15=indicators,
                symbol=symbol,
                df_h4=df_h4,
                df_m5=df_m5
            )
            
            if signal != 'HOLD' and confidence >= 40:
                logger.info(f"💧 SMC_ICT_LIQUIDITY Signal: {signal} (Confiance: {confidence:.1f}%)")
                logger.info(f"   SL=LIQUIDITY | RR={details.get('rr_ratio', 2.5)}")
                for reason in details.get('entry_reasons', [])[:3]:
                    logger.info(f"   {reason}")
            
            return signal
            # =================================================
        
        elif strategy_name == "VolumeProfile_FTMO":
            # ========== STRATÉGIE VOLUME PROFILE + ORDER FLOW ==========
            # Mode Backtest: utilise EMA + ATR du DataFrame
            # Mode Live: utilise Volume Profile + Order Flow complet
            
            # Vérifier si on est en mode backtest (pas de données multi-TF)
            is_backtest_mode = df_h4 is None or len(df) < 100
            
            if is_backtest_mode:
                # ===== MODE BACKTEST VOLUME PROFILE V3 - ÉQUILIBRÉ =====
                
                ema20 = df.iloc[index].get('ema20', np.nan)
                ema50 = df.iloc[index].get('ema50', np.nan)
                atr = df.iloc[index].get('atr', np.nan)
                close = df.iloc[index]['close']
                high = df.iloc[index]['high']
                low = df.iloc[index]['low']
                open_price = df.iloc[index]['open']
                current_time = df.iloc[index]['time']
                
                if pd.isna(ema20) or pd.isna(ema50) or pd.isna(atr) or atr <= 0:
                    return 'HOLD'
                
                # ===== CHARGER PROFIL SYMBOLE =====
                from symbol_profiles import get_profile
                profile = get_profile(symbol)
                
                # ===== SESSION (adaptative par symbole) =====
                hour = current_time.hour if hasattr(current_time, 'hour') else 12
                if hour not in profile['session_hours']:
                    return 'HOLD'
                
                # ===== TENDANCE =====
                trend_bullish = ema20 > ema50
                trend_bearish = ema20 < ema50
                ema_sep = abs(ema20 - ema50) / close * 100
                strong_trend = ema_sep > 0.02
                
                # ===== CALCUL VOLUME PROFILE (lookback adaptatif) =====
                lookback = min(profile['vp_lookback'], index)
                if lookback < 30:
                    return 'HOLD'
                
                vp_data = df.iloc[index-lookback:index].copy()
                vol_col = 'volume' if 'volume' in vp_data.columns else 'tick_volume'
                
                price_high = vp_data['high'].max()
                price_low = vp_data['low'].min()
                price_range = price_high - price_low
                
                if price_range <= 0:
                    return 'HOLD'
                
                num_buckets = 40
                bucket_width = price_range / num_buckets
                buckets = np.zeros(num_buckets)
                bucket_prices = np.linspace(price_low, price_high, num_buckets)
                
                for _, row in vp_data.iterrows():
                    candle_vol = row.get(vol_col, 1)
                    start_b = int((row['low'] - price_low) / bucket_width)
                    end_b = int((row['high'] - price_low) / bucket_width)
                    start_b = max(0, min(start_b, num_buckets - 1))
                    end_b = max(0, min(end_b, num_buckets - 1))
                    buckets_crossed = end_b - start_b + 1
                    vol_per_bucket = candle_vol / buckets_crossed if buckets_crossed > 0 else candle_vol
                    for b in range(start_b, end_b + 1):
                        if 0 <= b < num_buckets:
                            buckets[b] += vol_per_bucket
                
                poc_idx = np.argmax(buckets)
                poc = bucket_prices[poc_idx]
                
                total_vol = buckets.sum()
                if total_vol == 0:
                    return 'HOLD'
                
                target_vol = total_vol * 0.70
                current_vol = buckets[poc_idx]
                va_low_idx = poc_idx
                va_high_idx = poc_idx
                
                while current_vol < target_vol and (va_low_idx > 0 or va_high_idx < num_buckets - 1):
                    vol_below = buckets[va_low_idx - 1] if va_low_idx > 0 else 0
                    vol_above = buckets[va_high_idx + 1] if va_high_idx < num_buckets - 1 else 0
                    if vol_below >= vol_above and va_low_idx > 0:
                        va_low_idx -= 1
                        current_vol += vol_below
                    elif va_high_idx < num_buckets - 1:
                        va_high_idx += 1
                        current_vol += vol_above
                    else:
                        break
                
                vah = bucket_prices[min(va_high_idx, num_buckets - 1)]
                val = bucket_prices[max(va_low_idx, 0)]
                
                # ===== POSITION DANS VP (seuils adaptatifs) =====
                near_val = abs(close - val) < atr * profile['near_val_threshold'] or (low <= val <= high)
                near_vah = abs(close - vah) < atr * profile['near_vah_threshold'] or (low <= vah <= high)
                near_poc = abs(close - poc) < atr * profile['near_poc_threshold']
                
                in_discount = close < poc
                in_premium = close > poc
                below_val = close < val  # Sous la Value Area
                above_vah = close > vah  # Au-dessus de la Value Area
                
                # ===== PATTERN BOUGIE (seuils adaptatifs) =====
                body = abs(close - open_price)
                total_range = high - low if high > low else 0.0001
                wick_down = min(close, open_price) - low
                wick_up = high - max(close, open_price)
                
                is_bullish = close > open_price
                is_bearish = close < open_price
                good_body = body > total_range * profile['good_body_ratio']
                strong_body = body > total_range * profile['strong_body_ratio']
                
                # Rejections (seuil adaptatif)
                bullish_wick = wick_down > body * profile['wick_ratio']
                bearish_wick = wick_up > body * profile['wick_ratio']
                
                # ===== MOMENTUM (2-3 bougies) =====
                if index >= 3:
                    c0 = close
                    c1 = df.iloc[index-1]['close']
                    c2 = df.iloc[index-2]['close']
                    momentum_up = c0 > c1 > c2
                    momentum_down = c0 < c1 < c2
                    reversal_up = c1 < c2 and c0 > c1 and is_bullish
                    reversal_down = c1 > c2 and c0 < c1 and is_bearish
                else:
                    momentum_up = momentum_down = reversal_up = reversal_down = False
                
                # ===== RSI SIMPLIFIÉ =====
                if index >= 14:
                    changes = [df.iloc[index-j+1]['close'] - df.iloc[index-j]['close'] for j in range(1, 15)]
                    gains = [max(0, c) for c in changes]
                    losses = [abs(min(0, c)) for c in changes]
                    avg_gain = np.mean(gains)
                    avg_loss = np.mean(losses) if np.mean(losses) > 0 else 0.0001
                    rsi = 100 - (100 / (1 + avg_gain / avg_loss))
                else:
                    rsi = 50
                
                rsi_favorable_buy = rsi < 60
                rsi_favorable_sell = rsi > 40
                rsi_oversold = rsi < 40
                rsi_overbought = rsi > 60
                
                # ===== ORDER FLOW DELTA (approximation bougies) =====
                delta_buy = False
                delta_sell = False
                if index >= 5:
                    delta_df = df.iloc[index-5:index]
                    buy_vol = 0
                    sell_vol = 0
                    for _, r in delta_df.iterrows():
                        vol = r.get('volume', r.get('tick_volume', 1000))
                        rng = r['high'] - r['low'] if r['high'] > r['low'] else 0.0001
                        if r['close'] > r['open']:
                            ratio = (r['close'] - r['open']) / rng
                            buy_vol += vol * (0.5 + ratio * 0.5)
                            sell_vol += vol * (0.5 - ratio * 0.5)
                        else:
                            ratio = (r['open'] - r['close']) / rng
                            sell_vol += vol * (0.5 + ratio * 0.5)
                            buy_vol += vol * (0.5 - ratio * 0.5)
                    delta = buy_vol - sell_vol
                    delta_buy = delta > profile['delta_threshold']  # Seuil adaptatif
                    delta_sell = delta < -profile['delta_threshold']  # Seuil adaptatif
                
                # ===== SIGNAUX VP + ORDER FLOW =====
                buy_signal = False
                sell_signal = False
                
                # BUY: Tendance haussière + confirmation VP ou Delta
                if trend_bullish and rsi_favorable_buy:
                    # Setup 1: Near VAL + bougie haussière (classique VP)
                    if near_val and is_bullish and good_body and in_discount:
                        buy_signal = True
                    # Setup 2: Delta positif fort + tendance (Order Flow)
                    elif delta_buy and is_bullish and good_body:
                        buy_signal = True
                    # Setup 3: Near POC + momentum haussier
                    elif near_poc and momentum_up and is_bullish:
                        buy_signal = True
                    # Setup 4: Rejection sous VAL (oversold bounce)
                    elif below_val and bullish_wick:
                        buy_signal = True
                
                # SELL: Tendance baissière + confirmation VP ou Delta
                if trend_bearish and rsi_favorable_sell:
                    # Setup 1: Near VAH + bougie baissière (classique VP)
                    if near_vah and is_bearish and good_body and in_premium:
                        sell_signal = True
                    # Setup 2: Delta négatif fort + tendance (Order Flow)
                    elif delta_sell and is_bearish and good_body:
                        sell_signal = True
                    # Setup 3: Near POC + momentum baissier
                    elif near_poc and momentum_down and is_bearish:
                        sell_signal = True
                    # Setup 4: Rejection au-dessus VAH (overbought drop)
                    elif above_vah and bearish_wick:
                        sell_signal = True
                
                if buy_signal:
                    return 'BUY'
                elif sell_signal:
                    return 'SELL'
                
                return 'HOLD'
            
            else:
                # ===== MODE LIVE COMPLET =====
                import mt5_mock
                df_h4_vp, df_h1_vp, df_m15_vp, df_m5_vp = _get_vp_dataframes(symbol, mt5_mock)
                
                if df_m15_vp is None:
                    df_m15_vp = df
                
                signal, confidence, details = volume_profile_strategy.get_signal(
                    df_h4=df_h4_vp,
                    df_h1=df_h1_vp,
                    df_m15=df_m15_vp,
                    df_m5=df_m5_vp,
                    symbol=symbol,
                    current_spread=0,
                    backtest_mode=False
                )
                
                if signal != 'HOLD' and confidence >= 50:
                    reasons = details.get('reasons', [])
                    vp = details.get('volume_profile', {})
                    session = details.get('session', 'N/A')
                    
                    logger.info(f"📊 VolumeProfile_FTMO Signal: {signal} (Confiance: {confidence:.1f}%)")
                    logger.info(f"   Session: {session} | H4: {details.get('trend_h4', 'N/A')}")
                    if vp:
                        logger.info(f"   POC: {vp.get('poc', 0):.5f} | VAH: {vp.get('vah', 0):.5f} | VAL: {vp.get('val', 0):.5f}")
                    for reason in reasons[:5]:
                        logger.info(f"   {reason}")
                
                return signal
            # =================================================
        
        elif strategy_name == "PriceAction":
            # Price Action Strategy using custom price patterns
            ma_fast = df.iloc[index]['ma_fast']
            ma_slow = df.iloc[index]['ma_slow']
            stoch_k = df.iloc[index].get('stoch_k', np.nan)
            stoch_d = df.iloc[index].get('stoch_d', np.nan)
            
            # Get price patterns
            pin_bar = df.iloc[index].get('pin_bar', np.nan)
            engulfing = df.iloc[index].get('engulfing', np.nan)
            inside_bar = df.iloc[index].get('inside_bar', np.nan)
            
            if pd.notna(ma_fast) and pd.notna(ma_slow):
                # Bullish: Uptrend + Price pattern confirmation
                if ma_fast > ma_slow:
                    # Check for bullish patterns
                    if pd.notna(pin_bar) and pin_bar < current_price:  # Bullish pin bar
                        return 'BUY'
                    if pd.notna(engulfing) and engulfing < current_price:  # Bullish engulfing
                        return 'BUY'
                    if pd.notna(stoch_k) and pd.notna(stoch_d):
                        if stoch_k > stoch_d and stoch_k < 80:
                            return 'BUY'
                    else:
                        return 'BUY'  # Fallback
                        
                # Bearish: Downtrend + Price pattern confirmation
                elif ma_fast < ma_slow:
                    # Check for bearish patterns
                    if pd.notna(pin_bar) and pin_bar > current_price:  # Bearish pin bar
                        return 'SELL'
                    if pd.notna(engulfing) and engulfing > current_price:  # Bearish engulfing
                        return 'SELL'
                    if pd.notna(stoch_k) and pd.notna(stoch_d):
                        if stoch_k < stoch_d and stoch_k > 20:
                            return 'SELL'
                    else:
                        return 'SELL'  # Fallback
                        
        elif strategy_name == "SupportResistance":
            # Support/Resistance Strategy using custom AutoSR indicator
            ma_fast = df.iloc[index].get('ma_fast', np.nan)
            ma_slow = df.iloc[index].get('ma_slow', np.nan)
            rsi = df.iloc[index].get('rsi', 50)
            
            # Get auto-detected S/R levels
            support_level = df.iloc[index].get('support_level', np.nan)
            resistance_level = df.iloc[index].get('resistance_level', np.nan)
            
            # Primary: Use MA trend + RSI
            if pd.notna(ma_fast) and pd.notna(ma_slow):
                # Buy: Uptrend + RSI oversold (very relaxed)
                if ma_fast > ma_slow:
                    if rsi < 50:  # Very relaxed: RSI below 50
                            return 'BUY'
                    # Also check support level if available
                    if pd.notna(support_level) and current_price <= support_level * 1.02:
                        return 'BUY'
                        
                # Sell: Downtrend + RSI overbought (very relaxed)
                elif ma_fast < ma_slow:
                    if rsi > 50:  # Very relaxed: RSI above 50
                            return 'SELL'
                    # Also check resistance level if available
                    if pd.notna(resistance_level) and current_price >= resistance_level * 0.98:
                        return 'SELL'
            
            # Fallback: Use RSI alone if MA not available
            if pd.isna(ma_fast) or pd.isna(ma_slow):
                if rsi < 45:
                    return 'BUY'
                elif rsi > 55:
                    return 'SELL'
            
            # Fallback: Use price action relative to S/R levels if available
            if pd.notna(support_level) and current_price <= support_level * 1.01:
                return 'BUY'
            if pd.notna(resistance_level) and current_price >= resistance_level * 0.99:
                        return 'SELL'
                    
        elif strategy_name == "Swing":
            # Swing Trading Strategy using custom swing highs/lows
            ma_fast = df.iloc[index]['ma_fast']
            ma_slow = df.iloc[index]['ma_slow']
            prev_ma_fast = df.iloc[index-1]['ma_fast']
            prev_ma_slow = df.iloc[index-1]['ma_slow']
            adx = df.iloc[index].get('adx', np.nan)
            plus_di = df.iloc[index].get('plus_di', np.nan)
            minus_di = df.iloc[index].get('minus_di', np.nan)
            
            # Get swing levels
            swing_high = df.iloc[index].get('swing_high', np.nan)
            swing_low = df.iloc[index].get('swing_low', np.nan)
            
            if pd.notna(ma_fast) and pd.notna(ma_slow):
                # Strong trend confirmed by ADX
                if pd.notna(adx) and adx > 25:
                    if prev_ma_fast <= prev_ma_slow and ma_fast > ma_slow:
                        if pd.notna(plus_di) and plus_di > minus_di:
                            # Additional confirmation: higher swing low
                            if pd.notna(swing_low):
                                return 'BUY'
                            return 'BUY'
                    elif prev_ma_fast >= prev_ma_slow and ma_fast < ma_slow:
                        if pd.notna(minus_di) and minus_di > plus_di:
                            # Additional confirmation: lower swing high
                            if pd.notna(swing_high):
                                return 'SELL'
                        return 'SELL'
                # Fallback to simple crossover
                elif prev_ma_fast <= prev_ma_slow and ma_fast > ma_slow:
                    return 'BUY'
                elif prev_ma_fast >= prev_ma_slow and ma_fast < ma_slow:
                    return 'SELL'
                    
        elif strategy_name == "ORB":
            # Opening Range Breakout using custom OpeningRange indicator
            ma_fast = df.iloc[index]['ma_fast']
            ma_slow = df.iloc[index]['ma_slow']
            rsi = df.iloc[index].get('rsi', 50)
            prev_price = df.iloc[index-1]['close']
            
            # Get Opening Range levels
            or_high = df.iloc[index].get('or_high', np.nan)
            or_low = df.iloc[index].get('or_low', np.nan)
            
            if pd.notna(ma_fast) and pd.notna(ma_slow):
                # Breakout above OR high with momentum
                if pd.notna(or_high) and current_price > or_high:
                    if ma_fast > ma_slow and rsi > 50:
                        return 'BUY'
                # Breakout below OR low with momentum
                elif pd.notna(or_low) and current_price < or_low:
                    if ma_fast < ma_slow and rsi < 50:
                        return 'SELL'
                # Fallback: simple momentum
                elif ma_fast > ma_slow and current_price > prev_price:
                    return 'BUY'
                elif ma_fast < ma_slow and current_price < prev_price:
                    return 'SELL'
                    
        elif strategy_name == "Scalping":
            # Scalping Strategy using MT5 fast indicators - More aggressive
            ma_fast = df.iloc[index]['ma_fast']
            ma_slow = df.iloc[index]['ma_slow']
            rsi = df.iloc[index].get('rsi', 50)
            stoch_k = df.iloc[index].get('stoch_k', np.nan)
            stoch_d = df.iloc[index].get('stoch_d', np.nan)
            
            if pd.notna(ma_fast) and pd.notna(ma_slow):
                # Buy: Uptrend + RSI not overbought (simplified for more trades)
                if ma_fast > ma_slow and rsi < 75:
                    if pd.notna(stoch_k) and pd.notna(stoch_d):
                        if stoch_k > stoch_d:  # Simplified: just check if K > D
                            return 'BUY'
                    else:
                        return 'BUY'  # Fallback if Stochastic not available
                # Sell: Downtrend + RSI not oversold (simplified for more trades)
                elif ma_fast < ma_slow and rsi > 25:
                    if pd.notna(stoch_k) and pd.notna(stoch_d):
                        if stoch_k < stoch_d:  # Simplified: just check if K < D
                            return 'SELL'
                    else:
                        return 'SELL'  # Fallback if Stochastic not available
                    
        elif strategy_name == "SupplyDemand":
            # Supply/Demand Zones using custom SupplyDemandZones indicator
            ma = df.iloc[index].get('ma', current_price)
            rsi = df.iloc[index].get('rsi', 50)
            atr = df.iloc[index].get('atr', np.nan)
            
            # Get Supply/Demand zones
            supply_upper = df.iloc[index].get('supply_upper', np.nan)
            supply_lower = df.iloc[index].get('supply_lower', np.nan)
            demand_upper = df.iloc[index].get('demand_upper', np.nan)
            demand_lower = df.iloc[index].get('demand_lower', np.nan)
            
            if pd.notna(ma) and pd.notna(rsi):
                # Buy: Price in demand zone + RSI oversold
                if pd.notna(demand_lower) and pd.notna(demand_upper):
                    if current_price >= demand_lower and current_price <= demand_upper and rsi < 40:
                        return 'BUY'
                # Fallback: Price below MA (demand zone) + RSI oversold
                elif current_price < ma * 0.995 and rsi < 40:
                    return 'BUY'
                    
                # Sell: Price in supply zone + RSI overbought
                if pd.notna(supply_lower) and pd.notna(supply_upper):
                    if current_price >= supply_lower and current_price <= supply_upper and rsi > 60:
                        return 'SELL'
                # Fallback: Price above MA (supply zone) + RSI overbought
                elif current_price > ma * 1.005 and rsi > 60:
                    return 'SELL'
                    
        elif strategy_name == "Fibonacci":
            # Fibonacci Retracement using custom AutoFibonacci indicator
            ma = df.iloc[index].get('ma', current_price)
            rsi = df.iloc[index].get('rsi', 50)
            cci = df.iloc[index].get('cci', np.nan)
            
            # Get Fibonacci levels
            fib_236 = df.iloc[index].get('fib_236', np.nan)
            fib_382 = df.iloc[index].get('fib_382', np.nan)
            fib_500 = df.iloc[index].get('fib_500', np.nan)
            fib_618 = df.iloc[index].get('fib_618', np.nan)
            
            # Primary: Use MA + RSI (simple and reliable)
            if pd.notna(ma) and pd.notna(rsi):
                # Buy: Price below MA + RSI oversold (very relaxed)
                if current_price < ma and rsi < 50:  # Very relaxed thresholds
                        return 'BUY'
                # Sell: Price above MA + RSI overbought (very relaxed)
                elif current_price > ma and rsi > 50:
                    return 'SELL'
            
            # Secondary: Check Fibonacci levels if available (very relaxed tolerance)
            fib_levels = []
            if pd.notna(fib_236):
                fib_levels.append(fib_236)
            if pd.notna(fib_382):
                fib_levels.append(fib_382)
            if pd.notna(fib_500):
                fib_levels.append(fib_500)
            if pd.notna(fib_618):
                fib_levels.append(fib_618)
            
            if len(fib_levels) > 0 and pd.notna(rsi):
                for fib_level in fib_levels:
                    # Within 2% of Fibonacci level (very relaxed)
                    if abs(current_price - fib_level) / fib_level < 0.02:
                        if rsi < 50:
                            return 'BUY'
                        elif rsi > 50:
                            return 'SELL'
            
            # Fallback: Use RSI alone if MA not available
            if pd.isna(ma) and pd.notna(rsi):
                if rsi < 45:
                    return 'BUY'
                elif rsi > 55:
                    return 'SELL'
            
            # Fallback: Use CCI if available
            if pd.notna(cci):
                if cci < -100:
                    return 'BUY'
                elif cci > 100:
                        return 'SELL'
                    
        else:
            # Default: Moving Average crossover
            ma_fast = df.iloc[index].get('ma_fast', np.nan)
            ma_slow = df.iloc[index].get('ma_slow', np.nan)
            prev_ma_fast = df.iloc[index-1].get('ma_fast', np.nan)
            prev_ma_slow = df.iloc[index-1].get('ma_slow', np.nan)
            
            if pd.notna(ma_fast) and pd.notna(ma_slow) and pd.notna(prev_ma_fast) and pd.notna(prev_ma_slow):
                if prev_ma_fast <= prev_ma_slow and ma_fast > ma_slow:
                    return 'BUY'
                elif prev_ma_fast >= prev_ma_slow and ma_fast < ma_slow:
                    return 'SELL'
                    
    except Exception as e:
        logger.error(f"Error getting signal for {strategy_name}: {e}")
        
    return 'HOLD'


# Backtest endpoints
@api_router.post("/backtest/run")
async def run_backtest(config: BacktestConfig, background_tasks: BackgroundTasks):
    """Start a backtest run"""
    # Force M15 timeframe for SMC_ICT_LIQUIDITY
    if config.timeframe != "M15":
        logger.info(f"Using M15 timeframe for {config.strategy_name}")
        config.timeframe = "M15"
    
    job_id = str(uuid.uuid4())
    
    # Try to store in database, but continue if DB not available
    try:
        job_doc = {
            "id": job_id,
            "status": "pending",
            "config": config.model_dump(),
            "created_at": datetime.now(timezone.utc).isoformat()
        }
        await db.backtest_jobs.insert_one(job_doc)
    except Exception as e:
        logger.warning(f"Could not save backtest job to DB: {e}")
    
    # Add background task to run backtest
    background_tasks.add_task(run_backtest_task, job_id, config)
    
    return {"job_id": job_id, "status": "pending", "message": "Backtest queued"}

@api_router.post("/backtest/run-sync")
async def run_backtest_sync(config: BacktestConfig):
    """Run backtest synchronously and return results immediately (no DB required)"""
    # Force M15 timeframe for SMC_ICT_LIQUIDITY
    config.timeframe = "M15"
    
    job_id = str(uuid.uuid4())
    
    # Run backtest directly
    result = await run_backtest_task(job_id, config)
    
    if result:
        # Remove MongoDB _id if present (not JSON serializable)
        if '_id' in result:
            del result['_id']
        return result
    else:
        raise HTTPException(status_code=500, detail="Backtest failed")

@api_router.post("/backtest/run-mt5")
async def run_backtest_mt5(config: BacktestConfig):
    """Run backtest using REAL MT5 data from FTMO via Bridge (synchronous)"""
    import requests
    
    bridge_url = _app_settings.bridge_url
    try:
        health = requests.get(f"{bridge_url}/health", timeout=3)
        if health.status_code != 200:
            raise HTTPException(status_code=503, detail="MT5 Bridge not responding")
    except requests.exceptions.RequestException as e:
        raise HTTPException(status_code=503, detail=f"MT5 Bridge not available: {e}")
    
    logger.info(f"🔄 MT5 Backtest SYNC: {config.symbol} {config.timeframe}")
    
    # Run directly (synchronous)
    result = await run_backtest_mt5_sync(config, bridge_url)
    
    if result:
        return result
    else:
        raise HTTPException(status_code=500, detail="MT5 Backtest failed")

async def run_backtest_mt5_sync(config: BacktestConfig, bridge_url: str):
    """Execute MT5 backtest synchronously"""
    import requests
    import traceback
    try:
        logger.info(f"📊 Starting MT5 sync backtest for {config.symbol}")
        tf_map = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 16385, "H4": 16388, "D1": 16408}
        tf = tf_map.get(config.timeframe, 15)
        
        start_date = datetime.strptime(config.start_date, "%Y-%m-%d")
        end_date = datetime.strptime(config.end_date, "%Y-%m-%d")
        days = (end_date - start_date).days
        candles_map = {"M1": 1440, "M5": 288, "M15": 96, "M30": 48, "H1": 24, "H4": 6, "D1": 1}
        count = min(days * candles_map.get(config.timeframe, 96), 50000)
        
        logger.info(f"📡 Fetching {count} candles from FTMO...")
        resp = requests.post(f"{bridge_url}/mt5/copy_rates_from_pos", 
                            json={"symbol": config.symbol, "timeframe": tf, "start_pos": 0, "count": count}, timeout=60)
        
        if resp.status_code != 200:
            raise Exception(f"Bridge error: {resp.text}")
        
        data = resp.json()
        if not data.get('success'):
            raise Exception(f"No data: {data.get('error')}")
        
        rates = data.get('rates', [])
        logger.info(f"✅ Got {len(rates)} candles from FTMO")
        
        if not rates:
            raise Exception("Empty data")
        
        df = pd.DataFrame({
            'time': pd.to_datetime([datetime.fromtimestamp(r['time']) for r in rates]),
            'open': [r['open'] for r in rates],
            'high': [r['high'] for r in rates],
            'low': [r['low'] for r in rates],
            'close': [r['close'] for r in rates],
            'volume': [r.get('tick_volume', 1) for r in rates]
        })
        
        df = df[(df['time'] >= start_date) & (df['time'] <= end_date)].reset_index(drop=True)
        logger.info(f"📈 Backtest: {len(df)} candles")
        
        if len(df) < 50:
            raise Exception(f"Not enough data: {len(df)}")
        
        df['ema20'] = df['close'].ewm(span=20).mean()
        df['ema50'] = df['close'].ewm(span=50).mean()
        df['atr'] = (df['high'] - df['low']).rolling(14).mean()
        
        capital = config.initial_capital
        position = None
        trades = []
        peak = capital
        max_dd = 0.0
        risk = config.risk_per_trade / 100.0
        indicators = {'ema20': df['ema20'].values, 'ema50': df['ema50'].values, 'atr': df['atr'].values}
        
        for i in range(50, len(df)):
            price = df.iloc[i]['close']
            sig = _get_trading_signal(config.strategy_name, df, i, indicators, symbol=config.symbol)
            
            if sig == 'BUY' and not position:
                from symbol_profiles import get_profile
                profile = get_profile(config.symbol)
                atr = df.iloc[i]['atr']
                sl_dist = atr * profile['sl_atr_mult'] if pd.notna(atr) and atr > 0 else price * 0.004
                tp_dist = atr * profile['tp_atr_mult'] if pd.notna(atr) and atr > 0 else price * 0.020
                pip = 0.0001 if 'JPY' not in config.symbol else 0.01
                lot = max(0.01, min(capital * risk / (sl_dist / pip * 10), capital / 500))
                position = {'type': 'buy', 'entry': price, 'time': df.iloc[i]['time'], 'lot': lot, 'sl': price - sl_dist, 'tp': price + tp_dist, 'risk': capital * risk, 'atr': atr, 'max_price': price}
            
            elif sig == 'SELL' and not position:
                from symbol_profiles import get_profile
                profile = get_profile(config.symbol)
                atr = df.iloc[i]['atr']
                sl_dist = atr * profile['sl_atr_mult'] if pd.notna(atr) and atr > 0 else price * 0.004
                tp_dist = atr * profile['tp_atr_mult'] if pd.notna(atr) and atr > 0 else price * 0.020
                pip = 0.0001 if 'JPY' not in config.symbol else 0.01
                lot = max(0.01, min(capital * risk / (sl_dist / pip * 10), capital / 500))
                position = {'type': 'sell', 'entry': price, 'time': df.iloc[i]['time'], 'lot': lot, 'sl': price + sl_dist, 'tp': price - tp_dist, 'risk': capital * risk, 'atr': atr, 'min_price': price}
            
            elif position:
                exit_p, exit_r = price, None
                atr = position.get('atr', df.iloc[i]['atr'])
                
                if position['type'] == 'buy':
                    # Trailing stop: si prix monte de 2 ATR, déplacer SL au breakeven + 0.5 ATR
                    if df.iloc[i]['high'] > position.get('max_price', position['entry']):
                        position['max_price'] = df.iloc[i]['high']
                        profit_move = position['max_price'] - position['entry']
                        if profit_move > atr * 2:
                            new_sl = position['entry'] + atr * 0.5  # Breakeven + profit
                            position['sl'] = max(position['sl'], new_sl)
                    
                    if df.iloc[i]['low'] <= position['sl']: exit_p, exit_r = position['sl'], 'stop_loss'
                    elif df.iloc[i]['high'] >= position['tp']: exit_p, exit_r = position['tp'], 'take_profit'
                else:
                    # Trailing stop pour SELL
                    if df.iloc[i]['low'] < position.get('min_price', position['entry']):
                        position['min_price'] = df.iloc[i]['low']
                        profit_move = position['entry'] - position['min_price']
                        if profit_move > atr * 2:
                            new_sl = position['entry'] - atr * 0.5
                            position['sl'] = min(position['sl'], new_sl)
                    
                    if df.iloc[i]['high'] >= position['sl']: exit_p, exit_r = position['sl'], 'stop_loss'
                    elif df.iloc[i]['low'] <= position['tp']: exit_p, exit_r = position['tp'], 'take_profit'
                
                if exit_r:
                    # Calcul PnL adapté au symbole
                    if 'XAU' in config.symbol or 'GOLD' in config.symbol:
                        multiplier = 100  # Gold: 1 lot = 100 oz
                    elif 'JPY' in config.symbol:
                        multiplier = 1000  # JPY pairs: pip = 0.01
                    else:
                        multiplier = 100000  # Standard forex
                    pnl = (exit_p - position['entry']) * position['lot'] * multiplier if position['type'] == 'buy' else (position['entry'] - exit_p) * position['lot'] * multiplier
                    capital += pnl
                    trades.append({'entry_time': str(position['time']), 'exit_time': str(df.iloc[i]['time']), 'entry_price': position['entry'], 'exit_price': exit_p, 'lot_size': position['lot'], 'pnl': pnl, 'return_pct': pnl / position['risk'] * 100, 'exit_reason': exit_r})
                    position = None
            
            peak = max(peak, capital)
            max_dd = max(max_dd, (peak - capital) / peak * 100 if peak > 0 else 0)
        
        wins = [t for t in trades if t['pnl'] > 0]
        losses = [t for t in trades if t['pnl'] <= 0]
        total_loss = abs(sum(t['pnl'] for t in losses)) if losses else 0.01
        pf = sum(t['pnl'] for t in wins) / total_loss if total_loss > 0 else 99.99
        
        result = {
            'id': str(uuid.uuid4()), 'strategy_name': config.strategy_name, 'symbol': config.symbol,
            'timeframe': config.timeframe, 'data_source': 'MT5_FTMO_REAL',
            'initial_capital': config.initial_capital, 'final_capital': capital,
            'total_trades': len(trades), 'winning_trades': len(wins), 'losing_trades': len(losses),
            'win_rate': len(wins) / len(trades) * 100 if trades else 0, 'profit_factor': pf,
            'max_drawdown': max_dd, 'total_return': (capital - config.initial_capital) / config.initial_capital * 100,
            'created_at': datetime.now(timezone.utc).isoformat(), 'trades': trades
        }
        
        try:
            await db.backtest_results.insert_one(result.copy())
        except:
            pass
        
        logger.info(f"✅ MT5 FTMO: {len(trades)} trades, {result['win_rate']:.1f}% WR, {result['total_return']:.2f}%")
        return result
        
    except Exception as e:
        logger.error(f"❌ MT5 Backtest error: {e}")
        logger.error(traceback.format_exc())
        raise Exception(f"Backtest failed: {str(e)}")

async def run_backtest_task_mt5_bridge(job_id: str, config: BacktestConfig, bridge_url: str):
    """Execute backtest with real MT5 data via Bridge"""
    import requests
    try:
        logger.info(f"📊 MT5 Bridge Backtest starting for {config.symbol} {config.timeframe}")
        
        # Timeframe mapping
        timeframe_map = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 16385, "H4": 16388, "D1": 16408}
        tf = timeframe_map.get(config.timeframe, 15)
        
        # Calculate candles needed
        start_date = datetime.strptime(config.start_date, "%Y-%m-%d")
        end_date = datetime.strptime(config.end_date, "%Y-%m-%d")
        days_diff = (end_date - start_date).days
        candles_map = {"M1": 1440, "M5": 288, "M15": 96, "M30": 48, "H1": 24, "H4": 6, "D1": 1}
        total_candles = min(days_diff * candles_map.get(config.timeframe, 96), 50000)
        
        # Fetch data from MT5 Bridge (POST endpoint)
        logger.info(f"📡 Fetching {total_candles} candles from MT5 Bridge...")
        response = requests.post(
            f"{bridge_url}/mt5/copy_rates_from_pos",
            json={"symbol": config.symbol, "timeframe": tf, "start_pos": 0, "count": total_candles},
            timeout=60
        )
        
        if response.status_code != 200:
            raise Exception(f"Bridge error: {response.text}")
        
        data = response.json()
        if not data.get('success'):
            raise Exception(f"Failed to get data: {data.get('error')}")
        
        rates = data.get('rates', [])
        logger.info(f"✅ Got {len(rates)} candles from FTMO")
        
        if len(rates) == 0:
            raise Exception("No data from MT5 Bridge")
        
        # Convert to DataFrame
        df = pd.DataFrame({
            'time': pd.to_datetime([datetime.fromtimestamp(r['time']) for r in rates]),
            'open': [r['open'] for r in rates],
            'high': [r['high'] for r in rates],
            'low': [r['low'] for r in rates],
            'close': [r['close'] for r in rates],
            'volume': [r.get('tick_volume', r.get('volume', 1)) for r in rates]
        })
        
        # Filter by date range
        df = df[(df['time'] >= start_date) & (df['time'] <= end_date)]
        logger.info(f"📈 Backtesting on {len(df)} candles ({df['time'].min()} to {df['time'].max()})")
        
        if len(df) < 50:
            raise Exception(f"Not enough data: {len(df)} candles")
        
        # Add indicators
        df['ema20'] = df['close'].ewm(span=20, adjust=False).mean()
        df['ema50'] = df['close'].ewm(span=50, adjust=False).mean()
        df['atr'] = (df['high'] - df['low']).rolling(14).mean()
        
        # Run backtest
        capital = config.initial_capital
        position = None
        trades = []
        equity_curve = [capital]
        peak_equity = capital
        max_drawdown = 0.0
        risk_per_trade = config.risk_per_trade / 100.0
        
        indicators = {'ema20': df['ema20'].values, 'ema50': df['ema50'].values, 'atr': df['atr'].values}
        
        for i in range(50, len(df)):
            current_price = df.iloc[i]['close']
            signal = _get_trading_signal(config.strategy_name, df, i, indicators, symbol=config.symbol)
            
            if signal == 'BUY' and position is None:
                risk_amount = capital * risk_per_trade
                pip_value = 0.0001 if 'JPY' not in config.symbol else 0.01
                pip_value_per_lot = 10.0 if 'JPY' not in config.symbol else 1.0
                atr_value = df.iloc[i]['atr']
                stop_loss_distance = atr_value * 1.2 if pd.notna(atr_value) and atr_value > 0 else current_price * 0.006
                take_profit_distance = atr_value * 3.0 if pd.notna(atr_value) and atr_value > 0 else current_price * 0.015
                stop_loss = current_price - stop_loss_distance
                take_profit = current_price + take_profit_distance
                stop_loss_pips = stop_loss_distance / pip_value
                lot_size = max(0.01, min(risk_amount / (stop_loss_pips * pip_value_per_lot), capital / 1000)) if stop_loss_pips > 0 else 0.01
                position = {'type': 'buy', 'entry_price': current_price, 'entry_time': df.iloc[i]['time'],
                           'lot_size': lot_size, 'stop_loss': stop_loss, 'take_profit': take_profit, 'risk_amount': risk_amount}
            
            elif signal == 'SELL' and position is None:
                risk_amount = capital * risk_per_trade
                pip_value = 0.0001 if 'JPY' not in config.symbol else 0.01
                pip_value_per_lot = 10.0 if 'JPY' not in config.symbol else 1.0
                atr_value = df.iloc[i]['atr']
                stop_loss_distance = atr_value * 1.2 if pd.notna(atr_value) and atr_value > 0 else current_price * 0.006
                take_profit_distance = atr_value * 3.0 if pd.notna(atr_value) and atr_value > 0 else current_price * 0.015
                stop_loss = current_price + stop_loss_distance
                take_profit = current_price - take_profit_distance
                stop_loss_pips = stop_loss_distance / pip_value
                lot_size = max(0.01, min(risk_amount / (stop_loss_pips * pip_value_per_lot), capital / 1000)) if stop_loss_pips > 0 else 0.01
                position = {'type': 'sell', 'entry_price': current_price, 'entry_time': df.iloc[i]['time'],
                           'lot_size': lot_size, 'stop_loss': stop_loss, 'take_profit': take_profit, 'risk_amount': risk_amount}
            
            elif position is not None:
                exit_price = current_price
                exit_time = df.iloc[i]['time']
                exit_reason = None
                pos_type = position.get('type', 'buy')
                
                if pos_type == 'buy':
                    if df.iloc[i]['low'] <= position['stop_loss']:
                        exit_price, exit_reason = position['stop_loss'], 'stop_loss'
                    elif df.iloc[i]['high'] >= position['take_profit']:
                        exit_price, exit_reason = position['take_profit'], 'take_profit'
                    elif signal == 'SELL':
                        exit_reason = 'signal'
                else:
                    if df.iloc[i]['high'] >= position['stop_loss']:
                        exit_price, exit_reason = position['stop_loss'], 'stop_loss'
                    elif df.iloc[i]['low'] <= position['take_profit']:
                        exit_price, exit_reason = position['take_profit'], 'take_profit'
                    elif signal == 'BUY':
                        exit_reason = 'signal'
                
                if exit_reason:
                    pnl = (exit_price - position['entry_price']) * position['lot_size'] * 100000 if pos_type == 'buy' else (position['entry_price'] - exit_price) * position['lot_size'] * 100000
                    capital += pnl
                    trades.append({
                        'entry_time': position['entry_time'].isoformat() if hasattr(position['entry_time'], 'isoformat') else str(position['entry_time']),
                        'exit_time': exit_time.isoformat() if hasattr(exit_time, 'isoformat') else str(exit_time),
                        'entry_price': position['entry_price'], 'exit_price': exit_price, 'lot_size': position['lot_size'],
                        'pnl': pnl, 'return_pct': (pnl / position['risk_amount']) * 100 if position['risk_amount'] > 0 else 0, 'exit_reason': exit_reason
                    })
                    position = None
            
            equity_curve.append(capital)
            peak_equity = max(peak_equity, capital)
            max_drawdown = max(max_drawdown, (peak_equity - capital) / peak_equity * 100 if peak_equity > 0 else 0)
        
        # Stats
        winning_trades = [t for t in trades if t['pnl'] > 0]
        losing_trades = [t for t in trades if t['pnl'] <= 0]
        total_profit = sum(t['pnl'] for t in winning_trades)
        total_loss = abs(sum(t['pnl'] for t in losing_trades))
        profit_factor = total_profit / total_loss if total_loss > 0 else float('inf') if total_profit > 0 else 1.0
        
        result = {
            'id': str(uuid.uuid4()), 'job_id': job_id, 'strategy_name': config.strategy_name,
            'symbol': config.symbol, 'timeframe': config.timeframe, 'data_source': 'MT5_FTMO_REAL',
            'initial_capital': config.initial_capital, 'final_capital': capital, 'total_trades': len(trades),
            'winning_trades': len(winning_trades), 'losing_trades': len(losing_trades),
            'win_rate': (len(winning_trades) / len(trades) * 100) if trades else 0,
            'profit_factor': profit_factor, 'max_drawdown': max_drawdown, 'sharpe_ratio': 0,
            'total_return': (capital - config.initial_capital) / config.initial_capital * 100,
            'created_at': datetime.now(timezone.utc).isoformat(), 'trades': trades
        }
        
        try:
            await db.backtest_results.insert_one(result.copy())
        except:
            pass
        
        logger.info(f"✅ MT5 FTMO Backtest: {len(trades)} trades, {result['win_rate']:.1f}% WR, {result['total_return']:.2f}% return")
        return result
        
    except Exception as e:
        logger.error(f"❌ MT5 Bridge Backtest error: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return None

async def run_backtest_task_mt5(job_id: str, config: BacktestConfig, mt5_module):
    """Execute backtest with real MT5 data (legacy)"""
    try:
        # Update job status
        try:
            await db.backtest_jobs.update_one(
                {"id": job_id},
                {"$set": {"status": "running", "started_at": datetime.now(timezone.utc).isoformat(), "data_source": "MT5_FTMO"}}
            )
        except:
            pass
        
        # Timeframe mapping for MT5 bridge
        timeframe_map = {
            "M1": 1, "M5": 5, "M15": 15, "M30": 30,
            "H1": 16385, "H4": 16388, "D1": 16408
        }
        timeframe = timeframe_map.get(config.timeframe, 15)
        
        # Parse dates
        start_date = datetime.strptime(config.start_date, "%Y-%m-%d")
        end_date = datetime.strptime(config.end_date, "%Y-%m-%d")
        days_diff = (end_date - start_date).days
        
        # Calculate candles needed
        candles_map = {"M1": 1440, "M5": 288, "M15": 96, "M30": 48, "H1": 24, "H4": 6, "D1": 1}
        total_candles = days_diff * candles_map.get(config.timeframe, 96)
        total_candles = min(total_candles, 50000)  # Limit to avoid memory issues
        
        logger.info(f"📊 Fetching {total_candles} candles from MT5 for {config.symbol} {config.timeframe}")
        
        # Fetch data from MT5
        is_bridge = _is_bridge_module(mt5_module)
        
        if is_bridge:
            rates_result = mt5_module.copy_rates_from_pos(config.symbol, timeframe, 0, total_candles)
            if rates_result and rates_result.get('success'):
                rates = rates_result.get('rates', [])
            else:
                raise Exception(f"Failed to get MT5 data: {rates_result}")
        else:
            import MetaTrader5 as mt5_real
            rates_raw = mt5_real.copy_rates_from_pos(config.symbol, timeframe, 0, total_candles)
            if rates_raw is None:
                raise Exception("No data from MT5")
            rates = [{'time': r[0], 'open': r[1], 'high': r[2], 'low': r[3], 'close': r[4], 'tick_volume': r[5]} for r in rates_raw]
        
        if not rates or len(rates) == 0:
            raise Exception("No MT5 data available")
        
        logger.info(f"✅ Got {len(rates)} candles from MT5 FTMO")
        
        # Convert to DataFrame
        df = pd.DataFrame({
            'time': pd.to_datetime([datetime.fromtimestamp(r['time']) for r in rates]),
            'open': [r['open'] for r in rates],
            'high': [r['high'] for r in rates],
            'low': [r['low'] for r in rates],
            'close': [r['close'] for r in rates],
            'volume': [r.get('tick_volume', r.get('volume', 1)) for r in rates]
        })
        
        # Filter by date range
        df = df[(df['time'] >= start_date) & (df['time'] <= end_date)]
        
        if len(df) == 0:
            raise Exception("No data in date range")
        
        logger.info(f"📈 Backtesting on {len(df)} candles from {df['time'].min()} to {df['time'].max()}")
        
        # Calculate indicators
        indicators = mt5_indicators.get_strategy_indicators(config.strategy_name, config.symbol, timeframe, mt5_mock)
        
        # Add indicators to df
        for key, value in indicators.items():
            if value is not None and len(value) > 0:
                if len(value) > len(df):
                    value = value[-len(df):]
                elif len(value) < len(df):
                    pad_length = len(df) - len(value)
                    value = np.concatenate([np.full(pad_length, np.nan), value])
                df[key] = value
            else:
                df[key] = np.nan
        
        # Run backtest logic (same as regular backtest)
        capital = config.initial_capital
        position = None
        trades = []
        equity_curve = [capital]
        peak_equity = capital
        max_drawdown = 0.0
        risk_per_trade = config.risk_per_trade / 100.0
        min_period = 50
        
        for i in range(min_period, len(df)):
            current_price = df.iloc[i]['close']
            
            signal = _get_trading_signal(config.strategy_name, df, i, indicators, symbol=config.symbol)
            
            if signal == 'BUY' and position is None:
                risk_amount = capital * risk_per_trade
                pip_value = 0.0001 if 'JPY' not in config.symbol else 0.01
                pip_value_per_lot = 10.0 if 'JPY' not in config.symbol else 1.0
                
                atr_value = df.iloc[i].get('atr', np.nan)
                if pd.notna(atr_value) and atr_value > 0:
                    stop_loss_distance = atr_value * 1.2
                    take_profit_distance = atr_value * 3.0
                else:
                    stop_loss_distance = current_price * 0.006
                    take_profit_distance = current_price * 0.015
                
                stop_loss = current_price - stop_loss_distance
                take_profit = current_price + take_profit_distance
                stop_loss_pips = stop_loss_distance / pip_value
                lot_size = max(0.01, min(risk_amount / (stop_loss_pips * pip_value_per_lot), capital / 1000)) if stop_loss_pips > 0 else 0.01
                
                position = {
                    'type': 'buy', 'entry_price': current_price, 'entry_time': df.iloc[i]['time'],
                    'lot_size': lot_size, 'stop_loss': stop_loss, 'take_profit': take_profit, 'risk_amount': risk_amount
                }
            
            elif signal == 'SELL' and position is None:
                risk_amount = capital * risk_per_trade
                pip_value = 0.0001 if 'JPY' not in config.symbol else 0.01
                pip_value_per_lot = 10.0 if 'JPY' not in config.symbol else 1.0
                
                atr_value = df.iloc[i].get('atr', np.nan)
                if pd.notna(atr_value) and atr_value > 0:
                    stop_loss_distance = atr_value * 1.2
                    take_profit_distance = atr_value * 3.0
                else:
                    stop_loss_distance = current_price * 0.006
                    take_profit_distance = current_price * 0.015
                
                stop_loss = current_price + stop_loss_distance
                take_profit = current_price - take_profit_distance
                stop_loss_pips = stop_loss_distance / pip_value
                lot_size = max(0.01, min(risk_amount / (stop_loss_pips * pip_value_per_lot), capital / 1000)) if stop_loss_pips > 0 else 0.01
                
                position = {
                    'type': 'sell', 'entry_price': current_price, 'entry_time': df.iloc[i]['time'],
                    'lot_size': lot_size, 'stop_loss': stop_loss, 'take_profit': take_profit, 'risk_amount': risk_amount
                }
            
            elif position is not None:
                exit_price = current_price
                exit_time = df.iloc[i]['time']
                exit_reason = None
                pos_type = position.get('type', 'buy')
                
                if pos_type == 'buy':
                    if df.iloc[i]['low'] <= position['stop_loss']:
                        exit_price = position['stop_loss']
                        exit_reason = 'stop_loss'
                    elif df.iloc[i]['high'] >= position['take_profit']:
                        exit_price = position['take_profit']
                        exit_reason = 'take_profit'
                    elif signal == 'SELL':
                        exit_reason = 'signal'
                else:
                    if df.iloc[i]['high'] >= position['stop_loss']:
                        exit_price = position['stop_loss']
                        exit_reason = 'stop_loss'
                    elif df.iloc[i]['low'] <= position['take_profit']:
                        exit_price = position['take_profit']
                        exit_reason = 'take_profit'
                    elif signal == 'BUY':
                        exit_reason = 'signal'
                
                if exit_reason:
                    if pos_type == 'buy':
                        pnl = (exit_price - position['entry_price']) * position['lot_size'] * 100000
                    else:
                        pnl = (position['entry_price'] - exit_price) * position['lot_size'] * 100000
                    
                    capital += pnl
                    
                    trades.append({
                        'entry_time': position['entry_time'].isoformat() if hasattr(position['entry_time'], 'isoformat') else str(position['entry_time']),
                        'exit_time': exit_time.isoformat() if hasattr(exit_time, 'isoformat') else str(exit_time),
                        'entry_price': position['entry_price'],
                        'exit_price': exit_price,
                        'lot_size': position['lot_size'],
                        'pnl': pnl,
                        'return_pct': (pnl / position['risk_amount']) * 100 if position['risk_amount'] > 0 else 0,
                        'exit_reason': exit_reason
                    })
                    
                    position = None
            
            equity_curve.append(capital)
            peak_equity = max(peak_equity, capital)
            drawdown = (peak_equity - capital) / peak_equity * 100 if peak_equity > 0 else 0
            max_drawdown = max(max_drawdown, drawdown)
        
        # Calculate stats
        winning_trades = [t for t in trades if t['pnl'] > 0]
        losing_trades = [t for t in trades if t['pnl'] <= 0]
        
        total_profit = sum(t['pnl'] for t in winning_trades)
        total_loss = abs(sum(t['pnl'] for t in losing_trades))
        profit_factor = total_profit / total_loss if total_loss > 0 else float('inf') if total_profit > 0 else 1.0
        
        returns = np.diff(equity_curve) / np.array(equity_curve[:-1]) if len(equity_curve) > 1 else [0]
        sharpe = (np.mean(returns) / np.std(returns) * np.sqrt(252)) if np.std(returns) > 0 else 0
        
        result = {
            'id': str(uuid.uuid4()),
            'job_id': job_id,
            'strategy_name': config.strategy_name,
            'symbol': config.symbol,
            'timeframe': config.timeframe,
            'data_source': 'MT5_FTMO',
            'initial_capital': config.initial_capital,
            'final_capital': capital,
            'total_trades': len(trades),
            'winning_trades': len(winning_trades),
            'losing_trades': len(losing_trades),
            'win_rate': (len(winning_trades) / len(trades) * 100) if trades else 0,
            'profit_factor': profit_factor,
            'max_drawdown': max_drawdown,
            'sharpe_ratio': sharpe,
            'total_return': (capital - config.initial_capital) / config.initial_capital * 100,
            'created_at': datetime.now(timezone.utc).isoformat(),
            'trades': trades
        }
        
        # Save to DB
        try:
            await db.backtest_results.insert_one(result.copy())
        except:
            pass
        
        logger.info(f"✅ MT5 Backtest completed: {len(trades)} trades, {result['win_rate']:.1f}% WR, {result['total_return']:.2f}% return")
        
        return result
        
    except Exception as e:
        logger.error(f"❌ MT5 Backtest error: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return None

@api_router.get("/backtest/results")
async def get_backtest_results(limit: int = 20):
    """Get recent backtest results"""
    results = await db.backtest_results.find({}, {"_id": 0}).sort("created_at", -1).to_list(limit)
    
    for result in results:
        if isinstance(result.get('created_at'), str):
            result['created_at'] = datetime.fromisoformat(result['created_at'])
    
    return results

@api_router.get("/backtest/result/{result_id}")
async def get_backtest_result(result_id: str):
    """Get specific backtest result"""
    result = await db.backtest_results.find_one({"id": result_id}, {"_id": 0})
    
    if not result:
        raise HTTPException(status_code=404, detail="Backtest result not found")
    
    if isinstance(result.get('created_at'), str):
        result['created_at'] = datetime.fromisoformat(result['created_at'])
    
    return result

@api_router.post("/backtest/walk-forward")
async def run_backtest_walk_forward(config: BacktestConfig):
    """
    Run Walk-Forward Backtest with FTMO_SMC_ICT_BEST
    
    Identical to live trading: H4→M15→M5 MTF analysis
    No look-ahead bias, rigorous Walk-Forward approach
    """
    try:
        logger.info(f"📥 Walk-Forward request received: {config.model_dump()}")
        
        from backtest_walk_forward import BacktestWalkForward
        
        # Normaliser symbole
        symbol = config.symbol.replace('.cash', '')
        
        # Créer et exécuter backtest
        logger.info(f"🚀 Starting Walk-Forward Backtest: {symbol} ({config.start_date} to {config.end_date})")
        
        bt = BacktestWalkForward(
            symbol=symbol,
            start_date=config.start_date,
            end_date=config.end_date,
            initial_capital=config.initial_capital
        )
        
        results = bt.run()
        
        # Sauvegarder dans DB
        if 'error' not in results:
            result_db = {
                'id': str(uuid.uuid4()),
                'job_id': str(uuid.uuid4()),
                'strategy_name': 'SMC_ICT_BEST',
                'symbol': config.symbol,
                'timeframe': 'M15',
                'data_source': 'WALK_FORWARD_MTF',
                'initial_capital': results['initial_capital'],
                'final_capital': results['final_capital'],
                'total_trades': results['total_trades'],
                'winning_trades': results['winning_trades'],
                'losing_trades': results['losing_trades'],
                'win_rate': results['win_rate_pct'],
                'profit_factor': results['profit_factor'],
                'max_drawdown': results['max_drawdown_pct'],
                'total_return': results['total_return_pct'],
                'sharpe_ratio': 0,
                'created_at': datetime.now(timezone.utc).isoformat(),
                'trades': results['trades'],
                'signal_logs': results.get('signal_logs', []),
                'equity_curve': results.get('equity_curve', [])
            }
            
            try:
                await db.backtest_results.insert_one(result_db.copy())
                logger.info(f"✅ Walk-Forward result saved to DB")
            except Exception as e:
                logger.warning(f"Could not save to DB: {e}")
            
            return {
                'success': True,
                'result': result_db
            }
        else:
            return {
                'success': False,
                'error': results.get('error', 'Unknown error')
            }
            
    except Exception as e:
        logger.error(f"❌ Walk-Forward Backtest error: {e}")
        import traceback
        logger.error(traceback.format_exc())
        raise HTTPException(status_code=500, detail=str(e))

# Live trading endpoints
@api_router.get("/live/status")
async def get_live_trading_status():
    """Get current live trading status"""
    status = await db.live_status.find_one({}, {"_id": 0}, sort=[("updated_at", -1)])
    
    # Check MT5 connection status
    mt5_connected = False
    account_info = None
    
    try:
        # Try to use real MT5 if available
        USE_REAL_MT5 = os.getenv('USE_REAL_MT5', 'false').lower() == 'true'
        if USE_REAL_MT5:
            try:
                import MetaTrader5 as mt5
                if mt5.initialize():
                    account_info = mt5.account_info()
                    if account_info:
                        mt5_connected = True
            except:
                pass
        
        # Fallback to mock - check both state and database
        if not mt5_connected:
            # First check mock state
            mt5_connected = mt5_mock._state.connected
            if mt5_connected:
                account_info = mt5_mock._state.account_info
            else:
                # If not in state, check database status
                db_status = await db.live_status.find_one({}, {"_id": 0})
                if db_status and db_status.get("mt5_connected", False):
                    mt5_connected = True
                    account_info = {
                        "balance": db_status.get("account_balance", 10000.0),
                        "server": db_status.get("server", _app_settings.mt5_server or "FTMO-Server"),
                        "account": db_status.get("account", int((_app_settings.mt5_login or "0") or "0")),
                        "profit": db_status.get("total_pnl", 0.0)
                    }
    except Exception as e:
        logger.error(f"Error checking MT5 connection: {e}")
    
    # Get enabled pairs
    pairs_config = await db.live_pairs.find_one({}, {"_id": 0})
    enabled_pairs = pairs_config.get("enabled_pairs", ["EURUSD"]) if pairs_config else ["EURUSD"]
    
    if not status:
        return {
            "is_running": False,
            "mt5_connected": mt5_connected,
            "active_strategies": [],
            "active_pairs": enabled_pairs,
            "account_balance": account_info.get("balance", 0.0) if account_info else 0.0,
            "open_positions": 0,
            "total_pnl": account_info.get("profit", 0.0) if account_info else 0.0,
            "server": account_info.get("server", "Not connected") if account_info else "Not connected"
        }
    
    # Ensure active_pairs is always in status
    if "active_pairs" not in status:
        status["active_pairs"] = enabled_pairs
    
    # Update connection status
    status['mt5_connected'] = mt5_connected
    if account_info:
        # account_info is an AccountInfo object, not a dict
        status['account_balance'] = getattr(account_info, 'balance', status.get('account_balance', 0.0))
        status['total_pnl'] = getattr(account_info, 'profit', status.get('total_pnl', 0.0))
        status['server'] = getattr(account_info, 'server', status.get('server', "Not connected"))
    
    if isinstance(status.get('updated_at'), str):
        status['updated_at'] = datetime.fromisoformat(status['updated_at'])
    
    # Add monitoring info
    if status.get('is_running'):
        status['monitoring_active'] = True
        status['last_check'] = status.get('last_check', status.get('updated_at'))
        status['signals_checked'] = status.get('signals_checked', False)
    else:
        status['monitoring_active'] = False
    
    return status

# Live trading state
live_trading_active = False
live_trading_task = None

# Global MT5 connection state
_mt5_credentials = {
    "account": None,
    "password": None,
    "server": None,
    "connected": False,
    "last_connection_attempt": None
}

async def load_mt5_credentials_from_db():
    """Load MT5 credentials from database on startup for persistent connection"""
    global _mt5_credentials
    try:
        settings = await db.settings.find_one({}, {"_id": 0})
        
        # Check if credentials exist in database
        has_db_credentials = (settings and 
                             settings.get("mt5_account") and 
                             settings.get("mt5_password"))
        
        # If no credentials in database, try to load from environment variables
        if not has_db_credentials:
            env_login = _app_settings.mt5_login
            env_password = _app_settings.mt5_password
            env_server = _app_settings.mt5_server
            
            if env_login and env_password and env_server:
                logger.info("=" * 80)
                logger.info("🔄 MT5 CREDENTIALS FOUND IN ENVIRONMENT VARIABLES")
                logger.info(f"   Account: {env_login}")
                logger.info(f"   Server: {env_server}")
                logger.info("   Saving to database...")
                logger.info("=" * 80)
                
                # Save to database
                await db.settings.update_one(
                    {},
                    {"$set": {
                        "mt5_account": env_login,
                        "mt5_password": env_password,
                        "mt5_server": env_server
                    }},
                    upsert=True
                )
                
                # Reload settings from database
                settings = await db.settings.find_one({}, {"_id": 0})
                has_db_credentials = True
                logger.info("✅ MT5 credentials saved to database from environment variables")
            else:
                logger.info("ℹ️ No MT5 credentials found in database or environment variables")
        
        if has_db_credentials:
            _mt5_credentials['account'] = str(settings.get("mt5_account"))
            _mt5_credentials['password'] = settings.get("mt5_password")
            _mt5_credentials['server'] = settings.get("mt5_server")
            logger.info("=" * 80)
            logger.info("🔄 MT5 CREDENTIALS LOADED FROM DATABASE")
            logger.info(f"   Account: {_mt5_credentials['account']}")
            logger.info(f"   Server: {_mt5_credentials['server']}")
            logger.info("   Attempting auto-connection...")
            logger.info("=" * 80)
            
            # Force auto-connect on startup
            mt5, is_real, error = get_mt5_connection(force_reconnect=True)
            if is_real:
                logger.info("✅ MT5 auto-connected successfully on startup!")
                # Update live status
                # Check if using bridge or direct MT5
                is_bridge = _is_bridge_module(mt5)
                if is_bridge:
                    account_info_dict = mt5.get_account_info()
                    if account_info_dict and account_info_dict.get("success"):
                        await db.live_status.update_one(
                            {},
                            {"$set": {
                                "mt5_connected": True,
                                "account_balance": float(account_info_dict.get("balance", 0)),
                                "server": account_info_dict.get("server", ""),
                                "account": account_info_dict.get("login", ""),
                                "updated_at": datetime.now(timezone.utc).isoformat()
                            }},
                            upsert=True
                        )
                else:
                    account_info = mt5.account_info()
                    if account_info:
                        await db.live_status.update_one(
                            {},
                            {"$set": {
                                "mt5_connected": True,
                                "account_balance": float(account_info.balance),
                                "server": account_info.server,
                                "account": account_info.login,
                                "updated_at": datetime.now(timezone.utc).isoformat()
                            }},
                            upsert=True
                        )
            else:
                logger.warning(f"⚠️ MT5 auto-connection failed: {error}")
    except Exception as e:
        logger.error(f"❌ Error loading MT5 credentials from database: {e}")

@app.on_event("startup")
async def startup_event():
    """Load MT5 credentials on app startup"""
    logger.info("🚀 Application starting up...")
    await load_mt5_credentials_from_db()
    
    # 🔧 CREATE DATABASE INDEXES for signal_logs (prevent duplicates, optimize queries)
    try:
        await db.signal_logs.create_index([
            ("timestamp_minute", 1),
            ("symbol", 1),
            ("signal", 1),
            ("strategy_name", 1),
            ("timeframe", 1)
        ], unique=True, name="unique_signal_per_minute")
        logger.info("✅ Database index created for signal_logs")
    except Exception as e:
        logger.debug(f"Index already exists or error creating index: {e}")
    
    # 🔧 AUTO-CONFIG: Activer toutes les paires de trading au démarrage
    DEFAULT_PAIRS = ['EURUSD', 'GBPUSD', 'USDJPY', 'GBPJPY', 'EURJPY', 'XAUUSD', 'XAGUSD', 'US100.cash', 'US500.cash']
    try:
        await db.live_status.update_one({}, {'$set': {'enabled_pairs': DEFAULT_PAIRS}}, upsert=True)
        await db.live_pairs.update_one({}, {'$set': {'enabled_pairs': DEFAULT_PAIRS}}, upsert=True)
        logger.info(f"✅ Paires activées: {DEFAULT_PAIRS}")
    except Exception as e:
        logger.error(f"❌ Erreur activation paires: {e}")
    
    # 🔧 AUTO-CONFIG: Activer les symboles dans MT5
    try:
        mt5_module, is_real, _ = get_mt5_connection()
        if mt5_module and is_real:
            for symbol in DEFAULT_PAIRS:
                mt5_module.symbol_select(symbol, True)
            logger.info("✅ Symboles MT5 activés dans Market Watch")
    except Exception as e:
        logger.error(f"❌ Erreur activation symboles MT5: {e}")
    
    global position_sync_service
    if position_sync_service is None:
        position_sync_service = PositionSyncService(
            db=db,
            get_mt5_connection_cb=get_mt5_connection,
            is_bridge_module_cb=_is_bridge_module,
            interval_seconds=POSITION_SYNC_INTERVAL,
        )
    
    try:
        await position_sync_service.start()
    except Exception as exc:
        logger.error(f"❌ Failed to start PositionSyncService: {exc}")
    
    # 🔧 AUTO-START: Activer la stratégie SMC_ICT_LIQUIDITY par défaut
    try:
        await db.live_strategies.update_one({}, {'$set': {'enabled_strategies.SMC_ICT_LIQUIDITY': True}}, upsert=True)
        logger.info("✅ Stratégie SMC_ICT_LIQUIDITY activée")
    except Exception as e:
        logger.error(f"❌ Erreur activation stratégie: {e}")
    
    # 🔧 AUTO-START: Démarrer le live trading automatiquement
    global live_trading_active, live_trading_task
    try:
        live_trading_active = True
        live_trading_task = asyncio.create_task(live_trading_loop())
        await db.live_status.update_one({}, {'$set': {
            'is_running': True,
            'started_at': datetime.now(timezone.utc).isoformat()
        }}, upsert=True)
        logger.info("✅ Live trading DÉMARRÉ automatiquement")
    except Exception as e:
        logger.error(f"❌ Erreur démarrage live trading: {e}")
    
    logger.info("✅ Startup complete")

def get_mt5_connection(force_reconnect=False):
    """
    Get or establish MT5 connection using stored credentials
    Priority: Bridge > Direct MT5 > Mock
    Returns (mt5_module, is_real, error_message)
    """
    global _mt5_credentials
    
    logger.info("=" * 80)
    logger.info("🔍 GET_MT5_CONNECTION CALLED")
    logger.info(f"   Credentials stored: account={_mt5_credentials['account']}, server={_mt5_credentials['server']}")
    logger.info(f"   Force reconnect: {force_reconnect}")
    logger.info(f"   Bridge available: {MT5_BRIDGE_AVAILABLE}")
    logger.info("=" * 80)
    
    # PRIORITY 1: Try MT5 Bridge if available (even without credentials in global state)
    # The bridge service auto-connects on startup, so it might already be connected
    if MT5_BRIDGE_AVAILABLE and bridge_client:
        logger.info("🌉 Checking MT5 Bridge Service...")
        try:
            if bridge_client.is_available():
                # Check if bridge is already connected (auto-connected on startup)
                bridge_info = bridge_client.get_account_info()
                if bridge_info and bridge_info.get("success"):
                    logger.info("=" * 80)
                    logger.info("✅✅✅ USING MT5 BRIDGE SERVICE (AUTO-CONNECTED) ✅✅✅")
                    logger.info(f"   Account: {bridge_info.get('login')}")
                    logger.info(f"   Balance: {bridge_info.get('balance')}")
                    logger.info("   Bridge provides REAL MT5 connection")
                    logger.info("=" * 80)
                    return (bridge_client, True, None)
                else:
                    logger.info("🌉 Bridge available but not connected, will try to connect if credentials available...")
            else:
                logger.warning("⚠️ Bridge service not available")
        except Exception as e:
            logger.warning(f"⚠️ Bridge check error: {e}")
    
    # Check if we have credentials
    if not _mt5_credentials['account'] or not _mt5_credentials['server']:
        logger.warning("⚠️ No MT5 credentials stored, using mock")
        logger.info("   💡 Use /api/mt5/connect endpoint to store credentials")
        return (mt5_mock, False, "No credentials stored")
    
    # PRIORITY 1 (continued): Try MT5 Bridge if available with credentials
    if MT5_BRIDGE_AVAILABLE and bridge_client:
        logger.info("🌉 Attempting to use MT5 Bridge Service...")
        try:
            # First check if bridge service is available
            if not bridge_client.is_available():
                logger.warning("⚠️ Bridge service not available, falling back to direct MT5...")
            else:
                # Check if bridge is connected
                bridge_info = bridge_client.get_account_info()
                if bridge_info and bridge_info.get("success"):
                    logger.info("=" * 80)
                    logger.info("✅✅✅ USING MT5 BRIDGE SERVICE ✅✅✅")
                    logger.info(f"   Account: {bridge_info.get('login')}")
                    logger.info(f"   Balance: {bridge_info.get('balance')}")
                    logger.info("   Bridge provides REAL MT5 connection")
                    logger.info("=" * 80)
                    # Return bridge_client as "mt5_module" - it has compatible methods
                    return (bridge_client, True, None)
                else:
                    # Bridge is available but not connected - try to connect
                    logger.info("🌉 Bridge available but not connected, attempting to connect...")
                    # Load settings from database if needed
                    try:
                        from motor.motor_asyncio import AsyncIOMotorClient
                        import asyncio
                        # Try to get settings synchronously if possible
                        # For async, we'll need to handle this differently
                        connect_account = _mt5_credentials.get('account')
                        connect_password = _mt5_credentials.get('password')
                        connect_server = _mt5_credentials.get('server')
                        
                        # If no credentials in global state, bridge should already be connected
                        # since it auto-connects on startup
                        if not connect_account:
                            logger.info("🌉 No credentials in global state, checking if bridge auto-connected...")
                            # Bridge might already be connected from startup
                            bridge_info_retry = bridge_client.get_account_info()
                            if bridge_info_retry and bridge_info_retry.get("success"):
                                logger.info("✅✅✅ BRIDGE AUTO-CONNECTED ✅✅✅")
                                return (bridge_client, True, None)
                        
                        if connect_account and connect_password and connect_server:
                            logger.info(f"🔌 Connecting to bridge with account {connect_account}...")
                            result = bridge_client.connect(int(connect_account), connect_password, connect_server)
                            if result and result.get("success"):
                                logger.info("✅✅✅ CONNECTED TO MT5 VIA BRIDGE ✅✅✅")
                                return (bridge_client, True, None)
                            else:
                                logger.warning(f"⚠️ Bridge connection failed: {result.get('error') if result else 'Unknown error'}")
                        else:
                            logger.warning("⚠️ No credentials available to connect to bridge")
                            logger.warning("   Bridge service is running but needs credentials to connect")
                            # Try one more time - bridge might be auto-connected
                            bridge_info_final = bridge_client.get_account_info()
                            if bridge_info_final and bridge_info_final.get("success"):
                                logger.info("✅✅✅ BRIDGE WAS ALREADY CONNECTED ✅✅✅")
                                return (bridge_client, True, None)
                    except Exception as connect_error:
                        logger.warning(f"⚠️ Error during bridge connection attempt: {connect_error}")
        except Exception as e:
            logger.warning(f"⚠️ Bridge error: {e}, falling back to direct MT5...")
            import traceback
            logger.debug(traceback.format_exc())
    
    # PRIORITY 2: Try to import and use direct MT5
    try:
        import MetaTrader5 as mt5_real
    except ImportError:
        logger.warning("⚠️ MetaTrader5 module not available, using mock")
        return (mt5_mock, False, "MetaTrader5 module not available")
    
    # Check if already connected
    if not force_reconnect:
        try:
            if mt5_real.terminal_info() is not None:
                account_info = mt5_real.account_info()
                if account_info is not None:
                    if account_info.login == int(_mt5_credentials['account']):
                        logger.info(f"✅ MT5 already connected to account {account_info.login}")
                        return (mt5_real, True, None)
                    else:
                        logger.warning(f"⚠️ MT5 connected to different account ({account_info.login} vs {_mt5_credentials['account']})")
        except Exception as e:
            logger.warning(f"⚠️ Error checking MT5 connection: {e}")
    
    # Need to connect/reconnect
    logger.info("🔌 Attempting to connect to MT5...")
    logger.info(f"   Account: {_mt5_credentials['account']}")
    logger.info(f"   Server: {_mt5_credentials['server']}")
    logger.info(f"   Password: {'***' if _mt5_credentials['password'] else 'NOT SET'}")
    
    if not _mt5_credentials['password']:
        logger.error("❌ Password not stored! Cannot connect to real MT5")
        logger.error("   💡 Use /api/mt5/connect endpoint with password to connect")
        return (mt5_mock, False, "Password not stored")
    
    try:
        # Initialize with login/password/server directly (like MarketDataFetcher)
        # This is the recommended way according to MT5 documentation
        logger.info(f"🔌 Initializing MT5 with credentials...")
        logger.info(f"   Account: {_mt5_credentials['account']}")
        logger.info(f"   Server: {_mt5_credentials['server']}")
        
        if not mt5_real.initialize(login=int(_mt5_credentials['account']), 
                                   password=_mt5_credentials['password'], 
                                   server=_mt5_credentials['server']):
            error = mt5_real.last_error()
            logger.error(f"❌ MT5 initialization failed: {error}")
            return (mt5_mock, False, f"MT5 initialization failed: {error}")
        
        logger.info("✅ MT5 initialized and logged in successfully")
        
        # Verify connection
        account_info = mt5_real.account_info()
        if account_info is None:
            mt5_real.shutdown()
            logger.error("❌ MT5 login succeeded but account_info is None")
            return (mt5_mock, False, "Account info not available")
        
        logger.info("=" * 80)
        logger.info("✅✅✅ MT5 CONNECTED SUCCESSFULLY ✅✅✅")
        logger.info(f"   Account: {account_info.login}")
        logger.info(f"   Server: {account_info.server}")
        logger.info(f"   Balance: {account_info.balance}")
        logger.info(f"   Equity: {account_info.equity}")
        logger.info(f"   Margin Free: {account_info.margin_free}")
        logger.info(f"   Trade Allowed: {getattr(account_info, 'trade_allowed', 'Unknown')}")
        logger.info("=" * 80)
        
        _mt5_credentials['connected'] = True
        _mt5_credentials['last_connection_attempt'] = datetime.now(timezone.utc).isoformat()
        
        return (mt5_real, True, None)
        
    except Exception as e:
        logger.error(f"❌ Exception during MT5 connection: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return (mt5_mock, False, str(e))

def execute_mt5_order(mt5_module, symbol: str, signal: str, volume: float, 
                     entry_price: Optional[float] = None, stop_loss: Optional[float] = None, 
                     take_profit: Optional[float] = None, strategy_name: str = ""):
    """
    Execute an MT5 order using the proven approach from position_manager.py
    This function works with real MT5, MT5 Bridge, and mock MT5
    
    Args:
        mt5_module: The MT5 module (real MT5, bridge client, or mock)
        symbol: Trading symbol (e.g., "EURUSD")
        signal: 'BUY' or 'SELL'
        volume: Position size in lots
        entry_price: Entry price (None or 0 for market order)
        stop_loss: Stop loss price (optional)
        take_profit: Take profit price (optional)
        strategy_name: Strategy name for comment
        
    Returns:
        Dict with order result or None if failed
    """
    if signal not in ['BUY', 'SELL']:
        logger.error(f"Invalid signal: {signal}")
        return None
    
    try:
        # Check if using bridge
        is_bridge = _is_bridge_module(mt5_module)
        is_real = (mt5_module != mt5_mock) and not is_bridge
        
        # If using bridge, use its simplified interface
        if is_bridge:
            logger.info(f"🌉 Executing order via MT5 Bridge: {signal} {symbol} {volume}")
            result = mt5_module.order_send(
                symbol=symbol,
                signal=signal,
                volume=volume,
                entry_price=entry_price,
                stop_loss=stop_loss,
                take_profit=take_profit,
                strategy_name=strategy_name
            )
            
            if result and result.get("success"):
                logger.info(f"✅ Bridge order successful: {result}")
                return {
                    "success": True,
                    "order": result.get("order", 0),
                    "comment": result.get("comment", "Bridge order executed")
                }
            else:
                logger.error(f"❌ Bridge order failed: {result.get('error') if result else 'No result'}")
                return None
        
        if is_real:
            # Real MT5 execution (based on position_manager.py)
            order_type_map = {
                'BUY': mt5_module.ORDER_TYPE_BUY,
                'SELL': mt5_module.ORDER_TYPE_SELL
            }
            
            # Enable symbol for trading (required by MT5)
            if not mt5_module.symbol_select(symbol, True):
                logger.error(f"Failed to enable symbol {symbol} for trading")
                error = mt5_module.last_error()
                logger.error(f"MT5 Error: {error}")
                return None
            
            # Get symbol info
            symbol_info = mt5_module.symbol_info(symbol)
            if symbol_info is None:
                logger.error(f"Symbol {symbol} not found")
                return None
            
            # Get current tick for market price
            tick = _get_tick_data(mt5_module, symbol)
            if tick is None:
                logger.error(f"Failed to get tick for {symbol}")
                return None
            
            # For market orders, use current market price (bid for SELL, ask for BUY)
            # For pending orders, use the provided entry_price
            if entry_price is None or entry_price == 0:
                # Market order - use current market price
                if signal == 'BUY':
                    order_price = tick.ask  # Buy at ask price
                    current_price = tick.ask
                else:  # SELL
                    order_price = tick.bid  # Sell at bid price
                    current_price = tick.bid
            else:
                # Pending order - use provided price
                order_price = entry_price
                current_price = entry_price
            
            # Calculate SL/TP if not provided (use current market price)
            if stop_loss is None or stop_loss == 0:
                if signal == 'BUY':
                    stop_loss = current_price * 0.98  # 2% below
                else:
                    stop_loss = current_price * 1.02  # 2% above
            
            if take_profit is None or take_profit == 0:
                if signal == 'BUY':
                    take_profit = current_price * 1.03  # 3% above
                else:
                    take_profit = current_price * 0.97  # 3% below
            
            # Normalize prices to symbol digits
            digits = symbol_info.digits
            if order_price > 0:
                order_price = round(order_price, digits)
            stop_loss = round(stop_loss, digits)
            take_profit = round(take_profit, digits)
            
            # Determine filling mode (prefer IOC like position_manager.py)
            filling_mode = mt5_module.ORDER_FILLING_IOC  # Default to IOC
            if symbol_info.filling_mode & mt5_module.ORDER_FILLING_IOC:
                filling_mode = mt5_module.ORDER_FILLING_IOC
            elif symbol_info.filling_mode & mt5_module.ORDER_FILLING_FOK:
                filling_mode = mt5_module.ORDER_FILLING_FOK
            
            # Prepare request (exactly like position_manager.py)
            # NOTE: For market orders, price should be 0 or current market price
            request = {
                "action": mt5_module.TRADE_ACTION_DEAL,
                "symbol": symbol,
                "volume": volume,
                "type": order_type_map[signal],
                "price": order_price,  # 0 for market order, or specific price for pending
                "sl": stop_loss,
                "tp": take_profit,
                "deviation": 10,  # Slippage in points (like position_manager.py)
                "magic": 1234,  # Magic number (like position_manager.py)
                "comment": f"{strategy_name[:20]}" if strategy_name else "Live",
                "type_time": mt5_module.ORDER_TIME_GTC,
                "type_filling": filling_mode,
            }
            
            logger.info("=" * 80)
            logger.info(f"🚀 EXECUTING {signal} ORDER (REAL MT5)")
            logger.info(f"   Symbol: {symbol}")
            logger.info(f"   Volume: {volume} lots")
            logger.info(f"   Order Price: {order_price} (0 = market order)")
            logger.info(f"   Current Market: Bid={tick.bid}, Ask={tick.ask}")
            logger.info(f"   Stop Loss: {stop_loss}")
            logger.info(f"   Take Profit: {take_profit}")
            logger.info(f"   Filling Mode: {filling_mode}")
            logger.info(f"   Request: {request}")
            logger.info("=" * 80)
            
            # Send order
            result = mt5_module.order_send(request)
            
            if result is None:
                error = mt5_module.last_error()
                logger.error(f"❌ Order send returned None. Error: {error}")
                return None
            
            retcode = result.retcode if hasattr(result, 'retcode') else result.get("retcode", -1)
            
            if retcode != mt5_module.TRADE_RETCODE_DONE:
                error_msg = result.comment if hasattr(result, 'comment') else 'Unknown error'
                logger.error("=" * 80)
                logger.error(f"❌ ORDER FAILED")
                logger.error(f"   Retcode: {retcode}")
                logger.error(f"   Error: {error_msg}")
                logger.error(f"   Request: {request}")
                # Get detailed error info
                error = mt5_module.last_error()
                if error:
                    logger.error(f"   MT5 Error Code: {error[0]}")
                    logger.error(f"   MT5 Error Description: {error[1]}")
                logger.error("=" * 80)
                return None
            
            # Use result.order for ticket (like position_manager.py)
            order_ticket = result.order if hasattr(result, 'order') else result.get("order", 0)
            deal_id = result.deal if hasattr(result, 'deal') else result.get("deal", 0)
            
            # Get actual entry price from position if available
            actual_entry_price = current_price  # Use current market price
            if order_ticket > 0:
                # Try to get position info to get actual entry price
                positions = _get_positions(mt5_module, symbol=symbol)
                if positions and len(positions) > 0:
                    # Find the position with matching ticket
                    for pos in positions:
                        if pos.ticket == order_ticket:
                            actual_entry_price = pos.price_open
                            break
            
            logger.info("=" * 80)
            logger.info("✅✅✅ ORDER EXECUTED SUCCESSFULLY ✅✅✅")
            logger.info(f"   Order Ticket: {order_ticket}")
            logger.info(f"   Deal ID: {deal_id}")
            logger.info(f"   Actual Entry Price: {actual_entry_price}")
            logger.info("=" * 80)
            
            return {
                'ticket': order_ticket,  # Use order as ticket (like position_manager.py)
                'order': order_ticket,
                'deal': deal_id,
                'symbol': symbol,
                'type': signal,
                'volume': volume,
                'entry_price': actual_entry_price,
                'stop_loss': stop_loss,
                'take_profit': take_profit,
                'timestamp': datetime.now(),
                'strategy': strategy_name,
                'retcode': retcode
            }
        else:
            # Mock MT5 execution
            logger.info(f"🔄 [MOCK] Executing {signal} order: {symbol} @ {entry_price or 'market'}")
            request = {
                "action": mt5_mock.TRADE_ACTION_DEAL,
                "symbol": symbol,
                "volume": volume,
                "type": mt5_mock.ORDER_TYPE_BUY if signal == 'BUY' else mt5_mock.ORDER_TYPE_SELL,
                "price": entry_price or 0,
            }
            result = mt5_mock.orders_send(request)
            
            if result and result.get("retcode") == 10009:  # Mock success code
                return {
                    'ticket': result.get("deal", 0),
                    'order': result.get("order", 0),
                    'symbol': symbol,
                    'type': signal,
                    'volume': volume,
                    'entry_price': entry_price,
                    'stop_loss': stop_loss,
                    'take_profit': take_profit,
                    'timestamp': datetime.now(),
                    'strategy': strategy_name,
                    'retcode': 10009
                }
            return None
            
    except Exception as e:
        logger.error(f"Exception executing order: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return None

def _get_symbol_pip_config(symbol: str, digits: Optional[int] = None) -> Tuple[float, float]:
    """Return pip size and pip value per lot for a symbol.
    
    Valeurs MT5 réelles (FTMO):
    - EURUSD: digits=5, contract=100000, tick_val=1.0
    - GBPUSD: digits=5, contract=100000, tick_val=1.0
    - XAUUSD: digits=2, contract=100, tick_val=1.0
    - USDJPY: digits=3, contract=100000, tick_val=0.64
    - GBPJPY: digits=3, contract=100000, tick_val=0.64
    - EURJPY: digits=3, contract=100000, tick_val=0.64
    - US100.cash: digits=2, contract=1, tick_val=0.01
    - US500.cash: digits=2, contract=1, tick_val=0.01
    - XAGUSD: digits=3, contract=5000, tick_val=5.0
    """
    pip_value: float
    pip_value_per_lot: float

    symbol_upper = symbol.upper()

    # Pip value (taille d'un pip)
    if digits is not None and digits > 0:
        pip_value = 10 ** (-digits)
    else:
        if symbol_upper.startswith("XAU") or "XAUUSD" in symbol_upper:
            pip_value = 0.01  # digits=2, mais on utilise 0.01 comme pip
        elif symbol_upper.startswith("XAG") or "XAGUSD" in symbol_upper:
            pip_value = 0.001  # digits=3 -> pip = 0.001
        elif any(index_symbol in symbol_upper for index_symbol in ["US30", "US100", "US500", "GER", "NAS", "SPX", "DJI"]):
            pip_value = 1.0  # Indices: on calcule en POINTS, pas en ticks
        elif "JPY" in symbol_upper:
            pip_value = 0.001  # digits=3 -> pip = 0.001
        else:
            pip_value = 0.00001  # digits=5 -> pip = 0.00001

    # Pip value per lot (valeur d'un pip/point pour 1 lot)
    if symbol_upper.startswith("XAU") or "XAUUSD" in symbol_upper:
        pip_value_per_lot = 1.0  # 100 oz * 0.01 = $1 par pip
    elif symbol_upper.startswith("XAG") or "XAGUSD" in symbol_upper:
        pip_value_per_lot = 5.0  # 5000 oz * 0.001 = $5 par pip (tick_val=5.0)
    elif "US100" in symbol_upper or "NAS100" in symbol_upper:
        # FTMO: 1 lot = $1 par point (pas par tick!)
        # tick_val=0.01 mais tick_size=0.01, donc 100 ticks = 1 point = $1
        pip_value_per_lot = 1.0  # $1 par point par lot
    elif "US500" in symbol_upper or "SPX500" in symbol_upper:
        # FTMO: 1 lot = $1 par point
        pip_value_per_lot = 1.0  # $1 par point par lot
    elif "US30" in symbol_upper:
        pip_value_per_lot = 1.0  # US30/Dow Jones: $1 par point
    elif "JPY" in symbol_upper:
        pip_value_per_lot = 0.64  # tick_val environ 0.64 pour JPY pairs
    elif any(index_symbol in symbol_upper for index_symbol in ["GER", "SPX", "DJI"]):
        pip_value_per_lot = 1.0  # Autres indices
    else:
        pip_value_per_lot = 1.0  # Standard FX: tick_val=1.0 pour EUR/GBP pairs

    return pip_value, pip_value_per_lot

def _round_price_for_symbol(price: float, symbol: str) -> float:
    """Round price to a reasonable precision based on the symbol."""
    if price is None:
        return price

    symbol_upper = symbol.upper()

    if symbol_upper.startswith("XAU") or symbol_upper.endswith("XAU"):
        digits = 2
    elif any(index_symbol in symbol_upper for index_symbol in ["US30", "US100", "US500", "GER", "NAS", "SPX", "DJI"]):
        digits = 1
    elif "JPY" in symbol_upper:
        digits = 3
    else:
        digits = 5

    rounded_price = round(price, digits)
    if rounded_price <= 0:
        rounded_price = round(0.0001, digits)
    return rounded_price


def _apply_adaptive_risk(account_balance: float, initial_balance: Optional[float], 
                        base_risk_decimal: float, symbol: str) -> Tuple[float, str]:
    """
    Applique la règle de risque adaptative selon l'état du compte
    
    RÈGLE UNIVERSELLE (TOUS LES ACTIFS: Forex, Gold, Crypto, Indices):
    - En DRAWDOWN (balance < initial): MAX 0.5% du compte par trade
    - En POSITIF (balance >= initial): MAX 1.0% du compte par trade
    
    Args:
        account_balance: Solde actuel du compte
        initial_balance: Solde initial de référence (ou None)
        base_risk_decimal: Risque de base configuré (format décimal)
        symbol: Symbole tradé (pour logs)
    
    Returns:
        (risk_decimal_adjusted, status): Risque ajusté et statut ("drawdown"/"positif"/"standard")
    """
    
    # Si pas d'initial_balance défini, utiliser le risque de base
    if initial_balance is None or initial_balance <= 0:
        return base_risk_decimal, "standard"
    
    # Calculer l'état du compte
    drawdown_amount = initial_balance - account_balance
    drawdown_pct = (drawdown_amount / initial_balance * 100) if initial_balance > 0 else 0
    
    if account_balance < initial_balance:
        # 🔴 EN DRAWDOWN: Limiter à 0.5% maximum
        adaptive_risk = min(base_risk_decimal, 0.005)  # 0.5%
        
        if base_risk_decimal > 0.005:
            logger.warning(f"⚠️ DRAWDOWN DÉTECTÉ sur {symbol}:")
            logger.warning(f"   Balance: {account_balance:.2f} (Initial: {initial_balance:.2f})")
            logger.warning(f"   Drawdown: {drawdown_amount:.2f} ({drawdown_pct:.2f}%)")
            logger.warning(f"   ⚠️ Risque RÉDUIT: {base_risk_decimal*100:.2f}% → 0.5%")
        
        return adaptive_risk, "drawdown"
    
    else:
        # 🟢 EN POSITIF: Limiter à 1.0% maximum
        profit_amount = account_balance - initial_balance
        profit_pct = (profit_amount / initial_balance * 100) if initial_balance > 0 else 0
        adaptive_risk = min(base_risk_decimal, 0.01)  # 1.0%
        
        if base_risk_decimal > 0.01:
            logger.info(f"✅ COMPTE EN POSITIF sur {symbol}:")
            logger.info(f"   Balance: {account_balance:.2f} (Initial: {initial_balance:.2f})")
            logger.info(f"   Profit: +{profit_amount:.2f} (+{profit_pct:.2f}%)")
            logger.info(f"   ✅ Risque LIMITÉ: {base_risk_decimal*100:.2f}% → 1.0%")
        
        return adaptive_risk, "positif"

async def _fetch_mtf_data(mt5_module, symbol: str, strategy_name: str, is_bridge: bool) -> Dict[str, Optional[pd.DataFrame]]:
    """
    Fetch Multi-TimeFrame data (H4, M15, M5) pour analyse MTF
    
    Returns:
        Dict avec keys: 'h4', 'm15', 'm5' contenant les DataFrames avec indicateurs
    """
    result = {
        'h4': None,
        'm15': None,
        'm5': None,
        'indicators_h4': {},
        'indicators_m15': {}
    }
    
    try:
        # Timeframe mapping
        if is_bridge:
            from mt5_bridge_client import bridge_client as mt5_bridge_client
            tf_h4 = 16388  # H4
            tf_m15 = 15  # M15
            tf_m5 = 5  # M5
        else:
            tf_h4 = mt5_module.TIMEFRAME_H4
            tf_m15 = mt5_module.TIMEFRAME_M15
            tf_m5 = mt5_module.TIMEFRAME_M5
        
        # Fetch H4 data (lookback 200 candles pour H4 = ~33 jours)
        logger.debug(f"🔍 MTF: Fetching H4 data for {symbol}...")
        if is_bridge:
            rates_h4 = mt5_bridge_client.copy_rates_from_pos(symbol, tf_h4, 0, 200)
        else:
            rates_h4 = mt5_module.copy_rates_from_pos(symbol, tf_h4, 0, 200)
        
        if rates_h4 is not None and len(rates_h4) > 0:
            df_h4 = pd.DataFrame(rates_h4)
            df_h4['time'] = pd.to_datetime(df_h4['time'], unit='s')
            
            # Calculer indicateurs H4
            indicators_h4 = mt5_indicators.get_strategy_indicators(strategy_name, symbol, tf_h4, mt5_module)
            for key, values in indicators_h4.items():
                if values is not None:
                    # Handle length mismatch: trim or align indicator values to match dataframe
                    if isinstance(values, pd.Series):
                        # Take last N values to match dataframe length
                        if len(values) > len(df_h4):
                            values = values.iloc[-len(df_h4):].reset_index(drop=True)
                        df_h4[key] = values
                    elif isinstance(values, (list, np.ndarray)):
                        # Convert to array and take last N values
                        values_array = np.array(values)
                        if len(values_array) > len(df_h4):
                            values_array = values_array[-len(df_h4):]
                        df_h4[key] = values_array
                    else:
                        # Scalar value, broadcast to all rows
                        df_h4[key] = values
            
            result['h4'] = df_h4
            result['indicators_h4'] = indicators_h4
            logger.debug(f"✅ MTF: H4 data fetched ({len(df_h4)} candles)")
        else:
            logger.warning(f"⚠️ MTF: Failed to fetch H4 data for {symbol}")
        
        # Fetch M15 data (lookback 200 candles pour M15 = ~2 jours)
        logger.debug(f"🔍 MTF: Fetching M15 data for {symbol}...")
        if is_bridge:
            rates_m15 = mt5_bridge_client.copy_rates_from_pos(symbol, tf_m15, 0, 200)
        else:
            rates_m15 = mt5_module.copy_rates_from_pos(symbol, tf_m15, 0, 200)
        
        if rates_m15 is not None and len(rates_m15) > 0:
            df_m15 = pd.DataFrame(rates_m15)
            df_m15['time'] = pd.to_datetime(df_m15['time'], unit='s')
            
            # Calculer indicateurs M15
            indicators_m15 = mt5_indicators.get_strategy_indicators(strategy_name, symbol, tf_m15, mt5_module)
            for key, values in indicators_m15.items():
                if values is not None:
                    # Handle length mismatch: trim or align indicator values to match dataframe
                    if isinstance(values, pd.Series):
                        # Take last N values to match dataframe length
                        if len(values) > len(df_m15):
                            values = values.iloc[-len(df_m15):].reset_index(drop=True)
                        df_m15[key] = values
                    elif isinstance(values, (list, np.ndarray)):
                        # Convert to array and take last N values
                        values_array = np.array(values)
                        if len(values_array) > len(df_m15):
                            values_array = values_array[-len(df_m15):]
                        df_m15[key] = values_array
                    else:
                        # Scalar value, broadcast to all rows
                        df_m15[key] = values
            
            result['m15'] = df_m15
            result['indicators_m15'] = indicators_m15
            logger.debug(f"✅ MTF: M15 data fetched ({len(df_m15)} candles)")
        else:
            logger.warning(f"⚠️ MTF: Failed to fetch M15 data for {symbol}")
        
        # M5 data will be fetched normally by the main loop
        
        return result
        
    except Exception as e:
        logger.error(f"❌ MTF: Error fetching multi-timeframe data for {symbol}: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return result

async def live_trading_loop():
    """Main loop for live trading"""
    global live_trading_active
    logger.info("=" * 80)
    logger.info("🚀 LIVE TRADING LOOP STARTED")
    logger.info("=" * 80)
    
    # Import forex market hours checker
    from forex_market_hours import is_forex_market_open, seconds_until_market_open
    
    USE_REAL_MT5 = os.getenv('USE_REAL_MT5', 'false').lower() == 'true'
    LIVE_TRADING_ENABLED = os.getenv('LIVE_TRADING_ENABLED', 'false').lower() == 'true'
    
    logger.info(f"🔍 Environment variables: USE_REAL_MT5={USE_REAL_MT5}, LIVE_TRADING_ENABLED={LIVE_TRADING_ENABLED}")
    
    # Get MT5 connection using global credentials (sans force_reconnect pour garder les symboles)
    logger.info("🔍 Getting MT5 connection for live trading...")
    mt5, is_real, error = get_mt5_connection(force_reconnect=False)
    
    if is_real:
        logger.info("=" * 80)
        logger.info("✅✅✅ LIVE TRADING USING REAL MT5 ✅✅✅")
        logger.info("=" * 80)
        USE_REAL_MT5 = True
        
        # 🔧 ACTIVER LES SYMBOLES DANS MT5 MARKET WATCH
        DEFAULT_SYMBOLS = ['EURUSD', 'GBPUSD', 'USDJPY', 'GBPJPY', 'EURJPY', 'XAUUSD', 'XAGUSD', 'US100.cash', 'US500.cash']
        try:
            for symbol in DEFAULT_SYMBOLS:
                mt5.symbol_select(symbol, True)
            logger.info(f"✅ Symboles MT5 activés: {DEFAULT_SYMBOLS}")
            # Attendre que MT5 charge les données
            import time
            time.sleep(2)
            logger.info("✅ Délai 2s pour chargement des données MT5")
        except Exception as e:
            logger.warning(f"⚠️ Erreur activation symboles: {e}")
    else:
        logger.warning("=" * 80)
        logger.warning(f"⚠️⚠️⚠️ LIVE TRADING USING MOCK MT5 ⚠️⚠️⚠️")
        logger.warning(f"   Error: {error}")
        logger.warning("   💡 Connect via Settings to use real account")
        logger.warning("=" * 80)
        USE_REAL_MT5 = False
        mt5 = mt5_mock
    
    # ========== POSITION MONITOR INITIALIZATION ==========
    position_monitor = PositionMonitor(db)
    logger.info("📊 Position Monitor initialized")
    
    # ⚠️ Active Position Manager DÉSACTIVÉ (ne ferme plus automatiquement les positions)
    # active_position_manager = get_active_position_manager(db)
    # logger.info("🤖 Active Position Manager initialized")
    
    # Initialize Economic Calendar (news filter)
    await economic_calendar.update_events()
    logger.info("📅 Economic Calendar initialized")
    
    # Synchronize existing positions at startup
    is_bridge = _is_bridge_module(mt5)
    await position_monitor.sync_positions_from_mt5(mt5, is_bridge)
    await position_monitor.log_positions_status()
    
    # Constants (lecture depuis environnement pour flexibilité)
    MAX_OPEN_TRADES = 99  # ⚠️ PAS DE LIMITE - Géré par filtre devise commune
    MAX_CORRELATED_TRADES = 99  # ⚠️ Pas de limite corrélation - Géré par devise commune
    iteration_count = 0
    news_filter_enabled = True  # ⚠️ FILTRE NEWS ACTIVÉ (protection annonces économiques)
    
    logger.info(f"⚙️ Max open trades: ILLIMITÉ (filtre devise commune actif)")
    logger.info(f"⚙️ Filtre devise commune: ACTIF (ex: EURUSD bloque USDJPY)")
    logger.info(f"🤖 Active management: DISABLED (positions fermées manuellement ou par SL/TP uniquement)")
    logger.info(f"📅 News filter: {'Enabled' if news_filter_enabled else 'Disabled'} (15min before/after high-impact news)")
    # =====================================================
    
    while live_trading_active:
        try:
            # Get enabled strategies
            config = await db.live_strategies.find_one({}, {"_id": 0})
            if not config:
                await asyncio.sleep(5)
                continue
            
            enabled_strategies = config.get("enabled_strategies", {})
            active_strategies = [name for name, enabled in enabled_strategies.items() if enabled]
            
            if not active_strategies:
                logger.debug("No active strategies, waiting...")
                await asyncio.sleep(5)
                continue
            
            # Load risk management settings
            settings_doc = await db.settings.find_one({}, {"_id": 0})
            try:
                risk_value = float((settings_doc or {}).get("risk_per_trade", 1.0))  # 1.0% par défaut
            except (TypeError, ValueError):
                risk_value = 1.0  # 1.0% par défaut
            if risk_value <= 0:
                risk_value = 1.0  # 1.0% par défaut
            
            # 🎯 RÈGLE DE GESTION DE RISQUE ADAPTATIVE:
            # - En drawdown (balance < initial): MAX 0.5% par trade
            # - En positif (balance >= initial): MAX 1.0% par trade
            initial_balance = settings_doc.get("initial_balance", 10000.0) if settings_doc else 10000.0
            
            risk_decimal = risk_value / 100.0 if risk_value >= 1 else risk_value
            risk_decimal = max(0.0005, min(risk_decimal, 0.05))  # Clamp between 0.05% and 5%
            risk_percent_display = risk_decimal * 100.0
            atr_stop_multiplier = 2.0
            atr_take_profit_multiplier = 3.0
            fallback_stop_pct = 0.01  # 1%
            fallback_tp_pct = 0.02   # 2%

            account_balance: Optional[float] = None
            account_equity: Optional[float] = None
            
            # Check MT5 connection (bridge or direct)
            mt5_connected = False
            account_info = None
            try:
                if USE_REAL_MT5:
                    # Check if using bridge or direct MT5
                    is_bridge = _is_bridge_module(mt5)
                    if is_bridge:
                        # Bridge connection check
                        account_info_dict = mt5.get_account_info()
                        if account_info_dict and account_info_dict.get("success"):
                            mt5_connected = True
                            try:
                                account_balance = float(account_info_dict.get("balance", 0) or 0)
                                account_equity = float(account_info_dict.get("equity", account_balance))
                            except (TypeError, ValueError):
                                account_balance = account_equity = None
                            # Check margin
                            margin_free = account_info_dict.get("margin_free", 0)
                            if margin_free < 100:
                                logger.warning(f"⚠️ Low margin: {margin_free:.2f} - Trading disabled")
                                mt5_connected = False
                    else:
                        # Direct MT5 connection check
                        if mt5.terminal_info() is not None:
                            account_info = mt5.account_info()
                            mt5_connected = account_info is not None
                            if mt5_connected:
                                try:
                                    account_balance = float(getattr(account_info, 'balance', 0) or 0)
                                    account_equity = float(getattr(account_info, 'equity', account_balance) or account_balance)
                                except (TypeError, ValueError):
                                    account_balance = account_equity = None
                                # Safety: Check if trading is allowed on this account
                                if hasattr(account_info, 'trade_allowed') and not account_info.trade_allowed:
                                    logger.warning("⚠️ Trading is disabled on this MT5 account!")
                                    mt5_connected = False
                                # Check margin
                                if hasattr(account_info, 'margin_free') and account_info.margin_free < 100:
                                    logger.warning(f"⚠️ Low margin: {account_info.margin_free:.2f} - Trading disabled")
                                    mt5_connected = False
                else:
                    mt5_connected = mt5_mock._state.connected
                    if not mt5_connected:
                        db_status = await db.live_status.find_one({}, {"_id": 0})
                        if db_status and db_status.get("mt5_connected", False):
                            mt5_connected = True
            except Exception as e:
                logger.error(f"Error checking MT5 connection: {e}")
                mt5_connected = False
            
            if not mt5_connected:
                logger.warning("MT5 not connected, waiting...")
                await asyncio.sleep(5)
                continue
            
            # ========== CHECK FOREX MARKET HOURS ==========
            is_market_open, market_reason = is_forex_market_open()
            if not is_market_open:
                # Market is closed - skip signal checking to save resources
                seconds_until_open = seconds_until_market_open()
                hours_until_open = seconds_until_open / 3600
                
                # Log once every 10 minutes
                if iteration_count % 10 == 0:
                    logger.info(f"{market_reason} - Next check in 60s (opens in {hours_until_open:.1f}h)")
                
                # Still update live status but don't check signals
                await db.live_status.update_one(
                    {},
                    {
                        "$set": {
                            "live_trading_active": live_trading_active,
                            "mt5_connected": mt5_connected,
                            "market_status": "closed",
                            "market_reason": market_reason,
                            "hours_until_open": round(hours_until_open, 1),
                            "last_update": datetime.now().isoformat()
                        }
                    },
                    upsert=True
                )
                
                await asyncio.sleep(60)  # Check every minute during market closure
                continue
            
            # Market is open - proceed with normal trading logic
            logger.debug(f"✅ {market_reason}")
            # ================================================
            
            # Execute real trades if MT5 is connected (via bridge or direct)
            # Don't require LIVE_TRADING_ENABLED if we have a real MT5 connection
            if USE_REAL_MT5 and not LIVE_TRADING_ENABLED:
                logger.info("ℹ️ LIVE_TRADING_ENABLED=false but MT5 is connected - Will execute REAL trades")
                # Continue to execute trades since we have real MT5 connection
            
            # Get enabled pairs from database
            pairs_config = await db.live_pairs.find_one({}, {"_id": 0})
            enabled_pairs = pairs_config.get("enabled_pairs", ["EURUSD"]) if pairs_config else ["EURUSD"]
            
            # Get default symbol and timeframe for each strategy
            signals_checked = 0
            trades_executed = 0
            
            # ========== ACTIVE POSITION MANAGEMENT ==========
            # Collect current signals for all enabled pairs
            # This will be used to check if positions should be closed
            current_signals: Dict[str, str] = {}
            
            # Get current open positions
            open_positions = await position_monitor.get_open_positions_from_db()
            
            # ✅ FIRE & FORGET - MT5 gère SL/TP automatiquement
            
            # If we have open positions, we need to check signals to see if they should be closed
            if len(open_positions) > 0:
                logger.info(f"🔍 Active Management: Checking {len(open_positions)} open position(s) for signal changes...")
            # ================================================
            
            # Mise à jour périodique du calendrier économique (toutes les 50 itérations)
            if iteration_count % 50 == 0:
                try:
                    await economic_calendar.update_events()
                    logger.debug("📅 Calendrier économique mis à jour")
                except Exception as e:
                    logger.error(f"Erreur mise à jour calendrier: {e}")
            
            # Iterate over strategies and pairs
            for strategy_name in active_strategies:
                for trading_symbol in enabled_pairs:
                    try:
                        # DEBUG: Log which symbol is being processed
                        if trading_symbol == "XAGUSD":
                            logger.info(f"🔄 Processing XAGUSD with {strategy_name}")
                        
                        # Force M15 timeframe for SMC_ICT_LIQUIDITY
                        default_timeframe = "M15"
                        
                        # Map timeframe string to MT5 constant
                        # Use bridge client constants if using bridge, otherwise use mt5_mock or real mt5
                        if USE_REAL_MT5 and _is_bridge_module(mt5):
                            # Using bridge - use bridge client constants
                            timeframe_map = {
                                "M1": bridge_client.TIMEFRAME_M1,
                                "M5": bridge_client.TIMEFRAME_M5,
                                "M15": bridge_client.TIMEFRAME_M15,
                                "M30": bridge_client.TIMEFRAME_M30,
                                "H1": bridge_client.TIMEFRAME_H1,
                                "H4": bridge_client.TIMEFRAME_H4,
                                "D1": bridge_client.TIMEFRAME_D1
                            }
                        elif USE_REAL_MT5:
                            # Using real MT5 directly
                            timeframe_map = {
                                "M1": mt5.TIMEFRAME_M1,
                                "M5": mt5.TIMEFRAME_M5,
                                "M15": mt5.TIMEFRAME_M15,
                                "M30": mt5.TIMEFRAME_M30,
                                "H1": mt5.TIMEFRAME_H1,
                                "H4": mt5.TIMEFRAME_H4,
                                "D1": mt5.TIMEFRAME_D1
                            }
                        else:
                            # Using mock
                            timeframe_map = {
                                "M1": mt5_mock.TIMEFRAME_M1,
                                "M5": mt5_mock.TIMEFRAME_M5,
                                "M15": mt5_mock.TIMEFRAME_M15,
                                "M30": mt5_mock.TIMEFRAME_M30,
                                "H1": mt5_mock.TIMEFRAME_H1,
                                "H4": mt5_mock.TIMEFRAME_H4,
                                "D1": mt5_mock.TIMEFRAME_D1
                            }
                        timeframe = timeframe_map.get(default_timeframe, mt5_mock.TIMEFRAME_H1)
                        
                        # Get recent price data (last 100 bars for indicators) avec RETRY
                        rates = None
                        if USE_REAL_MT5:
                            # 🔧 RETRY 3x si pas de données
                            for retry in range(3):
                                try:
                                    mt5.symbol_select(trading_symbol, True)
                                    time.sleep(0.2)  # Petit délai après activation
                                except:
                                    pass
                                # Check if using bridge or direct MT5
                                is_bridge_rates = _is_bridge_module(mt5)
                                if is_bridge_rates:
                                    rates = mt5.copy_rates_from_pos(trading_symbol, timeframe, 0, 100)
                                else:
                                    rates = mt5.copy_rates_from_pos(trading_symbol, timeframe, 0, 100)
                                
                                if rates is not None and len(rates) > 0:
                                    break
                                elif retry < 2:
                                    logger.warning(f"⚠️ Retry {retry+1}/3 pour {trading_symbol}")
                                    time.sleep(0.5)
                        else:
                            rates = mt5_mock.copy_rates_from_pos(trading_symbol, timeframe, 0, 100)
                        
                        if rates is None or len(rates) == 0:
                            logger.warning(f"No data for {trading_symbol} {default_timeframe}")
                            # Log this error case
                            try:
                                error_log = {
                                    "id": str(uuid.uuid4()),
                                    "timestamp": datetime.now(timezone.utc).isoformat(),
                                    "strategy_name": strategy_name,
                                    "symbol": trading_symbol,
                                    "timeframe": default_timeframe,
                                    "signal": "ERROR",
                                    "current_price": 0.0,
                                    "signal_executed": False,
                                    "reason": f"⚠️ No data available for {trading_symbol} on {default_timeframe}",
                                    "indicators_snapshot": {},
                                    "has_position": False,
                                    "position_count": 0,
                                    "error_message": "No market data available",
                                    "timeframes": _get_strategy_timeframes_list(strategy_name),
                                }
                                await save_signal_log_upsert(error_log)
                            except:
                                pass
                            continue
                        
                        # Convert to DataFrame
                        df = pd.DataFrame({
                            'time': pd.to_datetime([datetime.fromtimestamp(r['time']) for r in rates]),
                            'open': [r['open'] for r in rates],
                            'high': [r['high'] for r in rates],
                            'low': [r['low'] for r in rates],
                            'close': [r['close'] for r in rates],
                            'volume': [r['tick_volume'] for r in rates]
                        })
                        
                        # Get indicators
                        indicators = mt5_indicators.get_strategy_indicators(strategy_name, trading_symbol, timeframe, mt5)
                        if indicators is None or len(indicators) == 0:
                            logger.warning(f"Failed to get indicators for {strategy_name} on {trading_symbol}")
                            # Log this error case
                            try:
                                error_log = {
                                    "id": str(uuid.uuid4()),
                                    "timestamp": datetime.now(timezone.utc).isoformat(),
                                    "strategy_name": strategy_name,
                                    "symbol": trading_symbol,
                                    "timeframe": default_timeframe,
                                    "signal": "ERROR",
                                    "current_price": float(current_price) if 'current_price' in locals() else 0.0,
                                    "signal_executed": False,
                                    "reason": f"❌ Failed to get indicators for {strategy_name} on {trading_symbol}",
                                    "indicators_snapshot": {},
                                    "has_position": False,
                                    "position_count": 0,
                                    "error_message": "Indicators calculation failed",
                                    "timeframes": _get_strategy_timeframes_list(strategy_name),
                                }
                                await save_signal_log_upsert(error_log)
                            except:
                                pass
                            continue
                        
                        # Add indicators to DataFrame
                        for key, value in indicators.items():
                            if value is not None and len(value) > 0:
                                pad_length = len(df) - len(value)
                                if pad_length > 0:
                                    padded = np.concatenate([np.full(pad_length, np.nan), value])
                                else:
                                    padded = value[-len(df):]
                                df[key] = padded
                            else:
                                df[key] = np.nan
                        
                        # Get current signal (use last bar)
                        if len(df) < 2:
                            continue
                        
                        # ========== LOOK-AHEAD BIAS PREVENTION ==========
                        # CRITICAL: Prevent trading on historical/completed candles
                        # Only analyze the MOST RECENT COMPLETED candle
                        
                        current_time_utc = datetime.now(timezone.utc)
                        
                        # Use the SECOND-TO-LAST candle (last completed candle, not current forming candle)
                        if len(df) < 3:
                            logger.debug(f"⚠️ Not enough candles for {trading_symbol} (need 3+, have {len(df)})")
                            continue
                        
                        # Index -2 = last COMPLETED candle (index -1 is current forming candle)
                        current_index = len(df) - 2
                        
                        # Get the timestamp of the candle we're analyzing
                        signal_candle_time = df.iloc[current_index]['time']
                        
                        # Convert to timezone-aware datetime if needed
                        if signal_candle_time.tzinfo is None:
                            signal_candle_time = signal_candle_time.replace(tzinfo=timezone.utc)
                        
                        # Calculate timeframe in minutes
                        timeframe_minutes = {
                            'M1': 1, 'M5': 5, 'M15': 15, 'M30': 30,
                            'H1': 60, 'H4': 240, 'D1': 1440
                        }.get(default_timeframe, 15)
                        
                        # ✅ CRITICAL RULE 1: Candle must be recent (within 2x timeframe)
                        # Example: For M15, candle must be within last 30 minutes
                        time_since_signal_candle = (current_time_utc - signal_candle_time).total_seconds()
                        max_allowed_age = timeframe_minutes * 60 * 2  # 2x timeframe
                        
                        if time_since_signal_candle > max_allowed_age:
                            logger.warning(f"🚫 LOOK-AHEAD BIAS PREVENTED for {trading_symbol}:")
                            logger.warning(f"   Signal candle time: {signal_candle_time.strftime('%Y-%m-%d %H:%M:%S UTC')}")
                            logger.warning(f"   Current time: {current_time_utc.strftime('%Y-%m-%d %H:%M:%S UTC')}")
                            logger.warning(f"   Age: {time_since_signal_candle/60:.1f} min (max allowed: {max_allowed_age/60:.1f} min)")
                            logger.warning(f"   ⛔ SKIPPING - This signal is from the PAST!")
                            
                            try:
                                lookahead_log = {
                                    "id": str(uuid.uuid4()),
                                    "timestamp": current_time_utc.isoformat(),
                                    "strategy_name": strategy_name,
                                    "symbol": trading_symbol,
                                    "timeframe": default_timeframe,
                                    "signal": "LOOK_AHEAD_BIAS",
                                    "current_price": float(df.iloc[current_index]['close']),
                                    "signal_executed": False,
                                    "reason": f"🚫 Look-ahead bias: Signal from {signal_candle_time.strftime('%H:%M:%S')} detected at {current_time_utc.strftime('%H:%M:%S')} ({time_since_signal_candle/60:.1f} min old)",
                                    "indicators_snapshot": {},
                                    "has_position": False,
                                    "position_count": 0,
                                    "error_message": f"Historical signal - candle from {signal_candle_time.strftime('%Y-%m-%d %H:%M:%S')}",
                                    "signal_candle_time": signal_candle_time.isoformat(),
                                    "detection_time": current_time_utc.isoformat(),
                                    "age_minutes": round(time_since_signal_candle/60, 2),
                                    "timeframes": _get_strategy_timeframes_list(strategy_name),
                                }
                                await save_signal_log_upsert(lookahead_log)
                            except Exception as e:
                                logger.error(f"Error logging look-ahead bias: {e}")
                            continue
                        
                        # ✅ CRITICAL RULE 2: Check if we already processed this candle
                        # Retrieve last processed candle timestamp from database
                        try:
                            last_processed_doc = await db.last_processed_candles.find_one({
                                "symbol": trading_symbol,
                                "strategy": strategy_name,
                                "timeframe": default_timeframe
                            })
                            
                            if last_processed_doc:
                                last_processed_time_str = last_processed_doc.get('last_candle_time')
                                if last_processed_time_str:
                                    last_processed_time = datetime.fromisoformat(last_processed_time_str.replace('Z', '+00:00'))
                                    
                                    # If we've already processed this exact candle, skip it
                                    if signal_candle_time <= last_processed_time:
                                        logger.debug(f"⏭️ Already processed candle for {trading_symbol} at {signal_candle_time.strftime('%H:%M:%S')}")
                                        continue
                        except Exception as e:
                            logger.debug(f"Could not check last processed candle: {e}")
                        
                        # ✅ Data is fresh and not yet processed
                        logger.debug(f"✅ Fresh candle for {trading_symbol}: {signal_candle_time.strftime('%H:%M:%S')} (age: {time_since_signal_candle/60:.1f} min)")
                        
                        # ✅ Multi-Timeframe pour SMC_ICT_BEST et SMC_ICT_LIQUIDITY
                        df_h4, df_m5 = None, None
                        if strategy_name in ["SMC_ICT_BEST", "SMC_ICT_LIQUIDITY"]:
                            df_h4, df_m5 = _get_mtf_dataframes(trading_symbol, timeframe, mt5)
                            if df_h4 is not None:
                                logger.info(f"✅ {strategy_name}: H4 analysis available ({len(df_h4)} bars)")
                            if df_m5 is not None:
                                logger.info(f"✅ {strategy_name}: M5 confirmation available ({len(df_m5)} bars)")
                        
                        signal = _get_trading_signal(strategy_name, df, current_index, indicators, symbol=trading_symbol, 
                                                     df_h4=df_h4, df_m5=df_m5)
                        signals_checked += 1
                        
                        # ✅ UPDATE LAST PROCESSED CANDLE TIMESTAMP (prevents re-processing same candle)
                        try:
                            await db.last_processed_candles.update_one(
                                {
                                    "symbol": trading_symbol,
                                    "strategy": strategy_name,
                                    "timeframe": default_timeframe
                                },
                                {
                                    "$set": {
                                        "last_candle_time": signal_candle_time.isoformat(),
                                        "last_processed_at": current_time_utc.isoformat(),
                                        "signal_detected": signal
                                    }
                                },
                                upsert=True
                            )
                            logger.debug(f"✅ Updated last processed candle: {trading_symbol} @ {signal_candle_time.strftime('%H:%M:%S')}")
                        except Exception as e:
                            logger.error(f"Failed to update last processed candle: {e}")
                        
                        # Collect signal for active position management
                        if signal in ("BUY", "SELL", "HOLD"):
                            current_signals[trading_symbol] = signal
                        
                        # ========== FILTRE CALENDRIER ÉCONOMIQUE ==========
                        # Vérifier s'il n'y a pas de news à fort impact
                        can_trade_news, news_reason = economic_calendar.can_trade_now(trading_symbol)
                        
                        if not can_trade_news:
                            logger.warning(f"🚨 TRADE BLOQUÉ PAR NEWS: {trading_symbol}")
                            logger.warning(f"   Raison: {news_reason}")
                            # Sauvegarder dans les logs
                            try:
                                news_block_log = {
                                    "id": str(uuid.uuid4()),
                                    "timestamp": datetime.now(timezone.utc).isoformat(),
                                    "strategy_name": strategy_name,
                                    "symbol": trading_symbol,
                                    "timeframe": default_timeframe,
                                    "signal": signal,
                                    "is_validated": False,
                                    "validation_reason": news_reason,
                                    "current_price": float(df.iloc[current_index]['close']),
                                    "signal_executed": False,
                                    "reason": f"BLOQUÉ PAR NEWS: {news_reason}",
                                    "timeframes": _get_strategy_timeframes_list(strategy_name),
                                }
                                await save_signal_log_upsert(news_block_log)
                            except:
                                pass
                            continue  # Skip ce signal
                        
                        # ========== SIGNAL VALIDATION (ENTRÉES CHIRURGICALES) ==========
                        # Validate signal before considering execution
                        current_price = df.iloc[current_index]['close']
                        
                        is_valid_signal, validation_reason = signal_validator.validate_signal(
                                strategy_name=strategy_name,
                                symbol=trading_symbol,
                                signal=signal,
                                current_price=current_price,
                                indicators=indicators,
                                df=df,
                                index=current_index
                            )
                        
                        # ========== SAUVEGARDE DE TOUS LES SIGNAUX (VALIDÉS ET NON VALIDÉS) ==========
                        # Préparer le log du signal (même si non validé)
                        signal_log_all = {
                            "id": str(uuid.uuid4()),
                            "timestamp": datetime.now(timezone.utc).isoformat(),
                            "strategy_name": strategy_name,
                            "symbol": trading_symbol,
                            "timeframe": default_timeframe,
                            "signal": signal,
                            "is_validated": is_valid_signal,
                            "validation_reason": validation_reason,
                            "current_price": float(current_price),
                            "indicators_snapshot": {},
                            "signal_executed": False,
                            "reason": validation_reason,
                            # ✅ Fix: include strategy-specific timeframes for correct chart display in NanoGPT
                            "timeframes": _get_strategy_timeframes_list(strategy_name),
                        }
                        
                        # Ajouter les indicateurs pour analyse
                        try:
                            for key, value in indicators.items():
                                if value is not None and len(value) > 0:
                                    last_val = value[-1]
                                    if not np.isnan(last_val):
                                        signal_log_all["indicators_snapshot"][key] = float(last_val)
                        except:
                            pass
                        
                        # Sauvegarder TOUS les signaux (validés et non validés)
                        try:
                            await save_signal_log_upsert(signal_log_all)
                        except Exception as e:
                            logger.error(f"Erreur sauvegarde signal log: {e}")
                        # ===============================================================================
                        
                        if not is_valid_signal:
                            # Signal not validated - wait for confirmation (mais déjà sauvegardé !)
                            logger.debug(f"{validation_reason} - {trading_symbol}")
                            continue
                        
                        # Signal validated - log confirmation
                        logger.info(f"✅ {validation_reason} - {trading_symbol} @ {current_price}")
                        # ===============================================================
                        
                        # Check existing positions for this symbol
                        if USE_REAL_MT5:
                            # Check if using bridge or direct MT5
                            positions = _get_positions(mt5, symbol=trading_symbol)
                        else:
                            positions = _get_positions(mt5_mock, symbol=trading_symbol)
                        
                        has_position = len(positions) > 0
                        
                        # Prepare indicators snapshot for logging
                        indicators_snapshot = {}
                        all_indicators_none = True
                        try:
                            for key, value in indicators.items():
                                if value is not None and len(value) > 0:
                                    last_val = value[-1]
                                    if not np.isnan(last_val):
                                        indicators_snapshot[key] = float(last_val)
                                        all_indicators_none = False
                                    else:
                                        indicators_snapshot[key] = None
                                else:
                                    indicators_snapshot[key] = None
                            
                            # Check if all indicators are None/N/A (critical issue)
                            key_alert = (strategy_name, trading_symbol)
                            if all_indicators_none and len(indicators) > 0:
                                if key_alert not in missing_indicator_alerts:
                                    missing_indicator_alerts.add(key_alert)
                                    logger.warning(f"⚠️⚠️⚠️ ALL INDICATORS ARE N/A for {strategy_name} on {trading_symbol} ⚠️⚠️⚠️")
                                    logger.warning(f"   Strategy: {strategy_name}")
                                    logger.warning(f"   Symbol: {trading_symbol}")
                                    logger.warning(f"   Timeframe: {default_timeframe}")
                                    logger.warning(f"   Available indicator keys: {list(indicators.keys())}")
                                    error_log = {
                                        "id": str(uuid.uuid4()),
                                        "timestamp": datetime.now(timezone.utc).isoformat(),
                                        "strategy_name": strategy_name,
                                        "symbol": trading_symbol,
                                        "timeframe": default_timeframe,
                                        "signal": "ERROR",
                                        "current_price": float(current_price) if 'current_price' in locals() else 0.0,
                                        "signal_executed": False,
                                        "reason": f"❌❌❌ ALL INDICATORS ARE N/A - Strategy {strategy_name} cannot generate signals without indicators",
                                        "indicators_snapshot": indicators_snapshot,
                                        "has_position": False,
                                        "position_count": 0,
                                        "error_message": "All indicators returned None/NaN - Check MT5 custom indicators installation or Python fallback implementations",
                                        "timeframes": _get_strategy_timeframes_list(strategy_name),
                                    }
                                    try:
                                        await save_signal_log_upsert(error_log)
                                    except Exception as log_error:
                                        logger.error(f"Error saving indicator alert: {log_error}")
                            else:
                                if key_alert in missing_indicator_alerts:
                                    missing_indicator_alerts.discard(key_alert)
                        except Exception as e:
                            logger.error(f"Error creating indicators snapshot: {e}")
                        
                        # Log signal detection (will be updated with execution result)
                        signal_log = {
                            "id": str(uuid.uuid4()),
                            "timestamp": datetime.now(timezone.utc).isoformat(),
                            "strategy_name": strategy_name,
                            "symbol": trading_symbol,
                            "timeframe": default_timeframe,
                            "signal": signal,
                            "current_price": float(current_price),
                            "signal_executed": False,
                            "reason": "",
                            "indicators_snapshot": indicators_snapshot,
                            "has_position": has_position,
                            "position_count": len(positions),
                            "error_message": None,
                            "timeframes": _get_strategy_timeframes_list(strategy_name),
                        }
                        
                        # Execute trades based on signal
                        if signal == 'BUY' and not has_position:
                            # ========== CHECK POSITION LIMITS & CORRELATIONS & NEWS ==========
                            # 0. Check economic calendar (news filter) - PRIORITAIRE
                            if news_filter_enabled:
                                can_trade_news, news_reason = economic_calendar.can_trade_now(trading_symbol)
                                if not can_trade_news:
                                    logger.warning(f"📅 {news_reason} - Trade {trading_symbol} ignoré")
                                    signal_log["reason"] = news_reason
                                    signal_log["signal_executed"] = False
                                    signal_log["blocked_by"] = "economic_news"
                                    try:
                                        await save_signal_log_upsert(signal_log)
                                    except:
                                        pass
                                    continue
                            
                            # 1. Check maximum open trades limit
                            total_positions = await position_monitor.get_position_count()
                            if total_positions >= MAX_OPEN_TRADES:
                                logger.warning(f"⛔ Maximum {MAX_OPEN_TRADES} trades atteint ({total_positions} ouverts) - Trade {trading_symbol} ignoré")
                                signal_log["reason"] = f"⛔ Max {MAX_OPEN_TRADES} trades atteint"
                                signal_log["signal_executed"] = False
                                try:
                                    await save_signal_log_upsert(signal_log)
                                except:
                                    pass
                                continue
                            
                            # 2. Check if position already exists for this symbol (TRIPLE CHECK + SYNC)
                            # Force sync avant de vérifier (pour éviter les doublons)
                            await position_monitor.sync_positions_from_mt5(mt5, is_bridge)
                            
                            symbol_position_count = await position_monitor.get_position_count(trading_symbol)
                            if symbol_position_count > 0:
                                logger.warning(f"🚨 Position déjà ouverte sur {trading_symbol} ({symbol_position_count} position(s)) - Trade BLOQUÉ")
                                signal_log["reason"] = f"🚨 SÉCURITÉ: Position déjà ouverte sur {trading_symbol} ({symbol_position_count} position(s))"
                                signal_log["signal_executed"] = False
                                signal_log["blocked_by"] = "duplicate_position_check"
                                try:
                                    await save_signal_log_upsert(signal_log)
                                except:
                                    pass
                                continue
                            
                            # 3. Check correlation with open positions
                            open_symbols = await position_monitor.get_open_symbols()
                            can_trade, corr_reason = correlation_manager.can_open_trade(
                                trading_symbol, 
                                open_symbols, 
                                MAX_CORRELATED_TRADES
                            )
                            
                            if not can_trade:
                                logger.warning(f"⛔ {corr_reason} - Trade {trading_symbol} ignoré")
                                signal_log["reason"] = corr_reason
                                signal_log["signal_executed"] = False
                                try:
                                    await save_signal_log_upsert(signal_log)
                                except:
                                    pass
                                continue
                            
                            # 4. Apply risk multiplier based on correlations
                            risk_multiplier = correlation_manager.get_risk_multiplier(open_symbols)
                            if risk_multiplier < 1.0:
                                logger.info(f"📉 Risque réduit à {risk_multiplier*100:.0f}% en raison des corrélations")
                            
                            # ======= 5. VALIDATION MULTI-TIMEFRAME (MTF) H4 + M15 =======
                            logger.info(f"🔍 MTF: Validation du signal BUY pour {trading_symbol}...")
                            
                            # Fetch H4 and M15 data
                            mtf_data = await _fetch_mtf_data(mt5, trading_symbol, strategy_name, is_bridge)
                            
                            # Validate M15 signal with H4 confirmation (PERMISSIVE)
                            is_mtf_valid, mtf_reason = mtf_analysis.validate_m15_signal(
                                'BUY', 
                                mtf_data['h4'], 
                                mtf_data['m15'],  # Using M15 as signal timeframe
                                mtf_data['indicators_h4'], 
                                mtf_data['indicators_m15']
                            )
                            
                            # MTF validation is now permissive - should rarely block
                            if not is_mtf_valid:
                                logger.warning(f"⛔ MTF: {mtf_reason} - Trade BUY {trading_symbol} rejeté")
                                signal_log["reason"] = mtf_reason
                                signal_log["signal_executed"] = False
                                signal_log["blocked_by"] = "mtf_validation"
                                try:
                                    await save_signal_log_upsert(signal_log)
                                except:
                                    pass
                                continue
                            else:
                                logger.info(f"✅ MTF: {mtf_reason}")
                            # =========================================================
                            
                            # Risk-based position sizing
                            pip_value, pip_value_per_lot = _get_symbol_pip_config(trading_symbol)
                            atr_value = df.iloc[current_index].get('atr', np.nan)
                            
                            # 🎯 CALCUL SL/TP DYNAMIQUE (RR basé sur zones SMC)
                            sl_tp = None
                            atr_val = atr_value if pd.notna(atr_value) and atr_value > 0 else current_price * 0.01
                            
                            # Toutes les stratégies SMC utilisent maintenant SMC_ICT_LIQUIDITY
                            if strategy_name in ["SMC_ICT", "SMC_ICT_BOOST", "SMC_ICT_BEST", "SMC_ICT_LIQUIDITY"]:
                                atr_val = atr_value if pd.notna(atr_value) and atr_value > 0 else current_price * 0.01
                                
                                # ✅ CALCUL ENTRÉE LIMIT (comme backtest)
                                entry_price_calc = current_price
                                order_type = 'MARKET'
                                if df_m5 is not None and len(df_m5) > 20:
                                    try:
                                        entry_price_calc, order_type = smc_ict_liquidity.calculate_limit_entry(
                                            'BUY', current_price, df, df_m5, current_index, trading_symbol
                                        )
                                        if order_type == 'LIMIT':
                                            logger.info(f"📍 LIMIT BUY entry: {entry_price_calc:.5f} (vs market {current_price:.5f})")
                                    except Exception as e:
                                        logger.warning(f"⚠️ LIMIT calc failed: {e}, using MARKET")
                                        entry_price_calc = current_price
                                        order_type = 'MARKET'
                                
                                sl_tp = smc_ict_liquidity.calculate_sl_tp(
                                    'BUY', entry_price_calc, atr_val, {},
                                    symbol=trading_symbol, df=df, index=current_index
                                )
                                
                                if sl_tp['valid']:
                                    stop_loss_price = sl_tp['sl']
                                    take_profit_price = float(sl_tp['tp2'])
                                    signal_log["rr_ratio"] = float(sl_tp['rr_ratio'])
                                    signal_log["sl_source"] = sl_tp.get('sl_source', 'LIQUIDITY')
                                    signal_log["tp_source"] = sl_tp.get('tp2_source', 'N/A')
                                    signal_log["entry_type"] = order_type
                                    logger.info(f"💧 SMC_ICT_LIQUIDITY BUY ({order_type}): SL={stop_loss_price:.5f} TP={take_profit_price:.5f} RR=1:{sl_tp['rr_ratio']}")
                                else:
                                    logger.error(f"❌ SMC_ICT_LIQUIDITY BUY: {sl_tp['rejection_reason']}")
                                    signal_log["reason"] = sl_tp['rejection_reason']
                                    signal_log["signal_executed"] = False
                                    signal_log["blocked_by"] = "sl_validation"
                                    try:
                                        await save_signal_log_upsert(signal_log)
                                    except:
                                        pass
                                    continue
                            
                            # SL/TP déjà calculé dynamiquement par SMC_ICT_LIQUIDITY
                            
                            stop_loss_price = _round_price_for_symbol(stop_loss_price, trading_symbol)
                            take_profit_price = _round_price_for_symbol(take_profit_price, trading_symbol)

                            # 🎯 APPLIQUER LA RÈGLE DE RISQUE ADAPTATIVE UNIVERSELLE
                            # 0.5% en drawdown, 1.0% en positif (TOUS LES ACTIFS)
                            adaptive_risk_decimal, risk_status = _apply_adaptive_risk(
                                account_balance, initial_balance, risk_decimal, trading_symbol
                            )
                            
                            # 💰 CALCUL DU RISQUE EN EUROS (la vraie valeur à risquer)
                            # C'EST LE MONTANT EXACT QU'ON VEUT RISQUER!
                            risk_amount_euros = account_balance * adaptive_risk_decimal * risk_multiplier
                            
                            # 🎯 CALCUL DU LOT SIZE BASÉ SUR LE RISQUE EN EUROS
                            # Formule: lot_size = risk_euros / (SL_distance_in_price × value_per_lot_per_point)
                            sl_distance_price = abs(current_price - stop_loss_price)
                            
                            if sl_distance_price <= 0:
                                sl_distance_price = current_price * 0.01  # Fallback 1%
                            
                            symbol_upper = trading_symbol.upper()
                            
                            # 🎯 CALCUL ADAPTÉ PAR TYPE D'ACTIF
                            if "XAG" in symbol_upper or "SILVER" in symbol_upper:
                                # XAGUSD (Silver): 1 lot = 5000 oz
                                value_per_lot_per_point = 5000.0
                                raw_lot_size = risk_amount_euros / (sl_distance_price * value_per_lot_per_point)
                                actual_risk_euros_calc = lambda lot: lot * sl_distance_price * value_per_lot_per_point
                                
                            elif "XAU" in symbol_upper or "GOLD" in symbol_upper:
                                # XAUUSD: Calcul simple par point
                                # 1 lot = 100 oz, 1 point = 100€
                                value_per_lot_per_point = 100.0
                                raw_lot_size = risk_amount_euros / (sl_distance_price * value_per_lot_per_point)
                                actual_risk_euros_calc = lambda lot: lot * sl_distance_price * value_per_lot_per_point
                                
                            elif "US100" in symbol_upper or "NAS100" in symbol_upper:
                                # US100/NASDAQ: Calcul simple par point
                                # 1 point = 20€ par lot
                                value_per_lot_per_point = 20.0
                                raw_lot_size = risk_amount_euros / (sl_distance_price * value_per_lot_per_point)
                                actual_risk_euros_calc = lambda lot: lot * sl_distance_price * value_per_lot_per_point
                                
                            elif "US30" in symbol_upper:
                                # US30/DOW JONES: Calcul simple par point
                                # 1 point = 10€ par lot
                                value_per_lot_per_point = 10.0
                                raw_lot_size = risk_amount_euros / (sl_distance_price * value_per_lot_per_point)
                                actual_risk_euros_calc = lambda lot: lot * sl_distance_price * value_per_lot_per_point
                                
                            elif "US500" in symbol_upper or "SPX500" in symbol_upper:
                                # US500/S&P 500: Calcul simple par point
                                # 1 point = 50€ par lot
                                value_per_lot_per_point = 50.0
                                raw_lot_size = risk_amount_euros / (sl_distance_price * value_per_lot_per_point)
                                actual_risk_euros_calc = lambda lot: lot * sl_distance_price * value_per_lot_per_point
                                
                            elif "BTC" in symbol_upper or "ETH" in symbol_upper:
                                # BTCUSD: Calcul simple par point
                                # 1 lot = 1 BTC, 1 point = 1€
                                value_per_lot_per_point = 1.0
                                raw_lot_size = risk_amount_euros / (sl_distance_price * value_per_lot_per_point)
                                actual_risk_euros_calc = lambda lot: lot * sl_distance_price * value_per_lot_per_point
                                
                            else:
                                # FOREX: Calcul basé sur les PIPS
                                # 1 pip = 10€ par lot (standard), mais distance est en points!
                                if "JPY" in symbol_upper:
                                    pip_value = 0.01  # 1 pip JPY = 0.01
                                else:
                                    pip_value = 0.0001  # 1 pip = 0.0001
                                
                                pip_value_per_lot = 10.0  # 1 pip = 10€ par lot
                                sl_distance_pips = sl_distance_price / pip_value
                                raw_lot_size = risk_amount_euros / (sl_distance_pips * pip_value_per_lot)
                                actual_risk_euros_calc = lambda lot: lot * sl_distance_pips * pip_value_per_lot
                            
                            # ⚠️ SÉCURITÉ: Limites de lots raisonnables
                            max_lot_allowed = 10.0  # Maximum 10 lots (sécurité)
                            lot_size = max(0.01, min(raw_lot_size, max_lot_allowed))
                            lot_size = round(lot_size, 2)
                            if lot_size < 0.01:
                                lot_size = 0.01
                            
                            # Calculer le risque RÉEL avec le lot ajusté
                            actual_risk_euros = actual_risk_euros_calc(lot_size)
                            
                            # 🚨 TOUTES STRATÉGIES: RISQUE MAX 1% STRICT (jamais 1.01%)
                            if True:  # Appliqué à toutes les stratégies
                                actual_risk_pct = (actual_risk_euros / account_balance) * 100
                                MAX_RISK_PCT = 1.0  # 1% maximum
                                
                                # Réduire le lot si risque > 1%
                                while actual_risk_pct > MAX_RISK_PCT and lot_size > 0.01:
                                    lot_size = round(lot_size - 0.01, 2)
                                    actual_risk_euros = actual_risk_euros_calc(lot_size)
                                    actual_risk_pct = (actual_risk_euros / account_balance) * 100
                                
                                if actual_risk_pct > MAX_RISK_PCT:
                                    # Si lot minimum (0.01) et risque < 1.5%, autoriser quand même
                                    if lot_size <= 0.01 and actual_risk_pct <= 1.5:
                                        logger.warning(f"⚠️ {strategy_name}: Risque {actual_risk_pct:.3f}% > 1% mais lot minimum - AUTORISÉ")
                                    else:
                                        logger.error(f"🚨 {strategy_name}: Risque {actual_risk_pct:.3f}% > 1% - TRADE BLOQUÉ")
                                        signal_log["reason"] = f"❌ Risque {actual_risk_pct:.3f}% > 1% MAX"
                                        signal_log["signal_executed"] = False
                                        signal_log["blocked_by"] = "risk_exceeded_1_percent"
                                        try:
                                            await save_signal_log_upsert(signal_log)
                                        except:
                                            pass
                                        continue
                                
                                logger.info(f"✅ {strategy_name}: Risque vérifié = {actual_risk_pct:.3f}%")
                            
                            # 📊 LOG DÉTAILLÉ DU CALCUL
                            logger.info(f"💰 Calcul Lot Size pour {trading_symbol}:")
                            logger.info(f"   Compte: {account_balance:.2f}€ (Status: {risk_status.upper()})")
                            logger.info(f"   Risque cible: {adaptive_risk_decimal*100:.2f}% = {risk_amount_euros:.2f}€")
                            logger.info(f"   SL Distance: {sl_distance_price:.5f} points")
                            logger.info(f"   Lot calculé: {raw_lot_size:.4f} → Appliqué: {lot_size:.2f}")
                            logger.info(f"   Risque RÉEL: {actual_risk_euros:.2f}€ ({(actual_risk_euros/account_balance)*100:.4f}%)")

                            signal_log["reason"] = (
                                f"BUY signal - lot {lot_size:.2f}, SL {stop_loss_price}, TP {take_profit_price}"
                            )
                            signal_log["signal_executed"] = True  # Will be updated if execution fails
                            signal_log["lot_size"] = float(lot_size)
                            signal_log["risk_amount"] = float(round(risk_amount_euros, 2))
                            signal_log["account_balance"] = float(round(account_balance, 2))
                            signal_log["stop_loss_price"] = float(stop_loss_price)
                            signal_log["take_profit_price"] = float(take_profit_price)
                            signal_log["entry_price"] = float(current_price)
                            signal_log["risk_percent"] = float(round(adaptive_risk_decimal * 100, 4))
                            signal_log["risk_status"] = risk_status  # "drawdown"/"positif"/"standard"
                            signal_log["actual_risk_euros"] = float(round(actual_risk_euros, 2))  # Risque réel

                            try:
                                logger.info("=" * 80)
                                logger.info(f"📈 BUY SIGNAL DETECTED for {trading_symbol}")
                                logger.info(f"   Strategy: {strategy_name}")
                                logger.info(f"   Current Price: {current_price}")
                                logger.info(f"   Account Balance: {account_balance:.2f}")
                                logger.info(f"   Risk Status: {risk_status.upper()}")
                                logger.info(f"   Risk per Trade: {adaptive_risk_decimal*100:.2f}% ({risk_amount_euros:.2f}€)")
                                logger.info(f"   Lot Size: {lot_size:.2f}")
                                logger.info(f"   Stop Loss: {stop_loss_price}")
                                logger.info(f"   Take Profit: {take_profit_price}")
                                logger.info("=" * 80)

                                # Verify MT5 connection
                                if is_real:
                                    is_bridge_check = _is_bridge_module(mt5)
                                    if is_bridge_check:
                                        account_info_check = mt5.get_account_info()
                                        if not account_info_check or not account_info_check.get("success"):
                                            logger.warning("⚠️ MT5 Bridge connection lost, attempting reconnect...")
                                            mt5, is_real, error = get_mt5_connection(force_reconnect=True)
                                            if not is_real:
                                                logger.error(f"❌ Failed to reconnect: {error}")
                                                continue
                                    else:
                                        account_info_check = mt5.account_info()
                                        if account_info_check is None:
                                            logger.warning("⚠️ MT5 connection lost, attempting reconnect...")
                                            mt5, is_real, error = get_mt5_connection(force_reconnect=True)
                                            if not is_real:
                                                logger.error(f"❌ Failed to reconnect: {error}")
                                                continue

                                # Use the appropriate MT5 module
                                mt5_module = mt5 if is_real else mt5_mock

                                # Adjust lot size to broker limits if available
                                if is_real:
                                    is_bridge_symbol = _is_bridge_module(mt5)
                                    if is_bridge_symbol:
                                        symbol_info_dict = mt5.get_symbol_info(trading_symbol)
                                        if symbol_info_dict and symbol_info_dict.get("success"):
                                            try:
                                                min_volume = float(symbol_info_dict.get("volume_min", 0.01) or 0.01)
                                            except (TypeError, ValueError):
                                                min_volume = 0.01
                                            lot_size = max(min_volume, lot_size)
                                    else:
                                        symbol_info = mt5.symbol_info(trading_symbol)
                                        if symbol_info:
                                            try:
                                                min_volume = float(getattr(symbol_info, 'volume_min', 0.01) or 0.01)
                                                max_volume = float(getattr(symbol_info, 'volume_max', lot_size) or lot_size)
                                                volume_step = float(getattr(symbol_info, 'volume_step', 0.01) or 0.01)
                                            except (TypeError, ValueError):
                                                min_volume = 0.01
                                                max_volume = lot_size
                                                volume_step = 0.01
                                            lot_size = max(min_volume, min(lot_size, max_volume))
                                            if volume_step > 0:
                                                lot_size = round(round(lot_size / volume_step) * volume_step, 2)

                                lot_size = max(0.01, round(lot_size, 2))
                                signal_log["lot_size"] = float(lot_size)

                                # 🔄 RECALCUL SL/TP BASÉ SUR PRIX ACTUEL (évite les SL trop proches)
                                tick = _get_tick_data(mt5_module, trading_symbol)
                                if tick:
                                    actual_price = tick.ask if hasattr(tick, 'ask') else current_price
                                    sl_distance_original = abs(current_price - stop_loss_price)
                                    tp_distance_original = abs(take_profit_price - current_price)
                                    
                                    # Recalculer SL/TP avec le prix actuel
                                    stop_loss_price = actual_price - sl_distance_original  # BUY: SL en dessous
                                    take_profit_price = actual_price + tp_distance_original  # BUY: TP au dessus
                                    current_price = actual_price
                                    
                                    logger.info(f"🔄 SL/TP recalculés sur prix actuel {actual_price:.5f}")
                                    logger.info(f"   Nouveau SL: {stop_loss_price:.5f}, TP: {take_profit_price:.5f}")
                                
                                # 🛡️ PROTECTION 1: Vérifier SL minimum (évite SL trop proche)
                                sl_distance_final = abs(current_price - stop_loss_price)
                                sl_pct = (sl_distance_final / current_price) * 100
                                MIN_SL_PCT = 0.05  # Minimum 0.05% de distance SL
                                if sl_pct < MIN_SL_PCT:
                                    logger.error(f"🚨 SL trop proche: {sl_pct:.4f}% < {MIN_SL_PCT}% - TRADE BLOQUÉ")
                                    signal_log["reason"] = f"❌ SL trop proche ({sl_pct:.4f}% < {MIN_SL_PCT}%)"
                                    signal_log["signal_executed"] = False
                                    signal_log["blocked_by"] = "sl_too_close"
                                    try:
                                        await save_signal_log_upsert(signal_log)
                                    except:
                                        pass
                                    continue
                                
                                # 🛡️ PROTECTION 2: Pas de position existante sur ce symbole
                                existing_positions = _get_positions(mt5_module, symbol=trading_symbol)
                                if existing_positions and len(existing_positions) > 0:
                                    logger.warning(f"⚠️ Position existante sur {trading_symbol} - TRADE BLOQUÉ")
                                    signal_log["reason"] = f"❌ Position déjà ouverte sur {trading_symbol}"
                                    signal_log["signal_executed"] = False
                                    signal_log["blocked_by"] = "existing_position"
                                    try:
                                        await save_signal_log_upsert(signal_log)
                                    except:
                                        pass
                                    continue
                                
                                # 🛡️ PROTECTION 3: RR minimum 1.5
                                tp_distance = abs(take_profit_price - current_price)
                                sl_distance_check = abs(current_price - stop_loss_price)
                                rr_actual = tp_distance / sl_distance_check if sl_distance_check > 0 else 0
                                MIN_RR = 1.5
                                if rr_actual < MIN_RR:
                                    logger.warning(f"⚠️ RR trop faible: {rr_actual:.1f} < {MIN_RR} - TRADE BLOQUÉ")
                                    signal_log["reason"] = f"❌ RR trop faible ({rr_actual:.1f} < {MIN_RR})"
                                    signal_log["signal_executed"] = False
                                    signal_log["blocked_by"] = "rr_too_low"
                                    try:
                                        await save_signal_log_upsert(signal_log)
                                    except:
                                        pass
                                    continue

                                # Execute order using the new function
                                result = execute_mt5_order(
                                    mt5_module=mt5_module,
                                    symbol=trading_symbol,
                                    signal='BUY',
                                    volume=lot_size,
                                    entry_price=float(current_price),
                                    stop_loss=stop_loss_price,
                                    take_profit=take_profit_price,
                                    strategy_name=strategy_name
                                )

                                if result:
                                    trades_executed += 1
                                    executed_volume = float(result.get('volume', lot_size))
                                    signal_log["signal_executed"] = True
                                    signal_log["lot_size"] = float(round(executed_volume, 2))
                                    signal_log["stop_loss_price"] = float(result.get('stop_loss', stop_loss_price))
                                    signal_log["take_profit_price"] = float(result.get('take_profit', take_profit_price))
                                    signal_log["entry_price"] = float(result.get('entry_price', current_price))
                                    signal_log["reason"] = (
                                        f"✅ BUY ORDER EXECUTED - Ticket: {result.get('ticket', 'N/A')}, Volume: {executed_volume:.2f}"
                                    )
                                    logger.info(f"✅✅✅ BUY ORDER EXECUTED SUCCESSFULLY ✅✅✅")
                                    logger.info(f"   Strategy: {strategy_name}")
                                    logger.info(f"   Symbol: {trading_symbol}")
                                    logger.info(f"   Ticket: {result.get('ticket', 'N/A')}")
                                    logger.info(f"   Volume: {executed_volume:.2f} lots")
                                    
                                    # 📝 LOG TRADE EXÉCUTÉ DANS FICHIER
                                    try:
                                        trade_reasons = signal_log.get('details', {}).get('reasons', [])
                                        if not trade_reasons:
                                            trade_reasons = [f"Signal {strategy_name}", f"Confidence: {confidence:.1f}%"]
                                        executed_trades_logger.log_trade(
                                            symbol=trading_symbol,
                                            direction='BUY',
                                            entry_price=float(result.get('entry_price', current_price)),
                                            sl=float(result.get('stop_loss', stop_loss_price)),
                                            tp=float(result.get('take_profit', take_profit_price)),
                                            lot_size=executed_volume,
                                            strategy=strategy_name,
                                            reasons=trade_reasons,
                                            confidence=confidence,
                                            ticket=result.get('ticket', 0),
                                            additional_info={
                                                'risk_status': risk_status,
                                                'risk_amount': risk_amount_euros,
                                                'account_balance': account_balance
                                            }
                                        )
                                    except Exception as log_err:
                                        logger.error(f"Error logging trade: {log_err}")
                                    
                                    # ✅ FIRE & FORGET - MT5 gère SL/TP automatiquement
                                    # Pas de gestion partielle nécessaire
                                    
                                    # Synchronize positions after trade execution
                                    await position_monitor.sync_positions_from_mt5(mt5, is_bridge)
                                    total_pos = await position_monitor.get_position_count()
                                    logger.info(f"📊 Total positions après trade: {total_pos}/{MAX_OPEN_TRADES}")
                                    
                                    # ⚠️ SÉCURITÉ: Attendre 3 secondes après un trade pour éviter les doublons
                                    logger.info("⏳ Délai de sécurité (3s) pour éviter les trades en cascade...")
                                    await asyncio.sleep(3)
                                else:
                                    signal_log["signal_executed"] = False
                                    signal_log["reason"] = "❌ Failed to execute BUY order - Order execution returned None"
                                    logger.error(f"❌ Failed to execute BUY order for {strategy_name} on {trading_symbol}")

                            except Exception as e:
                                signal_log["signal_executed"] = False
                                signal_log["error_message"] = str(e)
                                signal_log["reason"] = f"❌ Error executing BUY order: {str(e)}"
                                logger.error(f"Error executing BUY order: {e}")
                                import traceback
                                logger.error(traceback.format_exc())

                            # Save signal log to database
                            try:
                                await save_signal_log_upsert(signal_log)
                                execution_status = "✅ EXECUTED" if signal_log.get('signal_executed') else "❌ NOT EXECUTED"
                                logger.info(f"📝 Signal log saved: {signal_log.get('symbol')} {signal_log.get('signal')} - {execution_status}")
                            except Exception as e:
                                logger.error(f"❌ Error saving signal log to database: {e}")
                                import traceback
                                logger.error(traceback.format_exc())
                        
                        elif signal == 'BUY' and has_position:
                            # ⚠️ ATTENTION : Ne PAS ouvrir de nouvelle position si une existe déjà
                            # On ignore ce signal pour éviter d'ouvrir plusieurs positions sur le même symbole
                            signal_log["reason"] = f"⚠️ BUY signal ignored - Position(s) already open on {trading_symbol}"
                            signal_log["signal_executed"] = False
                            logger.warning(f"⚠️ BUY signal ignored - {len(positions)} position(s) already open on {trading_symbol}")
                        
                        elif signal == 'SELL' and not has_position:
                            # ========== OPEN SHORT POSITION (SELL) ==========
                            # 0. Check economic calendar (news filter) - PRIORITAIRE
                            if news_filter_enabled:
                                can_trade_news, news_reason = economic_calendar.can_trade_now(trading_symbol)
                                if not can_trade_news:
                                    logger.warning(f"📅 {news_reason} - Trade {trading_symbol} ignoré")
                                    signal_log["reason"] = news_reason
                                    signal_log["signal_executed"] = False
                                    signal_log["blocked_by"] = "economic_news"
                                    try:
                                        await save_signal_log_upsert(signal_log)
                                    except:
                                        pass
                                    continue
                            
                            # Same checks as BUY
                            total_positions = await position_monitor.get_position_count()
                            if total_positions >= MAX_OPEN_TRADES:
                                logger.warning(f"⛔ Maximum {MAX_OPEN_TRADES} trades atteint ({total_positions} ouverts) - Trade {trading_symbol} ignoré")
                                signal_log["reason"] = f"⛔ Max {MAX_OPEN_TRADES} trades atteint"
                                signal_log["signal_executed"] = False
                                try:
                                    await save_signal_log_upsert(signal_log)
                                except:
                                    pass
                                continue
                            
                            # Force sync avant de vérifier (pour éviter les doublons)
                            await position_monitor.sync_positions_from_mt5(mt5, is_bridge)
                            
                            symbol_position_count = await position_monitor.get_position_count(trading_symbol)
                            if symbol_position_count > 0:
                                logger.warning(f"🚨 Position déjà ouverte sur {trading_symbol} ({symbol_position_count} position(s)) - Trade BLOQUÉ")
                                signal_log["reason"] = f"🚨 SÉCURITÉ: Position déjà ouverte sur {trading_symbol} ({symbol_position_count} position(s))"
                                signal_log["signal_executed"] = False
                                signal_log["blocked_by"] = "duplicate_position_check"
                                try:
                                    await save_signal_log_upsert(signal_log)
                                except:
                                    pass
                                continue
                            
                            open_symbols = await position_monitor.get_open_symbols()
                            can_trade, corr_reason = correlation_manager.can_open_trade(
                                trading_symbol, 
                                open_symbols, 
                                MAX_CORRELATED_TRADES
                            )
                            
                            if not can_trade:
                                logger.warning(f"⛔ {corr_reason} - Trade {trading_symbol} ignoré")
                                signal_log["reason"] = corr_reason
                                signal_log["signal_executed"] = False
                                try:
                                    await save_signal_log_upsert(signal_log)
                                except:
                                    pass
                                continue
                            
                            risk_multiplier = correlation_manager.get_risk_multiplier(open_symbols)
                            if risk_multiplier < 1.0:
                                logger.info(f"📉 Risque réduit à {risk_multiplier*100:.0f}% en raison des corrélations")
                            
                            # ======= 5. VALIDATION MULTI-TIMEFRAME (MTF) H4 + M15 =======
                            logger.info(f"🔍 MTF: Validation du signal SELL pour {trading_symbol}...")
                            
                            # Fetch H4 and M15 data
                            mtf_data = await _fetch_mtf_data(mt5, trading_symbol, strategy_name, is_bridge)
                            
                            # Validate M15 signal with H4 confirmation (PERMISSIVE)
                            is_mtf_valid, mtf_reason = mtf_analysis.validate_m15_signal(
                                'SELL', 
                                mtf_data['h4'], 
                                mtf_data['m15'],  # Using M15 as signal timeframe
                                mtf_data['indicators_h4'], 
                                mtf_data['indicators_m15']
                            )
                            
                            # MTF validation is now permissive - should rarely block
                            if not is_mtf_valid:
                                logger.warning(f"⛔ MTF: {mtf_reason} - Trade SELL {trading_symbol} rejeté")
                                signal_log["reason"] = mtf_reason
                                signal_log["signal_executed"] = False
                                signal_log["blocked_by"] = "mtf_validation"
                                try:
                                    await save_signal_log_upsert(signal_log)
                                except:
                                    pass
                                continue
                            else:
                                logger.info(f"✅ MTF: {mtf_reason}")
                            # =========================================================
                            
                            # Risk-based position sizing for SHORT
                            pip_value, pip_value_per_lot = _get_symbol_pip_config(trading_symbol)
                            atr_value = df.iloc[current_index].get('atr', np.nan)
                            
                            # 🎯 CALCUL SL/TP DYNAMIQUE (RR basé sur zones SMC)
                            sl_tp = None
                            atr_val = atr_value if pd.notna(atr_value) and atr_value > 0 else current_price * 0.01
                            
                            # Toutes les stratégies SMC utilisent maintenant SMC_ICT_LIQUIDITY
                            if strategy_name in ["SMC_ICT", "SMC_ICT_BOOST", "SMC_ICT_BEST", "SMC_ICT_LIQUIDITY"]:
                                atr_val = atr_value if pd.notna(atr_value) and atr_value > 0 else current_price * 0.01
                                
                                # ✅ CALCUL ENTRÉE LIMIT (comme backtest)
                                entry_price_calc = current_price
                                order_type = 'MARKET'
                                if df_m5 is not None and len(df_m5) > 20:
                                    try:
                                        entry_price_calc, order_type = smc_ict_liquidity.calculate_limit_entry(
                                            'SELL', current_price, df, df_m5, current_index, trading_symbol
                                        )
                                        if order_type == 'LIMIT':
                                            logger.info(f"📍 LIMIT SELL entry: {entry_price_calc:.5f} (vs market {current_price:.5f})")
                                    except Exception as e:
                                        logger.warning(f"⚠️ LIMIT calc failed: {e}, using MARKET")
                                        entry_price_calc = current_price
                                        order_type = 'MARKET'
                                
                                sl_tp = smc_ict_liquidity.calculate_sl_tp(
                                    'SELL', entry_price_calc, atr_val, {},
                                    symbol=trading_symbol, df=df, index=current_index
                                )
                                
                                if sl_tp['valid']:
                                    stop_loss_price = sl_tp['sl']
                                    take_profit_price = float(sl_tp['tp2'])
                                    signal_log["rr_ratio"] = float(sl_tp['rr_ratio'])
                                    signal_log["sl_source"] = sl_tp.get('sl_source', 'LIQUIDITY')
                                    signal_log["tp_source"] = sl_tp.get('tp2_source', 'N/A')
                                    signal_log["entry_type"] = order_type
                                    logger.info(f"💧 SMC_ICT_LIQUIDITY SELL ({order_type}): SL={stop_loss_price:.5f} TP={take_profit_price:.5f} RR=1:{sl_tp['rr_ratio']}")
                                else:
                                    logger.error(f"❌ SMC_ICT_LIQUIDITY SELL: {sl_tp['rejection_reason']}")
                                    signal_log["reason"] = sl_tp['rejection_reason']
                                    signal_log["signal_executed"] = False
                                    signal_log["blocked_by"] = "sl_validation"
                                    try:
                                        await save_signal_log_upsert(signal_log)
                                    except:
                                        pass
                                    continue
                            
                            # SL/TP déjà calculé dynamiquement par SMC_ICT_LIQUIDITY
                            
                            stop_loss_price = _round_price_for_symbol(stop_loss_price, trading_symbol)
                            take_profit_price = _round_price_for_symbol(take_profit_price, trading_symbol)

                            # 🎯 APPLIQUER LA RÈGLE DE RISQUE ADAPTATIVE UNIVERSELLE
                            # 0.5% en drawdown, 1.0% en positif (TOUS LES ACTIFS)
                            adaptive_risk_decimal, risk_status = _apply_adaptive_risk(
                                account_balance, initial_balance, risk_decimal, trading_symbol
                            )
                            
                            # 💰 CALCUL DU RISQUE EN EUROS (la vraie valeur à risquer)
                            # C'EST LE MONTANT EXACT QU'ON VEUT RISQUER!
                            risk_amount_euros = account_balance * adaptive_risk_decimal * risk_multiplier
                            
                            # 🎯 CALCUL DU LOT SIZE BASÉ SUR LE RISQUE EN EUROS
                            # Formule: lot_size = risk_euros / (SL_distance_in_price × value_per_lot_per_point)
                            sl_distance_price = abs(stop_loss_price - current_price)
                            
                            if sl_distance_price <= 0:
                                sl_distance_price = current_price * 0.01  # Fallback 1%
                            
                            symbol_upper = trading_symbol.upper()
                            
                            # 🎯 CALCUL ADAPTÉ PAR TYPE D'ACTIF
                            if "XAG" in symbol_upper or "SILVER" in symbol_upper:
                                # XAGUSD (Silver): 1 lot = 5000 oz
                                value_per_lot_per_point = 5000.0
                                raw_lot_size = risk_amount_euros / (sl_distance_price * value_per_lot_per_point)
                                actual_risk_euros_calc = lambda lot: lot * sl_distance_price * value_per_lot_per_point
                                
                            elif "XAU" in symbol_upper or "GOLD" in symbol_upper:
                                # XAUUSD: Calcul simple par point
                                # 1 lot = 100 oz, 1 point = 100€
                                value_per_lot_per_point = 100.0
                                raw_lot_size = risk_amount_euros / (sl_distance_price * value_per_lot_per_point)
                                actual_risk_euros_calc = lambda lot: lot * sl_distance_price * value_per_lot_per_point
                                
                            elif "US100" in symbol_upper or "NAS100" in symbol_upper:
                                # US100/NASDAQ: Calcul simple par point
                                # 1 point = 20€ par lot
                                value_per_lot_per_point = 20.0
                                raw_lot_size = risk_amount_euros / (sl_distance_price * value_per_lot_per_point)
                                actual_risk_euros_calc = lambda lot: lot * sl_distance_price * value_per_lot_per_point
                                
                            elif "US30" in symbol_upper:
                                # US30/DOW JONES: Calcul simple par point
                                # 1 point = 10€ par lot
                                value_per_lot_per_point = 10.0
                                raw_lot_size = risk_amount_euros / (sl_distance_price * value_per_lot_per_point)
                                actual_risk_euros_calc = lambda lot: lot * sl_distance_price * value_per_lot_per_point
                                
                            elif "US500" in symbol_upper or "SPX500" in symbol_upper:
                                # US500/S&P 500: Calcul simple par point
                                # 1 point = 50€ par lot
                                value_per_lot_per_point = 50.0
                                raw_lot_size = risk_amount_euros / (sl_distance_price * value_per_lot_per_point)
                                actual_risk_euros_calc = lambda lot: lot * sl_distance_price * value_per_lot_per_point
                                
                            elif "BTC" in symbol_upper or "ETH" in symbol_upper:
                                # BTCUSD: Calcul simple par point
                                # 1 lot = 1 BTC, 1 point = 1€
                                value_per_lot_per_point = 1.0
                                raw_lot_size = risk_amount_euros / (sl_distance_price * value_per_lot_per_point)
                                actual_risk_euros_calc = lambda lot: lot * sl_distance_price * value_per_lot_per_point
                                
                            else:
                                # FOREX: Calcul basé sur les PIPS
                                # 1 pip = 10€ par lot (standard), mais distance est en points!
                                if "JPY" in symbol_upper:
                                    pip_value = 0.01  # 1 pip JPY = 0.01
                                else:
                                    pip_value = 0.0001  # 1 pip = 0.0001
                                
                                pip_value_per_lot = 10.0  # 1 pip = 10€ par lot
                                sl_distance_pips = sl_distance_price / pip_value
                                raw_lot_size = risk_amount_euros / (sl_distance_pips * pip_value_per_lot)
                                actual_risk_euros_calc = lambda lot: lot * sl_distance_pips * pip_value_per_lot
                            
                            # ⚠️ SÉCURITÉ: Limites de lots raisonnables
                            max_lot_allowed = 10.0  # Maximum 10 lots (sécurité)
                            lot_size = max(0.01, min(raw_lot_size, max_lot_allowed))
                            lot_size = round(lot_size, 2)
                            if lot_size < 0.01:
                                lot_size = 0.01
                            
                            # Calculer le risque RÉEL avec le lot ajusté
                            actual_risk_euros = actual_risk_euros_calc(lot_size)
                            
                            # 🚨 TOUTES STRATÉGIES: RISQUE MAX 1% STRICT (jamais 1.01%)
                            if True:  # Appliqué à toutes les stratégies
                                actual_risk_pct = (actual_risk_euros / account_balance) * 100
                                MAX_RISK_PCT = 1.0  # 1% maximum
                                
                                # Réduire le lot si risque > 1%
                                while actual_risk_pct > MAX_RISK_PCT and lot_size > 0.01:
                                    lot_size = round(lot_size - 0.01, 2)
                                    actual_risk_euros = actual_risk_euros_calc(lot_size)
                                    actual_risk_pct = (actual_risk_euros / account_balance) * 100
                                
                                if actual_risk_pct > MAX_RISK_PCT:
                                    # Si lot minimum (0.01) et risque < 1.5%, autoriser quand même
                                    if lot_size <= 0.01 and actual_risk_pct <= 1.5:
                                        logger.warning(f"⚠️ {strategy_name}: Risque {actual_risk_pct:.3f}% > 1% mais lot minimum - AUTORISÉ")
                                    else:
                                        logger.error(f"🚨 {strategy_name}: Risque {actual_risk_pct:.3f}% > 1% - TRADE BLOQUÉ")
                                        signal_log["reason"] = f"❌ Risque {actual_risk_pct:.3f}% > 1% MAX"
                                        signal_log["signal_executed"] = False
                                        signal_log["blocked_by"] = "risk_exceeded_1_percent"
                                        try:
                                            await save_signal_log_upsert(signal_log)
                                        except:
                                            pass
                                        continue
                                
                                logger.info(f"✅ {strategy_name}: Risque vérifié = {actual_risk_pct:.3f}%")
                            
                            # 📊 LOG DÉTAILLÉ DU CALCUL
                            logger.info(f"💰 Calcul Lot Size pour {trading_symbol} (SELL):")
                            logger.info(f"   Compte: {account_balance:.2f}€ (Status: {risk_status.upper()})")
                            logger.info(f"   Risque cible: {adaptive_risk_decimal*100:.2f}% = {risk_amount_euros:.2f}€")
                            logger.info(f"   SL Distance: {sl_distance_price:.5f} points")
                            logger.info(f"   Lot calculé: {raw_lot_size:.4f} → Appliqué: {lot_size:.2f}")
                            logger.info(f"   Risque RÉEL: {actual_risk_euros:.2f}€ ({(actual_risk_euros/account_balance)*100:.4f}%)")

                            signal_log["reason"] = (
                                f"SELL signal (SHORT) - lot {lot_size:.2f}, SL {stop_loss_price}, TP {take_profit_price}"
                            )
                            signal_log["signal_executed"] = True
                            signal_log["lot_size"] = float(lot_size)
                            signal_log["risk_amount"] = float(round(risk_amount_euros, 2))
                            signal_log["account_balance"] = float(round(account_balance, 2))
                            signal_log["stop_loss_price"] = float(stop_loss_price)
                            signal_log["take_profit_price"] = float(take_profit_price)
                            signal_log["entry_price"] = float(current_price)
                            signal_log["risk_percent"] = float(round(adaptive_risk_decimal * 100, 4))
                            signal_log["risk_status"] = risk_status  # "drawdown"/"positif"/"standard"
                            signal_log["actual_risk_euros"] = float(round(actual_risk_euros, 2))  # Risque réel

                            try:
                                logger.info("=" * 80)
                                logger.info(f"📉 SELL (SHORT) SIGNAL DETECTED for {trading_symbol}")
                                logger.info(f"   Strategy: {strategy_name}")
                                logger.info(f"   Current Price: {current_price}")
                                logger.info(f"   Account Balance: {account_balance:.2f}")
                                logger.info(f"   Risk Status: {risk_status.upper()}")
                                logger.info(f"   Risk per Trade: {adaptive_risk_decimal*100:.2f}% ({risk_amount_euros:.2f}€)")
                                logger.info(f"   Lot Size: {lot_size:.2f}")
                                logger.info(f"   Stop Loss: {stop_loss_price}")
                                logger.info(f"   Take Profit: {take_profit_price}")
                                logger.info("=" * 80)

                                # Verify MT5 connection
                                if is_real:
                                    is_bridge_check = _is_bridge_module(mt5)
                                    if is_bridge_check:
                                        account_info_check = mt5.get_account_info()
                                        if not account_info_check or not account_info_check.get("success"):
                                            logger.warning("⚠️ MT5 Bridge connection lost, attempting reconnect...")
                                            mt5, is_real, error = get_mt5_connection(force_reconnect=True)
                                            if not is_real:
                                                logger.error(f"❌ Failed to reconnect: {error}")
                                                continue
                                    else:
                                        account_info_check = mt5.account_info()
                                        if account_info_check is None:
                                            logger.warning("⚠️ MT5 connection lost, attempting reconnect...")
                                            mt5, is_real, error = get_mt5_connection(force_reconnect=True)
                                            if not is_real:
                                                logger.error(f"❌ Failed to reconnect: {error}")
                                                continue

                                mt5_module = mt5 if is_real else mt5_mock

                                # Adjust lot size to broker limits if available
                                if is_real:
                                    is_bridge_symbol = _is_bridge_module(mt5)
                                    if is_bridge_symbol:
                                        symbol_info_dict = mt5.get_symbol_info(trading_symbol)
                                        if symbol_info_dict and symbol_info_dict.get("success"):
                                            try:
                                                min_volume = float(symbol_info_dict.get("volume_min", 0.01) or 0.01)
                                            except (TypeError, ValueError):
                                                min_volume = 0.01
                                            lot_size = max(min_volume, lot_size)
                                    else:
                                        symbol_info = mt5.symbol_info(trading_symbol)
                                        if symbol_info:
                                            try:
                                                min_volume = float(getattr(symbol_info, 'volume_min', 0.01) or 0.01)
                                                max_volume = float(getattr(symbol_info, 'volume_max', lot_size) or lot_size)
                                                volume_step = float(getattr(symbol_info, 'volume_step', 0.01) or 0.01)
                                            except (TypeError, ValueError):
                                                min_volume = 0.01
                                                max_volume = lot_size
                                                volume_step = 0.01
                                            lot_size = max(min_volume, min(lot_size, max_volume))
                                            if volume_step > 0:
                                                lot_size = round(round(lot_size / volume_step) * volume_step, 2)

                                lot_size = max(0.01, round(lot_size, 2))
                                signal_log["lot_size"] = float(lot_size)

                                # 🔄 RECALCUL SL/TP BASÉ SUR PRIX ACTUEL (évite les SL trop proches)
                                tick = _get_tick_data(mt5_module, trading_symbol)
                                if tick:
                                    actual_price = tick.bid if hasattr(tick, 'bid') else current_price
                                    sl_distance_original = abs(stop_loss_price - current_price)
                                    tp_distance_original = abs(current_price - take_profit_price)
                                    
                                    # Recalculer SL/TP avec le prix actuel
                                    stop_loss_price = actual_price + sl_distance_original  # SELL: SL au dessus
                                    take_profit_price = actual_price - tp_distance_original  # SELL: TP en dessous
                                    current_price = actual_price
                                    
                                    logger.info(f"🔄 SL/TP recalculés sur prix actuel {actual_price:.5f}")
                                    logger.info(f"   Nouveau SL: {stop_loss_price:.5f}, TP: {take_profit_price:.5f}")
                                
                                # 🛡️ PROTECTION 1: Vérifier SL minimum (évite SL trop proche)
                                sl_distance_final = abs(stop_loss_price - current_price)
                                sl_pct = (sl_distance_final / current_price) * 100
                                MIN_SL_PCT = 0.05  # Minimum 0.05% de distance SL
                                if sl_pct < MIN_SL_PCT:
                                    logger.error(f"🚨 SL trop proche: {sl_pct:.4f}% < {MIN_SL_PCT}% - TRADE BLOQUÉ")
                                    signal_log["reason"] = f"❌ SL trop proche ({sl_pct:.4f}% < {MIN_SL_PCT}%)"
                                    signal_log["signal_executed"] = False
                                    signal_log["blocked_by"] = "sl_too_close"
                                    try:
                                        await save_signal_log_upsert(signal_log)
                                    except:
                                        pass
                                    continue
                                
                                # 🛡️ PROTECTION 2: Pas de position existante sur ce symbole
                                existing_positions = _get_positions(mt5_module, symbol=trading_symbol)
                                if existing_positions and len(existing_positions) > 0:
                                    logger.warning(f"⚠️ Position existante sur {trading_symbol} - TRADE BLOQUÉ")
                                    signal_log["reason"] = f"❌ Position déjà ouverte sur {trading_symbol}"
                                    signal_log["signal_executed"] = False
                                    signal_log["blocked_by"] = "existing_position"
                                    try:
                                        await save_signal_log_upsert(signal_log)
                                    except:
                                        pass
                                    continue
                                
                                # 🛡️ PROTECTION 3: RR minimum 1.5
                                tp_distance = abs(current_price - take_profit_price)
                                sl_distance_check = abs(stop_loss_price - current_price)
                                rr_actual = tp_distance / sl_distance_check if sl_distance_check > 0 else 0
                                MIN_RR = 1.5
                                if rr_actual < MIN_RR:
                                    logger.warning(f"⚠️ RR trop faible: {rr_actual:.1f} < {MIN_RR} - TRADE BLOQUÉ")
                                    signal_log["reason"] = f"❌ RR trop faible ({rr_actual:.1f} < {MIN_RR})"
                                    signal_log["signal_executed"] = False
                                    signal_log["blocked_by"] = "rr_too_low"
                                    try:
                                        await save_signal_log_upsert(signal_log)
                                    except:
                                        pass
                                    continue

                                # Execute SHORT order
                                result = execute_mt5_order(
                                    mt5_module=mt5_module,
                                    symbol=trading_symbol,
                                    signal='SELL',
                                    volume=lot_size,
                                    entry_price=float(current_price),
                                    stop_loss=stop_loss_price,
                                    take_profit=take_profit_price,
                                    strategy_name=strategy_name
                                )

                                if result:
                                    trades_executed += 1
                                    executed_volume = float(result.get('volume', lot_size))
                                    signal_log["signal_executed"] = True
                                    signal_log["lot_size"] = float(round(executed_volume, 2))
                                    signal_log["stop_loss_price"] = float(result.get('stop_loss', stop_loss_price))
                                    signal_log["take_profit_price"] = float(result.get('take_profit', take_profit_price))
                                    signal_log["entry_price"] = float(result.get('entry_price', current_price))
                                    signal_log["reason"] = (
                                        f"✅ SELL (SHORT) ORDER EXECUTED - Ticket: {result.get('ticket', 'N/A')}, Volume: {executed_volume:.2f}"
                                    )
                                    logger.info(f"✅✅✅ SELL (SHORT) ORDER EXECUTED SUCCESSFULLY ✅✅✅")
                                    logger.info(f"   Strategy: {strategy_name}")
                                    logger.info(f"   Symbol: {trading_symbol}")
                                    logger.info(f"   Ticket: {result.get('ticket', 'N/A')}")
                                    logger.info(f"   Volume: {executed_volume:.2f} lots")
                                    
                                    # 📝 LOG TRADE EXÉCUTÉ DANS FICHIER
                                    try:
                                        trade_reasons = signal_log.get('details', {}).get('reasons', [])
                                        if not trade_reasons:
                                            trade_reasons = [f"Signal {strategy_name}", f"Confidence: {confidence:.1f}%"]
                                        executed_trades_logger.log_trade(
                                            symbol=trading_symbol,
                                            direction='SELL',
                                            entry_price=float(result.get('entry_price', current_price)),
                                            sl=float(result.get('stop_loss', stop_loss_price)),
                                            tp=float(result.get('take_profit', take_profit_price)),
                                            lot_size=executed_volume,
                                            strategy=strategy_name,
                                            reasons=trade_reasons,
                                            confidence=confidence,
                                            ticket=result.get('ticket', 0),
                                            additional_info={
                                                'risk_status': risk_status,
                                                'risk_amount': risk_amount_euros,
                                                'account_balance': account_balance
                                            }
                                        )
                                    except Exception as log_err:
                                        logger.error(f"Error logging trade: {log_err}")
                                    
                                    # ✅ FIRE & FORGET - MT5 gère SL/TP automatiquement
                                    # Pas de gestion partielle nécessaire
                                    
                                    # Synchronize positions after trade execution
                                    await position_monitor.sync_positions_from_mt5(mt5, is_bridge)
                                    total_pos = await position_monitor.get_position_count()
                                    logger.info(f"📊 Total positions après trade: {total_pos}/{MAX_OPEN_TRADES}")
                                    
                                    # ⚠️ SÉCURITÉ: Attendre 3 secondes après un trade pour éviter les doublons
                                    logger.info("⏳ Délai de sécurité (3s) pour éviter les trades en cascade...")
                                    await asyncio.sleep(3)
                                else:
                                    signal_log["signal_executed"] = False
                                    signal_log["reason"] = "❌ Failed to execute SELL (SHORT) order - Order execution returned None"
                                    logger.error(f"❌ Failed to execute SELL (SHORT) order for {strategy_name} on {trading_symbol}")

                            except Exception as e:
                                signal_log["signal_executed"] = False
                                signal_log["error_message"] = str(e)
                                signal_log["reason"] = f"❌ Error executing SELL (SHORT) order: {str(e)}"
                                logger.error(f"Error executing SELL (SHORT) order: {e}")
                                import traceback
                                logger.error(traceback.format_exc())

                            # Save signal log to database
                            try:
                                await save_signal_log_upsert(signal_log)
                                execution_status = "✅ EXECUTED" if signal_log.get('signal_executed') else "❌ NOT EXECUTED"
                                logger.info(f"📝 Signal log saved: {signal_log.get('symbol')} {signal_log.get('signal')} - {execution_status}")
                            except Exception as e:
                                logger.error(f"❌ Error saving signal log to database: {e}")
                                import traceback
                                logger.error(traceback.format_exc())
                        
                        elif signal == 'HOLD':
                            signal_log["reason"] = "ℹ️ HOLD signal - No action taken"
                            signal_log["signal_executed"] = False
                            logger.debug(signal_log["reason"])
                        
                        elif signal == 'SELL' and has_position:
                            # ⚠️ ATTENTION : Ne PAS fermer automatiquement les positions existantes
                            # En mode HEDGE (MT5), on peut avoir BUY et SELL simultanément
                            # On ignore ce signal car une position existe déjà
                            signal_log["reason"] = f"⚠️ SELL signal ignored - Position(s) already open on {trading_symbol}"
                            signal_log["signal_executed"] = False
                            logger.warning(f"⚠️ SELL signal ignored - {len(positions)} position(s) already open on {trading_symbol}")
                            
                            # Save signal log to database
                            try:
                                await save_signal_log_upsert(signal_log)
                            except Exception as e:
                                logger.error(f"Error saving signal log: {e}")
                    
                    except Exception as e:
                        logger.error(f"Error processing strategy {strategy_name} on {trading_symbol}: {e}")
                        import traceback
                        logger.error(traceback.format_exc())
            
            # ========== ACTIVE POSITION MANAGEMENT - DÉSACTIVÉ ==========
            # ⚠️ DÉSACTIVÉ : Les positions ne sont plus fermées automatiquement
            # Les positions seront fermées uniquement par :
            #   - Stop-Loss (SL)
            #   - Take-Profit (TP)
            #   - Fermeture manuelle
            # 
            # Code commenté pour désactivation :
            # if len(open_positions) > 0 and len(current_signals) > 0:
            #     closure_result = await active_position_manager.check_and_close_positions(
            #         positions=open_positions,
            #         current_signals=current_signals,
            #         mt5_module=mt5,
            #         is_bridge=is_bridge
            #     )
            #     if closure_result.get("success") and closure_result.get("count", 0) > 0:
            #         logger.info(f"🤖 Active Management: {closure_result['count']} position(s) closed")
            #         await position_monitor.sync_positions_from_mt5(mt5, is_bridge)
            #         await position_monitor.log_positions_status()
            # ================================================================
            
            # Update status
            await db.live_status.update_one(
                {},
                {"$set": {
                    "is_running": True,
                    "active_strategies": active_strategies,
                    "active_pairs": enabled_pairs,
                    "last_check": datetime.now(timezone.utc).isoformat(),
                    "signals_checked": signals_checked,
                    "trades_executed": trades_executed,
                    "updated_at": datetime.now(timezone.utc).isoformat()
                }},
                upsert=True
            )
            
            logger.debug(f"Live trading: {signals_checked} signals checked, {trades_executed} trades executed")
            
            # ========== PERIODIC CLEANUP & CALENDAR UPDATE ==========
            iteration_count += 1
            
            # Cleanup des positions fermées (toutes les 5 minutes)
            if iteration_count % 60 == 0:  # Every 5 minutes (60 iterations * 5 seconds)
                logger.info("🧹 Nettoyage périodique des positions fermées...")
                await position_monitor.cleanup_closed_positions(mt5, is_bridge)
                await position_monitor.log_positions_status()
            
            # Mise à jour du calendrier économique (toutes les 30 minutes)
            if iteration_count % 360 == 0:  # Every 30 minutes (360 iterations * 5 seconds)
                logger.info("📅 Mise à jour du calendrier économique...")
                await economic_calendar.update_events(force=True)
                
                # Log le prochain événement important
                next_event = economic_calendar.get_upcoming_events(hours=6, currency=None)
                high_impact_next = [e for e in next_event if e["impact"] == "high"]
                if high_impact_next:
                    first = high_impact_next[0]
                    time_to_event = (first["time"] - datetime.now(timezone.utc)).total_seconds() / 60
                    logger.info(f"⚠️ Prochain event HIGH IMPACT: {first['event']} ({first['currency']}) dans {int(time_to_event)}min")
            # ================================================================
            
            # Wait before next check (check every 5 seconds)
            await asyncio.sleep(5)
            
        except Exception as e:
            logger.error(f"Error in live trading loop: {e}")
            import traceback
            logger.error(traceback.format_exc())
            await asyncio.sleep(5)

@api_router.post("/live/start")
async def start_live_trading():
    """Start live trading"""
    global live_trading_active, live_trading_task
    
    if live_trading_active:
        return {"status": "already_running", "message": "Live trading is already running"}
    
    live_trading_active = True
    
    # Start background task
    import asyncio
    loop = asyncio.get_event_loop()
    live_trading_task = loop.create_task(live_trading_loop())
    
    # Update status
    await db.live_status.update_one(
        {},
        {"$set": {
            "is_running": True,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat()
        }},
        upsert=True
    )
    
    logger.info("Live trading started")
    return {"status": "started", "message": "Live trading started successfully"}

@api_router.post("/live/stop")
async def stop_live_trading():
    """Stop live trading"""
    global live_trading_active, live_trading_task
    
    live_trading_active = False
    
    if live_trading_task:
        live_trading_task.cancel()
        try:
            await live_trading_task
        except asyncio.CancelledError:
            pass
        live_trading_task = None
    
    # Update status
    await db.live_status.update_one(
        {},
        {"$set": {
            "is_running": False,
            "stopped_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat()
        }},
        upsert=True
    )
    
    logger.info("Live trading stopped")
    return {"status": "stopped", "message": "Live trading stopped successfully"}

class MT5ConnectionRequest(BaseModel):
    account: int
    password: str
    server: str

@api_router.post("/mt5/connect")
async def connect_mt5(config: MT5ConnectionRequest):
    """Connect to MT5 and store credentials persistently in database"""
    global _mt5_credentials
    
    logger.info("=" * 80)
    logger.info("🔌 MT5 CONNECT REQUEST")
    logger.info(f"   Account: {config.account}")
    logger.info(f"   Server: {config.server}")
    logger.info(f"   Password: {'***' if config.password else 'NOT PROVIDED'}")
    logger.info("=" * 80)
    
    try:
        # Validate input
        if not config.account or not config.server:
            error_msg = "Account and Server are required"
            logger.error(f"❌ {error_msg}")
            raise HTTPException(status_code=400, detail=error_msg)
        
        if not config.password:
            error_msg = "Password is required"
            logger.error(f"❌ {error_msg}")
            raise HTTPException(status_code=400, detail=error_msg)
        
        # Store credentials globally in memory
        _mt5_credentials['account'] = str(config.account)
        _mt5_credentials['password'] = config.password
        _mt5_credentials['server'] = config.server
        _mt5_credentials['connected'] = False
        
        logger.info("💾 Credentials stored in memory")
        
        # Also store in database for persistence across restarts
        await db.settings.update_one(
            {},
            {"$set": {
                "mt5_account": str(config.account),
                "mt5_password": config.password,  # Store encrypted in production!
                "mt5_server": config.server,
                "updated_at": datetime.now(timezone.utc).isoformat()
            }},
            upsert=True
        )
        logger.info("💾 Credentials saved to database for persistence")
        
        USE_REAL_MT5 = os.getenv('USE_REAL_MT5', 'false').lower() == 'true'
        
        logger.info("=" * 80)
        logger.info("🔍 [DEBUG] ATTEMPTING REAL MT5 CONNECTION")
        logger.info(f"   USE_REAL_MT5 env var: {USE_REAL_MT5}")
        logger.info("=" * 80)
        
        # Try MT5 Bridge first if available
        if MT5_BRIDGE_AVAILABLE and bridge_client:
            logger.info("🌉 [DEBUG] Using MT5 Bridge Service")
            try:
                result = bridge_client.connect(
                    account=config.account,
                    password=config.password,
                    server=config.server
                )
                
                if result.get("success"):
                    logger.info("=" * 80)
                    logger.info("✅✅✅ CONNECTED VIA MT5 BRIDGE ✅✅✅")
                    logger.info(f"   Account: {result.get('account')}")
                    logger.info(f"   Server: {result.get('server')}")
                    logger.info(f"   Balance: {result.get('balance')}")
                    logger.info("=" * 80)
                    
                    # Update database
                    await db.live_status.update_one(
                        {},
                        {"$set": {
                            "mt5_connected": True,
                            "account_balance": float(result.get('balance', 0)),
                            "server": result.get('server'),
                            "account": result.get('account'),
                            "updated_at": datetime.now(timezone.utc).isoformat()
                        }},
                        upsert=True
                    )
                    
                    return {
                        "success": True,
                        "message": f"✅ Connected to REAL MT5 via Bridge - Balance: {result.get('balance', 0):.2f}",
                        "account": result.get('account'),
                        "server": result.get('server'),
                        "balance": float(result.get('balance', 0)),
                        "mode": "REAL_BRIDGE"
                    }
                else:
                    logger.warning(f"⚠️ Bridge connection failed: {result.get('error')}")
                    logger.info("   Falling back to direct MT5...")
            except Exception as e:
                logger.error(f"❌ Bridge error: {e}")
                logger.info("   Falling back to direct MT5...")
        
        # Fallback to direct MT5 connection
        # Always try real MT5 connection (even if USE_REAL_MT5 is false)
        # This allows users to connect via Settings UI
        try:
            logger.info("📦 [DEBUG] Step 1: Importing MetaTrader5 module...")
            import MetaTrader5 as mt5
            logger.info("✅ [DEBUG] MetaTrader5 module imported successfully")
            logger.info(f"📦 [DEBUG] MT5 module path: {mt5.__file__ if hasattr(mt5, '__file__') else 'N/A'}")
            
            logger.info("🔍 [DEBUG] Step 2: Attempting to connect to real MT5...")
            logger.info(f"   Account: {config.account}")
            logger.info(f"   Server: {config.server}")
            logger.info(f"   Password length: {len(config.password) if config.password else 0}")
            
            # Initialize with login/password/server directly (like get_mt5_connection)
            logger.info("🔌 [DEBUG] Step 3: Calling mt5.initialize()...")
            logger.info(f"   login={int(config.account)}")
            logger.info(f"   server={config.server}")
            
            init_result = mt5.initialize(login=int(config.account), 
                                         password=config.password, 
                                         server=config.server)
            
            logger.info(f"📊 [DEBUG] mt5.initialize() returned: {init_result}")
            
            if not init_result:
                error = mt5.last_error()
                logger.error("=" * 80)
                logger.error("❌ [DEBUG] MT5 INITIALIZATION FAILED")
                logger.error(f"   Error: {error}")
                logger.error(f"   Error type: {type(error)}")
                if error and isinstance(error, tuple) and len(error) >= 2:
                    logger.error(f"   Error code: {error[0]}")
                    logger.error(f"   Error message: {error[1]}")
                logger.error("=" * 80)
                logger.error("💡 [DEBUG] Possible reasons:")
                logger.error("   1. MetaTrader 5 terminal is not running")
                logger.error("   2. Incorrect login credentials")
                logger.error("   3. MT5 terminal is not logged in")
                logger.error("   4. Server name is incorrect")
                logger.error("=" * 80)
                error_msg = f"MT5 initialization failed: {error}"
                raise HTTPException(status_code=500, detail=error_msg)
            
            logger.info("✅ [DEBUG] Step 4: MT5 initialized successfully!")
            
            # Verify connection
            logger.info("🔍 [DEBUG] Step 5: Getting account info...")
            account_info = mt5.account_info()
            
            if not account_info:
                logger.error("=" * 80)
                logger.error("❌ [DEBUG] ACCOUNT INFO IS NONE")
                logger.error("   MT5 initialized but cannot get account info")
                logger.error("   This usually means MT5 is not properly logged in")
                logger.error("=" * 80)
                mt5.shutdown()
                error_msg = "Account info is None after login"
                raise HTTPException(status_code=500, detail=error_msg)
            
            logger.info("✅ [DEBUG] Step 6: Account info retrieved successfully")
            
            logger.info("=" * 80)
            logger.info("✅✅✅ MT5 CONNECTED SUCCESSFULLY ✅✅✅")
            logger.info(f"   Account: {account_info.login}")
            logger.info(f"   Server: {account_info.server}")
            logger.info(f"   Balance: {account_info.balance}")
            logger.info(f"   Equity: {account_info.equity}")
            logger.info(f"   Margin Free: {account_info.margin_free}")
            logger.info(f"   Trade Allowed: {getattr(account_info, 'trade_allowed', 'Unknown')}")
            logger.info("=" * 80)
            
            # Mark as connected in global state
            _mt5_credentials['connected'] = True
            _mt5_credentials['last_connection_attempt'] = datetime.now(timezone.utc).isoformat()
            
            # Update live status in database
            await db.live_status.update_one(
                {},
                {"$set": {
                    "mt5_connected": True,
                    "account_balance": float(account_info.balance),
                    "server": account_info.server,
                    "account": account_info.login,
                    "updated_at": datetime.now(timezone.utc).isoformat()
                }},
                upsert=True
            )
            
            return {
                "success": True,
                "message": f"✅ Connected to REAL MT5 account - Balance: {account_info.balance:.2f}",
                "account": account_info.login,
                "server": account_info.server,
                "balance": float(account_info.balance),
                "mode": "REAL"
            }
        except HTTPException:
            raise
        except ImportError as ie:
            logger.error("=" * 80)
            logger.error("❌ [DEBUG] METATRADER5 MODULE NOT FOUND")
            logger.error(f"   Import error: {ie}")
            logger.error("   The MetaTrader5 Python package is not installed")
            logger.error("   Install it with: pip install MetaTrader5")
            logger.error("=" * 80)
            error_msg = "MetaTrader5 package not installed"
            logger.warning(f"⚠️ {error_msg}")
            # Fallback to mock
            logger.warning("⚠️ [DEBUG] Falling back to MOCK mode")
            mt5_mock.initialize()
            balance = 10000.0 if "FTMO" in config.server.upper() else 10000.0
            await db.live_status.update_one(
                {},
                {"$set": {
                    "mt5_connected": True,
                    "account_balance": balance,
                    "server": config.server,
                    "account": config.account,
                    "updated_at": datetime.now(timezone.utc).isoformat()
                }},
                upsert=True
            )
            return {
                "success": True,
                "message": f"Connected to MT5 (Mock mode) - Balance: {balance:.2f}",
                "account": config.account,
                "server": config.server,
                "balance": balance,
                "mode": "MOCK"
            }
        except Exception as e:
            logger.error("=" * 80)
            logger.error("❌ [DEBUG] UNEXPECTED ERROR DURING MT5 CONNECTION")
            logger.error(f"   Exception type: {type(e).__name__}")
            logger.error(f"   Exception message: {str(e)}")
            logger.error("=" * 80)
            import traceback
            logger.error("Full traceback:")
            logger.error(traceback.format_exc())
            logger.error("=" * 80)
            
            error_msg = f"Error connecting to MT5: {str(e)}"
            logger.error(f"❌ {error_msg}")
            # Fallback to mock
            logger.warning("⚠️ [DEBUG] Falling back to MOCK mode due to error")
            mt5_mock.initialize()
            balance = 50000.0 if "FTMO" in config.server.upper() else 10000.0
            await db.live_status.update_one(
                {},
                {"$set": {
                    "mt5_connected": True,
                    "account_balance": balance,
                    "server": config.server,
                    "account": config.account,
                    "updated_at": datetime.now(timezone.utc).isoformat()
                }},
                upsert=True
            )
            return {
                "success": True,
                "message": f"Connected to MT5 (Mock mode) - Balance: {balance:.2f}. Error: {error_msg}",
                "account": config.account,
                "server": config.server,
                "balance": balance,
                "mode": "MOCK",
                "error": error_msg
            }
        
        # OLD CODE BELOW - REMOVED
        if False:  # This block is now unreachable
            # Use mock connection, but try to get real balance if MT5 is available
            logger.info(f"Connecting to MT5 mock: account={config.account}, server={config.server}")
            
            # Try to get real balance from MT5 even in mock mode
            real_balance = None
            try:
                import MetaTrader5 as mt5
                if mt5.initialize() and mt5.login(int(config.account), password=config.password, server=config.server):
                    account_info = mt5.account_info()
                    if account_info:
                        real_balance = float(account_info.balance)
                        logger.info(f"Retrieved real balance from MT5: {real_balance}")
                        mt5.shutdown()
            except ImportError:
                logger.info("MetaTrader5 package not available, using mock balance")
            except Exception as e:
                logger.warning(f"Could not connect to real MT5: {e}, using mock balance")
            
            # Try to connect to real MT5 first (even if USE_REAL_MT5 is false)
            mt5, is_real, error = get_mt5_connection(force_reconnect=True)
            
            if is_real:
                # Real MT5 connected
                account_info = mt5.account_info()
                balance = account_info.balance
                
                await db.live_status.update_one(
                    {},
                    {"$set": {
                        "mt5_connected": True,
                        "account_balance": balance,
                        "server": config.server,
                        "account": config.account,
                        "updated_at": datetime.now(timezone.utc).isoformat()
                    }},
                    upsert=True
                )
                
                logger.info(f"✅ Real MT5 connection saved to database")
                
                return {
                    "success": True,
                    "message": f"✅ Connected to REAL MT5 account - Balance: {balance:.2f}",
                    "account": config.account,
                    "server": config.server,
                    "balance": balance,
                    "mode": "REAL"
                }
            else:
                # Fallback to mock
                logger.info("⚠️ Real MT5 connection failed, using mock")
                logger.info(f"   Error: {error}")
            
            # Initialize mock connection
            mt5_mock.initialize(login=config.account, password=config.password, server=config.server)
            
            # Update balance if we got real balance
            if real_balance is not None:
                mt5_mock._state.account_info["balance"] = real_balance
                mt5_mock._state.account_info["equity"] = real_balance
                mt5_mock._state.account_info["margin_free"] = real_balance
                logger.info(f"Updated mock balance to real balance: {real_balance}")
            
            logger.info(f"MT5 mock connected: {mt5_mock._state.connected}, balance: {mt5_mock._state.account_info['balance']}")
            
            # Update account info
            if config.account:
                mt5_mock._state.account_info["account"] = config.account
            if config.server:
                mt5_mock._state.account_info["server"] = config.server
            
            # Save to database
            await db.live_status.update_one(
                {},
                {"$set": {
                    "mt5_connected": True,
                    "account_balance": mt5_mock._state.account_info["balance"],
                    "server": config.server,
                    "account": config.account,
                    "updated_at": datetime.now(timezone.utc).isoformat()
                }},
                upsert=True
            )
            logger.info(f"MT5 connection status saved to database with balance: {mt5_mock._state.account_info['balance']}")
            
            return {
                "success": True,
                "message": f"Connected to MT5 (Mock mode) - Balance: {mt5_mock._state.account_info['balance']:.2f}. Error: {error}",
                "account": config.account,
                "server": config.server,
                "balance": mt5_mock._state.account_info["balance"],
                "mode": "MOCK",
                "error": error
            }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Error connecting to MT5: {e}")
        import traceback
        logger.error(traceback.format_exc())
        raise HTTPException(status_code=500, detail=f"Error connecting to MT5: {str(e)}")

@api_router.post("/mt5/disconnect")
async def disconnect_mt5():
    """Disconnect from MT5"""
    try:
        USE_REAL_MT5 = os.getenv('USE_REAL_MT5', 'false').lower() == 'true'
        
        if USE_REAL_MT5:
            try:
                import MetaTrader5 as mt5
                mt5.shutdown()
            except:
                pass
        
        mt5_mock.shutdown()
        
        await db.live_status.update_one(
            {},
            {"$set": {
                "mt5_connected": False,
                "updated_at": datetime.now(timezone.utc).isoformat()
            }},
            upsert=True
        )
        
        return {"success": True, "message": "Disconnected from MT5"}
    except Exception as e:
        logger.error(f"Error disconnecting from MT5: {e}")
        return {"success": False, "error": str(e)}

@api_router.post("/mt5/test")
async def test_mt5_connection(config: MT5ConnectionRequest):
    """Test MT5 connection without saving - tries real MT5 first, falls back to mock"""
    logger.info("=" * 80)
    logger.info("🧪 MT5 TEST CONNECTION REQUEST")
    logger.info(f"   Account: {config.account}")
    logger.info(f"   Server: {config.server}")
    logger.info(f"   Password: {'***' if config.password else 'NOT PROVIDED'}")
    logger.info("=" * 80)
    
    try:
        # Validate input
        if not config.account or not config.server:
            error_msg = "Account and Server are required"
            logger.error(f"❌ {error_msg}")
            return {"success": False, "error": error_msg}
        
        if not config.password:
            error_msg = "Password is required"
            logger.error(f"❌ {error_msg}")
            return {"success": False, "error": error_msg}
        
        # Always try real MT5 first if available
        try:
            import MetaTrader5 as mt5
            logger.info("🔍 Attempting to initialize MT5...")
            
            if not mt5.initialize():
                error = mt5.last_error()
                logger.error(f"❌ MT5 initialization failed: {error}")
                raise HTTPException(status_code=500, detail=f"MT5 initialization failed: {error}")
            
            logger.info("✅ MT5 initialized, attempting login...")
            
            if not mt5.login(int(config.account), password=config.password, server=config.server):
                error = mt5.last_error()
                mt5.shutdown()
                error_msg = f"MT5 login failed: {error}"
                logger.error(f"❌ {error_msg}")
                raise HTTPException(status_code=401, detail=error_msg)
            
            logger.info("✅ MT5 login successful, getting account info...")
            
            account_info = mt5.account_info()
            mt5.shutdown()
            
            if account_info:
                logger.info("=" * 80)
                logger.info("✅✅✅ TEST CONNECTION SUCCESSFUL ✅✅✅")
                logger.info(f"   Account: {account_info.login}")
                logger.info(f"   Server: {account_info.server}")
                logger.info(f"   Balance: {account_info.balance}")
                logger.info("=" * 80)
                
                return {
                    "success": True,
                    "message": f"Connection test successful - Real MT5 - Balance: {account_info.balance:.2f}",
                    "account": account_info.login,
                    "server": account_info.server,
                    "balance": float(account_info.balance),
                    "mode": "real"
                }
            else:
                error_msg = "Account info is None after login"
                logger.error(f"❌ {error_msg}")
                raise HTTPException(status_code=500, detail=error_msg)
                
        except HTTPException:
            raise
        except ImportError:
            # MT5 not installed, use mock
            logger.warning("⚠️ MetaTrader5 package not installed, using mock mode")
        except Exception as e:
            logger.warning(f"⚠️ Real MT5 connection failed: {e}, using mock mode")
            import traceback
            logger.warning(traceback.format_exc())
        
        # Fallback to mock mode
        logger.info("ℹ️ Using mock mode for test connection")
        mock_balance = 50000.0 if "FTMO" in config.server.upper() else 10000.0
        return {
            "success": True,
            "message": f"Connection test successful (Mock mode) - Balance: {mock_balance:.2f}",
            "account": config.account,
            "server": config.server,
            "balance": mock_balance,
            "mode": "mock"
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Error testing MT5 connection: {e}")
        import traceback
        logger.error(traceback.format_exc())
        raise HTTPException(status_code=500, detail=f"Error testing connection: {str(e)}")

class BalanceUpdate(BaseModel):
    balance: float

@api_router.get("/mt5/balance")
async def get_mt5_balance():
    """Get current MT5 account balance"""
    try:
        # Try to get real balance from MT5
        mt5, is_real, error = get_mt5_connection(force_reconnect=False)
        
        if is_real:
            # Check if using bridge or direct MT5
            is_bridge = _is_bridge_module(mt5)
            
            if is_bridge:
                # Bridge returns dict, not object
                account_info_dict = mt5.get_account_info()
                if account_info_dict and account_info_dict.get("success"):
                    balance = float(account_info_dict.get("balance", 0))
                    equity = float(account_info_dict.get("equity", 0))
                    margin_free = float(account_info_dict.get("margin_free", 0))
                    
                    # Update in database for bridge too
                    await db.live_status.update_one(
                        {},
                        {"$set": {
                            "account_balance": balance,
                            "equity": equity,
                            "margin_free": margin_free,
                            "updated_at": datetime.now(timezone.utc).isoformat()
                        }},
                        upsert=True
                    )
                    
                    return {
                        "success": True,
                        "balance": balance,
                        "equity": equity,
                        "margin_free": margin_free,
                        "mode": "REAL_BRIDGE"
                    }
                else:
                    raise Exception("Failed to get account info from bridge")
            else:
                # Direct MT5 returns object
                account_info = mt5.account_info()
                if not account_info:
                    raise Exception("Failed to get account info from MT5")
                balance = float(account_info.balance)
                equity = float(account_info.equity)
                margin_free = float(account_info.margin_free)
                
                # Update in database
                await db.live_status.update_one(
                    {},
                    {"$set": {
                        "account_balance": balance,
                        "equity": equity,
                        "margin_free": margin_free,
                        "updated_at": datetime.now(timezone.utc).isoformat()
                    }},
                    upsert=True
                )
                
                return {
                    "success": True,
                    "balance": balance,
                    "equity": equity,
                    "margin_free": margin_free,
                    "mode": "REAL"
                }
        
        # Fallback to database balance
        db_status = await db.live_status.find_one({}, {"_id": 0})
        if db_status and "account_balance" in db_status:
            return {
                "success": True,
                "balance": db_status["account_balance"],
                "mode": "MOCK"
            }
        
        return {
            "success": False,
            "balance": 0.0,
            "mode": "UNKNOWN"
        }
    except Exception as e:
        logger.error(f"Error getting MT5 balance: {e}")
        return {
            "success": False,
            "error": str(e),
            "balance": 0.0
        }

@api_router.post("/mt5/update-balance")
async def update_balance(data: BalanceUpdate):
    """Manually update account balance (useful when MT5 cannot be accessed from Docker)"""
    try:
        balance = float(data.balance)
        
        # Update mock state
        mt5_mock._state.account_info["balance"] = balance
        mt5_mock._state.account_info["equity"] = balance
        mt5_mock._state.account_info["margin_free"] = balance
        
        # Update database
        await db.live_status.update_one(
            {},
            {"$set": {
                "account_balance": balance,
                "updated_at": datetime.now(timezone.utc).isoformat()
            }},
            upsert=True
        )
        
        logger.info(f"Balance manually updated to: {balance}")
        
        return {
            "success": True,
            "message": f"Balance updated to {balance:.2f}",
            "balance": balance
        }
    except Exception as e:
        logger.error(f"Error updating balance: {e}")
        return {"success": False, "error": str(e)}

@api_router.get("/live/performance")
async def get_strategy_performance():
    """Get performance metrics for all strategies"""
    performance = await db.strategy_performance.find({}, {"_id": 0}).to_list(100)
    return performance

# Settings endpoints
class SettingsModel(BaseModel):
    mt5_account: Optional[str] = None
    mt5_server: Optional[str] = None
    ftmo_daily_loss_limit: Optional[float] = None
    ftmo_max_drawdown: Optional[float] = None
    ftmo_news_filter: Optional[bool] = None
    ftmo_weekend_closing: Optional[bool] = None
    risk_per_trade: Optional[float] = None
    initial_balance: Optional[float] = None  # Capital initial pour calcul drawdown

@api_router.get("/settings")
async def get_settings():
    """Get saved settings"""
    settings = await db.settings.find_one({}, {"_id": 0})
    if not settings:
        return {
            "mt5_account": "",
            "mt5_server": "",
            "ftmo_daily_loss_limit": 5.0,
            "ftmo_max_drawdown": 10.0,
            "ftmo_news_filter": True,
            "ftmo_weekend_closing": True,
            "risk_per_trade": 1.0,  # 1.0% max en positif (réduit auto à 0.5% en drawdown)
            "initial_balance": 10000.0  # Capital initial FTMO: 10,000 USD
        }
    # Valeurs par défaut si manquantes
    if "risk_per_trade" not in settings or settings.get("risk_per_trade") is None:
        settings["risk_per_trade"] = 1.0
    if "initial_balance" not in settings or settings.get("initial_balance") is None:
        settings["initial_balance"] = 10000.0
    return settings

@api_router.post("/settings")
async def save_settings(settings: SettingsModel):
    """Save settings"""
    settings_dict = settings.model_dump(exclude_none=True)
    settings_dict["updated_at"] = datetime.now(timezone.utc).isoformat()
    
    await db.settings.update_one(
        {},
        {"$set": settings_dict},
        upsert=True
    )
    return {"success": True, "message": "Settings saved successfully"}

class LiveStrategiesModel(BaseModel):
    enabled_strategies: Dict[str, bool]

class LivePairsModel(BaseModel):
    enabled_pairs: List[str] = ["EURUSD"]  # Default to EURUSD

class SignalLog(BaseModel):
    model_config = ConfigDict(extra="ignore")
    
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    strategy_name: str
    symbol: str
    timeframe: str
    signal: str  # BUY, SELL, HOLD
    current_price: float
    signal_executed: bool  # Whether the trade was actually executed
    reason: str  # Why trade was or wasn't executed
    indicators_snapshot: Optional[Dict[str, Any]] = {}
    has_position: bool = False
    position_count: int = 0
    error_message: Optional[str] = None

@api_router.get("/live/strategies")
async def get_live_strategies():
    """Get enabled strategies for live trading."""
    config = await db.live_strategies.find_one({}, {"_id": 0})

    saved = None
    if isinstance(config, dict):
        if isinstance(config.get("enabled_strategies"), dict):
            saved = config["enabled_strategies"]
        else:
            legacy_flat = {
                key: value
                for key, value in config.items()
                if key != "updated_at" and isinstance(value, bool)
            }
            if legacy_flat:
                saved = legacy_flat

    merged = canonical_merge_enabled_strategies(saved)

    if not config or config.get("enabled_strategies") != merged:
        await db.live_strategies.update_one(
            {},
            {"$set": {"enabled_strategies": merged, "updated_at": datetime.now(timezone.utc).isoformat()}},
            upsert=True
        )

    return {
        "enabled_strategies": merged,
        "strategies": canonical_get_live_strategy_options(),
    }

@api_router.post("/live/strategies")
async def save_live_strategies(config: LiveStrategiesModel):
    """Save enabled strategies for live trading."""
    strategies = canonical_merge_enabled_strategies(config.enabled_strategies)
    await db.live_strategies.update_one(
        {},
        {"$set": {
            "enabled_strategies": strategies,
            "updated_at": datetime.now(timezone.utc).isoformat()
        }},
        upsert=True
    )
    return {"success": True, "enabled_strategies": strategies}

@api_router.get("/live/pairs")
async def get_live_pairs():
    """Get enabled pairs for live trading"""
    config = await db.live_pairs.find_one({}, {"_id": 0})
    if not config:
        # Default enabled pairs
        default = {
            "enabled_pairs": ["EURUSD"]
        }
        await db.live_pairs.update_one(
            {},
            {"$set": {"enabled_pairs": default["enabled_pairs"], "updated_at": datetime.now(timezone.utc).isoformat()}},
            upsert=True
        )
        return default
    return config

@api_router.post("/live/pairs")
async def save_live_pairs(config: LivePairsModel):
    """Save enabled pairs for live trading"""
    await db.live_pairs.update_one(
        {},
        {"$set": {
            "enabled_pairs": config.enabled_pairs,
            "updated_at": datetime.now(timezone.utc).isoformat()
        }},
        upsert=True
    )
    return {"success": True, "message": "Pairs saved successfully"}

@api_router.get("/live/signal-logs")
async def get_signal_logs(
    strategy_name: Optional[str] = None,
    symbol: Optional[str] = None,
    signal: Optional[str] = None,
    executed: Optional[bool] = None,
    almost_executed: Optional[bool] = None,
    limit: int = 100,
    hours: int = 24
):
    """Get signal logs with filters"""
    query = {}
    
    # Time filter (last N hours) - skip if hours = 0 (all time)
    if hours > 0:
        time_threshold = datetime.now(timezone.utc) - timedelta(hours=hours)
        query["timestamp"] = {"$gte": time_threshold.isoformat()}
    
    if strategy_name:
        query["strategy_name"] = strategy_name
    if symbol:
        query["symbol"] = symbol
    if signal:
        query["signal"] = signal
    if executed is not None:
        query["signal_executed"] = executed
    
    # Get logs sorted by timestamp (newest first)
    logs = await db.signal_logs.find(query, {"_id": 0}).sort("timestamp", -1).limit(limit).to_list(limit)
    
    # Convert timestamp strings to datetime objects and determine "almost_executed" status
    for log in logs:
        if isinstance(log.get('timestamp'), str):
            log['timestamp'] = datetime.fromisoformat(log['timestamp'].replace('Z', '+00:00'))
        
        # Determine if trade was "almost executed" (passed most validations)
        # Criteria: Not executed + blocked at final stage + has lot size calculated
        if not log.get('signal_executed', False):
            blocked_by = log.get('blocked_by', '')
            has_lot_size = log.get('lot_size') is not None
            
            # "Almost executed" = blocked at final execution checks but passed all major validations
            almost_executed_blocks = [
                'rr_too_low',           # RR ratio check (final step)
                'sl_too_close',         # SL distance check (final step)
                'risk_exceeded_1_percent',  # Final risk verification
                'existing_position'     # Duplicate position at execution time
            ]
            
            log['almost_executed'] = (
                blocked_by in almost_executed_blocks and has_lot_size
            ) or (
                # Or has SL/TP calculated (shows it got far)
                has_lot_size and 
                log.get('stop_loss_price') is not None and
                log.get('take_profit_price') is not None
            )
        else:
            log['almost_executed'] = False
    
    # Filter by almost_executed if specified
    if almost_executed is not None:
        logs = [log for log in logs if log.get('almost_executed', False) == almost_executed]
    
    return {
        "logs": logs,
        "count": len(logs),
        "filters": {
            "strategy_name": strategy_name,
            "symbol": symbol,
            "signal": signal,
            "executed": executed,
            "almost_executed": almost_executed,
            "hours": hours
        }
    }

@api_router.get("/telegram/test")
async def test_telegram_connection():
    """Test Telegram bot connection"""
    from telegram_service import telegram_service
    import requests
    
    if not telegram_service.is_configured():
        return {
            "success": False,
            "error": "Telegram not configured",
            "bot_token": "✅ Set" if telegram_service.bot_token else "❌ Missing",
            "chat_id": telegram_service.chat_id,
            "chat_id_type": type(telegram_service.chat_id).__name__
        }
    
    # Test bot token validity by calling getMe
    try:
        me_url = f"{telegram_service.base_url}/getMe"
        me_response = requests.get(me_url, timeout=5)
        bot_info = me_response.json()
        
        if not bot_info.get('ok'):
            return {
                "success": False,
                "error": "Invalid bot token",
                "bot_info": bot_info
            }
        
        # Test sending a simple message
        test_message = "🧪 <b>Telegram Bot Test</b>\n\nConnection successful! ✅"
        send_success = telegram_service.send_message(test_message)
        
        return {
            "success": send_success,
            "bot_info": bot_info.get('result', {}),
            "chat_id": telegram_service.chat_id,
            "chat_type": "group" if telegram_service.chat_id < 0 else "private",
            "message_sent": send_success
        }
    
    except Exception as e:
        logger.error(f"Telegram test failed: {e}")
        return {
            "success": False,
            "error": str(e),
            "bot_token_set": bool(telegram_service.bot_token),
            "chat_id": telegram_service.chat_id
        }

@api_router.post("/live/signal-logs/send-telegram")
async def send_signal_to_telegram(signal_log: Dict[str, Any]):
    """Send signal analysis with chart screenshot to Telegram"""
    from telegram_service import telegram_service
    from chart_screenshot import chart_screenshot
    
    if not telegram_service.is_configured():
        raise HTTPException(
            status_code=400,
            detail="Telegram is not configured in application settings."
        )
    
    try:
        # Send text message first
        logger.info("📱 Sending signal analysis to Telegram...")
        text_success = telegram_service.send_signal_analysis(signal_log)
        
        if not text_success:
            raise HTTPException(
                status_code=500,
                detail="Failed to send message to Telegram. Check bot token and chat ID."
            )
        
        # Capture and send chart screenshot
        logger.info("📸 Generating chart screenshot...")
        screenshot_bytes = await chart_screenshot.capture_screenshot(signal_log)
        
        if screenshot_bytes:
            logger.info("📤 Sending chart screenshot to Telegram...")
            caption = f"📊 {signal_log.get('symbol', '')} - {signal_log.get('signal', '')} Signal Chart"
            photo_success = telegram_service.send_photo(screenshot_bytes, caption)
            
            if photo_success:
                return {
                    "success": True,
                    "message": "Signal and chart sent to Telegram successfully! ✅📸"
                }
            else:
                return {
                    "success": True,
                    "message": "Signal sent (chart screenshot failed) ✅⚠️"
                }
        else:
            return {
                "success": True,
                "message": "Signal sent (chart screenshot unavailable) ✅⚠️"
            }
    
    except Exception as e:
        logger.error(f"Error sending to Telegram: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Error: {str(e)}"
        )

@api_router.get("/live/signal-logs/stats")
async def get_signal_logs_stats(hours: int = 24):
    """Get statistics about signal logs"""
    time_threshold = datetime.now(timezone.utc) - timedelta(hours=hours)
    query = {"timestamp": {"$gte": time_threshold.isoformat()}}
    
    # Total signals
    total_signals = await db.signal_logs.count_documents(query)
    
    # Signals by type
    buy_signals = await db.signal_logs.count_documents({**query, "signal": "BUY"})
    sell_signals = await db.signal_logs.count_documents({**query, "signal": "SELL"})
    hold_signals = await db.signal_logs.count_documents({**query, "signal": "HOLD"})
    
    # Executed vs not executed
    executed_signals = await db.signal_logs.count_documents({**query, "signal_executed": True})
    not_executed_signals = await db.signal_logs.count_documents({**query, "signal_executed": False})
    
    # Signals by strategy
    pipeline = [
        {"$match": query},
        {"$group": {"_id": "$strategy_name", "count": {"$sum": 1}}},
        {"$sort": {"count": -1}}
    ]
    signals_by_strategy = await db.signal_logs.aggregate(pipeline).to_list(100)
    
    # Signals by symbol
    pipeline = [
        {"$match": query},
        {"$group": {"_id": "$symbol", "count": {"$sum": 1}}},
        {"$sort": {"count": -1}}
    ]
    signals_by_symbol = await db.signal_logs.aggregate(pipeline).to_list(100)
    
    # Reasons for non-execution
    pipeline = [
        {"$match": {**query, "signal_executed": False}},
        {"$group": {"_id": "$reason", "count": {"$sum": 1}}},
        {"$sort": {"count": -1}},
        {"$limit": 10}
    ]
    non_execution_reasons = await db.signal_logs.aggregate(pipeline).to_list(10)
    
    return {
        "total_signals": total_signals,
        "by_signal_type": {
            "BUY": buy_signals,
            "SELL": sell_signals,
            "HOLD": hold_signals
        },
        "by_execution": {
            "executed": executed_signals,
            "not_executed": not_executed_signals,
            "execution_rate": (executed_signals / total_signals * 100) if total_signals > 0 else 0
        },
        "by_strategy": [{"strategy": s["_id"], "count": s["count"]} for s in signals_by_strategy],
        "by_symbol": [{"symbol": s["_id"], "count": s["count"]} for s in signals_by_symbol],
        "non_execution_reasons": [{"reason": r["_id"], "count": r["count"]} for r in non_execution_reasons],
        "time_range_hours": hours
    }

@api_router.delete("/live/signal-logs")
async def clear_signal_logs(hours: Optional[int] = None):
    """Clear signal logs (optionally older than N hours)"""
    if hours:
        time_threshold = datetime.now(timezone.utc) - timedelta(hours=hours)
        query = {"timestamp": {"$lt": time_threshold.isoformat()}}
        result = await db.signal_logs.delete_many(query)
        return {"success": True, "deleted_count": result.deleted_count, "message": f"Deleted logs older than {hours} hours"}
    else:
        result = await db.signal_logs.delete_many({})
        return {"success": True, "deleted_count": result.deleted_count, "message": "All logs deleted"}

@api_router.post("/live/sync-positions")
async def sync_positions_now():
    """Synchronize positions from MT5 to MongoDB immediately"""
    try:
        global position_sync_service
        if position_sync_service is not None:
            success, positions = await position_sync_service.trigger_manual_sync()
            if not success:
                logger.warning("Manual sync via PositionSyncService reported failure, falling back")
            else:
                logger.info(f"✅ API: PositionSyncService returned {len(positions)} position(s)")
                return {
                    "success": True,
                    "message": f"Successfully synchronized {len(positions)} position(s) from MT5",
                    "positions": positions,
                    "count": len(positions),
                    "source": "background_service"
                }
        
        # FALLBACK: perform direct sync using PositionMonitor
        mt5, is_real, error = get_mt5_connection()
        
        if mt5 is None:
            logger.warning(f"MT5 not connected, cannot sync positions (error={error})")
            return {
                "success": False,
                "error": error or "MT5 not connected",
                "positions": [],
                "count": 0
            }
        
        position_monitor = PositionMonitor(db)
        is_bridge = _is_bridge_module(mt5)
        positions = await position_monitor.sync_positions_from_mt5(mt5, is_bridge)
        db_positions = await position_monitor.get_open_positions_from_db()
        if not positions:
            for db_pos in db_positions:
                ticket = db_pos.get("ticket")
                if ticket is not None:
                    await position_monitor.remove_position(ticket)
            positions = []
        else:
            current_tickets = {pos.get("ticket") for pos in positions}
            for db_pos in db_positions:
                ticket = db_pos.get("ticket")
                if ticket not in current_tickets:
                    if ticket is not None:
                        await position_monitor.remove_position(ticket)
        positions = await position_monitor.get_open_positions_from_db()
        
        logger.info(f"✅ API: Synchronized {len(positions)} position(s) from MT5")
        
        # Log status
        if positions:
            await position_monitor.log_positions_status()
        
        return {
            "success": True,
            "message": f"Successfully synchronized {len(positions)} position(s) from MT5",
            "positions": positions,
            "count": len(positions),
            "source": "bridge" if is_bridge else ("real_mt5" if is_real else "mock")
        }
        
    except Exception as e:
        logger.error(f"❌ Error synchronizing positions: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return {
            "success": False,
            "error": str(e),
            "positions": [],
            "count": 0
        }

@api_router.get("/live/positions")
async def get_open_positions():
    """Get all open positions from database"""
    try:
        position_monitor = PositionMonitor(db)
        
        logger.info(f"🔍 Fetching positions from DB...")
        positions = await position_monitor.get_open_positions_from_db()
        logger.info(f"✅ Found {len(positions)} position(s) in DB")
        
        if len(positions) == 0:
            return {
                "success": True,
                "positions": [],
                "count": 0,
                "summary": {
                    "total_volume": 0,
                    "total_profit": 0,
                    "by_symbol": {}
                }
            }
        
        # Calculate totals
        total_volume = sum(float(p.get('volume', 0)) for p in positions)
        total_profit = sum(float(p.get('profit', 0)) for p in positions)
        
        # Group by symbol
        by_symbol = {}
        for p in positions:
            symbol = str(p.get('symbol', 'Unknown'))
            if symbol not in by_symbol:
                by_symbol[symbol] = {
                    'count': 0,
                    'volume': 0.0,
                    'profit': 0.0,
                    'type': str(p.get('type', 'UNKNOWN'))
                }
            by_symbol[symbol]['count'] += 1
            by_symbol[symbol]['volume'] += float(p.get('volume', 0))
            by_symbol[symbol]['profit'] += float(p.get('profit', 0))
        
        # Ensure all values are JSON serializable
        clean_positions = []
        for p in positions:
            clean_pos = {
                "ticket": int(p.get('ticket', 0)),
                "symbol": str(p.get('symbol', '')),
                "type": str(p.get('type', '')),
                "volume": float(p.get('volume', 0)),
                "price_open": float(p.get('price_open', 0)),
                "price_current": float(p.get('price_current', 0)),
                "sl": float(p.get('sl', 0)),
                "tp": float(p.get('tp', 0)),
                "profit": float(p.get('profit', 0)),
                "comment": str(p.get('comment', ''))
            }
            clean_positions.append(clean_pos)
        
        result = {
            "success": True,
            "positions": clean_positions,
            "count": len(clean_positions),
            "summary": {
                "total_volume": float(total_volume),
                "total_profit": float(total_profit),
                "by_symbol": by_symbol
            }
        }
        
        logger.info(f"📤 Returning {len(clean_positions)} positions via API")
        return result
        
    except Exception as e:
        logger.error(f"❌ Error getting positions: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return {
            "success": False,
            "error": str(e),
            "positions": [],
            "count": 0
        }


# ========== REAL-TIME MONITORING ENDPOINTS (Performants) ==========

@api_router.get("/live/monitoring/metrics")
async def get_realtime_metrics():
    """
    Get real-time trading metrics (ultra-fast - from cache)
    
    Returns:
        - Positions count and profit by symbol
        - Win rate and statistics
        - Risk metrics (positions at risk, max loss/gain)
        - Performance metrics (latency, last sync)
    """
    try:
        monitor = get_realtime_monitor(db)
        metrics = await monitor.get_metrics()
        
        return {
            "success": True,
            "metrics": metrics
        }
    except Exception as e:
        logger.error(f"❌ Error getting realtime metrics: {e}")
        return {
            "success": False,
            "error": str(e)
        }


@api_router.get("/live/monitoring/alerts/stoploss")
async def get_stoploss_alerts():
    """
    Get positions approaching stop-loss (instant - from cache)
    
    Returns list of positions at risk
    """
    try:
        monitor = get_realtime_monitor(db)
        alerts = await monitor.check_stop_loss_alerts()
        
        return {
            "success": True,
            "alerts": alerts,
            "count": len(alerts)
        }
    except Exception as e:
        logger.error(f"❌ Error getting SL alerts: {e}")
        return {
            "success": False,
            "error": str(e),
            "alerts": []
        }


@api_router.get("/live/monitoring/alerts/takeprofit")
async def get_takeprofit_alerts():
    """
    Get positions approaching take-profit (instant - from cache)
    
    Returns list of positions near TP
    """
    try:
        monitor = get_realtime_monitor(db)
        alerts = await monitor.check_take_profit_alerts()
        
        return {
            "success": True,
            "alerts": alerts,
            "count": len(alerts)
        }
    except Exception as e:
        logger.error(f"❌ Error getting TP alerts: {e}")
        return {
            "success": False,
            "error": str(e),
            "alerts": []
        }


@api_router.get("/live/monitoring/position/{ticket}")
async def get_position_details(ticket: int):
    """
    Get details for a specific position by ticket (instant - from cache)
    
    Args:
        ticket: Position ticket number
    """
    try:
        monitor = get_realtime_monitor(db)
        position = await monitor.get_position_by_ticket(ticket)
        
        if position is None:
            return {
                "success": False,
                "error": f"Position {ticket} not found",
                "position": None
            }
        
        return {
            "success": True,
            "position": position
        }
    except Exception as e:
        logger.error(f"❌ Error getting position {ticket}: {e}")
        return {
            "success": False,
            "error": str(e),
            "position": None
        }


@api_router.get("/live/monitoring/symbol/{symbol}")
async def get_positions_by_symbol(symbol: str):
    """
    Get all positions for a specific symbol (instant - from cache)
    
    Args:
        symbol: Trading symbol (e.g., GBPUSD)
    """
    try:
        monitor = get_realtime_monitor(db)
        positions = await monitor.get_positions_by_symbol(symbol.upper())
        
        return {
            "success": True,
            "symbol": symbol.upper(),
            "positions": positions,
            "count": len(positions)
        }
    except Exception as e:
        logger.error(f"❌ Error getting positions for {symbol}: {e}")
        return {
            "success": False,
            "error": str(e),
            "positions": []
        }


# ========== END REAL-TIME MONITORING ENDPOINTS ==========

# ========== ACTIVE POSITION MANAGEMENT ENDPOINTS ==========

@api_router.get("/live/monitoring/closures/history")
async def get_closure_history(
    limit: int = 50,
    symbol: Optional[str] = None,
    hours: int = 24
):
    """
    Get history of automatically closed positions
    
    Args:
        limit: Max number of results (default: 50)
        symbol: Filter by symbol (optional)
        hours: Look back hours (default: 24)
    """
    try:
        manager = get_active_position_manager(db)
        history = await manager.get_closure_history(limit=limit, symbol=symbol, hours=hours)
        
        # Convert datetime objects to ISO strings
        for item in history:
            if "timestamp" in item and hasattr(item["timestamp"], "isoformat"):
                item["timestamp"] = item["timestamp"].isoformat()
        
        return {
            "success": True,
            "closures": history,
            "count": len(history),
            "filters": {
                "limit": limit,
                "symbol": symbol,
                "hours": hours
            }
        }
    except Exception as e:
        logger.error(f"❌ Error getting closure history: {e}")
        return {
            "success": False,
            "error": str(e),
            "closures": []
        }


@api_router.get("/live/monitoring/closures/stats")
async def get_closure_stats():
    """Get statistics about automatically closed positions"""
    try:
        manager = get_active_position_manager(db)
        stats = await manager.get_closure_stats()
        
        return stats
    except Exception as e:
        logger.error(f"❌ Error getting closure stats: {e}")
        return {
            "success": False,
            "error": str(e)
        }


# ========== END ACTIVE POSITION MANAGEMENT ENDPOINTS ==========

# ========== SIGNAL ANALYSIS ENDPOINTS ==========

@api_router.get("/live/signals/all")
async def get_all_signals(
    hours: int = 24,
    limit: int = 200,
    validated_only: bool = False,
    signal_type: Optional[str] = None,
    symbol: Optional[str] = None
):
    """
    Récupère TOUS les signaux (validés et non validés) pour analyse
    
    Args:
        hours: Période en heures (défaut: 24h)
        limit: Nombre max de résultats (défaut: 200)
        validated_only: Si True, ne montre que les signaux validés
        signal_type: Filtrer par type (BUY, SELL, HOLD)
        symbol: Filtrer par symbole
    """
    try:
        from datetime import timedelta
        start_time = datetime.now(timezone.utc) - timedelta(hours=hours)
        
        # Build query
        query = {"timestamp": {"$gte": start_time.isoformat()}}
        
        if validated_only:
            query["is_validated"] = True
        
        if signal_type:
            query["signal"] = signal_type.upper()
        
        if symbol:
            query["symbol"] = symbol.upper()
        
        # Get signals
        cursor = db.signal_logs.find(query).sort("timestamp", -1).limit(limit)
        signals = await cursor.to_list(length=limit)
        
        # Convert ObjectId to string for JSON serialization
        for signal in signals:
            if "_id" in signal:
                signal["_id"] = str(signal["_id"])
        
        # Calculate statistics
        total_signals = len(signals)
        validated_count = sum(1 for s in signals if s.get("is_validated"))
        non_validated_count = total_signals - validated_count
        
        buy_count = sum(1 for s in signals if s.get("signal") == "BUY")
        sell_count = sum(1 for s in signals if s.get("signal") == "SELL")
        hold_count = sum(1 for s in signals if s.get("signal") == "HOLD")
        
        executed_count = sum(1 for s in signals if s.get("signal_executed") == True)
        
        # Group by validation reason
        validation_reasons = {}
        for s in signals:
            reason = s.get("validation_reason", "Unknown")
            validation_reasons[reason] = validation_reasons.get(reason, 0) + 1
        
        return {
            "success": True,
            "signals": signals,
            "count": total_signals,
            "statistics": {
                "total": total_signals,
                "validated": validated_count,
                "non_validated": non_validated_count,
                "buy_signals": buy_count,
                "sell_signals": sell_count,
                "hold_signals": hold_count,
                "executed": executed_count,
                "validation_reasons": validation_reasons
            },
            "filters": {
                "hours": hours,
                "limit": limit,
                "validated_only": validated_only,
                "signal_type": signal_type,
                "symbol": symbol
            }
        }
        
    except Exception as e:
        logger.error(f"❌ Error getting all signals: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return {
            "success": False,
            "error": str(e),
            "signals": []
        }


@api_router.get("/live/signals/validation-stats")
async def get_validation_statistics(hours: int = 24):
    """
    Statistiques détaillées sur la validation des signaux
    """
    try:
        from datetime import timedelta
        start_time = datetime.now(timezone.utc) - timedelta(hours=hours)
        
        query = {"timestamp": {"$gte": start_time.isoformat()}}
        cursor = db.signal_logs.find(query)
        signals = await cursor.to_list(length=1000)
        
        # Analyse détaillée
        total = len(signals)
        validated = sum(1 for s in signals if s.get("is_validated"))
        non_validated = total - validated
        
        validation_rate = (validated / total * 100) if total > 0 else 0
        
        # Raisons de non-validation
        non_validation_reasons = {}
        for s in signals:
            if not s.get("is_validated"):
                reason = s.get("validation_reason", "Unknown")
                non_validation_reasons[reason] = non_validation_reasons.get(reason, 0) + 1
        
        # Signaux par type
        by_type = {
            "BUY": {"total": 0, "validated": 0, "executed": 0},
            "SELL": {"total": 0, "validated": 0, "executed": 0},
            "HOLD": {"total": 0, "validated": 0, "executed": 0}
        }
        
        for s in signals:
            sig_type = s.get("signal", "HOLD")
            if sig_type in by_type:
                by_type[sig_type]["total"] += 1
                if s.get("is_validated"):
                    by_type[sig_type]["validated"] += 1
                if s.get("signal_executed"):
                    by_type[sig_type]["executed"] += 1
        
        return {
            "success": True,
            "period_hours": hours,
            "total_signals": total,
            "validated": validated,
            "non_validated": non_validated,
            "validation_rate": round(validation_rate, 2),
            "by_signal_type": by_type,
            "non_validation_reasons": non_validation_reasons
        }
        
    except Exception as e:
        logger.error(f"❌ Error getting validation stats: {e}")
        return {
            "success": False,
            "error": str(e)
        }


# ========== END SIGNAL ANALYSIS ENDPOINTS ==========

# ========== ECONOMIC CALENDAR ENDPOINTS ==========

@api_router.get("/economic-calendar/events")
async def get_all_economic_events():
    """
    Get all economic events from ForexFactory (this week)
    For News page display
    """
    try:
        # Update cache if needed
        await economic_calendar.update_events()
        
        # Get all cached events
        events = economic_calendar._event_cache
        
        # Format events for frontend
        formatted_events = []
        for event in events:
            formatted_events.append({
                "date": event.get("date", "").isoformat() if hasattr(event.get("date", ""), "isoformat") else str(event.get("date", "")),
                "currency": event.get("currency", ""),
                "title": event.get("title", ""),
                "impact": event.get("impact", "").capitalize(),
                "previous": event.get("previous", ""),
                "forecast": event.get("forecast", ""),
                "actual": event.get("actual", "")
            })
        
        return {
            "success": True,
            "events": formatted_events,
            "count": len(formatted_events)
        }
    except Exception as e:
        logger.error(f"❌ Error getting economic events: {e}")
        return {
            "success": False,
            "error": str(e),
            "events": []
        }


@api_router.get("/live/calendar/upcoming")
async def get_upcoming_economic_events(
    hours: int = 24,
    currency: Optional[str] = None,
    high_impact_only: bool = False
):
    """
    Récupère les événements économiques à venir
    
    Args:
        hours: Période en heures (défaut: 24h)
        currency: Filtrer par devise (ex: USD, EUR)
        high_impact_only: Si True, seulement les événements à fort impact
    """
    try:
        events = economic_calendar.get_upcoming_events(hours=hours, currency=currency)
        
        if high_impact_only:
            events = [e for e in events if e["impact"] == "high"]
        
        return {
            "success": True,
            "events": events,
            "count": len(events),
            "filters": {
                "hours": hours,
                "currency": currency,
                "high_impact_only": high_impact_only
            }
        }
    except Exception as e:
        logger.error(f"❌ Error getting economic events: {e}")
        return {
            "success": False,
            "error": str(e),
            "events": []
        }


@api_router.get("/live/calendar/check/{symbol}")
async def check_symbol_can_trade(symbol: str):
    """
    Vérifie si un symbole peut être tradé maintenant (pas de news bloquante)
    
    Args:
        symbol: Symbole à vérifier (ex: GBPUSD)
    """
    try:
        can_trade, reason = economic_calendar.can_trade_now(symbol.upper())
        
        # Récupérer le prochain événement pour ce symbole
        next_event = economic_calendar.get_next_high_impact_event(symbol.upper())
        
        return {
            "success": True,
            "symbol": symbol.upper(),
            "can_trade": can_trade,
            "reason": reason,
            "next_high_impact_event": next_event
        }
    except Exception as e:
        logger.error(f"❌ Error checking symbol: {e}")
        return {
            "success": False,
            "error": str(e),
            "can_trade": True  # Fail-safe: autoriser en cas d'erreur
        }


@api_router.get("/live/signal-logs/debug")
async def debug_signal_logs():
    """Debug endpoint to check signal logs in database"""
    try:
        # Get all signal logs (no time filter)
        all_logs = await db.signal_logs.find({}, {"_id": 0}).sort("timestamp", -1).limit(50).to_list(50)
        
        # Get executed logs
        executed_logs = await db.signal_logs.find({"signal_executed": True}, {"_id": 0}).sort("timestamp", -1).limit(50).to_list(50)
        
        # Get recent logs (last 24h)
        time_threshold = datetime.now(timezone.utc) - timedelta(hours=24)
        recent_logs = await db.signal_logs.find(
            {"timestamp": {"$gte": time_threshold.isoformat()}}, 
            {"_id": 0}
        ).sort("timestamp", -1).limit(50).to_list(50)
        
        return {
            "success": True,
            "total_logs": len(all_logs),
            "executed_count": len(executed_logs),
            "recent_24h_count": len(recent_logs),
            "sample_all_logs": all_logs[:5],
            "sample_executed_logs": executed_logs[:5],
            "sample_recent_logs": recent_logs[:5],
            "timestamp_format_example": datetime.now(timezone.utc).isoformat() if all_logs else None
        }
    except Exception as e:
        logger.error(f"❌ Error debugging signal logs: {e}")
        import traceback
        return {
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }


@api_router.get("/live/candles/{symbol}")
async def get_historical_candles(
    symbol: str,
    timeframe: str = "M15",
    bars: int = 200
):
    """
    Get historical candlestick data from MetaTrader 5
    
    Args:
        symbol: Trading symbol (e.g., EURUSD, GBPUSD)
        timeframe: Timeframe (M1, M5, M15, M30, H1, H4, D1)
        bars: Number of bars to fetch (default: 200)
    
    Returns:
        Array of candlestick data in lightweight-charts format
    """
    try:
        # Get MT5 connection
        mt5, is_real, error = get_mt5_connection()
        if error:
            logger.error(f"❌ MT5 connection error: {error}")
            raise HTTPException(status_code=500, detail=f"MT5 connection error: {error}")
        
        # Determine if bridge or direct
        is_bridge = _is_bridge_module(mt5)
        
        # Map timeframe string to MT5 constant
        timeframe_map = {
            "M1": 1, "M5": 5, "M15": 15, "M30": 30,
            "H1": 60, "H4": 240, "D1": 1440
        }
        
        if is_bridge:
            tf_value = timeframe_map.get(timeframe, 15)
            logger.info(f"🔍 Fetching {bars} {timeframe} candles for {symbol} via bridge (tf={tf_value})")
        else:
            tf_constants = {
                "M1": mt5.TIMEFRAME_M1, "M5": mt5.TIMEFRAME_M5,
                "M15": mt5.TIMEFRAME_M15, "M30": mt5.TIMEFRAME_M30,
                "H1": mt5.TIMEFRAME_H1, "H4": mt5.TIMEFRAME_H4,
                "D1": mt5.TIMEFRAME_D1
            }
            tf_value = tf_constants.get(timeframe, mt5.TIMEFRAME_M15)
            logger.info(f"🔍 Fetching {bars} {timeframe} candles for {symbol} via direct MT5")
        
        # Fetch historical data
        rates = mt5.copy_rates_from_pos(symbol, tf_value, 0, bars)
        
        if rates is None or len(rates) == 0:
            logger.warning(f"⚠️ No candle data available for {symbol} on {timeframe}")
            raise HTTPException(status_code=404, detail=f"No data available for {symbol}")
        
        # Convert to lightweight-charts format and calculate indicators
        candles = []
        for rate in rates:
            # Handle numpy structured array (numpy.void)
            try:
                candles.append({
                    "time": int(rate['time']),  # Unix timestamp
                    "open": float(rate['open']),
                    "high": float(rate['high']),
                    "low": float(rate['low']),
                    "close": float(rate['close']),
                    "volume": float(rate['tick_volume']) if 'tick_volume' in rate.dtype.names else 0
                })
            except Exception as e:
                logger.debug(f"Error converting rate: {e}")
                continue
        
        # Calculate indicators for each candle
        # Convert to DataFrame for easier calculation
        df = pd.DataFrame(candles)
        
        # Calculate MA Fast (20 periods) and MA Slow (50 periods)
        df['ma_fast'] = df['close'].rolling(window=20, min_periods=1).mean()
        df['ma_slow'] = df['close'].rolling(window=50, min_periods=1).mean()
        
        # Calculate FVG and OB zones using strategy indicators
        try:
            from FTMO_SMC_ICT_BEST import calculate_indicators
            # ✅ FIX: Calculate only up to current bar (no look-ahead)
            df_with_indicators = calculate_indicators(df, max_index=len(df))
            
            # Extract FVG, OB, and EQH/EQL zones from dataframe attributes
            fvg_bullish_zones = df_with_indicators.attrs.get('fvg_bullish_zones', [])
            fvg_bearish_zones = df_with_indicators.attrs.get('fvg_bearish_zones', [])
            ob_bullish_zones = df_with_indicators.attrs.get('ob_bullish_zones', [])
            ob_bearish_zones = df_with_indicators.attrs.get('ob_bearish_zones', [])
            eqh_zones = df_with_indicators.attrs.get('eqh_zones', [])
            eql_zones = df_with_indicators.attrs.get('eql_zones', [])
            
            # Convert zones to serializable format with timestamps
            def zone_to_dict(zone, candles_list):
                start_idx = int(zone['start_idx'])
                end_idx = int(zone['end_idx'])
                return {
                    'upper': float(zone['upper']),
                    'lower': float(zone['lower']),
                    'start_time': candles_list[start_idx]['time'] if start_idx < len(candles_list) else candles_list[-1]['time'],
                    'end_time': candles_list[end_idx]['time'] if end_idx < len(candles_list) else candles_list[-1]['time']
                }
            
            # Convert EQH/EQL zones (different format - single price level)
            def eq_zone_to_dict(zone, candles_list):
                start_idx = int(zone['start_idx'])
                end_idx = int(zone['end_idx'])
                price = float(zone['price'])
                # Create small zone around the price level (0.02% buffer)
                buffer = price * 0.0002
                return {
                    'price': price,
                    'upper': price + buffer,
                    'lower': price - buffer,
                    'count': int(zone['count']),
                    'start_time': candles_list[start_idx]['time'] if start_idx < len(candles_list) else candles_list[-1]['time'],
                    'end_time': candles_list[end_idx]['time'] if end_idx < len(candles_list) else candles_list[-1]['time']
                }
            
            fvg_bullish_data = [zone_to_dict(z, candles) for z in fvg_bullish_zones]
            fvg_bearish_data = [zone_to_dict(z, candles) for z in fvg_bearish_zones]
            ob_bullish_data = [zone_to_dict(z, candles) for z in ob_bullish_zones]
            ob_bearish_data = [zone_to_dict(z, candles) for z in ob_bearish_zones]
            eqh_data = [eq_zone_to_dict(z, candles) for z in eqh_zones]
            eql_data = [eq_zone_to_dict(z, candles) for z in eql_zones]
            
        except Exception as e:
            logger.warning(f"Could not calculate FVG/OB/EQ zones: {e}")
            fvg_bullish_data = []
            fvg_bearish_data = []
            ob_bullish_data = []
            ob_bearish_data = []
            eqh_data = []
            eql_data = []
        
        # Add MA values back to candles
        for i, candle in enumerate(candles):
            candle['ma_fast'] = float(df['ma_fast'].iloc[i]) if not pd.isna(df['ma_fast'].iloc[i]) else None
            candle['ma_slow'] = float(df['ma_slow'].iloc[i]) if not pd.isna(df['ma_slow'].iloc[i]) else None
        
        logger.info(f"✅ Fetched {len(candles)} candles for {symbol} with indicators (FVG: {len(fvg_bullish_data)+len(fvg_bearish_data)}, OB: {len(ob_bullish_data)+len(ob_bearish_data)}, EQH: {len(eqh_data)}, EQL: {len(eql_data)})")
        
        return {
            "success": True,
            "symbol": symbol,
            "timeframe": timeframe,
            "bars": len(candles),
            "candles": candles,
            "fvg_bullish_zones": fvg_bullish_data,
            "fvg_bearish_zones": fvg_bearish_data,
            "ob_bullish_zones": ob_bullish_data,
            "ob_bearish_zones": ob_bearish_data,
            "eqh_zones": eqh_data,
            "eql_zones": eql_data
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Error fetching candles for {symbol}: {e}")
        import traceback
        logger.error(traceback.format_exc())
        raise HTTPException(status_code=500, detail=str(e))


@api_router.post("/live/calendar/refresh")
async def refresh_economic_calendar():
    """Force la mise à jour du calendrier économique"""
    try:
        success = await economic_calendar.update_events(force=True)
        
        if success:
            events = economic_calendar.get_upcoming_events(hours=24)
            high_impact = [e for e in events if e["impact"] == "high"]
            
            return {
                "success": True,
                "message": "Calendar updated successfully",
                "total_events": len(events),
                "high_impact_events": len(high_impact),
                "last_update": economic_calendar.last_update.isoformat() if economic_calendar.last_update else None
            }
        else:
            return {
                "success": False,
                "error": "Failed to update calendar"
            }
    except Exception as e:
        logger.error(f"❌ Error refreshing calendar: {e}")
        return {
            "success": False,
            "error": str(e)
        }


@api_router.post("/live/calendar/clear")
async def clear_economic_calendar():
    """Vide complètement le cache du calendrier économique"""
    try:
        economic_calendar.events_cache = []
        economic_calendar.last_update = None
        logger.info("🗑️ Economic calendar cache cleared")
        return {
            "success": True,
            "message": "Calendar cache cleared - no events will block trades until next refresh"
        }
    except Exception as e:
        logger.error(f"❌ Error clearing calendar: {e}")
        return {"success": False, "error": str(e)}


@api_router.post("/live/calendar/disable")
async def disable_news_filter():
    """Désactive complètement le filtre news en vidant le cache"""
    try:
        # Vider le cache pour désactiver le blocage
        economic_calendar.events_cache = []
        economic_calendar.last_update = datetime.now(timezone.utc)  # Empêche le refresh auto
        logger.warning("⚠️ NEWS FILTER DISABLED - No trades will be blocked by news")
        return {
            "success": True,
            "message": "News filter disabled - no events will block trades",
            "warning": "Trades peuvent être exécutés pendant les annonces à fort impact"
        }
    except Exception as e:
        return {"success": False, "error": str(e)}


# ========== END ECONOMIC CALENDAR ENDPOINTS ==========

class TestTradeRequest(BaseModel):
    symbol: str = "EURUSD"
    order_type: str = "BUY"  # BUY or SELL
    volume: float = 0.01
    sl_percent: float = 2.0  # Stop loss percentage
    tp_percent: float = 3.0  # Take profit percentage

@api_router.get("/live/test-trade/status")
async def get_test_trade_status():
    """Get the current trading mode (mock or real)"""
    USE_REAL_MT5 = os.getenv('USE_REAL_MT5', 'false').lower() == 'true'
    LIVE_TRADING_ENABLED = os.getenv('LIVE_TRADING_ENABLED', 'false').lower() == 'true'
    
    # Check if MT5 Bridge is available and connected
    bridge_connected = False
    bridge_account = None
    if MT5_BRIDGE_AVAILABLE and bridge_client:
        try:
            bridge_info = bridge_client.get_account_info()
            if bridge_info and bridge_info.get("success"):
                bridge_connected = True
                bridge_account = bridge_info.get("login")
                logger.info(f"🌉 Bridge connected: Account {bridge_account}")
        except Exception as e:
            logger.debug(f"Bridge not connected: {e}")
    
    # Check if real MT5 is connected directly
    mt5_real_connected = False
    mt5_account = None
    try:
        import MetaTrader5 as mt5
        if mt5.terminal_info() is not None:
            account_info = mt5.account_info()
            if account_info is not None:
                mt5_real_connected = True
                mt5_account = account_info.login
    except:
        pass
    
    # Get settings to check configured account
    settings = await db.settings.find_one({}, {"_id": 0})
    configured_account = settings.get("mt5_account") if settings else None
    configured_server = settings.get("mt5_server") if settings else None
    
    # Determine mode with priority: Bridge > Direct MT5 > Mock
    mode = "MOCK"
    if bridge_connected and configured_account:
        mode = "REAL_BRIDGE"
    elif mt5_real_connected and configured_account and str(mt5_account) == str(configured_account):
        mode = "REAL"
    elif USE_REAL_MT5 and LIVE_TRADING_ENABLED:
        mode = "REAL (env enabled)"
    elif USE_REAL_MT5:
        mode = "REAL (disabled)"
    elif configured_account and configured_server:
        mode = "MOCK (credentials saved)"
    
    return {
        "mode": mode,
        "use_real_mt5": USE_REAL_MT5,
        "live_trading_enabled": LIVE_TRADING_ENABLED,
        "mock_connected": mt5_mock._state.connected,
        "real_mt5_connected": mt5_real_connected,
        "bridge_connected": bridge_connected,
        "mt5_account": mt5_account or bridge_account,
        "configured_account": configured_account,
        "configured_server": configured_server
    }

@api_router.post("/live/test-trade")
async def test_trade(request: TestTradeRequest):
    """
    Execute a test trade manually (for testing purposes)
    ⚠️ WARNING: This will execute a REAL trade if MT5 credentials are configured
    """
    USE_REAL_MT5 = os.getenv('USE_REAL_MT5', 'false').lower() == 'true'
    LIVE_TRADING_ENABLED = os.getenv('LIVE_TRADING_ENABLED', 'false').lower() == 'true'
    
    logger.info(f"🧪 TEST TRADE REQUEST - USE_REAL_MT5={USE_REAL_MT5}, LIVE_TRADING_ENABLED={LIVE_TRADING_ENABLED}")
    logger.info(f"🧪 Request: {request.model_dump()}")
    
    # Try to get MT5 credentials from database
    settings = await db.settings.find_one({}, {"_id": 0})
    mt5_account = None
    mt5_password = None
    mt5_server = None
    
    if settings:
        mt5_account = settings.get("mt5_account")
        mt5_password = settings.get("mt5_password")  # May not be stored for security
        mt5_server = settings.get("mt5_server")
    
    logger.info(f"🔍 MT5 Credentials from DB: account={mt5_account}, server={mt5_server}")
    
    mt5 = mt5_mock
    use_real_mt5_for_trade = False
    
    # Get MT5 connection using global credentials
    logger.info("🔍 Getting MT5 connection for test trade...")
    
    # Load credentials from database if not in global state
    if not _mt5_credentials.get('account') and mt5_account:
        _mt5_credentials['account'] = str(mt5_account)
        _mt5_credentials['password'] = mt5_password
        _mt5_credentials['server'] = mt5_server
        logger.info("📥 Loaded credentials from database into global state")
    
    mt5, is_real, error = get_mt5_connection(force_reconnect=False)
    
    if is_real:
        use_real_mt5_for_trade = True
        logger.info("✅✅✅ Using REAL MT5 connection for test trade ✅✅✅")
    else:
        # If bridge is available, try to force connection
        if MT5_BRIDGE_AVAILABLE and bridge_client and bridge_client.is_available():
            logger.info("🌉 Bridge available, attempting direct connection...")
            if mt5_account and mt5_password and mt5_server:
                try:
                    result = bridge_client.connect(int(mt5_account), mt5_password, mt5_server)
                    if result and result.get("success"):
                        logger.info("✅✅✅ Connected to MT5 via Bridge for test trade ✅✅✅")
                        mt5 = bridge_client
                        use_real_mt5_for_trade = True
                    else:
                        logger.warning(f"⚠️ Bridge connection failed: {result.get('error') if result else 'Unknown'}")
                        use_real_mt5_for_trade = False
                except Exception as e:
                    logger.warning(f"⚠️ Bridge connection error: {e}")
                    use_real_mt5_for_trade = False
            else:
                logger.warning("⚠️ No credentials available for bridge connection")
                use_real_mt5_for_trade = False
        else:
            use_real_mt5_for_trade = False
            logger.warning(f"⚠️ Using MOCK MT5 for test trade. Error: {error}")
            logger.warning("💡 Make sure you clicked 'Connect' in Settings with your credentials")
    
    # If we have credentials but MT5 module is not available, or if USE_REAL_MT5 is false
    # We'll use mock but try to get real balance
    if not use_real_mt5_for_trade and mt5_account and mt5_server:
        # Try to get real balance from MT5 even in mock mode
        try:
            import MetaTrader5 as mt5_temp
            if mt5_temp.initialize():
                # We can't login without password, so we'll use mock
                mt5_temp.shutdown()
        except:
            pass
    
    # Check connection for real MT5
    if use_real_mt5_for_trade:
        # Check if using bridge or direct MT5
        is_bridge = _is_bridge_module(mt5)
        
        if is_bridge:
            # Bridge returns dict
            account_info_dict = mt5.get_account_info()
            if not account_info_dict or not account_info_dict.get("success"):
                logger.error("❌ MT5 not connected via bridge")
                raise HTTPException(status_code=500, detail="MT5 not connected")
            if not account_info_dict.get("trade_allowed", True):
                logger.error("❌ Trading is disabled on this account")
                raise HTTPException(status_code=400, detail="Trading is disabled on this account")
            margin_free = account_info_dict.get("margin_free", 0)
            if margin_free < 100:
                logger.error(f"❌ Insufficient margin: {margin_free:.2f}")
                raise HTTPException(status_code=400, detail=f"Insufficient margin: {margin_free:.2f}")
        else:
            # Direct MT5 returns object
            account_info = mt5.account_info()
            if account_info is None:
                logger.error("❌ MT5 not connected")
                raise HTTPException(status_code=500, detail="MT5 not connected")
            if hasattr(account_info, 'trade_allowed') and not account_info.trade_allowed:
                logger.error("❌ Trading is disabled on this account")
                raise HTTPException(status_code=400, detail="Trading is disabled on this account")
            if hasattr(account_info, 'margin_free') and account_info.margin_free < 100:
                logger.error(f"❌ Insufficient margin: {account_info.margin_free:.2f}")
                raise HTTPException(status_code=400, detail=f"Insufficient margin: {account_info.margin_free:.2f}")
    
    # Validate order type
    if request.order_type.upper() not in ["BUY", "SELL"]:
        raise HTTPException(status_code=400, detail="order_type must be BUY or SELL")
    
    order_type = request.order_type.upper()
    
    try:
        # Determine execution mode - use real MT5 if we successfully connected
        # For test trade, we allow real trading if MT5 is connected (even without env vars)
        # This allows testing on real account when user explicitly connected via Settings
        use_real_trading = use_real_mt5_for_trade
        logger.info(f"🔍 Execution mode: {'REAL' if use_real_trading else 'MOCK'}")
        
        if use_real_trading:
            logger.info("=" * 80)
            logger.info("🔍 VERIFYING MT5 CONNECTION FOR TEST TRADE")
            logger.info("=" * 80)
            
            # Verify MT5 is still connected (handle bridge vs direct MT5)
            is_bridge_check = _is_bridge_module(mt5)
            if is_bridge_check:
                # Bridge returns dict
                account_info_dict = mt5.get_account_info()
                if not account_info_dict or not account_info_dict.get("success"):
                    logger.error("❌ MT5 bridge connection lost! Attempting reconnect...")
                    mt5, use_real_trading, error = get_mt5_connection(force_reconnect=True)
                    if not use_real_trading:
                        logger.error(f"❌ Failed to reconnect: {error}")
                        raise HTTPException(status_code=500, detail=f"MT5 connection lost and reconnect failed: {error}")
                    account_info_dict = mt5.get_account_info()
                    if not account_info_dict or not account_info_dict.get("success"):
                        raise HTTPException(status_code=500, detail="MT5 bridge connection failed")
                
                account_login = account_info_dict.get('login')
                account_balance = account_info_dict.get('balance')
                trade_allowed = account_info_dict.get('trade_allowed', True)
                logger.info(f"✅ MT5 Bridge Connection verified - Account: {account_login}, Balance: {account_balance}")
                
                if not trade_allowed:
                    logger.error("❌ Trading is DISABLED on this account!")
                    raise HTTPException(status_code=400, detail="Trading is disabled on this MT5 account")
            else:
                # Direct MT5 returns object
                account_info_check = mt5.account_info()
                if account_info_check is None:
                    logger.error("❌ MT5 account_info is None! Connection lost!")
                    # Try to reconnect
                    mt5, use_real_trading, error = get_mt5_connection(force_reconnect=True)
                    if not use_real_trading:
                        logger.error(f"❌ Failed to reconnect: {error}")
                        raise HTTPException(status_code=500, detail=f"MT5 connection lost and reconnect failed: {error}")
                    account_info_check = mt5.account_info()
                    if account_info_check is None:
                        raise HTTPException(status_code=500, detail="MT5 connection failed")
                
                logger.info(f"✅ MT5 Connection verified - Account: {account_info_check.login}, Balance: {account_info_check.balance}")
                
                # Check if trading is allowed
                if hasattr(account_info_check, 'trade_allowed') and not account_info_check.trade_allowed:
                    logger.error("❌ Trading is DISABLED on this account!")
                    raise HTTPException(status_code=400, detail="Trading is disabled on this MT5 account")
            
            # Handle bridge vs direct MT5 for symbol operations
            is_bridge_symbol = _is_bridge_module(mt5)
            
            if is_bridge_symbol:
                # Bridge operations
                logger.info(f"🔍 Getting symbol info for {request.symbol} via bridge...")
                symbol_info_dict = mt5.get_symbol_info(request.symbol)
                if not symbol_info_dict or not symbol_info_dict.get("success"):
                    logger.error(f"❌ Symbol {request.symbol} not found via bridge")
                    raise HTTPException(status_code=404, detail=f"Symbol {request.symbol} not found")
                
                # Get current tick via bridge (from symbol_info)
                bid = symbol_info_dict.get('bid', 0)
                ask = symbol_info_dict.get('ask', 0)
                if bid == 0 or ask == 0:
                    logger.error(f"❌ Failed to get tick for {request.symbol} via bridge")
                    raise HTTPException(status_code=500, detail=f"Failed to get tick for {request.symbol}")
                
                logger.info(f"✅ Current tick via bridge: Bid={bid}, Ask={ask}")
                
                # Validate volume
                min_lot = symbol_info_dict.get('volume_min', 0.01)
                max_lot = symbol_info_dict.get('volume_max', 100)
                lot_step = symbol_info_dict.get('volume_step', 0.01)
                digits = symbol_info_dict.get('digits', 5)
                
                if request.volume < min_lot:
                    request.volume = min_lot
                if request.volume > max_lot:
                    request.volume = max_lot
                
                # Normalize volume to lot step
                request.volume = round(request.volume / lot_step) * lot_step
                
                # Calculate SL/TP prices
                if order_type == "BUY":
                    entry_price = ask
                    sl_price = entry_price * (1 - request.sl_percent / 100)
                    tp_price = entry_price * (1 + request.tp_percent / 100)
                else:  # SELL
                    entry_price = bid
                    sl_price = entry_price * (1 + request.sl_percent / 100)
                    tp_price = entry_price * (1 - request.tp_percent / 100)
                
                # Normalize prices
                sl_price = round(sl_price, digits)
                tp_price = round(tp_price, digits)
            else:
                # Direct MT5 operations
                # Enable symbol for trading (CRITICAL - must be done before trading)
                logger.info(f"🔍 Enabling symbol {request.symbol} for trading...")
                if not mt5.symbol_select(request.symbol, True):
                    error = mt5.last_error()
                    logger.error(f"❌ Failed to enable symbol {request.symbol}: {error}")
                    raise HTTPException(status_code=400, detail=f"Symbol {request.symbol} cannot be enabled for trading. Error: {error}")
                
                # Get symbol info
                logger.info(f"🔍 Getting symbol info for {request.symbol}...")
                symbol_info = mt5.symbol_info(request.symbol)
                if symbol_info is None:
                    logger.error(f"❌ Symbol {request.symbol} not found in MT5")
                    raise HTTPException(status_code=404, detail=f"Symbol {request.symbol} not found")
                
                # Check if symbol is visible and tradeable
                if not symbol_info.visible:
                    logger.warning(f"⚠️ Symbol {request.symbol} is not visible, attempting to make it visible...")
                    if not mt5.symbol_select(request.symbol, True):
                        raise HTTPException(status_code=400, detail=f"Symbol {request.symbol} is not visible and cannot be enabled")
                
                logger.info(f"✅ Symbol info: Min lot={symbol_info.volume_min}, Max lot={symbol_info.volume_max}, Digits={symbol_info.digits}")
                logger.info(f"✅ Symbol visible: {symbol_info.visible}, Tradeable: {getattr(symbol_info, 'trade_mode', 'Unknown')}")
                
                # Get current tick
                logger.info(f"🔍 Getting current tick for {request.symbol}...")
                tick = mt5.symbol_info_tick(request.symbol)
                if tick is None:
                    logger.error(f"❌ Failed to get tick for {request.symbol}")
                    raise HTTPException(status_code=500, detail=f"Failed to get tick for {request.symbol}")
                
                logger.info(f"✅ Current tick: Bid={tick.bid}, Ask={tick.ask}")
                
                # Validate volume
                min_lot = symbol_info.volume_min
                max_lot = symbol_info.volume_max
                lot_step = symbol_info.volume_step
                
                if request.volume < min_lot:
                    request.volume = min_lot
                if request.volume > max_lot:
                    request.volume = max_lot
                
                # Normalize volume to lot step
                request.volume = round(request.volume / lot_step) * lot_step
                
                # Calculate SL/TP prices
                if order_type == "BUY":
                    entry_price = tick.ask
                    sl_price = entry_price * (1 - request.sl_percent / 100)
                    tp_price = entry_price * (1 + request.tp_percent / 100)
                else:  # SELL
                    entry_price = tick.bid
                    sl_price = entry_price * (1 + request.sl_percent / 100)
                    tp_price = entry_price * (1 - request.tp_percent / 100)
                
                # Normalize prices
                digits = symbol_info.digits
                sl_price = round(sl_price, digits)
                tp_price = round(tp_price, digits)
            
            # Use the new execute_mt5_order function
            logger.info("=" * 80)
            logger.info("🚀 EXECUTING TEST TRADE ORDER")
            logger.info(f"   Order Type: {order_type}")
            logger.info(f"   Symbol: {request.symbol}")
            logger.info(f"   Volume: {request.volume} lots")
            logger.info("=" * 80)
            
            result = execute_mt5_order(
                mt5_module=mt5,
                symbol=request.symbol,
                signal=order_type,
                volume=request.volume,
                entry_price=None,  # Use market price
                stop_loss=sl_price,
                take_profit=tp_price,
                strategy_name=f"TEST_TRADE_{order_type}"
            )
            
            if result:
                logger.info(f"✅ TEST TRADE EXECUTED: {order_type} {request.symbol}")
                return {
                    "success": True,
                    "message": f"Test trade executed successfully",
                    "order_type": order_type,
                    "symbol": request.symbol,
                    "volume": request.volume,
                    "entry_price": result.get('entry_price'),
                    "sl_price": result.get('stop_loss'),
                    "tp_price": result.get('take_profit'),
                    "deal": result.get('ticket'),
                    "retcode": result.get('retcode')
                }
            else:
                error = mt5.last_error() if is_real else "Order execution failed"
                logger.error(f"❌ TEST TRADE FAILED: {error}")
                raise HTTPException(status_code=500, detail=f"Order failed: {error}")
        
        else:
            # Mock trade - use execute_mt5_order for consistency
            logger.info(f"🔧 Checking mock connection status: {mt5_mock._state.connected}")
            if not mt5_mock._state.connected:
                logger.info("🔧 Initializing mock MT5...")
                mt5_mock.initialize()
                logger.info(f"✅ Mock MT5 initialized: {mt5_mock._state.connected}")
            
            # Calculate mock prices with SL/TP
            mock_price = 1.1000  # Base mock price
            if order_type == "BUY":
                sl_price = mock_price * (1 - request.sl_percent / 100)
                tp_price = mock_price * (1 + request.tp_percent / 100)
            else:  # SELL
                sl_price = mock_price * (1 + request.sl_percent / 100)
                tp_price = mock_price * (1 - request.tp_percent / 100)
            
            logger.info(f"🧪 [MOCK] TEST TRADE: {order_type} {request.volume} lots of {request.symbol}")
            
            result = execute_mt5_order(
                mt5_module=mt5_mock,
                symbol=request.symbol,
                signal=order_type,
                volume=request.volume,
                entry_price=mock_price,
                stop_loss=sl_price,
                take_profit=tp_price,
                strategy_name=f"TEST_TRADE_{order_type}"
            )
            
            if result:
                logger.info(f"✅ [MOCK] TEST TRADE EXECUTED: {order_type} {request.symbol}")
                return {
                    "success": True,
                    "message": f"[MOCK] Test trade executed (simulation mode)",
                    "order_type": order_type,
                    "symbol": request.symbol,
                    "volume": request.volume,
                    "entry_price": result.get('entry_price', mock_price),
                    "sl_price": result.get('stop_loss', sl_price),
                    "tp_price": result.get('take_profit', tp_price),
                    "deal": result.get('ticket'),
                    "note": "This is a mock trade. Connect to real MT5 account in Settings for live trading."
                }
            else:
                error_msg = "Mock order execution failed"
                logger.error(f"❌ [MOCK] TEST TRADE FAILED: {error_msg}")
                raise HTTPException(status_code=500, detail=f"Mock trade failed: {error_msg}")
    
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error in test trade: {e}")
        import traceback
        logger.error(traceback.format_exc())
        raise HTTPException(status_code=500, detail=f"Error executing test trade: {str(e)}")

@api_router.get("/backtest/config")
async def get_backtest_config():
    """Get last backtest configuration"""
    config = await db.backtest_config.find_one({}, {"_id": 0})
    if not config:
        return {
            "strategy_name": "",
            "symbol": "EURUSD",
            "timeframe": "H1",
            "start_date": "2024-01-01",
            "end_date": "2024-12-31",
            "initial_capital": 10000,
            "risk_per_trade": 0.5  # Corrigé: 0.5% au lieu de 1%
        }
    return config

@api_router.post("/backtest/config")
async def save_backtest_config(config: BacktestConfig):
    """Save backtest configuration"""
    config_dict = config.model_dump()
    config_dict["updated_at"] = datetime.now(timezone.utc).isoformat()
    
    await db.backtest_config.update_one(
        {},
        {"$set": config_dict},
        upsert=True
    )
    return {"success": True, "message": "Backtest configuration saved successfully"}

# Strategies endpoints
@api_router.get("/strategies")
async def get_strategies():
    """Get the canonical list of available strategies with metadata."""
    return await canonical_list_strategies()


# ============================================================================
# USER PREFERENCES - INDICATOR SETTINGS
# ============================================================================

@api_router.get("/user/indicator-settings")
async def get_indicator_settings():
    """
    Get user's saved indicator visibility settings from database
    
    Returns:
        Dict with indicator settings (showMAFast, showMASlow, showBOS, etc.)
    """
    try:
        # Get settings from database
        settings_doc = await db.user_preferences.find_one({"type": "indicator_settings"})
        
        # Default settings if not found
        default_settings = {
            "showMAFast": True,
            "showMASlow": True,
            "showBOS": True,
            "showCHoCH": True,
            "showFVG": True,
            "showOB": True,
            "showEQH": True,
            "showEQL": True,
            "showSessions": True,
        }
        
        if settings_doc and "settings" in settings_doc:
            return {
                "success": True,
                "settings": settings_doc["settings"]
            }
        else:
            return {
                "success": True,
                "settings": default_settings
            }
    except Exception as e:
        logger.error(f"Error loading indicator settings: {e}")
        return {
            "success": False,
            "error": str(e),
            "settings": {
                "showMAFast": True,
                "showMASlow": True,
                "showBOS": True,
                "showCHoCH": True,
                "showFVG": True,
                "showOB": True,
                "showEQH": True,
                "showEQL": True,
                "showSessions": True,
            }
        }


@api_router.post("/user/indicator-settings")
async def save_indicator_settings(settings: dict):
    """
    Save user's indicator visibility settings to database
    
    Args:
        settings: Dict with indicator visibility flags
    
    Returns:
        Success confirmation
    """
    try:
        # Upsert settings to database
        await db.user_preferences.update_one(
            {"type": "indicator_settings"},
            {
                "$set": {
                    "type": "indicator_settings",
                    "settings": settings,
                    "updated_at": datetime.now(timezone.utc)
                }
            },
            upsert=True
        )
        
        logger.info(f"✅ Saved indicator settings: {settings}")
        
        return {
            "success": True,
            "message": "Indicator settings saved successfully"
        }
    except Exception as e:
        logger.error(f"Error saving indicator settings: {e}")
        raise HTTPException(status_code=500, detail=f"Error saving settings: {str(e)}")


# Include the router in the main app
app.include_router(api_router)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=os.environ.get('CORS_ORIGINS', '*').split(','),
    allow_methods=["*"],
    allow_headers=["*"],
)

# Configure logging
logging.basicConfig(
    level=logging.DEBUG,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Try to import MT5 Bridge Client (after logger is defined)
MT5_BRIDGE_AVAILABLE = False
bridge_client = None

try:
    from mt5_bridge_client import bridge_client as bc
    bridge_client = bc
    if bridge_client and bridge_client.is_available():
        MT5_BRIDGE_AVAILABLE = True
        logger.info("=" * 80)
        logger.info("MT5 BRIDGE SERVICE DETECTED")
        logger.info("   Backend will use bridge for REAL MT5 connection")
        logger.info("=" * 80)
    else:
        logger.info("MT5 Bridge module imported but service not available")
except ImportError:
    logger.info("MT5 Bridge client not found (will use direct MT5 connection)")
except Exception as e:
    logger.warning(f"Error checking MT5 Bridge: {e}")

@app.on_event("shutdown")
async def shutdown_db_client():
    global position_sync_service
    if position_sync_service is not None:
        try:
            await position_sync_service.stop()
        except Exception as exc:
            logger.warning(f"⚠️ Error stopping PositionSyncService: {exc}")
    
    client.close()

# Track indicator alerts to avoid repeated logging spam
missing_indicator_alerts: Set[Tuple[str, str]] = set()

def _is_bridge_module(module: Any) -> bool:
    """Return True if module behaves like the MT5 bridge client."""
    from mt5_bridge_client import MT5BridgeClient
    return isinstance(module, MT5BridgeClient) or (
        hasattr(module, "order_send")
        and hasattr(module, "get_account_info")
        and not hasattr(module, "symbol_info")
    )

def _get_tick_data(mt5_module: Any, symbol: str) -> Optional[Any]:
    """
    Get tick data (bid/ask) from MT5 module, handling both bridge and direct MT5.
    Returns an object with .bid and .ask attributes, or None if failed.
    """
    if _is_bridge_module(mt5_module):
        # Bridge client: use the bridge's /mt5/tick endpoint directly
        try:
            import requests
            response = requests.get(
                f"http://host.docker.internal:5000/mt5/tick/{symbol}",
                timeout=5
            )
            if response.status_code == 200:
                data = response.json()
                if data.get("success"):
                    # Create a simple object with bid/ask attributes
                    class TickInfo:
                        def __init__(self, bid, ask):
                            self.bid = bid
                            self.ask = ask
                    return TickInfo(data.get("bid", 0.0), data.get("ask", 0.0))
        except Exception as e:
            logging.error(f"❌ Error getting tick from bridge: {e}")
            return None
    else:
        # Direct MT5 or mock: use symbol_info_tick
        if hasattr(mt5_module, 'symbol_info_tick'):
            return mt5_module.symbol_info_tick(symbol)
    return None

def _get_positions(mt5_module: Any, symbol: Optional[str] = None) -> list:
    """
    Get positions from MT5 module, handling both bridge and direct MT5.
    Returns a list of positions (can be empty if no positions).
    """
    if _is_bridge_module(mt5_module):
        # Bridge client: use get_positions method
        return mt5_module.get_positions(symbol=symbol)
    else:
        # Direct MT5 or mock: use positions_get
        if hasattr(mt5_module, 'positions_get'):
            positions = mt5_module.positions_get(symbol=symbol)
            # Convert tuple to list for consistency
            return list(positions) if positions else []
    return []
