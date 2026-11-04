"""Recompute paper P&L with the corrected specs. Default: read only. --apply writes.
Lots, entry and exit stay as taken: only the dollar value of the move is corrected.
JPY pairs are skipped: their pip value depends on the USDJPY rate of the day, which is not stored."""
import collections
import sys
from datetime import datetime, timezone

from pymongo import MongoClient, UpdateOne

from paper_trading.paper_engine import _calc_pips, _calc_profit

APPLY = "--apply" in sys.argv
db = MongoClient("mongodb://127.0.0.1:27017", serverSelectionTimeoutMS=3000)["msi_meta5_db"]
now = datetime.now(timezone.utc).isoformat()

by_sym = collections.defaultdict(lambda: [0, 0, 0.0, 0.0])
by_acc = collections.Counter()
ops = []
skipped = 0
for t in db.paper_trades.find({}):
    sym = t["symbol"]
    if "JPY" in sym.upper():
        continue
    if "gross_profit" not in t or t.get("exit_price") is None or "recalc_note" in t:
        skipped += 1
        continue
    gross = _calc_profit(t["entry_price"], t["exit_price"], t["action"], t["volume"], sym)
    close_comm = round(t["gross_profit"] - t["profit"], 2)
    net = round(gross - close_comm, 2)
    delta = round(net - t["profit"], 2)
    row = by_sym[sym]
    row[0] += 1
    row[2] += t["profit"]
    row[3] += net
    if abs(delta) < 0.015:
        continue
    row[1] += 1
    by_acc[t["account_id"]] += delta
    ops.append(UpdateOne({"_id": t["_id"]}, {"$set": {
        "gross_profit": gross, "profit": net, "pips": _calc_pips(t["entry_price"], t["exit_price"], t["action"], sym),
        "profit_before_recalc": t["profit"], "gross_before_recalc": t["gross_profit"],
        "pips_before_recalc": t.get("pips"), "recalc_note": f"specs corrected {now}",
    }}))

print("symbole            trades changes  P&L avant  P&L apres")
for s, r in sorted(by_sym.items()):
    print(f"{s:18} {r[0]:6} {r[1]:7} {r[2]:10.2f} {r[3]:10.2f}" + ("  <--" if r[1] else ""))
print("sans champ gross ou deja recalcules:", skipped, "| trades a modifier:", len(ops))

print("\ncompte                                       initial     avant     apres    delta  coherence_avant")
accs = list(db.paper_accounts.find({}))
tot_b = tot_a = 0.0
acc_ops = []
for a in sorted(accs, key=lambda x: x["strategy"]):
    aid = a["account_id"]
    d = round(by_acc.get(aid, 0.0), 2)
    closed = sum(t["profit"] for t in db.paper_trades.find({"account_id": aid}, {"profit": 1}))
    open_comm = sum(float(t.get("commission") or 0) for t in db.paper_positions.find({"account_id": aid}, {"commission": 1}))
    tr_open_comm = 0.0
    for t in db.paper_trades.find({"account_id": aid}, {"commission": 1, "gross_profit": 1, "profit": 1}):
        tr_open_comm += float(t.get("commission") or 0) - (float(t.get("gross_profit") or 0) - float(t.get("profit") or 0))
    expected = a["initial_balance"] + closed - open_comm - tr_open_comm
    gap = a["balance"] - expected
    new_bal = round(a["balance"] + d, 2)
    tot_b += a["balance"]
    tot_a += new_bal
    print(f"{a['strategy'][:42]:42} {a['initial_balance']:9.2f} {a['balance']:9.2f} {new_bal:9.2f} {d:9.2f} {gap:10.2f}")
    if d:
        acc_ops.append(UpdateOne({"account_id": aid}, {
            "$inc": {"balance": d, "equity": d},
            "$set": {"balance_before_recalc": a["balance"], "recalculated_at": now},
        }))
print(f"\ntotal soldes avant {tot_b:.2f} apres {tot_a:.2f}, comptes modifies {len(acc_ops)}")

if APPLY:
    r1 = db.paper_trades.bulk_write(ops) if ops else None
    r2 = db.paper_accounts.bulk_write(acc_ops) if acc_ops else None
    print("APPLIQUE: trades", r1.modified_count if r1 else 0, "comptes", r2.modified_count if r2 else 0)
else:
    print("LECTURE SEULE: rien ecrit")
