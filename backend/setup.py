"""
Quick Setup and Verification Script
Run this after installing dependencies to verify your installation.
"""
import sys
import importlib
from pathlib import Path

def check_python_version():
    """Check Python version."""
    print("=" * 60)
    print("1. Checking Python Version...")
    print("=" * 60)
    
    version = sys.version_info
    print(f"Python version: {version.major}.{version.minor}.{version.micro}")
    
    if version.major < 3 or (version.major == 3 and version.minor < 10):
        print("[ERROR] Python 3.10+ required")
        print("   Current version:", f"{version.major}.{version.minor}")
        return False
    
    print("[OK] Python version OK")
    return True


def check_dependencies():
    """Check if all required dependencies are installed."""
    print("\n" + "=" * 60)
    print("2. Checking Dependencies...")
    print("=" * 60)
    
    required_packages = {
        'fastapi': 'FastAPI',
        'uvicorn': 'Uvicorn',
        'pydantic': 'Pydantic',
        'pydantic_settings': 'Pydantic Settings',
        'motor': 'Motor (MongoDB)',
        'pandas': 'Pandas',
        'numpy': 'NumPy',
        'aiohttp': 'aiohttp',
        'dotenv': 'python-dotenv'
    }
    
    all_installed = True
    
    for package, name in required_packages.items():
        try:
            importlib.import_module(package)
            print(f"[OK] {name:20} installed")
        except ImportError:
            print(f"[FAIL] {name:20} NOT installed")
            all_installed = False
    
    return all_installed


def check_optional_dependencies():
    """Check optional dependencies."""
    print("\n" + "=" * 60)
    print("3. Checking Optional Dependencies...")
    print("=" * 60)
    
    optional_packages = {
        'MetaTrader5': 'MetaTrader5 (Windows only)',
        'torch': 'PyTorch (for ML models)',
        'playwright': 'Playwright (for screenshots)'
    }
    
    for package, name in optional_packages.items():
        try:
            importlib.import_module(package)
            print(f"[OK] {name:30} installed")
        except ImportError:
            print(f"[WARN] {name:30} not installed (optional)")


def check_file_structure():
    """Check if all required files exist."""
    print("\n" + "=" * 60)
    print("4. Checking File Structure...")
    print("=" * 60)
    
    required_paths = [
        'server.py',
        'config/settings.py',
        'config/logging_config.py',
        'database/connection.py',
        'mt5/connection_manager.py',
        'strategies/base_strategy.py',
        'backtesting/engine.py',
        'trading/live_trading_engine.py',
        'api/routes/backtest_routes.py'
    ]
    
    backend_dir = Path(__file__).parent
    all_exist = True
    
    for path_str in required_paths:
        path = backend_dir / path_str
        if path.exists():
            print(f"[OK] {path_str:40} exists")
        else:
            print(f"[FAIL] {path_str:40} MISSING")
            all_exist = False
    
    return all_exist


def check_environment():
    """Check environment configuration."""
    print("\n" + "=" * 60)
    print("5. Checking Environment Configuration...")
    print("=" * 60)
    
    backend_dir = Path(__file__).parent
    env_file = backend_dir / '.env'
    env_example = backend_dir / '.env.example'
    
    if env_file.exists():
        print("[OK] .env file exists")
    else:
        print("[WARN] .env file not found")
        if env_example.exists():
            print("   -> Copy .env.example to .env and configure:")
            print(f"   -> cp .env.example .env")
        return False
    
    return True


def verify_imports():
    """Try importing key modules."""
    print("\n" + "=" * 60)
    print("6. Verifying Module Imports...")
    print("=" * 60)
    
    test_imports = [
        ('config.settings', 'Configuration'),
        ('config.logging_config', 'Logging'),
        ('database.connection', 'Database'),
        ('mt5.connection_manager', 'MT5 Connection'),
        ('strategies.base_strategy', 'Strategy Base'),
        ('backtesting.engine', 'Backtest Engine'),
        ('trading.live_trading_engine', 'Live Trading Engine')
    ]
    
    all_imported = True
    
    for module_path, name in test_imports:
        try:
            importlib.import_module(module_path)
            print(f"[OK] {name:25} imports OK")
        except Exception as e:
            print(f"[FAIL] {name:25} import failed: {e}")
            all_imported = False
    
    return all_imported


def print_summary(results):
    """Print final summary."""
    print("\n" + "=" * 60)
    print("SETUP VERIFICATION SUMMARY")
    print("=" * 60)
    
    all_passed = all(results.values())
    
    for check, passed in results.items():
        status = "[PASSED]" if passed else "[FAILED]"
        print(f"{check:30} {status}")
    
    print("=" * 60)
    
    if all_passed:
        print("\n[SUCCESS] All checks passed! Your system is ready to use.")
        print("\nNext steps:")
        print("1. Configure .env file with your settings")
        print("2. Start the server: python server.py")
        print("3. Access API docs: http://localhost:8000/docs")
    else:
        print("\n[WARNING] Some checks failed. Please fix the issues above.")
        print("\nCommon fixes:")
        print("1. Install missing dependencies: pip install -r requirements.txt")
        print("2. Copy .env.example to .env: cp .env.example .env")
        print("3. Verify you're in the backend/ directory")
    
    return all_passed


def main():
    """Run all verification checks."""
    print("\n" + "=" * 60)
    print("MSI-Meta5 Trading System v2.0")
    print("Setup and Verification Script")
    print("=" * 60)
    
    results = {
        'Python Version': check_python_version(),
        'Dependencies': check_dependencies(),
        'File Structure': check_file_structure(),
        'Environment Config': check_environment(),
        'Module Imports': verify_imports()
    }
    
    # Optional dependencies don't affect pass/fail
    check_optional_dependencies()
    
    # Print summary
    success = print_summary(results)
    
    return 0 if success else 1


if __name__ == "__main__":
    sys.exit(main())
