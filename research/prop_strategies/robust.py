"""Phase 4.6 robustness of the final settings of the six best walk-forward pairs.

For each: the final setting (chosen on 2012-2023) on 2012-2023 and on the untouched test, under the base costs,
spread x1.5 with slippage x2, and an entry one M15 bar late; its grid neighbours (one step on one axis, about
+-20 % on numeric axes); and the same setting on a correlated symbol.
"""
import json

import numpy as np
import pandas as pd

from analysis import HERE, PERIODS, START, VAL_END, cut, grids, load_trades, metrics
from phase4 import neighbours

PAIRS = [("ibs", "US100"), ("nr7", "USDJPY"), ("donchian", "GBPJPY"), ("williams_vb", "USDJPY"),
         ("ttm_squeeze", "XAUUSD"), ("nr7", "EURUSD")]
CORRELATED = {"US100": "US500", "USDJPY": "GBPJPY", "GBPJPY": "USDJPY", "EURUSD": "GBPUSD", "XAUUSD": None}


def stats(tr, combo, per):
    s, e = PERIODS[per] if per != "2012-2023" else (START, VAL_END)
    m = metrics(cut(tr, s, e).query("combo == @combo"), s, e)
    return {"trades": m.get("trades", 0), "exp": m.get("expectancy_r"), "net": m.get("net_r"), "pf": m.get("profit_factor")}


def main():
    wf = pd.read_csv(HERE / "results" / "phase4_walkforward.csv")
    g = grids()
    rows = []
    for name, sym in PAIRS:
        final = int(wf[(wf["strategy"] == name) & (wf["symbol"] == sym)]["final_combo"].iloc[0])
        base = load_trades(name, sym)
        for variant, tag in (("base", ""), ("spread x1.5, slippage x2", "costs"), ("entry 1 bar late", "delay")):
            tr = base if not tag else load_trades(name, sym, tag)
            for per in ("2012-2023", "TEST"):
                rows.append({"pair": f"{name} {sym}", "check": variant, "period": per, **stats(tr, final, per)})
        nb = neighbours(g[name])[final]
        for per in ("2012-2023", "TEST"):
            ex = [stats(base, c, per)["exp"] for c in nb]
            ex = [x for x in ex if x is not None]
            rows.append({"pair": f"{name} {sym}", "check": f"{len(nb)} neighbours: share positive", "period": per,
                         "trades": None, "exp": float(np.mean(ex)) if ex else None,
                         "net": None, "pf": float(np.mean([x > 0 for x in ex])) if ex else None})
        other = CORRELATED.get(sym)
        if other:
            tr = load_trades(name, other)
            for per in ("2012-2023", "TEST"):
                rows.append({"pair": f"{name} {sym}", "check": f"same setting on {other}", "period": per, **stats(tr, final, per)})
        print(name, sym, "final", json.dumps(g[name][final], default=str), flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(HERE / "results" / "phase4_robustness.csv", index=False)
    piv = df.pivot_table(index=["pair", "check"], columns="period", values="exp", aggfunc="first")
    pd.set_option("display.width", 200)
    print("expectancy in R (neighbour rows: mean expectancy; 'pf' column of the CSV holds the share positive)")
    print(piv.round(3).to_string())


if __name__ == "__main__":
    main()
