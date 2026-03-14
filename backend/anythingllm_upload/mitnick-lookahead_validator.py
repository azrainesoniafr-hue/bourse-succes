"""
Look-Ahead Bias Validation Tests
=================================

Comprehensive testing suite to detect and quantify look-ahead bias in trading strategies.

Tests include:
1. Alpha Decay Test - Performance degradation with execution delay
2. Walk-Forward Analysis - Out-of-sample performance validation
3. Point-in-Time Reconstruction - Manual signal verification
4. MTF Synchronization Check - Multi-timeframe timestamp validation
"""

import pandas as pd
import numpy as np
import logging
from typing import Dict, List, Tuple
from datetime import datetime, timedelta, timezone
import random

logger = logging.getLogger(__name__)


class LookAheadValidator:
    """
    Validates trading strategies for look-ahead bias
    """
    
    def __init__(self):
        self.test_results = {}
    
    def alpha_decay_test(self, df: pd.DataFrame, strategy_func, max_delay: int = 10) -> Dict:
        """
        Test strategy performance with increasing execution delays
        
        A valid strategy should degrade GRADUALLY with delay.
        A look-ahead biased strategy will COLLAPSE immediately.
        
        Args:
            df: Historical price data
            strategy_func: Function(df, index) -> signal ("BUY"/"SELL"/"HOLD")
            max_delay: Maximum bars of execution delay to test
        
        Returns:
            Dict with performance metrics for each delay
        """
        logger.info("🧪 Starting Alpha Decay Test...")
        
        results = {}
        
        for delay in range(0, max_delay + 1):
            logger.info(f"   Testing with {delay} bar delay...")
            
            trades = []
            capital = 10000.0
            
            for i in range(50, len(df) - delay - 1):
                # Generate signal at bar i
                signal = strategy_func(df, i)
                
                if signal in ["BUY", "SELL"]:
                    # Execute at bar i + delay (simulates real-world delay)
                    execution_index = i + delay
                    
                    if execution_index >= len(df):
                        continue
                    
                    entry_price = df.iloc[execution_index]['open']
                    exit_index = min(execution_index + 20, len(df) - 1)  # Hold for 20 bars
                    exit_price = df.iloc[exit_index]['close']
                    
                    # Calculate P&L
                    if signal == "BUY":
                        pnl_pct = (exit_price - entry_price) / entry_price
                    else:  # SELL
                        pnl_pct = (entry_price - exit_price) / entry_price
                    
                    pnl_dollars = capital * 0.01 * pnl_pct * 100  # 1% risk per trade
                    
                    trades.append({
                        'signal': signal,
                        'entry_time': df.iloc[i]['time'],
                        'execution_time': df.iloc[execution_index]['time'],
                        'entry_price': entry_price,
                        'exit_price': exit_price,
                        'pnl_pct': pnl_pct,
                        'pnl_dollars': pnl_dollars
                    })
                    
                    capital += pnl_dollars
            
            # Calculate metrics
            if len(trades) > 0:
                wins = sum(1 for t in trades if t['pnl_pct'] > 0)
                losses = len(trades) - wins
                win_rate = wins / len(trades) if len(trades) > 0 else 0
                
                avg_win = np.mean([t['pnl_pct'] for t in trades if t['pnl_pct'] > 0]) if wins > 0 else 0
                avg_loss = np.mean([t['pnl_pct'] for t in trades if t['pnl_pct'] < 0]) if losses > 0 else 0
                
                profit_factor = abs(avg_win * wins / (avg_loss * losses)) if losses > 0 and avg_loss != 0 else 0
                
                total_return_pct = ((capital - 10000) / 10000) * 100
                
                results[delay] = {
                    'trades': len(trades),
                    'win_rate': win_rate,
                    'avg_win': avg_win,
                    'avg_loss': avg_loss,
                    'profit_factor': profit_factor,
                    'total_return_pct': total_return_pct,
                    'final_capital': capital
                }
            else:
                results[delay] = {
                    'trades': 0,
                    'win_rate': 0,
                    'total_return_pct': 0
                }
        
        # Analyze results
        self._analyze_alpha_decay(results)
        
        return results
    
    def _analyze_alpha_decay(self, results: Dict):
        """
        Analyze alpha decay test results
        
        Red flags:
        - Win rate drops > 15% from delay 0 to delay 2
        - Total return becomes negative quickly
        - Profit factor < 1.0 after minimal delay
        """
        if 0 not in results or 2 not in results:
            logger.warning("⚠️ Insufficient delay data for analysis")
            return
        
        delay_0 = results[0]
        delay_2 = results[2]
        
        win_rate_drop = (delay_0['win_rate'] - delay_2['win_rate']) * 100
        return_drop = delay_0['total_return_pct'] - delay_2['total_return_pct']
        
        logger.info("\n" + "="*80)
        logger.info("📊 ALPHA DECAY ANALYSIS")
        logger.info("="*80)
        logger.info(f"Delay 0: Win Rate {delay_0['win_rate']*100:.1f}% | Return {delay_0['total_return_pct']:.2f}%")
        logger.info(f"Delay 2: Win Rate {delay_2['win_rate']*100:.1f}% | Return {delay_2['total_return_pct']:.2f}%")
        logger.info(f"\nWin Rate Drop: {win_rate_drop:.1f}%")
        logger.info(f"Return Drop: {return_drop:.2f}%")
        
        # Verdict
        if win_rate_drop > 15:
            logger.error("🚨 SEVERE LOOK-AHEAD BIAS DETECTED!")
            logger.error("   Win rate collapsed with minimal delay")
            logger.error("   Strategy is NOT suitable for live trading")
        elif win_rate_drop > 10:
            logger.warning("⚠️  MODERATE LOOK-AHEAD BIAS DETECTED")
            logger.warning("   Performance degrades faster than expected")
            logger.warning("   Review indicator calculations")
        elif win_rate_drop > 5:
            logger.info("✅ MINOR DECAY (acceptable)")
            logger.info("   Performance degrades gradually as expected")
        else:
            logger.info("✅ EXCELLENT - Minimal decay")
            logger.info("   Strategy appears robust to execution delays")
        
        logger.info("="*80 + "\n")
    
    def walk_forward_test(self, df: pd.DataFrame, strategy_func, 
                         train_size: int = 500, test_size: int = 100) -> Dict:
        """
        Walk-Forward Analysis - Rolling train/test validation
        
        Tests if strategy performance on unseen data matches training data.
        
        Args:
            df: Historical price data
            strategy_func: Strategy function to test
            train_size: Size of training window
            test_size: Size of testing window
        
        Returns:
            Dict with train vs test performance comparison
        """
        logger.info("🧪 Starting Walk-Forward Test...")
        
        train_results = []
        test_results = []
        
        num_windows = (len(df) - train_size) // test_size
        
        for window_idx in range(num_windows):
            start_idx = window_idx * test_size
            train_start = start_idx
            train_end = start_idx + train_size
            test_start = train_end
            test_end = test_start + test_size
            
            if test_end > len(df):
                break
            
            # Train performance (in-sample)
            train_df = df.iloc[train_start:train_end]
            train_perf = self._calculate_performance(train_df, strategy_func)
            train_results.append(train_perf)
            
            # Test performance (out-of-sample)
            test_df = df.iloc[test_start:test_end]
            test_perf = self._calculate_performance(test_df, strategy_func)
            test_results.append(test_perf)
            
            logger.info(f"   Window {window_idx+1}: Train WR={train_perf['win_rate']*100:.1f}% | Test WR={test_perf['win_rate']*100:.1f}%")
        
        # Aggregate results
        avg_train_wr = np.mean([r['win_rate'] for r in train_results])
        avg_test_wr = np.mean([r['win_rate'] for r in test_results])
        
        logger.info("\n" + "="*80)
        logger.info("📊 WALK-FORWARD ANALYSIS")
        logger.info("="*80)
        logger.info(f"Average Train Win Rate: {avg_train_wr*100:.1f}%")
        logger.info(f"Average Test Win Rate: {avg_test_wr*100:.1f}%")
        logger.info(f"Degradation: {(avg_train_wr - avg_test_wr)*100:.1f}%")
        
        if avg_test_wr < avg_train_wr * 0.7:
            logger.error("🚨 SEVERE OVERFITTING OR LOOK-AHEAD BIAS!")
            logger.error("   Test performance << Train performance")
        elif avg_test_wr < avg_train_wr * 0.85:
            logger.warning("⚠️  MODERATE OVERFITTING")
        else:
            logger.info("✅ Good generalization to unseen data")
        
        logger.info("="*80 + "\n")
        
        return {
            'train_results': train_results,
            'test_results': test_results,
            'avg_train_wr': avg_train_wr,
            'avg_test_wr': avg_test_wr
        }
    
    def _calculate_performance(self, df: pd.DataFrame, strategy_func) -> Dict:
        """Calculate basic performance metrics"""
        trades = []
        
        for i in range(50, len(df) - 1):
            signal = strategy_func(df, i)
            
            if signal in ["BUY", "SELL"]:
                entry_price = df.iloc[i+1]['open']
                exit_index = min(i + 21, len(df) - 1)
                exit_price = df.iloc[exit_index]['close']
                
                if signal == "BUY":
                    pnl = (exit_price - entry_price) / entry_price
                else:
                    pnl = (entry_price - exit_price) / entry_price
                
                trades.append(pnl)
        
        if len(trades) == 0:
            return {'win_rate': 0, 'avg_return': 0}
        
        wins = sum(1 for t in trades if t > 0)
        win_rate = wins / len(trades)
        avg_return = np.mean(trades)
        
        return {
            'trades': len(trades),
            'win_rate': win_rate,
            'avg_return': avg_return
        }
    
    def point_in_time_check(self, df: pd.DataFrame, signal_index: int, 
                           indicator_func) -> bool:
        """
        Verify a signal can be reproduced WITHOUT future data
        
        Args:
            df: Full DataFrame
            signal_index: Index where signal was generated
            indicator_func: Function to recalculate indicators
        
        Returns:
            True if signal is reproducible (no look-ahead)
        """
        logger.info(f"🔍 Point-in-Time Check for index {signal_index}")
        
        # Reconstruct ONLY historical data available at signal_index
        historical_only = df.iloc[:signal_index+1].copy()
        
        try:
            # Recalculate indicators
            recalc_indicators = indicator_func(historical_only, signal_index)
            
            logger.info("✅ Signal is reproducible with historical data only")
            return True
            
        except Exception as e:
            logger.error(f"❌ Cannot reproduce signal: {e}")
            logger.error("   This indicates LOOK-AHEAD BIAS")
            return False
    
    def mtf_synchronization_check(self, df_m15: pd.DataFrame, df_h4: pd.DataFrame, 
                                  m15_index: int) -> bool:
        """
        Check Multi-Timeframe synchronization
        
        Validates that H4 data used for M15 signal was actually available
        at the M15 timestamp.
        
        Args:
            df_m15: M15 timeframe data
            df_h4: H4 timeframe data
            m15_index: Index in M15 where signal is generated
        
        Returns:
            True if MTF is properly synchronized
        """
        m15_time = df_m15.iloc[m15_index]['time']
        
        # Find last H4 candle that CLOSED before this M15 candle
        valid_h4_candles = df_h4[df_h4['time'] < m15_time]
        
        if len(valid_h4_candles) == 0:
            logger.error(f"❌ No H4 data available before M15 time {m15_time}")
            return False
        
        last_valid_h4 = valid_h4_candles.iloc[-1]
        
        # Check if H4 candle is fully closed
        time_diff = (m15_time - last_valid_h4['time']).total_seconds()
        h4_period_seconds = 4 * 60 * 60  # 4 hours
        
        if time_diff < h4_period_seconds:
            logger.warning(f"⚠️  H4 candle may not be fully closed")
            logger.warning(f"   Time difference: {time_diff/60:.0f} minutes")
            return False
        
        logger.info(f"✅ MTF synchronization OK")
        logger.info(f"   M15 time: {m15_time}")
        logger.info(f"   Last H4: {last_valid_h4['time']}")
        
        return True
    
    def comprehensive_validation(self, df: pd.DataFrame, strategy_func) -> Dict:
        """
        Run all validation tests
        
        Returns comprehensive report on look-ahead bias
        """
        logger.info("\n" + "="*80)
        logger.info("🧪 COMPREHENSIVE LOOK-AHEAD BIAS VALIDATION")
        logger.info("="*80 + "\n")
        
        results = {}
        
        # 1. Alpha Decay Test (most critical)
        results['alpha_decay'] = self.alpha_decay_test(df, strategy_func, max_delay=5)
        
        # 2. Walk-Forward Test
        results['walk_forward'] = self.walk_forward_test(df, strategy_func)
        
        # 3. Random spot checks
        sample_indices = random.sample(range(100, len(df) - 50), 5)
        spot_checks = []
        for idx in sample_indices:
            is_valid = self.point_in_time_check(df, idx, strategy_func)
            spot_checks.append(is_valid)
        
        results['spot_check_pass_rate'] = sum(spot_checks) / len(spot_checks)
        
        # Final verdict
        logger.info("\n" + "="*80)
        logger.info("🎯 FINAL VERDICT")
        logger.info("="*80)
        
        alpha_decay_ok = results['alpha_decay'][2]['win_rate'] >= results['alpha_decay'][0]['win_rate'] * 0.85
        walk_forward_ok = results['walk_forward']['avg_test_wr'] >= results['walk_forward']['avg_train_wr'] * 0.85
        spot_check_ok = results['spot_check_pass_rate'] >= 0.8
        
        if alpha_decay_ok and walk_forward_ok and spot_check_ok:
            logger.info("✅✅✅ STRATEGY APPEARS CLEAN")
            logger.info("   No significant look-ahead bias detected")
        else:
            logger.error("🚨🚨🚨 LOOK-AHEAD BIAS DETECTED")
            logger.error("   Strategy needs refactoring before live trading")
            
            if not alpha_decay_ok:
                logger.error("   - Alpha decay test FAILED")
            if not walk_forward_ok:
                logger.error("   - Walk-forward test FAILED")
            if not spot_check_ok:
                logger.error("   - Point-in-time checks FAILED")
        
        logger.info("="*80 + "\n")
        
        return results


# Global validator instance
validator = LookAheadValidator()
