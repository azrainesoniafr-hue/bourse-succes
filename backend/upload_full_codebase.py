"""
Upload COMPLET du codebase vers AnythingLLM (sauf fichiers inutiles).
À lancer UNE SEULE FOIS au début.
"""

import requests
import os
import time
from pathlib import Path

CODE_ANALYSIS_API_KEY = "YQ98YWA-EFNMXPD-J3YJR1G-Y313RNQ"
ANYTHINGLLM_URL = "http://127.0.0.1:3001"
WORKSPACE_SLUG = "code-analysis"

# Fichiers/dossiers à EXCLURE
EXCLUDE_PATTERNS = [
    'venv',
    '__pycache__',
    '.git',
    '.pt',  # Modèles PyTorch (38.5 MB inutiles)
    '.pyc',
    'node_modules',
    'files_list.txt',
    'structure.txt',
    'structure_detailed.txt',
    'server_output.log',
    'test_api_quick.py',
    'test_config.py',
    'upload_full_codebase.py',  # Ne pas s'uploader soi-même
    'auto_sync_daemon.py'
]

def should_exclude(file_path):
    """Vérifie si un fichier doit être exclu."""
    file_str = str(file_path)
    for pattern in EXCLUDE_PATTERNS:
        if pattern in file_str:
            return True
    return False

def upload_file(file_path, api_key):
    """Upload un fichier."""
    url = f"{ANYTHINGLLM_URL}/api/v1/workspace/{WORKSPACE_SLUG}/upload"
    headers = {"Authorization": f"Bearer {api_key}"}
    
    relative_path = file_path.replace(os.getcwd() + os.sep, "")
    size_kb = os.path.getsize(file_path) / 1024
    
    print(f"📤 {relative_path} ({size_kb:.1f} KB)... ", end="", flush=True)
    
    try:
        with open(file_path, 'rb') as f:
            # Utiliser le path relatif comme nom pour garder la structure
            files = {'file': (relative_path, f, 'text/plain')}
            response = requests.post(url, headers=headers, files=files, timeout=120)
            
            if response.status_code == 200:
                print("✅")
                return True
            else:
                print(f"❌ {response.status_code}")
                print(f"   Response: {response.text[:100]}")
                return False
    except Exception as e:
        print(f"❌ {e}")
        return False

def upload_full_codebase(api_key):
    """Upload TOUT le code (sauf exclusions)."""
    
    print("🚀 UPLOAD COMPLET DU CODEBASE\n")
    print("📦 Exclusions :", ", ".join(EXCLUDE_PATTERNS), "\n")
    
    all_files = []
    total_size = 0
    
    # Scanner tous les fichiers
    for root, dirs, files in os.walk("."):
        # Exclure les dossiers
        dirs[:] = [d for d in dirs if not any(ex in d for ex in EXCLUDE_PATTERNS)]
        
        for file in files:
            file_path = os.path.join(root, file)
            
            if not should_exclude(file_path):
                # Seulement les fichiers texte (code)
                if file.endswith(('.py', '.txt', '.md', '.json', '.yaml', '.yml', '.env')):
                    all_files.append(file_path)
                    total_size += os.path.getsize(file_path) / 1024
    
    print(f"📊 Trouvé : {len(all_files)} fichiers | {total_size:.1f} KB ({total_size/1024:.2f} MB)\n")
    
    confirm = input("🔍 Continuer l'upload ? (y/n): ")
    if confirm.lower() != 'y':
        print("❌ Upload annulé")
        return
    
    print("\n⏳ Upload en cours (peut prendre 10-20 minutes)...\n")
    
    success = 0
    failed = []
    
    for i, file_path in enumerate(all_files, 1):
        print(f"[{i}/{len(all_files)}] ", end="")
        if upload_file(file_path, api_key):
            success += 1
        else:
            failed.append(file_path)
        time.sleep(1)  # Pause 1 sec entre uploads
    
    print(f"\n✅ Upload terminé : {success}/{len(all_files)} fichiers")
    
    if failed:
        print(f"\n⚠️  {len(failed)} fichiers échoués :")
        for f in failed[:10]:  # Afficher max 10
            print(f"   - {f}")
    
    print(f"\n⏳ Attends 10-15 minutes pour l'indexation RAG complète...")
    print(f"\n💡 Vérifie dans AnythingLLM → Documents")

if __name__ == "__main__":
    # Utiliser la clé définie en haut du script
    upload_full_codebase(CODE_ANALYSIS_API_KEY)
