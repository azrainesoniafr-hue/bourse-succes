import requests
import time
from mt5_credentials import MT5_LOGIN, MT5_PASSWORD, MT5_SERVER

# Disconnect first
print("Disconnecting...")
requests.post('http://localhost:5000/api/mt5/disconnect')
time.sleep(2)

# Connect to correct account
print(f"Connecting to FTMO account {MT5_LOGIN}...")
r = requests.post('http://localhost:5000/api/mt5/connect', json={
    'account': MT5_LOGIN,
    'password': MT5_PASSWORD,
    'server': MT5_SERVER
})
print(f"Status: {r.status_code}")
print(f"Response: {r.text}")
