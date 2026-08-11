"""
Tick Data Manager — Cache et gestion des ticks MT5
"""

import requests
from datetime import datetime, timedelta
from typing import Dict, List, Optional
import logging

from config.settings import get_settings

logger = logging.getLogger(__name__)


class TickDataManager:
    """
    Gère récupération et cache des ticks depuis MT5 Bridge
    """
    
    def __init__(self, bridge_url: Optional[str] = None):
        self.bridge_url = (bridge_url or get_settings().bridge_url).rstrip('/')
        self.cache: Dict[str, Dict] = {}
        self.cache_duration = timedelta(seconds=30)
    
    def get_ticks(self, symbol: str, timeframe: str = 'M15', bars: int = 5, use_cache: bool = True) -> Optional[List[Dict]]:
        """
        Récupère ticks depuis MT5 Bridge avec cache
        
        Args:
            symbol: Paire (ex: "EURUSD")
            timeframe: TF (ex: "M15")
            bars: Nombre bougies lookback
            use_cache: Utiliser cache ou forcer refresh
        
        Returns:
            Liste de ticks ou None si erreur
        """
        cache_key = f"{symbol}_{timeframe}_{bars}"
        
        if use_cache and cache_key in self.cache:
            cached = self.cache[cache_key]
            if datetime.now() - cached['timestamp'] < self.cache_duration:
                logger.debug(f"Using cached ticks for {cache_key}")
                return cached['data']
        
        try:
            response = requests.post(
                f"{self.bridge_url}/get_ticks",
                json={
                    "symbol": symbol,
                    "timeframe": timeframe,
                    "bars": bars
                },
                timeout=10
            )
            
            data = response.json()
            
            if not data.get('success'):
                logger.error(f"Failed to get ticks for {symbol}: {data.get('error')}")
                return None
            
            ticks = data.get('ticks', [])
            
            self.cache[cache_key] = {
                'data': ticks,
                'timestamp': datetime.now()
            }
            
            logger.info(f"Fetched {len(ticks)} ticks for {cache_key}")
            return ticks
            
        except Exception as e:
            logger.error(f"Error fetching ticks for {symbol}: {e}")
            return None
    
    def get_symbol_info(self, symbol: str) -> Optional[Dict]:
        """
        Récupère infos symbole (point, digits, etc.)
        """
        cache_key = f"info_{symbol}"
        
        if cache_key in self.cache:
            cached = self.cache[cache_key]
            if datetime.now() - cached['timestamp'] < timedelta(minutes=5):
                return cached['data']
        
        try:
            response = requests.post(
                f"{self.bridge_url}/get_symbol_info",
                json={"symbol": symbol},
                timeout=5
            )
            
            data = response.json()
            
            if not data.get('success'):
                return None
            
            info = {
                'point': data['point'],
                'digits': data['digits'],
                'contract_size': data['trade_contract_size'],
                'spread': data['spread']
            }
            
            self.cache[cache_key] = {
                'data': info,
                'timestamp': datetime.now()
            }
            
            return info
            
        except Exception as e:
            logger.error(f"Error fetching symbol info: {e}")
            return None
    
    def clear_cache(self):
        """Vide le cache"""
        self.cache.clear()
        logger.info("Tick cache cleared")
