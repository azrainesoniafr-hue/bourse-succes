# 📦 Guide d'Installation MSI-Meta5

## 🪟 Installation sur Windows

### Étape 1 : Installer les Prérequis

#### 1.1 Python 3.10+
1. Télécharger : [Python 3.10 ou supérieur](https://www.python.org/downloads/)
2. **Important** : Cocher ☑️ "Add Python to PATH" pendant l'installation
3. Vérifier l'installation :
```cmd
python --version
```

#### 1.2 Node.js 16+
1. Télécharger : [Node.js LTS](https://nodejs.org/)
2. Installer avec les paramètres par défaut
3. Vérifier l'installation :
```cmd
node --version
npm --version
```

#### 1.3 MongoDB
1. Télécharger : [MongoDB Community Server](https://www.mongodb.com/try/download/community)
2. Installer avec les options par défaut
3. **Important** : Cocher ☑️ "Install MongoDB as a Service"
4. Vérifier le service :
   - Ouvrir "Services" (Win+R → `services.msc`)
   - Chercher "MongoDB Server"
   - Statut devrait être "En cours d'exécution"

#### 1.4 MetaTrader 5
1. Télécharger : [MetaTrader 5](https://www.metatrader5.com/fr/download)
2. Installer et lancer MT5
3. Activer l'API :
   - Outils → Options → Expert Advisors
   - Cocher ☑️ "Autoriser l'importation de DLL"
   - Cocher ☑️ "Autoriser le trading automatique"
   - Cocher ☑️ "Autoriser WebRequest pour les URL listées"

#### 1.5 Git (Optionnel)
1. Télécharger : [Git for Windows](https://git-scm.com/downloads)
2. Installer avec les paramètres par défaut

### Étape 2 : Télécharger le Projet

#### Option A : Avec Git
```cmd
git clone <votre-repo-url>
cd MSI-Meta5
```

#### Option B : Téléchargement direct
1. Télécharger le ZIP du projet
2. Extraire dans un dossier (ex: `C:\MSI-Meta5`)
3. Ouvrir le terminal dans ce dossier :
   - Shift + Clic droit → "Ouvrir PowerShell ici"

### Étape 3 : Lancer l'Application

**SIMPLE** : Double-cliquer sur **`launch.bat`**

Ou depuis le terminal :
```cmd
launch.bat
```

Le script va automatiquement :
- ✅ Vérifier MongoDB
- ✅ Créer un environnement virtuel Python
- ✅ Installer toutes les dépendances backend
- ✅ Installer toutes les dépendances frontend
- ✅ Démarrer le backend (port 8001)
- ✅ Démarrer le frontend (port 3000)
- ✅ Ouvrir le navigateur sur http://localhost:3000

### Étape 4 : Configurer MT5

1. **Dans l'application web** → Settings
2. **Remplir les credentials** :
   - Account Number : `1511983419`
   - Password : `3hGpiS!JZ!5!`
   - Server : `FTMO-Demo`
3. **Cliquer** sur "Test Connection"
4. **Vérifier** l'indicateur "MT5 Connected" (vert)

### Étape 5 : Arrêter l'Application

#### Option 1 : Via les fenêtres
- Fermer les fenêtres de terminal "Backend" et "Frontend"

#### Option 2 : Via le script
Double-cliquer sur **`stop.bat`**

---

## 🐧 Installation sur Linux (Ubuntu/Debian)

### Étape 1 : Installer les Prérequis

```bash
# Mettre à jour le système
sudo apt update && sudo apt upgrade -y

# Installer Python 3.10+
sudo apt install python3 python3-pip python3-venv -y

# Installer Node.js et npm
curl -fsSL https://deb.nodesource.com/setup_18.x | sudo -E bash -
sudo apt install nodejs -y

# Installer MongoDB
wget -qO - https://www.mongodb.org/static/pgp/server-6.0.asc | sudo apt-key add -
echo "deb [ arch=amd64,arm64 ] https://repo.mongodb.org/apt/ubuntu $(lsb_release -cs)/mongodb-org/6.0 multiverse" | sudo tee /etc/apt/sources.list.d/mongodb-org-6.0.list
sudo apt update
sudo apt install mongodb-org -y

# Démarrer MongoDB
sudo systemctl start mongod
sudo systemctl enable mongod

# Installer Git
sudo apt install git -y
```

### Étape 2 : Télécharger le Projet

```bash
git clone <votre-repo-url>
cd MSI-Meta5
```

### Étape 3 : Lancer l'Application

```bash
# Rendre le script exécutable
chmod +x launch.sh

# Lancer l'application
./launch.sh
```

### Étape 4 : Arrêter l'Application

```bash
# Option 1 : Ctrl+C dans le terminal

# Option 2 : Via le script
chmod +x stop.sh
./stop.sh
```

---

## 🍎 Installation sur macOS

### Étape 1 : Installer Homebrew (si pas installé)

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
```

### Étape 2 : Installer les Prérequis

```bash
# Installer Python 3
brew install python@3.10

# Installer Node.js
brew install node

# Installer MongoDB
brew tap mongodb/brew
brew install mongodb-community

# Démarrer MongoDB
brew services start mongodb-community

# Installer Git
brew install git
```

### Étape 3 : Télécharger le Projet

```bash
git clone <votre-repo-url>
cd MSI-Meta5
```

### Étape 4 : Lancer l'Application

```bash
# Rendre le script exécutable
chmod +x launch.sh

# Lancer l'application
./launch.sh
```

### Étape 5 : Arrêter l'Application

```bash
# Option 1 : Ctrl+C dans le terminal

# Option 2 : Via le script
./stop.sh
```

---

## 🔍 Vérification de l'Installation

### Backend
```bash
# Tester l'API
curl http://localhost:8001/api/

# Devrait retourner :
# {"message":"MSI-Meta5 Trading System API","version":"1.0.0"}
```

### Frontend
Ouvrir le navigateur : **http://localhost:3000**

Vous devriez voir :
- ✅ Dashboard avec 4 cartes de statistiques
- ✅ Sidebar avec navigation
- ✅ Indicateur "MT5 Connected" en bas

### MongoDB
```bash
# Linux/Mac
mongosh

# Windows
mongo

# Dans le shell MongoDB
show dbs
use msi_meta5_db
show collections
```

---

## ⚠️ Problèmes Courants

### 1. MongoDB ne démarre pas

**Windows :**
```cmd
net start MongoDB
```

**Linux :**
```bash
sudo systemctl start mongod
sudo systemctl status mongod
```

**Mac :**
```bash
brew services start mongodb-community
brew services list
```

### 2. Port 8001 déjà utilisé

**Windows :**
```cmd
netstat -ano | findstr :8001
taskkill /PID <PID> /F
```

**Linux/Mac :**
```bash
lsof -ti:8001 | xargs kill -9
```

### 3. Port 3000 déjà utilisé

**Windows :**
```cmd
netstat -ano | findstr :3000
taskkill /PID <PID> /F
```

**Linux/Mac :**
```bash
lsof -ti:3000 | xargs kill -9
```

### 4. Erreur "Module not found"

**Backend :**
```bash
cd backend
pip install -r requirements.txt
```

**Frontend :**
```bash
cd frontend
rm -rf node_modules package-lock.json  # Linux/Mac
# OU
rmdir /s /q node_modules  # Windows
del package-lock.json     # Windows

npm install
```

### 5. Python/Node pas trouvé

**Vérifier les installations :**
```bash
python --version
node --version
npm --version
```

Si commandes introuvables :
- **Réinstaller** en cochant "Add to PATH"
- **Redémarrer** le terminal/l'ordinateur

---

## 📝 Configuration Manuelle (Avancée)

### Backend (.env)
```env
MONGO_URL="mongodb://localhost:27017"
DB_NAME="msi_meta5_db"
CORS_ORIGINS="*"
```

### Frontend (.env)
```env
REACT_APP_BACKEND_URL=http://localhost:8001
```

### Lancement Manuel

**Terminal 1 - Backend :**
```bash
cd backend
python -m venv venv

# Windows
venv\Scripts\activate

# Linux/Mac
source venv/bin/activate

pip install -r requirements.txt
python -m uvicorn server:app --host 0.0.0.0 --port 8001 --reload
```

**Terminal 2 - Frontend :**
```bash
cd frontend
npm install
npm start
```

---

## ✅ Liste de Contrôle Post-Installation

- [ ] Python installé et dans le PATH
- [ ] Node.js installé et dans le PATH
- [ ] MongoDB installé et service démarré
- [ ] MetaTrader 5 installé (Windows uniquement)
- [ ] Projet téléchargé/cloné
- [ ] `launch.bat` ou `launch.sh` exécuté
- [ ] Backend accessible sur http://localhost:8001
- [ ] Frontend accessible sur http://localhost:3000
- [ ] Aucune erreur dans les logs
- [ ] Dashboard s'affiche correctement
- [ ] MT5 credentials configurés dans Settings

---

## 🎓 Ressources Supplémentaires

- **Python** : https://docs.python.org/3/
- **Node.js** : https://nodejs.org/docs/
- **MongoDB** : https://docs.mongodb.com/
- **FastAPI** : https://fastapi.tiangolo.com/
- **React** : https://react.dev/
- **MetaTrader 5** : https://www.mql5.com/en/docs/integration/python_metatrader5

---

**Bon Trading ! 📈💰**