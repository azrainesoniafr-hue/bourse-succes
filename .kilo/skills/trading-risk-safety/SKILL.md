---
name: trading-risk-safety
description: Trading bot safety & risk management — obligatoire pour tout code financier
---

# Trading Risk & Safety Skill

Ce skill est **obligatoire** pour tout code touchant à l'argent réel.

## Règles absolues

### Argent réel en jeu
- Ce bot trade avec des fonds MT5 réels ou paper-trading.
- Une erreur de sizing, stop-loss, ou leverage = perte financière directe.
- **Qualité > Vitesse** à chaque modification.

### Ne JAMAIS modifier sans confirmation explicite
Tout paramètre financier doit être confirmé par l'utilisateur :
- `DEFAULT_RISK_PER_TRADE` (actuellement 0.5%)
- `MAX_POSITIONS` (actuellement 3)
- `MAX_CORRELATION` (actuellement 0.7)
- Leverage, lot size, stop-loss, take-profit
- Fichiers `secrets.env`, `.env`, `backend/.env`

### Workflow avant modification financière
1. Lire le fichier de configuration concerné
2. Lire tous les fichiers qui utilisent ce paramètre
3. Expliquer l'impact du changement
4. Attendre confirmation
5. Modifier et tester

### Vérifications obligatoires avant exécution
Quand `USE_REAL_MT5=true` (docker-compose.yml ligne 39) :
- **Doubler la prudence** sur toute modification
- Vérifier que le backtest est OK avant de passer en live
- Toujours expliquer le risque avant de toucher du code trading

### Fichiers sensibles (lire avant modification)
- `backend/config/settings.py` — paramètres risque
- `backend/trading/risk_manager.py` — logique de sizing
- `backend/trading/trade_executor.py` — exécution ordres
- `backend/FTMO_SMC_ICT_BEST.py` — stratégie principale
- `docker-compose.yml` — `USE_REAL_MT5`
- `secrets.env`, `backend/.env` — **NE JAMAIS MODIFIER** sans demande explicite

### Signaux d'alerte
Si une demande implique :
- ↑ risque ou leverage
- ↑ nombre de positions simultanées
- Désactiver un stop-loss ou take-profit
- Passer `USE_REAL_MT5` à `true`

→ **Arrêter et demander confirmation explicite avant toute action.**