"""Description only (pre-registered: changes no rule): information coefficient of each flow feature, in sample.

Spearman correlation of the feature at the close of bar i with the move from that close to the close of bar
i+1 and of bar i+4, in ATR. "partial" removes the bar's own move first (rank residuals), since the tick-rule
flow of a bar is largely its own price change.
    python of_ic.py SYMBOL ...  -> results/of_ic.csv
"""
import sys

import numpy as np
import pandas as pd
from scipy import stats

import common
import orderflow as of

RES = common.HERE / "results"


def resid(y, x):
    b = np.polyfit(x, y, 1)
    return y - np.polyval(b, x)


def main(names):
    rows = []
    for name in names:
        m = common.market(name, of.START, of.IS_END)
        F = of.features(m, name)
        a = F["atr"]
        own = (m.c - m.o) / a
        with np.errstate(invalid="ignore", divide="ignore"):
            feats = {"tick_ratio": F["tick_ratio"], "ofi_ratio": F["ofi_ratio"], "log_rvol": np.log(F["rvol"]),
                     "eff": F["eff"], "cvd_ofi_norm": F["cvd_ofi"] / pd.Series(F["q"]).groupby(m.day_id).cumsum().to_numpy(),
                     "vwap_dist_atr": (m.c - F["vwap"]) / a, "own_move_atr": own}
        for h in (1, 4):
            fwd = (np.r_[m.c[h:], np.full(h, np.nan)] - m.c) / a
            ok0 = np.isfinite(fwd) & np.isfinite(own) & (F["mins"] >= 5) & ~of.base_block(m, F)
            for k, x in feats.items():
                ok = ok0 & np.isfinite(x)
                rx, ry, ro = (stats.rankdata(v[ok]) for v in (x, fwd, own))
                ic = stats.spearmanr(x[ok], fwd[ok])[0]
                pic = np.corrcoef(resid(rx, ro), resid(ry, ro))[0, 1] if k != "own_move_atr" else np.nan
                rows.append({"symbol": name, "feature": k, "horizon_bars": h, "n": int(ok.sum()), "ic": ic, "partial_ic": pic,
                             "t_approx": ic * np.sqrt(ok.sum() / h)})
        print(name, "done", flush=True)
    df = pd.DataFrame(rows)
    path = RES / "of_ic.csv"
    if path.exists():
        old = pd.read_csv(path)
        df = pd.concat([old[~old["symbol"].isin(names)], df])
    df.to_csv(path, index=False)
    piv = df.pivot_table(index=["feature", "horizon_bars"], columns="symbol", values="partial_ic")
    print(piv.round(4).to_string())


if __name__ == "__main__":
    RES.mkdir(exist_ok=True)
    main(sys.argv[1:])
