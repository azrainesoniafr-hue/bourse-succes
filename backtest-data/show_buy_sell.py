import json
import glob

files = sorted(glob.glob('MT5_FTMO_backtest_*.json'), reverse=True)
if not files:
    print("Pas de fichier")
    exit()

with open(files[0]) as f:
    d = json.load(f)

print(f"Fichier: {files[0]}\n")
print(f"{'Symbole':<10} {'BUY':<20} {'SELL':<20}")
print("-"*50)

total_buy = 0
total_sell = 0
total_buy_pnl = 0
total_sell_pnl = 0

for s in d:
    buy_t = d[s]['buy_stats']['trades']
    buy_p = d[s]['buy_stats']['profit']
    sell_t = d[s]['sell_stats']['trades']
    sell_p = d[s]['sell_stats']['profit']
    
    total_buy += buy_t
    total_sell += sell_t
    total_buy_pnl += buy_p
    total_sell_pnl += sell_p
    
    buy_str = f"{buy_t}t ${buy_p:+,.0f}" if buy_t > 0 else "-"
    sell_str = f"{sell_t}t ${sell_p:+,.0f}" if sell_t > 0 else "-"
    
    print(f"{s:<10} {buy_str:<20} {sell_str:<20}")

print("-"*50)
print(f"{'TOTAL':<10} {total_buy}t ${total_buy_pnl:+,.0f}       {total_sell}t ${total_sell_pnl:+,.0f}")
