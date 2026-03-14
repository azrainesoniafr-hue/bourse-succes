#!/usr/bin/env python
from pymongo import MongoClient
from datetime import datetime, timezone
from mt5_credentials import MT5_LOGIN, MT5_PASSWORD, MT5_SERVER

client = MongoClient('mongodb://localhost:27017/')
db = client['msi_meta5_db']

# Update to correct account
db.settings.update_one(
    {},
    {'$set': {
        'mt5_account': str(MT5_LOGIN),
        'mt5_server': MT5_SERVER,
        'mt5_password': MT5_PASSWORD,
        'updated_at': datetime.now(timezone.utc).isoformat()
    }}
)

# Verify
settings = db.settings.find_one()
print('Updated settings:')
print('  Account:', settings.get('mt5_account'))
print('  Server:', settings.get('mt5_server'))
print('  Password:', '***' + settings.get('mt5_password', '')[-3:])
