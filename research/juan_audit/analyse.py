"""JUAN trades (validator code) in three units: raw R, the validator's dollars, the live rule's dollars. Then the account rule."""
import sys
sys.path.insert(0, "../research/prop_strategies")
import numpy as np, pandas as pd
V = {"EURUSD": 1e5, "GBPUSD": 1e5, "AUDUSD": 1e5, "NZDUSD": 1e5, "USDJPY": 628.35, "EURJPY": 628.35, "GBPJPY": 628.35, "AUDJPY": 628.35,
     "USDCAD": 70268, "USDCHF": 120338, "XAUUSD": 100, "XAGUSD": 5000, "US100.cash": 1, "US500.cash": 1, "US30.cash": 1, "USOIL.cash": 100, "UKOIL.cash": 100, "BTCUSD": 1}
FLOOR = {"EURUSD": .0015, "GBPUSD": .0015, "AUDUSD": .0015, "NZDUSD": .0015, "USDCAD": .0015, "USDCHF": .0015, "USDJPY": .15, "EURJPY": .20, "AUDJPY": .20, "GBPJPY": .25,
         "XAUUSD": 5., "XAGUSD": .30, "US100.cash": 50., "US30.cash": 50., "US500.cash": 15., "USOIL.cash": 6., "UKOIL.cash": 6., "BTCUSD": 200.}
def comm(s, p): return p * 0.00065 if s == "BTCUSD" else (0. if s.endswith(".cash") and "OIL" not in s else 6.)
def prep(f):
    d = pd.read_pickle(f).sort_values("et").reset_index(drop=True)
    d["v"] = d.sym.map(V); d["risk_px"] = (d.entry - d.sl).abs(); d["floor"] = d.sym.map(FLOOR)
    d["per_lot"] = d.pnl / d.lots                                   # net of spread, slippage, commission, swap, per lot
    d["r_raw"] = d.per_lot / (d.risk_px * d.v)                     # in units of the trade's own stop
    d["val_lots"], d["val_usd"] = d.lots, d.pnl                     # what the validator booked
    c = np.array([comm(s, p) for s, p in zip(d.sym, d.entry)])
    d["live_lots"] = 100. / (np.maximum(d.risk_px, d.floor) * d.v + c)                      # 1 % of 10 000, no rounding
    d["live_usd"] = d.per_lot * d.live_lots
    d["acc_r"] = d.live_usd / 100.                                  # R of the account, as live books it
    d["tight"] = d.risk_px < d.floor
    return d
def describe(d, name):
    y = (d.et.max() - d.et.min()).days / 365.25
    print(f"== {name}: {len(d)} trades, {d.et.min():%Y-%m-%d} -> {d.et.max():%Y-%m-%d} ({y:.2f} ans)")
    print(f"   stops plus serres que le plancher Live : {d.tight.mean() * 100:.0f} % des trades (stop median {100 * (d.risk_px / d.floor).median():.0f} % du plancher)")
    for lab, col in (("R brut (stop du trade)", "r_raw"), ("R du compte (taille Live)", "acc_r")):
        x = d[col]
        print(f"   {lab:26s} somme {x.sum():+8.1f}  moyenne {x.mean():+.3f}  gagnants {100 * (x > 0).mean():.0f} %  meilleur {x.max():+.1f}  sans les 5 meilleurs {x.sort_values().iloc[:-5].sum():+.1f}  sans les 10 {x.sort_values().iloc[:-10].sum():+.1f}")
    print(f"   validateur ($, 2 lots max, sans plancher) : {d.val_usd.sum():+.0f} $ ; taille Live ($, 100 $ de risque) : {d.live_usd.sum():+.0f} $")
def account(d, per_day=None):
    import portfolio as P
    m = {"US100.cash": "US100", "US500.cash": "US500", "US30.cash": "US30", "USOIL.cash": "USOIL", "UKOIL.cash": "UKOIL"}
    held, taken, why = [], [], {}
    for t in d.itertuples():
        held = [h for h in held if h[1] > t.et]
        r = P.refused(m.get(t.sym, t.sym), [m.get(h[0], h[0]) for h in held])
        if r: why[r] = why.get(r, 0) + 1; continue
        held.append((t.sym, t.xt)); taken.append(t.Index)
    return d.loc[taken], why
if __name__ == "__main__":
    for f, n in zip(sys.argv[1::2], sys.argv[2::2]):
        d = prep(f); describe(d, n)
        print(d.groupby("sym")[["acc_r", "r_raw"]].agg(["size", "sum"]).round(1).to_string())
        t, why = account(d); describe(t, n + " avec la regle du compte (3 positions, correlation, 1 par symbole)"); print("   refuses:", why)
        mo = t.groupby(t.xt.dt.strftime("%Y-%m")).acc_r.sum(); print("   R par mois:", mo.round(1).to_dict())
        dd = t.sort_values("xt").acc_r.cumsum(); print("   plus gros creux", round(float((dd.cummax() - dd).max()), 1), "R ; mois positifs", f"{100 * (mo > 0).mean():.0f} %")
        days = t.groupby(t.xt.dt.date).acc_r.sum(); print("   meilleurs jours:", days.sort_values().tail(4).round(1).to_dict(), " jours a +3 R ou plus:", int((days >= 3).sum()), "sur", len(days))
