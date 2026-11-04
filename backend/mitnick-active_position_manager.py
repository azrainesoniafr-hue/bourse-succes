"""
Active Position Manager - Gestion intelligente des positions ouvertes
Surveille les signaux en temps réel et ferme automatiquement les positions
quand le signal change (reversal detection)
"""
import os, sys
if os.getenv("DRY_RUN", "true").strip().lower() != "false":
    sys.exit("DRY_RUN=true: this legacy module sends real orders to MT5. Set DRY_RUN=false to run it.")

from typing import Dict, List, Optional, Tuple, Any
from datetime import datetime, timezone
import asyncio
import logging

logger = logging.getLogger(__name__)


def _get_tick_data(mt5_module: Any, symbol: str) -> Optional[Any]:
    """
    Get tick data (bid/ask) from MT5 module, handling both bridge and direct MT5.
    Returns an object with .bid and .ask attributes, or None if failed.
    """
    # Check if this is a bridge client
    from mt5_bridge_client import MT5BridgeClient
    is_bridge = isinstance(mt5_module, MT5BridgeClient) or (
        hasattr(mt5_module, "order_send")
        and hasattr(mt5_module, "get_account_info")
        and not hasattr(mt5_module, "symbol_info")
    )
    
    if is_bridge:
        # Bridge client: use the bridge's /mt5/tick endpoint directly
        try:
            import requests
            response = requests.get(
                f"http://host.docker.internal:5000/mt5/tick/{symbol}",
                timeout=5
            )
            if response.status_code == 200:
                data = response.json()
                if data.get("success"):
                    # Create a simple object with bid/ask attributes
                    class TickInfo:
                        def __init__(self, bid, ask):
                            self.bid = bid
                            self.ask = ask
                    return TickInfo(data.get("bid", 0.0), data.get("ask", 0.0))
        except Exception as e:
            logger.error(f"❌ Error getting tick from bridge: {e}")
            return None
    else:
        # Direct MT5 or mock: use symbol_info_tick
        if hasattr(mt5_module, 'symbol_info_tick'):
            return mt5_module.symbol_info_tick(symbol)
    return None


class ActivePositionManager:
    """
    Gestionnaire actif des positions ouvertes
    - Surveille les signaux en temps réel
    - Ferme automatiquement les positions quand le signal change
    - Log toutes les fermetures avec raisons détaillées
    - Fonctionne en profit comme en perte
    """
    
    def __init__(self, db):
        """
        Initialize the active position manager
        
        Args:
            db: MongoDB database instance
        """
        self.db = db
        self.last_signals_cache: Dict[str, str] = {}  # symbol -> last_signal (BUY/SELL/HOLD)
        self.positions_under_monitoring: Dict[int, Dict] = {}  # ticket -> position_info
        self.closure_stats = {
            "total_closed": 0,
            "closed_in_profit": 0,
            "closed_in_loss": 0,
            "closed_neutral": 0,
            "reasons": {
                "signal_reversal": 0,
                "signal_to_hold": 0,
                "opposite_signal": 0
            }
        }
        
        logger.info("🤖 ActivePositionManager initialized")
    
    async def check_and_close_positions(
        self,
        positions: List[Dict],
        current_signals: Dict[str, str],
        mt5_module,
        is_bridge: bool
    ) -> Dict:
        """
        Vérifie toutes les positions et ferme celles dont le signal a changé
        
        Args:
            positions: Liste des positions ouvertes
            current_signals: Dict {symbol: signal} des signaux actuels
            mt5_module: Module MT5 (bridge ou direct)
            is_bridge: True si utilisation du bridge
            
        Returns:
            Dict avec statistiques de fermeture
        """
        try:
            closures = []
            check_time = datetime.now(timezone.utc)
            
            for position in positions:
                ticket = position.get("ticket")
                symbol = position.get("symbol")
                position_type = position.get("type", "").upper()  # BUY or SELL
                profit = float(position.get("profit", 0.0))
                
                if not ticket or not symbol or not position_type:
                    continue
                
                # Récupérer le signal actuel pour ce symbole
                current_signal = current_signals.get(symbol, "HOLD")
                
                # Vérifier si le signal a changé de manière significative
                should_close, reason = self._should_close_position(
                    position_type=position_type,
                    current_signal=current_signal,
                    profit=profit,
                    symbol=symbol
                )
                
                if should_close:
                    logger.info(f"🔄 Closing position {ticket} ({symbol} {position_type}) - Reason: {reason}")
                    
                    # Fermer la position
                    close_result = await self._close_position(
                        ticket=ticket,
                        symbol=symbol,
                        position_type=position_type,
                        volume=float(position.get("volume", 0.01)),
                        mt5_module=mt5_module,
                        is_bridge=is_bridge
                    )
                    
                    if close_result["success"]:
                        # Log de fermeture
                        closure_log = {
                            "timestamp": check_time,
                            "ticket": ticket,
                            "symbol": symbol,
                            "position_type": position_type,
                            "profit": profit,
                            "reason": reason,
                            "current_signal": current_signal,
                            "close_price": close_result.get("close_price"),
                            "success": True
                        }
                        
                        # Sauvegarder dans la DB
                        await self.db.position_closures.insert_one(closure_log)
                        
                        # Mettre à jour les stats
                        self._update_closure_stats(profit, reason)
                        
                        closures.append(closure_log)
                        
                        logger.info(
                            f"✅ Position {ticket} closed successfully - "
                            f"Profit: ${profit:.2f} - Reason: {reason}"
                        )
                    else:
                        logger.error(
                            f"❌ Failed to close position {ticket}: {close_result.get('error')}"
                        )
                        
                        # Log l'échec
                        await self.db.position_closures.insert_one({
                            "timestamp": check_time,
                            "ticket": ticket,
                            "symbol": symbol,
                            "position_type": position_type,
                            "profit": profit,
                            "reason": reason,
                            "current_signal": current_signal,
                            "success": False,
                            "error": close_result.get("error")
                        })
            
            return {
                "success": True,
                "closures": closures,
                "count": len(closures),
                "stats": self.closure_stats
            }
            
        except Exception as e:
            logger.error(f"❌ Error in check_and_close_positions: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return {
                "success": False,
                "error": str(e),
                "closures": [],
                "count": 0
            }
    
    def _should_close_position(
        self,
        position_type: str,
        current_signal: str,
        profit: float,
        symbol: str
    ) -> Tuple[bool, str]:
        """
        Détermine si une position doit être fermée
        
        Args:
            position_type: Type de position (BUY ou SELL)
            current_signal: Signal actuel (BUY, SELL, HOLD)
            profit: Profit actuel
            symbol: Symbole
            
        Returns:
            Tuple (should_close: bool, reason: str)
        """
        
        # Cas 1: Signal opposé direct (REVERSAL FORT)
        if position_type == "BUY" and current_signal == "SELL":
            return True, "SIGNAL_REVERSAL: BUY->SELL (Opposite signal detected)"
        
        if position_type == "SELL" and current_signal == "BUY":
            return True, "SIGNAL_REVERSAL: SELL->BUY (Opposite signal detected)"
        
        # Cas 2: Signal devient HOLD (Market indecision)
        if current_signal == "HOLD":
            # Fermer si en perte significative (> -1% du prix d'entrée estimé)
            if profit < -10:  # Perte > $10
                return True, "SIGNAL_TO_HOLD: Market indecision with loss"
            
            # Fermer si en profit significatif pour sécuriser (> +2%)
            if profit > 20:  # Profit > $20
                return True, "SIGNAL_TO_HOLD: Securing profit on indecision"
        
        # Cas 3: Signal reste identique mais profit très négatif (protection)
        # Cette règle est optionnelle et peut être désactivée si vous voulez
        # laisser les SL/TP faire leur travail
        
        return False, ""
    
    async def _close_position(
        self,
        ticket: int,
        symbol: str,
        position_type: str,
        volume: float,
        mt5_module,
        is_bridge: bool
    ) -> Dict:
        """
        Ferme une position sur MT5
        
        Args:
            ticket: Ticket de la position
            symbol: Symbole
            position_type: Type (BUY/SELL)
            volume: Volume
            mt5_module: Module MT5
            is_bridge: True si bridge
            
        Returns:
            Dict avec résultat de fermeture
        """
        try:
            if is_bridge:
                # Utiliser le bridge pour fermer
                # Le bridge doit avoir une méthode close_position
                result = mt5_module.close_position(ticket)
                
                if result and result.get("success"):
                    return {
                        "success": True,
                        "close_price": result.get("close_price"),
                        "profit": result.get("profit")
                    }
                else:
                    return {
                        "success": False,
                        "error": result.get("error", "Unknown error from bridge")
                    }
            else:
                # MT5 Direct - Utiliser order_send avec position inverse
                # Note: En mode hedging, il faut utiliser la position_id
                # Pour fermer, on fait une opération inverse
                
                # Récupérer le prix actuel
                tick = _get_tick_data(mt5_module, symbol)
                if tick is None:
                    return {"success": False, "error": "Cannot get symbol tick"}
                
                # Prix de fermeture selon le type
                close_price = tick.bid if position_type == "BUY" else tick.ask
                
                # Créer l'ordre de fermeture
                request = {
                    "action": mt5_module.TRADE_ACTION_DEAL,
                    "position": ticket,  # Important: spécifier la position à fermer
                    "symbol": symbol,
                    "volume": volume,
                    "type": mt5_module.ORDER_TYPE_SELL if position_type == "BUY" else mt5_module.ORDER_TYPE_BUY,
                    "price": close_price,
                    "deviation": 20,
                    "magic": 0,
                    "comment": "Auto-close: Signal changed",
                    "type_time": mt5_module.ORDER_TIME_GTC,
                    "type_filling": mt5_module.ORDER_FILLING_IOC,
                }
                
                result = mt5_module.order_send(request)
                
                if result and result.retcode == mt5_module.TRADE_RETCODE_DONE:
                    return {
                        "success": True,
                        "close_price": close_price,
                        "profit": result.profit if hasattr(result, 'profit') else 0.0
                    }
                else:
                    error_msg = f"MT5 Error: {result.comment if result else 'No result'}"
                    return {"success": False, "error": error_msg}
                    
        except Exception as e:
            logger.error(f"❌ Error closing position {ticket}: {e}")
            return {"success": False, "error": str(e)}
    
    def _update_closure_stats(self, profit: float, reason: str):
        """Met à jour les statistiques de fermeture"""
        self.closure_stats["total_closed"] += 1
        
        if profit > 0:
            self.closure_stats["closed_in_profit"] += 1
        elif profit < 0:
            self.closure_stats["closed_in_loss"] += 1
        else:
            self.closure_stats["closed_neutral"] += 1
        
        # Mettre à jour les raisons
        if "REVERSAL" in reason:
            self.closure_stats["reasons"]["signal_reversal"] += 1
        elif "HOLD" in reason:
            self.closure_stats["reasons"]["signal_to_hold"] += 1
        elif "OPPOSITE" in reason or "Opposite" in reason:
            self.closure_stats["reasons"]["opposite_signal"] += 1
    
    async def get_closure_history(
        self,
        limit: int = 50,
        symbol: Optional[str] = None,
        hours: int = 24
    ) -> List[Dict]:
        """
        Récupère l'historique des fermetures
        
        Args:
            limit: Nombre max de résultats
            symbol: Filtrer par symbole (optionnel)
            hours: Nombre d'heures à regarder en arrière
            
        Returns:
            Liste des fermetures
        """
        try:
            # Calculer le timestamp de début
            from datetime import timedelta
            start_time = datetime.now(timezone.utc) - timedelta(hours=hours)
            
            # Query MongoDB
            query = {"timestamp": {"$gte": start_time}}
            if symbol:
                query["symbol"] = symbol
            
            cursor = self.db.position_closures.find(query).sort("timestamp", -1).limit(limit)
            closures = await cursor.to_list(length=limit)
            
            return closures
            
        except Exception as e:
            logger.error(f"❌ Error fetching closure history: {e}")
            return []
    
    async def get_closure_stats(self) -> Dict:
        """Récupère les statistiques de fermeture"""
        return {
            "success": True,
            "stats": self.closure_stats,
            "total_closed": self.closure_stats["total_closed"],
            "win_rate": (
                self.closure_stats["closed_in_profit"] / self.closure_stats["total_closed"] * 100
                if self.closure_stats["total_closed"] > 0
                else 0.0
            )
        }


# Global instance
active_position_manager = None

def get_active_position_manager(db):
    """Get or create singleton instance of ActivePositionManager"""
    global active_position_manager
    if active_position_manager is None:
        active_position_manager = ActivePositionManager(db)
    return active_position_manager

