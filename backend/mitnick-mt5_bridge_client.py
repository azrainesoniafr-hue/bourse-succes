"""
MT5 Bridge Client - Communicates with the local MT5 Bridge Service
This module is used by the Docker backend to access MT5 through the bridge
"""
import requests
import logging
from typing import Optional, Dict, Any

logger = logging.getLogger(__name__)

# MT5 Timeframe constants (matching MetaTrader5 library)
TIMEFRAME_M1 = 1
TIMEFRAME_M5 = 5
TIMEFRAME_M15 = 15
TIMEFRAME_M30 = 30
TIMEFRAME_H1 = 16385
TIMEFRAME_H4 = 16388
TIMEFRAME_D1 = 16408

# MT5 Bridge service URL (accessible from Docker via host.docker.internal)
MT5_BRIDGE_URL = "http://host.docker.internal:5000"

class MT5BridgeClient:
    """Client to communicate with MT5 Bridge Service"""
    
    # MT5 Timeframe constants (as class attributes for easy access)
    TIMEFRAME_M1 = 1
    TIMEFRAME_M5 = 5
    TIMEFRAME_M15 = 15
    TIMEFRAME_M30 = 30
    TIMEFRAME_H1 = 16385
    TIMEFRAME_H4 = 16388
    TIMEFRAME_D1 = 16408
    
    def __init__(self, bridge_url: str = MT5_BRIDGE_URL):
        self.bridge_url = bridge_url
        self.connected = False
    
    def is_available(self) -> bool:
        """Check if bridge service is available"""
        try:
            response = requests.get(f"{self.bridge_url}/health", timeout=2)
            return response.status_code == 200
        except:
            return False
    
    def connect(self, account: int, password: str, server: str) -> Dict[str, Any]:
        """Connect to MT5 through bridge"""
        try:
            logger.info(f"🌉 Connecting to MT5 via bridge: {self.bridge_url}")
            response = requests.post(
                f"{self.bridge_url}/mt5/connect",
                json={
                    "account": account,
                    "password": password,
                    "server": server
                },
                timeout=10
            )
            
            if response.status_code == 200:
                data = response.json()
                if data.get("success"):
                    self.connected = True
                    logger.info("✅ Connected to MT5 via bridge")
                    return data
            
            logger.error(f"❌ Bridge connection failed: {response.text}")
            return {"success": False, "error": response.text}
        except Exception as e:
            logger.error(f"❌ Error connecting via bridge: {e}")
            return {"success": False, "error": str(e)}
    
    def disconnect(self) -> bool:
        """Disconnect from MT5"""
        try:
            response = requests.post(f"{self.bridge_url}/mt5/disconnect", timeout=5)
            self.connected = False
            return response.status_code == 200
        except:
            return False
    
    def get_account_info(self) -> Optional[Dict[str, Any]]:
        """Get account information"""
        try:
            response = requests.get(f"{self.bridge_url}/mt5/account", timeout=5)
            if response.status_code == 200:
                return response.json()
            return None
        except Exception as e:
            logger.error(f"❌ Error getting account info: {e}")
            return None
    
    def get_symbol_info(self, symbol: str) -> Optional[Dict[str, Any]]:
        """Get symbol information"""
        try:
            response = requests.post(
                f"{self.bridge_url}/mt5/symbol_info",
                json={"symbol": symbol},
                timeout=5
            )
            if response.status_code == 200:
                return response.json()
            return None
        except Exception as e:
            logger.error(f"❌ Error getting symbol info: {e}")
            return None
    
    def order_send(self, symbol: str, signal: str, volume: float,
                   entry_price: Optional[float] = None, stop_loss: Optional[float] = None,
                   take_profit: Optional[float] = None, strategy_name: str = "") -> Optional[Dict[str, Any]]:
        """Send an order to MT5 via bridge (compatible with execute_mt5_order interface)"""
        try:
            logger.info(f"📤 Sending order via bridge: {signal} {symbol} {volume}")
            response = requests.post(
                f"{self.bridge_url}/mt5/order_send",
                json={
                    "symbol": symbol,
                    "order_type": signal,  # Bridge expects 'order_type' not 'signal'
                    "volume": volume,
                    "price": entry_price or 0,
                    "sl": stop_loss or 0,
                    "tp": take_profit or 0,
                    "comment": strategy_name
                },
                timeout=10
            )
            
            if response.status_code == 200:
                data = response.json()
                if data.get("success"):
                    logger.info(f"✅ Order executed via bridge: {data}")
                    return data
            
            logger.error(f"❌ Order failed via bridge: {response.text}")
            return {"success": False, "error": response.text}
        except Exception as e:
            logger.error(f"❌ Error sending order via bridge: {e}")
            return {"success": False, "error": str(e)}
    
    def get_positions(self, symbol: Optional[str] = None) -> list:
        """Get all open positions, optionally filtered by symbol"""
        try:
            # Use /mt5/positions endpoint which doesn't require parameters
            response = requests.get(
                f"{self.bridge_url}/mt5/positions",
                timeout=5
            )
            if response.status_code == 200:
                data = response.json()
                positions = data.get("positions", [])
                
                # Filter by symbol if specified
                if symbol:
                    positions = [p for p in positions if p.get("symbol") == symbol]
                
                return positions
            return []
        except Exception as e:
            logger.error(f"❌ Error getting positions: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return []
    
    def close_position(self, ticket: int) -> Dict[str, Any]:
        """Close a position by ticket number"""
        try:
            logger.info(f"🔄 Closing position via bridge: Ticket {ticket}")
            response = requests.post(
                f"{self.bridge_url}/mt5/close_position",
                json={"ticket": ticket},
                timeout=10
            )
            
            if response.status_code == 200:
                data = response.json()
                if data.get("success"):
                    logger.info(f"✅ Position {ticket} closed via bridge")
                    return data
            
            logger.error(f"❌ Failed to close position {ticket}: {response.text}")
            return {"success": False, "error": response.text}
        except Exception as e:
            logger.error(f"❌ Error closing position via bridge: {e}")
            return {"success": False, "error": str(e)}
    
    def copy_rates_from_pos(self, symbol: str, timeframe: int, start_pos: int, count: int):
        """Get historical rates data from MT5 (compatible with MT5 API)"""
        try:
            response = requests.post(
                f"{self.bridge_url}/mt5/copy_rates_from_pos",
                json={
                    "symbol": symbol,
                    "timeframe": timeframe,
                    "start_pos": start_pos,
                    "count": count
                },
                timeout=10
            )
            if response.status_code == 200:
                data = response.json()
                if data.get("success"):
                    rates_list = data.get("rates", [])
                    # Convert to numpy structured array matching MT5 format
                    import numpy as np
                    dtype = [
                        ('time', 'i8'),
                        ('open', 'f8'),
                        ('high', 'f8'),
                        ('low', 'f8'),
                        ('close', 'f8'),
                        ('tick_volume', 'i8'),
                        ('spread', 'i4'),
                        ('real_volume', 'i8')
                    ]
                    rates_array = np.array(
                        [(r['time'], r['open'], r['high'], r['low'], r['close'], 
                          r['tick_volume'], r['spread'], r['real_volume']) 
                         for r in rates_list],
                        dtype=dtype
                    )
                    return rates_array
            logger.error(f"❌ Failed to get rates: {response.text}")
            return None
        except Exception as e:
            logger.error(f"❌ Error getting rates: {e}")
            return None

# Global bridge client instance
bridge_client = MT5BridgeClient()


