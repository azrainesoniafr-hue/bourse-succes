import requests
r = requests.get('http://localhost:5000/api/live/status')
d = r.json()
print("Account:", d.get("account"))
print("Balance:", d.get("account_balance"))
print("Server:", d.get("server"))
print("MT5 Connected:", d.get("mt5_connected"))
print("Is Running:", d.get("is_running"))
