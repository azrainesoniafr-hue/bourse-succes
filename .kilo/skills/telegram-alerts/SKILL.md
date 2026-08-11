---
name: telegram-alerts
description: Telegram notifications — signal alerts, risk warnings, drawdown alerts, execution reports
---

# Telegram Alerts Skill

## Service implémenté

### mitnick-telegram_service.py
```python
class TelegramService:
    def is_configured() -> bool
    # Vérifie si bot_token et chat_id sont configurés

    def format_signal_message(log: Dict) -> str
    # Formate un message de signal avec emoji

    def send_message(text: str) -> bool
    # Envoie un message via API Telegram

    def send_signal_alert(signal: Dict) -> bool
    # Envoie une alerte de signal formatée

    def send_risk_alert(message: str, level: str) -> bool
    # Envoie une alerte de risque
```

## Format des messages

### Signal Alert
```
🟢 BUY EURUSD M15
━━━━━━━━━━━━━━━━━━━━━
Entry: 1.10550
SL: 1.10350 (20 pips)
TP: 1.11050 (50 pips)
RR: 2.5:1
Lot: 0.10
━━━━━━━━━━━━━━━━━━━━━
Strategy: SMC_ICT_LIQUIDITY
Timeframe: H4→M15→M5
Status: ✅ EXECUTED
```

### Risk Alert (Warning)
```
⚠️ RISK WARNING
━━━━━━━━━━━━━━━━━━━━━
Drawdown: 7.5% (limit: 10%)
Daily Loss: 4.8% (limit: 5%)
Positions: 3/3 max
━━━━━━━━━━━━━━━━━━━━━
Action: MONITOR CLOSELY
```

### Risk Alert (Danger)
```
🔴 DRAWDOWN DANGER
━━━━━━━━━━━━━━━━━━━━━
Drawdown: 9.2% (limit: 10%)
Account at risk!
━━━━━━━━━━━━━━━━━━━━━
Action: STOP TRADING
```

## Configuration

### Environment variables
```bash
TELEGRAM_BOT_TOKEN=123456789:ABCdefGHIjklMNOpqrsTUVwxyz
TELEGRAM_CHAT_ID=-1001234567890
ENABLE_TELEGRAM_BOT=true
```

### Settings (settings.py)
```python
telegram_bot_token: str = ""
telegram_chat_id: str = ""
enable_telegram_bot: bool = True

@telegram_notifications_enabled -> bool
@telegram_bot_enabled -> bool
```

## Triggers d'alertes

| Event | Level | Message |
|-------|-------|---------|
| Signal exécuté | INFO | Signal complet avec SL/TP |
| Drawdown > 50% max | WARNING | "Drawdown à X%, monitorer" |
| Drawdown > 80% max | DANGER | "Drawdown critique, risqué!" |
| Drawdown > limite | CRITICAL | "STOP TRADING IMMÉDIAT" |
| Daily loss > 80% | WARNING | "Daily loss warning" |
| Profit target atteint | SUCCESS | "Target atteint! Félicitations" |
| Position fermée | INFO | "Trade P/L: +X pips" |

## Fichiers clés
- `backend/mitnick-telegram_service.py` — service principal
- `backend/post_trade_notifier.py` — notifications post-trade
- `backend/mitnick-telegram_notifier.py` — notifier alternatif
- `backend/config/settings.py` — paramètres telegram