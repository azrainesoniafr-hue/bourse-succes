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
    Auto-reconnects if not connected (tries bridge → direct → mock).
    Returns connection status so the frontend knows if data is real MT5 or fallback.
    """
    try:
        # Try to reconnect if not currently connected
        if not mt5_conn._is_connected:
            logger.info("[MT5/balance] Not connected, attempting reconnect...")
            try:
                await mt5_conn.initialize(
                    login=mt5_conn._credentials.get("login") if mt5_conn._credentials else None,
                    password=mt5_conn._credentials.get("password") if mt5_conn._credentials else None,
                    server=mt5_conn._credentials.get("server") if mt5_conn._credentials else None,
                    force_bridge=True,
                )
            except Exception as reconn_err:
                logger.warning(f"[MT5/balance] Reconnect failed: {reconn_err}")

        health = await mt5_conn.health_check()

        balance     = health.get("balance")
        equity      = health.get("equity")
        margin      = health.get("margin")
        free_margin = health.get("free_margin")
        currency    = health.get("currency") or "USD"
        conn_type   = health.get("type", "NONE")
        is_mock     = conn_type in ("MOCK", "NONE", None) or not health.get("connected")
        is_connected = bool(health.get("connected"))

        if not is_connected or balance is None:
            # Try a direct test to the bridge
            try:
                import aiohttp
                from config.settings import get_settings
                settings = get_settings()
                bridge_url = settings.bridge_url
                async with aiohttp.ClientSession() as session:
                    async with session.get(
                        f"{bridge_url}/mt5/account",
                        timeout=aiohttp.ClientTimeout(total=5)
                    ) as resp:
                        raw = await resp.json()
                        if raw.get("balance") is not None:
                            balance = float(raw["balance"])
                            equity = float(raw.get("equity", balance))
                            is_mock = False
                            is_connected = True
                            logger.info(f"[MT5/balance] Bridge responded directly: balance={balance}")
            except Exception as bridge_test_err:
                logger.debug(f"[MT5/balance] Bridge direct test: {bridge_test_err}")

        if not is_connected or balance is None:
            return {
                "success":        False,
                "balance":        0.0,
                "equity":         0.0,
                "margin":         0.0,
                "free_margin":    0.0,
                "currency":       "USD",
                "connected":      False,
                "connection_type": conn_type,
                "error":          health.get("error") or "MT5 not connected",
                "is_mock":        True,
                "hint":           "Make sure MT5 Terminal is running and logged in to the correct account",
            }

        return {
            "success":         True,
            "balance":         float(balance) if balance is not None else 0.0,
            "equity":          float(equity) if equity is not None else 0.0,
            "margin":          float(margin) if margin is not None else 0.0,
            "free_margin":     float(free_margin) if free_margin is not None else 0.0,
            "currency":        currency,
            "connected":       is_connected,
            "connection_type": conn_type,
            "server":          health.get("server"),
            "is_mock":         is_mock,
        }

    except Exception as e:
        logger.error(f"Error getting MT5 balance: {e}")
        return {
            "success":  False,
            "balance":  0.0,
            "equity":   0.0,
            "error":   str(e),
            "connected": False,
            "is_mock": True,
        }


@router.get("/status")
async def get_mt5_status(
    mt5_conn: MT5ConnectionManager = Depends(get_mt5_connection)
):
    """Quick MT5 connection status check (no reconnect)."""
    try:
        health = await mt5_conn.health_check()
        return {
            "connected":       health.get("connected", False),
            "connection_type": health.get("type", "NONE"),
            "account":         health.get("account"),
            "server":         health.get("server"),
            "error":           health.get("error"),
        }
    except Exception as e:
        return {"connected": False, "error": str(e)}
