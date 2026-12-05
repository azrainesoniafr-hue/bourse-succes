"""
Unified MT5 connection management supporting both Bridge and Direct modes.
"""
import asyncio
from typing import Optional, Dict, Any, Protocol
from abc import ABC, abstractmethod
from config.logging_config import get_logger
from config.settings import get_settings

logger = get_logger("mt5_connection")


class MT5ConnectionError(RuntimeError):
    """Raised when MT5 cannot be initialized in the requested mode."""


class MT5Interface(Protocol):
    """Protocol defining required MT5 methods."""
    
    def initialize(self) -> bool: ...
    def shutdown(self) -> None: ...
    def login(self, login: int, password: str, server: str) -> bool: ...
    def account_info(self) -> Any: ...
    def positions_get(self, symbol: Optional[str] = None) -> tuple: ...
    def copy_rates_from_pos(self, symbol: str, timeframe: int, start: int, count: int) -> Any: ...
    def order_send(self, request: Dict[str, Any]) -> Any: ...
    def last_error(self) -> tuple: ...


class MT5ConnectionManager:
    """
    Manages MT5 connection lifecycle and provides unified interface.
    Supports both Direct MT5 and Bridge API modes.
    """
    
    def __init__(self):
        self._settings = get_settings()
        self._mt5_module: Optional[MT5Interface] = None
        self._is_bridge_mode: bool = False
        self._is_connected: bool = False
        self._credentials: Optional[Dict[str, str]] = None
    
    async def initialize(
        self,
        login: Optional[str] = None,
        password: Optional[str] = None,
        server: Optional[str] = None,
        force_bridge: bool = False,
        allow_mock: Optional[bool] = None,
        allow_readonly_bridge: Optional[bool] = None,
    ) -> bool:
        """
        Initialize MT5 connection.
        
        Args:
            login: MT5 account login
            password: MT5 account password
            server: MT5 server address
            force_bridge: Force bridge mode even if direct MT5 available
            
        Returns:
            True if connected successfully
        """
        allow_mock = self._settings.allow_mock_mt5 if allow_mock is None else allow_mock
        allow_readonly_bridge = (
            self._settings.allow_readonly_bridge_healthcheck
            if allow_readonly_bridge is None else allow_readonly_bridge
        )

        # Store credentials
        self._credentials = {
            "login": login or self._settings.mt5_login,
            "password": password or self._settings.mt5_password,
            "server": server or self._settings.mt5_server
        }

        # Validate credentials
        if not all(v is not None and v != "" for v in self._credentials.values()):
            if allow_readonly_bridge:
                logger.warning("[WARN]  MT5 credentials not provided — trying bridge health-check")
                if await self._initialize_bridge_readonly():
                    return True
            if allow_mock:
                logger.warning("[WARN]  MT5 credentials unavailable — using explicitly allowed mock mode")
                return await self._initialize_mock()
            raise MT5ConnectionError("MT5 credentials are required and no safe fallback is enabled")
        
        # Try direct MT5 first (if not forced to bridge)
        if not force_bridge and self._settings.use_real_mt5:
            if await self._initialize_direct():
                return True
        
        # Fallback to bridge mode
        if await self._initialize_bridge():
            return True

        # Final fallback to mock mode only if explicitly enabled
        if allow_mock:
            logger.warning("[WARN]  Both direct and bridge connections failed, using explicitly allowed mock mode")
            return await self._initialize_mock()

        raise MT5ConnectionError("Both direct and bridge MT5 connections failed and mock mode is disabled")
    
    async def _initialize_direct(self) -> bool:
        """Initialize direct MT5 connection."""
        try:
            import MetaTrader5 as mt5
            logger.info(f"[DEBUG] Imported MT5 module: {mt5.__name__}")
            
            if not mt5.initialize():
                logger.error(f"MT5 direct initialization failed: {mt5.last_error()}")
                return False
            
            # Login to account
            login_int = int(self._credentials["login"])
            if not mt5.login(
                login_int,
                password=self._credentials["password"],
                server=self._credentials["server"]
            ):
                error = mt5.last_error()
                logger.error(f"MT5 login failed: {error}")
                mt5.shutdown()
                return False
            
            self._mt5_module = mt5
            self._is_bridge_mode = False
            self._is_connected = True
            
            logger.info(f"[DEBUG] Set self._mt5_module to: {self._mt5_module.__name__}, id={id(self._mt5_module)}")
            logger.info(f"[DEBUG] self = {id(self)}, _connection_manager = {id(_connection_manager)}")
            
            # Log account info
            account_info = mt5.account_info()
            if account_info:
                logger.info(f"[OK] MT5 Direct connected: {account_info.name} (Balance: ${account_info.balance})")
            else:
                logger.info("[OK] MT5 Direct connected")
            
            return True
            
        except ImportError:
            logger.debug("MetaTrader5 module not available, cannot use direct mode")
            return False
        except Exception as e:
            logger.error(f"Direct MT5 connection error: {e}")
            return False
    
    async def _adopt_bridge(self, client) -> None:
        """Make `client` the bridge in use and close the one it replaces."""
        from .bridge_client import MT5BridgeClient
        old, self._mt5_module = self._mt5_module, client
        if isinstance(old, MT5BridgeClient) and old is not client:
            await old.disconnect()   # a holder of the old client reopens a session on its next call

    async def _initialize_bridge(self) -> bool:
        """Initialize MT5 Bridge connection."""
        bridge_client = None
        try:
            from .bridge_client import MT5BridgeClient

            bridge_client = MT5BridgeClient(
                base_url=self._settings.bridge_url,
                timeout=self._settings.bridge_timeout
            )

            # Test connection and login
            if not await bridge_client.connect(
                login=self._credentials["login"],
                password=self._credentials["password"],
                server=self._credentials["server"]
            ):
                return False

            await self._adopt_bridge(bridge_client)
            self._is_bridge_mode = True
            self._is_connected = True

            logger.info(f"[OK] MT5 Bridge connected: {self._settings.bridge_url}")
            return True

        except Exception as e:
            logger.error(f"Bridge connection error: {e}")
            return False
        finally:
            # A refused client kept its aiohttp session open: 57 "Unclosed client session" in the logs.
            if bridge_client is not None and self._mt5_module is not bridge_client:
                await bridge_client.disconnect()

    async def _initialize_bridge_readonly(self) -> bool:
        """
        Connect to bridge without credentials using a health-check ping.
        Used when no MT5 login/password are configured but the bridge service
        is already running and connected to MT5 on the host.
        """
        bridge_client = None
        try:
            from .bridge_client import MT5BridgeClient

            bridge_client = MT5BridgeClient(
                base_url=self._settings.bridge_url,
                timeout=self._settings.bridge_timeout
            )

            if await bridge_client.ping():
                bridge_client._connected = True
                await self._adopt_bridge(bridge_client)
                self._is_bridge_mode = True
                self._is_connected = True
                logger.info(
                    f"[OK] MT5 Bridge connected (no-auth health-check): {self._settings.bridge_url}"
                )
                return True

            logger.warning(f"[WARN]  Bridge ping failed: {self._settings.bridge_url}")
            return False

        except Exception as e:
            logger.error(f"Bridge health-check error: {e}")
            return False
        finally:
            if bridge_client is not None and self._mt5_module is not bridge_client:
                await bridge_client.disconnect()

    async def _initialize_mock(self) -> bool:
        """Initialize mock MT5 for testing/backtesting."""
        try:
            import mt5_mock
            
            if not mt5_mock.initialize():
                logger.error("Mock MT5 initialization failed")
                return False
            
            self._mt5_module = mt5_mock
            self._is_bridge_mode = False
            self._is_connected = True
            
            logger.warning(f"[MOCK] MT5 Mock mode initialized - module: {mt5_mock.__name__}, id={id(self)}")
            logger.warning("[OK] MT5 Mock mode initialized (for testing/backtesting)")
            return True
            
        except Exception as e:
            logger.error(f"Mock MT5 initialization error: {e}")
            return False
    
    async def disconnect(self) -> None:
        """Close MT5 connection."""
        if not self._is_connected or not self._mt5_module:
            return
        
        try:
            if self._is_bridge_mode:
                await self._mt5_module.disconnect()
            else:
                self._mt5_module.shutdown()
            
            logger.info("[DISCONNECT] MT5 connection closed")
            
        except Exception as e:
            logger.error(f"Error disconnecting MT5: {e}")
        finally:
            self._mt5_module = None
            self._is_connected = False
    
    @property
    def mt5(self) -> Optional[MT5Interface]:
        """Get MT5 module instance."""
        return self._mt5_module
    
    @property
    def is_connected(self) -> bool:
        """Check if MT5 is connected."""
        return self._is_connected
    
    @property
    def is_bridge_mode(self) -> bool:
        """Check if using bridge mode."""
        return self._is_bridge_mode
    
    @property
    def connection_type(self) -> str:
        """Get connection type string."""
        if not self._is_connected:
            return "DISCONNECTED"
        if self._is_bridge_mode:
            return "BRIDGE"
        
        # Check if it's the mock module
        if self._mt5_module is not None:
            module_name = getattr(self._mt5_module, '__name__', '')
            if 'mock' in module_name.lower():
                return "MOCK"
            if 'MetaTrader5' in module_name or 'mt5' in module_name:
                return "DIRECT"
        
        # Fallback: check for MetaTrader5 module
        try:
            import MetaTrader5
            if self._mt5_module is MetaTrader5 or type(self._mt5_module).__name__ == 'module':
                return "DIRECT"
        except Exception:
            pass
        
        return "DIRECT"  # Default to DIRECT if connected but not bridge/mock
    
    async def health_check(self) -> Dict[str, Any]:
        """
        Perform connection health check.

        Returns:
            Health status dictionary
        """
        if not self._is_connected or not self._mt5_module:
            logger.debug("Health check: Not connected or no module")
            return {
                "connected": False,
                "type": "NONE",
                "error": "Not connected"
            }

        module_name = getattr(self._mt5_module, '__name__', 'unknown')
        logger.debug(f"Health check - Module: {module_name}, Bridge: {self._is_bridge_mode}, Type: {self.connection_type}")

        try:
            if self._is_bridge_mode:
                account_info = await self._mt5_module.account_info()
            else:
                account_info = self._mt5_module.account_info()

            if account_info is None:
                logger.warning("Health check: Account info is None")
                return {
                    "connected": False,
                    "type": self.connection_type,
                    "error": "Account info unavailable"
                }

            account_login = getattr(account_info, 'login', None)
            if account_login in (None, 'N/A'):
                account_login = getattr(account_info, 'account', None)

            account_balance = getattr(account_info, 'balance', None)
            account_equity = getattr(account_info, 'equity', None)
            account_margin = getattr(account_info, 'margin', None)
            account_free_margin = getattr(account_info, 'margin_free', None)
            account_currency = getattr(account_info, 'currency', None)
            account_server = getattr(account_info, 'server', None) or (self._credentials or {}).get("server")

            logger.debug(
                "Health check OK - Account: %s, Balance: %s, Server: %s",
                account_login,
                account_balance,
                account_server,
            )

            return {
                "connected": True,
                "type": self.connection_type,
                "account": account_login,
                "balance": account_balance,
                "equity": account_equity,
                "margin": account_margin,
                "free_margin": account_free_margin,
                "currency": account_currency,
                "server": account_server,
            }

        except Exception as e:
            logger.error(f"Health check failed: {e}")
            return {
                "connected": False,
                "type": self.connection_type,
                "error": str(e)
            }


# Global connection manager instance
_connection_manager: Optional[MT5ConnectionManager] = None
_connection_lock = asyncio.Lock()


async def get_mt5_connection() -> MT5ConnectionManager:
    """
    Get global MT5 connection manager instance.
    Returns the instance initialized at startup.
    """
    global _connection_manager

    async with _connection_lock:
        logger.debug(f"get_mt5_connection called - _connection_manager is None: {_connection_manager is None}")

        if _connection_manager is None:
            # This should only happen if called before app startup
            logger.warning("get_mt5_connection called before initialization — creating fallback instance")
            _connection_manager = MT5ConnectionManager()
            # Don't auto-initialize - this is an error state
        else:
            module_name = getattr(_connection_manager._mt5_module, '__name__', 'unknown')
            logger.debug(f"Returning existing connection — connected: {_connection_manager._is_connected}, module: {module_name}")

        return _connection_manager


async def initialize_mt5_connection(**kwargs) -> MT5ConnectionManager:
    """
    Initialize MT5 connection with custom parameters.
    Used during app startup.
    """
    global _connection_manager
    if _connection_manager is not None:
        try:
            await _connection_manager.disconnect()
        except Exception:
            pass
    _connection_manager = MT5ConnectionManager()
    await _connection_manager.initialize(**kwargs)
    return _connection_manager


async def close_mt5_connection() -> None:
    """Close global MT5 connection."""
    global _connection_manager
    if _connection_manager:
        await _connection_manager.disconnect()
        _connection_manager = None
