"""
Prépare tous les fichiers à uploader dans un dossier séparé.
Ensuite tu drag & drop ce dossier dans AnythingLLM Desktop.
"""

import os
import shutil
from pathlib import Path

# Dossier de destination
OUTPUT_FOLDER = "anythingllm_upload"

# Fichiers/dossiers à EXCLURE
EXCLUDE_PATTERNS = [
    'venv',
    '__pycache__',
    '.git',
    '.pt',  # Modèles PyTorch (38.5 MB)
    '.pyc',
    'node_modules',
    'files_list.txt',
    'structure.txt',
    'structure_detailed.txt',
    'server_output.log',
    'test_api_quick.py',
    'test_config.py',
    'upload_full_codebase.py',
    'auto_sync_daemon.py',
    'prepare_files_for_upload.py',  # Ce script lui-même
    'anythingllm_upload'  # Le dossier de sortie
]

def should_exclude(file_path):
    """Vérifie si un fichier doit être exclu."""
    file_str = str(file_path)
    for pattern in EXCLUDE_PATTERNS:
        if pattern in file_str:
            return True
    return False

def prepare_files():
    """Copie tous les fichiers pertinents dans un dossier."""
    
    print("📦 PRÉPARATION DES FICHIERS POUR ANYTHINGLLM\n")
    print("📂 Dossier de sortie :", OUTPUT_FOLDER)
    print("🚫 Exclusions :", ", ".join(EXCLUDE_PATTERNS[:5]), "...\n")
    
    # Supprimer l'ancien dossier s'il existe
    if os.path.exists(OUTPUT_FOLDER):
        print(f"🗑️  Suppression de l'ancien dossier {OUTPUT_FOLDER}...")
        shutil.rmtree(OUTPUT_FOLDER)
    
    # Créer le nouveau dossier
    os.makedirs(OUTPUT_FOLDER)
    
    files_copied = []
    total_size = 0
    
    # Scanner et copier les fichiers
    for root, dirs, files in os.walk("."):
        # Exclure les dossiers inutiles
        dirs[:] = [d for d in dirs if not any(ex in d for ex in EXCLUDE_PATTERNS)]
        
        for file in files:
            file_path = os.path.join(root, file)
            
            if not should_exclude(file_path):
                # Seulement les fichiers texte (code)
                if file.endswith(('.py', '.txt', '.md', '.json', '.yaml', '.yml', '.env')):
                    
                    # Calculer le chemin de destination (garder la structure)
                    relative_path = file_path.replace("." + os.sep, "")
                    dest_path = os.path.join(OUTPUT_FOLDER, relative_path)
                    
                    # Créer les sous-dossiers si nécessaire
                    dest_dir = os.path.dirname(dest_path)
                    os.makedirs(dest_dir, exist_ok=True)
                    
                    # Copier le fichier
                    try:
                        shutil.copy2(file_path, dest_path)
                        size_kb = os.path.getsize(file_path) / 1024
                        files_copied.append((relative_path, size_kb))
                        total_size += size_kb
                        print(f"✅ {relative_path} ({size_kb:.1f} KB)")
                    except Exception as e:
                        print(f"❌ Erreur copie {relative_path}: {e}")
    
    # Résumé
    print(f"\n{'='*60}")
    print(f"✅ PRÉPARATION TERMINÉE")
    print(f"{'='*60}")
    print(f"📊 Fichiers copiés : {len(files_copied)}")
    print(f"📦 Taille totale : {total_size:.1f} KB ({total_size/1024:.2f} MB)")
    print(f"📂 Dossier : {os.path.abspath(OUTPUT_FOLDER)}")
    
    print(f"\n{'='*60}")
    print(f"🎯 PROCHAINES ÉTAPES")
    print(f"{'='*60}")
    print(f"1. Ouvre AnythingLLM Desktop")
    print(f"2. Va dans le workspace 'Code Analysis'")
    print(f"3. Clique sur 📎 (Documents/Upload)")
    print(f"4. Drag & drop le dossier : {os.path.abspath(OUTPUT_FOLDER)}")
    print(f"5. Attends 10-15 min pour l'indexation")
    print(f"\n💡 Ou drag & drop les fichiers directement (sans le dossier)")

if __name__ == "__main__":
    prepare_files()
