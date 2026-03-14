from pymongo import MongoClient
from datetime import datetime, timezone
client = MongoClient('mongodb://localhost:27017/')
db = client['msi_meta5_db']

status = db.live_status.find_one()
print('Live Status:')
print('  is_running:', status.get('is_running'))
print('  last_check:', status.get('last_check'))
print('  started_at:', status.get('started_at'))

now = datetime.now(timezone.utc).isoformat()
print('  current_time:', now)

last = status.get('last_check', '')
if last:
    last_dt = datetime.fromisoformat(last.replace('Z', '+00:00'))
    now_dt = datetime.now(timezone.utc)
    diff = (now_dt - last_dt).total_seconds()
    print('  seconds_since_last_check:', int(diff))
    print('  minutes_since_last_check:', round(diff/60, 1))
    
    if diff > 60:
        print('\n  !! LIVE TRADING LOOP STOPPED !!')
