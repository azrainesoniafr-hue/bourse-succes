"""Run: python research/audit_2026_12_06/cost_r.py (trading-env python). Round-trip cost (spread of the hour + slippage + commission) as a share of the stop, 2024-01 to 2026-11,
for the stop sizes used by bot strategies. Bars 07:00-20:00 server clock only (where those strategies trade)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "prop_strategies"))
import numpy as np, pandas as pd
from engine import Market
SYMS = ["EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "NZDUSD", "USDCAD", "USDCHF", "EURJPY", "GBPJPY", "AUDJPY",
        "XAUUSD", "XAGUSD", "US100", "US500", "US30", "UKOIL", "BTCUSD"]
rows = []
for s in SYMS:
    try:
        m = Market(s, start="2024-01-01", tf="M15F")
    except Exception as e:
        print(s, "skip", e); continue
    pc = np.concatenate([[m.c[0]], m.c[:-1]])
    tr = np.maximum(m.h - m.l, np.maximum(abs(m.h - pc), abs(m.l - pc)))
    atr = pd.Series(tr).ewm(alpha=1 / 14, adjust=False).mean().to_numpy()
    act = (m.hour >= 7) & (m.hour < 20)
    cost = m.spread + m.slip + m.comm_px          # price units, round trip
    r = {}
    for name, stop in (("0.5ATR", 0.5 * atr), ("1ATR", atr), ("15pip", np.full_like(atr, 15 * m.pip)),
                       ("12pip", np.full_like(atr, 12 * m.pip))):
        r[name] = float(np.median((cost / stop)[act]))
    rows.append(dict(sym=s, atr_pips=float(np.median(atr[act]) / m.pip), cost_pips=float(np.median(cost[act]) / m.pip), **r))
df = pd.DataFrame(rows).round(3)
print(df.to_string(index=False))
print("median over symbols:", df[["0.5ATR", "1ATR", "15pip", "12pip"]].median().round(3).to_dict())
