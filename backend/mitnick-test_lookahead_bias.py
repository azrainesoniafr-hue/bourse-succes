"""
Look-Ahead Bias Testing Script
==============================

Quick script to test your strategy for look-ahead bias.

Usage:
    python test_lookahead_bias.py --symbol EURUSD --bars 2000

This will:
1. Load historical data
2. Run alpha decay test
3. Run walk-forward analysis
4. Generate report
"""

import sys
import argparse
import pandas as pd
import numpy as np
import logging
from datetime import datetime
from lookahead_validator import validator
from lookahead_safe_indicators import safe_engine

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


def load_test_data(symbol: str, bars: int = 2000):
    """
    Load historical data for testing
    
    In production, this should load from your MT5 connection or database.
    For testing, we'll create synthetic data.
    """
    logger.info(f"Loading {bars} bars of {symbol} data...")
    
    # For testing purposes, generate synthetic OHLCV data
    # In real usage, replace this with actual MT5 data fetch
    
    dates = pd.date_range(end=datetime.now(), periods=bars, freq='15min')
    
    # Generate realistic price movement
    base_price = 1.05000  # Example for EURUSD
    returns = np.random.normal(0, 0.0005, bars)  # 5 pips std dev
    prices = base_price * (1 + returns).cumprod()
    
    # Generate OHLC from close prices
    data = {
        'time': dates,
        'open': prices,
        'high': prices * (1 + abs(np.random.normal(0, 0.0002, bars))),
        'low': prices * (1 - abs(np.random.normal(0, 0.0002, bars))),
        'close': prices,
        'volume': np.random.randint(100, 1000, bars)
    }
    
    df = pd.DataFrame(data)
    
    # Ensure high >= close >= low and high >= open >= low
    df['high'] = df[['open', 'high', 'close']].max(axis=1)
    df['low'] = df[['open', 'low', 'close']].min(axis=1)
    
    logger.info(f"✅ Loaded {len(df)} bars from {df.iloc[0]['time']} to {df.iloc[-1]['time']}")
    
    return df


def simple_strategy(df: pd.DataFrame, index: int) -> str:
    """
    Simple test strategy using safe indicators
    
    Replace this with your actual strategy logic.
    """
    # Calculate safe indicators
    indicators = safe_engine.calculate_indicators_safe(df, index)
    
    # Simple logic: Buy if MA fast > MA slow, Sell if opposite
    ma_fast = indicators.get('ma_fast', 0)
    ma_slow = indicators.get('ma_slow', 0)
    atr = indicators.get('atr', 0)
    
    if ma_fast == 0 or ma_slow == 0 or atr == 0:
        return "HOLD"
    
    current_price = df.iloc[index]['close']
    
    # Check for bullish setup
    if ma_fast > ma_slow:
        # Check for FVG or OB near price
        fvg_bullish = indicators.get('fvg_bullish', [])
        ob_bullish = indicators.get('ob_bullish', [])
        
        for fvg in fvg_bullish:
            if abs(current_price - fvg['lower']) < 2 * atr:
                return "BUY"
        
        for ob in ob_bullish:
            if abs(current_price - ob['upper']) < 2 * atr:
                return "BUY"
    
    # Check for bearish setup
    elif ma_fast < ma_slow:
        fvg_bearish = indicators.get('fvg_bearish', [])
        ob_bearish = indicators.get('ob_bearish', [])
        
        for fvg in fvg_bearish:
            if abs(current_price - fvg['upper']) < 2 * atr:
                return "SELL"
        
        for ob in ob_bearish:
            if abs(current_price - ob['lower']) < 2 * atr:
                return "SELL"
    
    return "HOLD"


def run_tests(df: pd.DataFrame, max_delay: int = 10):
    """Run all validation tests"""
    
    logger.info("\n" + "="*80)
    logger.info("🧪 STARTING LOOK-AHEAD BIAS TESTS")
    logger.info("="*80 + "\n")
    
    # Test 1: Alpha Decay
    logger.info("📊 Test 1: Alpha Decay Analysis")
    logger.info("-" * 80)
    alpha_results = validator.alpha_decay_test(df, simple_strategy, max_delay=max_delay)
    
    # Test 2: Walk-Forward
    logger.info("\n📊 Test 2: Walk-Forward Analysis")
    logger.info("-" * 80)
    wf_results = validator.walk_forward_test(df, simple_strategy, train_size=500, test_size=100)
    
    # Generate summary report
    generate_report(alpha_results, wf_results)


def generate_report(alpha_results: dict, wf_results: dict):
    """Generate summary report"""
    
    logger.info("\n" + "="*80)
    logger.info("📋 TEST SUMMARY REPORT")
    logger.info("="*80)
    
    # Alpha Decay Summary
    logger.info("\n🔍 ALPHA DECAY RESULTS:")
    logger.info("-" * 40)
    
    for delay in sorted(alpha_results.keys()):
        result = alpha_results[delay]
        logger.info(f"Delay {delay}: WR={result['win_rate']*100:.1f}% | Return={result['total_return_pct']:.2f}% | Trades={result['trades']}")
    
    # Check for collapse
    if 0 in alpha_results and 2 in alpha_results:
        wr_drop = (alpha_results[0]['win_rate'] - alpha_results[2]['win_rate']) * 100
        
        logger.info(f"\nWin Rate Drop (0→2): {wr_drop:.1f}%")
        
        if wr_drop > 15:
            logger.error("❌ SEVERE BIAS - Performance collapsed with minimal delay!")
        elif wr_drop > 10:
            logger.warning("⚠️  MODERATE BIAS - Significant performance degradation")
        elif wr_drop > 5:
            logger.info("✅ MINOR DECAY - Acceptable performance degradation")
        else:
            logger.info("✅ EXCELLENT - Minimal performance impact")
    
    # Walk-Forward Summary
    logger.info("\n🔍 WALK-FORWARD RESULTS:")
    logger.info("-" * 40)
    logger.info(f"Average Train WR: {wf_results['avg_train_wr']*100:.1f}%")
    logger.info(f"Average Test WR: {wf_results['avg_test_wr']*100:.1f}%")
    
    degradation = (wf_results['avg_train_wr'] - wf_results['avg_test_wr']) * 100
    logger.info(f"Degradation: {degradation:.1f}%")
    
    if wf_results['avg_test_wr'] < wf_results['avg_train_wr'] * 0.7:
        logger.error("❌ SEVERE OVERFITTING - Test << Train")
    elif wf_results['avg_test_wr'] < wf_results['avg_train_wr'] * 0.85:
        logger.warning("⚠️  MODERATE OVERFITTING")
    else:
        logger.info("✅ Good generalization to unseen data")
    
    # Final Verdict
    logger.info("\n" + "="*80)
    logger.info("🎯 FINAL VERDICT")
    logger.info("="*80)
    
    alpha_ok = wr_drop <= 15 if 'wr_drop' in locals() else True
    wf_ok = wf_results['avg_test_wr'] >= wf_results['avg_train_wr'] * 0.85
    
    if alpha_ok and wf_ok:
        logger.info("✅✅✅ STRATEGY APPEARS CLEAN")
        logger.info("   No severe look-ahead bias detected")
        logger.info("   Ready for further testing (paper trading recommended)")
    else:
        logger.error("🚨🚨🚨 LOOK-AHEAD BIAS DETECTED")
        logger.error("   Strategy needs refactoring before live trading")
        
        if not alpha_ok:
            logger.error("   ❌ Alpha decay test FAILED")
            logger.error("      → Review indicator calculations")
            logger.error("      → Ensure no future data is used")
        
        if not wf_ok:
            logger.error("   ❌ Walk-forward test FAILED")
            logger.error("      → Strategy overfits to training data")
            logger.error("      → Reduce complexity or add robustness")
    
    logger.info("="*80 + "\n")


def main():
    parser = argparse.ArgumentParser(description='Test trading strategy for look-ahead bias')
    parser.add_argument('--symbol', type=str, default='EURUSD', help='Trading symbol')
    parser.add_argument('--bars', type=int, default=2000, help='Number of bars to test')
    parser.add_argument('--max-delay', type=int, default=10, help='Maximum execution delay to test')
    
    args = parser.parse_args()
    
    logger.info("="*80)
    logger.info("🚀 LOOK-AHEAD BIAS TESTING TOOL")
    logger.info("="*80)
    logger.info(f"Symbol: {args.symbol}")
    logger.info(f"Bars: {args.bars}")
    logger.info(f"Max Delay: {args.max_delay}")
    logger.info("="*80 + "\n")
    
    # Load data
    df = load_test_data(args.symbol, args.bars)
    
    # Run tests
    run_tests(df, args.max_delay)
    
    logger.info("\n✅ Testing complete!")
    logger.info("Review the results above and refactor strategy if needed.\n")


if __name__ == "__main__":
    main()
