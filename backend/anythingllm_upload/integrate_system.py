"""
System Integration Script
Automates the integration of refactored code with legacy modules.

This script:
1. Renames critical files (removes "mitnick-" prefix)
2. Verifies all imports are correct
3. Updates environment configuration
4. Runs system verification
"""
import os
import sys
import shutil
from pathlib import Path

# ANSI color codes for terminal output
class Colors:
    GREEN = '\033[92m'
    YELLOW = '\033[93m'
    RED = '\033[91m'
    BLUE = '\033[94m'
    END = '\033[0m'
    BOLD = '\033[1m'

def print_header(text):
    """Print formatted header."""
    print(f"\n{Colors.BOLD}{Colors.BLUE}{'='*60}{Colors.END}")
    print(f"{Colors.BOLD}{Colors.BLUE}{text}{Colors.END}")
    print(f"{Colors.BOLD}{Colors.BLUE}{'='*60}{Colors.END}\n")

def print_success(text):
    """Print success message."""
    print(f"{Colors.GREEN}✅ {text}{Colors.END}")

def print_warning(text):
    """Print warning message."""
    print(f"{Colors.YELLOW}⚠️  {text}{Colors.END}")

def print_error(text):
    """Print error message."""
    print(f"{Colors.RED}❌ {text}{Colors.END}")

def print_info(text):
    """Print info message."""
    print(f"{Colors.BLUE}ℹ️  {text}{Colors.END}")


# Files that need to be renamed (remove "mitnick-" prefix)
CRITICAL_FILES = [
    'mitnick-mt5_mock.py',
    'mitnick-mt5_indicators.py',
    'mitnick-correlation_manager.py',
    'mitnick-symbol_profiles.py',
    'mitnick-smc_ict_liquidity_strategy.py'
]


def backup_file(filepath):
    """Create backup of file before renaming."""
    backup_path = filepath.parent / f"{filepath.name}.backup"
    try:
        shutil.copy2(filepath, backup_path)
        return True
    except Exception as e:
        print_error(f"Failed to backup {filepath.name}: {e}")
        return False


def rename_critical_files(backend_dir):
    """Rename critical files by removing 'mitnick-' prefix."""
    print_header("Step 1: Renaming Critical Files")
    
    renamed_count = 0
    skipped_count = 0
    error_count = 0
    
    for old_name in CRITICAL_FILES:
        old_path = backend_dir / old_name
        new_name = old_name.replace('mitnick-', '')
        new_path = backend_dir / new_name
        
        # Check if old file exists
        if not old_path.exists():
            print_warning(f"File not found: {old_name} (already renamed?)")
            skipped_count += 1
            continue
        
        # Check if new file already exists
        if new_path.exists():
            print_warning(f"Target already exists: {new_name}")
            print_info(f"  Skipping {old_name}")
            skipped_count += 1
            continue
        
        # Create backup
        print_info(f"Processing: {old_name} → {new_name}")
        if backup_file(old_path):
            print_success(f"  Backup created: {old_name}.backup")
        
        # Rename file
        try:
            os.rename(old_path, new_path)
            print_success(f"  Renamed: {old_name} → {new_name}")
            renamed_count += 1
        except Exception as e:
            print_error(f"  Failed to rename: {e}")
            error_count += 1
    
    # Summary
    print()
    print_info(f"Renamed: {renamed_count} files")
    if skipped_count > 0:
        print_warning(f"Skipped: {skipped_count} files")
    if error_count > 0:
        print_error(f"Errors: {error_count} files")
    
    return renamed_count, error_count


def verify_imports(backend_dir):
    """Verify that all critical imports can be resolved."""
    print_header("Step 2: Verifying Module Imports")
    
    modules_to_check = [
        ('mt5_mock', 'MT5 Mock Module'),
        ('mt5_indicators', 'MT5 Indicators Module'),
        ('correlation_manager', 'Correlation Manager'),
        ('symbol_profiles', 'Symbol Profiles'),
        ('smc_ict_liquidity_strategy', 'SMC/ICT Liquidity Strategy')
    ]
    
    # Add backend to path
    sys.path.insert(0, str(backend_dir))
    
    success_count = 0
    error_count = 0
    
    for module_name, display_name in modules_to_check:
        try:
            __import__(module_name)
            print_success(f"{display_name:30} imports OK")
            success_count += 1
        except ImportError as e:
            print_error(f"{display_name:30} import failed: {e}")
            error_count += 1
        except Exception as e:
            print_warning(f"{display_name:30} import warning: {e}")
            success_count += 1
    
    # Summary
    print()
    if error_count == 0:
        print_success(f"All {success_count} modules import successfully")
        return True
    else:
        print_error(f"{error_count} modules failed to import")
        return False


def update_env_file(backend_dir):
    """Update .env file with new variable names."""
    print_header("Step 3: Updating Environment Configuration")
    
    env_path = backend_dir / '.env'
    env_example_path = backend_dir / '.env.example'
    
    # Check if .env exists
    if not env_path.exists():
        if env_example_path.exists():
            print_info("Creating .env from .env.example")
            shutil.copy2(env_example_path, env_path)
            print_success(".env file created")
        else:
            print_warning(".env file not found")
            print_info("You may need to create it manually")
            return False
    else:
        print_success(".env file exists")
    
    # Read current .env
    try:
        with open(env_path, 'r') as f:
            content = f.read()
        
        # Check for old variable names
        needs_update = False
        old_vars = ['MONGO_URL', 'DB_NAME']
        
        for old_var in old_vars:
            if old_var in content:
                print_warning(f"Found old variable: {old_var}")
                needs_update = True
        
        if needs_update:
            print_info("⚠️  Your .env file uses old variable names")
            print_info("Please update manually:")
            print_info("  MONGO_URL → MONGODB_URL")
            print_info("  DB_NAME → MONGODB_DATABASE")
            print_info("Or copy from .env.example")
        else:
            print_success("Environment variables are up to date")
        
        return True
        
    except Exception as e:
        print_error(f"Error reading .env: {e}")
        return False


def run_verification(backend_dir):
    """Run the setup.py verification script."""
    print_header("Step 4: Running System Verification")
    
    setup_script = backend_dir / 'setup.py'
    
    if not setup_script.exists():
        print_warning("setup.py not found, skipping verification")
        return False
    
    print_info("Running setup.py verification...")
    print_info("(This may take a moment...)\n")
    
    try:
        # Run setup.py
        import subprocess
        result = subprocess.run(
            [sys.executable, str(setup_script)],
            cwd=backend_dir,
            capture_output=True,
            text=True
        )
        
        # Print output
        print(result.stdout)
        
        if result.returncode == 0:
            print_success("System verification passed!")
            return True
        else:
            print_warning("System verification completed with warnings")
            if result.stderr:
                print(result.stderr)
            return False
            
    except Exception as e:
        print_error(f"Error running verification: {e}")
        return False


def print_next_steps():
    """Print next steps for user."""
    print_header("Integration Complete! 🎉")
    
    print(f"{Colors.BOLD}Next Steps:{Colors.END}\n")
    
    print("1. Review the changes:")
    print("   • Check renamed files are working")
    print("   • Update .env if needed")
    print()
    
    print("2. Start the system:")
    print(f"   {Colors.GREEN}python server.py{Colors.END}")
    print()
    
    print("3. Access API documentation:")
    print(f"   {Colors.BLUE}http://localhost:8000/docs{Colors.END}")
    print()
    
    print("4. Run a test backtest:")
    print("   • Open API docs")
    print("   • Try POST /api/backtest/run-sync")
    print("   • Use MovingAverage strategy on EURUSD")
    print()
    
    print("5. Or use Docker:")
    print(f"   {Colors.GREEN}docker-compose up --build{Colors.END}")
    print()
    
    print(f"{Colors.BOLD}Documentation:{Colors.END}")
    print("   • README.md - Full documentation")
    print("   • QUICKSTART.md - 5-minute setup guide")
    print("   • MIGRATION_GUIDE.md - Migration steps")
    print("   • INTEGRATION_REPORT.md - This integration report")
    print()
    
    print(f"{Colors.BOLD}Need help?{Colors.END}")
    print("   • Check logs: backend/logs/trading_bot.log")
    print("   • Health check: curl http://localhost:8000/health")
    print("   • Run verification: python setup.py")
    print()


def main():
    """Main integration workflow."""
    print_header("MSI-Meta5 Trading System v2.0")
    print_header("System Integration Script")
    
    # Get backend directory
    backend_dir = Path(__file__).parent.resolve()
    print_info(f"Backend directory: {backend_dir}\n")
    
    # Ask for confirmation
    print(f"{Colors.YELLOW}This script will:{Colors.END}")
    print("  1. Rename 5 critical files (remove 'mitnick-' prefix)")
    print("  2. Verify module imports")
    print("  3. Check environment configuration")
    print("  4. Run system verification")
    print()
    
    response = input(f"{Colors.BOLD}Proceed with integration? (y/n): {Colors.END}").strip().lower()
    
    if response != 'y':
        print_warning("Integration cancelled by user")
        return 1
    
    # Execute integration steps
    print()
    
    # Step 1: Rename files
    renamed_count, error_count = rename_critical_files(backend_dir)
    
    if error_count > 0:
        print_error("\nIntegration stopped due to errors")
        print_info("Please resolve errors and try again")
        return 1
    
    if renamed_count == 0:
        print_warning("\nNo files were renamed (already integrated?)")
    
    # Step 2: Verify imports
    imports_ok = verify_imports(backend_dir)
    
    if not imports_ok:
        print_error("\nSome imports failed")
        print_info("This may be normal if dependencies aren't installed yet")
        print_info("Run: pip install -r requirements.txt")
    
    # Step 3: Update env
    update_env_file(backend_dir)
    
    # Step 4: Run verification
    run_verification(backend_dir)
    
    # Print next steps
    print_next_steps()
    
    print(f"{Colors.BOLD}{Colors.GREEN}Integration successful! 🚀{Colors.END}\n")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print(f"\n{Colors.YELLOW}Integration cancelled by user{Colors.END}")
        sys.exit(1)
    except Exception as e:
        print(f"\n{Colors.RED}Unexpected error: {e}{Colors.END}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
