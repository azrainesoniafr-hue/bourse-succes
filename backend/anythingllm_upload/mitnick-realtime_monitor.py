"""
Real-Time Trade Monitor - WebSocket et métriques de performance ultra-rapides
Fournit un monitoring en temps réel des positions ouvertes avec calculs optimisés
"""
from typing import Dict, List, Optional, Set
from datetime import datetime, timezone
import asyncio
import logging
from collections import defaultdict

logger = logging.getLogger(__name__)


class RealtimeMonitor:
    """
    Moniteur temps réel ultra-performant pour les positions
    - Cache en mémoire pour accès instantané
    - Calculs incrémentaux pour éviter les recalculs
    - WebSocket broadcast pour updates en temps réel
    """
    
    def __init__(self, db):
        """
        Initialize the real-time monitor
        
        Args:
            db: MongoDB database instance
        """
        self.db = db
        self.positions_cache: Dict[int, Dict] = {}  # ticket -> position data
        self.metrics_cache: Dict = {}
        self.last_update = None
        self.websocket_clients: Set = set()
        
        # Performance metrics
        self.total_trades_opened = 0
        self.total_trades_closed = 0
        self.winning_trades = 0
        self.losing_trades = 0
        
        # Advanced metrics
        self.best_trade_profit = 0.0
        self.worst_trade_loss = 0.0
        self.total_profit = 0.0
        self.total_loss = 0.0
        self.avg_trade_duration_seconds = 0
        
        logger.info("🎯 RealtimeMonitor initialized")
    
    async def update_positions(self, positions: List[Dict]) -> Dict:
        """
        Update positions cache and calculate metrics (optimized)
        
        Args:
            positions: List of position dictionaries from MT5
            
        Returns:
            Dict avec métriques calculées
        """
        try:
            current_time = datetime.now(timezone.utc)
            
            # Update cache
            new_cache = {}
            total_profit = 0.0
            total_volume = 0.0
            symbols_count = defaultdict(int)
            
            for pos in positions:
                ticket = pos.get("ticket")
                if not ticket:
                    continue
                
                new_cache[ticket] = pos
                
                # Accumulate metrics (single pass)
                profit = float(pos.get("profit", 0.0))
                volume = float(pos.get("volume", 0.0))
                symbol = pos.get("symbol", "UNKNOWN")
                
                total_profit += profit
                total_volume += volume
                symbols_count[symbol] += 1
            
            # Detect closed positions (for statistics)
            closed_tickets = set(self.positions_cache.keys()) - set(new_cache.keys())
            for ticket in closed_tickets:
                closed_pos = self.positions_cache[ticket]
                self.total_trades_closed += 1
                profit = float(closed_pos.get("profit", 0.0))
                
                # Update advanced metrics
                if profit > 0:
                    self.winning_trades += 1
                    self.total_profit += profit
                    if profit > self.best_trade_profit:
                        self.best_trade_profit = profit
                elif profit < 0:
                    self.losing_trades += 1
                    self.total_loss += abs(profit)
                    if profit < self.worst_trade_loss:
                        self.worst_trade_loss = profit
            
            # Detect new positions
            new_tickets = set(new_cache.keys()) - set(self.positions_cache.keys())
            self.total_trades_opened += len(new_tickets)
            
            # Update cache
            self.positions_cache = new_cache
            
            # Calculate metrics
            num_positions = len(positions)
            win_rate = (self.winning_trades / self.total_trades_closed * 100) if self.total_trades_closed > 0 else 0.0
            
            # Calculate profit factor (total profit / total loss)
            profit_factor = (self.total_profit / self.total_loss) if self.total_loss > 0 else 0.0
            
            # Calculate average win/loss
            avg_win = (self.total_profit / self.winning_trades) if self.winning_trades > 0 else 0.0
            avg_loss = (self.total_loss / self.losing_trades) if self.losing_trades > 0 else 0.0
            
            # Calculate expectancy (average profit per trade)
            expectancy = ((avg_win * self.winning_trades) - (avg_loss * self.losing_trades)) / self.total_trades_closed if self.total_trades_closed > 0 else 0.0
            
            # Group by symbol
            positions_by_symbol = {}
            for symbol, count in symbols_count.items():
                symbol_positions = [p for p in positions if p.get("symbol") == symbol]
                symbol_profit = sum(float(p.get("profit", 0.0)) for p in symbol_positions)
                symbol_volume = sum(float(p.get("volume", 0.0)) for p in symbol_positions)
                
                positions_by_symbol[symbol] = {
                    "count": count,
                    "profit": round(symbol_profit, 2),
                    "volume": round(symbol_volume, 2),
                    "positions": symbol_positions
                }
            
            # Calculate risk metrics
            positions_at_risk = sum(1 for p in positions if float(p.get("profit", 0.0)) < 0)
            max_loss = min((float(p.get("profit", 0.0)) for p in positions), default=0.0)
            max_gain = max((float(p.get("profit", 0.0)) for p in positions), default=0.0)
            
            # Build metrics dictionary
            metrics = {
                "timestamp": current_time.isoformat(),
                "positions": {
                    "total": num_positions,
                    "by_symbol": positions_by_symbol,
                    "total_profit": round(total_profit, 2),
                    "total_volume": round(total_volume, 2),
                    "at_risk": positions_at_risk,
                    "max_loss": round(max_loss, 2),
                    "max_gain": round(max_gain, 2)
                },
                "statistics": {
                    "total_opened": self.total_trades_opened,
                    "total_closed": self.total_trades_closed,
                    "winning": self.winning_trades,
                    "losing": self.losing_trades,
                    "win_rate": round(win_rate, 2),
                    "profit_factor": round(profit_factor, 2),
                    "avg_win": round(avg_win, 2),
                    "avg_loss": round(avg_loss, 2),
                    "expectancy": round(expectancy, 2),
                    "best_trade": round(self.best_trade_profit, 2),
                    "worst_trade": round(self.worst_trade_loss, 2),
                    "total_profit_realized": round(self.total_profit, 2),
                    "total_loss_realized": round(self.total_loss, 2)
                },
                "performance": {
                    "update_latency_ms": 0,  # Filled by caller if needed
                    "last_sync": self.last_update.isoformat() if self.last_update else None
                }
            }
            
            self.metrics_cache = metrics
            self.last_update = current_time
            
            return metrics
            
        except Exception as e:
            logger.error(f"❌ Error updating positions: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return {}
    
    async def get_metrics(self) -> Dict:
        """
        Get cached metrics (instant access - no DB query)
        
        Returns:
            Dict avec métriques en cache
        """
        if not self.metrics_cache:
            # First time - return empty metrics
            return {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "positions": {
                    "total": 0,
                    "by_symbol": {},
                    "total_profit": 0.0,
                    "total_volume": 0.0,
                    "at_risk": 0,
                    "max_loss": 0.0,
                    "max_gain": 0.0
                },
                "statistics": {
                    "total_opened": 0,
                    "total_closed": 0,
                    "winning": 0,
                    "losing": 0,
                    "win_rate": 0.0
                },
                "performance": {
                    "update_latency_ms": 0,
                    "last_sync": None
                }
            }
        
        return self.metrics_cache
    
    async def get_position_by_ticket(self, ticket: int) -> Optional[Dict]:
        """
        Get a specific position by ticket (instant - from cache)
        
        Args:
            ticket: Position ticket number
            
        Returns:
            Position dict or None
        """
        return self.positions_cache.get(ticket)
    
    async def get_positions_by_symbol(self, symbol: str) -> List[Dict]:
        """
        Get all positions for a specific symbol (instant - from cache)
        
        Args:
            symbol: Trading symbol (e.g., "GBPUSD")
            
        Returns:
            List of positions
        """
        return [
            pos for pos in self.positions_cache.values()
            if pos.get("symbol") == symbol
        ]
    
    async def check_stop_loss_alerts(self) -> List[Dict]:
        """
        Check positions approaching stop-loss (optimized)
        
        Returns:
            List of positions at risk
        """
        alerts = []
        
        for pos in self.positions_cache.values():
            try:
                price_current = float(pos.get("price_current", 0.0))
                price_open = float(pos.get("price_open", 0.0))
                stop_loss = float(pos.get("sl", 0.0))
                
                if stop_loss <= 0 or price_current <= 0:
                    continue
                
                pos_type = pos.get("type", "BUY")
                
                # Calculate distance to stop-loss
                if pos_type == "BUY":
                    distance_pips = (price_current - stop_loss) * 10000
                    sl_risk_pct = ((price_current - stop_loss) / price_current) * 100
                else:  # SELL
                    distance_pips = (stop_loss - price_current) * 10000
                    sl_risk_pct = ((stop_loss - price_current) / price_current) * 100
                
                # Alert if within 30% of stop-loss
                if distance_pips > 0 and sl_risk_pct < 0.3:
                    alerts.append({
                        "ticket": pos.get("ticket"),
                        "symbol": pos.get("symbol"),
                        "type": pos_type,
                        "distance_pips": round(distance_pips, 1),
                        "risk_pct": round(sl_risk_pct, 2),
                        "current_price": price_current,
                        "stop_loss": stop_loss,
                        "profit": float(pos.get("profit", 0.0))
                    })
            except Exception as e:
                logger.error(f"Error checking SL for position {pos.get('ticket')}: {e}")
                continue
        
        return alerts
    
    async def check_take_profit_alerts(self) -> List[Dict]:
        """
        Check positions approaching take-profit (optimized)
        
        Returns:
            List of positions near TP
        """
        alerts = []
        
        for pos in self.positions_cache.values():
            try:
                price_current = float(pos.get("price_current", 0.0))
                take_profit = float(pos.get("tp", 0.0))
                
                if take_profit <= 0 or price_current <= 0:
                    continue
                
                pos_type = pos.get("type", "BUY")
                
                # Calculate distance to take-profit
                if pos_type == "BUY":
                    distance_pips = (take_profit - price_current) * 10000
                    tp_progress_pct = ((price_current - float(pos.get("price_open", price_current))) / 
                                      (take_profit - float(pos.get("price_open", price_current)))) * 100
                else:  # SELL
                    distance_pips = (price_current - take_profit) * 10000
                    tp_progress_pct = ((float(pos.get("price_open", price_current)) - price_current) / 
                                      (float(pos.get("price_open", price_current)) - take_profit)) * 100
                
                # Alert if within 20% of take-profit (80%+ progress)
                if distance_pips > 0 and tp_progress_pct >= 80:
                    alerts.append({
                        "ticket": pos.get("ticket"),
                        "symbol": pos.get("symbol"),
                        "type": pos_type,
                        "distance_pips": round(distance_pips, 1),
                        "progress_pct": round(tp_progress_pct, 2),
                        "current_price": price_current,
                        "take_profit": take_profit,
                        "profit": float(pos.get("profit", 0.0))
                    })
            except Exception as e:
                logger.error(f"Error checking TP for position {pos.get('ticket')}: {e}")
                continue
        
        return alerts
    
    def register_websocket_client(self, client_id: str):
        """Register a WebSocket client for real-time updates"""
        self.websocket_clients.add(client_id)
        logger.info(f"🔌 WebSocket client registered: {client_id}")
    
    def unregister_websocket_client(self, client_id: str):
        """Unregister a WebSocket client"""
        self.websocket_clients.discard(client_id)
        logger.info(f"🔌 WebSocket client unregistered: {client_id}")
    
    async def broadcast_update(self, update_data: Dict):
        """
        Broadcast update to all WebSocket clients
        (Implementation depends on WebSocket library used)
        """
        if not self.websocket_clients:
            return
        
        logger.debug(f"📡 Broadcasting update to {len(self.websocket_clients)} client(s)")
        # WebSocket broadcast implementation will be added when endpoint is created


# Global instance
realtime_monitor = None

def get_realtime_monitor(db) -> RealtimeMonitor:
    """Get or create singleton instance of RealtimeMonitor"""
    global realtime_monitor
    if realtime_monitor is None:
        realtime_monitor = RealtimeMonitor(db)
    return realtime_monitor

