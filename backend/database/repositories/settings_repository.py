"""
Repository for persistent settings storage.
"""
from typing import Optional, Dict, Any
from motor.motor_asyncio import AsyncIOMotorDatabase
from config.logging_config import get_logger

logger = get_logger("settings_repository")


class SettingsRepository:
    """Handles application settings persistence."""
    
    def __init__(self, db: AsyncIOMotorDatabase):
        self.collection = db.settings
    
    async def get_setting(self, key: str) -> Optional[Any]:
        """
        Retrieve a setting by key.
        
        Args:
            key: Setting key
            
        Returns:
            Setting value or None if not found
        """
        try:
            doc = await self.collection.find_one({"key": key})
            return doc.get("value") if doc else None
        except Exception as e:
            logger.error(f"Error retrieving setting '{key}': {e}")
            return None
    
    async def set_setting(self, key: str, value: Any) -> bool:
        """
        Save or update a setting.
        
        Args:
            key: Setting key
            value: Setting value (must be JSON-serializable)
            
        Returns:
            True if saved successfully
        """
        try:
            await self.collection.update_one(
                {"key": key},
                {"$set": {"key": key, "value": value}},
                upsert=True
            )
            logger.info(f"⚙️  Setting updated: {key}")
            return True
        except Exception as e:
            logger.error(f"Error saving setting '{key}': {e}")
            return False
    
    async def get_all_settings(self) -> Dict[str, Any]:
        """
        Retrieve all settings.
        
        Returns:
            Dictionary of all settings
        """
        try:
            cursor = self.collection.find({})
            docs = await cursor.to_list(length=None)
            return {doc["key"]: doc["value"] for doc in docs}
        except Exception as e:
            logger.error(f"Error retrieving all settings: {e}")
            return {}
    
    async def delete_setting(self, key: str) -> bool:
        """
        Delete a setting.
        
        Args:
            key: Setting key to delete
            
        Returns:
            True if deleted successfully
        """
        try:
            result = await self.collection.delete_one({"key": key})
            if result.deleted_count > 0:
                logger.info(f"🗑️  Setting deleted: {key}")
                return True
            return False
        except Exception as e:
            logger.error(f"Error deleting setting '{key}': {e}")
            return False
