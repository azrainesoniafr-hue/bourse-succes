"""Phase 3: published default settings on every symbol, in-sample only (2012-01 to 2020-11).

A strategy x symbol pair goes on to phase 4 only with at least 200 in-sample trades and a positive
expectancy after costs. Validation figures are printed for information; the final test is not read here.
Also reported, for information only: how many grid settings are positive in-sample (not a selection).
"""
import pandas as pd

from analysis import HERE, PERIODS, SYMBOLS, cut, default_combo, grids, load_trades, metrics

rows = []
for name, grid in grids().items():
    dc = default_combo(name)
    for sym in SYMBOLS:
        tr = load_trades(name, sym)
        s, e = PERIODS["IS"]
        is_all = cut(tr, s, e)
        mi = metrics(is_all[is_all["combo"] == dc], s, e)
        vs, ve = PERIODS["VAL"]
        mv = metrics(cut(tr, vs, ve).query("combo == @dc"), vs, ve)
        per_combo = is_all.groupby("combo")["r"].agg(["mean", "size"])
        good = per_combo[(per_combo["mean"] > 0) & (per_combo["size"] >= 200)]
        rows.append({"strategy": name, "symbol": sym, **{f"is_{k}": v for k, v in mi.items()},
                     "val_trades": mv.get("trades", 0), "val_expectancy_r": mv.get("expectancy_r"),
                     "val_net_r": mv.get("net_r"), "grid_size": len(grid), "grid_positive_is": len(good),
                     "retained": bool(mi.get("trades", 0) >= 200 and mi.get("expectancy_r", -1) > 0)})
df = pd.DataFrame(rows)
df.to_csv(HERE / "results" / "phase3_baseline.csv", index=False)
cols = ["strategy", "symbol", "is_trades", "is_expectancy_r", "is_gross_expectancy_r", "is_profit_factor",
        "is_max_dd_r", "is_worst_day_r", "is_sharpe", "val_expectancy_r", "grid_positive_is", "retained"]
pd.set_option("display.width", 250)
print(df[cols].round(3).to_string(index=False))
print("\nretained:", int(df["retained"].sum()), "of", len(df))
