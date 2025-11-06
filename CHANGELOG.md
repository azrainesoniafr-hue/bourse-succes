# Changelog - Modifications Bot Trading

## [2025-11-06] - Lancement Automatique MT5

### ✨ Nouvelles Fonctionnalités

1. **Lancement Automatique de MetaTrader 5**
   - Le bridge service détecte automatiquement si MT5 est en cours d'exécution
   - Lance MT5 automatiquement s'il n'est pas démarré
   - Recherche MT5 dans les emplacements standards (Program Files)

2. **Auto-connexion au Démarrage**
   - Le bridge service charge les credentials depuis `secrets.env`
   - Se connecte automatiquement à MT5 au démarrage
   - Plus besoin de se connecter manuellement

3. **Mise à jour des Credentials MT5**
   - Login: 1511983419
   - Server: FTMO-Demo
   - Password: Configuré dans secrets.env

### 🔧 Modifications Techniques

- **mt5_bridge_service.py**:
  - Ajout de `find_mt5_terminal()` pour localiser l'exécutable MT5
  - Ajout de `is_mt5_running()` pour vérifier si MT5 est actif
  - Ajout de `launch_mt5()` pour lancer MT5 automatiquement
  - Ajout de `auto_connect_mt5()` pour connexion automatique
  - Chargement des credentials depuis `secrets.env` avec `python-dotenv`

- **requirements_windows.txt**:
  - Ajout de `python-dotenv==1.2.1`
  - Ajout de `fastapi==0.115.0`
  - Ajout de `uvicorn==0.32.0`

### 📝 Notes Importantes

- Le fichier `secrets.env` contient les credentials sensibles et n'est PAS versionné (ignoré par .gitignore)
- Les credentials doivent être configurés dans `secrets.env` avec les variables:
  - `MT5_LOGIN=1511983419`
  - `MT5_PASSWORD=votre_mot_de_passe`
  - `MT5_SERVER=FTMO-Demo`

### ✅ Tests Effectués

- ✅ Lancement automatique de MT5: **Réussi**
- ✅ Auto-connexion au démarrage: **Réussi**
- ✅ Test de connexion via API: **Réussi**
- ✅ Test d'ordre de trading réel: **Réussi** (Order ID: 343464121)

### 🚀 Utilisation

1. Lancer le bot avec `STANDARD-LAUNCH.bat`
2. Le bridge service va automatiquement:
   - Détecter si MT5 est lancé
   - Lancer MT5 si nécessaire
   - Se connecter avec les credentials de `secrets.env`
3. Le bot est prêt à trader!

