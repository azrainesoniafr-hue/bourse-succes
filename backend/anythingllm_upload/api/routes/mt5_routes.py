"""
MT5-specific routes.
"""
from fastapi import APIRouter, Depends
from config.logging_config import get_logger
from mt5.connection_manager import get_mt5_connection, MT5ConnectionManager

logger = get_logger("mt5_routes")
router = APIRouter(prefix="/mt5", tags=["MT5"])


@router.get("/balance")
async def get_mt5_balance(
    mt5_conn: MT5ConnectionManager = Depends(get_mt5_connection)
):
    """
    Get current MT5 account balance.
    """
    try:
        # Access the global directly to avoid dependency injection issues
        from mt5.connection_manager import _connection_manager
        
        if _connection_manager is None or not _connection_manager.is_connected:
            return {
                "success": False,
                "balance": 0.0,
                "error": "MT5 not connected"
            }
        
        mt5 = _connection_manager.mt5
        if mt5 is None:
            return {
                "success": False,
                "balance": 0.0,
                "error": "MT5 module not available"
            }
        
        # Get account info
        if _connection_manager.is_bridge_mode:
            account_info = await mt5.account_info()
        else:
            account_info = mt5.account_info()
        
        if account_info is None:
            return {
                "success": False,
                "balance": 0.0,
                "error": "Failed to get account info"
            }
        
        return {
            "success": True,
            "balance": float(account_info.balance),
            "equity": float(account_info.equity),
            "margin": float(account_info.margin),
            "free_margin": float(account_info.margin_free),
            "currency": getattr(account_info, 'currency', 'USD')
        }
        
    except Exception as e:
        logger.error(f"Error getting MT5 balance: {e}")
        return {
            "success": False,
            "balance": 0.0,
            "error": str(e)
        }
