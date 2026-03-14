"""
Position Monitor - Synchronise et surveille les positions ouvertes
Permet au bot de reprendre où il s'est arrêté après un redémarrage
"""
from typing import List, Dict, Optional, Any
from datetime import datetime, timezone
import logging

logger = logging.getLogger(__name__)


class PositionMonitor:
    """Monitore et synchronise les positions entre MT5 et la base de données"""
    
    def __init__(self, db):
        """
        Initialise le monitor
        
        Args:
            db: Instance de la base de données MongoDB
        """
        self.db = db
        self.positions_cache: Dict[str, Dict] = {}
        self.last_sync = None
    
    async def sync_positions_from_mt5(self, mt5_module, is_bridge: bool = False) -> List[Dict]:
        """
        Synchronise les positions depuis MT5 vers la base de données
        
        Args:
            mt5_module: Module MT5 (bridge, mock, ou real)
            is_bridge: True si utilise le bridge
            
        Returns:
            List des positions ouvertes
        """
        try:
            positions = []
            
            if is_bridge:
                # Utiliser le bridge pour récupérer les positions
                mt5_positions = mt5_module.get_positions()
                if mt5_positions is None:
                    logger.warning("⚠️ Bridge: Impossible de récupérer les positions")
                    return []
                if not isinstance(mt5_positions, list):
                    logger.error(f"⚠️ Bridge returned invalid format: {type(mt5_positions)}")
                    return []
                logger.info(f"✅ Bridge returned {len(mt5_positions)} position(s)")
            else:
                # Utiliser MT5 direct ou mock
                if hasattr(mt5_module, 'positions_get'):
                    mt5_positions = mt5_module.positions_get()
                    if mt5_positions is None:
                        mt5_positions = []
                else:
                    # Mock
                    mt5_positions = []
            
            # Convertir et sauvegarder dans la DB
            for pos in mt5_positions:
                position_data = self._convert_mt5_position(pos, is_bridge)
                positions.append(position_data)
                
                # Mettre à jour ou insérer dans la DB
                await self.db.open_positions.update_one(
                    {"ticket": position_data["ticket"]},
                    {"$set": position_data},
                    upsert=True
                )
                
                # Mettre en cache
                self.positions_cache[position_data["symbol"]] = position_data
            
            self.last_sync = datetime.now(timezone.utc)
            logger.info(f"✅ Synchronisation MT5: {len(positions)} position(s) ouverte(s)")
            
            return positions
            
        except Exception as e:
            logger.error(f"❌ Erreur synchronisation positions MT5: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return []
    
    def _convert_mt5_position(self, pos, is_bridge: bool) -> Dict:
        """Convertit une position MT5 en format standardisé"""
        if is_bridge:
            # Format bridge - already returns strings for most fields
            pos_type = pos.get("type", "BUY")
            # Handle both string and int formats
            if isinstance(pos_type, int):
                pos_type = "BUY" if pos_type == 0 else "SELL"
            
            return {
                "ticket": int(pos.get("ticket", 0)),
                "symbol": str(pos.get("symbol", "")),
                "type": str(pos_type),
                "volume": float(pos.get("volume", 0.0)),
                "price_open": float(pos.get("price_open", 0.0)),
                "price_current": float(pos.get("price_current", 0.0)),
                "sl": float(pos.get("sl", 0.0)),
                "tp": float(pos.get("tp", 0.0)),
                "profit": float(pos.get("profit", 0.0)),
                "magic": int(pos.get("magic", 0)),
                "comment": str(pos.get("comment", "")),
                "time_open": datetime.now(timezone.utc).isoformat(),  # Bridge doesn't always return time
                "last_update": datetime.now(timezone.utc).isoformat()
            }
        else:
            # Format MT5 direct
            return {
                "ticket": getattr(pos, 'ticket', 0),
                "symbol": getattr(pos, 'symbol', ""),
                "type": "BUY" if getattr(pos, 'type', 0) == 0 else "SELL",
                "volume": float(getattr(pos, 'volume', 0.0)),
                "price_open": float(getattr(pos, 'price_open', 0.0)),
                "price_current": float(getattr(pos, 'price_current', 0.0)),
                "sl": float(getattr(pos, 'sl', 0.0)),
                "tp": float(getattr(pos, 'tp', 0.0)),
                "profit": float(getattr(pos, 'profit', 0.0)),
                "magic": getattr(pos, 'magic', 0),
                "comment": getattr(pos, 'comment', ""),
                "time_open": datetime.fromtimestamp(getattr(pos, 'time', 0), tz=timezone.utc).isoformat() if hasattr(pos, 'time') else datetime.now(timezone.utc).isoformat(),
                "last_update": datetime.now(timezone.utc).isoformat()
            }
    
    async def get_open_positions_from_db(self) -> List[Dict]:
        """
        Récupère les positions ouvertes depuis la base de données
        
        Returns:
            List des positions
        """
        try:
            positions = await self.db.open_positions.find({}, {"_id": 0}).to_list(None)
            return positions
        except Exception as e:
            logger.error(f"❌ Erreur récupération positions DB: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return []
    
    async def get_position_count(self, symbol: Optional[str] = None) -> int:
        """
        Compte le nombre de positions ouvertes
        
        Args:
            symbol: Si spécifié, compte uniquement pour ce symbole
            
        Returns:
            Nombre de positions
        """
        try:
            if symbol:
                count = await self.db.open_positions.count_documents({"symbol": symbol})
            else:
                count = await self.db.open_positions.count_documents({})
            return count
        except Exception as e:
            logger.error(f"❌ Erreur comptage positions: {e}")
            return 0
    
    async def get_open_symbols(self) -> List[str]:
        """
        Récupère la liste des symboles avec positions ouvertes
        
        Returns:
            List des symboles
        """
        try:
            positions = await self.db.open_positions.find({}, {"symbol": 1}).to_list(None)
            return [pos["symbol"] for pos in positions if "symbol" in pos]
        except Exception as e:
            logger.error(f"❌ Erreur récupération symboles: {e}")
            return []
    
    async def remove_position(self, ticket: int):
        """
        Supprime une position fermée de la base de données
        
        Args:
            ticket: Numéro de ticket de la position
        """
        try:
            result = await self.db.open_positions.delete_one({"ticket": ticket})
            if result.deleted_count > 0:
                logger.info(f"✅ Position {ticket} supprimée de la DB")
                # Nettoyer le cache
                for symbol, pos in list(self.positions_cache.items()):
                    if pos.get("ticket") == ticket:
                        del self.positions_cache[symbol]
                        break
        except Exception as e:
            logger.error(f"❌ Erreur suppression position {ticket}: {e}")
    
    async def cleanup_closed_positions(self, mt5_module, is_bridge: bool = False):
        """
        Nettoie les positions fermées qui sont encore dans la DB
        
        Args:
            mt5_module: Module MT5
            is_bridge: True si utilise le bridge
        """
        try:
            # Récupérer les positions actuelles de MT5
            current_mt5_positions = await self.sync_positions_from_mt5(mt5_module, is_bridge)
            current_tickets = {pos["ticket"] for pos in current_mt5_positions}
            
            # Récupérer les positions de la DB
            db_positions = await self.get_open_positions_from_db()
            
            # Supprimer celles qui ne sont plus dans MT5
            for pos in db_positions:
                if pos["ticket"] not in current_tickets:
                    await self.remove_position(pos["ticket"])
                    logger.info(f"🧹 Position fermée nettoyée: {pos['symbol']} (ticket: {pos['ticket']})")
        
        except Exception as e:
            logger.error(f"❌ Erreur nettoyage positions: {e}")
    
    async def log_positions_status(self):
        """Affiche un résumé des positions ouvertes dans les logs"""
        try:
            positions = await self.get_open_positions_from_db()
            if not positions:
                logger.info("ℹ️ Aucune position ouverte")
                return
            
            logger.info("=" * 60)
            logger.info(f"📊 POSITIONS OUVERTES: {len(positions)}")
            logger.info("=" * 60)
            
            total_profit = 0.0
            for pos in positions:
                logger.info(
                    f"  {pos['type']:4s} {pos['symbol']:10s} | "
                    f"Vol: {pos['volume']:.2f} | "
                    f"Prix: {pos['price_open']:.5f} → {pos['price_current']:.5f} | "
                    f"P/L: {pos['profit']:.2f} | "
                    f"Ticket: {pos['ticket']}"
                )
                total_profit += pos['profit']
            
            logger.info("=" * 60)
            logger.info(f"💰 P/L Total: {total_profit:.2f}")
            logger.info("=" * 60)
            
        except Exception as e:
            logger.error(f"❌ Erreur affichage positions: {e}")

