"""
Trade execution workflow.
Handles order placement, logging, and error recovery.

FIX 3: Volatility Regime Filter integration — passes df_h4 to risk_manager
       for adaptive position sizing based on ATR volatility regime.

B10 (étape 4): real fill price persistence + structured JSON execution log
       (signal → theoretical price → real fill → slippage delta).
"""
import json
from typing import Dict, Any, Optional

import pandas as pd

from backtesting.engine import MAX_COST_SHARE_OF_STOP, MAX_SPREAD_SHARE_OF_STOP, cost_share_of_stop
from config.ftmo_rules import server_time
from config.logging_config import get_logger
from mt5.order_executor import MT5OrderExecutor
from mt5.position_manager import PositionManager
from database.repositories import SignalRepository, TradeRepository
from utils.constants import OrderType
from datetime import datetime, timezone

logger = get_logger("trade_executor")


class TradeExecutor:
    """
    Executes trades with logging and error handling.
    """
    
    def __init__(
        self,
        order_executor: MT5OrderExecutor,
        position_manager: PositionManager,
        signal_repo: Optional[SignalRepository] = None,
        trade_repo: Optional[TradeRepository] = None,
        risk_manager=None
    ):
        """
        Initialize trade executor.
        
        Args:
            order_executor: MT5 order executor
            position_manager: Position manager
            signal_repo: Signal repository (optional)
            trade_repo: Trade repository (optional)
            risk_manager: Risk manager for position sizing (optional)
        """
        self.order_executor = order_executor
        self.position_manager = position_manager
        self.signal_repo = signal_repo
        self.trade_repo = trade_repo
        self.risk_manager = risk_manager
    
    async def execute_signal(
        self,
        symbol: str,
        strategy_name: str,
        signal,
        df_h4: Optional[pd.DataFrame] = None,
        volume_multiplier: float = 1.0,
        risk_scale: float = 1.0,
    ) -> Dict[str, Any]:
        """
        Execute a trading signal.

        Args:
            symbol: Trading symbol
            strategy_name: Strategy name
            signal: Strategy signal object
            df_h4: Optional H4 DataFrame for volatility regime sizing (FIX 3)
            volume_multiplier: Sentiment filter size scaling (1.0 = normal,
                0.5 = reduced on moderate sentiment disagreement)

        Returns:
            Execution result dictionary
        """
        try:
            # Determine order type — handle both enum and plain string signals
            _sig_val = getattr(signal.signal, "value", str(signal.signal)).upper()
            order_type = OrderType.BUY if _sig_val == "BUY" else OrderType.SELL
            
            # No stop or no risk-based size means unknown risk: refuse rather than guess a lot.
            sl_distance = abs((signal.entry_price or 0) - (signal.stop_loss or 0))
            if not (self.risk_manager and signal.stop_loss and signal.entry_price and sl_distance > 0):
                return {"success": False, "error": f"Refused {symbol}: no valid SL or risk manager"}

            # A market order fills at the market, and signal.entry_price can be a theoretical
            # level (Fib, FVG). Size on the real distance when it is wider, or the risk exceeds 1 %.
            conn = self.order_executor.mt5
            tick = conn.mt5.symbol_info_tick(symbol)
            if conn.is_bridge_mode:
                tick = await tick
            market = float(getattr(tick, "ask" if order_type == OrderType.BUY else "bid", 0) or 0)
            if market <= 0:
                return {"success": False, "error": f"Refused {symbol}: no live price"}
            if (market <= signal.stop_loss) if order_type == OrderType.BUY else (market >= signal.stop_loss):
                return {"success": False, "error": f"Refused {symbol}: market {market} already past SL {signal.stop_loss}"}
            sl_distance = max(sl_distance, abs(market - signal.stop_loss))

            real_stop = abs(market - signal.stop_loss)
            spread = float(getattr(tick, "ask", 0) or 0) - float(getattr(tick, "bid", 0) or 0)
            if spread > MAX_SPREAD_SHARE_OF_STOP * real_stop:   # P2
                return {"success": False, "error": f"Refused {symbol}: spread {spread:.5g} over "
                                                   f"{MAX_SPREAD_SHARE_OF_STOP:.0%} of the stop {real_stop:.5g}"}
            # P3: the round trip the validator charges at this server hour, as in the backtest that judged the pair
            share = cost_share_of_stop(symbol, market, signal.stop_loss, server_time(datetime.now(timezone.utc)).hour)
            if share > MAX_COST_SHARE_OF_STOP:
                return {"success": False, "error": f"Refused {symbol}: costs are {share:.0%} of the stop "
                                                   f"(max {MAX_COST_SHARE_OF_STOP:.0%})"}

            try:
                # FIX 3: Pass df_h4 for volatility regime adjustment
                volume = await self.risk_manager.calculate_position_size(
                    symbol=symbol,
                    stop_loss_distance=sl_distance,
                    df_h4=df_h4,
                    price=market,
                    risk_scale=risk_scale,
                )
            except Exception as e:
                logger.error(f"Position sizing failed for {symbol}: {e}")
                return {"success": False, "error": f"Refused {symbol}: position sizing failed ({e})"}
            if volume <= 0:
                return {"success": False, "error": f"Refused {symbol}: risk cap exceeded at minimum lot"}
            logger.info(f"Risk-based lot size for {symbol}: {volume}")

            # Sentiment filter (Tâche 1): reduce size on moderate disagreement
            if volume_multiplier != 1.0:
                volume = max(0.01, round(volume * volume_multiplier, 2))
                logger.info(
                    f"Sentiment filter: volume réduit ×{volume_multiplier} → {volume} ({symbol})"
                )
            
            # Execute order
            result = await self.order_executor.execute_order(
                symbol=symbol,
                action=order_type,
                volume=volume,
                price=signal.entry_price,
                sl=signal.stop_loss,
                tp=signal.take_profit,
                comment=f"{strategy_name}"
            )
            
            result["quote_price"], result["spread_at_send"] = market, spread   # P4: real slippage = fill - quote
            # Ensure volume is always available in result (fallback to requested)
            if not result.get("volume") or result.get("volume", 0) == 0:
                result["volume"] = volume
            result["requested_volume"] = volume

            # B10: theoretical vs real fill — slippage is only measurable if the
            # broker-reported fill price is persisted alongside the signal price.
            fill_price = result.get("price") or None  # 0.0 = not reported, not a fill at zero
            theoretical_price = signal.entry_price
            slippage = None
            if (
                result.get("success")
                and fill_price is not None
                and theoretical_price is not None
            ):
                # Signed slippage in price units; positive = worse than signal
                # for BUY (paid more), negative = worse for SELL (received less).
                direction_sign = 1.0 if _sig_val == "BUY" else -1.0
                slippage = (float(fill_price) - float(theoretical_price)) * direction_sign
                result["fill_price"] = float(fill_price)
                result["theoretical_price"] = float(theoretical_price)
                result["slippage"] = slippage

                # Structured JSON execution log (one line, machine-parseable)
                logger.info(
                    "EXECUTION "
                    + json.dumps(
                        {
                            "symbol": symbol,
                            "strategy": strategy_name,
                            "action": _sig_val,
                            "ticket": result.get("ticket"),
                            "volume": result.get("volume"),
                            "theoretical_price": float(theoretical_price),
                            "fill_price": float(fill_price),
                            "slippage": slippage,
                            "timestamp": datetime.now(timezone.utc).isoformat(),
                        }
                    )
                )

            # Log trade if successful
            if result['success'] and self.trade_repo:
                await self._log_trade(
                    symbol=symbol,
                    strategy_name=strategy_name,
                    signal=signal,
                    order_result=result
                )
            
            return result
            
        except Exception as e:
            logger.error(f"Error executing signal: {e}")
            return {
                'success': False,
                'error': str(e)
            }
    
    async def _log_trade(
        self,
        symbol: str,
        strategy_name: str,
        signal,
        order_result: Dict[str, Any]
    ) -> None:
        """
        Log executed trade to database.
        
        Args:
            symbol: Trading symbol
            strategy_name: Strategy name
            signal: Strategy signal
            order_result: Order execution result
        """
        if self.trade_repo is None:
            return
        
        try:
            # B10: keep signal (theoretical) price separate from broker fill price
            fill_price = order_result.get("fill_price", order_result.get("price"))
            trade_log = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "symbol": symbol,
                "strategy": strategy_name,
                "action": getattr(signal.signal, "value", str(signal.signal)).upper(),
                "ticket": order_result.get('ticket'),
                "volume": order_result.get('volume', 0.01),
                "price": signal.entry_price,
                "theoretical_price": signal.entry_price,
                "fill_price": fill_price,
                "slippage": order_result.get("slippage"),
                "quote_price": order_result.get("quote_price"),   # ask (buy) or bid (sell) read just before the order
                "spread_at_send": order_result.get("spread_at_send"),
                "stop_loss": signal.stop_loss,
                "take_profit": signal.take_profit,
                "confidence": signal.confidence,
                "pnl": 0.0  # Will be updated when position closes
            }
            
            await self.trade_repo.save_trade(trade_log)
        
        except Exception as e:
            logger.error(f"Error logging trade: {e}")
