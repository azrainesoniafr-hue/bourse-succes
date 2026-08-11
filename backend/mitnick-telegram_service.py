"""
Telegram Service for Trading Bot
Sends formatted trading signals to Telegram with rich formatting
"""

import requests
import logging
from typing import Dict, Optional, Any
from datetime import datetime

from config.settings import get_settings

logger = logging.getLogger(__name__)

class TelegramService:
    def __init__(self):
        self.settings = get_settings()
        self.bot_token = self.settings.telegram_bot_token
        # Group IDs are negative numbers, convert to int for proper handling
        chat_id_str = self.settings.telegram_chat_id
        try:
            self.chat_id = int(chat_id_str) if chat_id_str else None
        except ValueError:
            logger.error(f"Invalid TELEGRAM_CHAT_ID format: {chat_id_str}")
            self.chat_id = None
        self.base_url = self.settings.telegram_api_base
        
    def is_configured(self) -> bool:
        """Check if Telegram credentials are configured"""
        return bool(self.bot_token and self.chat_id is not None)
    
    def format_signal_message(self, log: Dict[str, Any]) -> str:
        """Format signal log data into a nicely formatted Telegram message"""
        
        # Extract data
        symbol = log.get('symbol', 'N/A')
        signal = log.get('signal', 'N/A')
        strategy = log.get('strategy_name', 'N/A')
        timeframe = log.get('timeframe', 'M15')
        current_price = log.get('current_price', 0.0)
        entry_price = log.get('entry_price') or current_price
        stop_loss = log.get('stop_loss_price', 0.0)
        take_profit = log.get('take_profit_price', 0.0)
        rr_ratio = log.get('rr_ratio', 0.0)
        lot_size = log.get('lot_size', 0.0)
        executed = log.get('signal_executed', False)
        reason = log.get('reason', '')
        timestamp = log.get('timestamp', datetime.now().isoformat())
        
        # Format timestamp
        try:
            if isinstance(timestamp, str):
                dt = datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
            else:
                dt = timestamp
            time_str = dt.strftime('%Y-%m-%d %H:%M:%S UTC')
        except:
            time_str = str(timestamp)
        
        # Signal emoji
        signal_emoji = {
            'BUY': '🟢',
            'SELL': '🔴',
            'HOLD': '⚪️'
        }.get(signal, '🔵')
        
        # Status emoji
        status_emoji = '✅' if executed else '❌'
        
        # Calculate risk/reward distances
        if stop_loss and take_profit:
            if signal == 'BUY':
                risk_pips = abs(entry_price - stop_loss)
                reward_pips = abs(take_profit - entry_price)
            else:
                risk_pips = abs(stop_loss - entry_price)
                reward_pips = abs(entry_price - take_profit)
        else:
            risk_pips = 0
            reward_pips = 0
        
        # Build message with Telegram formatting (HTML)
        message = f"""
<b>📊 TRADING SIGNAL</b>

{signal_emoji} <b>{signal}</b> {symbol}
{status_emoji} <b>Status:</b> {'EXECUTED' if executed else 'NOT EXECUTED'}

<b>━━━━━━━━━━━━━━━━━━━━</b>
<b>📈 SIGNAL ANALYSIS</b>
<b>━━━━━━━━━━━━━━━━━━━━</b>

<b>🎯 Strategy:</b> <code>{strategy}</code>
<b>⏰ Timeframe:</b> <code>{timeframe}</code>
<b>💰 Price:</b> <code>{entry_price:.5f}</code>
<b>🕐 Time:</b> <code>{time_str}</code>

<b>━━━━━━━━━━━━━━━━━━━━</b>
<b>🎲 RISK/REWARD</b>
<b>━━━━━━━━━━━━━━━━━━━━</b>

<b>🛑 Stop Loss:</b> <code>{stop_loss:.5f}</code>
<b>🎯 Take Profit:</b> <code>{take_profit:.5f}</code>
<b>📊 RR Ratio:</b> <code>{rr_ratio:.2f}:1</code>
<b>💼 Lot Size:</b> <code>{lot_size:.2f}</code>

<b>📏 Risk:</b> <code>{risk_pips:.5f}</code> ({risk_pips*10000:.1f} pips)
<b>📏 Reward:</b> <code>{reward_pips:.5f}</code> ({reward_pips*10000:.1f} pips)
"""
        
        # Add indicators if available
        indicators = log.get('indicators_snapshot', {})
        if indicators:
            message += "\n<b>━━━━━━━━━━━━━━━━━━━━</b>\n"
            message += "<b>📊 INDICATORS</b>\n"
            message += "<b>━━━━━━━━━━━━━━━━━━━━</b>\n\n"
            
            # Group indicators by type
            ma_indicators = {k: v for k, v in indicators.items() if 'ma_' in k.lower() or 'ema' in k.lower()}
            structure_indicators = {k: v for k, v in indicators.items() if any(x in k.lower() for x in ['bos', 'choch', 'fvg', 'ob', 'liquidity'])}
            other_indicators = {k: v for k, v in indicators.items() if k not in ma_indicators and k not in structure_indicators}
            
            if ma_indicators:
                for key, value in list(ma_indicators.items())[:5]:
                    if value is not None:
                        message += f"<b>{key}:</b> <code>{value:.5f}</code>\n"
            
            if structure_indicators:
                for key, value in list(structure_indicators.items())[:5]:
                    if value is not None:
                        message += f"<b>{key}:</b> <code>{value:.5f}</code>\n"
            
            if other_indicators:
                for key, value in list(other_indicators.items())[:3]:
                    if value is not None:
                        message += f"<b>{key}:</b> <code>{value:.5f}</code>\n"
        
        # Add bot logic/reason
        if reason:
            message += "\n<b>━━━━━━━━━━━━━━━━━━━━</b>\n"
            message += "<b>🤖 BOT LOGIC</b>\n"
            message += "<b>━━━━━━━━━━━━━━━━━━━━</b>\n\n"
            message += f"<i>{reason}</i>\n"
        
        return message.strip()
    
    def send_message(self, text: str) -> bool:
        """Send a text message to Telegram (supports groups and private chats)"""
        if not self.is_configured():
            logger.error("Telegram not configured (missing BOT_TOKEN or CHAT_ID)")
            return False
        
        try:
            url = f"{self.base_url}/sendMessage"
            # chat_id as int handles both groups (negative) and private chats (positive)
            payload = {
                'chat_id': self.chat_id,  # Already an int (can be negative for groups)
                'text': text,
                'parse_mode': 'HTML',
                'disable_web_page_preview': True
            }
            
            logger.info(f"📤 Sending to Telegram (chat_id: {self.chat_id}, url: {url[:50]}...)")
            logger.debug(f"Message length: {len(text)} chars")
            
            response = requests.post(url, json=payload, timeout=10)
            
            # Log response details
            logger.info(f"📡 Telegram API response: {response.status_code}")
            
            if response.status_code != 200:
                logger.error(f"❌ Telegram API error: {response.status_code}")
                logger.error(f"   Response body: {response.text}")
                return False
            
            response.raise_for_status()
            
            chat_type = "group" if self.chat_id < 0 else "private chat"
            logger.info(f"✅ Message sent to Telegram {chat_type} (ID: {self.chat_id})")
            return True
            
        except requests.exceptions.RequestException as e:
            logger.error(f"❌ Failed to send Telegram message: {e}")
            if hasattr(e, 'response') and e.response is not None:
                try:
                    error_data = e.response.json()
                    logger.error(f"   Telegram error: {error_data}")
                except:
                    logger.error(f"   Response text: {e.response.text}")
            return False
    
    def send_signal_analysis(self, log: Dict[str, Any]) -> bool:
        """Send formatted signal analysis to Telegram"""
        message = self.format_signal_message(log)
        return self.send_message(message)
    
    def send_photo(self, photo_bytes: bytes, caption: str = "") -> bool:
        """Send a photo to Telegram (supports groups and private chats)"""
        if not self.is_configured():
            logger.error("Telegram not configured (missing BOT_TOKEN or CHAT_ID)")
            return False
        
        try:
            url = f"{self.base_url}/sendPhoto"
            files = {'photo': ('chart.png', photo_bytes, 'image/png')}
            # chat_id as int handles both groups (negative) and private chats (positive)
            data = {
                'chat_id': str(self.chat_id),  # Convert to string for multipart/form-data
                'caption': caption,
                'parse_mode': 'HTML'
            }
            
            response = requests.post(url, files=files, data=data, timeout=30)
            response.raise_for_status()
            
            chat_type = "group" if self.chat_id < 0 else "private chat"
            logger.info(f"✅ Photo sent to Telegram {chat_type} (ID: {self.chat_id})")
            return True
            
        except requests.exceptions.RequestException as e:
            logger.error(f"❌ Failed to send Telegram photo: {e}")
            if hasattr(e, 'response') and e.response is not None:
                logger.error(f"   Response: {e.response.text}")
            return False


# Global instance
telegram_service = TelegramService()
