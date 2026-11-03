import os
from pymongo import MongoClient
from datetime import datetime, timezone
client = MongoClient('mongodb://localhost:27017/')
db = client['msi_meta5_db']
db.settings.update_one(
    {},
    {'$set': {'mt5_password': os.environ['MT5_PASSWORD'], 'updated_at': datetime.now(timezone.utc).isoformat()}}
)
settings = db.settings.find_one()
print('Password updated!')
print('Account:', settings.get('mt5_account'))
print('Server:', settings.get('mt5_server'))
