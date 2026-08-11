"""
Telegram Notifier - Envoie des notifications pour les trades
"""

import logging
import aiohttp
from typing import Dict, Optional
from datetime import datetime

from config.settings import get_settings

logger = logging.getLogger(__name__)


class TelegramNotifier:
    """Gestionnaire de notifications Telegram pour les trades"""

    def __init__(self, bot_token: str, chat_id: str, base_url: str = ""):
        """
        Initialise le notifier Telegram

        Args:
            bot_token: Token du bot Telegram
            chat_id: ID du chat/groupe Telegram
            base_url: URL de base de l'API Telegram déjà résolue par la configuration
        """
        self.bot_token = bot_token.strip()
        self.chat_id = chat_id.strip()
        self.base_url = base_url.rstrip("/")
        self.enabled = bool(self.bot_token and self.chat_id and self.base_url)
        
        if self.enabled:
            logger.info(f"✅ Telegram Notifier activé (Chat ID: {chat_id})")
        else:
            logger.warning("⚠️ Telegram Notifier désactivé (token ou chat_id manquant)")
    
    async def send_message(self, text: str, parse_mode: str = "HTML") -> bool:
        """
        Envoie un message Telegram
        
        Args:
            text: Texte du message
            parse_mode: Mode de parsing ("HTML" ou "Markdown")
            
        Returns:
            True si succès
        """
        if not self.enabled:
            logger.debug("Telegram désactivé - message non envoyé")
            return False
        
        try:
            url = f"{self.base_url}/sendMessage"
            payload = {
                "chat_id": self.chat_id,
                "text": text,
                "parse_mode": parse_mode,
                "disable_web_page_preview": True
            }
            
            async with aiohttp.ClientSession() as session:
                async with session.post(url, json=payload, timeout=10) as response:
                    if response.status == 200:
                        logger.debug("✅ Message Telegram envoyé")
                        return True
                    else:
                        error_text = await response.text()
                        logger.error(f"❌ Erreur Telegram ({response.status}): {error_text}")
                        return False
                        
        except Exception as e:
            logger.error(f"❌ Erreur envoi Telegram: {e}")
            return False
    
    async def send_trade_notification(self, signal: str, symbol: str, strategy_name: str,
                                      entry_price: float, stop_loss: float, take_profit: float,
                                      lot_size: float, reasons: list = None,
                                      sl_tp_details: Optional[Dict] = None) -> bool:
        """
        Envoie une notification de trade avec tous les détails
        
        Args:
            signal: "BUY" ou "SELL"
            symbol: Symbole tradé
            strategy_name: Nom de la stratégie
            entry_price: Prix d'entrée
            stop_loss: Stop Loss
            take_profit: Take Profit (ou TP1 si TP partiels)
            lot_size: Taille de la position
            reasons: Liste des raisons du trade
            sl_tp_details: Détails supplémentaires (TP partiels, RR, etc.)
            
        Returns:
            True si succès
        """
        if not self.enabled:
            return False
        
        try:
            # Emoji selon le signal
            emoji = "🟢" if signal == "BUY" else "🔴"
            direction = "ACHAT" if signal == "BUY" else "VENTE"
            
            # Calcul du Risk/Reward
            if signal == "BUY":
                sl_distance = abs(entry_price - stop_loss)
                tp_distance = abs(take_profit - entry_price)
            else:
                sl_distance = abs(stop_loss - entry_price)
                tp_distance = abs(entry_price - take_profit)
            
            rr_ratio = tp_distance / sl_distance if sl_distance > 0 else 0
            
            # Construction du message
            message = f"""
{emoji} <b>NOUVEAU TRADE {direction}</b> {emoji}

📊 <b>Symbole:</b> {symbol}
⚙️ <b>Stratégie:</b> {strategy_name}
🕐 <b>Heure:</b> {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}

💰 <b>DÉTAILS DU TRADE:</b>
━━━━━━━━━━━━━━━━━━━━━━
📍 <b>Entry:</b> {entry_price:.5f}
🛡️ <b>Stop Loss:</b> {stop_loss:.5f}
🎯 <b>Take Profit:</b> {take_profit:.5f}
📦 <b>Volume:</b> {lot_size:.2f} lots

📊 <b>Risk/Reward:</b> 1:{rr_ratio:.2f}
"""
            
            # Ajouter les raisons du trade
            if reasons and len(reasons) > 0:
                message += f"""
📝 <b>RAISONS DU TRADE:</b>
━━━━━━━━━━━━━━━━━━━━━━
"""
                for i, reason in enumerate(reasons[:5], 1):
                    # Nettoyer les emojis pour HTML
                    clean_reason = reason.replace('<', '&lt;').replace('>', '&gt;')
                    message += f"{i}. {clean_reason}\n"
            
            # Ajouter sources SL/TP si disponibles
            if sl_tp_details:
                sl_source = sl_tp_details.get('sl_source', 'N/A')
                tp_source = sl_tp_details.get('tp_source', 'N/A')
                
                message += f"""
🔍 <b>SOURCES:</b>
━━━━━━━━━━━━━━━━━━━━━━
  • SL: {sl_source}
  • TP: {tp_source}
"""
            
            message += f"""
━━━━━━━━━━━━━━━━━━━━━━
✅ Trade exécuté avec succès
"""
            
            # Envoyer le message
            return await self.send_message(message, parse_mode="HTML")
            
        except Exception as e:
            logger.error(f"❌ Erreur création notification trade: {e}")
            return False
    
    async def send_position_closed_notification(self, ticket: int, symbol: str, signal: str,
                                                entry_price: float, exit_price: float,
                                                profit: float, reason: str = "TP") -> bool:
        """
        Envoie une notification quand une position est complètement fermée
        
        Args:
            ticket: Ticket
            symbol: Symbole
            signal: "BUY" ou "SELL"
            entry_price: Prix d'entrée
            exit_price: Prix de sortie
            profit: Profit réalisé
            reason: Raison de la fermeture
            
        Returns:
            True si succès
        """
        if not self.enabled:
            return False
        
        try:
            emoji = "🏁"
            direction = "ACHAT" if signal == "BUY" else "VENTE"
            profit_emoji = "✅" if profit > 0 else "❌"
            
            message = f"""
{emoji} <b>POSITION FERMÉE</b> {emoji}

📊 <b>Position #{ticket}</b>
💱 <b>Symbole:</b> {symbol}
📍 <b>Direction:</b> {direction}

💰 <b>RÉSULTAT:</b>
━━━━━━━━━━━━━━━━━━━━━━
📍 Entry: {entry_price:.5f}
🚪 Exit: {exit_price:.5f}
{profit_emoji} Profit: {profit:+.2f}€

📝 Raison: {reason}

━━━━━━━━━━━━━━━━━━━━━━
🕐 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
"""
            
            return await self.send_message(message, parse_mode="HTML")
            
        except Exception as e:
            logger.error(f"❌ Erreur notification fermeture: {e}")
            return False
    
    async def test_connection(self) -> bool:
        """
        Teste la connexion Telegram
        
        Returns:
            True si la connexion fonctionne
        """
        if not self.enabled:
            logger.warning("Telegram non configuré")
            return False
        
        try:
            test_message = f"""
🤖 <b>Test Connexion Telegram</b>

✅ Le bot de trading est connecté !

🕐 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
"""
            success = await self.send_message(test_message)
            if success:
                logger.info("✅ Test Telegram réussi")
            return success
            
        except Exception as e:
            logger.error(f"❌ Test Telegram échoué: {e}")
            return False


# Instance globale
_settings = get_settings()
telegram_notifier = TelegramNotifier(
    bot_token=_settings.telegram_bot_token,
    chat_id=_settings.telegram_chat_id,
    base_url=_settings.telegram_api_base,
)




