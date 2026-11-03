"""
Historical data provider for backtesting.
Uses copy_rates_range for date-based queries, sets datetime index on DataFrames.
"""
import asyncio
from typing import Optional
from datetime import datetime, timedelta
import pandas as pd
import numpy as np

from config.logging_config import get_logger

logger = get_logger("data_provider")


class DataProvider:
    """
    Provides historical market data for backtesting.
    """

    def __init__(self, mt5_module=None, use_mock: bool = False):
        """
        Initialize data provider.

        Args:
            mt5_module: MT5 module (real or mock)
            use_mock: Explicitly initialize mt5_mock when no module is injected
        """
        self.mt5_module = mt5_module

        if self.mt5_module is None and use_mock:
            import mt5_mock
            mt5_mock.initialize()
            self.mt5_module = mt5_mock
            logger.info("Using explicitly requested mt5_mock for backtesting data")

        if self.mt5_module is None:
            raise ValueError(
                "DataProvider requires an explicit MT5 data source. "
                "Pass mt5_module=... or use_mock=True."
            )
    
    async def get_data(
        self,
        symbol: str,
        timeframe: str,
        start_date: datetime,
        end_date: datetime
    ) -> Optional[pd.DataFrame]:
        """
        Fetch historical data using date-range query.
        
        Args:
            symbol: Trading symbol
            timeframe: Timeframe string (e.g., "M15", "H1", "H4", "M5")
            start_date: Start date
            end_date: End date
            
        Returns:
            DataFrame with OHLCV data and datetime index, or None
        """
        try:
            timeframe_int = self.get_timeframe_int(timeframe)
            
            # Use copy_rates_range for accurate date-based retrieval
            rates = None
            if hasattr(self.mt5_module, 'copy_rates_range'):
                rates = self.mt5_module.copy_rates_range(
                    symbol, timeframe_int, start_date, end_date
                )
            
            # Fallback to copy_rates_from_pos if copy_rates_range not available
            if rates is None or len(rates) == 0:
                days_diff = max((end_date - start_date).days, 1)
                candles_per_day = self._get_candles_per_day(timeframe_int)
                total_candles = max(days_diff * candles_per_day, 200)
                
                rates = self.mt5_module.copy_rates_from_pos(
                    symbol, timeframe_int, 0, total_candles
                )
            
            if rates is None or len(rates) == 0:
                logger.error(f"No data available for {symbol} {timeframe}")
                return None
            
            # Convert to DataFrame - handle both dict and numpy structured array
            times, opens, highs, lows, closes, volumes = [], [], [], [], [], []
            for r in rates:
                if isinstance(r, dict):
                    times.append(r['time'])
                    opens.append(r['open'])
                    highs.append(r['high'])
                    lows.append(r['low'])
                    closes.append(r['close'])
                    volumes.append(r.get('tick_volume', r.get('volume', 0)))
                else:
                    # numpy structured array element
                    times.append(int(r['time']))
                    opens.append(float(r['open']))
                    highs.append(float(r['high']))
                    lows.append(float(r['low']))
                    closes.append(float(r['close']))
                    volumes.append(int(r['tick_volume']))
            
            # MT5 timestamps are epoch seconds in UTC.
            # Keep them timezone-aware to avoid local-time drift in session filters.
            time_index = pd.to_datetime(times, unit='s', utc=True)

            start_ts = pd.Timestamp(start_date)
            if start_ts.tzinfo is None:
                start_ts = start_ts.tz_localize('UTC')
            else:
                start_ts = start_ts.tz_convert('UTC')

            end_ts = pd.Timestamp(end_date)
            if end_ts.tzinfo is None:
                end_ts = end_ts.tz_localize('UTC')
            else:
                end_ts = end_ts.tz_convert('UTC')
            
            df = pd.DataFrame({
                'time': time_index,
                'open': opens,
                'high': highs,
                'low': lows,
                'close': closes,
                'volume': volumes
            })
            
            # Set datetime index (required by SMC/ICT strategies for time filtering)
            df.index = time_index
            
            # Filter by date range
            df = df[(df['time'] >= start_ts) & (df['time'] <= end_ts)]
            
            if len(df) == 0:
                logger.warning(f"No data in date range: {start_date} to {end_date}")
                return None
            
            logger.info(
                f"Loaded {len(df)} candles for {symbol} {timeframe} "
                f"({df['time'].min()} to {df['time'].max()})"
            )
            
            return df
            
        except Exception as e:
            logger.error(f"Error loading data for {symbol} {timeframe}: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return None
    
    def get_timeframe_int(self, timeframe: str) -> int:
        """Convert timeframe string to MT5 constant."""
        timeframe_map = {
            "M1": 1,
            "M5": 5,
            "M15": 15,
            "M30": 30,
            "H1": 16385,
            "H4": 16388,
            "D1": 16408
        }
        return timeframe_map.get(timeframe, 16385)
    
    def _get_candles_per_day(self, timeframe_int: int) -> int:
        """Get approximate candles per day for timeframe."""
        candles_map = {
            1: 1440,      # M1
            5: 288,       # M5
            15: 96,       # M15
            30: 48,       # M30
            16385: 24,    # H1
            16388: 6,     # H4
            16408: 1      # D1
        }
        return candles_map.get(timeframe_int, 24)


class CSVDataProvider(DataProvider):
    """Real historical bars from backtest-data/ (same source as strategy validation)."""

    def __init__(self):
        from strategy_validation.data_loader import CSVDataLoader
        self.mt5_module = None
        self.loader = CSVDataLoader()

    async def get_data(
        self,
        symbol: str,
        timeframe: str,
        start_date: datetime,
        end_date: datetime,
    ) -> Optional[pd.DataFrame]:
        # First load unzips and resamples years of M1 bars: keep the event loop free.
        df = await asyncio.to_thread(self.loader.load, symbol, timeframe)
        if df is None or df.empty:
            logger.error(f"No historical file for {symbol} {timeframe}")
            return None
        start = pd.Timestamp(start_date)
        end = pd.Timestamp(end_date)
        start = start.tz_localize("UTC") if start.tzinfo is None else start.tz_convert("UTC")
        end = end.tz_localize("UTC") if end.tzinfo is None else end.tz_convert("UTC")
        df = df.loc[start:end].copy()
        if df.empty:
            logger.error(f"No {symbol} {timeframe} data between {start_date} and {end_date}")
            return None
        df["time"] = df.index
        return df


def make_backtest_data_provider() -> DataProvider:
    """Real data unless synthetic data was explicitly allowed: random bars must never pass for a result."""
    from config.settings import get_settings
    if get_settings().allow_mock_backtesting_data:
        logger.warning("ALLOW_MOCK_BACKTESTING_DATA=true: backtest uses SYNTHETIC random data")
        return DataProvider(use_mock=True)
    return CSVDataProvider()
