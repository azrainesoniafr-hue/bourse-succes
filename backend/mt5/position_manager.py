"""
Position monitoring and synchronization.
"""
from typing import List, Dict, Any, Optional
from datetime import datetime, timezone
from config.logging_config import get_logger

logger = get_logger("position_manager")


class PositionsUnavailableError(RuntimeError):
    """Open positions could not be read: an empty list would wrongly mean 'no exposure'."""


class PositionsUnavailableError(RuntimeError):
    """Open positions could not be read: an empty list would wrongly mean 'no exposure'."""


class PositionsUnavailableError(RuntimeError):
    """Open positions could not be read: an empty list would wrongly mean 'no exposure'."""


class PositionManager:
    """
    Manages position synchronization and monitoring.
    """
    
    def __init__(self, mt5_connection):
        self.mt5 = mt5_connection
        self._cached_positions: List[Dict[str, Any]] = []
        self._last_sync: Optional[datetime] = None
    
    async def get_open_positions(
        self, 
        symbol: Optional[str] = None,
        force_refresh: bool = False,
        strict: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        Get open positions, optionally filtered by symbol.
        
        Args:
            symbol: Filter by symbol (None for all)
            force_refresh: Force refresh from MT5 (bypass cache)
            strict: Raise PositionsUnavailableError on failure instead of returning []
                    (required by any decision that opens risk or infers a close)
            strict: Raise PositionsUnavailableError on failure instead of returning []
                    (required by any decision that opens risk or infers a close)
            strict: Raise PositionsUnavailableError on failure instead of returning []
                    (required by any decision that opens risk or infers a close)
            
        Returns:
            List of position dictionaries
        """
        if not self.mt5.is_connected:
            logger.warning("Cannot get positions: MT5 not connected")
            if strict:
                raise PositionsUnavailableError("MT5 not connected")
            return []
        
        try:
            # Get positions from MT5
            if self.mt5.is_bridge_mode:
                positions_tuple = await self.mt5.mt5.positions_get(symbol)
            else:
                positions_tuple = self.mt5.mt5.positions_get(symbol=symbol)
            
            if positions_tuple is None:
                logger.warning("Failed to retrieve positions from MT5")
                if strict:
                    raise PositionsUnavailableError("MT5 returned no position data")
                return []
            
            # Convert to list of dictionaries
            positions = []
            for pos in positions_tuple:
                positions.append({
                    'ticket': getattr(pos, 'ticket', 0),
                    'symbol': getattr(pos, 'symbol', ''),
                    'type': getattr(pos, 'type', 0),
                    'volume': getattr(pos, 'volume', 0.0),
                    'price_open': getattr(pos, 'price_open', 0.0),
                    'price_current': getattr(pos, 'price_current', 0.0),
                    'sl': getattr(pos, 'sl', 0.0),
                    'tp': getattr(pos, 'tp', 0.0),
                    'profit': getattr(pos, 'profit', 0.0),
                    'swap': getattr(pos, 'swap', 0.0),
                    'time': getattr(pos, 'time', 0),
                    'magic': getattr(pos, 'magic', 0),
                    'comment': getattr(pos, 'comment', '')
                })
            
            # Update cache
            self._cached_positions = positions
            self._last_sync = datetime.now(timezone.utc)
            
            return positions
            
        except Exception as e:
            logger.error(f"Error getting positions: {e}")
            if strict:
                raise PositionsUnavailableError(str(e)) from e
            return []
    
    async def get_position_by_ticket(self, ticket: int) -> Optional[Dict[str, Any]]:
        """
        Get a specific position by ticket number.
        
        Args:
            ticket: Position ticket
            
        Returns:
            Position dictionary or None
        """
        positions = await self.get_open_positions()
        for pos in positions:
            if pos['ticket'] == ticket:
                return pos
        return None
    
    async def calculate_total_exposure(self, symbol: Optional[str] = None) -> Dict[str, Any]:
        """
        Calculate total exposure for all or specific symbol.
        
        Args:
            symbol: Optional symbol filter
            
        Returns:
            Exposure statistics
        """
        positions = await self.get_open_positions(symbol=symbol)
        
        total_volume = sum(p['volume'] for p in positions)
        total_profit = sum(p['profit'] for p in positions)
        
        buy_volume = sum(p['volume'] for p in positions if p['type'] == 0)
        sell_volume = sum(p['volume'] for p in positions if p['type'] == 1)
        
        return {
            "total_positions": len(positions),
            "total_volume": round(total_volume, 2),
            "total_profit": round(total_profit, 2),
            "buy_volume": round(buy_volume, 2),
            "sell_volume": round(sell_volume, 2),
            "net_volume": round(buy_volume - sell_volume, 2),
            "last_sync": self._last_sync.isoformat() if self._last_sync else None
        }
    
    def get_cached_positions(self) -> List[Dict[str, Any]]:
        """
        Get cached positions without MT5 query.
        Useful for quick correlation checks.
        """
        return self._cached_positions.copy()
