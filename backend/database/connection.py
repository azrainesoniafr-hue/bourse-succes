"""
MongoDB connection management with health checks and graceful failure.
"""
from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase
from typing import Optional, Dict, Any
from config.logging_config import get_logger
from config.settings import get_settings

logger = get_logger("database")


class DatabaseManager:
    """Manages MongoDB connection lifecycle."""
    
    def __init__(self):
        self._client: Optional[AsyncIOMotorClient] = None
        self._db: Optional[AsyncIOMotorDatabase] = None
        self._settings = get_settings()
        
    async def connect(self) -> None:
        """Establish database connection with timeout."""
        try:
            self._client = AsyncIOMotorClient(
                self._settings.mongo_url,
                serverSelectionTimeoutMS=2000,
                connectTimeoutMS=2000,
                socketTimeoutMS=2000
            )
            self._db = self._client[self._settings.db_name]
            
            # Test connection
            await self._client.admin.command('ping')
            logger.info(f"[OK] Connected to MongoDB: {self._settings.db_name}")
            
        except Exception as e:
            logger.error(f"[ERROR] MongoDB connection failed: {e}")
            logger.warning("[WARN]  Database operations will be disabled")
            self._client = None
            self._db = None
    
    async def disconnect(self) -> None:
        """Close database connection."""
        if self._client:
            self._client.close()
            logger.info("[DISCONNECT] MongoDB connection closed")
    
    @property
    def db(self) -> Optional[AsyncIOMotorDatabase]:
        """Get database instance (None if not connected)."""
        return self._db
    
    @property
    def is_connected(self) -> bool:
        """Check if database is connected."""
        return self._db is not None
    
    async def health_check(self) -> bool:
        """Perform database health check."""
        if not self.is_connected:
            return False

        try:
            await self._client.admin.command('ping')
            return True
        except Exception as e:
            logger.error(f"Database health check failed: {e}")
            return False

    async def health_status(self) -> Dict[str, Any]:
        """Return structured database health information."""
        healthy = await self.health_check()
        return {
            "connected": healthy,
            "database": self._settings.db_name,
            "degraded": not healthy,
        }


# Global database manager instance
_db_manager: Optional[DatabaseManager] = None


async def get_database() -> Optional[AsyncIOMotorDatabase]:
    """
    FastAPI dependency for database access.
    Returns None if database is unavailable (graceful degradation).
    """
    global _db_manager
    if _db_manager is None:
        _db_manager = DatabaseManager()
        await _db_manager.connect()
    return _db_manager.db


async def initialize_database() -> DatabaseManager:
    """Initialize database manager (called on app startup)."""
    global _db_manager
    _db_manager = DatabaseManager()
    await _db_manager.connect()
    return _db_manager


async def close_database() -> None:
    """Close database connection (called on app shutdown)."""
    global _db_manager
    if _db_manager:
        await _db_manager.disconnect()
