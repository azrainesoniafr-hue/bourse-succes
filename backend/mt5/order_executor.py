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
        self.armed = False  # set by the live engine when Start is pressed on a demo account

    def _dry_run_block(self, what: str) -> Optional[Dict[str, Any]]:
        """Result to return instead of touching MT5 when DRY_RUN is on, else None."""
        if not self._settings.dry_run or self.armed:
            return None
        logger.warning(f"🧪 DRY_RUN: not sent to MT5 — {what}")
        return {
            "success": False,
            "dry_run": True,
            "error": f"DRY_RUN=true: not sent to MT5 ({what})",
            "retcode": 10017,  # TRADE_RETCODE_TRADE_DISABLED
        }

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

        # A new entry must carry a stop on the protective side of the price.
        if "position" not in request:
            sl, tp, price = request.get("sl", 0), request.get("tp", 0), request["price"]
            is_buy = request["type"] == OrderAction.BUY.value
            if sl <= 0:
                return False, "New entry without stop loss refused"
            if (is_buy and sl >= price) or (not is_buy and sl <= price):
                return False, f"Stop loss {sl} on the wrong side of price {price}"
            if tp > 0 and ((is_buy and tp <= price) or (not is_buy and tp >= price)):
                return False, f"Take profit {tp} on the wrong side of price {price}"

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

        # Never bump a refused size (0) up to the minimum lot: that would bypass the risk cap.
        if not volume or volume <= 0:
            return {"success": False, "error": f"Invalid volume: {volume}", "retcode": 10014}
        volume = round(max(0.01, volume), 2)

        request = {
            "action": 1,  # TRADE_ACTION_DEAL (market order)
            "symbol": symbol,
            "volume": volume,
            "type": order_action,
            "price": price,
            "sl": sl or 0.0,
            "tp": tp or 0.0,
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

        blocked = self._dry_run_block(f"{action.value} {volume} {symbol} @ {price} SL={sl} TP={tp}")
        if blocked:
            return blocked

        try:
            # Execute order
            if self.mt5.is_bridge_mode:
                result = await self.mt5.mt5.order_send(request)
            else:
                result = self.mt5.mt5.order_send(request)
            
            # Check result
            # 10009 = DONE, 10010 = DONE_PARTIAL: a partial fill is an open position (its volume is result.volume)
            if result.retcode not in (10009, 10010):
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
        blocked = self._dry_run_block(f"close position {ticket} {symbol}")
        if blocked:
            return blocked

        # Target the ticket explicitly: an opposite market order without it opens a
        # hedge instead of closing on a hedging account (FTMO).
        if self.mt5.is_bridge_mode:
            return await self.mt5.mt5.close_position(ticket)

        tick = self.mt5.mt5.symbol_info_tick(symbol)
        if tick is None:
            return {"success": False, "error": "Cannot get current price"}

        result = self.mt5.mt5.order_send({
            "action": 1,  # TRADE_ACTION_DEAL
            "position": ticket,
            "symbol": symbol,
            "volume": volume,
            "type": OrderAction.SELL.value if position_type == 0 else OrderAction.BUY.value,
            "price": tick.bid if position_type == 0 else tick.ask,
            "deviation": 10,
            "comment": f"Close position {ticket}",
        })
        if result is None or result.retcode != 10009:
            return {"success": False, "error": f"Close rejected: {getattr(result, 'retcode', None)}"}
        return {"success": True, "ticket": ticket, "retcode": result.retcode}
    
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
        blocked = self._dry_run_block(f"modify position {ticket} SL={sl} TP={tp}")
        if blocked:
            return blocked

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
