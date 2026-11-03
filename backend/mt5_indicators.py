"""
Module pour utiliser les indicateurs techniques natifs de MT5
Utilise l'API MetaTrader5 pour calculer les indicateurs techniques
"""
import os
import logging

logger = logging.getLogger(__name__)
from typing import Optional, List, Tuple, Dict, Any
import numpy as np

# Try to import MetaTrader5, fallback to mock if not available
USE_REAL_MT5 = os.getenv('USE_REAL_MT5', 'false').lower() == 'true'

try:
    if USE_REAL_MT5:
        import MetaTrader5 as mt5_real
        MT5_AVAILABLE = True
    else:
        MT5_AVAILABLE = False
        mt5_real = None
except ImportError:
    MT5_AVAILABLE = False
    mt5_real = None

import mt5_mock


def get_mt5():
    """Get MT5 module (real or mock)"""
    if MT5_AVAILABLE and USE_REAL_MT5:
        return mt5_real
    return mt5_mock


def _module_is_bridge(module: Any) -> bool:
    """Return True if module behaves like the MT5 bridge client."""
    try:
        from mt5_bridge_client import MT5BridgeClient
    except ImportError:
        MT5BridgeClient = None
    if MT5BridgeClient and isinstance(module, MT5BridgeClient):
        return True
    return hasattr(module, "order_send") and not hasattr(module, "symbol_info")


def _ensure_mt5_module(module: Optional[Any] = None):
    """Return appropriate MT5 module depending on what is available."""
    if module is None:
        return get_mt5()
    return module


def get_strategy_indicators(strategy_name: str, symbol: str, timeframe: int, mt5_module: Optional[Any] = None) -> Dict[str, Optional[np.ndarray]]:
    """Calculate indicators for the requested strategy."""
    indicators: Dict[str, Optional[np.ndarray]] = {}
    module = _ensure_mt5_module(mt5_module)

    try:
        if strategy_name == "MovingAverage":
            indicators['ma_fast'] = iMA(symbol, timeframe, 9, 0, 1, 0, module)
            indicators['ma_slow'] = iMA(symbol, timeframe, 21, 0, 1, 0, module)

        elif strategy_name == "RSI":
            indicators['rsi'] = iRSI(symbol, timeframe, 14, 0, module)
            indicators['ma'] = iMA(symbol, timeframe, 21, 0, 0, 0, module)

        elif strategy_name == "MACD":
            macd_result = iMACD(symbol, timeframe, 12, 26, 9, 0, module)
            if macd_result:
                indicators['macd'], indicators['signal'], indicators['histogram'] = macd_result

        elif strategy_name in ["SMC_ICT", "SMC_ICT_BOOST", "SMC_ICT_BEST", "SMC_ICT_LIQUIDITY"]:
            indicators['ma_fast'] = iMA(symbol, timeframe, 9, 0, 1, 0, module)
            indicators['ma_slow'] = iMA(symbol, timeframe, 21, 0, 1, 0, module)
            indicators['atr'] = iATR(symbol, timeframe, 14, module)

            fvg_result = iCustomMulti(symbol, timeframe, "Examples\\FVG_SMC", 4, 3, mt5_module=module)
            if fvg_result and len(fvg_result) == 4:
                indicators['fvg_bullish_upper'], indicators['fvg_bullish_lower'], \
                indicators['fvg_bearish_upper'], indicators['fvg_bearish_lower'] = fvg_result
            else:
                indicators['fvg_bullish_upper'] = indicators['fvg_bullish_lower'] = None
                indicators['fvg_bearish_upper'] = indicators['fvg_bearish_lower'] = None

            ob_result = iCustomMulti(symbol, timeframe, "Examples\\OrderBlocks", 4, 20, mt5_module=module)
            if ob_result and len(ob_result) == 4:
                indicators['ob_bullish_upper'], indicators['ob_bullish_lower'], \
                indicators['ob_bearish_upper'], indicators['ob_bearish_lower'] = ob_result
            else:
                indicators['ob_bullish_upper'] = indicators['ob_bullish_lower'] = None
                indicators['ob_bearish_upper'] = indicators['ob_bearish_lower'] = None

            liquidity_result = iCustomMulti(symbol, timeframe, "Examples\\LiquidityZones", 2, 50, mt5_module=module)
            if liquidity_result and len(liquidity_result) == 2:
                indicators['liquidity_bullish'], indicators['liquidity_bearish'] = liquidity_result
            else:
                indicators['liquidity_bullish'] = indicators['liquidity_bearish'] = None

            structure_result = iCustomMulti(symbol, timeframe, "Examples\\MarketStructure", 2, 5, mt5_module=module)
            if structure_result and len(structure_result) == 2:
                indicators['bos'], indicators['choch'] = structure_result
            else:
                indicators['bos'] = indicators['choch'] = None

        elif strategy_name == "VolumeProfile_FTMO":
            # Volume Profile + Order Flow - EMAs pour confirmation tendance
            indicators['ema20'] = iMA(symbol, timeframe, 20, 0, 1, 0, module)
            indicators['ema50'] = iMA(symbol, timeframe, 50, 0, 1, 0, module)
            indicators['atr'] = iATR(symbol, timeframe, 14, module)

        elif strategy_name == "PriceAction":
            indicators['ma_fast'] = iMA(symbol, timeframe, 9, 0, 1, 0, module)
            indicators['ma_slow'] = iMA(symbol, timeframe, 21, 0, 1, 0, module)
            stoch_result = iStochastic(symbol, timeframe, 14, 3, 3, 0, 0, module)
            if stoch_result:
                indicators['stoch_k'], indicators['stoch_d'] = stoch_result

            patterns_result = iCustomMulti(symbol, timeframe, "Examples\\PricePatterns", 3, 0.6, 0.6, True, True, True, mt5_module=module)
            if patterns_result and len(patterns_result) == 3:
                indicators['pin_bar'], indicators['engulfing'], indicators['inside_bar'] = patterns_result
            else:
                indicators['pin_bar'] = indicators['engulfing'] = indicators['inside_bar'] = None

        elif strategy_name == "SupportResistance":
            indicators['ma'] = iMA(symbol, timeframe, 50, 0, 0, 0, module)
            indicators['rsi'] = iRSI(symbol, timeframe, 14, 0, module)
            indicators['atr'] = iATR(symbol, timeframe, 14, module)
            sr_result = iCustomMulti(symbol, timeframe, "Examples\\AutoSR", 2, 50, mt5_module=module)
            if sr_result and len(sr_result) == 2:
                indicators['support_level'], indicators['resistance_level'] = sr_result
            else:
                indicators['support_level'] = indicators['resistance_level'] = None

        elif strategy_name == "Swing":
            indicators['ma_fast'] = iMA(symbol, timeframe, 21, 0, 1, 0, module)
            indicators['ma_slow'] = iMA(symbol, timeframe, 50, 0, 1, 0, module)
            adx_result = iADX(symbol, timeframe, 14, module)
            if adx_result:
                indicators['adx'], indicators['plus_di'], indicators['minus_di'] = adx_result

            swing_result = iCustomMulti(symbol, timeframe, "Examples\\SwingHighsLows", 2, 5, mt5_module=module)
            if swing_result and len(swing_result) == 2:
                indicators['swing_high'], indicators['swing_low'] = swing_result
            else:
                indicators['swing_high'] = indicators['swing_low'] = None

        elif strategy_name == "ORB":
            indicators['ma_fast'] = iMA(symbol, timeframe, 5, 0, 1, 0, module)
            indicators['ma_slow'] = iMA(symbol, timeframe, 13, 0, 1, 0, module)
            indicators['rsi'] = iRSI(symbol, timeframe, 14, 0, module)
            indicators['atr'] = iATR(symbol, timeframe, 14, module)
            orb_result = iCustomMulti(symbol, timeframe, "Examples\\OpeningRange", 2, 60, 0, mt5_module=module)
            if orb_result and len(orb_result) == 2:
                indicators['or_high'], indicators['or_low'] = orb_result
            else:
                indicators['or_high'] = indicators['or_low'] = None

        elif strategy_name == "Scalping":
            indicators['ma_fast'] = iMA(symbol, timeframe, 5, 0, 1, 0, module)
            indicators['ma_slow'] = iMA(symbol, timeframe, 13, 0, 1, 0, module)
            indicators['rsi'] = iRSI(symbol, timeframe, 14, 0, module)
            stoch_result = iStochastic(symbol, timeframe, 5, 3, 3, 0, 0, module)
            if stoch_result:
                indicators['stoch_k'], indicators['stoch_d'] = stoch_result

        elif strategy_name == "SupplyDemand":
            indicators['ma'] = iMA(symbol, timeframe, 50, 0, 0, 0, module)
            indicators['rsi'] = iRSI(symbol, timeframe, 14, 0, module)
            indicators['atr'] = iATR(symbol, timeframe, 14, module)
            sd_result = iCustomMulti(symbol, timeframe, "Examples\\SupplyDemandZones", 4, 20, 3, 0.002, 200, mt5_module=module)
            if sd_result and len(sd_result) == 4:
                indicators['supply_upper'], indicators['supply_lower'], indicators['demand_upper'], indicators['demand_lower'] = sd_result
            else:
                indicators['supply_upper'] = indicators['supply_lower'] = None
                indicators['demand_upper'] = indicators['demand_lower'] = None

        elif strategy_name == "Fibonacci":
            indicators['ma'] = iMA(symbol, timeframe, 50, 0, 0, 0, module)
            indicators['rsi'] = iRSI(symbol, timeframe, 14, 0, module)
            indicators['cci'] = iCCI(symbol, timeframe, 14, 0, module)
            fib_result = iCustomMulti(symbol, timeframe, "Examples\\AutoFibonacci", 7, 100, mt5_module=module)
            if fib_result and len(fib_result) >= 7:
                (indicators['fib_0'], indicators['fib_236'], indicators['fib_382'], indicators['fib_500'],
                 indicators['fib_618'], indicators['fib_786'], indicators['fib_1']) = fib_result[:7]
            else:
                indicators['fib_0'] = indicators['fib_236'] = indicators['fib_382'] = indicators['fib_500'] = None
                indicators['fib_618'] = indicators['fib_786'] = indicators['fib_1'] = None

    except Exception as e:
        logger.error(f"❌ Error calculating indicators for {strategy_name} {symbol}: {e}")
        import traceback
        logger.error(traceback.format_exc())

    return indicators


def iMA(symbol: str, timeframe: int, period: int, ma_shift: int = 0, 
        ma_method: int = 0, applied_price: int = 0, mt5_module: Optional[Any] = None) -> Optional[np.ndarray]:
    """
    Calculate Moving Average indicator using MT5
    
    Args:
        symbol: Symbol name (e.g., "EURUSD")
        timeframe: Timeframe (MT5.TIMEFRAME_H1, etc.)
        period: Period for MA calculation
        ma_shift: Shift
        ma_method: 0=SMA, 1=EMA, 2=SMMA, 3=LWMA
        applied_price: 0=Close, 1=Open, 2=High, 3=Low, 4=Median, 5=Typical, 6=Weighted
        mt5_module: MT5 module to use (bridge, mock, or real)
    
    Returns:
        Array of MA values
    """
    mt5 = _ensure_mt5_module(mt5_module)
    
    if MT5_AVAILABLE and USE_REAL_MT5 and not _module_is_bridge(mt5):
        # Use real MT5 indicator
        handle = mt5_real.iMA(symbol, timeframe, period, ma_shift, ma_method, applied_price)
        if handle is None:
            return None
        
        # Copy indicator data
        ma_data = mt5_real.copy_indicator_buffer(handle, 0, 0, 1000)
        mt5_real.IndicatorRelease(handle)
        return ma_data
    else:
        # Mock/Bridge implementation using copy_rates
        rates = mt5.copy_rates_from_pos(symbol, timeframe, 0, 1000)
        if rates is None or len(rates) == 0:
            import logging
            logger = logging.getLogger(__name__)
            logger.warning(f"⚠️ No rates data for iMA {symbol} {timeframe}")
            return None
        
        try:
            # Handle structured array from mt5_mock (numpy structured array)
            # Access like: rates[i]['close'] works for structured arrays
            prices = [float(r['close']) for r in rates]
            
            if len(prices) < period:
                import logging
                logger = logging.getLogger(__name__)
                logger.warning(f"⚠️ Insufficient data for MA {symbol}: {len(prices)} < {period}")
                return None
            
            if ma_method == 0:  # SMA
                return np.array(_calculate_sma(prices, period))
            elif ma_method == 1:  # EMA
                return np.array(_calculate_ema(prices, period))
            else:  # Default to SMA
                return np.array(_calculate_sma(prices, period))
        except Exception as e:
            import logging
            logger = logging.getLogger(__name__)
            logger.error(f"❌ Error calculating MA for {symbol}: {e}")
            return None


def iRSI(symbol: str, timeframe: int, period: int = 14, 
         applied_price: int = 0, mt5_module: Optional[Any] = None) -> Optional[np.ndarray]:
    """
    Calculate RSI indicator using MT5
    
    Args:
        symbol: Symbol name
        timeframe: Timeframe
        period: Period for RSI (default 14)
        applied_price: Price type
        mt5_module: MT5 module to use (bridge, mock, or real)
    
    Returns:
        Array of RSI values
    """
    mt5 = _ensure_mt5_module(mt5_module)
    
    if MT5_AVAILABLE and USE_REAL_MT5 and not _module_is_bridge(mt5):
        handle = mt5_real.iRSI(symbol, timeframe, period, applied_price)
        if handle is None:
            return None
        
        rsi_data = mt5_real.copy_indicator_buffer(handle, 0, 0, 1000)
        mt5_real.IndicatorRelease(handle)
        return rsi_data
    else:
        # Mock RSI calculation
        rates = mt5.copy_rates_from_pos(symbol, timeframe, 0, 1000)
        if rates is None:
            return None
        
        prices = [r['close'] for r in rates]
        return np.array(_calculate_rsi(prices, period))


def iMACD(symbol: str, timeframe: int, fast_ema: int = 12, slow_ema: int = 26,
          signal_period: int = 9, applied_price: int = 0, mt5_module: Optional[Any] = None) -> Optional[Tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """
    Calculate MACD indicator using MT5
    
    Returns:
        Tuple of (MACD line, Signal line, Histogram)
    """
    mt5 = _ensure_mt5_module(mt5_module)
    
    if MT5_AVAILABLE and USE_REAL_MT5 and not _module_is_bridge(mt5):
        handle = mt5_real.iMACD(symbol, timeframe, fast_ema, slow_ema, signal_period, applied_price)
        if handle is None:
            return None
        
        macd_data = mt5_real.copy_indicator_buffer(handle, 0, 0, 1000)
        signal_data = mt5_real.copy_indicator_buffer(handle, 1, 0, 1000)
        histogram_data = mt5_real.copy_indicator_buffer(handle, 2, 0, 1000)
        mt5_real.IndicatorRelease(handle)
        return (macd_data, signal_data, histogram_data)
    else:
        # Mock MACD calculation
        rates = mt5.copy_rates_from_pos(symbol, timeframe, 0, 1000)
        if rates is None:
            return None
        
        prices = [r['close'] for r in rates]
        ema_fast = _calculate_ema(prices, fast_ema)
        ema_slow = _calculate_ema(prices, slow_ema)
        macd_line = np.array(ema_fast) - np.array(ema_slow)
        signal_line = _calculate_ema(macd_line.tolist(), signal_period)
        histogram = macd_line - np.array(signal_line)
        
        return (macd_line, np.array(signal_line), histogram)


def iBands(symbol: str, timeframe: int, period: int = 20, deviation: float = 2.0,
           shift: int = 0, applied_price: int = 0, mt5_module: Optional[Any] = None) -> Optional[Tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """
    Calculate Bollinger Bands using MT5
    
    Returns:
        Tuple of (Upper band, Middle band (MA), Lower band)
    """
    mt5 = _ensure_mt5_module(mt5_module)
    
    if MT5_AVAILABLE and USE_REAL_MT5 and not _module_is_bridge(mt5):
        handle = mt5_real.iBands(symbol, timeframe, period, deviation, shift, applied_price)
        if handle is None:
            return None
        
        upper = mt5_real.copy_indicator_buffer(handle, 0, 0, 1000)
        middle = mt5_real.copy_indicator_buffer(handle, 1, 0, 1000)
        lower = mt5_real.copy_indicator_buffer(handle, 2, 0, 1000)
        mt5_real.IndicatorRelease(handle)
        return (upper, middle, lower)
    else:
        # Mock Bollinger Bands
        rates = mt5.copy_rates_from_pos(symbol, timeframe, 0, 1000)
        if rates is None:
            return None
        
        prices = [r['close'] for r in rates]
        ma = _calculate_sma(prices, period)
        std = _calculate_std(prices, period)
        
        upper = np.array(ma) + deviation * std
        middle = np.array(ma)
        lower = np.array(ma) - deviation * std
        
        return (upper, middle, lower)


# Helper functions for mock calculations
def _calculate_sma(prices: List[float], period: int) -> List[float]:
    """Calculate Simple Moving Average"""
    sma = []
    for i in range(len(prices)):
        if i < period - 1:
            sma.append(np.nan)
        else:
            sma.append(np.mean(prices[i - period + 1:i + 1]))
    return sma


def _calculate_ema(prices: List[float], period: int) -> List[float]:
    """Calculate Exponential Moving Average"""
    if len(prices) < period:
        return [np.nan] * len(prices)
    
    multiplier = 2.0 / (period + 1)
    ema = [np.mean(prices[:period])]
    
    for price in prices[period:]:
        ema.append((price - ema[-1]) * multiplier + ema[-1])
    
    return [np.nan] * (period - 1) + ema


def _calculate_rsi(prices: List[float], period: int = 14) -> List[float]:
    """Calculate Relative Strength Index"""
    if len(prices) < period + 1:
        return [np.nan] * len(prices)
    
    deltas = [prices[i] - prices[i-1] for i in range(1, len(prices))]
    gains = [d if d > 0 else 0 for d in deltas]
    losses = [-d if d < 0 else 0 for d in deltas]
    
    rsi = []
    avg_gain = np.mean(gains[:period])
    avg_loss = np.mean(losses[:period])
    
    for i in range(period):
        rsi.append(np.nan)
    
    for i in range(period, len(deltas)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        
        if avg_loss == 0:
            rsi.append(100)
        else:
            rs = avg_gain / avg_loss
            rsi.append(100 - (100 / (1 + rs)))
    
    return rsi


def _calculate_std(prices: List[float], period: int) -> List[float]:
    """Calculate standard deviation"""
    std = []
    for i in range(len(prices)):
        if i < period - 1:
            std.append(np.nan)
        else:
            std.append(np.std(prices[i - period + 1:i + 1]))
    return std


def iStochastic(symbol: str, timeframe: int, k_period: int = 5, d_period: int = 3,
                slowing: int = 3, ma_method: int = 0, price_field: int = 0, mt5_module: Optional[Any] = None) -> Optional[Tuple[np.ndarray, np.ndarray]]:
    """
    Calculate Stochastic Oscillator using MT5
    
    Returns:
        Tuple of (Main line (K%), Signal line (D%))
    """
    mt5 = _ensure_mt5_module(mt5_module)
    
    if MT5_AVAILABLE and USE_REAL_MT5 and not _module_is_bridge(mt5):
        handle = mt5_real.iStochastic(symbol, timeframe, k_period, d_period, slowing, ma_method, price_field)
        if handle is None:
            return None
        
        main = mt5_real.copy_indicator_buffer(handle, 0, 0, 1000)
        signal = mt5_real.copy_indicator_buffer(handle, 1, 0, 1000)
        mt5_real.IndicatorRelease(handle)
        return (main, signal)
    else:
        # Mock Stochastic calculation
        rates = mt5.copy_rates_from_pos(symbol, timeframe, 0, 1000)
        if rates is None:
            return None
        
        highs = [r['high'] for r in rates]
        lows = [r['low'] for r in rates]
        closes = [r['close'] for r in rates]
        
        k_percent = []
        for i in range(len(closes)):
            if i < k_period - 1:
                k_percent.append(np.nan)
            else:
                highest_high = max(highs[i - k_period + 1:i + 1])
                lowest_low = min(lows[i - k_period + 1:i + 1])
                if highest_high != lowest_low:
                    k = ((closes[i] - lowest_low) / (highest_high - lowest_low)) * 100
                else:
                    k = 50.0
                k_percent.append(k)
        
        # Smooth K%
        k_smoothed = _smooth_array(k_percent, slowing)
        # Calculate D% (moving average of K%)
        d_percent = _calculate_sma(k_smoothed, d_period)
        
        return (np.array(k_smoothed), np.array(d_percent))


def iATR(symbol: str, timeframe: int, period: int = 14, mt5_module: Optional[Any] = None) -> Optional[np.ndarray]:
    """
    Calculate Average True Range using MT5
    """
    mt5 = _ensure_mt5_module(mt5_module)
    
    if MT5_AVAILABLE and USE_REAL_MT5 and not _module_is_bridge(mt5):
        handle = mt5_real.iATR(symbol, timeframe, period)
        if handle is None:
            return None
        
        atr_data = mt5_real.copy_indicator_buffer(handle, 0, 0, 1000)
        mt5_real.IndicatorRelease(handle)
        return atr_data
    else:
        # Mock ATR calculation
        rates = mt5.copy_rates_from_pos(symbol, timeframe, 0, 1000)
        if rates is None or len(rates) == 0:
            import logging
            logger = logging.getLogger(__name__)
            logger.warning(f"⚠️ No rates data for iATR {symbol} {timeframe}")
            return None
        
        try:
            # Handle structured array from mt5_mock
            true_ranges = []
            for i in range(len(rates)):
                rate_i = rates[i]
                high_i = float(rate_i['high'])
                low_i = float(rate_i['low'])
                
                if i == 0:
                    tr = high_i - low_i
                else:
                    rate_prev = rates[i-1]
                    close_prev = float(rate_prev['close'])
                    tr1 = high_i - low_i
                    tr2 = abs(high_i - close_prev)
                    tr3 = abs(low_i - close_prev)
                    tr = max(tr1, tr2, tr3)
                true_ranges.append(tr)
            
            if len(true_ranges) < period:
                import logging
                logger = logging.getLogger(__name__)
                logger.warning(f"⚠️ Insufficient data for ATR {symbol}: {len(true_ranges)} < {period}")
                return None
            
            atr = []
            for i in range(len(true_ranges)):
                if i < period - 1:
                    atr.append(np.nan)
                elif i == period - 1:
                    atr.append(np.mean(true_ranges[:period]))
                else:
                    atr.append((atr[-1] * (period - 1) + true_ranges[i]) / period)
            
            return np.array(atr)
        except Exception as e:
            import logging
            logger = logging.getLogger(__name__)
            logger.error(f"❌ Error calculating ATR for {symbol}: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return None


def iCCI(symbol: str, timeframe: int, period: int = 14, applied_price: int = 0, mt5_module: Optional[Any] = None) -> Optional[np.ndarray]:
    """
    Calculate Commodity Channel Index using MT5
    """
    mt5 = _ensure_mt5_module(mt5_module)
    
    if MT5_AVAILABLE and USE_REAL_MT5 and not _module_is_bridge(mt5):
        handle = mt5_real.iCCI(symbol, timeframe, period, applied_price)
        if handle is None:
            return None
        
        cci_data = mt5_real.copy_indicator_buffer(handle, 0, 0, 1000)
        mt5_real.IndicatorRelease(handle)
        return cci_data
    else:
        # Mock CCI calculation
        rates = mt5.copy_rates_from_pos(symbol, timeframe, 0, 1000)
        if rates is None:
            return None
        
        typical_prices = [(r['high'] + r['low'] + r['close']) / 3 for r in rates]
        sma_tp = _calculate_sma(typical_prices, period)
        mean_dev = []
        
        for i in range(len(typical_prices)):
            if i < period - 1:
                mean_dev.append(np.nan)
            else:
                md = np.mean([abs(typical_prices[j] - sma_tp[i]) for j in range(i - period + 1, i + 1)])
                mean_dev.append(md)
        
        cci = []
        for i in range(len(typical_prices)):
            if i < period - 1:
                cci.append(np.nan)
            else:
                if mean_dev[i] != 0:
                    cci_val = (typical_prices[i] - sma_tp[i]) / (0.015 * mean_dev[i])
                else:
                    cci_val = 0
                cci.append(cci_val)
        
        return np.array(cci)


def iADX(symbol: str, timeframe: int, period: int = 14, mt5_module: Optional[Any] = None) -> Optional[Tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """
    Calculate ADX (Average Directional Index) using MT5
    
    Returns:
        Tuple of (ADX, +DI, -DI)
    """
    mt5 = _ensure_mt5_module(mt5_module)
    
    if MT5_AVAILABLE and USE_REAL_MT5 and not _module_is_bridge(mt5):
        handle = mt5_real.iADX(symbol, timeframe, period)
        if handle is None:
            return None
        
        adx = mt5_real.copy_indicator_buffer(handle, 0, 0, 1000)
        plus_di = mt5_real.copy_indicator_buffer(handle, 1, 0, 1000)
        minus_di = mt5_real.copy_indicator_buffer(handle, 2, 0, 1000)
        mt5_real.IndicatorRelease(handle)
        return (adx, plus_di, minus_di)
    else:
        # Simplified mock ADX calculation
        rates = mt5.copy_rates_from_pos(symbol, timeframe, 0, 1000)
        if rates is None:
            return None
        
        # Simplified ADX calculation
        highs = [r['high'] for r in rates]
        lows = [r['low'] for r in rates]
        closes = [r['close'] for r in rates]
        
        adx_values = []
        plus_di_values = []
        minus_di_values = []
        
        for i in range(len(rates)):
            if i < period:
                adx_values.append(np.nan)
                plus_di_values.append(np.nan)
                minus_di_values.append(np.nan)
            else:
                # Simplified calculation
                adx_values.append(25.0 + np.random.randn() * 5)  # Mock value around 25
                plus_di_values.append(20.0 + np.random.randn() * 3)
                minus_di_values.append(20.0 + np.random.randn() * 3)
        
        return (np.array(adx_values), np.array(plus_di_values), np.array(minus_di_values))


def _smooth_array(values: List[float], period: int) -> List[float]:
    """Smooth array using simple moving average"""
    smoothed = []
    for i in range(len(values)):
        if i < period - 1:
            smoothed.append(values[i] if not np.isnan(values[i]) else np.nan)
        else:
            slice_vals = [v for v in values[i - period + 1:i + 1] if not np.isnan(v)]
            if slice_vals:
                smoothed.append(np.mean(slice_vals))
            else:
                smoothed.append(np.nan)
    return smoothed


def iCustom(symbol: str, timeframe: int, indicator_name: str, 
            *params, mt5_module: Optional[Any] = None) -> Optional[np.ndarray]:
    """
    Call custom indicator using MT5 iCustom function
    
    Args:
        symbol: Symbol name (e.g., "EURUSD")
        timeframe: Timeframe (MT5.TIMEFRAME_H1, etc.)
        indicator_name: Name of the custom indicator (e.g., "Examples\\FVG_SMC")
        *params: Variable parameters for the indicator
        mt5_module: MT5 module to use (bridge, mock, or real)
    
    Returns:
        Array of indicator values (first buffer)
    """
    mt5 = _ensure_mt5_module(mt5_module)
    
    if MT5_AVAILABLE and USE_REAL_MT5 and not _module_is_bridge(mt5):
        # Use real MT5 iCustom function
        handle = mt5_real.iCustom(symbol, timeframe, indicator_name, *params)
        if handle is None:
            # Fallback to Python implementation if MT5 indicator not found
            result = _calculate_custom_indicator_python(symbol, timeframe, indicator_name, params, mt5)
            if result:
                return result[0] if len(result) > 0 else np.array([np.nan] * 1000)
            return np.array([np.nan] * 1000)
        
        # Copy indicator data from buffer 0
        data = mt5_real.copy_indicator_buffer(handle, 0, 0, 1000)
        mt5_real.IndicatorRelease(handle)
        return data
    else:
        # Python fallback implementation
        result = _calculate_custom_indicator_python(symbol, timeframe, indicator_name, params, mt5)
        if result:
            return result[0] if len(result) > 0 else np.array([np.nan] * 1000)
        return np.array([np.nan] * 1000)


def iCustomMulti(symbol: str, timeframe: int, indicator_name: str,
                 num_buffers: int, *params, mt5_module: Optional[Any] = None) -> Optional[Tuple]:
    """
    Call custom indicator with multiple buffers
    
    Args:
        symbol: Symbol name
        timeframe: Timeframe
        indicator_name: Name of the custom indicator
        num_buffers: Number of buffers to retrieve
        *params: Variable parameters for the indicator
        mt5_module: MT5 module to use (bridge, mock, or real)
    
    Returns:
        Tuple of arrays (one for each buffer)
    """
    mt5 = _ensure_mt5_module(mt5_module)
    
    # Always try Python implementation first (works with mock and real MT5)
    result = _calculate_custom_indicator_python(symbol, timeframe, indicator_name, params, mt5)
    if result and len(result) == num_buffers:
        # Verify that at least one buffer has valid data
        has_valid_data = any(
            arr is not None and len(arr) > 0 and not np.all(np.isnan(arr))
            for arr in result
        )
        if has_valid_data:
            return tuple(result)
    
    # If Python implementation failed or no valid data, try real MT5 (if available)
    if MT5_AVAILABLE and USE_REAL_MT5:
        try:
            handle = mt5_real.iCustom(symbol, timeframe, indicator_name, *params)
            if handle is not None:
                buffers = []
                for i in range(num_buffers):
                    data = mt5_real.copy_indicator_buffer(handle, i, 0, 1000)
                    buffers.append(data)
                
                mt5_real.IndicatorRelease(handle)
                
                # Verify that at least one buffer has valid data
                has_valid_data = any(
                    arr is not None and len(arr) > 0 and not np.all(np.isnan(arr))
                    for arr in buffers
                )
                if has_valid_data:
                    return tuple(buffers)
        except Exception as e:
            # If MT5 call fails, continue to fallback
            pass
    
    # Final fallback: return Python implementation even if some values are NaN
    # This ensures we have arrays to work with (some values might be valid)
    if result and len(result) == num_buffers:
        return tuple(result)
    
    # Last resort: return NaN arrays (will be logged as error)
    return tuple([np.array([np.nan] * 1000) for _ in range(num_buffers)])


# ========================================
# CUSTOM INDICATORS PYTHON IMPLEMENTATIONS
# ========================================

def _calculate_custom_indicator_python(symbol: str, timeframe: int, indicator_name: str, params: tuple, mt5_module: Optional[Any] = None) -> Optional[List[np.ndarray]]:
    """
    Calculate custom indicators using Python implementations
    This is a fallback when MT5 custom indicators are not available
    
    Args:
        symbol: Symbol name
        timeframe: Timeframe
        indicator_name: Name of the indicator (e.g., "Examples\\FVG_SMC")
        params: Parameters for the indicator
        mt5_module: MT5 module to use (bridge, mock, or real)
    
    Returns:
        List of numpy arrays (one per buffer) or None if not implemented
    """
    import logging
    logger = logging.getLogger(__name__)

    mt5 = _ensure_mt5_module(mt5_module)

    # Get price data for calculations
    try:
        rates = mt5.copy_rates_from_pos(symbol, timeframe, 0, 1000)
    except Exception as e:
        logger.error(f"❌ Error fetching rates for custom indicator {indicator_name}: {e}")
        return None

    if rates is None or len(rates) == 0:
        logger.warning(f"⚠️ No rates data for custom indicator {indicator_name} ({symbol} {timeframe})")
        return None

    # Convert structured array to list of dictionaries for easier processing
    rates_list: List[Dict[str, float]] = []
    try:
        for r in rates:
            rates_list.append({
                'time': float(r['time']) if isinstance(r, np.void) else float(r.get('time', 0)),
                'open': float(r['open']) if isinstance(r, np.void) else float(r.get('open', 0.0)),
                'high': float(r['high']) if isinstance(r, np.void) else float(r.get('high', 0.0)),
                'low': float(r['low']) if isinstance(r, np.void) else float(r.get('low', 0.0)),
                'close': float(r['close']) if isinstance(r, np.void) else float(r.get('close', 0.0)),
                'tick_volume': float(r['tick_volume']) if isinstance(r, np.void) else float(r.get('tick_volume', 0.0))
            })
    except Exception as e:
        logger.error(f"❌ Error converting rates for custom indicator {indicator_name}: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return None

    if len(rates_list) == 0:
        logger.warning(f"⚠️ Empty rates list after conversion for {indicator_name}")
        return None

    # Extract indicator name from path
    indicator_base_name = indicator_name.split('\\')[-1].upper()

    try:
        # Route to specific indicator implementation
        if 'FVG' in indicator_base_name or 'SMC' in indicator_base_name:
            return _calculate_fvg_smc(rates_list, params)
        elif 'ORDERBLOCK' in indicator_base_name:
            return _calculate_order_blocks(rates_list, params)
        elif 'LIQUIDITYZONE' in indicator_base_name:
            return _calculate_liquidity_zones(rates_list, params)
        elif 'MARKETSTRUCTURE' in indicator_base_name:
            return _calculate_market_structure(rates_list, params)
        elif 'PRICEPATTERN' in indicator_base_name:
            return _calculate_price_patterns(rates_list, params)
        elif 'AUTOSR' in indicator_base_name:
            return _calculate_auto_sr(rates_list, params)
        elif 'SWINGHIGHSLOW' in indicator_base_name:
            return _calculate_swing_highs_lows(rates_list, params)
        elif 'OPENINGRANGE' in indicator_base_name:
            return _calculate_opening_range(rates_list, params)
        elif 'SUPPLYDEMAND' in indicator_base_name:
            return _calculate_supply_demand_zones(rates_list, params)
        elif 'AUTOFIBONACCI' in indicator_base_name or 'FIBONACCI' in indicator_base_name:
            return _calculate_auto_fibonacci(rates_list, params)
        else:
            logger.warning(f"⚠️ Unknown custom indicator requested: {indicator_name}")
            return None
    except Exception as e:
        logger.error(f"❌ Error calculating custom indicator {indicator_name}: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return None


def _calculate_fvg_smc(rates, params) -> List[np.ndarray]:
    """
    Calculate Fair Value Gaps (FVG) for Smart Money Concepts
    Returns 4 buffers: [bullish_upper, bullish_lower, bearish_upper, bearish_lower]
    FVG = Gap between 3 candles where middle candle doesn't overlap with candle 2 bars away
    """
    length = len(rates)
    fvg_period = int(params[0]) if len(params) > 0 else 3
    
    bullish_upper = np.full(length, 0.0)  # Use 0.0 instead of NaN for better visibility
    bullish_lower = np.full(length, 0.0)
    bearish_upper = np.full(length, 0.0)
    bearish_lower = np.full(length, 0.0)
    
    # Track last valid FVG to persist it forward
    last_bullish_upper = 0.0
    last_bullish_lower = 0.0
    last_bearish_upper = 0.0
    last_bearish_lower = 0.0
    
    for i in range(fvg_period, length):
        if i >= 2:
            # Bullish FVG: Gap between candle[i-2] high and candle[i] low
            # This indicates buyers stepped in aggressively
            candle_2_back_high = rates[i-2]['high']
            current_low = rates[i]['low']
            middle_high = rates[i-1]['high']
            middle_low = rates[i-1]['low']
            
            # Bullish FVG: current low > candle 2 bars back high (gap up)
            # AND middle candle doesn't fill the gap
            if current_low > candle_2_back_high and middle_low > candle_2_back_high:
                last_bullish_lower = candle_2_back_high
                last_bullish_upper = current_low
                bullish_lower[i] = last_bullish_lower
                bullish_upper[i] = last_bullish_upper
            else:
                # Persist last valid FVG
                bullish_lower[i] = last_bullish_lower
                bullish_upper[i] = last_bullish_upper
            
            # Bearish FVG: current high < candle 2 bars back low (gap down)
            # This indicates sellers stepped in aggressively
            candle_2_back_low = rates[i-2]['low']
            current_high = rates[i]['high']
            
            if current_high < candle_2_back_low and middle_high < candle_2_back_low:
                last_bearish_upper = candle_2_back_low
                last_bearish_lower = current_high
                bearish_upper[i] = last_bearish_upper
                bearish_lower[i] = last_bearish_lower
            else:
                # Persist last valid FVG
                bearish_upper[i] = last_bearish_upper
                bearish_lower[i] = last_bearish_lower
    
    return [
        np.array(bullish_upper),
        np.array(bullish_lower),
        np.array(bearish_upper),
        np.array(bearish_lower)
    ]


def _calculate_order_blocks(rates, params) -> List[np.ndarray]:
    """
    Calculate Order Blocks (OB) - institutional buying/selling zones
    Returns 4 buffers: [bullish_upper, bullish_lower, bearish_upper, bearish_lower]
    """
    length = len(rates)
    lookback = int(params[0]) if len(params) > 0 else 20
    
    bullish_upper = np.full(length, 0.0)
    bullish_lower = np.full(length, 0.0)
    bearish_upper = np.full(length, 0.0)
    bearish_lower = np.full(length, 0.0)
    
    # Track last valid OBs
    last_bull_upper = 0.0
    last_bull_lower = 0.0
    last_bear_upper = 0.0
    last_bear_lower = 0.0
    
    for i in range(lookback, length):
        # Bullish OB: last bearish candle before strong up move
        found_bullish = False
        for j in range(i-1, max(i-lookback, 0), -1):
            if rates[j]['close'] < rates[j]['open']:  # Bearish candle
                # Check if followed by bullish momentum
                if j < i-1 and rates[j+1]['close'] > rates[j+1]['open']:
                    # Check if price moved significantly up
                    if rates[i]['close'] > rates[j]['high'] * 1.0005:
                        last_bull_lower = rates[j]['low']
                        last_bull_upper = rates[j]['high']
                        found_bullish = True
                        break
        
        # Bearish OB: last bullish candle before strong down move
        found_bearish = False
        for j in range(i-1, max(i-lookback, 0), -1):
            if rates[j]['close'] > rates[j]['open']:  # Bullish candle
                # Check if followed by bearish momentum
                if j < i-1 and rates[j+1]['close'] < rates[j+1]['open']:
                    # Check if price moved significantly down
                    if rates[i]['close'] < rates[j]['low'] * 0.9995:
                        last_bear_upper = rates[j]['high']
                        last_bear_lower = rates[j]['low']
                        found_bearish = True
                        break
        
        # Persist values
        bullish_upper[i] = last_bull_upper
        bullish_lower[i] = last_bull_lower
        bearish_upper[i] = last_bear_upper
        bearish_lower[i] = last_bear_lower
    
    return [
        np.array(bullish_upper),
        np.array(bullish_lower),
        np.array(bearish_upper),
        np.array(bearish_lower)
    ]


def _calculate_liquidity_zones(rates, params) -> List[np.ndarray]:
    """
    Calculate Liquidity Zones - areas where stop losses cluster
    Returns 2 buffers: [bullish_liquidity, bearish_liquidity]
    """
    length = len(rates)
    lookback = int(params[0]) if len(params) > 0 else 50
    
    bullish_liquidity = np.full(length, 0.0)
    bearish_liquidity = np.full(length, 0.0)
    
    last_bull_liq = 0.0
    last_bear_liq = 0.0
    
    for i in range(lookback, length):
        # Find swing lows (bullish liquidity zones - stops below)
        window = rates[max(0, i-lookback):i]
        lows = [r['low'] for r in window]
        
        if len(lows) > 0:
            min_low = min(lows)
            # Check if we're at or near a swing low
            if rates[i-1]['low'] <= min_low * 1.0001:
                last_bull_liq = min_low
        
        # Find swing highs (bearish liquidity zones - stops above)
        highs = [r['high'] for r in window]
        if len(highs) > 0:
            max_high = max(highs)
            # Check if we're at or near a swing high
            if rates[i-1]['high'] >= max_high * 0.9999:
                last_bear_liq = max_high
        
        # Persist values
        bullish_liquidity[i] = last_bull_liq
        bearish_liquidity[i] = last_bear_liq
    
    return [
        np.array(bullish_liquidity),
        np.array(bearish_liquidity)
    ]


def _calculate_market_structure(rates, params) -> List[np.ndarray]:
    """
    Calculate Market Structure - BOS (Break of Structure) and CHoCH (Change of Character)
    Returns 2 buffers: [bos, choch]
    
    VALUES:
    - bos: +1 = Bullish BOS, -1 = Bearish BOS, 0 = No BOS
    - choch: +1 = Bullish CHoCH, -1 = Bearish CHoCH, 0 = No CHoCH
    
    BOS = continuation of trend, CHoCH = change in trend direction
    SIGNALS ARE PERSISTENT for 10 bars after detection for better usability
    """
    length = len(rates)
    swing_period = int(params[0]) if len(params) > 0 else 3  # Réduit de 5 à 3
    persistence_bars = 10  # Keep signal active for 10 bars (augmenté de 5)
    
    bos = np.full(length, 0.0)
    choch = np.full(length, 0.0)
    
    # Track trend direction and last structure points
    trend = 0  # 0=neutral, 1=bullish, -1=bearish
    last_swing_high = 0.0
    last_swing_low = float('inf')
    
    # Track last signal for persistence
    last_bos_signal = 0.0
    last_bos_bar = -100
    last_choch_signal = 0.0
    last_choch_bar = -100
    
    for i in range(swing_period*2, length):
        current_high = rates[i]['high']
        current_low = rates[i]['low']
        current_close = rates[i]['close']
        
        # Simple swing detection - ASSOUPLI
        lookback = min(swing_period, i)
        window_highs = [rates[j]['high'] for j in range(max(0, i-lookback), i+1)]
        window_lows = [rates[j]['low'] for j in range(max(0, i-lookback), i+1)]
        
        is_swing_high = current_high >= max(window_highs) * 0.9998  # Assoupli
        is_swing_low = current_low <= min(window_lows) * 1.0002    # Assoupli
        
        # Update swing levels (même sans BOS/CHoCH)
        if is_swing_high:
            if last_swing_high > 0:
                # Break of Structure (BOS) - bullish continuation
                if current_high > last_swing_high * 1.0001:
                    if trend >= 0:
                        last_bos_signal = 1.0  # Bullish BOS (+1)
                        last_bos_bar = i
                    else:
                        # CHoCH - bearish to bullish reversal
                        last_choch_signal = 1.0  # Bullish CHoCH (+1)
                        last_choch_bar = i
                    trend = 1
            last_swing_high = current_high
        
        if is_swing_low:
            if last_swing_low < float('inf'):
                # Break of Structure (BOS) - bearish continuation
                if current_low < last_swing_low * 0.9999:
                    if trend <= 0:
                        last_bos_signal = -1.0  # Bearish BOS (-1)
                        last_bos_bar = i
                    else:
                        # CHoCH - bullish to bearish reversal
                        last_choch_signal = -1.0  # Bearish CHoCH (-1)
                        last_choch_bar = i
                    trend = -1
            last_swing_low = current_low
        
        # Persistent signals - keep active for persistence_bars
        if i - last_bos_bar <= persistence_bars:
            bos[i] = last_bos_signal
        else:
            bos[i] = 0.0
            
        if i - last_choch_bar <= persistence_bars:
            choch[i] = last_choch_signal
        else:
            choch[i] = 0.0
    
    return [
        np.array(bos),
        np.array(choch)
    ]


def _calculate_price_patterns(rates, params) -> List[np.ndarray]:
    """
    Calculate Price Patterns - Pin bars, Engulfing, Inside bars
    Returns 3 buffers: [pin_bar, engulfing, inside_bar]
    """
    length = len(rates)
    
    pin_bar = np.full(length, np.nan)
    engulfing = np.full(length, np.nan)
    inside_bar = np.full(length, np.nan)
    
    for i in range(1, length):
        curr = rates[i]
        prev = rates[i-1]
        
        body_size = abs(curr['close'] - curr['open'])
        total_size = curr['high'] - curr['low']
        upper_wick = curr['high'] - max(curr['open'], curr['close'])
        lower_wick = min(curr['open'], curr['close']) - curr['low']
        
        # Pin Bar (Hammer/Shooting Star)
        if total_size > 0:
            # Bullish pin bar (hammer)
            if lower_wick > body_size * 2 and upper_wick < body_size:
                pin_bar[i] = curr['low']
            # Bearish pin bar (shooting star)
            elif upper_wick > body_size * 2 and lower_wick < body_size:
                pin_bar[i] = curr['high']
        
        # Engulfing Pattern
        prev_body = abs(prev['close'] - prev['open'])
        # Bullish engulfing
        if (curr['close'] > curr['open'] and prev['close'] < prev['open'] and
            curr['close'] > prev['open'] and curr['open'] < prev['close']):
            engulfing[i] = curr['low']
        # Bearish engulfing
        elif (curr['close'] < curr['open'] and prev['close'] > prev['open'] and
              curr['close'] < prev['open'] and curr['open'] > prev['close']):
            engulfing[i] = curr['high']
        
        # Inside Bar
        if (curr['high'] < prev['high'] and curr['low'] > prev['low']):
            inside_bar[i] = (curr['high'] + curr['low']) / 2
    
    return [
        np.array(pin_bar),
        np.array(engulfing),
        np.array(inside_bar)
    ]


def _calculate_auto_sr(rates, params) -> List[np.ndarray]:
    """
    Calculate Auto Support/Resistance levels
    Returns 2 buffers: [support, resistance]
    """
    length = len(rates)
    lookback = int(params[0]) if len(params) > 0 else 50
    
    support = np.full(length, np.nan)
    resistance = np.full(length, np.nan)
    
    for i in range(lookback, length):
        window = rates[max(0, i-lookback):i]
        
        # Find support (recent significant lows)
        lows = [r['low'] for r in window]
        if len(lows) > 0:
            support[i] = min(lows)
        
        # Find resistance (recent significant highs)
        highs = [r['high'] for r in window]
        if len(highs) > 0:
            resistance[i] = max(highs)
    
    return [
        np.array(support),
        np.array(resistance)
    ]


def _calculate_swing_highs_lows(rates, params) -> List[np.ndarray]:
    """
    Calculate Swing Highs and Lows
    Returns 2 buffers: [swing_high, swing_low]
    """
    length = len(rates)
    swing_period = int(params[0]) if len(params) > 0 else 5
    
    swing_high = np.full(length, np.nan)
    swing_low = np.full(length, np.nan)
    
    for i in range(swing_period, length - swing_period):
        # Swing High: highest point in window
        is_swing_high = True
        for j in range(i - swing_period, i + swing_period + 1):
            if j != i and rates[j]['high'] >= rates[i]['high']:
                is_swing_high = False
                break
        
        if is_swing_high:
            swing_high[i] = rates[i]['high']
        
        # Swing Low: lowest point in window
        is_swing_low = True
        for j in range(i - swing_period, i + swing_period + 1):
            if j != i and rates[j]['low'] <= rates[i]['low']:
                is_swing_low = False
                break
        
        if is_swing_low:
            swing_low[i] = rates[i]['low']
    
    return [
        np.array(swing_high),
        np.array(swing_low)
    ]


def _calculate_opening_range(rates, params) -> List[np.ndarray]:
    """
    Calculate Opening Range Breakout levels
    Returns 2 buffers: [orb_high, orb_low]
    """
    length = len(rates)
    orb_minutes = int(params[0]) if len(params) > 0 else 60
    
    orb_high = np.full(length, np.nan)
    orb_low = np.full(length, np.nan)
    
    # Group by trading day and calculate opening range
    current_day_high = 0
    current_day_low = float('inf')
    bars_in_day = 0
    
    for i in range(length):
        # Simple ORB: use first N candles of each day
        if bars_in_day < orb_minutes // 5:  # Assuming 5-min bars
            current_day_high = max(current_day_high, rates[i]['high'])
            current_day_low = min(current_day_low, rates[i]['low'])
            bars_in_day += 1
        else:
            orb_high[i] = current_day_high
            orb_low[i] = current_day_low
    
    return [
        np.array(orb_high),
        np.array(orb_low)
    ]


def _calculate_supply_demand_zones(rates, params) -> List[np.ndarray]:
    """
    Calculate Supply and Demand Zones
    Returns 4 buffers: [supply_upper, supply_lower, demand_upper, demand_lower]
    """
    length = len(rates)
    lookback = int(params[0]) if len(params) > 0 else 20
    strength = int(params[1]) if len(params) > 1 else 3
    
    supply_upper = np.full(length, np.nan)
    supply_lower = np.full(length, np.nan)
    demand_upper = np.full(length, np.nan)
    demand_lower = np.full(length, np.nan)
    
    for i in range(lookback, length):
        # Demand zone: base before strong bullish move
        for j in range(i-lookback, i-strength):
            if all(rates[k]['close'] > rates[k]['open'] for k in range(j, j+strength)):
                # Found strong bullish move, base is before
                if j > 0:
                    demand_lower[i] = rates[j-1]['low']
                    demand_upper[i] = rates[j-1]['high']
                    break
        
        # Supply zone: base before strong bearish move
        for j in range(i-lookback, i-strength):
            if all(rates[k]['close'] < rates[k]['open'] for k in range(j, j+strength)):
                # Found strong bearish move, base is before
                if j > 0:
                    supply_lower[i] = rates[j-1]['low']
                    supply_upper[i] = rates[j-1]['high']
                    break
    
    return [
        np.array(supply_upper),
        np.array(supply_lower),
        np.array(demand_upper),
        np.array(demand_lower)
    ]


def _calculate_auto_fibonacci(rates, params) -> List[np.ndarray]:
    """
    Calculate Auto Fibonacci Retracement levels
    Returns 4+ buffers: [fib_0, fib_236, fib_382, fib_500, fib_618, fib_786, fib_1]
    """
    length = len(rates)
    lookback = int(params[0]) if len(params) > 0 else 100
    
    fib_0 = np.full(length, np.nan)
    fib_236 = np.full(length, np.nan)
    fib_382 = np.full(length, np.nan)
    fib_500 = np.full(length, np.nan)
    fib_618 = np.full(length, np.nan)
    fib_786 = np.full(length, np.nan)
    fib_1 = np.full(length, np.nan)
    
    for i in range(lookback, length):
        window = rates[max(0, i-lookback):i]
        
        # Find swing high and low in window
        highs = [r['high'] for r in window]
        lows = [r['low'] for r in window]
        
        if len(highs) > 0 and len(lows) > 0:
            swing_high = max(highs)
            swing_low = min(lows)
            range_size = swing_high - swing_low
            
            # Calculate Fibonacci levels
            if range_size > 0:
                fib_0[i] = swing_high
                fib_236[i] = swing_high - (range_size * 0.236)
                fib_382[i] = swing_high - (range_size * 0.382)
                fib_500[i] = swing_high - (range_size * 0.500)
                fib_618[i] = swing_high - (range_size * 0.618)
                fib_786[i] = swing_high - (range_size * 0.786)
                fib_1[i] = swing_low
    
    return [
        np.array(fib_0),
        np.array(fib_236),
        np.array(fib_382),
        np.array(fib_500),
        np.array(fib_618),
        np.array(fib_786),
        np.array(fib_1)
    ]

