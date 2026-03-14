"""
Order execution logic with validation and error handling.
"""
from typing import Dict, Any, Optional
from enum import Enum
from config.logging_config import get_logger
from config.settings import get_settings
from utils.constants import OrderType

logger = get_logger("order_executor")


class OrderAction(Enum):
    """Order actions."""
    BUY = 0
    SELL = 1
    BUY_LIMIT = 2
    SELL_LIMIT = 3
    BUY_STOP = 4
    SELL_STOP = 5


class MT5OrderExecutor:
    """
    Handles order execution with validation and error handling.
    """
    
    def __init__(self, mt5_connection):
        self.mt5 = mt5_connection
        self._settings = get_settings()
    
    def _validate_order_request(self, request: Dict[str, Any]) -> tuple[bool, Optional[str]]:
        """
        Validate order request parameters.
        
        Returns:
            (is_valid, error_message)
        """
        required_fields = ["action", "symbol", "volume", "type", "price"]
        
        for field in required_fields:
            if field not in request:
                return False, f"Missing required field: {field}"
        
        # Validate volume
        if request["volume"] < 0.01:
            return False, f"Volume too small: {request['volume']} (min 0.01)"
        
        # Validate price
        if request["price"] <= 0:
            return False, f"Invalid price: {request['price']}"
        
        # Validate SL/TP if present
        if "sl" in request and request["sl"] < 0:
            return False, f"Invalid stop loss: {request['sl']}"
        if "tp" in request and request["tp"] < 0:
            return False, f"Invalid take profit: {request['tp']}"
        
        return True, None
    
    async def execute_order(
        self,
        symbol: str,
        action: OrderType,
        volume: float,
        price: float,
        sl: float = 0.0,
        tp: float = 0.0,
        deviation: int = 10,
        magic: int = 123456,
        comment: str = "Trading Bot"
    ) -> Dict[str, Any]:
        """
        Execute a market order.
        
        Args:
            symbol: Trading symbol
            action: BUY or SELL
            volume: Lot size
            price: Entry price
            sl: Stop loss price
            tp: Take profit price
            deviation: Max price deviation in points
            magic: Magic number for tracking
            comment: Order comment
            
        Returns:
            Result dictionary with success status and details
        """
        # Build order request
        order_action = OrderAction.BUY.value if action == OrderType.BUY else OrderAction.SELL.value
        
        # Round volume to 0.01 step (standard MT5 lot step)
        volume = round(max(0.01, volume), 2)
        
        request = {
            "action": 1,  # TRADE_ACTION_DEAL (market order)
            "symbol": symbol,
            "volume": volume,
            "type": order_action,
            "price": price,
            "sl": sl,
            "tp": tp,
            "deviation": deviation,
            "magic": magic,
            "comment": comment,
            "type_time": 0,  # GTC
            "type_filling": 1  # FOK
        }
        
        # Validate request
        is_valid, error = self._validate_order_request(request)
        if not is_valid:
            logger.error(f"❌ Order validation failed: {error}")
            return {
                "success": False,
                "error": error,
                "retcode": 10013  # Invalid request
            }
        
        try:
            # Execute order
            if self.mt5.is_bridge_mode:
                result = await self.mt5.mt5.order_send(request)
            else:
                result = self.mt5.mt5.order_send(request)
            
            # Check result
            if result.retcode != 10009:  # 10009 = TRADE_RETCODE_DONE
                logger.error(
                    f"❌ Order failed: {symbol} {action.value} {volume} lots "
                    f"(retcode: {result.retcode})"
                )
                return {
                    "success": False,
                    "error": f"Order rejected (retcode: {result.retcode})",
                    "retcode": result.retcode,
                    "result": result
                }
            
            logger.info(
                f"✅ Order executed: {symbol} {action.value} {volume} lots @ {price} "
                f"(ticket: {result.order})"
            )
            
            return {
                "success": True,
                "ticket": result.order,
                "deal": result.deal,
                "volume": result.volume,
                "price": result.price,
                "retcode": result.retcode
            }
            
        except Exception as e:
            logger.error(f"❌ Order execution exception: {e}")
            return {
                "success": False,
                "error": str(e),
                "retcode": 10013
            }
    
    async def close_position(
        self,
        ticket: int,
        symbol: str,
        volume: float,
        position_type: int
    ) -> Dict[str, Any]:
        """
        Close an open position.
        
        Args:
            ticket: Position ticket
            symbol: Trading symbol
            volume: Position volume
            position_type: 0=BUY, 1=SELL
            
        Returns:
            Result dictionary
        """
        # Get current price
        if self.mt5.is_bridge_mode:
            tick = await self.mt5.mt5.symbol_info_tick(symbol)
        else:
            tick = self.mt5.mt5.symbol_info_tick(symbol)
        
        if tick is None:
            return {"success": False, "error": "Cannot get current price"}
        
        # Determine close action (opposite of position)
        close_action = OrderType.SELL if position_type == 0 else OrderType.BUY
        close_price = tick.bid if position_type == 0 else tick.ask
        
        # Execute close order
        return await self.execute_order(
            symbol=symbol,
            action=close_action,
            volume=volume,
            price=close_price,
            comment=f"Close position {ticket}"
        )
    
    async def modify_position(
        self,
        ticket: int,
        sl: Optional[float] = None,
        tp: Optional[float] = None
    ) -> Dict[str, Any]:
        """
        Modify stop loss and/or take profit of a position.
        
        Args:
            ticket: Position ticket
            sl: New stop loss (None to keep current)
            tp: New take profit (None to keep current)
            
        Returns:
            Result dictionary
        """
        request = {
            "action": 2,  # TRADE_ACTION_SLTP
            "position": ticket,
        }
        
        if sl is not None:
            request["sl"] = sl
        if tp is not None:
            request["tp"] = tp
        
        try:
            if self.mt5.is_bridge_mode:
                result = await self.mt5.mt5.order_send(request)
            else:
                result = self.mt5.mt5.order_send(request)
            
            if result.retcode != 10009:
                logger.error(f"❌ Position modification failed: retcode {result.retcode}")
                return {
                    "success": False,
                    "error": f"Modification rejected (retcode: {result.retcode})",
                    "retcode": result.retcode
                }
            
            logger.info(f"✅ Position modified: {ticket} (SL: {sl}, TP: {tp})")
            return {
                "success": True,
                "ticket": ticket,
                "retcode": result.retcode
            }
            
        except Exception as e:
            logger.error(f"❌ Position modification exception: {e}")
            return {"success": False, "error": str(e)}
