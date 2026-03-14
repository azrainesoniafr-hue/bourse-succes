# Backtest Data Scripts

This folder contains utility and backtest scripts for the trading bot.

## MT5 Credentials

**IMPORTANT**: All scripts in this folder should use the `mt5_credentials.py` helper module instead of hardcoding credentials.

### Usage:

```python
from mt5_credentials import MT5_LOGIN, MT5_PASSWORD, MT5_SERVER

# Use these variables instead of hardcoded values
mt5.login(MT5_LOGIN, password=MT5_PASSWORD, server=MT5_SERVER)
```

### Configuration:

Credentials are loaded from `../secrets.env` file in the project root. Make sure this file exists with:

```env
MT5_LOGIN=your_account_number
MT5_PASSWORD=your_password
MT5_SERVER=your_server
```

### Updated Scripts:

The following scripts have been updated to use environment variables:
- `activate_symbols.py`
- `connect_mt5.py`
- `fix_mt5_settings.py`
- `fix_positions.py`
- `debug_signals.py`
- `check_signals_now.py`
- `check_history.py`
- `backtest_1month.py`
- `analyze_closed_trades.py`

Other scripts in this folder may still contain hardcoded values and should be updated as needed.
