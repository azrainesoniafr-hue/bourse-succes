"""
Repository for executed trade history.
"""
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Dict, Any
from motor.motor_asyncio import AsyncIOMotorDatabase
from config.logging_config import get_logger

logger = get_logger("trade_repository")


class TradeRepository:
    """Handles executed trade persistence and retrieval."""
    
    def __init__(self, db: AsyncIOMotorDatabase):
        self.collection = db.executed_trades
    
    async def save_trade(self, trade_data: Dict[str, Any]) -> Optional[str]:
        """
        Save executed trade to database.
        
        Args:
            trade_data: Dictionary containing trade information
            
        Returns:
            Trade ID if saved successfully, None otherwise
        """
        try:
            # Ensure timestamp is set
            if "timestamp" not in trade_data:
                trade_data["timestamp"] = datetime.now(timezone.utc).isoformat()
            
            result = await self.collection.insert_one(trade_data)
            logger.info(
                f"💾 Trade saved: {trade_data.get('symbol')} "
                f"{trade_data.get('action')} @ {trade_data.get('price')}"
            )
            return str(result.inserted_id)
            
        except Exception as e:
            logger.error(f"Error saving trade: {e}")
            return None
    
    async def get_trades(
        self,
        symbol: Optional[str] = None,
        strategy: Optional[str] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        limit: int = 100
    ) -> List[Dict[str, Any]]:
        """
        Retrieve trades with optional filters.
        
        Args:
            symbol: Filter by symbol
            strategy: Filter by strategy name
            start_date: Filter trades after this date
            end_date: Filter trades before this date
            limit: Maximum number of trades to return
            
        Returns:
            List of trade dictionaries
        """
        try:
            # Build query
            query = {}
            if symbol:
                query["symbol"] = symbol
            if strategy:
                query["strategy"] = strategy
            
            # Date range filter
            if start_date or end_date:
                query["timestamp"] = {}
                if start_date:
                    query["timestamp"]["$gte"] = start_date.isoformat()
                if end_date:
                    query["timestamp"]["$lte"] = end_date.isoformat()
            
            cursor = self.collection.find(query).sort("timestamp", -1).limit(limit)
            trades = await cursor.to_list(length=limit)
            
            # Remove MongoDB _id
            for trade in trades:
                trade.pop("_id", None)
            
            return trades
            
        except Exception as e:
            logger.error(f"Error retrieving trades: {e}")
            return []
    
    async def get_trade_statistics(
        self,
        symbol: Optional[str] = None,
        strategy: Optional[str] = None,
        days: int = 30
    ) -> Dict[str, Any]:
        """
        Calculate trade statistics for recent period.
        
        Args:
            symbol: Optional symbol filter
            strategy: Optional strategy filter
            days: Number of days to analyze
            
        Returns:
            Dictionary with statistics
        """
        try:
            # Calculate date threshold
            cutoff_date = datetime.now(timezone.utc) - timedelta(days=days)
            
            # Build query
            query = {"timestamp": {"$gte": cutoff_date.isoformat()}}
            if symbol:
                query["symbol"] = symbol
            if strategy:
                query["strategy"] = strategy
            
            # Fetch trades
            cursor = self.collection.find(query)
            trades = await cursor.to_list(length=None)
            
            if not trades:
                return {
                    "total_trades": 0,
                    "winning_trades": 0,
                    "losing_trades": 0,
                    "win_rate": 0.0,
                    "total_pnl": 0.0,
                    "avg_pnl": 0.0
                }
            
            # Calculate statistics
            total_trades = len(trades)
            winning_trades = [t for t in trades if t.get("pnl", 0) > 0]
            losing_trades = [t for t in trades if t.get("pnl", 0) < 0]
            
            total_pnl = sum(t.get("pnl", 0) for t in trades)
            avg_pnl = total_pnl / total_trades if total_trades > 0 else 0.0
            win_rate = (len(winning_trades) / total_trades * 100) if total_trades > 0 else 0.0
            
            return {
                "total_trades": total_trades,
                "winning_trades": len(winning_trades),
                "losing_trades": len(losing_trades),
                "win_rate": round(win_rate, 2),
                "total_pnl": round(total_pnl, 2),
                "avg_pnl": round(avg_pnl, 2),
                "period_days": days
            }
            
        except Exception as e:
            logger.error(f"Error calculating trade statistics: {e}")
            return {"error": str(e)}
