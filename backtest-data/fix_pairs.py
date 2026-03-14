from pymongo import MongoClient
c = MongoClient('mongodb://localhost:27017/')
db = c['msi_meta5_db']

pairs = ['EURUSD','GBPUSD','USDJPY','GBPJPY','EURJPY','XAUUSD','XAGUSD','US100.cash','US500.cash']

db.live_status.update_one({}, {'$set': {'enabled_pairs': pairs}}, upsert=True)
db.live_pairs.update_one({}, {'$set': {'enabled_pairs': pairs}}, upsert=True)

print('Pairs activees:', pairs)

# Verify
status = db.live_status.find_one()
print('Live status:', status.get('enabled_pairs'))
