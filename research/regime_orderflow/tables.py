"""Tables for the report, read from results/ (no computation of new results here)."""
import json

import numpy as np
import pandas as pd

import common

RES = common.HERE / "results"
SMC = ["SMC_ICT_LIQUIDITY", "SMC_ICT_BEST", "ICT_KILLZONE_JUDAS", "KILLZONE_OB", "SILVER_BULLET", "LIQUIDITY_SWEEP",
       "TJR_STRATEGY", "TRADING_SASHA"]
VWAP = ["VWAP_REVERSAL"]
FR = {"bull": "haussier", "bear": "baissier", "transition": "transition"}


def fr(x, nd=3):
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return "–"
    if isinstance(x, (int, np.integer)):
        return f"{x:,}".replace(",", " ")
    return f"{x:+.{nd}f}".replace(".", ",") if nd else f"{x:.0f}"


def md(df, nd=3):
    cols = list(df.columns)
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for _, r in df.iterrows():
        out.append("| " + " | ".join(fr(v, nd) if isinstance(v, (float, int, np.floating, np.integer)) and not isinstance(v, bool)
                                     else str(v) for v in r.values) + " |")
    return "\n".join(out)


def pooled_by_regime(names):
    """Trades of these bot strategies, all symbols pooled: expectancy by trend regime, before / after."""
    regs, rows = {}, []
    for name, sym in common.bot_pairs():
        if name not in names:
            continue
        tr = common.load_bot(name, sym)
        if tr is None or tr.empty:
            continue
        rs = common.BOT_TO_RESEARCH[sym]
        if rs not in regs:
            regs[rs] = common.regimes(common.market(rs))
        lab = common.label(tr["signal_time"], regs[rs])
        tr = tr.assign(trend=lab["trend"].to_numpy(), strategy=name, symbol=rs).dropna(subset=["r"])
        t = tr["signal_time"]
        tr["period"] = np.where((t >= common.BOT_IS[0]) & (t < common.BOT_IS[1]), "IS",
                                np.where((t >= common.BOT_OOS[0]) & (t < common.BOT_OOS[1]), "OOS", "gap"))
        rows.append(tr[["strategy", "symbol", "trend", "period", "r"]])
    d = pd.concat(rows)
    d = d[d["period"] != "gap"]
    g = d.groupby(["strategy", "period", "trend"])["r"].agg(["count", "mean"]).unstack(["period", "trend"])
    out = pd.DataFrame(index=g.index)
    for per in ("IS", "OOS"):
        for k in ("bull", "bear", "transition"):
            out[f"{per} {FR[k]}"] = g.get(("mean", per, k))
            out[f"n {per} {FR[k]}"] = g.get(("count", per, k))
    return out.reset_index()


def years_pooled(family="bot"):
    y = pd.read_csv(RES / "regime_years.csv")
    p = pd.read_csv(RES / "regime_pairs.csv")[["strategy", "family"]].drop_duplicates()
    y = y.merge(p, on="strategy")
    y = y[y["family"] == family]
    tot = y.groupby(["strategy", "year"]).apply(lambda q: q["net"].sum() / q["trades"].sum(), include_groups=False).unstack("year")
    return tot


def load_json(name):
    return json.load(open(RES / name))
