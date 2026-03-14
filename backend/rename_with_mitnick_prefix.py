#!/usr/bin/env python3
"""
Script to rename all Python files in the backend directory by adding "mitnick-" prefix.
Example: chart_screenshot.py -> mitnick-chart_screenshot.py
"""

import os
from pathlib import Path


def rename_python_files():
    """Rename all Python files in the current directory with 'mitnick-' prefix."""
    # Get the backend directory (where this script is located)
    backend_dir = Path(__file__).parent
    
    # Get all Python files in the backend directory (excluding subdirectories)
    python_files = [f for f in backend_dir.glob("*.py") if f.is_file()]
    
    print(f"Found {len(python_files)} Python files in {backend_dir}")
    print("-" * 60)
    
    renamed_count = 0
    skipped_count = 0
    
    for file_path in python_files:
        filename = file_path.name
        
        # Skip this script itself
        if filename == "rename_with_mitnick_prefix.py":
            print(f"⏭️  Skipping: {filename} (this script)")
            skipped_count += 1
            continue
        
        # Skip files that already have the mitnick- prefix
        if filename.startswith("mitnick-"):
            print(f"⏭️  Skipping: {filename} (already has prefix)")
            skipped_count += 1
            continue
        
        # Create new filename with mitnick- prefix
        new_filename = f"mitnick-{filename}"
        new_path = file_path.parent / new_filename
        
        # Check if target file already exists
        if new_path.exists():
            print(f"⚠️  Warning: {new_filename} already exists, skipping {filename}")
            skipped_count += 1
            continue
        
        # Rename the file
        try:
            file_path.rename(new_path)
            print(f"✅ Renamed: {filename} -> {new_filename}")
            renamed_count += 1
        except Exception as e:
            print(f"❌ Error renaming {filename}: {e}")
            skipped_count += 1
    
    print("-" * 60)
    print(f"Summary: {renamed_count} files renamed, {skipped_count} files skipped")


if __name__ == "__main__":
    print("=" * 60)
    print("Python File Renamer - Adding 'mitnick-' Prefix")
    print("=" * 60)
    
    # Confirm before proceeding
    response = input("\n⚠️  This will rename all Python files in the backend directory.\nDo you want to continue? (yes/no): ")
    
    if response.lower() in ['yes', 'y']:
        print("\nProceeding with renaming...\n")
        rename_python_files()
        print("\n✨ Done!")
    else:
        print("\n❌ Operation cancelled.")
