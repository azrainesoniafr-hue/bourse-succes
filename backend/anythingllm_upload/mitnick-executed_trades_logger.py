#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Executed Trades Logger - Log tous les trades exécutés en live
Enregistre: Date, Heure, Symbole, Direction, Prix entrée, SL, TP, Lot, Raison
"""

import os
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

# Dossier pour les logs de trades
TRADES_LOG_DIR = Path(__file__).parent / "trade_logs"
TRADES_LOG_DIR.mkdir(exist_ok=True)


class ExecutedTradesLogger:
    """Logger pour les trades exécutés en live"""
    
    def __init__(self):
        self.trades_file = TRADES_LOG_DIR / f"executed_trades_{datetime.now().strftime('%Y%m')}.json"
        self.trades_txt = TRADES_LOG_DIR / f"executed_trades_{datetime.now().strftime('%Y%m')}.txt"
        self.trades: List[Dict] = []
        self._load_existing()
        logger.info(f"📝 Executed Trades Logger initialized - File: {self.trades_file.name}")
    
    def _load_existing(self):
        """Charge les trades existants du fichier JSON"""
        if self.trades_file.exists():
            try:
                with open(self.trades_file, 'r', encoding='utf-8') as f:
                    self.trades = json.load(f)
                logger.info(f"📝 Loaded {len(self.trades)} existing trades from log")
            except Exception as e:
                logger.error(f"Error loading trades log: {e}")
                self.trades = []
    
    def log_trade(self, 
                  symbol: str,
                  direction: str,
                  entry_price: float,
                  sl: float,
                  tp: float,
                  lot_size: float,
                  strategy: str,
                  reasons: List[str],
                  confidence: float = 0,
                  ticket: int = 0,
                  additional_info: Dict = None):
        """
        Log un trade exécuté
        
        Args:
            symbol: Symbole tradé (ex: EURUSD)
            direction: BUY ou SELL
            entry_price: Prix d'entrée
            sl: Stop Loss
            tp: Take Profit
            lot_size: Taille du lot
            strategy: Nom de la stratégie
            reasons: Liste des raisons du trade
            confidence: Niveau de confiance (0-100)
            ticket: Numéro du ticket MT5
            additional_info: Infos supplémentaires
        """
        now = datetime.now(timezone.utc)
        
        trade_record = {
            "id": len(self.trades) + 1,
            "timestamp": now.isoformat(),
            "date": now.strftime("%Y-%m-%d"),
            "time": now.strftime("%H:%M:%S"),
            "symbol": symbol,
            "direction": direction,
            "entry_price": entry_price,
            "sl": sl,
            "tp": tp,
            "lot_size": lot_size,
            "strategy": strategy,
            "reasons": reasons,
            "confidence": confidence,
            "ticket": ticket,
            "sl_pips": self._calc_pips(symbol, entry_price, sl, direction),
            "tp_pips": self._calc_pips(symbol, entry_price, tp, direction, is_tp=True),
            "risk_reward": self._calc_rr(entry_price, sl, tp, direction),
            "additional_info": additional_info or {}
        }
        
        self.trades.append(trade_record)
        self._save()
        self._log_to_txt(trade_record)
        self._log_to_console(trade_record)
        
        return trade_record
    
    def _calc_pips(self, symbol: str, entry: float, target: float, direction: str, is_tp: bool = False) -> float:
        """Calcule la distance en pips"""
        try:
            # Déterminer le point
            if 'JPY' in symbol:
                point = 0.01
            elif 'XAU' in symbol:
                point = 0.1
            else:
                point = 0.0001
            
            diff = abs(entry - target)
            pips = diff / point
            
            return round(pips, 1)
        except:
            return 0
    
    def _calc_rr(self, entry: float, sl: float, tp: float, direction: str) -> float:
        """Calcule le Risk/Reward ratio"""
        try:
            sl_dist = abs(entry - sl)
            tp_dist = abs(entry - tp)
            
            if sl_dist == 0:
                return 0
            
            return round(tp_dist / sl_dist, 2)
        except:
            return 0
    
    def _save(self):
        """Sauvegarde les trades dans le fichier JSON"""
        try:
            with open(self.trades_file, 'w', encoding='utf-8') as f:
                json.dump(self.trades, f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.error(f"Error saving trades log: {e}")
    
    def _log_to_txt(self, trade: Dict):
        """Ajoute le trade au fichier texte lisible"""
        try:
            with open(self.trades_txt, 'a', encoding='utf-8') as f:
                f.write("=" * 80 + "\n")
                f.write(f"TRADE #{trade['id']} - {trade['date']} {trade['time']} UTC\n")
                f.write("=" * 80 + "\n")
                f.write(f"Symbole:    {trade['symbol']}\n")
                f.write(f"Direction:  {trade['direction']}\n")
                f.write(f"Stratégie:  {trade['strategy']}\n")
                f.write(f"Confiance:  {trade['confidence']:.1f}%\n")
                f.write("-" * 40 + "\n")
                f.write(f"Entrée:     {trade['entry_price']:.5f}\n")
                f.write(f"Stop Loss:  {trade['sl']:.5f} ({trade['sl_pips']:.1f} pips)\n")
                f.write(f"Take Profit:{trade['tp']:.5f} ({trade['tp_pips']:.1f} pips)\n")
                f.write(f"Lot Size:   {trade['lot_size']}\n")
                f.write(f"Risk/Reward:{trade['risk_reward']:.2f}\n")
                f.write("-" * 40 + "\n")
                f.write("RAISONS DU TRADE:\n")
                for i, reason in enumerate(trade['reasons'], 1):
                    f.write(f"  {i}. {reason}\n")
                if trade.get('ticket'):
                    f.write(f"\nTicket MT5: {trade['ticket']}\n")
                f.write("\n\n")
        except Exception as e:
            logger.error(f"Error writing to txt log: {e}")
    
    def _log_to_console(self, trade: Dict):
        """Affiche le trade dans la console"""
        marker = "🟢" if trade['direction'] == 'BUY' else "🔴"
        logger.info("=" * 60)
        logger.info(f"{marker} TRADE EXÉCUTÉ - {trade['symbol']} {trade['direction']}")
        logger.info(f"   📅 {trade['date']} {trade['time']} UTC")
        logger.info(f"   📊 Stratégie: {trade['strategy']} (Confiance: {trade['confidence']:.1f}%)")
        logger.info(f"   💰 Entrée: {trade['entry_price']:.5f} | Lot: {trade['lot_size']}")
        logger.info(f"   🛑 SL: {trade['sl']:.5f} ({trade['sl_pips']:.1f} pips)")
        logger.info(f"   🎯 TP: {trade['tp']:.5f} ({trade['tp_pips']:.1f} pips)")
        logger.info(f"   📈 R/R: {trade['risk_reward']:.2f}")
        logger.info(f"   💡 Raisons: {', '.join(trade['reasons'][:3])}")
        logger.info("=" * 60)
    
    def get_trades_today(self) -> List[Dict]:
        """Retourne les trades du jour"""
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        return [t for t in self.trades if t['date'] == today]
    
    def get_stats(self) -> Dict:
        """Retourne des statistiques sur les trades"""
        if not self.trades:
            return {"total": 0}
        
        today_trades = self.get_trades_today()
        
        return {
            "total": len(self.trades),
            "today": len(today_trades),
            "by_symbol": self._count_by_key("symbol"),
            "by_strategy": self._count_by_key("strategy"),
            "by_direction": self._count_by_key("direction"),
            "avg_rr": sum(t['risk_reward'] for t in self.trades) / len(self.trades)
        }
    
    def _count_by_key(self, key: str) -> Dict[str, int]:
        """Compte les trades par une clé donnée"""
        counts = {}
        for t in self.trades:
            val = t.get(key, "Unknown")
            counts[val] = counts.get(val, 0) + 1
        return counts


# Instance globale
executed_trades_logger = ExecutedTradesLogger()
