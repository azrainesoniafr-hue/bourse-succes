"""
MT5 Credentials Helper
Loads MT5 credentials from secrets.env file in parent directory
Use this in all backtest scripts instead of hardcoding credentials
"""
import os
from pathlib import Path
from dotenv import load_dotenv

# Load secrets.env from parent directory (project root)
secrets_path = Path(__file__).parent.parent / 'secrets.env'
if secrets_path.exists():
    load_dotenv(secrets_path)
else:
    print(f"WARNING: secrets.env not found at {secrets_path}")

# MT5 Credentials from environment variables
MT5_LOGIN = int(os.getenv('MT5_LOGIN', '0'))
MT5_PASSWORD = os.getenv('MT5_PASSWORD', '')
MT5_SERVER = os.getenv('MT5_SERVER', '')

if not MT5_LOGIN or not MT5_PASSWORD or not MT5_SERVER:
    print("ERROR: MT5 credentials not found in environment variables")
    print("Please ensure secrets.env file exists with MT5_LOGIN, MT5_PASSWORD, and MT5_SERVER")
