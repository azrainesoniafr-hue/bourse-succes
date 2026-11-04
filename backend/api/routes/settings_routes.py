"""
Settings and configuration routes.
"""
from fastapi import APIRouter, HTTPException, Depends
from typing import Optional, Dict, Any

from config.logging_config import get_logger
from models.api_models import MT5CredentialsRequest
from database.connection import get_database
from database.repositories import SettingsRepository
from mt5.connection_manager import get_mt5_connection, MT5ConnectionManager
from motor.motor_asyncio import AsyncIOMotorDatabase

logger = get_logger("settings_routes")
router = APIRouter(prefix="/settings", tags=["Settings"])


@router.post("/mt5/credentials")
async def set_mt5_credentials(
    request: MT5CredentialsRequest,
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database)
):
    """
    Set MT5 account credentials.
    """
    try:
        # Save to database if available
        if db is not None:
            settings_repo = SettingsRepository(db)
            # The password stays out of the database: nothing reads it back, /mt5/connect receives it directly.
            await settings_repo.set_setting("mt5_credentials", {
                "login": request.login,
                "server": request.server
            })
        
        return {
            "success": True,
            "message": "MT5 login and server saved (password not stored)"
        }
        
    except Exception as e:
        logger.error(f"Error saving credentials: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/mt5/connect")
async def connect_mt5(
    request: MT5CredentialsRequest,
    mt5_conn: MT5ConnectionManager = Depends(get_mt5_connection)
):
    """
    Connect to MT5 with provided credentials.
    """
    try:
        success = await mt5_conn.initialize(
            login=request.login,
            password=request.password,
            server=request.server
        )
        
        if success:
            health = await mt5_conn.health_check()
            return {
                "success": True,
                "message": "MT5 connected successfully",
                "connection_type": mt5_conn.connection_type,
                "health": health
            }
        else:
            raise HTTPException(
                status_code=500,
                detail="Failed to connect to MT5"
            )
            
    except Exception as e:
        logger.error(f"Error connecting to MT5: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/mt5/status")
async def get_mt5_status():
    """
    Get MT5 connection status - accessing global directly.
    """
    # Access the global directly
    from mt5.connection_manager import _connection_manager
    
    if _connection_manager is None:
        return {"error": "Connection manager not initialized"}
    
    mt5_conn = _connection_manager
    health = await mt5_conn.health_check()
    
    # Debug info
    module_info = {
        "module_type": str(type(mt5_conn._mt5_module)),
        "module_name": getattr(mt5_conn._mt5_module, '__name__', 'N/A'),
        "is_connected": mt5_conn._is_connected,
        "is_bridge": mt5_conn._is_bridge_mode,
        "conn_id": id(mt5_conn)
    }
    
    return {
        "success": True,
        "connected": mt5_conn.is_connected,
        "connection_type": mt5_conn.connection_type,
        "health": health,
        "debug": module_info
    }


@router.get("/all")
async def get_all_settings(
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database)
):
    """
    Get all application settings.
    """
    if db is None:
        return {
            "success": False,
            "error": "Database not available",
            "settings": {}
        }
    
    try:
        settings_repo = SettingsRepository(db)
        settings = await settings_repo.get_all_settings()
        
        # Remove sensitive data
        if "mt5_credentials" in settings:
            settings["mt5_credentials"] = {
                "login": settings["mt5_credentials"].get("login", ""),
                "server": settings["mt5_credentials"].get("server", ""),
                "password": "***"  # Masked
            }
        
        return {
            "success": True,
            "settings": settings
        }
        
    except Exception as e:
        logger.error(f"Error getting settings: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/update")
async def update_settings(
    settings: Dict[str, Any],
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database)
):
    """
    Update multiple settings.
    """
    if db is None:
        raise HTTPException(status_code=503, detail="Database not available")
    
    try:
        unknown = sorted(set(settings) - set(_app_settings))
        if unknown:
            raise HTTPException(status_code=400, detail=f"Unknown settings: {unknown}")

        settings_repo = SettingsRepository(db)

        for key, value in settings.items():
            await settings_repo.set_setting(key, value)
        
        return {
            "success": True,
            "message": f"Updated {len(settings)} settings"
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating settings: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ================================================================
# Simple GET/POST /settings  (frontend Settings.jsx uses these)
# ================================================================

# In-memory defaults
_app_settings: Dict[str, Any] = {
    "ftmo_daily_loss_limit": 5.0,
    "ftmo_max_drawdown": 10.0,
    "ftmo_news_filter": True,
    "ftmo_weekend_closing": True,
    "risk_per_trade": 0.5,
    "initial_balance": 10000,
}


@router.get("")
async def get_settings_simple(
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database),
):
    """
    GET /api/settings — return flat settings object that Settings.jsx expects.
    """
    global _app_settings

    if db is not None:
        try:
            doc = await db.user_settings.find_one({"key": "app_settings"})
            if doc and "value" in doc:
                _app_settings = {**_app_settings, **doc["value"]}
        except Exception:
            pass

    return _app_settings


@router.post("")
async def save_settings_simple(
    body: Dict[str, Any],
    db: Optional[AsyncIOMotorDatabase] = Depends(get_database),
):
    """
    POST /api/settings — persist flat settings object.
    """
    global _app_settings
    unknown = sorted(set(body) - set(_app_settings))
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown settings: {unknown}")
    _app_settings = {**_app_settings, **body}

    if db is not None:
        try:
            await db.user_settings.update_one(
                {"key": "app_settings"},
                {"$set": {"key": "app_settings", "value": _app_settings}},
                upsert=True,
            )
        except Exception as e:
            logger.error(f"Error saving app settings: {e}")

    return {"success": True}
