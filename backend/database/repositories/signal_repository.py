"""
Repository for signal log operations.
Implements upsert logic to prevent duplicate signals.
"""
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any
from motor.motor_asyncio import AsyncIOMotorDatabase
from config.logging_config import get_logger

logger = get_logger("signal_repository")


class SignalRepository:
    """Handles signal log persistence with duplicate prevention."""
    
    def __init__(self, db: AsyncIOMotorDatabase):
        self.collection = db.signal_logs
    
    async def save_signal(self, signal_data: Dict[str, Any]) -> bool:
        """
        Save signal log with upsert to prevent duplicates.
        
        Creates unique key based on:
        - Timestamp (rounded to minute)
        - Symbol
        - Signal type (BUY/SELL)
        - Strategy name
        - Timeframe
        
        Args:
            signal_data: Dictionary containing signal information
            
        Returns:
            True if saved successfully, False otherwise
        """
        try:
            # Parse and round timestamp to nearest minute
            timestamp_str = signal_data.get("timestamp", datetime.now(timezone.utc).isoformat())
            timestamp_obj = datetime.fromisoformat(timestamp_str.replace('Z', '+00:00'))
            timestamp_minute = timestamp_obj.replace(second=0, microsecond=0).isoformat()
            
            # Create unique key for deduplication
            unique_key = {
                "timestamp_minute": timestamp_minute,
                "symbol": signal_data["symbol"],
                "signal": signal_data["signal"],
                "strategy_name": signal_data["strategy_name"],
                "timeframe": signal_data.get("timeframe", "M15")
            }
            
            # Prepare document with unique key fields included
            update_doc = {**signal_data, "timestamp_minute": timestamp_minute}
            
            # Upsert: update if exists, insert if doesn't
            result = await self.collection.update_one(
                unique_key,
                {"$set": update_doc},
                upsert=True
            )
            
            if result.matched_count > 0:
                logger.debug(
                    f"📝 Updated existing signal: {signal_data.get('symbol')} "
                    f"{signal_data.get('signal')}"
                )
            else:
                execution_status = (
                    "✅ EXECUTED" if signal_data.get('signal_executed') 
                    else "❌ NOT EXECUTED"
                )
                logger.info(
                    f"📝 New signal saved: {signal_data.get('symbol')} "
                    f"{signal_data.get('signal')} - {execution_status}"
                )
            
            return True
            
        except Exception as e:
            logger.error(f"Error saving signal log: {e}")
            return False
    
    async def get_recent_signals(
        self, 
        symbol: Optional[str] = None,
        limit: int = 100
    ) -> List[Dict[str, Any]]:
        """
        Retrieve recent signals, optionally filtered by symbol.
        
        Args:
            symbol: Optional symbol filter
            limit: Maximum number of signals to return
            
        Returns:
            List of signal dictionaries
        """
        try:
            query = {"symbol": symbol} if symbol else {}
            cursor = self.collection.find(query).sort("timestamp", -1).limit(limit)
            signals = await cursor.to_list(length=limit)
            
            # Remove MongoDB _id field
            for signal in signals:
                signal.pop("_id", None)
            
            return signals
            
        except Exception as e:
            logger.error(f"Error retrieving signals: {e}")
            return []
    
    async def get_signal_statistics(
        self,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None
    ) -> Dict[str, Any]:
        """
        Get aggregated signal statistics.
        
        Args:
            start_date: Optional start date for filtering
            end_date: Optional end date for filtering
            
        Returns:
            Dictionary with statistics (total, executed, by signal type, etc.)
        """
        try:
            # Build date filter
            date_filter = {}
            if start_date or end_date:
                date_filter["timestamp"] = {}
                if start_date:
                    date_filter["timestamp"]["$gte"] = start_date.isoformat()
                if end_date:
                    date_filter["timestamp"]["$lte"] = end_date.isoformat()
            
            # Aggregate statistics
            pipeline = [
                {"$match": date_filter} if date_filter else {"$match": {}},
                {"$group": {
                    "_id": "$signal",
                    "count": {"$sum": 1},
                    "executed": {
                        "$sum": {"$cond": ["$signal_executed", 1, 0]}
                    }
                }}
            ]
            
            cursor = self.collection.aggregate(pipeline)
            results = await cursor.to_list(length=None)
            
            # Format results
            stats = {
                "total": 0,
                "executed": 0,
                "by_signal": {}
            }
            
            for item in results:
                signal_type = item["_id"]
                count = item["count"]
                executed = item["executed"]
                
                stats["total"] += count
                stats["executed"] += executed
                stats["by_signal"][signal_type] = {
                    "count": count,
                    "executed": executed,
                    "execution_rate": (executed / count * 100) if count > 0 else 0
                }
            
            return stats
            
        except Exception as e:
            logger.error(f"Error calculating signal statistics: {e}")
            return {"total": 0, "executed": 0, "by_signal": {}}
