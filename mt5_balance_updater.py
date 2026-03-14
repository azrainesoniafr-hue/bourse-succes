"""
Script Windows pour récupérer le solde MT5 et mettre à jour le backend Docker
Ce script doit être exécuté sur Windows où MT5 est installé
"""
import sys
import os
import io

# Fix encoding for Windows console
if sys.stdout.encoding != 'utf-8':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

# Ajouter le chemin MT5 au PATH si nécessaire
# MT5 peut être dans plusieurs emplacements
import glob

mt5_paths = [
    r"C:\Program Files\MetaTrader",  # Chemin le plus commun
    r"C:\Program Files\MetaTrader 5",
    r"C:\Program Files (x86)\MetaTrader",
    r"C:\Program Files (x86)\MetaTrader 5",
]

# Chercher aussi dans Program Files
program_files = [
    os.environ.get('ProgramFiles', ''),
    os.environ.get('ProgramFiles(x86)', ''),
]

for pf in program_files:
    if pf:
        # Chercher MetaTrader dans Program Files
        for pattern in ['MetaTrader 5', 'MetaTrader']:
            path = os.path.join(pf, pattern)
            if os.path.exists(path) and path not in mt5_paths:
                mt5_paths.append(path)

# Chercher MetaTrader dans tous les dossiers possibles
found_mt5 = False
for mt5_path in mt5_paths:
    if os.path.exists(mt5_path):
        # Chercher le terminal.exe dans ce dossier
        terminal_path = os.path.join(mt5_path, 'terminal64.exe')
        if not os.path.exists(terminal_path):
            terminal_path = os.path.join(mt5_path, 'terminal.exe')
        
        if os.path.exists(terminal_path):
            os.environ['PATH'] = mt5_path + os.pathsep + os.environ['PATH']
            print(f"[OK] Found MT5 at: {mt5_path}")
            found_mt5 = True
            break

if not found_mt5:
    print("[WARNING] MT5 path not found, but continuing anyway...")
    print("   MT5 Python library should still work if MT5 is installed")

try:
    import MetaTrader5 as mt5
except ImportError:
    print("[ERROR] MetaTrader5 package not installed. Install it with: pip install MetaTrader5")
    sys.exit(1)

import requests
import json
from dotenv import load_dotenv

# Load environment variables from secrets.env
load_dotenv('secrets.env')

# Configuration
BACKEND_URL = "http://localhost:8001"  # URL du backend Docker
MT5_ACCOUNT = int(os.getenv('MT5_LOGIN', '0'))
MT5_PASSWORD = os.getenv('MT5_PASSWORD', '')
MT5_SERVER = os.getenv('MT5_SERVER', '')

def get_mt5_balance():
    """Récupère le solde depuis MT5"""
    try:
        # Initialiser MT5
        if not mt5.initialize():
            error = mt5.last_error()
            print(f"[ERROR] MT5 initialization failed: {error}")
            return None
        
        # Se connecter
        if not mt5.login(MT5_ACCOUNT, password=MT5_PASSWORD, server=MT5_SERVER):
            error = mt5.last_error()
            print(f"[ERROR] MT5 login failed: {error}")
            mt5.shutdown()
            return None
        
        # Récupérer les infos du compte
        account_info = mt5.account_info()
        if account_info:
            balance = float(account_info.balance)
            equity = float(account_info.equity)
            margin = float(account_info.margin)
            margin_free = float(account_info.margin_free)
            profit = float(account_info.profit)
            
            print(f"[SUCCESS] MT5 Connected!")
            print(f"   Account: {account_info.login}")
            print(f"   Server: {account_info.server}")
            print(f"   Balance: ${balance:,.2f}")
            print(f"   Equity: ${equity:,.2f}")
            print(f"   Margin: ${margin:,.2f}")
            print(f"   Free Margin: ${margin_free:,.2f}")
            print(f"   Profit: ${profit:,.2f}")
            
            mt5.shutdown()
            return balance
        
        mt5.shutdown()
        return None
        
    except Exception as e:
        print(f"[ERROR] Error getting MT5 balance: {e}")
        return None

def update_backend_balance(balance):
    """Met à jour le solde dans le backend Docker"""
    try:
        url = f"{BACKEND_URL}/api/mt5/update-balance"
        response = requests.post(url, json={"balance": balance}, timeout=5)
        
        if response.status_code == 200:
            data = response.json()
            if data.get("success"):
                print(f"[SUCCESS] Balance updated in backend: ${balance:,.2f}")
                return True
            else:
                print(f"[ERROR] Backend error: {data.get('error', 'Unknown error')}")
                return False
        else:
            print(f"[ERROR] Backend request failed: {response.status_code}")
            print(f"   Response: {response.text}")
            return False
            
    except requests.exceptions.ConnectionError:
        print(f"[ERROR] Cannot connect to backend at {BACKEND_URL}")
        print(f"   Make sure Docker backend is running!")
        return False
    except Exception as e:
        print(f"[ERROR] Error updating backend: {e}")
        return False

def main():
    print("=" * 60)
    print("MT5 Balance Updater")
    print("=" * 60)
    print(f"Connecting to MT5...")
    print(f"   Account: {MT5_ACCOUNT}")
    print(f"   Server: {MT5_SERVER}")
    print()
    
    # Récupérer le solde depuis MT5
    balance = get_mt5_balance()
    
    if balance is None:
        print("\n[ERROR] Failed to get balance from MT5")
        sys.exit(1)
    
    print()
    print(f"Updating backend at {BACKEND_URL}...")
    
    # Mettre à jour le backend
    if update_backend_balance(balance):
        print()
        print("=" * 60)
        print("[SUCCESS] Balance updated successfully!")
        print("=" * 60)
        sys.exit(0)
    else:
        print()
        print("=" * 60)
        print("[ERROR] FAILED to update backend")
        print("=" * 60)
        sys.exit(1)

if __name__ == "__main__":
    main()

