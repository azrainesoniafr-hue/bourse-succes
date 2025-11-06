from fastapi import FastAPI, APIRouter, HTTPException, BackgroundTasks
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
import os
import logging
from pathlib import Path
from pydantic import BaseModel, Field, ConfigDict
from typing import List, Dict, Optional, Any
import uuid
from datetime import datetime, timezone, timedelta
import asyncio
import numpy as np
import pandas as pd
import mt5_mock
import mt5_indicators
import strategy_config

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

# MongoDB connection
mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ['DB_NAME']]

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
    risk_per_trade: float = 1.0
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

# Backtest execution function
async def run_backtest_task(job_id: str, config: BacktestConfig):
    """Execute backtest in background"""
    try:
        # Update job status to running
        await db.backtest_jobs.update_one(
            {"id": job_id},
            {"$set": {"status": "running", "started_at": datetime.now(timezone.utc).isoformat()}}
        )
        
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
        
        # Get MT5 indicators based on strategy
        indicators = _get_strategy_indicators(config.strategy_name, config.symbol, timeframe)
        
        if indicators is None:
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
        
        for i in range(min_period, len(df)):
            current_price = df.iloc[i]['close']
            
            # Get trading signal based on strategy
            signal = _get_trading_signal(config.strategy_name, df, i, indicators)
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
                
                atr_value = df.iloc[i].get('atr', np.nan)
                if pd.notna(atr_value) and atr_value > 0:
                    # Use 2x ATR for stop loss (in price units)
                    stop_loss_distance = atr_value * 2
                    take_profit_distance = atr_value * 3  # 1.5:1 risk/reward
                else:
                    # Fallback: use percentage-based (1% for forex is more realistic)
                    stop_loss_distance = current_price * 0.01  # 1% stop loss
                    take_profit_distance = current_price * 0.02  # 2% take profit
                
                # Calculate stop loss and take profit prices
                stop_loss = current_price - stop_loss_distance
                take_profit = current_price + take_profit_distance
                
                # Calculate stop loss in pips
                stop_loss_pips = stop_loss_distance / pip_value
                
                # Calculate lot size: risk_amount = stop_loss_pips * lot_size * pip_value_per_lot
                # So: lot_size = risk_amount / (stop_loss_pips * pip_value_per_lot)
                if stop_loss_pips > 0:
                    lot_size = risk_amount / (stop_loss_pips * pip_value_per_lot)
                    # Minimum 0.01 lot, maximum based on capital (safety)
                    lot_size = max(0.01, min(lot_size, capital / 1000))
                else:
                    lot_size = 0.01  # Default minimum
                    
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
            
            # Sell signal or check stop/target
            elif position is not None:
                exit_price = current_price
                exit_time = df.iloc[i]['time']
                exit_reason = None
                
                # Check stop loss first (highest priority)
                if current_price <= position['stop_loss']:
                    exit_price = position['stop_loss']
                    exit_reason = 'stop_loss'
                # Check take profit
                elif current_price >= position['take_profit']:
                    exit_price = position['take_profit']
                    exit_reason = 'take_profit'
                # Check signal reversal
                elif signal == 'SELL':
                    exit_reason = 'signal'
                
                if exit_reason:
                    # Calculate PnL for forex position
                    # For forex: PnL = (exit_price - entry_price) / pip_value * lot_size * pip_value_per_lot
                    # 1 lot = 100,000 units, 1 pip = 0.0001 for most pairs (except JPY)
                    pip_value = 0.0001 if 'JPY' not in config.symbol else 0.01
                    contract_size = 100000  # Standard lot size
                    price_diff = exit_price - position['entry_price']
                    
                    # Calculate pips moved
                    pips = price_diff / pip_value
                    # PnL = pips * lot_size * pip_value_per_lot
                    # For 1 lot, 1 pip = $10 for most pairs, $1 for JPY pairs
                    pip_value_per_lot = 10.0 if 'JPY' not in config.symbol else 1.0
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
                    
                    position = None
        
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
        
        # Save result to database
        await db.backtest_results.insert_one(result)
        
        # Update job status
        await db.backtest_jobs.update_one(
            {"id": job_id},
            {"$set": {
                "status": "completed",
                "completed_at": datetime.now(timezone.utc).isoformat(),
                "result_id": result["id"]
            }}
        )
        
        logger.info(f"Backtest {job_id} completed: {total_trades} trades, {win_rate:.1f}% win rate, {total_return:.2f}% return")
        logger.info(f"Signal statistics: BUY={signal_count['BUY']}, SELL={signal_count['SELL']}, HOLD={signal_count['HOLD']}")
        
    except Exception as e:
        logger.error(f"Backtest {job_id} failed: {str(e)}")
        await db.backtest_jobs.update_one(
            {"id": job_id},
            {"$set": {
                "status": "failed",
                "error": str(e),
                "completed_at": datetime.now(timezone.utc).isoformat()
            }}
        )


def _get_strategy_indicators(strategy_name: str, symbol: str, timeframe: int) -> Optional[Dict[str, np.ndarray]]:
    """
    Get MT5 indicators for a specific strategy using MT5 native indicators
    Returns dictionary of indicator names and their values
    """
    indicators = {}
    
    try:
        if strategy_name == "MovingAverage":
            # Moving Average Crossover Strategy - Uses MT5 EMA indicators
            indicators['ma_fast'] = mt5_indicators.iMA(symbol, timeframe, 9, 0, 1, 0)   # EMA 9 from MT5
            indicators['ma_slow'] = mt5_indicators.iMA(symbol, timeframe, 21, 0, 1, 0)  # EMA 21 from MT5
            
        elif strategy_name == "RSI":
            # RSI Strategy - Uses MT5 RSI indicator
            indicators['rsi'] = mt5_indicators.iRSI(symbol, timeframe, 14, 0)  # RSI 14 from MT5
            indicators['ma'] = mt5_indicators.iMA(symbol, timeframe, 21, 0, 0, 0)  # SMA 21 from MT5 for trend filter
            
        elif strategy_name == "MACD":
            # MACD Strategy - Uses MT5 MACD indicator
            macd_result = mt5_indicators.iMACD(symbol, timeframe, 12, 26, 9, 0)  # MACD from MT5
            if macd_result:
                indicators['macd'], indicators['signal'], indicators['histogram'] = macd_result
            
        elif strategy_name == "SMC_ICT":
            # Smart Money Concepts - Uses custom SMC indicators
            indicators['ma_fast'] = mt5_indicators.iMA(symbol, timeframe, 9, 0, 1, 0)   # EMA 9 from MT5
            indicators['ma_slow'] = mt5_indicators.iMA(symbol, timeframe, 21, 0, 1, 0)  # EMA 21 from MT5
            indicators['atr'] = mt5_indicators.iATR(symbol, timeframe, 14)  # ATR from MT5 for volatility
            
            # FVG (Fair Value Gap)
            fvg_result = mt5_indicators.iCustomMulti(symbol, timeframe, "Examples\\FVG_SMC", 4, 
                                                      3, True, True, 500, 5.0)
            if fvg_result:
                indicators['fvg_bullish_upper'], indicators['fvg_bullish_lower'], \
                indicators['fvg_bearish_upper'], indicators['fvg_bearish_lower'] = fvg_result
            
            # Order Blocks
            ob_result = mt5_indicators.iCustomMulti(symbol, timeframe, "Examples\\OrderBlocks", 4,
                                                    20, 10, 3, 1.0)
            if ob_result:
                indicators['ob_bullish_upper'], indicators['ob_bullish_lower'], \
                indicators['ob_bearish_upper'], indicators['ob_bearish_lower'] = ob_result
            
            # Liquidity Zones
            liquidity_result = mt5_indicators.iCustomMulti(symbol, timeframe, "Examples\\LiquidityZones", 2,
                                                           50, 0.0005, 2, 5)
            if liquidity_result:
                indicators['liquidity_bullish'], indicators['liquidity_bearish'] = liquidity_result
            
            # Market Structure (BOS/CHoCH)
            structure_result = mt5_indicators.iCustomMulti(symbol, timeframe, "Examples\\MarketStructure", 2,
                                                            5, 10, 0.001)
            if structure_result:
                indicators['bos'], indicators['choch'] = structure_result
            
        elif strategy_name == "PriceAction":
            # Price Action Strategy - Uses custom price pattern indicators
            indicators['ma_fast'] = mt5_indicators.iMA(symbol, timeframe, 9, 0, 1, 0)   # EMA 9 from MT5
            indicators['ma_slow'] = mt5_indicators.iMA(symbol, timeframe, 21, 0, 1, 0)  # EMA 21 from MT5
            indicators['atr'] = mt5_indicators.iATR(symbol, timeframe, 14)  # ATR from MT5
            stoch_result = mt5_indicators.iStochastic(symbol, timeframe, 14, 3, 3, 0, 0)  # Stochastic from MT5
            if stoch_result:
                indicators['stoch_k'], indicators['stoch_d'] = stoch_result
            
            # Price Patterns
            patterns_result = mt5_indicators.iCustomMulti(symbol, timeframe, "Examples\\PricePatterns", 3,
                                                           0.6, 0.6, True, True, True)
            if patterns_result:
                indicators['pin_bar'], indicators['engulfing'], indicators['inside_bar'] = patterns_result
            
        elif strategy_name == "SupportResistance":
            # Support/Resistance Strategy - Uses custom AutoSR indicator
            indicators['ma_fast'] = mt5_indicators.iMA(symbol, timeframe, 9, 0, 1, 0)   # EMA 9 from MT5
            indicators['ma_slow'] = mt5_indicators.iMA(symbol, timeframe, 21, 0, 1, 0)  # EMA 21 from MT5
            indicators['rsi'] = mt5_indicators.iRSI(symbol, timeframe, 14, 0)  # RSI from MT5 for confirmation
            
            # Auto Support/Resistance levels
            sr_result = mt5_indicators.iCustomMulti(symbol, timeframe, "Examples\\AutoSR", 2,
                                                     50, 2, 0.5)
            if sr_result:
                indicators['support_level'], indicators['resistance_level'] = sr_result
                
        elif strategy_name == "Swing":
            # Swing Trading Strategy - Uses custom swing highs/lows indicator
            indicators['ma_fast'] = mt5_indicators.iMA(symbol, timeframe, 21, 0, 1, 0)   # EMA 21 from MT5
            indicators['ma_slow'] = mt5_indicators.iMA(symbol, timeframe, 50, 0, 1, 0)   # EMA 50 from MT5
            adx_result = mt5_indicators.iADX(symbol, timeframe, 14)  # ADX from MT5 for trend strength
            if adx_result:
                indicators['adx'], indicators['plus_di'], indicators['minus_di'] = adx_result
            
            # Swing Highs/Lows
            swing_result = mt5_indicators.iCustomMulti(symbol, timeframe, "Examples\\SwingHighsLows", 2, 5)
            if swing_result:
                indicators['swing_high'], indicators['swing_low'] = swing_result
            
        elif strategy_name == "ORB":
            # Opening Range Breakout - Uses custom OpeningRange indicator
            indicators['ma_fast'] = mt5_indicators.iMA(symbol, timeframe, 5, 0, 1, 0)   # EMA 5 from MT5
            indicators['ma_slow'] = mt5_indicators.iMA(symbol, timeframe, 13, 0, 1, 0)  # EMA 13 from MT5
            indicators['rsi'] = mt5_indicators.iRSI(symbol, timeframe, 14, 0)  # RSI from MT5
            indicators['atr'] = mt5_indicators.iATR(symbol, timeframe, 14)  # ATR from MT5 for volatility
            
            # Opening Range
            orb_result = mt5_indicators.iCustomMulti(symbol, timeframe, "Examples\\OpeningRange", 2,
                                                     60, 0)  # 60 minutes, default timeframe
            if orb_result:
                indicators['or_high'], indicators['or_low'] = orb_result
            
        elif strategy_name == "Scalping":
            # Scalping Strategy - Uses MT5 fast indicators
            indicators['ma_fast'] = mt5_indicators.iMA(symbol, timeframe, 5, 0, 1, 0)   # EMA 5 from MT5
            indicators['ma_slow'] = mt5_indicators.iMA(symbol, timeframe, 13, 0, 1, 0)  # EMA 13 from MT5
            indicators['rsi'] = mt5_indicators.iRSI(symbol, timeframe, 14, 0)  # RSI from MT5
            stoch_result = mt5_indicators.iStochastic(symbol, timeframe, 5, 3, 3, 0, 0)  # Stochastic from MT5
            if stoch_result:
                indicators['stoch_k'], indicators['stoch_d'] = stoch_result
            
        elif strategy_name == "SupplyDemand":
            # Supply/Demand Zones - Uses custom SupplyDemandZones indicator
            indicators['ma'] = mt5_indicators.iMA(symbol, timeframe, 50, 0, 0, 0)  # SMA 50 from MT5
            indicators['rsi'] = mt5_indicators.iRSI(symbol, timeframe, 14, 0)  # RSI from MT5
            indicators['atr'] = mt5_indicators.iATR(symbol, timeframe, 14)  # ATR from MT5
            
            # Supply/Demand Zones
            sd_result = mt5_indicators.iCustomMulti(symbol, timeframe, "Examples\\SupplyDemandZones", 4,
                                                     20, 3, 0.002, 200)
            if sd_result:
                indicators['supply_upper'], indicators['supply_lower'], \
                indicators['demand_upper'], indicators['demand_lower'] = sd_result
            
        elif strategy_name == "Fibonacci":
            # Fibonacci Retracement - Uses custom AutoFibonacci indicator
            indicators['ma'] = mt5_indicators.iMA(symbol, timeframe, 50, 0, 0, 0)  # SMA 50 from MT5
            indicators['rsi'] = mt5_indicators.iRSI(symbol, timeframe, 14, 0)  # RSI from MT5
            cci = mt5_indicators.iCCI(symbol, timeframe, 14, 0)  # CCI from MT5
            if cci is not None:
                indicators['cci'] = cci
            
            # Auto Fibonacci levels
            fib_result = mt5_indicators.iCustomMulti(symbol, timeframe, "Examples\\AutoFibonacci", 4,
                                                     100, True, True, True, True)
            if fib_result:
                indicators['fib_0'], indicators['fib_236'], \
                indicators['fib_382'], indicators['fib_500'] = fib_result[:4]
                if len(fib_result) > 4:
                    indicators['fib_618'], indicators['fib_100'] = fib_result[4:6]
            
        else:
            # Default: Moving Average crossover with MT5 indicators
            indicators['ma_fast'] = mt5_indicators.iMA(symbol, timeframe, 9, 0, 1, 0)   # EMA 9 from MT5
            indicators['ma_slow'] = mt5_indicators.iMA(symbol, timeframe, 21, 0, 1, 0)  # EMA 21 from MT5
            
    except Exception as e:
        logger.error(f"Error calculating MT5 indicators for {strategy_name}: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return None
    
    # Validate that all indicators were calculated
    for key, value in indicators.items():
        if value is None:
            logger.warning(f"Indicator {key} returned None for strategy {strategy_name}")
    
    return indicators


def _get_trading_signal(strategy_name: str, df: pd.DataFrame, index: int, indicators: Dict) -> str:
    """
    Get trading signal based on strategy and indicators
    Returns 'BUY', 'SELL', or 'HOLD'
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
                    
        elif strategy_name == "SMC_ICT":
            # SMC/ICT Strategy using custom SMC indicators
            ma_fast = df.iloc[index]['ma_fast']
            ma_slow = df.iloc[index]['ma_slow']
            
            # Get custom indicators
            fvg_bullish_upper = df.iloc[index].get('fvg_bullish_upper', np.nan)
            fvg_bullish_lower = df.iloc[index].get('fvg_bullish_lower', np.nan)
            fvg_bearish_upper = df.iloc[index].get('fvg_bearish_upper', np.nan)
            fvg_bearish_lower = df.iloc[index].get('fvg_bearish_lower', np.nan)
            ob_bullish_upper = df.iloc[index].get('ob_bullish_upper', np.nan)
            ob_bullish_lower = df.iloc[index].get('ob_bullish_lower', np.nan)
            liquidity_bullish = df.iloc[index].get('liquidity_bullish', np.nan)
            liquidity_bearish = df.iloc[index].get('liquidity_bearish', np.nan)
            bos = df.iloc[index].get('bos', np.nan)
            choch = df.iloc[index].get('choch', np.nan)
            
            if pd.notna(ma_fast) and pd.notna(ma_slow):
                # ICT Logic with FVG, Order Blocks, Liquidity
                if ma_fast > ma_slow:  # Uptrend
                    # Buy signals: FVG bullish, Order Block bullish, or liquidity sweep bullish
                    if pd.notna(fvg_bullish_lower) and current_price >= fvg_bullish_lower and current_price <= fvg_bullish_upper:
                        return 'BUY'
                    if pd.notna(ob_bullish_lower) and current_price >= ob_bullish_lower and current_price <= ob_bullish_upper:
                        return 'BUY'
                    if pd.notna(liquidity_bullish):
                        return 'BUY'
                    if pd.notna(choch) and choch > 0:  # Bullish CHoCH
                        return 'BUY'
                    # Fallback: simple uptrend
                        return 'BUY'
                        
                elif ma_fast < ma_slow:  # Downtrend
                    # Sell signals: FVG bearish, Order Block bearish, or liquidity sweep bearish
                    if pd.notna(fvg_bearish_lower) and current_price >= fvg_bearish_lower and current_price <= fvg_bearish_upper:
                        return 'SELL'
                    if pd.notna(ob_bearish_lower) and current_price >= ob_bearish_lower and current_price <= ob_bearish_upper:
                        return 'SELL'
                    if pd.notna(liquidity_bearish):
                        return 'SELL'
                    if pd.notna(choch) and choch > 0:  # Bearish CHoCH
                        return 'SELL'
                    # Fallback: simple downtrend
                        return 'SELL'
                    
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
    # Validate timeframe for strategy
    if not strategy_config.is_timeframe_allowed(config.strategy_name, config.timeframe):
        allowed_timeframes = strategy_config.get_allowed_timeframes(config.strategy_name)
        default_timeframe = strategy_config.get_default_timeframe(config.strategy_name)
        
        # Use default timeframe if provided one is not allowed
        logger.warning(
            f"Timeframe {config.timeframe} not allowed for strategy {config.strategy_name}. "
            f"Allowed: {allowed_timeframes}. Using default: {default_timeframe}"
        )
        config.timeframe = default_timeframe
    
    # Store backtest job in database
    job_id = str(uuid.uuid4())
    job_doc = {
        "id": job_id,
        "status": "pending",
        "config": config.model_dump(),
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.backtest_jobs.insert_one(job_doc)
    
    # Add background task to run backtest
    background_tasks.add_task(run_backtest_task, job_id, config)
    
    return {"job_id": job_id, "status": "pending", "message": "Backtest queued"}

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
                        "server": db_status.get("server", "FTMO-Demo"),
                        "account": db_status.get("account", 1511983419),
                        "profit": db_status.get("total_pnl", 0.0)
                    }
    except Exception as e:
        logger.error(f"Error checking MT5 connection: {e}")
    
    if not status:
        return {
            "is_running": False,
            "mt5_connected": mt5_connected,
            "active_strategies": [],
            "account_balance": account_info.get("balance", 0.0) if account_info else 0.0,
            "open_positions": 0,
            "total_pnl": account_info.get("profit", 0.0) if account_info else 0.0,
            "server": account_info.get("server", "Not connected") if account_info else "Not connected"
        }
    
    # Update connection status
    status['mt5_connected'] = mt5_connected
    if account_info:
        status['account_balance'] = account_info.get("balance", status.get('account_balance', 0.0))
        status['total_pnl'] = account_info.get("profit", status.get('total_pnl', 0.0))
        status['server'] = account_info.get("server", status.get('server', "Not connected"))
    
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
        if settings and settings.get("mt5_account") and settings.get("mt5_password"):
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
                is_bridge = (mt5 == bridge_client)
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
        else:
            logger.info("ℹ️ No saved MT5 credentials found in database")
    except Exception as e:
        logger.error(f"❌ Error loading MT5 credentials from database: {e}")

@app.on_event("startup")
async def startup_event():
    """Load MT5 credentials on app startup"""
    logger.info("🚀 Application starting up...")
    await load_mt5_credentials_from_db()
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
        is_bridge = (mt5_module == bridge_client)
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
            tick = mt5_module.symbol_info_tick(symbol)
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
                "comment": f"{strategy_name} - Live Trading" if strategy_name else "Live Trading",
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
                positions = mt5_module.positions_get(symbol=symbol)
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

async def live_trading_loop():
    """Main loop for live trading"""
    global live_trading_active
    logger.info("=" * 80)
    logger.info("🚀 LIVE TRADING LOOP STARTED")
    logger.info("=" * 80)
    
    USE_REAL_MT5 = os.getenv('USE_REAL_MT5', 'false').lower() == 'true'
    LIVE_TRADING_ENABLED = os.getenv('LIVE_TRADING_ENABLED', 'false').lower() == 'true'
    
    logger.info(f"🔍 Environment variables: USE_REAL_MT5={USE_REAL_MT5}, LIVE_TRADING_ENABLED={LIVE_TRADING_ENABLED}")
    
    # Get MT5 connection using global credentials
    logger.info("🔍 Getting MT5 connection for live trading...")
    mt5, is_real, error = get_mt5_connection(force_reconnect=True)
    
    if is_real:
        logger.info("=" * 80)
        logger.info("✅✅✅ LIVE TRADING USING REAL MT5 ✅✅✅")
        logger.info("=" * 80)
        USE_REAL_MT5 = True
    else:
        logger.warning("=" * 80)
        logger.warning(f"⚠️⚠️⚠️ LIVE TRADING USING MOCK MT5 ⚠️⚠️⚠️")
        logger.warning(f"   Error: {error}")
        logger.warning("   💡 Connect via Settings to use real account")
        logger.warning("=" * 80)
        USE_REAL_MT5 = False
        mt5 = mt5_mock
    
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
            
            # Check MT5 connection (bridge or direct)
            mt5_connected = False
            account_info = None
            try:
                if USE_REAL_MT5:
                    # Check if using bridge or direct MT5
                    is_bridge = (mt5 == bridge_client)
                    if is_bridge:
                        # Bridge connection check
                        account_info_dict = mt5.get_account_info()
                        if account_info_dict and account_info_dict.get("success"):
                            mt5_connected = True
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
            
            # Execute real trades if MT5 is connected (via bridge or direct)
            # Don't require LIVE_TRADING_ENABLED if we have a real MT5 connection
            if USE_REAL_MT5 and not LIVE_TRADING_ENABLED:
                logger.info("ℹ️ LIVE_TRADING_ENABLED=false but MT5 is connected - Will execute REAL trades")
                # Continue to execute trades since we have real MT5 connection
            
            # Get default symbol and timeframe for each strategy
            signals_checked = 0
            trades_executed = 0
            
            for strategy_name in active_strategies:
                try:
                    # Get strategy configuration
                    default_timeframe = strategy_config.get_default_timeframe(strategy_name)
                    default_symbol = "EURUSD"  # Default symbol
                    
                    # Map timeframe string to MT5 constant
                    # Use bridge client constants if using bridge, otherwise use mt5_mock or real mt5
                    if USE_REAL_MT5 and (mt5 == bridge_client):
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
                    
                    # Get recent price data (last 100 bars for indicators)
                    if USE_REAL_MT5:
                        # Check if using bridge or direct MT5
                        is_bridge_rates = (mt5 == bridge_client)
                        if is_bridge_rates:
                            rates = mt5.copy_rates_from_pos(default_symbol, timeframe, 0, 100)
                        else:
                            rates = mt5.copy_rates_from_pos(default_symbol, timeframe, 0, 100)
                    else:
                        rates = mt5_mock.copy_rates_from_pos(default_symbol, timeframe, 0, 100)
                    
                    if rates is None or len(rates) == 0:
                        logger.warning(f"No data for {default_symbol} {default_timeframe}")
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
                    indicators = _get_strategy_indicators(strategy_name, default_symbol, timeframe)
                    if indicators is None:
                        logger.warning(f"Failed to get indicators for {strategy_name}")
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
                    
                    current_index = len(df) - 1
                    signal = _get_trading_signal(strategy_name, df, current_index, indicators)
                    signals_checked += 1
                    
                    # Check existing positions for this symbol
                    if USE_REAL_MT5:
                        # Check if using bridge or direct MT5
                        is_bridge = (mt5 == bridge_client)
                        if is_bridge:
                            positions_list = mt5.get_positions(symbol=default_symbol)
                            positions = positions_list if positions_list else []
                        else:
                            positions = mt5.positions_get(symbol=default_symbol)
                    else:
                        positions = mt5_mock.positions_get(symbol=default_symbol)
                    
                    has_position = len(positions) > 0
                    current_price = df.iloc[current_index]['close']
                    
                    # Execute trades based on signal
                    if signal == 'BUY' and not has_position:
                        # Place buy order using the new execute_mt5_order function
                        try:
                            logger.info("=" * 80)
                            logger.info(f"📈 BUY SIGNAL DETECTED for {default_symbol}")
                            logger.info(f"   Strategy: {strategy_name}")
                            logger.info(f"   Current Price: {current_price}")
                            logger.info("=" * 80)
                            
                            # Verify MT5 connection
                            if is_real:
                                is_bridge_check = (mt5 == bridge_client)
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
                            
                            # Calculate lot size (safe minimum)
                            lot_size = 0.01  # Default safe lot size
                            if is_real:
                                is_bridge_symbol = (mt5 == bridge_client)
                                if is_bridge_symbol:
                                    symbol_info_dict = mt5.get_symbol_info(default_symbol)
                                    if symbol_info_dict and symbol_info_dict.get("success"):
                                        lot_size = max(symbol_info_dict.get("volume_min", 0.01), 0.01)
                                else:
                                    symbol_info = mt5.symbol_info(default_symbol)
                                    if symbol_info:
                                        lot_size = max(symbol_info.volume_min, 0.01)
                            
                            # Execute order using the new function
                            result = execute_mt5_order(
                                mt5_module=mt5_module,
                                symbol=default_symbol,
                                signal='BUY',
                                volume=lot_size,
                                entry_price=None,  # Use market price
                                stop_loss=None,   # Calculate automatically (2%)
                                take_profit=None,  # Calculate automatically (3%)
                                strategy_name=strategy_name
                            )
                            
                            if result:
                                trades_executed += 1
                                logger.info(f"✅✅✅ BUY ORDER EXECUTED SUCCESSFULLY ✅✅✅")
                                logger.info(f"   Strategy: {strategy_name}")
                                logger.info(f"   Symbol: {default_symbol}")
                                logger.info(f"   Ticket: {result.get('ticket', 'N/A')}")
                                logger.info(f"   Volume: {lot_size} lots")
                            else:
                                logger.error(f"❌ Failed to execute BUY order for {strategy_name} on {default_symbol}")
                                
                        except Exception as e:
                            logger.error(f"Error executing BUY order: {e}")
                            import traceback
                            logger.error(traceback.format_exc())
                    
                    elif signal == 'SELL' and has_position:
                        # Close position
                        try:
                            for pos in positions:
                                if is_real:
                                    # Get symbol info for filling mode
                                    symbol_info = mt5.symbol_info(default_symbol)
                                    filling_mode = mt5.ORDER_FILLING_FOK
                                    if symbol_info and symbol_info.filling_mode & mt5.ORDER_FILLING_IOC:
                                        filling_mode = mt5.ORDER_FILLING_IOC
                                    elif symbol_info and symbol_info.filling_mode & mt5.ORDER_FILLING_FOK:
                                        filling_mode = mt5.ORDER_FILLING_FOK
                                    
                                    # Determine order type to close position
                                    if pos.type == mt5.ORDER_TYPE_BUY:
                                        close_type = mt5.ORDER_TYPE_SELL
                                        tick = mt5.symbol_info_tick(default_symbol)
                                        close_price = tick.bid if tick else pos.price
                                    else:
                                        close_type = mt5.ORDER_TYPE_BUY
                                        tick = mt5.symbol_info_tick(default_symbol)
                                        close_price = tick.ask if tick else pos.price
                                    
                                    request = {
                                        "action": mt5.TRADE_ACTION_DEAL,
                                        "symbol": default_symbol,
                                        "volume": pos.volume,
                                        "type": close_type,
                                        "position": pos.ticket,
                                        "price": close_price,
                                        "deviation": 20,
                                        "magic": 234000,
                                        "comment": f"Close {strategy_name}",
                                        "type_time": mt5.ORDER_TIME_GTC,
                                        "type_filling": filling_mode,
                                    }
                                    
                                    logger.info(f"🔄 Attempting to CLOSE position {pos.ticket} for {default_symbol}")
                                    result = mt5.order_send(request)
                                    
                                    if result is None:
                                        logger.error(f"❌ Close order result is None")
                                        continue
                                    
                                    retcode = result.retcode if hasattr(result, 'retcode') else result.get("retcode", -1)
                                    
                                    if retcode == mt5.TRADE_RETCODE_DONE:
                                        trades_executed += 1
                                        deal = result.deal if hasattr(result, 'deal') else result.get("deal", 0)
                                        logger.info(f"✅ Position CLOSED for {strategy_name} on {default_symbol} - Deal: {deal}")
                                    else:
                                        error_code, error_desc = mt5.last_error()
                                        logger.warning(f"❌ Failed to close position: Retcode={retcode}, Error={error_code}:{error_desc}")
                                
                                else:
                                    # Mock: remove position
                                    mt5_mock._state.positions = [p for p in mt5_mock._state.positions if p['symbol'] != default_symbol]
                                    trades_executed += 1
                                    logger.info(f"✅ [MOCK] Position CLOSED for {strategy_name} on {default_symbol}")
                                    
                        except Exception as e:
                            logger.error(f"Error executing SELL order: {e}")
                            import traceback
                            logger.error(traceback.format_exc())
                
                except Exception as e:
                    logger.error(f"Error processing strategy {strategy_name}: {e}")
            
            # Update status
            await db.live_status.update_one(
                {},
                {"$set": {
                    "is_running": True,
                    "active_strategies": active_strategies,
                    "last_check": datetime.now(timezone.utc).isoformat(),
                    "signals_checked": signals_checked,
                    "trades_executed": trades_executed,
                    "updated_at": datetime.now(timezone.utc).isoformat()
                }},
                upsert=True
            )
            
            logger.debug(f"Live trading: {signals_checked} signals checked, {trades_executed} trades executed")
            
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
            is_bridge = (mt5 == bridge_client)
            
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

@api_router.get("/live/positions")
async def get_open_positions():
    """Get current open positions"""
    positions = await db.positions.find({"status": "open"}, {"_id": 0}).to_list(100)
    return positions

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
            "ftmo_weekend_closing": True
        }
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

@api_router.get("/live/strategies")
async def get_live_strategies():
    """Get enabled strategies for live trading"""
    config = await db.live_strategies.find_one({}, {"_id": 0})
    if not config:
        # Default enabled strategies
        default = {
            "SMC_ICT": True,
            "ORB": True,
            "Swing": True,
            "MovingAverage": False,
            "RSI": True,
            "MACD": False,
            "SupportResistance": True,
            "PriceAction": True,
            "SupplyDemand": True,
            "Scalping": False,
            "Fibonacci": False
        }
        await db.live_strategies.update_one(
            {},
            {"$set": {"enabled_strategies": default, "updated_at": datetime.now(timezone.utc).isoformat()}},
            upsert=True
        )
        return {"enabled_strategies": default}
    return config

@api_router.post("/live/strategies")
async def save_live_strategies(config: LiveStrategiesModel):
    """Save enabled strategies for live trading"""
    await db.live_strategies.update_one(
        {},
        {"$set": {
            "enabled_strategies": config.enabled_strategies,
            "updated_at": datetime.now(timezone.utc).isoformat()
        }},
        upsert=True
    )
    return {"success": True, "message": "Strategies saved successfully"}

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
        is_bridge = (mt5 == bridge_client) if bridge_client else False
        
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
            is_bridge_check = (mt5 == bridge_client) if bridge_client else False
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
            is_bridge_symbol = (mt5 == bridge_client) if bridge_client else False
            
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
            "risk_per_trade": 1.0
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
    """Get list of available strategies with their allowed timeframes"""
    strategies_data = [
        {"name": "SMC_ICT", "description": "Smart Money Concepts / Inner Circle Trader Strategy"},
        {"name": "ORB", "description": "Opening Range Breakout Strategy"},
        {"name": "Swing", "description": "Swing Trading Strategy"},
        {"name": "MovingAverage", "description": "Moving Average Crossover Strategy"},
        {"name": "RSI", "description": "RSI Overbought/Oversold Strategy"},
        {"name": "MACD", "description": "MACD Crossover Strategy"},
        {"name": "SupportResistance", "description": "Support/Resistance Bounce Strategy"},
        {"name": "PriceAction", "description": "Price Action Pattern Strategy"},
        {"name": "SupplyDemand", "description": "Supply/Demand Zone Strategy"},
        {"name": "Scalping", "description": "High-Frequency Scalping Strategy"},
        {"name": "Fibonacci", "description": "Fibonacci Retracement Strategy"}
    ]
    
    # Add allowed timeframes to each strategy
    strategies = []
    for strategy in strategies_data:
        strategy_info = strategy.copy()
        strategy_info["allowed_timeframes"] = strategy_config.get_allowed_timeframes(strategy["name"])
        strategy_info["default_timeframe"] = strategy_config.get_default_timeframe(strategy["name"])
        strategies.append(strategy_info)
    
    return strategies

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
    level=logging.INFO,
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
    client.close()
