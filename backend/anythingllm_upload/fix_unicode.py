"""
Fix Unicode/Emoji Issues for Windows
Removes emoji characters from log messages to prevent encoding errors.
"""
import os
import re
from pathlib import Path

# Map emojis to ASCII equivalents
EMOJI_REPLACEMENTS = {
    '🚀': '[START]',
    '✅': '[OK]',
    '❌': '[ERROR]',
    '⚠️': '[WARN]',
    '🔌': '[DISCONNECT]',
    '📊': '[SIGNAL]',
    '📈': '[OPEN]',
    '📉': '[CLOSE]',
    '🔄': '[RUNNING]',
    '🛑': '[STOP]',
    '👋': '[SHUTDOWN]',
    '🎉': '[SUCCESS]',
    'ℹ️': '[INFO]',
}

def remove_emojis(text):
    """Remove all emojis from text and replace with ASCII."""
    for emoji, replacement in EMOJI_REPLACEMENTS.items():
        text = text.replace(emoji, replacement)
    
    # Remove any remaining unicode emojis
    emoji_pattern = re.compile(
        "["
        "\U0001F600-\U0001F64F"  # emoticons
        "\U0001F300-\U0001F5FF"  # symbols & pictographs
        "\U0001F680-\U0001F6FF"  # transport & map symbols
        "\U0001F1E0-\U0001F1FF"  # flags
        "\U00002702-\U000027B0"
        "\U000024C2-\U0001F251"
        "]+",
        flags=re.UNICODE
    )
    text = emoji_pattern.sub('', text)
    
    return text

def fix_file(filepath):
    """Fix Unicode issues in a single file."""
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            content = f.read()
        
        original_content = content
        content = remove_emojis(content)
        
        if content != original_content:
            with open(filepath, 'w', encoding='utf-8') as f:
                f.write(content)
            print(f"[OK] Fixed: {filepath.name}")
            return True
        else:
            print(f"[SKIP] No emojis: {filepath.name}")
            return False
            
    except Exception as e:
        print(f"[ERROR] Failed to fix {filepath.name}: {e}")
        return False

def main():
    """Fix all Python files in the project."""
    print("=" * 60)
    print("Fixing Unicode/Emoji Issues for Windows")
    print("=" * 60)
    print()
    
    backend_dir = Path(__file__).parent
    
    # Files to fix
    files_to_fix = [
        'server.py',
        'database/connection.py',
        'mt5/connection_manager.py',
        'config/logging_config.py',
    ]
    
    fixed_count = 0
    skipped_count = 0
    
    for file_path in files_to_fix:
        full_path = backend_dir / file_path
        if full_path.exists():
            if fix_file(full_path):
                fixed_count += 1
            else:
                skipped_count += 1
        else:
            print(f"[WARN] Not found: {file_path}")
    
    print()
    print("=" * 60)
    print(f"Fixed: {fixed_count} files")
    print(f"Skipped: {skipped_count} files (no changes needed)")
    print("=" * 60)
    print()
    print("Server should now run without Unicode errors!")
    print("Restart the server: python server.py")
    
    return 0

if __name__ == "__main__":
    import sys
    sys.exit(main())
