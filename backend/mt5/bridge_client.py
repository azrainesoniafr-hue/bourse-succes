"""
MT5 Bridge API client wrapper.
Provides MT5-like interface for bridge HTTP API.
"""
import asyncio
import aiohttp
from typing import Optional, Dict, Any, List
from config.logging_config import get_logger
from config.settings import get_settings

logger = get_logger("mt5_bridge")


class MT5BridgeClient:
    """
    Wraps MT5 Bridge HTTP API with MT5-compatible interface.
    """
    
    def __init__(self, base_url: Optional[str] = None, timeout: Optional[int] = None):
        settings = get_settings()
        resolved_base_url = (base_url or settings.bridge_url).rstrip('/')
        resolved_timeout = timeout if timeout is not None else settings.bridge_timeout
        self.base_url = resolved_base_url
        self.timeout = aiohttp.ClientTimeout(total=resolved_timeout)
        self._session: Optional[aiohttp.ClientSession] = None
        self._connected: bool = False
        self._session_lock = asyncio.Lock()
    
    # Idle connections are kept 3 s, under the 5 s after which the bridge (uvicorn) closes them: a connection the
    # bridge already closed gave "Can not write request body" (120 on 2026-11-18). A new connection per request
    # instead made Docker's link to the host stall 20-60 s (about 3 000 timeouts a day, 2026-11-19..22), while
    # the bridge itself answered Windows in milliseconds.
    KEEPALIVE_S = 3
    # Sent again once if the connection broke before any answer. Never an order: it could be executed twice.
    _NOT_RESENT = ("/mt5/order_send", "/mt5/trade", "/mt5/close_position", "/mt5/modify_position")

    async def _get_session(self) -> aiohttp.ClientSession:
        """Get or create aiohttp session."""
        async with self._session_lock:
            if self._session is None or self._session.closed:
                self._session = aiohttp.ClientSession(
                    timeout=self.timeout, connector=aiohttp.TCPConnector(keepalive_timeout=self.KEEPALIVE_S))
        return self._session

    async def _post(self, endpoint: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """Make POST request to bridge API."""
        sym = data.get("symbol", "?")
        attempts = 1 if endpoint in self._NOT_RESENT else 2
        for attempt in range(attempts):
            try:
                session = await self._get_session()
                url = f"{self.base_url}/{endpoint.lstrip('/')}"

                async with session.post(url, json=data) as response:
                    if response.status != 200:
                        detail = f"HTTP {response.status}"
                        try:
                            err_body = await response.json()
                            detail = err_body.get("detail", detail)
                        except Exception:
                            pass
                        logger.error(f"Bridge API error: {detail} (endpoint={endpoint}, symbol={sym})")
                        return {"success": False, "error": detail}

                    return await response.json()

            except (aiohttp.ServerDisconnectedError, aiohttp.ClientOSError) as e:
                if attempt + 1 < attempts:   # a connection closed under us: the request never got an answer
                    continue
                logger.error(f"Bridge connection error ({sym}, {endpoint}): {type(e).__name__} {e}")
                return {"success": False, "error": str(e) or type(e).__name__}
            except aiohttp.ClientError as e:
                logger.error(f"Bridge connection error ({sym}, {endpoint}): {type(e).__name__} {e}")
                return {"success": False, "error": str(e) or type(e).__name__}
            except Exception as e:   # a timeout has an empty message: the type says what failed
                logger.error(f"Unexpected bridge error ({sym}, {endpoint}): {type(e).__name__} {e}")
                return {"success": False, "error": str(e) or type(e).__name__}
        return {"success": False, "error": "unreachable"}

    async def connect(self, login: str, password: str, server: str) -> bool:
        """
        Connect and login to MT5 via bridge.
        
        Args:
            login: MT5 account login
            password: MT5 account password
            server: MT5 server
            
        Returns:
            True if connected successfully
        """
        logger.info("[BRIDGE] Connecting to MT5 server...")
        
        result = await self._post('/mt5/connect', {
            "account": int(login),
            "password": password,
            "server": server
        })
        
        logger.info("[BRIDGE] Bridge connection result: success=%s", result.get("success"))
        
        self._connected = result.get("success", False)
        
        if self._connected:
            logger.info(f"✅ Bridge connected: {login}@{server}")
        else:
            error_msg = result.get('error', 'Unknown error')
            logger.error(f"❌ Bridge connection failed: {error_msg}")
        
        return self._connected
    
    async def ping(self) -> bool:
        """
        Check if bridge is alive and MT5 is connected — no credentials needed.
        Used for health-check-only connections when no login/password are configured.
        """
        try:
            session = await self._get_session()
            url = f"{self.base_url}/health"
            async with session.get(url) as response:
                if response.status == 200:
                    data = await response.json()
                    return data.get("status") == "healthy" and data.get("mt5_connected", False)
                return False
        except Exception:
            return False

    async def disconnect(self) -> None:
        """Close bridge connection."""
        if self._session and not self._session.closed:
            await self._session.close()
        self._session = None
        self._connected = False
    
    # MT5-compatible methods
    
    async def account_info(self) -> Optional[Any]:
        """Get account information."""
        result = await self._post('/account_info', {})
        if result.get("success"):
            # Return a simple object with attributes
            class AccountInfo:
                def __init__(self, data):
                    for key, value in data.items():
                        setattr(self, key, value)
            return AccountInfo(result.get("account", {}))
        return None
    
    async def symbol_info(self, symbol: str) -> Optional[Any]:
        """Get symbol information (tick_value, tick_size, contract_size, etc.)."""
        result = await self._post('/mt5/symbol_info', {"symbol": symbol})
        if result.get("success"):
            class SymbolInfo:
                def __init__(self, data):
                    for key, value in data.items():
                        setattr(self, key, value)
            return SymbolInfo(result)
        return None

    async def symbol_info_tick(self, symbol: str) -> Optional[Any]:
        """Get current tick for symbol."""
        result = await self._post('/mt5/symbol_info', {"symbol": symbol})
        if result.get("success"):
            class Tick:
                def __init__(self, data):
                    self.bid = data.get("bid", 0)
                    self.ask = data.get("ask", 0)
            return Tick(result)
        return None

    async def positions_get(self, symbol: Optional[str] = None) -> Optional[tuple]:
        """Get open positions. None on failure (like MT5): callers must not read it as 'no position'."""
        result = await self._post('/get_positions', {"symbol": symbol or ""})
        if result.get("success"):
            positions = result.get("positions", [])
            if symbol:  # the bridge route returns every position, whatever the symbol asked
                positions = [p for p in positions if p.get("symbol") == symbol]
            # Convert to tuple of position-like objects
            class Position:
                def __init__(self, data):
                    for key, value in data.items():
                        setattr(self, key, value)
            return tuple(Position(p) for p in positions)
        return None

    async def set_arming(self, armed: bool) -> Dict[str, Any]:
        """Ask the bridge to allow orders (demo accounts only) or forbid them."""
        return await self._post('/mt5/arming', {"armed": armed})

    async def close_position(self, ticket: int) -> Dict[str, Any]:
        """Close a position by ticket."""
        return await self._post('/mt5/close_position', {"ticket": ticket})

    async def copy_rates_from_pos(
        self, 
        symbol: str, 
        timeframe: int, 
        start: int, 
        count: int
    ) -> Optional[List[Dict[str, Any]]]:
        """Get historical rates."""
        result = await self._post('/mt5/copy_rates_from_pos', {
            "symbol": symbol,
            "timeframe": timeframe,
            "start_pos": start,
            "count": count
        })
        if result.get("success"):
            return result.get("rates", [])
        return None
    
    async def order_send(self, request: Dict[str, Any]) -> Any:
        """Send trading order.
        
        Translates the MT5-style request dict (with numeric 'type' field)
        into the bridge's expected format (with string 'order_type' field).
        """
        # ── Translate request to bridge format ───────────────────────
        # The bridge expects MT5OrderRequest Pydantic model:
        #   symbol, order_type (str "BUY"/"SELL"), volume, price, sl, tp,
        #   deviation, magic, comment
        # But order_executor sends MT5-native format:
        #   action (int), type (int 0=BUY 1=SELL), type_filling, type_time, etc.
        
        type_val = request.get("type", 0)
        # SL/TP modification: must not fall through to a market order (type defaults to BUY).
        if request.get("action") == 2:
            result = await self._post('/mt5/modify_position', {
                "ticket": request.get("position"),
                "sl": request.get("sl", 0.0),
                "tp": request.get("tp", 0.0),
            })
            class ModifyResult:
                def __init__(self, data):
                    self.retcode = data.get("retcode", 10009 if data.get("success") else 10013)
                    self.comment = data.get("error", "")
            return ModifyResult(result)

        # Map numeric type to string: 0=BUY, 1=SELL
        if "order_type" in request:
            order_type_str = request["order_type"]
        elif type_val == 0:
            order_type_str = "BUY"
        elif type_val == 1:
            order_type_str = "SELL"
        else:
            logger.error("[BRIDGE] Unknown order type: %s", type_val)
            class OrderResult:
                def __init__(self, success, message):
                    self.success = success
                    self.message = message
                    self.retcode = 10013
                    self.deal = 0
                    self.order = 0
                    self.volume = 0.0
                    self.price = 0.0
                    self.comment = message
                    self.request_id = 0
                    self.retcode_external = 0
            return OrderResult(False, f"Unknown order type: {type_val}")
        
        bridge_request = {
            "symbol": request.get("symbol", ""),
            "order_type": order_type_str,
            "volume": request.get("volume", 0.01),
            "price": request.get("price", 0),
            "deviation": request.get("deviation", 10),
            "magic": request.get("magic", 1234),
            "comment": request.get("comment", "Trading Bot"),
        }
        
        # Only include SL/TP if they are non-zero
        sl_val = request.get("sl", 0)
        tp_val = request.get("tp", 0)
        if sl_val and sl_val > 0:
            bridge_request["sl"] = sl_val
        if tp_val and tp_val > 0:
            bridge_request["tp"] = tp_val
        
        logger.info(f"[BRIDGE] Sending order: {bridge_request}")
        
        result = await self._post('/mt5/order_send', bridge_request)
        
        # Return result object similar to MT5
        class OrderResult:
            def __init__(self, data):
                self.retcode = data.get("retcode", 10013)  # 10013 = invalid request
                self.deal = data.get("deal", 0)
                self.order = data.get("order", 0)
                self.volume = data.get("volume", 0.0)
                self.price = data.get("price", 0.0)
                self.comment = data.get("comment", "")
                self.request_id = data.get("request_id", 0)
                self.retcode_external = data.get("retcode_external", 0)
        
        return OrderResult(result)
    
    def last_error(self) -> tuple:
        """Get last error (bridge doesn't track this, return generic)."""
        return (0, "No error")
    
    # Synchronous wrappers for compatibility with mt5_mock interface
    
    def initialize(self) -> bool:
        """Sync wrapper - bridge initialized via connect()."""
        return self._connected
    
    def shutdown(self) -> None:
        """Sync wrapper for disconnect."""
        import asyncio
        try:
            loop = asyncio.get_event_loop()
            loop.run_until_complete(self.disconnect())
        except Exception:
            pass
